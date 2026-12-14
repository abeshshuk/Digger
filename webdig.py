"""DJ web inside Digger: start from a few DJs (seeds), find who else plays what they play, and walk the web
back and forth (a record -> who plays it -> what they play -> ...).

Tracklists come from MixesDB, NTS and Mixcloud through the progweb scraper (progweb/), kept in their own
database (djweb.db in the library folder) with a 30-day cache of every answer, so walking around is quick
after the first visit. A run's results are saved, and records play from YouTube like Bandcamp's.
"""
import hashlib
import json
import math
import threading
import time
from collections import defaultdict

import paths
from progweb import db as pdb, sources as S, web as pweb
from progweb.parse import keys, norm

SRCS = ["mixesdb", "nts", "mixcloud"]
FRESH_DAYS = 30
EXPAND = 40                 # shared records searched on MixesDB per run, to find other DJs
_lock = threading.Lock()    # one scraper at a time: the sites are asked politely, one request a second
RUNNING = {}                # run id -> progress text

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, name TEXT, seeds TEXT, status TEXT, progress TEXT,
    result TEXT, created REAL, finished REAL, source_id INTEGER);
CREATE TABLE IF NOT EXISTS blocked (norm TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS scraped (norm TEXT, source TEXT, at REAL, PRIMARY KEY (norm, source));
"""


def con():
    c = pdb.connect(paths.data("djweb.db"))
    c.executescript(SCHEMA)
    return c


def blocked(c):
    return {r[0]: r[1] for r in c.execute("SELECT norm, name FROM blocked")}


def blocked_list():
    c = con()
    try:
        return sorted(blocked(c).values(), key=str.lower)
    finally:
        c.close()


def set_blocked(name, on):
    c = con()
    try:
        if on:
            c.execute("INSERT OR REPLACE INTO blocked VALUES (?,?)", (norm(name), name))
        else:
            c.execute("DELETE FROM blocked WHERE norm=?", (norm(name),))
        c.commit()
        return {"blocked": sorted(blocked(c).values(), key=str.lower)}
    finally:
        c.close()


# ------------------------------------------------------------------ scraping
def scrape(c, http, name, srcs=SRCS, log=lambda s: None):
    """Fetch a DJ's sets from each source not read for them in the last 30 days."""
    pdb.upsert_dj(c, name)
    n, k = 0, norm(name)
    for src in srcs:
        row = c.execute("SELECT at FROM scraped WHERE norm=? AND source=?", (k, src)).fetchone()
        if row and time.time() - row[0] < FRESH_DAYS * 86400:
            continue
        try:
            n += S.FETCHERS[src](http, c, name) or 0
        except Exception as e:
            log(f"{src}: {e}")
        c.execute("INSERT OR REPLACE INTO scraped VALUES (?,?,?)", (k, src, time.time()))
        c.commit()
    return n


def who_plays_live(c, http, artist, title):
    """Other MixesDB sets that contain this record (asked once, then remembered)."""
    q = f"{artist}|{title}"
    if c.execute("SELECT 1 FROM expansion_queries WHERE source='mixesdb' AND query=?", (q,)).fetchone():
        return 0
    titles = S.mixesdb_search_track(http, artist, title)
    have = {r[0] for r in c.execute("SELECT title FROM mixes WHERE source='mixesdb'")}
    n = S.mixesdb_ingest_titles(http, c, [t for t in titles if t not in have])
    c.execute("INSERT OR IGNORE INTO expansion_queries VALUES ('mixesdb', ?)", (q,))
    c.commit()
    return n


# ------------------------------------------------------------------ the graph
def graph(c, max_djs=3):
    """works[dj_id] = records (work keys) in their sets; plays[(dj, work)] = how many sets.
    Sets crediting more than three DJs (festival round-ups) count for nobody."""
    djs = {r["id"]: dict(r) for r in c.execute("SELECT id, name, norm FROM djs")}
    who = defaultdict(set)
    for r in c.execute("SELECT mix_id, dj_id FROM mix_djs"):
        who[r["mix_id"]].add(r["dj_id"])
    works, plays = defaultdict(set), defaultdict(int)
    for r in c.execute("SELECT mt.mix_id, t.work_key FROM mix_tracks mt JOIN tracks t ON t.id = mt.track_id"):
        w = who.get(r["mix_id"], ())
        if not w or len(w) > max_djs:
            continue
        for d in w:
            works[d].add(r["work_key"])
            plays[(d, r["work_key"])] += 1
    return djs, works, plays


def track_rows(c, ks):
    """work key -> the best-labelled version's artist, title, version, label."""
    out = {}
    ks = list(ks)
    for i in range(0, len(ks), 500):
        part = ks[i:i + 500]
        for r in c.execute(f"""SELECT work_key, artist, title, version, label FROM tracks WHERE work_key IN ({','.join('?' * len(part))})
                               ORDER BY label IS NULL""", part):
            out.setdefault(r["work_key"], {"artist": r["artist"], "title": r["title"], "version": r["version"] or "",
                                           "label": r["label"] or "", "key": r["work_key"]})
    return out


def rank(c, seeds, n_djs=120, n_records=400):
    """Rank DJs by how much of the seeds' records they play (weighted by how rare each record is and how
    much of their own sets it makes up), and records by how many seeds and top DJs play them."""
    djs, works, plays = graph(c)
    block = set(blocked(c))
    by_norm = {d["norm"]: i for i, d in djs.items()}
    seed_ids = [by_norm[norm(s)] for s in seeds if norm(s) in by_norm and works.get(by_norm[norm(s)])]
    if not seed_ids:
        return {"djs": [], "records": [], "seeds_found": []}
    sizes = sorted(len(works[i]) for i in seed_ids)
    med = sizes[len(sizes) // 2]
    W = {i: min(2.0, max(0.2, (med / len(works[i])) ** 0.5)) for i in seed_ids}
    pool_w, pool_by = defaultdict(float), defaultdict(set)
    for i in seed_ids:
        for k in works[i]:
            pool_w[k] += W[i]
            pool_by[k].add(i)
    df = defaultdict(int)
    for ws in works.values():
        for k in ws:
            df[k] += 1
    n = max(len(works), 1)
    need = min(2, len(seed_ids))
    out = []
    for d, ws in works.items():
        if d in W or djs[d]["norm"] in block or len(ws) < 5:
            continue
        shared = [k for k in ws if k in pool_by]
        touched = set().union(*(pool_by[k] for k in shared)) if shared else set()
        if len(shared) < 3 or len(touched) < need:
            continue
        aff = len(shared) / len(ws)
        score = sum(pool_w[k] * math.log(1 + n / df[k]) for k in shared) * aff
        out.append({"name": djs[d]["name"], "score": round(score, 2), "shared": len(shared), "total": len(ws),
                    "affinity": round(aff, 3), "seeds": sorted(djs[x]["name"] for x in touched),
                    "_id": d, "_top": sorted(shared, key=lambda k: -pool_w[k])[:6]})
    out.sort(key=lambda r: -r["score"])
    out = out[:n_djs]
    # records: the seeds' votes, plus half a vote from each of the top 30 DJs (scaled by rank)
    rec_w = defaultdict(float, pool_w)
    players = defaultdict(set)
    for k, ids in pool_by.items():
        players[k] |= ids
    top = out[:30]
    for r_i, r in enumerate(top):
        w = 0.5 * (1 - r_i / max(len(top), 1) * 0.6)
        for k in works[r["_id"]]:
            rec_w[k] += w
            players[k].add(r["_id"])
    cands = [k for k in rec_w if len(players[k]) >= 2 and (len(pool_by.get(k, ())) >= 1)]
    cands.sort(key=lambda k: (-rec_w[k], -len(players[k])))
    cands = cands[:n_records]
    rows = track_rows(c, set(cands) | {k for r in out for k in r["_top"]})
    recs = []
    for k in cands:
        t = rows.get(k)
        if not t:
            continue
        ps = sorted(players[k], key=lambda x: (x not in W, djs[x]["name"].lower()))
        recs.append(dict(t, score=round(rec_w[k], 2), seeds=sum(1 for x in ps if x in W),
                         players=[djs[x]["name"] for x in ps]))
    for r in out:
        r["top"] = [f'{rows[k]["artist"]} – {rows[k]["title"]}' for k in r.pop("_top") if k in rows]
        r.pop("_id")
    return {"djs": out, "records": recs, "seeds_found": [djs[i]["name"] for i in seed_ids]}


# ------------------------------------------------------------------ runs
def start_run(seeds, name=None):
    seeds = [s.strip() for s in seeds if s and s.strip()]
    if not seeds:
        return {"error": "Add at least one DJ"}
    c = con()
    try:
        rid = c.execute("INSERT INTO runs (name, seeds, status, progress, created) VALUES (?,?,?,?,?)",
                        (name or ", ".join(seeds[:3]) + (f" +{len(seeds) - 3}" if len(seeds) > 3 else ""),
                         json.dumps(seeds), "running", "Waiting to start", time.time())).lastrowid
        c.commit()
    finally:
        c.close()
    threading.Thread(target=_run, args=(rid, seeds), daemon=True).start()
    return {"id": rid}


def seed_records(c, seeds, limit=1500):
    """Every record the seeds have played: ones more of them play first, then the most played."""
    djs, works, plays = graph(c)
    by_norm = {d["norm"]: i for i, d in djs.items()}
    ids = [by_norm[norm(s)] for s in seeds if norm(s) in by_norm and works.get(by_norm[norm(s)])]
    who, n = defaultdict(set), defaultdict(int)
    for i in ids:
        for k in works[i]:
            who[k].add(i)
            n[k] += plays[(i, k)]
    ks = sorted(who, key=lambda k: (-len(who[k]), -n[k]))[:limit]
    rows = track_rows(c, ks)
    recs = [dict(rows[k], score=len(who[k]) + n[k] / 100, seeds=len(who[k]), plays=n[k],
                 players=sorted(djs[x]["name"] for x in who[k])) for k in ks if k in rows]
    return recs, [djs[i]["name"] for i in ids]


def _save(c, rid, seeds, status, note=""):
    """Records = what the seeds played; DJs = whoever already in the web shares most of it."""
    recs, found = seed_records(c, seeds)
    djs = rank(c, seeds)["djs"]
    missing = [s for s in seeds if norm(s) not in {norm(x) for x in found}]
    res = {"djs": djs, "records": recs, "seeds_found": found, "missing": missing}
    prog = f"{len(recs)} records" + (f", {len(djs)} DJs" if djs else "") + (f" · {note}" if note else "") \
        + (f" · no sets found for {', '.join(missing)}" if missing else "")
    c.execute("UPDATE runs SET status=?, progress=?, result=?, finished=? WHERE id=?", (status, prog, json.dumps(res), time.time(), rid))
    c.commit()
    return res


def _run(rid, seeds):
    """A run collects what the seeds have played: MixesDB first (seconds), then NTS and Mixcloud in the
    background. Finding other DJs is a separate step (more_djs), or one record at a time with Who plays it."""
    c = con()

    def say(txt):
        RUNNING[rid] = txt
        c.execute("UPDATE runs SET progress=? WHERE id=?", (txt, rid))
        c.commit()
    try:
        with _lock:
            http = pdb.Http(c, delay=1.0)
            for i, s in enumerate(seeds, 1):
                say(f"Reading {s}'s sets on MixesDB ({i} of {len(seeds)})")
                scrape(c, http, s, ["mixesdb"])
            _save(c, rid, seeds, "updating", "adding NTS and Mixcloud sets")
            RUNNING.pop(rid, None)
            for i, s in enumerate(seeds, 1):
                scrape(c, http, s, ["nts", "mixcloud"])
                _save(c, rid, seeds, "updating" if i < len(seeds) else "done",
                      f"adding NTS and Mixcloud sets ({i} of {len(seeds)})" if i < len(seeds) else "")
    except Exception as e:
        c.execute("UPDATE runs SET status=CASE WHEN result IS NULL THEN 'failed' ELSE 'done' END, progress=? WHERE id=?", (f"Stopped: {e}", rid))
        c.commit()
    finally:
        RUNNING.pop(rid, None)
        c.close()


def more_djs(rid):
    """The broad sweep: search MixesDB for the records the seeds share most, to find other DJs who play them."""
    c = con()
    try:
        r = c.execute("SELECT seeds, status FROM runs WHERE id=?", (rid,)).fetchone()
        if not r:
            return {"error": "No such run"}
        if r["status"] in ("running", "updating"):
            return {"error": "This run is still reading sets"}
        c.execute("UPDATE runs SET status='updating', progress='Looking for other DJs' WHERE id=?", (rid,))
        c.commit()
        seeds = json.loads(r["seeds"])
    finally:
        c.close()

    def go():
        c = con()
        try:
            with _lock:
                http = pdb.Http(c, delay=1.0)
                recs, _ = seed_records(c, seeds, EXPAND)
                need = 2 if len(seeds) >= 2 else 1
                picks = [t for t in recs if t["seeds"] >= need][:EXPAND] or recs[:EXPAND]
                for j, t in enumerate(picks, 1):
                    RUNNING[rid] = f"Looking for other DJs who play these records ({j} of {len(picks)})"
                    try:
                        who_plays_live(c, http, t["artist"], t["title"])
                    except Exception as e:
                        print(f"DJ web: {e}")
            _save(c, rid, seeds, "done")
        except Exception as e:
            c.execute("UPDATE runs SET status='done', progress=? WHERE id=?", (f"Stopped: {e}", rid))
            c.commit()
        finally:
            RUNNING.pop(rid, None)
            c.close()
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True}


def runs():
    c = con()
    try:
        return [{"id": r["id"], "name": r["name"], "seeds": json.loads(r["seeds"]), "status": r["status"],
                 "progress": RUNNING.get(r["id"]) or r["progress"], "created": r["created"], "source_id": r["source_id"]}
                for r in c.execute("SELECT * FROM runs ORDER BY id DESC")]
    finally:
        c.close()


def get_run(rid):
    c = con()
    try:
        r = c.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
        if not r:
            return {"error": "No such run"}
        out = {"id": r["id"], "name": r["name"], "seeds": json.loads(r["seeds"]), "status": r["status"],
               "progress": RUNNING.get(r["id"]) or r["progress"], "source_id": r["source_id"]}
        out.update(json.loads(r["result"]) if r["result"] else {"djs": [], "records": []})
        bl = set(blocked(c))
        out["djs"] = [d for d in out.get("djs", []) if norm(d["name"]) not in bl]
        return out
    finally:
        c.close()


def rename_run(rid, name):
    c = con()
    try:
        c.execute("UPDATE runs SET name=? WHERE id=?", (name.strip()[:80] or "Run", rid))
        c.commit()
        return {"ok": True}
    finally:
        c.close()


def delete_run(rid):
    c = con()
    try:
        c.execute("DELETE FROM runs WHERE id=?", (rid,))
        c.commit()
        return {"ok": True}
    finally:
        c.close()


# ------------------------------------------------------------------ walking the web
def record(artist, title, live=True):
    """Who plays this record: the DJs and their sets (MixesDB is searched for more the first time)."""
    k = keys({"artist": artist, "title": title, "version": None})["work_key"]
    c = con()
    try:
        if live:
            with _lock:
                try:
                    who_plays_live(c, pdb.Http(c, delay=1.0), artist, title)
                except Exception as e:
                    print(f"DJ web: {e}")
        bl = set(blocked(c))
        mixes = [dict(r) for r in c.execute("""SELECT DISTINCT m.id, m.source, m.url, m.title, m.date FROM mixes m
                    JOIN mix_tracks mt ON mt.mix_id=m.id JOIN tracks t ON t.id=mt.track_id WHERE t.work_key=?
                    ORDER BY m.date DESC""", (k,))]
        count = defaultdict(int)
        for m in mixes:
            m["djs"] = [r[0] for r in c.execute("SELECT d.name FROM mix_djs x JOIN djs d ON d.id=x.dj_id WHERE x.mix_id=?", (m["id"],))]
            if len(m["djs"]) <= 3:
                for d in m["djs"]:
                    count[d] += 1
        djs = [{"name": d, "sets": n, "blocked": norm(d) in bl} for d, n in sorted(count.items(), key=lambda x: (-x[1], x[0].lower()))]
        t = track_rows(c, [k]).get(k) or {"artist": artist, "title": title, "label": "", "version": "", "key": k}
        return {"record": t, "djs": djs, "mixes": mixes[:200]}
    finally:
        c.close()


def dj(name, live=True, srcs=("mixesdb",)):
    """What this DJ plays: their records (most-played first) and their sets. Walking the web reads MixesDB
    only, which takes seconds; a run reads every source for its seeds."""
    c = con()
    try:
        if live:
            with _lock:
                try:
                    scrape(c, pdb.Http(c, delay=1.0), name, list(srcs))
                except Exception as e:
                    print(f"DJ web: {e}")
        row = c.execute("SELECT id, name FROM djs WHERE norm=?", (norm(name),)).fetchone()
        if not row:
            return {"name": name, "records": [], "mixes": [], "blocked": norm(name) in blocked(c)}
        mixes = [dict(r) for r in c.execute("""SELECT m.id, m.source, m.url, m.title, m.date,
                    (SELECT COUNT(*) FROM mix_tracks WHERE mix_id=m.id) n FROM mixes m JOIN mix_djs x ON x.mix_id=m.id
                    WHERE x.dj_id=? ORDER BY m.date DESC""", (row["id"],))]
        cnt = defaultdict(int)
        for r in c.execute("""SELECT t.work_key FROM mix_djs x JOIN mix_tracks mt ON mt.mix_id=x.mix_id
                              JOIN tracks t ON t.id=mt.track_id WHERE x.dj_id=?""", (row["id"],)):
            cnt[r[0]] += 1
        # how many other DJs play each record: the ones only this DJ plays matter less for digging outwards
        ks = sorted(cnt, key=lambda k: -cnt[k])[:600]
        others = defaultdict(int)
        for i in range(0, len(ks), 500):
            part = ks[i:i + 500]
            for r in c.execute(f"""SELECT t.work_key, COUNT(DISTINCT x.dj_id) FROM tracks t JOIN mix_tracks mt ON mt.track_id=t.id
                                   JOIN mix_djs x ON x.mix_id=mt.mix_id WHERE t.work_key IN ({','.join('?' * len(part))})
                                   GROUP BY t.work_key""", part):
                others[r[0]] = r[1] - 1
        rows = track_rows(c, ks)
        recs = [dict(rows[k], plays=cnt[k], others=others.get(k, 0)) for k in ks if k in rows]
        return {"name": row["name"], "records": recs, "mixes": mixes[:300], "blocked": norm(name) in blocked(c)}
    finally:
        c.close()


def known_djs(q="", limit=20):
    c = con()
    try:
        return [r[0] for r in c.execute("""SELECT d.name FROM djs d JOIN mix_djs x ON x.dj_id=d.id WHERE d.norm LIKE ?
                    GROUP BY d.id ORDER BY COUNT(*) DESC LIMIT ?""", (f"%{norm(q)}%", limit))]
    finally:
        c.close()


# ------------------------------------------------------------------ into Digger
def album_id(t):
    h = hashlib.sha1((t.get("key") or keys(t)["work_key"]).encode()).hexdigest()[:14]
    return f"web:{h}", f"webv:{h}"


def ensure_album(c, t, origin="djweb"):
    """A DJ web record as a Digger record with one track, matched on YouTube when played."""
    aid, vid = album_id(t)
    if not c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (aid,)).fetchone():
        lab = t.get("label") or ""
        c.execute("INSERT OR IGNORE INTO albums (discogs_release_id, artist, title, label, format) VALUES (?,?,?,?,?)",
                  (aid, t["artist"], t["title"], lab or None, "Spotify" if origin == "spotify" else "DJ web"))
        c.execute("INSERT OR IGNORE INTO youtube_videos (id, title, url) VALUES (?,?,?)", (vid, f'{t["artist"]} - {t["title"]}', ""))
        c.execute("INSERT OR IGNORE INTO album_videos (album_id, video_id, order_index) VALUES (?,?,0)", (aid, vid))
        c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)", (aid, vid, t["artist"], t["title"], "1", None, "djweb"))
        c.execute("""INSERT INTO dg_release_meta (album_id, details_at, has_videos, origin) VALUES (?, CURRENT_TIMESTAMP, 1, ?)
                     ON CONFLICT(album_id) DO NOTHING""", (aid, origin))
    return aid


def as_source(dc, rid):
    """Save a run's records as a Digger source, so it digs and plays like any list (and shows in the source filter)."""
    run = get_run(rid)
    if run.get("error"):
        return run
    name = f"Web · {run['name']}"
    row = dc.execute("SELECT id FROM dg_sources WHERE kind='webrun' AND ref=?", (str(rid),)).fetchone()
    sid = row[0] if row else dc.execute("INSERT INTO dg_sources (kind, ref, name, status) VALUES ('webrun', ?, ?, 'done')",
                                        (str(rid), name)).lastrowid
    dc.execute("UPDATE dg_sources SET name=? WHERE id=?", (name, sid))
    n = 0
    for t in run.get("records", []):
        aid = ensure_album(dc, t)
        dc.execute("INSERT OR IGNORE INTO dg_release_sources (album_id, source_id) VALUES (?,?)", (aid, sid))
        n += 1
    dc.execute("UPDATE dg_sources SET total=?, done=? WHERE id=?", (n, n, sid))
    dc.commit()
    c = con()
    try:
        c.execute("UPDATE runs SET source_id=? WHERE id=?", (sid, rid))
        c.commit()
    finally:
        c.close()
    return {"source": sid, "n": n}


# ------------------------------------------------------------------ the first scan (made before DJ web was in Digger)
def import_first_scan(folder):
    """Save the original progweb scrape (djweb/web_tracks.csv + web_djs.csv: 17 seeds, 6,584 tracklists) as a run, once."""
    import csv
    import os
    tr, dj = os.path.join(folder, "web_tracks.csv"), os.path.join(folder, "web_djs.csv")
    if not (os.path.isfile(tr) and os.path.isfile(dj)):
        return None
    c = con()
    try:
        if c.execute("SELECT 1 FROM runs WHERE name LIKE 'First scan%'").fetchone():
            return None
        try:
            seeds = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "progweb", "config.json")))["seeds"]
        except Exception:
            seeds = []
        sn = {norm(s) for s in seeds}
        recs = []
        for r in csv.DictReader(open(tr, newline="", encoding="utf-8")):
            if int(r.get("djs") or 0) < 2:
                continue
            players = [p.strip() for p in (r.get("played_by") or "").split(";") if p.strip()]
            t = {"artist": r["artist"], "title": r["title"], "version": r.get("version") or "", "label": r.get("label") or ""}
            t["key"] = keys(t)["work_key"]
            recs.append(dict(t, score=float(r.get("web_score") or 0), seeds=sum(1 for p in players if norm(p) in sn), players=players))
        recs.sort(key=lambda x: (-x["score"], -len(x["players"])))
        djs = []
        for r in csv.DictReader(open(dj, newline="", encoding="utf-8")):
            djs.append({"name": r["name"], "score": float(r.get("score") or 0), "shared": int(r.get("shared") or 0),
                        "total": int(r.get("total") or 0), "affinity": float(r.get("affinity") or 0),
                        "seeds": [x.strip() for x in (r.get("seeds") or "").split(";") if x.strip()],
                        "top": [x.strip() for x in (r.get("top shared") or "").split("|") if x.strip()]})
        res = {"djs": djs, "records": recs, "seeds_found": seeds, "missing": []}
        c.execute("INSERT INTO runs (name, seeds, status, progress, result, created, finished) VALUES (?,?,?,?,?,?,?)",
                  ("First scan (Dec 2026)", json.dumps(seeds), "done", f"{len(djs)} DJs, {len(recs)} records · 6,584 tracklists",
                   json.dumps(res), time.time(), time.time()))
        c.commit()
        print(f"DJ web: saved the first scan as a run ({len(djs)} DJs, {len(recs)} records)")
        return len(recs)
    finally:
        c.close()
