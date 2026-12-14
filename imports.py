"""Paste a link, get a list to dig through.

Discogs: a seller's shop, a user's list, collection or wantlist, a label, an artist, a master (all its
versions) or a single release. These are imported into your library as a "source" you can filter by.
YouTube: a playlist or a channel. These open as a temporary list in the player.
Spotify: a public playlist or an album (spotify.py), saved as a source like Discogs ones.
"""
import re
import threading
import time
import traceback
import urllib.parse

RUNNING = {}            # source id -> True while importing
_enrich_started = False


def parse(url):
    """(kind, ref) for a pasted link, or (None, None)."""
    u = (url or "").strip()
    if not u:
        return None, None
    if not re.match(r"https?://", u):
        u = "https://" + u
    p = urllib.parse.urlparse(u)
    host, path = p.netloc.lower(), urllib.parse.unquote(p.path)
    q = urllib.parse.parse_qs(p.query)
    if "youtube.com" in host or "youtu.be" in host:
        if q.get("list"):
            return "yt_playlist", q["list"][0]
        m = re.match(r"/(@[^/]+|channel/[^/]+|c/[^/]+|user/[^/]+)", path)
        if m:
            return "yt_channel", "https://www.youtube.com/" + m.group(1)
        return None, None
    if "discogs.com" not in host:
        return None, None
    path = re.sub(r"^/[a-z]{2}(?=/)", "", path)          # /fr/release/... etc.
    m = re.match(r"/seller/([^/]+)", path)
    if m:
        return "seller", m.group(1)
    m = re.match(r"/lists/(?:[^/]+/)?(\d+)", path)
    if m:
        return "list", m.group(1)
    m = re.match(r"/user/([^/]+)/(collection|wantlist)", path)
    if m:
        return m.group(2), m.group(1)
    if path.startswith("/mywantlist") or path.startswith("/wantlist"):
        if q.get("user"):
            return "wantlist", q["user"][0]
    m = re.match(r"/(label|artist|master|release)/(\d+)", path)
    if m:
        return m.group(1), m.group(2)
    m = re.match(r"/user/([^/]+)", path)
    if m:
        return "collection", m.group(1)
    return None, None


NAMES = {"seller": "Seller {}", "list": "List {}", "collection": "{}'s collection", "wantlist": "{}'s wantlist",
         "label": "Label {}", "artist": "Artist {}", "master": "Versions of master {}", "release": "Release {}"}


def _artist(a):
    return re.sub(r"\s*\(\d+\)$", "", (a or "").replace("*", "")).strip()


def save_min(c, rid, artist, title, label=None, catno=None, year=None, fmt=None, cover=None):
    rid = str(rid)
    if not c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (rid,)).fetchone():
        try:
            year = int(str(year)[:4]) if year and str(year)[:4].isdigit() and int(str(year)[:4]) > 0 else None
        except ValueError:
            year = None
        c.execute("""INSERT OR IGNORE INTO albums (discogs_release_id, artist, title, label, catalog_number, format,
                     released_year, cover_image_url) VALUES (?,?,?,?,?,?,?,?)""",
                  (rid, _artist(artist) or "Unknown Artist", title or "", _artist(label), catno, fmt, year, cover))
        c.execute("INSERT OR IGNORE INTO dg_release_meta (album_id, origin) VALUES (?, 'import')", (rid,))
    return rid


def _pages(api, path, params, token, key, max_pages=100, progress=None):
    page, pages = 1, 1
    while page <= min(pages, max_pages):
        j = api.get(path, dict(params, page=page, per_page=100), token=token) or {}
        pg = j.get("pagination") or {}
        pages = pg.get("pages", 1)
        if progress:
            progress(pg.get("items"))
        yield from j.get(key) or []
        page += 1


def run(connect, digger, sid, kind, ref):
    """Import one Discogs source in the background, updating its progress row."""
    c = connect()
    api, token = digger.API, digger.setting(c, "discogs_token")
    RUNNING[sid] = True
    n = 0

    def setp(**kw):
        c.execute(f"UPDATE dg_sources SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), sid))
        c.commit()

    def add(rid):
        nonlocal n
        c.execute("INSERT OR IGNORE INTO dg_release_sources (album_id, source_id) VALUES (?,?)", (str(rid), sid))
        n += 1
        if n % 50 == 0:
            setp(done=n)

    def total(t):
        if t:
            setp(total=t)
    try:
        setp(status="running", error=None, done=0)
        if kind == "seller":
            for it in _pages(api, f"/users/{urllib.parse.quote(ref)}/inventory", {"status": "For Sale", "sort": "listed",
                             "sort_order": "desc"}, token, "listings", progress=total):
                r = it.get("release") or {}
                if r.get("id"):
                    add(save_min(c, r["id"], r.get("artist"), r.get("title"), None, r.get("catalog_number"),
                                 r.get("year"), r.get("format"), r.get("thumbnail")))
        elif kind in ("collection", "wantlist"):
            path = f"/users/{urllib.parse.quote(ref)}/collection/folders/0/releases" if kind == "collection" \
                else f"/users/{urllib.parse.quote(ref)}/wants"
            for it in _pages(api, path, {}, token, "releases" if kind == "collection" else "wants", progress=total):
                bi = it.get("basic_information") or {}
                if bi.get("id"):
                    add(digger.save_basic(c, bi))
        elif kind == "list":
            j = api.get(f"/lists/{ref}", token=token) or {}
            if j.get("name"):
                setp(name=f"List: {j['name']}" + (f" (by {j['user']['username']})" if j.get("user") else ""))
            items = j.get("items") or []
            setp(total=len(items))
            for it in items:
                if it.get("type") == "release":
                    art, _, tit = (it.get("display_title") or "").partition(" - ")
                    add(save_min(c, it["id"], art, tit or art, cover=it.get("image_url")))
                elif it.get("type") == "master":
                    m = api.get(f"/masters/{it['id']}", token=token) or {}
                    if m.get("main_release"):
                        art, _, tit = (it.get("display_title") or "").partition(" - ")
                        add(save_min(c, m["main_release"], art, tit or art, year=m.get("year"), cover=it.get("image_url")))
        elif kind == "label":
            j = api.get(f"/labels/{ref}", token=token) or {}
            if j.get("name"):
                setp(name=f"Label: {j['name']}")
            for it in _pages(api, f"/labels/{ref}/releases", {}, token, "releases", progress=total):
                add(save_min(c, it["id"], it.get("artist"), it.get("title"), j.get("name"), it.get("catno"),
                             it.get("year"), it.get("format"), it.get("thumb")))
        elif kind == "artist":
            j = api.get(f"/artists/{ref}", token=token) or {}
            if j.get("name"):
                setp(name=f"Artist: {_artist(j['name'])}")
            for it in _pages(api, f"/artists/{ref}/releases", {"sort": "year"}, token, "releases", progress=total):
                rid = it.get("main_release") if it.get("type") == "master" else it.get("id")
                if rid:
                    add(save_min(c, rid, it.get("artist"), it.get("title"), it.get("label"), None,
                                 it.get("year"), it.get("format"), it.get("thumb")))
        elif kind == "master":
            m = api.get(f"/masters/{ref}", token=token) or {}
            if m.get("title"):
                setp(name=f"Versions: {', '.join(_artist(a.get('name')) for a in m.get('artists') or [])} – {m['title']}")
            for it in _pages(api, f"/masters/{ref}/versions", {}, token, "versions", progress=total):
                add(save_min(c, it["id"], ", ".join(_artist(a.get("name")) for a in m.get("artists") or []), it.get("title"),
                             it.get("label"), it.get("catno"), it.get("released"), it.get("format"), it.get("thumb")))
        elif kind == "release":
            j = api.get(f"/releases/{ref}", token=token)
            if j:
                digger.save_release(c, j)
                setp(name=f"Release: {_artist((j.get('artists') or [{}])[0].get('name'))} – {j.get('title')}")
                add(str(j["id"]))
        setp(status="done", done=n, total=n)
    except Exception as e:
        traceback.print_exc()
        try:
            setp(status="error", error=str(e)[:300], done=n)
        except Exception:
            pass
    finally:
        RUNNING.pop(sid, None)
        c.close()
    start_enrich(connect, digger)


def start(connect, digger, url):
    import spotify
    if spotify.parse(url):                       # a Spotify playlist or album: read straight away, no Discogs needed
        c = connect()
        try:
            return spotify.import_source(c, url)
        finally:
            c.close()
    kind, ref = parse(url)
    if not kind:
        return {"error": "That doesn't look like a Discogs seller, list, collection, wantlist, label, artist, master or "
                         "release link, a YouTube playlist or channel, or a Spotify playlist or album"}
    if kind.startswith("yt_"):
        import altvideo
        try:
            if kind == "yt_playlist":
                info = altvideo._flat(f"https://www.youtube.com/playlist?list={ref}", 500)
                url2 = f"https://www.youtube.com/playlist?list={ref}"
            else:
                info = altvideo._flat(ref + "/videos", 300)
                url2 = ref + "/videos"
        except Exception as e:
            return {"error": f"YouTube wouldn't give that list ({e})"}
        ents = altvideo._entries(info)
        if not ents:
            return {"error": "No videos found there"}
        chan = info.get("channel") or info.get("uploader") or ""
        return {"youtube": True, "kind": "playlist" if kind == "yt_playlist" else "channel",
                "title": info.get("title") or chan or "YouTube", "channel": chan, "entries": ents, "index": -1, "url": url2}
    c = connect()
    try:
        if not digger.setting(c, "discogs_token"):
            return {"error": "Add your Discogs token in Settings first"}
        row = c.execute("SELECT id FROM dg_sources WHERE kind=? AND ref=?", (kind, ref)).fetchone()
        if row:
            sid = row[0]
        else:
            cur = c.execute("INSERT INTO dg_sources (kind, ref, name, status) VALUES (?,?,?, 'queued')",
                            (kind, ref, NAMES[kind].format(ref)))
            sid = cur.lastrowid
        c.commit()
    finally:
        c.close()
    if sid not in RUNNING:
        threading.Thread(target=run, args=(connect, digger, sid, kind, ref), daemon=True).start()
    return {"source": sid, "kind": kind}


def start_enrich(connect, digger):
    """Fill in styles, tracklists and videos for imported records, slowly, so Discogs' rate limit is left
    mostly free for browsing. Records you open get done straight away anyway."""
    global _enrich_started
    if _enrich_started:
        return
    _enrich_started = True

    def loop():
        digger.API.background()
        while True:
            try:
                c = connect()
                rows = c.execute("""SELECT rs.album_id FROM dg_release_sources rs
                                    LEFT JOIN dg_release_meta m ON m.album_id=rs.album_id
                                    WHERE (m.details_at IS NULL)
                                      AND NOT EXISTS (SELECT 1 FROM album_videos v WHERE v.album_id=rs.album_id)
                                    LIMIT 20""").fetchall()
                for (aid,) in rows:
                    try:
                        digger.ensure_details(c, aid)
                        c.execute("""INSERT INTO dg_release_meta (album_id, details_at) VALUES (?, CURRENT_TIMESTAMP)
                                     ON CONFLICT(album_id) DO UPDATE SET details_at=COALESCE(details_at, CURRENT_TIMESTAMP)""", (aid,))
                        c.commit()
                    except Exception:
                        pass
                    time.sleep(3)
                c.close()
                time.sleep(30 if not rows else 1)
            except Exception:
                traceback.print_exc()
                time.sleep(60)
    threading.Thread(target=loop, daemon=True).start()
