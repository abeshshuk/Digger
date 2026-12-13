"""DJ web: records that DJs near your seeds play (from the progweb scrape), brought into Digger as sources.

djweb/records.json holds the records at least two DJs in the web play: artist, title (the track), label
("Label - CATNO"), web_djs, seeds, weight, played_by ("DJ; DJ; ..."). Each is matched to a Discogs release in the
background, at Discogs' background pace so browsing isn't held up: by catalogue number when there is one, else by
artist and track, preferring the label it was played from, then the original vinyl. Matches join two kinds of
source: "DJ web · top tracks" (all of them) and "DJ web · played by <DJ>" (for DJs with enough records). Digger's
enrich loop then fetches their tracklists and videos. Lookups are kept in dg_djweb, so a restart carries on.
"""
import json
import os
import re
import threading
import time

import names

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "djweb", "records.json")
SCHEMA = """CREATE TABLE IF NOT EXISTS dg_djweb (key TEXT PRIMARY KEY, album_id TEXT, how TEXT, at REAL)"""
MIN_PER_DJ = 15            # a DJ gets their own source with at least this many matched records
# round-2 snowball DJs that drifted into tech-house: their records stay in "top tracks", no source of their own
NO_SOURCE = {"alex niggemann", "tiefschwarz", "trickski", "heiko m/s/o", "yoav saar", "hector", "joe morris", "cassius"}
NO_MATCH = "no match 2"       # bump when matching improves, so earlier misses are tried again
STATE = {"running": False, "done": 0, "total": 0, "matched": 0}


def _n(s):
    return names.norm(s or "")


def key(r):
    return "|".join(_n(r.get(k)) for k in ("artist", "title", "label"))


def split_label(lab):
    """'Public Possession - PP082' -> ('Public Possession', 'PP082')."""
    lab = (lab or "").strip()
    if " - " in lab:
        a, b = lab.rsplit(" - ", 1)
        return a.strip(), b.strip()
    return lab, ""


def pick(r, results):
    """The release this record most likely is, or None. The artist has to be in the release's name (or it's a
    compilation on the right label); then the label it was played from, vinyl, and the earliest year win."""
    lab, catno = split_label(r.get("label"))
    art = _n(first_artist(r.get("artist")))
    first = art.split(" ")[0] if art else ""
    best, best_s = None, None
    for x in results or []:
        rt = _n(x.get("title"))
        labels = [_n(l) for l in x.get("label") or []]
        lab_ok = bool(lab) and any(_n(lab) in l or l in _n(lab) for l in labels if l)
        cat_ok = bool(catno) and re.sub(r"\W", "", (x.get("catno") or "").lower()) == re.sub(r"\W", "", catno.lower())
        art_ok = bool(art) and (art in rt or (len(first) > 3 and first in rt))
        if not (art_ok or ((lab_ok or cat_ok) and ("various" in rt or not art))):
            continue
        fmts = " ".join(x.get("format") or []).lower()
        y = int(x["year"]) if str(x.get("year") or "").isdigit() else 9999
        s = (cat_ok, lab_ok, "vinyl" in fmts, -y)
        if best_s is None or s > best_s:
            best, best_s = x, s
    return best


def first_artist(a):
    """'A feat. B', 'A & B', 'A, B' -> 'A' (Discogs' artist search wants one name). Discogs' '(2)' goes too."""
    a = re.sub(r"\(\d+\)", "", a or "")
    return re.split(r"\s+(?:feat\.?|ft\.?|&|vs\.?|and|x)\s+|,", a, flags=re.I)[0].strip()


def base_title(t):
    """'Sipoor (Original Mix)' -> 'Sipoor'."""
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", t or "").strip() or (t or "")


def match(api, token, r):
    """-> (release, how) or (None, why). Catalogue number first, then artist + track, then artist + label,
    then a free-text search as a last resort."""
    lab, catno = split_label(r.get("label"))
    art, track = first_artist(r.get("artist")), base_title(r.get("title"))
    tries = []
    if catno and catno.lower() not in ("none", "n/a", "no cat"):
        tries.append(("catno", {"catno": catno}))
    tries.append(("track", {"artist": art, "track": track}))
    if lab:
        tries.append(("label", {"artist": art, "label": lab}))
    tries.append(("text", {"q": f"{art} {track}"}))
    for how, params in tries:
        j = api.get("/database/search", dict(params, type="release", per_page=25, page=1), token=token) or {}
        x = pick(r, j.get("results"))
        if x:
            return x, how
    return None, NO_MATCH


def _source(c, ref, name):
    row = c.execute("SELECT id FROM dg_sources WHERE kind='djweb' AND ref=?", (ref,)).fetchone()
    if row:
        return row[0]
    return c.execute("INSERT INTO dg_sources (kind, ref, name, status) VALUES ('djweb', ?, ?, 'running')", (ref, name)).lastrowid


def run(connect, digger, limit=None):
    if STATE["running"] or not os.path.isfile(FILE):
        return
    STATE["running"] = True
    import imports
    c = connect()
    try:
        c.execute(SCHEMA)
        rows = json.load(open(FILE, encoding="utf-8"))
        rows = rows.get("rows", rows) if isinstance(rows, dict) else rows
        rows = sorted(rows, key=lambda r: -float(r.get("weight") or 0))[:limit or None]
        STATE.update(total=len(rows), done=0, matched=0)
        top = _source(c, "top", "DJ web · top tracks")
        c.execute("UPDATE dg_sources SET total=?, status='running' WHERE id=?", (len(rows), top))
        c.commit()
        # DJs worth a source of their own: enough records, not one of the drifters
        per = {}
        for r in rows:
            for dj in [d.strip() for d in (r.get("played_by") or "").split(";") if d.strip()]:
                per[dj] = per.get(dj, 0) + 1
        own = {dj for dj, n in per.items() if n >= MIN_PER_DJ and dj.lower() not in NO_SOURCE}
        api, token = digger.API, digger.setting(c, "discogs_token")
        api.background()                        # your browsing goes first
        for r in rows:
            k = key(r)
            got = c.execute("SELECT album_id, how FROM dg_djweb WHERE key=?", (k,)).fetchone()
            if got is None or (got[0] is None and got[1] != NO_MATCH):
                try:
                    x, how = match(api, token, r)
                except Exception as e:
                    print(f"DJ web: couldn't look up {r.get('artist')} - {r.get('title')}: {e}")
                    time.sleep(30)
                    continue                     # tried again next time
                aid = None
                if x:
                    art, _, rel = (x.get("title") or "").partition(" - ")
                    aid = imports.save_min(c, x["id"], art, rel or x.get("title"), (x.get("label") or [None])[0],
                                           x.get("catno"), x.get("year"), ", ".join(x.get("format") or []),
                                           x.get("cover_image") or x.get("thumb"))
                c.execute("INSERT OR REPLACE INTO dg_djweb VALUES (?,?,?,?)", (k, aid, how, time.time()))
                got = (aid,)
            aid = got[0]
            if aid:
                STATE["matched"] += 1
                c.execute("INSERT OR IGNORE INTO dg_release_sources (album_id, source_id) VALUES (?,?)", (aid, top))
                for dj in [d.strip() for d in (r.get("played_by") or "").split(";") if d.strip() in own]:
                    sid = _source(c, "dj:" + dj, f"DJ web · played by {dj}")
                    c.execute("INSERT OR IGNORE INTO dg_release_sources (album_id, source_id) VALUES (?,?)", (aid, sid))
            STATE["done"] += 1
            c.execute("UPDATE dg_sources SET done=? WHERE id=?", (STATE["matched"], top))
            c.commit()
        c.execute("UPDATE dg_sources SET status='done', total=? WHERE kind='djweb'", (STATE["matched"],))
        for sid, in c.execute("SELECT id FROM dg_sources WHERE kind='djweb' AND ref!='top'").fetchall():
            n = c.execute("SELECT COUNT(*) FROM dg_release_sources WHERE source_id=?", (sid,)).fetchone()[0]
            c.execute("UPDATE dg_sources SET total=?, done=? WHERE id=?", (n, n, sid))
        c.commit()
        print(f"DJ web: {STATE['matched']} of {len(rows)} records matched to Discogs releases")
    except Exception as e:
        print(f"DJ web import stopped: {e}")
    finally:
        STATE["running"] = False
        c.close()


def start(connect, digger):
    """On startup: carry on (or start) the import when there's a records file. Finished lookups are skipped fast."""
    if os.path.isfile(FILE):
        threading.Thread(target=run, args=(connect, digger), daemon=True).start()
