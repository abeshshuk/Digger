"""Fetchers. Each fetch_<source>(http, con, name) adds mixes where `name` plays.
No 1001Tracklists, no SoundCloud scraping, no audio fingerprinting."""
import json
import os
import re

from .db import add_mix
from .parse import norm, parse_block, parse_line

MIXESDB = "https://www.mixesdb.com/w/api.php"
DJ_SPLIT = re.compile(r"\s*(?:,|&|\bb2b\b|\bB2B\b|\bvs\.?\b|\bw/|\+)\s*")
TITLE_RE = re.compile(r"^(?P<date>\d{4}(?:-\d{2}(?:-\d{2})?)?|[\w.]+)\s+-\s+(?P<djs>.+?)(?:\s+@\s+(?P<where>.+)|\s+-\s+(?P<show>.+))?$")


def split_djs(s):
    s = re.sub(r"\([^)]*\)", "", s)
    return [x.strip() for x in DJ_SPLIT.split(s) if x.strip() and len(x.strip()) < 60]


def djs_from_title(djstr, cats):
    """Use the page's own artist categories to keep duos ('Marvin & Guy') and aliases whole,
    then split whatever is left on & , b2b vs."""
    out, rest = [], djstr
    for cat in sorted({c.strip() for c in cats}, key=len, reverse=True):
        if len(cat) < 3 or cat[:1].isdigit() or ":" in cat:
            continue
        m = re.search(rf"(?<![\w]){re.escape(cat)}(?![\w])", rest, re.I)
        if m:
            out.append(cat)
            rest = rest[:m.start()] + " , " + rest[m.end():]
    return out + split_djs(rest)


def name_in(name, text):
    n, t = norm(name), norm(text)
    return bool(n) and re.search(rf"(^| ){re.escape(n)}( |$)", t) is not None


# ---------------------------------------------------------------- MixesDB
def _mdb(http, **params):
    params.update(format="json", formatversion=2)
    return http.get(MIXESDB, params) or {}


def mixesdb_titles_for_artist(http, name):
    titles = []
    cont = {}
    while True:
        d = _mdb(http, action="query", list="categorymembers", cmtitle=f"Category:{name}",
                 cmlimit=500, cmtype="page", **cont)
        titles += [m["title"] for m in d.get("query", {}).get("categorymembers", [])]
        if "continue" not in d:
            break
        cont = {"cmcontinue": d["continue"]["cmcontinue"]}
    if not titles:  # no artist category: fall back to title search
        d = _mdb(http, action="query", list="search", srsearch=f'intitle:"{name}"', srnamespace=0, srlimit=500)
        titles = [r["title"] for r in d.get("query", {}).get("search", []) if name_in(name, r["title"])]
    return titles


def mixesdb_tracklist(wikitext):
    m = re.search(r"==+\s*Tracklist\s*==+(.*?)(?:\n==[^=]|\Z)", wikitext, re.S | re.I)
    body = m.group(1) if m else wikitext
    lines = [l for l in body.splitlines() if l.lstrip().startswith(("#", "*", "["))]
    return [t for t in (parse_line(l) for l in lines) if t]


def mixesdb_ingest_titles(http, con, titles, force_dj=None):
    added = 0
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        d = _mdb(http, action="query", prop="revisions", rvprop="content", rvslots="main", titles="|".join(batch))
        for page in d.get("query", {}).get("pages", []):
            revs = page.get("revisions") or []
            if not revs:
                continue
            text = revs[0].get("slots", {}).get("main", {}).get("content", "")
            title = page["title"]
            tm = TITLE_RE.match(title)
            djs = djs_from_title(tm.group("djs"), re.findall(r"\[\[Category:([^\]|]+)", text)) if tm else []
            if force_dj and not any(norm(force_dj) == norm(x) for x in djs):
                djs.append(force_dj)
            date = tm.group("date") if tm and tm.group("date")[:1].isdigit() else None
            url = "https://www.mixesdb.com/w/" + title.replace(" ", "_")
            if add_mix(con, "mixesdb", str(page.get("pageid", title)), url, title, date, djs, mixesdb_tracklist(text)):
                added += 1
    return added


def fetch_mixesdb(http, con, name):
    return mixesdb_ingest_titles(http, con, mixesdb_titles_for_artist(http, name), force_dj=name)


def mixesdb_search_track(http, artist, title, limit=50):
    """Find other MixesDB mixes containing a record (used for expansion)."""
    t = re.sub(r"\(.*?\)", "", title).strip()
    d = _mdb(http, action="query", list="search", srsearch=f'"{artist}" "{t}"', srnamespace=0,
             srwhat="text", srlimit=limit)
    return [r["title"] for r in d.get("query", {}).get("search", [])]


# ---------------------------------------------------------------- NTS
NTS = "https://www.nts.live/api/v2"


def fetch_nts(http, con, name):
    added, eps = 0, {}
    for offset in (0, 60, 120):
        d = http.get(f"{NTS}/search", {"q": name, "version": 2, "offset": offset, "limit": 60, "types[]": "episode"})
        res = (d or {}).get("results", [])
        for it in res:
            m = re.match(r"/shows/([\w-]+)/episodes/([\w-]+)", (it.get("article") or {}).get("path", ""))
            if not m:
                continue
            artists = " ".join(a.get("name", "") for a in it.get("artists") or [] if isinstance(a, dict))
            if name_in(name, it.get("title", "")) or name_in(name, artists) or name_in(name, m.group(1).replace("-", " ")) \
                    or name_in(name, m.group(2).replace("-", " ").replace("_", " ")):
                eps[(m.group(1), m.group(2))] = it.get("title", "")
        if len(res) < 60:
            break
    for (show, ep), title in sorted(eps.items()):
        meta = http.get(f"{NTS}/shows/{show}/episodes/{ep}") or {}
        tl = http.get(f"{NTS}/shows/{show}/episodes/{ep}/tracklist") or {}
        tracks = [{"artist": r["artist"], "title": r["title"], "version": None, "label": None}
                  for r in tl.get("results", []) if r.get("artist") and r.get("title")]
        if not tracks:
            tracks = parse_block(meta.get("description", ""))
        ep_name = meta.get("name") or title
        djs = [name]
        if "w/" in ep_name:
            djs += [x for x in split_djs(ep_name.split("w/", 1)[1]) if norm(x) != norm(name)]
        if add_mix(con, "nts", f"{show}/{ep}", f"https://www.nts.live/shows/{show}/episodes/{ep}", ep_name,
                   (meta.get("broadcast") or "")[:10] or None, djs, tracks):
            added += 1
    return added


# ---------------------------------------------------------------- Mixcloud
MIXCLOUD = "https://api.mixcloud.com"


def fetch_mixcloud(http, con, name):
    added, url, params, keys = 0, f"{MIXCLOUD}/search/", {"q": name, "type": "cloudcast", "limit": 100}, []
    for _ in range(3):
        d = http.get(url, params)
        if not d:
            break
        for c in d.get("data", []):
            if name_in(name, c.get("name", "")) or name_in(name, c.get("user", {}).get("name", "")):
                keys.append(c["key"])
        nxt = d.get("paging", {}).get("next")
        if not nxt:
            break
        url, params = nxt, None
    for key in dict.fromkeys(keys):
        c = http.get(f"{MIXCLOUD}{key}") or {}
        tracks = []
        for s in c.get("sections", []) or []:
            tr = s.get("track") or {}
            if tr.get("name") and (tr.get("artist") or {}).get("name"):
                tracks.append({"artist": tr["artist"]["name"], "title": tr["name"], "version": None, "label": None})
        if not tracks:
            tracks = parse_block(c.get("description", ""))
        if add_mix(con, "mixcloud", key, c.get("url", f"https://www.mixcloud.com{key}"), c.get("name"),
                   (c.get("created_time") or "")[:10] or None, [name], tracks):
            added += 1
    return added


# ---------------------------------------------------------------- RA podcast
def fetch_ra_podcast(http, con, number, dj_name=None):
    html = http.get(f"https://ra.co/podcast/{number}", as_json=False)
    if not html:
        return 0
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    data = json.loads(m.group(1)) if m else {}
    blob = json.dumps(data)
    tl = re.search(r'"tracklist"\s*:\s*"((?:[^"\\]|\\.)*)"', blob)
    text = json.loads(f'"{tl.group(1)}"') if tl else ""
    text = re.sub(r"<br\s*/?>|</p>", "\n", text)
    artist = dj_name
    if not artist:
        am = re.search(r'"artist"\s*:\s*\{[^{}]*"name"\s*:\s*"([^"]+)"', blob)
        artist = am.group(1) if am else None
    tracks = parse_block(text)
    return 1 if add_mix(con, "ra", str(number), f"https://ra.co/podcast/{number}", f"RA.{number}", None,
                        [artist] if artist else [], tracks) else 0


def fetch_ra_from_mixesdb_links(http, con):
    """RA podcast numbers referenced by ingested MixesDB pages, where MixesDB had no tracklist."""
    n = 0
    for (title,) in con.execute("SELECT title FROM mixes WHERE source='mixesdb' AND title LIKE '%RA.%'"):
        for num in re.findall(r"RA\.(\d{3,4})", title):
            if not con.execute("SELECT 1 FROM mixes WHERE source='ra' AND source_id=?", (num,)).fetchone():
                n += fetch_ra_podcast(http, con, num)
    return n


# ---------------------------------------------------------------- YouTube (official Data API)
YT = "https://www.googleapis.com/youtube/v3"


def fetch_youtube(http, con, name, key=None):
    key = key or os.environ.get("YT_API_KEY")
    if not key:
        return 0
    ids = []
    for q in (f'"{name}" dj set', f'"{name}" mix'):
        d = http.get(f"{YT}/search", {"part": "snippet", "q": q, "type": "video", "maxResults": 25,
                                      "videoDuration": "long", "key": key}) or {}
        ids += [i["id"]["videoId"] for i in d.get("items", []) if name_in(name, i["snippet"]["title"])]
    added = 0
    for vid in dict.fromkeys(ids):
        v = (http.get(f"{YT}/videos", {"part": "snippet", "id": vid, "key": key}) or {}).get("items", [])
        if not v:
            continue
        sn = v[0]["snippet"]
        tracks = parse_block(sn.get("description", ""))
        if not tracks:  # look in comments
            c = http.get(f"{YT}/commentThreads", {"part": "snippet", "videoId": vid, "maxResults": 100,
                                                  "order": "relevance", "textFormat": "plainText", "key": key}) or {}
            best = []
            for it in c.get("items", []):
                parsed = parse_block(it["snippet"]["topLevelComment"]["snippet"].get("textDisplay", ""), min_tracks=4)
                if len(parsed) > len(best):
                    best = parsed
            tracks = best
        if add_mix(con, "youtube", vid, f"https://www.youtube.com/watch?v={vid}", sn.get("title"),
                   sn.get("publishedAt", "")[:10], [name], tracks):
            added += 1
    return added


FETCHERS = {"mixesdb": fetch_mixesdb, "nts": fetch_nts, "mixcloud": fetch_mixcloud, "youtube": fetch_youtube}
