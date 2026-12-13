"""When a record's YouTube video can't be played (removed, private, blocked from embedding), look for
another upload of the same track and remember it. Search uses yt-dlp (no API key or quota needed)."""
import json
import re

import names

SCHEMA = """CREATE TABLE IF NOT EXISTS dg_alt_video (
    video_id TEXT PRIMARY KEY, alt_id TEXT, alt_title TEXT, tried TEXT, at DATETIME DEFAULT CURRENT_TIMESTAMP);"""
BAD = re.compile(r"\b(karaoke|reaction|cover|tutorial|remake|instrumental|8d audio|sped up|slowed|nightcore|"
                 r"full album|album mix|dj set|live (?:at|in|from)|megamix|minimix)\b", re.I)


OTHER = {"radio", "edit", "dub", "acapella", "acappella", "instrumental", "reprise", "vip", "bootleg", "rework"}


def _words(s):
    return {w for w in names.norm(s or "").split() if len(w) > 1}


def score(cand, artist, title, mix, seconds):
    t = cand.get("title") or ""
    ch = cand.get("channel") or cand.get("uploader") or ""
    tw, want_t, want_a, want_m = _words(t + " " + ch), _words(title), _words(artist), _words(mix) - {"original", "mix", "version"}
    if not want_t:
        return -1
    s = len(want_t & tw) / len(want_t) * 3                          # the song title has to be there
    if want_a:
        s += len(want_a & tw) / len(want_a) * 2                      # and the artist (title or channel)
    if want_m:
        s += len(want_m & tw) / len(want_m) * 1.5                    # and the mix, if it's a named one
    d = cand.get("duration")
    if seconds and d:
        off = abs(d - seconds) / max(seconds, 1)
        s += 1.5 if off < 0.04 else 0.8 if off < 0.12 else -1.5 if off > 0.35 else 0
    elif d and (d < 60 or d > 20 * 60):
        s -= 2
    if BAD.search(t) and not BAD.search(title + " " + mix):
        s -= 3
    other = OTHER & (_words(t) - _words(title + " " + mix))      # a different version of the track
    if other:
        s -= 2
    return s


def search(query, n=8):
    import verify
    yt_dlp = verify.tools()["yt_dlp"]
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}) as y:
        info = y.extract_info(f"ytsearch{n}:{query}", download=False)
    out = []
    for e in (info or {}).get("entries") or []:
        if e and e.get("id"):
            out.append({"id": e["id"], "title": e.get("title") or "", "duration": e.get("duration"),
                        "channel": e.get("channel") or e.get("uploader") or ""})
    return out


def find(c, album_id, video_id, exclude=(), searcher=search):
    """Best other upload of this track, or None. Remembers the answer (and what didn't work)."""
    c.executescript(SCHEMA)
    lab = c.execute("SELECT artist, title, seconds FROM dg_video_label WHERE album_id=? AND video_id=?",
                    (album_id, video_id)).fetchone()
    a = c.execute("SELECT artist FROM albums WHERE discogs_release_id=?", (album_id,)).fetchone()
    yt = c.execute("SELECT title FROM youtube_videos WHERE id=?", (video_id,)).fetchone()
    artist = (lab[0] if lab and lab[0] else (a[0] if a else "")) or ""
    artist = re.sub(r"\s*\(\d+\)$", "", artist.replace("*", ""))
    full = (lab[1] if lab and lab[1] else (yt[0] if yt else "")) or ""
    base, mix = names.base_mix(full)
    seconds = lab[2] if lab and lab[2] else None
    row = c.execute("SELECT tried FROM dg_alt_video WHERE video_id=?", (video_id,)).fetchone()
    tried = set(json.loads(row[0])) if row and row[0] else set()
    tried |= set(exclude) | {video_id}
    dead = {r[0] for r in c.execute("SELECT video_id FROM dg_video_state WHERE dead=1")}
    best, fails, qs = None, 0, [f"{artist} {base} {mix}".strip(), f"{artist} {base}".strip(), f"{base} {mix}".strip()]
    for q in qs:
        try:
            cands = searcher(q)
        except Exception:
            cands, fails = [], fails + 1
        ranked = sorted(((score(x, artist, base, mix, seconds), x) for x in cands
                         if x["id"] not in tried and x["id"] not in dead), key=lambda p: -p[0])
        if ranked and ranked[0][0] >= 4.5:
            best = ranked[0][1]
            break
    find.failed = not best and fails == len(qs)      # YouTube didn't answer at all: not the same as "not there"
    if find.failed:
        return None
    if best:
        c.execute("INSERT OR REPLACE INTO dg_alt_video (video_id, alt_id, alt_title, tried) VALUES (?,?,?,?)",
                  (video_id, best["id"], best["title"], json.dumps(sorted(tried))))
    else:
        c.execute("INSERT OR REPLACE INTO dg_alt_video (video_id, alt_id, alt_title, tried) VALUES (?,NULL,NULL,?)",
                  (video_id, json.dumps(sorted(tried))))
    c.commit()
    return best


def known(c, album_id):
    try:
        return {r[0]: (r[1], r[2]) for r in c.execute(
            """SELECT a.video_id, a.alt_id, a.alt_title FROM dg_alt_video a JOIN album_videos v ON v.video_id=a.video_id
               WHERE v.album_id=? AND a.alt_id IS NOT NULL""", (album_id,))}
    except Exception:
        return {}


def searched(c, album_id):
    try:
        # "looked, nothing there" only counts for 3 days: new uploads appear, and a search can come back short
        return {r[0] for r in c.execute("""SELECT a.video_id FROM dg_alt_video a JOIN album_videos v ON v.video_id=a.video_id
                                           WHERE v.album_id=? AND (a.alt_id IS NOT NULL OR a.at > datetime('now', '-3 days'))""", (album_id,))}
    except Exception:
        return set()


# ------------------------------------------------------------------ records with no videos on Discogs

SCHEMA_FOUND = """CREATE TABLE IF NOT EXISTS dg_found_video (video_id TEXT, album_id TEXT, position TEXT,
                      PRIMARY KEY (album_id, video_id));
CREATE TABLE IF NOT EXISTS dg_video_search (album_id TEXT PRIMARY KEY, found INTEGER, at DATETIME DEFAULT CURRENT_TIMESTAMP);"""


def _secs(d):
    try:
        p = [int(x) for x in str(d or "").split(":")]
        return p[0] * 60 + p[1] if len(p) == 2 else p[0] * 3600 + p[1] * 60 + p[2] if len(p) == 3 else None
    except (ValueError, IndexError):
        return None


def find_for_release(c, album_id, searcher=search, max_tracks=12):
    """Search YouTube for each track of a record that has no videos on Discogs; add the good matches
    to the record (marked as found by search). Returns how many tracks were found."""
    from concurrent.futures import ThreadPoolExecutor
    c.executescript(SCHEMA_FOUND)
    a = c.execute("SELECT artist, title FROM albums WHERE discogs_release_id=?", (album_id,)).fetchone()
    if not a:
        return 0
    rel_artist = re.sub(r"\s*\(\d+\)$", "", (a[0] or "").replace("*", ""))
    various = rel_artist.lower() in ("various", "various artists", "unknown artist")
    extra = {r[0]: r[1] for r in c.execute("SELECT position, artist FROM dg_track_extra WHERE album_id=?", (album_id,))}
    tracks = [(r[0], r[1], _secs(r[2])) for r in c.execute(
        "SELECT position, title, duration FROM tracks WHERE album_id=? ORDER BY id", (album_id,))][:max_tracks]
    if not tracks:                                   # no tracklist: try the record title itself
        tracks = [("", a[1], None)]

    def one(t):
        pos, title, secs = t
        artist = re.sub(r"\s*\(\d+\)$", "", (extra.get(pos) or ("" if various else rel_artist)).replace("*", ""))
        base, mix = names.base_mix(title)
        try:
            cands = searcher(f"{artist} {base} {mix}".strip())
        except Exception:
            return None
        ranked = sorted(((score(x, artist, base, mix, secs), x) for x in cands), key=lambda p: -p[0])
        if ranked and ranked[0][0] >= (5.0 if not artist else 4.5):
            return pos, title, artist, secs, ranked[0][1]
        return None

    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(one, tracks))
    found, used = 0, set()
    for k, r in enumerate(results):
        if not r or r[4]["id"] in used:
            continue
        pos, title, artist, secs, v = r
        used.add(v["id"])
        c.execute("INSERT OR IGNORE INTO youtube_videos (id, title, url) VALUES (?,?,?)",
                  (v["id"], v["title"], f"https://www.youtube.com/watch?v={v['id']}"))
        c.execute("INSERT OR IGNORE INTO album_videos (album_id, video_id, order_index) VALUES (?,?,?)", (album_id, v["id"], k))
        c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)",
                  (album_id, v["id"], artist or rel_artist, title, pos or None, secs, "search"))
        c.execute("INSERT OR REPLACE INTO dg_found_video VALUES (?,?,?)", (v["id"], album_id, pos))
        found += 1
    c.execute("INSERT OR REPLACE INTO dg_video_search (album_id, found) VALUES (?,?)", (album_id, found))
    c.commit()
    return found


# ------------------------------------------------------------------ the playing video's playlist / channel

_CTX = {}


def _flat(url, limit=None):
    import verify
    yt_dlp = verify.tools()["yt_dlp"]
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    if limit:
        opts["playlistend"] = limit
    with yt_dlp.YoutubeDL(opts) as y:
        return y.extract_info(url, download=False) or {}


def _entries(info):
    out = []
    for e in info.get("entries") or []:
        if e and e.get("id") and len(e["id"]) == 11:
            out.append({"id": e["id"], "title": e.get("title") or "", "duration": e.get("duration"),
                        "channel": e.get("channel") or e.get("uploader") or ""})
    return out


_STATUS = {}


def yt_status(video_id):
    """Ask YouTube directly whether a video exists and may be embedded (its oEmbed answer), independent of
    the player in the page: "ok", "no_embed" (owner turned embedding off), "gone" (removed/private) or "unknown"."""
    import time as _t
    import urllib.error
    import urllib.parse
    import urllib.request
    hit = _STATUS.get(video_id)
    if hit and _t.time() - hit[1] < 3600:
        return hit[0]
    u = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}")
    try:
        urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=10).read()
        st = "ok"
    except urllib.error.HTTPError as e:
        st = {401: "no_embed", 403: "no_embed", 404: "gone", 400: "gone"}.get(e.code, "unknown")
    except Exception:
        st = "unknown"
    if st != "unknown":
        _STATUS[video_id] = (st, _t.time())
    return st


def context(video_id, max_playlists=25):
    """The uploader's playlist this video is in (first one found), else the uploader's channel uploads.
    Returns {kind, title, channel, entries:[{id,title,duration}], index} or {error}."""
    if video_id in _CTX:
        return _CTX[video_id]
    import json as _json
    import urllib.parse
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor
    try:
        u = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}")
        meta = _json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=15).read())
    except Exception as e:
        return {"error": f"couldn't look up this video's channel ({e})"}
    channel, curl = meta.get("author_name") or "", (meta.get("author_url") or "").rstrip("/")
    if not curl:
        return {"error": "YouTube didn't say who uploaded this video"}
    try:
        lists = [e for e in (_flat(curl + "/playlists", max_playlists).get("entries") or []) if e and e.get("id")][:max_playlists]
    except Exception:
        lists = []

    def check(pl):
        try:
            ents = _entries(_flat(f"https://www.youtube.com/playlist?list={pl['id']}", 500))
        except Exception:
            return None
        ids = [e["id"] for e in ents]
        return (pl, ents, ids.index(video_id)) if video_id in ids else None

    hit = None
    with ThreadPoolExecutor(4) as ex:
        for r in ex.map(check, lists):
            if r and not hit:
                hit = r
    if hit:
        pl, ents, idx = hit
        res = {"kind": "playlist", "title": pl.get("title") or "Playlist", "channel": channel, "entries": ents, "index": idx,
               "url": f"https://www.youtube.com/playlist?list={pl['id']}"}
    else:
        try:
            ents = _entries(_flat(curl + "/videos", 300))
        except Exception as e:
            return {"error": f"couldn't read {channel}'s uploads ({e})"}
        ids = [e["id"] for e in ents]
        res = {"kind": "channel", "title": f"{channel} — uploads", "channel": channel, "entries": ents,
               "index": ids.index(video_id) if video_id in ids else -1, "url": curl + "/videos"}
    if not res["entries"]:
        return {"error": "nothing found on that channel"}
    _CTX[video_id] = res
    return res
