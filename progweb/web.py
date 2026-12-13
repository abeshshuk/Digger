"""Overlap scoring, snowball expansion, reports."""
import csv
import json
import math
from collections import defaultdict

from .db import upsert_dj
from .parse import norm, split_artists
from . import sources as S


def load_graph(con, max_djs=3):
    """works[dj]: every record in their mixes (used for seeds' pool).
    indep[dj]: records from mixes where no seed/expanded/anti DJ is also credited (used to score candidates).
    Pages crediting more than `max_djs` DJs (festival round-ups, compilations) are credited to nobody."""
    djs = {r["id"]: dict(r) for r in con.execute("SELECT * FROM djs")}
    mix_djs = defaultdict(set)
    for r in con.execute("SELECT mix_id, dj_id FROM mix_djs"):
        mix_djs[r["mix_id"]].add(r["dj_id"])
    core = {i for i, d in djs.items() if d["role"] in ("seed", "expanded", "anti")}
    works, indep = defaultdict(set), defaultdict(set)
    plays = defaultdict(int)
    for r in con.execute("SELECT mt.mix_id, t.work_key FROM mix_tracks mt JOIN tracks t ON t.id = mt.track_id"):
        who = mix_djs.get(r["mix_id"], set())
        if not who or len(who) > max_djs:
            continue
        for dj_id in who:
            works[dj_id].add(r["work_key"])
            plays[(dj_id, r["work_key"])] += 1
            if dj_id in core or not (who & core):
                indep[dj_id].add(r["work_key"])
    return djs, works, plays, indep


def weights(djs, works, decay):
    """Per-DJ vote weight: role/generation weight x catalogue-size damping, so a seed with
    8,000 records doesn't outvote one with 100. Clipped to [0.2, 2]."""
    sizes = sorted(len(works[i]) for i, d in djs.items() if d["role"] in ("seed", "expanded") and works[i])
    med = sizes[len(sizes) // 2] if sizes else 1
    out = {}
    for i, d in djs.items():
        base = seed_weight(d, decay)
        n = len(works.get(i, ())) or 1
        out[i] = base * min(2.0, max(0.2, (med / n) ** 0.5)) if base else 0.0
    return out


def seed_weight(dj, decay):
    if dj["role"] == "seed":
        return 1.0
    if dj["role"] == "expanded":
        return decay ** (dj["generation"] or 1)
    return 0.0


def rank(con, decay=0.5, min_shared=3, min_seeds=2):
    djs, works, _, indep = load_graph(con)
    pool_w = defaultdict(float)          # work -> summed seed weight
    pool_by = defaultdict(set)           # work -> seed/expanded dj ids
    anti = set()
    df = defaultdict(int)
    W = weights(djs, works, decay)
    for dj_id, ws in works.items():
        w = W[dj_id]
        for k in ws:
            df[k] += 1
            if w:
                pool_w[k] += w
                pool_by[k].add(dj_id)
            if djs[dj_id]["role"] == "anti":
                anti.add(k)
    n = max(len(works), 1)
    out = []
    for dj_id, ws in indep.items():
        d = djs[dj_id]
        if d["role"] in ("seed", "anti") or len(ws) < 5:
            continue
        own = W[dj_id]
        score, shared, touched = 0.0, [], set()
        for k in ws:
            others = pool_by[k] - {dj_id}
            if len(others) < 2:          # only records at least two web DJs play count
                continue
            wt = pool_w[k] - (own if dj_id in pool_by[k] else 0)
            idf = math.log(1 + n / df[k])
            score += wt * idf
            shared.append(k)
            touched |= others
        if len(shared) < min_shared or len({x for x in touched if djs[x]["role"] == "seed"}) < min_seeds:
            continue
        affinity = len(shared) / len(ws)
        anti_ratio = len(ws & anti) / len(ws)
        final = score * affinity * (1 - anti_ratio) ** 2
        out.append({
            "dj_id": dj_id, "name": d["name"], "role": d["role"], "generation": d["generation"],
            "score": round(final, 2), "shared_tracks": len(shared), "total_tracks": len(ws),
            "affinity": round(affinity, 3), "anti_ratio": round(anti_ratio, 3),
            "seeds_overlapped": sorted(djs[x]["name"] for x in touched if djs[x]["role"] == "seed"),
            "top_shared": sorted(shared, key=lambda k: -pool_w[k])[:8],
        })
    out.sort(key=lambda r: -r["score"])
    return out


def producers(con, decay=0.5, limit=300):
    """Artists whose records the seed/expanded DJs play."""
    djs, works, plays, _ = load_graph(con)
    by_artist = defaultdict(lambda: {"djs": set(), "seeds": set(), "plays": 0, "works": set()})
    names = {}
    for r in con.execute("SELECT artist, work_key FROM tracks"):
        names.setdefault(r["work_key"], r["artist"])
    for dj_id, ws in works.items():
        if not seed_weight(djs[dj_id], decay):
            continue
        for k in ws:
            for a in split_artists(names.get(k, "")):
                b = by_artist[norm(a)]
                b.setdefault("name", a)
                b["djs"].add(dj_id)
                if djs[dj_id]["role"] == "seed":
                    b["seeds"].add(djs[dj_id]["name"])
                b["plays"] += plays[(dj_id, k)]
                b["works"].add(k)
    known = {d["norm"] for d in djs.values() if d["role"] in ("seed", "expanded")}
    out = [{"name": v["name"], "seeds_playing": len(v["seeds"]), "djs_playing": len(v["djs"]),
            "plays": v["plays"], "records": len(v["works"]), "already_in_web": k in known,
            "seed_names": sorted(v["seeds"])}
           for k, v in by_artist.items() if k]
    out.sort(key=lambda r: (-r["seeds_playing"], -r["djs_playing"], -r["plays"]))
    return out[:limit]


def expansion_works(con, decay=0.5, limit=150):
    """Records most shared across the seed web: the ones to look for elsewhere."""
    djs, works, _, _ = load_graph(con)
    W = weights(djs, works, decay)
    pool, n = defaultdict(float), defaultdict(int)
    for dj_id, ws in works.items():
        if W[dj_id]:
            for k in ws:
                pool[k] += W[dj_id]
                n[k] += 1
    top = [k for k, v in sorted(pool.items(), key=lambda x: -x[1]) if n[k] >= 2][:limit]
    rows = {}
    for k in top:
        r = con.execute("SELECT artist, title FROM tracks WHERE work_key=? LIMIT 1", (k,)).fetchone()
        rows[k] = (r["artist"], r["title"])
    return rows


def scrape_dj(http, con, name, srcs, log=print):
    total = 0
    for s in srcs:
        try:
            n = S.FETCHERS[s](http, con, name)
        except Exception as e:  # keep going if one source changes shape
            log(f"    {s}: error {e}")
            n = 0
        log(f"    {s}: {n} mixes")
        total += n
    con.execute("UPDATE djs SET scraped_at=CURRENT_TIMESTAMP WHERE norm=?", (norm(name),))
    con.commit()
    return total


def snowball(http, con, cfg, log=print):
    srcs = cfg.get("sources", ["mixesdb", "nts", "mixcloud", "youtube"])
    decay = cfg.get("decay", 0.5)
    for name in cfg["seeds"]:
        upsert_dj(con, name, "seed", 0)
    for name in cfg.get("anti_seeds", []):
        upsert_dj(con, name, "anti", None)
    con.commit()

    for name in cfg.get("anti_seeds", []):
        if not con.execute("SELECT scraped_at FROM djs WHERE norm=?", (norm(name),)).fetchone()["scraped_at"]:
            log(f"[anti] {name}")
            scrape_dj(http, con, name, ["mixesdb"], log)

    for rnd in range(cfg.get("rounds", 2) + 1):
        todo = [r["name"] for r in con.execute(
            "SELECT name FROM djs WHERE role IN ('seed','expanded') AND scraped_at IS NULL")]
        log(f"\n=== round {rnd}: scraping {len(todo)} DJs")
        for name in todo:
            log(f"  {name}")
            scrape_dj(http, con, name, srcs, log)
        if "mixesdb" in srcs:
            S.fetch_ra_from_mixesdb_links(http, con)

        # where else do the shared records turn up?
        works = expansion_works(con, decay, cfg.get("expansion_tracks", 150))
        log(f"  searching MixesDB for {len(works)} shared records")
        for k, (artist, title) in works.items():
            q = f"{artist}|{title}"
            if con.execute("SELECT 1 FROM expansion_queries WHERE source='mixesdb' AND query=?", (q,)).fetchone():
                continue
            titles = S.mixesdb_search_track(http, artist, title)
            have = {r[0] for r in con.execute("SELECT title FROM mixes WHERE source='mixesdb'")}
            S.mixesdb_ingest_titles(http, con, [t for t in titles if t not in have])
            con.execute("INSERT OR IGNORE INTO expansion_queries VALUES ('mixesdb', ?)", (q,))
            con.commit()

        if rnd == cfg.get("rounds", 2):
            break
        # promote the strongest new names to seeds for the next round
        ranked = rank(con, decay)
        promote = [r for r in ranked if r["role"] == "found"
                   and r["affinity"] >= cfg.get("promote_min_affinity", 0.12)
                   and r["anti_ratio"] <= cfg.get("promote_max_anti", 0.1)
                   and len(r["seeds_overlapped"]) >= cfg.get("promote_min_seeds", 3)
                   and norm(r["name"]) not in {norm(x) for x in cfg.get("blocklist", [])}
                   ][: cfg.get("promote_per_round", 10)]
        log(f"  promoting {len(promote)}: " + ", ".join(r["name"] for r in promote))
        for r in promote:
            con.execute("UPDATE djs SET role='expanded', generation=? WHERE id=?", (rnd + 1, r["dj_id"]))
        con.commit()
        if not promote:
            break


def write_reports(con, outdir, cfg):
    decay = cfg.get("decay", 0.5)
    block = {norm(x) for x in cfg.get("blocklist", [])}
    djs = [r for r in rank(con, decay) if norm(r["name"]) not in block]
    prods = producers(con, decay)
    names = {r["work_key"]: f'{r["artist"]} – {r["title"]}' for r in con.execute("SELECT artist,title,work_key FROM tracks")}
    for r in djs:
        r["top_shared"] = [names.get(k, k) for k in r["top_shared"]]
    stats = {k: con.execute(f"SELECT COUNT(*) FROM {k}").fetchone()[0] for k in ("mixes", "tracks", "djs")}
    stats["by_source"] = dict(con.execute("SELECT source, COUNT(*) FROM mixes GROUP BY source").fetchall())
    with open(f"{outdir}/web.json", "w") as f:
        json.dump({"stats": stats, "djs": djs, "producers": prods}, f, indent=1, ensure_ascii=False)
    with open(f"{outdir}/web_djs.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "name", "status", "score", "shared", "total", "affinity", "anti", "seeds", "top shared"])
        for i, r in enumerate(djs, 1):
            status = f"expanded (round {r['generation']})" if r["role"] == "expanded" else "new"
            w.writerow([i, r["name"], status, r["score"], r["shared_tracks"], r["total_tracks"], r["affinity"],
                        r["anti_ratio"], "; ".join(r["seeds_overlapped"]), " | ".join(r["top_shared"][:5])])
    return stats, djs, prods


def export_tracks(con, path, decay=0.5):
    """Track list ranked by how widely the web plays it (for the Discogs player)."""
    djs, works, _, _ = load_graph(con)
    pool, who = defaultdict(float), defaultdict(set)
    W = weights(djs, works, decay)
    for dj_id, ws in works.items():
        w = W[dj_id]
        for k in ws:
            if w:
                pool[k] += w
                who[k].add(djs[dj_id]["name"])
    rows = []
    for k, v in pool.items():
        t = con.execute("SELECT artist,title,version,label FROM tracks WHERE work_key=? ORDER BY label IS NULL LIMIT 1", (k,)).fetchone()
        rows.append([t["artist"], t["title"], t["version"] or "", t["label"] or "", round(v, 2), len(who[k]), "; ".join(sorted(who[k]))])
    rows.sort(key=lambda r: (-r[4], -r[5]))
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["artist", "title", "version", "label", "web_score", "djs", "played_by"])
        w.writerows(rows)
    return len(rows)
