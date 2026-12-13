"""Internet Archive mode: search archive.org's audio by subject tags, text, artist, year and collection,
play its files and download them straight from the Archive (no Soulseek needed).

Uses the Archive's public APIs (advancedsearch and metadata), which need no account. Records are kept in
your library as "ia:<identifier>" and tracks as "ia:<12 hex>", so likes, history, levelling and the
Downloads list work for them as for everything else.
"""
import hashlib
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "Digger/1.0 (personal record-digging app)"
SCHEMA = """CREATE TABLE IF NOT EXISTS dg_ia_album (album_id TEXT PRIMARY KEY, identifier TEXT, subjects TEXT,
                collection TEXT, fetched_at REAL);
            CREATE TABLE IF NOT EXISTS dg_ia_track (track_id TEXT PRIMARY KEY, identifier TEXT, stream TEXT,
                best TEXT, best_format TEXT, best_size INTEGER);"""
# Not music: left out unless you pick a collection yourself
SPOKEN = ["librivoxaudio", "podcasts", "audio_bookspoetry", "oldtimeradio", "radioprograms", "audio_religion",
          "audio_news", "audio_tech", "audio_foreign", "audio_podcast", "radio-aporee-maps"]
SORTS = {"downloads": "downloads desc", "new": "addeddate desc", "old": "date asc", "newest": "date desc"}
LOSSLESS = {"Flac", "24bit Flac", "WAVE", "AIFF", "Apple Lossless Audio"}
LOSSY = {"VBR MP3", "MP3", "128Kbps MP3", "64Kbps MP3", "Ogg Vorbis"}
PLAYABLE = {"VBR MP3", "MP3", "128Kbps MP3", "64Kbps MP3", "Ogg Vorbis"}
AUDIO = LOSSLESS | LOSSY | {"Shorten"}
MAX_TRACKS = 300
_lock = threading.Lock()


def _get(url, timeout=30):
    r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout)
    return json.loads(r.read())


def _quote(s):
    return '"' + str(s).replace('\\', ' ').replace('"', ' ').strip() + '"'


def _year(s):
    m = re.search(r"(1[89]|20)\d\d", str(s or ""))
    return int(m.group(0)) if m else None


def _first(x):
    if isinstance(x, list):
        return x[0] if x else ""
    return x or ""


def cover(identifier):
    return f"https://archive.org/services/img/{urllib.parse.quote(identifier)}"


def page_url(identifier):
    return f"https://archive.org/details/{urllib.parse.quote(identifier)}"


def file_url(identifier, name):
    return f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(name)}"


def search(c, tags=(), q="", artist="", year_from="", year_to="", collection="", sort="downloads", page=1,
           notags=(), rows=50):
    """One page of archive.org audio, saved to the library as basic records."""
    parts = ["mediatype:audio"]
    for t in tags:
        parts.append(f"subject:{_quote(t)}")
    for t in notags:
        parts.append(f"-subject:{_quote(t)}")
    if artist:
        parts.append(f"creator:{_quote(artist)}")
    if year_from or year_to:
        parts.append(f"year:[{year_from or 1800} TO {year_to or 2100}]")
    if collection:
        parts.append(f"collection:{_quote(collection)}")
    else:
        parts.append("-collection:(" + " OR ".join(SPOKEN) + ")")
    if q:
        parts.append(f"({q})")
    params = [("q", " AND ".join(parts)), ("rows", rows), ("page", max(1, int(page))), ("output", "json")]
    for f in ("identifier", "title", "creator", "year", "date", "subject", "collection", "downloads"):
        params.append(("fl[]", f))
    params.append(("sort[]", SORTS.get(sort, SORTS["downloads"])))
    j = _get("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(params))
    resp = j.get("response") or {}
    total = resp.get("numFound", 0)
    items = []
    for d in resp.get("docs") or []:
        ident = d.get("identifier")
        if not ident:
            continue
        aid = f"ia:{ident}"
        artist_ = _first(d.get("creator"))
        title = _first(d.get("title")) or ident
        year = _year(d.get("year") or d.get("date"))
        colls = d.get("collection") if isinstance(d.get("collection"), list) else [d.get("collection") or ""]
        coll = next((x for x in colls if x and not x.startswith("fav-")), "")
        subjects = d.get("subject") if isinstance(d.get("subject"), list) else \
            [s.strip() for s in re.split(r"[;,]", d.get("subject") or "") if s.strip()]
        with _lock:
            c.execute("""INSERT INTO albums (discogs_release_id, artist, title, label, released_year, cover_image_url, format)
                         VALUES (?,?,?,?,?,?,?) ON CONFLICT(discogs_release_id) DO NOTHING""",
                      (aid, artist_, title, coll, year, cover(ident), "Internet Archive"))
            c.execute("""INSERT INTO dg_ia_album (album_id, identifier, subjects, collection) VALUES (?,?,?,?)
                         ON CONFLICT(album_id) DO UPDATE SET subjects=excluded.subjects, collection=excluded.collection""",
                      (aid, ident, json.dumps(subjects[:40]), coll))
            c.execute("INSERT OR IGNORE INTO dg_release_meta (album_id, origin) VALUES (?, 'archive')", (aid,))
        items.append({"id": aid, "artist": artist_, "title": title, "label": coll, "catno": "", "year": year,
                      "country": "", "cover": cover(ident), "styles": subjects[:8], "nvideos": 0,
                      "downloads": d.get("downloads"), "archive": page_url(ident)})
    c.commit()
    return {"items": items, "total": total, "pages": max(1, math.ceil(total / rows)), "page": int(page)}


def _secs(x):
    if x in (None, ""):
        return None
    try:
        if ":" in str(x):
            p = [float(v) for v in str(x).split(":")]
            return int(p[-1] + 60 * p[-2] + (3600 * p[-3] if len(p) > 2 else 0))
        return int(float(x))
    except ValueError:
        return None


def _tnum(f):
    m = re.match(r"\d+", str(f.get("track") or ""))
    return int(m.group(0)) if m else None


def tracks_of(meta):
    """The item's tracks: one per original audio file, with what to stream and what to download."""
    files = meta.get("files") or []
    derived = {}
    for f in files:
        if f.get("source") == "derivative" and f.get("original") and f.get("format") in AUDIO:
            derived.setdefault(f["original"], []).append(f)
    originals = [f for f in files if f.get("source") == "original" and f.get("format") in AUDIO]
    if not originals:                       # some items only list derivatives: use the MP3s as the tracks
        originals = [f for f in files if f.get("format") in PLAYABLE]
    # an MP3 that's just an uploaded copy of a FLAC original (same stem) isn't a separate track
    stems = {}
    for f in originals:
        stems.setdefault(os.path.splitext(f["name"])[0].lower(), []).append(f)
    keep = []
    for group in stems.values():
        group.sort(key=lambda f: (f.get("format") not in LOSSLESS, f.get("format") not in PLAYABLE))
        keep.append((group[0], group[1:]))
    out = []
    for f, same in keep:
        family = [f] + same + derived.get(f["name"], [])
        for g in same:
            family += derived.get(g["name"], [])
        stream = next((g for fmt in ("VBR MP3", "MP3", "128Kbps MP3", "Ogg Vorbis", "64Kbps MP3")
                       for g in family if g.get("format") == fmt), None)
        best = next((g for fmt in ("24bit Flac", "Flac", "WAVE", "AIFF", "Apple Lossless Audio", "VBR MP3", "MP3",
                                   "128Kbps MP3", "Ogg Vorbis", "Shorten", "64Kbps MP3")
                     for g in family if g.get("format") == fmt), None)
        if best and best.get("format") == "Shorten":       # .shn: prefer its FLAC copy if the Archive made one
            best = next((g for g in family if g.get("format") in ("Flac", "24bit Flac")), best)
        if not stream and best and best.get("format") in ("Flac", "WAVE"):
            stream = best                    # browsers play FLAC and WAV directly
        if not stream:
            continue
        title = (f.get("title") or "").strip() or re.sub(r"[_]+", " ", os.path.splitext(os.path.basename(f["name"]))[0])
        out.append({"name": f["name"], "title": title, "artist": (f.get("creator") or f.get("artist") or "").strip(),
                    "track": _tnum(f), "seconds": _secs(f.get("length") or (stream or {}).get("length")),
                    "stream": stream["name"], "best": best["name"] if best else stream["name"],
                    "best_format": (best or stream).get("format"), "best_size": int((best or stream).get("size") or 0)})
    out.sort(key=lambda t: (t["track"] is None, t["track"] or 0, t["name"].lower()))
    return out[:MAX_TRACKS]


def track_id(identifier, name):
    return "ia:" + hashlib.sha1(f"{identifier}/{name}".encode()).hexdigest()[:12]


def refresh(c, aid, force=False):
    """Read the item's file list and store its tracks as the record's 'videos'."""
    row = c.execute("SELECT identifier, fetched_at FROM dg_ia_album WHERE album_id=?", (aid,)).fetchone()
    ident = row[0] if row else aid[3:]
    if row and row[1] and not force and c.execute("SELECT 1 FROM album_videos WHERE album_id=?", (aid,)).fetchone():
        return
    meta = _get(f"https://archive.org/metadata/{urllib.parse.quote(ident)}")
    if not meta or not meta.get("files"):
        raise RuntimeError("the Archive has no files for this item (it may be dark or removed)")
    md = meta.get("metadata") or {}
    artist = _first(md.get("creator"))
    title = _first(md.get("title")) or ident
    year = _year(_first(md.get("year")) or _first(md.get("date")))
    subj = md.get("subject")
    subjects = subj if isinstance(subj, list) else [s.strip() for s in re.split(r"[;,]", subj or "") if s.strip()]
    colls = md.get("collection") if isinstance(md.get("collection"), list) else [md.get("collection") or ""]
    coll = next((x for x in colls if x and not x.startswith("fav-")), "")
    tracks = tracks_of(meta)
    with _lock:
        c.execute("""INSERT INTO albums (discogs_release_id, artist, title, label, released_year, cover_image_url, format)
                     VALUES (?,?,?,?,?,?,?) ON CONFLICT(discogs_release_id) DO UPDATE SET artist=excluded.artist,
                     title=excluded.title, label=excluded.label, released_year=COALESCE(excluded.released_year, released_year)""",
                  (aid, artist, title, coll, year, cover(ident), "Internet Archive"))
        c.execute("""INSERT INTO dg_ia_album (album_id, identifier, subjects, collection, fetched_at) VALUES (?,?,?,?,?)
                     ON CONFLICT(album_id) DO UPDATE SET subjects=excluded.subjects, collection=excluded.collection,
                     fetched_at=excluded.fetched_at""", (aid, ident, json.dumps(subjects[:40]), coll, time.time()))
        for k, t in enumerate(tracks):
            vid = track_id(ident, t["name"])
            c.execute("""INSERT INTO dg_ia_track (track_id, identifier, stream, best, best_format, best_size) VALUES (?,?,?,?,?,?)
                         ON CONFLICT(track_id) DO UPDATE SET stream=excluded.stream, best=excluded.best,
                         best_format=excluded.best_format, best_size=excluded.best_size""",
                      (vid, ident, t["stream"], t["best"], t["best_format"], t["best_size"]))
            c.execute("INSERT INTO youtube_videos (id, title, url) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title",
                      (vid, t["title"], file_url(ident, t["stream"])))
            c.execute("INSERT OR IGNORE INTO album_videos (album_id, video_id, order_index) VALUES (?,?,?)", (aid, vid, k))
            c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)",
                      (aid, vid, t["artist"] or artist, t["title"], str(t["track"] or k + 1), t["seconds"], "archive"))
        c.execute("""INSERT INTO dg_release_meta (album_id, details_at, has_videos, origin) VALUES (?, CURRENT_TIMESTAMP, ?, 'archive')
                     ON CONFLICT(album_id) DO UPDATE SET details_at=CURRENT_TIMESTAMP, has_videos=excluded.has_videos""",
                  (aid, 1 if tracks else 0))
        c.commit()


def info_of(c, aid):
    r = c.execute("SELECT subjects, identifier FROM dg_ia_album WHERE album_id=?", (aid,)).fetchone()
    subjects = json.loads(r[0]) if r and r[0] else []
    ident = r[1] if r else aid[3:]
    return subjects, page_url(ident)


def track(c, vid):
    r = c.execute("SELECT identifier, stream, best, best_format, best_size FROM dg_ia_track WHERE track_id=?", (vid,)).fetchone()
    if not r:
        return None
    return {"identifier": r[0], "stream": r[1], "best": r[2], "best_format": r[3], "best_size": r[4] or 0,
            "stream_url": file_url(r[0], r[1]), "best_url": file_url(r[0], r[2])}


def stream_url(c, vid):
    t = track(c, vid)
    return t["stream_url"] if t else None


def download(url, dest, progress=None):
    """Save a file from the Archive, reporting progress (0-100) now and then."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as out:
        size = int(r.headers.get("Content-Length") or 0)
        got, last = 0, 0
        while True:
            chunk = r.read(1 << 18)
            if not chunk:
                break
            out.write(chunk)
            got += len(chunk)
            if progress and size and time.time() - last > 1:
                last = time.time()
                progress(100 * got / size)
    if got < 1000:
        raise RuntimeError("the Archive sent an empty file")
    return dest


def proxy(handler, c, vid):
    """Pass an Archive file through Digger (so auto gain can work on it), with seeking."""
    url = stream_url(c, vid)
    if not url:
        handler.send_response(404)
        handler.end_headers()
        return
    h = {"User-Agent": UA}
    if handler.headers.get("Range"):
        h["Range"] = handler.headers["Range"]
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)
    except urllib.error.HTTPError as e:
        handler.send_response(e.code)
        handler.end_headers()
        return
    handler.send_response(r.status)
    for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
        if r.headers.get(k):
            handler.send_header(k, r.headers[k])
    if not r.headers.get("Accept-Ranges"):
        handler.send_header("Accept-Ranges", "bytes")
    handler.end_headers()
    try:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            handler.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError):
        pass
