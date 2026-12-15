"""Bandcamp mode: browse Bandcamp's Discover by tags, format and sort, and play its streams.

Bandcamp has no official API for this. Digger asks the same things the bandcamp.com/discover page does
(a JSON endpoint) and reads album pages the way a browser sees them. If Bandcamp changes those, this mode
stops working but nothing else is affected.

Records are kept in your library with ids like "bc:a123" (album) and tracks "bc:456", so likes, history and
Soulseek downloads work for them too.
"""
import html as htmlmod
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0 Safari/537.36")
SORTS = {"top": "top", "new": "new", "rand": "rand"}
FORMATS = {"": 0, "all": 0, "digital": 1, "vinyl": 2, "cd": 3, "cassette": 4}
SCHEMA = """CREATE TABLE IF NOT EXISTS dg_bc_album (album_id TEXT PRIMARY KEY, url TEXT, tags TEXT, fetched_at REAL);"""


def _schema(c):
    c.executescript(SCHEMA)
    if "band_id" not in [r[1] for r in c.execute("PRAGMA table_info(dg_bc_album)")]:
        c.execute("ALTER TABLE dg_bc_album ADD COLUMN band_id INTEGER")
STREAMS = {}            # track id -> (stream url, time fetched, album id)
_lock = threading.Lock()


def norm_tag(t):
    t = (t or "").strip().lower()
    t = re.sub(r"[&+]", " and ", t)
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t


def _req(url, data=None, timeout=25):
    h = {"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9", "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
    body = None
    if data is not None:
        h.update({"Content-Type": "application/json", "Origin": "https://bandcamp.com",
                  "Referer": "https://bandcamp.com/discover"})
        body = json.dumps(data).encode()
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=timeout)
        out = r.read()
        t = re.search(rb"<title[^>]*>(.*?)</title>", out[:20000], re.S | re.I)
        _req.last = f"HTTP {r.status} from {r.geturl()[:60]}: " + (t.group(1).decode("utf-8", "replace").strip()[:80] if t else (out[:60].decode("utf-8", "replace").strip() or "empty"))
    except urllib.error.HTTPError as e:
        out = b""
        _req.last = f"HTTP {e.code}"
        if e.code not in (403, 429, 503):
            raise
    if data is None and b"data-tralbum" in out:            # an album page with its track data
        return out
    if data is not None and out.lstrip()[:1] in (b"{", b"["):
        return out
    # Bandcamp sometimes answers Python with an empty or challenge page: ask again the way Chrome does
    try:
        from curl_cffi import requests as creq
    except ImportError:
        try:
            import downloads
            downloads.ensure("curl_cffi", "curl_cffi")
            from curl_cffi import requests as creq
        except Exception:
            creq = None
    if creq:
        # the Mac's own proxy settings (a VPN or a network that needs one): urllib follows them, curl doesn't by itself
        px = urllib.request.getproxies()
        if px.get("https") or px.get("http"):
            kw0 = {"proxies": {"https": px.get("https") or px.get("http"), "http": px.get("http") or px.get("https")}}
        else:
            kw0 = {}

        def pinned():
            # curl's own resolver can read a stale /etc/resolv.conf on a Mac and dial a dead address, while Python
            # (and the browser) ask the system: hand curl the address the system gives
            import socket
            host = urllib.parse.urlsplit(url).hostname
            try:
                ip = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
            except OSError:
                return {}
            from curl_cffi import CurlOpt
            return {CurlOpt.RESOLVE: [f"{host}:443:{ip}"], CurlOpt.IPRESOLVE: 1}

        def go(method, **kw):
            kw.update(kw0)
            # a connection that hangs is often a broken IPv6 route (the browser quietly falls back): retry on IPv4
            try:
                return creq.request(method, url, impersonate="chrome", timeout=timeout, curl_options=pinned() or None, **kw)
            except Exception as e:
                if "timed out" not in str(e).lower() and "(28)" not in str(e):
                    raise
                from curl_cffi import CurlOpt
                try:
                    return creq.request(method, url, impersonate="chrome", timeout=timeout,
                                        curl_options={CurlOpt.IPRESOLVE: 1}, **kw)
                except Exception:
                    raise RuntimeError(f"Bandcamp isn't answering Digger right now (it said {getattr(_req, 'last', 'nothing')}, "
                                       f"then didn't connect{' through your proxy' if kw0 else ''}). Try again later") from None
        if data is None:                                   # a page (an album): Bandcamp turned Python away
            r2 = go("GET")
            if r2.status_code == 200 and r2.content:
                return r2.content
            if r2.status_code == 429:
                raise RuntimeError("Bandcamp is limiting how fast Digger can open pages - try again in a minute")
            out = r2.content
        else:
            r2 = go("POST", json=data, headers={"Origin": "https://bandcamp.com", "Referer": "https://bandcamp.com/discover"})
            if r2.content.lstrip()[:1] in (b"{", b"["):
                return r2.content
            out = r2.content
    snippet = out[:120].decode("utf-8", "replace").strip() or "an empty answer"
    raise RuntimeError(f"Bandcamp didn't send results ({snippet})")


def _art(image_id, size=9):
    return f"https://f4.bcbits.com/img/a{image_id}_{size}.jpg" if image_id else None


def _year(d):
    m = re.search(r"(19|20)\d\d", d or "")
    return int(m.group(0)) if m else None


def discover(c, tags, sort="top", fmt="", cursor="*", size=60):
    """One page of Bandcamp Discover results, saved to the library as basic records."""
    body = {"category_id": FORMATS.get((fmt or "").lower(), 0), "tag_norm_names": [norm_tag(t) for t in tags if t],
            "geoname_id": 0, "slice": SORTS.get(sort, "top"), "time_facet_id": None, "cursor": cursor or "*",
            "size": size, "include_result_types": ["a", "s"]}
    # each page is remembered for two weeks, so the same search carries on where it was
    c.execute("CREATE TABLE IF NOT EXISTS dg_live_cache (key TEXT PRIMARY KEY, data TEXT, at REAL)")
    ckey = "bc:" + json.dumps(body, sort_keys=True)
    hit = c.execute("SELECT data FROM dg_live_cache WHERE key=? AND at > ?", (ckey, time.time() - 14 * 86400)).fetchone()
    if hit:
        j = json.loads(hit[0])
    else:
        j = json.loads(_req("https://bandcamp.com/api/discover/1/discover_web", body))
        if j.get("results"):
            c.execute("INSERT OR REPLACE INTO dg_live_cache VALUES (?,?,?)", (ckey, json.dumps(j), time.time()))
    items = []
    for r in j.get("results") or []:
        url = (r.get("itemUrl") or "").split("?")[0]
        if not url:
            continue
        aid = f"bc:{'t' if '/track/' in url else 'a'}{r['itemId']}"
        artist = r.get("albumArtist") or r.get("bandName") or ""
        label = r.get("bandName") if r.get("albumArtist") and r.get("albumArtist") != r.get("bandName") else ""
        cover = _art((r.get("primaryImage") or {}).get("imageId"), 9)
        fmts = sorted({p.get("format") for p in r.get("packageInfo") or [] if p.get("format") in ("vinyl", "cd", "cassette")})
        year = _year(r.get("releaseDate"))
        c.execute("""INSERT INTO albums (discogs_release_id, artist, title, label, released_year, cover_image_url, format, country)
                     VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(discogs_release_id) DO UPDATE SET
                     cover_image_url=COALESCE(excluded.cover_image_url, cover_image_url)""",
                  (aid, artist, r.get("title") or "", label, year, cover,
                   ", ".join(["Bandcamp"] + [f.capitalize() for f in fmts]), r.get("bandLocation")))
        c.execute("""INSERT INTO dg_bc_album (album_id, url, band_id) VALUES (?,?,?)
                     ON CONFLICT(album_id) DO UPDATE SET band_id=COALESCE(excluded.band_id, band_id)""", (aid, url, r.get("bandId")))
        c.execute("INSERT OR IGNORE INTO dg_release_meta (album_id, origin) VALUES (?, 'bandcamp')", (aid,))
        items.append({"id": aid, "artist": artist, "title": r.get("title") or "", "label": label,
                      "catno": "", "year": year, "country": r.get("bandLocation") or "", "cover": cover,
                      "styles": [], "nvideos": r.get("trackCount") or (1 if "/track/" in url else 0),
                      "bc_formats": fmts, "bandcamp": url})
    c.commit()
    return {"items": items, "total": j.get("resultCount") or len(items), "cursor": j.get("cursor")}


def related_tags(tags):
    try:
        j = json.loads(_req("https://bandcamp.com/api/tag_search/2/related_tags",
                            {"tag_names": [norm_tag(t) for t in tags if t], "combo": len(tags) > 1, "size": 20}))
        out, asked = [], {norm_tag(t) for t in tags}

        def walk(x):                     # the answer's shape isn't documented: collect every tag-like entry
            if isinstance(x, dict):
                n = x.get("name")
                if isinstance(n, str) and (x.get("norm_name") or x.get("id")) and norm_tag(n) not in asked and n not in out:
                    out.append(n)
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(j)
        return out[:30]
    except Exception:
        return []


def _album_page(url):
    page = _req(url).decode("utf-8", "ignore")
    m = re.search(r'data-tralbum="([^"]+)"', page)
    if not m:
        raise RuntimeError("Bandcamp page didn't have its usual track data")
    t = json.loads(htmlmod.unescape(m.group(1)))
    ld = {}
    m = re.search(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)
    if m:
        try:
            ld = json.loads(m.group(1))
        except ValueError:
            pass
    return t, ld


def _album_api(band_id, aid):
    """The release from Bandcamp's app API (its album pages now turn Digger away), in the album page's shape."""
    kind, tid = aid[3], aid[4:]
    # POSTed like Discover (a GET from Python gets turned away)
    d = json.loads(_req("https://bandcamp.com/api/mobile/25/tralbum_details",
                        {"band_id": int(band_id), "tralbum_id": int(tid), "tralbum_type": kind}))
    if d.get("error"):
        raise RuntimeError("Bandcamp: " + str(d.get("error_message") or "couldn't load this release"))
    t = {"artist": d.get("tralbum_artist") or (d.get("band") or {}).get("name") or "", "art_id": d.get("art_id"),
         "current": {"title": d.get("title") or "", "release_date": str(d.get("release_date") or "")},
         "trackinfo": [{"id": tr.get("track_id"), "title": tr.get("title") or "", "artist": tr.get("band_name") if tr.get("band_name") != d.get("tralbum_artist") else None,
                        "file": {"mp3-128": (tr.get("streaming_url") or {}).get("mp3-128")} if tr.get("is_streamable", True) else {},
                        "duration": tr.get("duration"), "track_num": tr.get("track_num"), "title_link": tr.get("track_url") or ""}
                       for tr in d.get("tracks") or []]}
    ld = {"keywords": [x.get("name") for x in d.get("tags") or [] if x.get("name")],
          "publisher": {"name": d.get("label") or (d.get("band") or {}).get("name") or ""}}
    if isinstance(d.get("release_date"), (int, float)):
        t["current"]["release_date"] = time.strftime("%Y", time.gmtime(d["release_date"]))
    return t, ld


def refresh(c, aid, force=False):
    """Read the album page: tracks (with fresh stream links), tags, label, date. Stores the tracks as the
    record's 'videos' so the rest of Digger (likes, downloads, history) works as usual."""
    row = c.execute("SELECT url, fetched_at, band_id FROM dg_bc_album WHERE album_id=?", (aid,)).fetchone()
    if not row:
        raise RuntimeError("Digger doesn't know this Bandcamp release's page")
    url = row[0]
    have = c.execute("SELECT 1 FROM album_videos WHERE album_id=?", (aid,)).fetchone()
    fresh_streams = all(v and time.time() - v[1] < 300 for k, v in STREAMS.items() if v[2] == aid) and \
        any(v[2] == aid for v in STREAMS.values())
    if have and fresh_streams and not force:
        return
    if row[2]:
        t, ld = _album_api(row[2], aid)
    else:
        t, ld = _album_page(url)
    artist = t.get("artist") or ""
    cur = t.get("current") or {}
    tags = [k for k in (ld.get("keywords") or []) if isinstance(k, str)]
    pub = (ld.get("publisher") or {}).get("name") if isinstance(ld.get("publisher"), dict) else None
    label = pub if pub and pub != artist else ""
    year = _year(cur.get("release_date") or ld.get("datePublished"))
    cover = _art(t.get("art_id"), 10)
    with _lock:
        c.execute("""UPDATE albums SET artist=?, title=COALESCE(NULLIF(?, ''), title), label=COALESCE(NULLIF(?, ''), label),
                     released_year=COALESCE(?, released_year), cover_image_url=COALESCE(?, cover_image_url)
                     WHERE discogs_release_id=?""", (artist, cur.get("title") or "", label, year, cover, aid))
        c.execute("UPDATE dg_bc_album SET tags=?, fetched_at=? WHERE album_id=?", (json.dumps(tags), time.time(), aid))
        for k, tr in enumerate(t.get("trackinfo") or []):
            if not tr.get("id"):
                continue
            vid = f"bc:{tr['id']}"
            stream = (tr.get("file") or {}).get("mp3-128")
            if stream:
                STREAMS[str(tr["id"])] = (stream, time.time(), aid)
            title = tr.get("title") or ""
            c.execute("INSERT INTO youtube_videos (id, title, url) VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title",
                      (vid, title, urllib.parse.urljoin(url, tr.get("title_link") or "")))
            c.execute("INSERT OR IGNORE INTO album_videos (album_id, video_id, order_index) VALUES (?,?,?)", (aid, vid, k))
            c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)",
                      (aid, vid, tr.get("artist") or artist, title, str(tr.get("track_num") or k + 1),
                       int(tr["duration"]) if tr.get("duration") else None, "bandcamp"))
            if stream:
                c.execute("UPDATE dg_video_state SET dead=0 WHERE video_id=? AND dead_reason='not streamable on Bandcamp'", (vid,))
            else:
                c.execute("""INSERT INTO dg_video_state (video_id, dead, dead_reason) VALUES (?,1,'not streamable on Bandcamp')
                             ON CONFLICT(video_id) DO UPDATE SET dead=1, dead_reason=excluded.dead_reason""", (vid,))
        c.execute("""INSERT INTO dg_release_meta (album_id, details_at, has_videos, origin) VALUES (?, CURRENT_TIMESTAMP, 1, 'bandcamp')
                     ON CONFLICT(album_id) DO UPDATE SET details_at=CURRENT_TIMESTAMP, has_videos=1""", (aid,))
        c.commit()


def tags_of(c, aid):
    r = c.execute("SELECT tags, url FROM dg_bc_album WHERE album_id=?", (aid,)).fetchone()
    return (json.loads(r[0]) if r and r[0] else []), (r[1] if r else None)


def stream_url(c, track_id):
    """A working stream link for a Bandcamp track (they expire, so re-read the page when old)."""
    s = STREAMS.get(track_id)
    if not s or time.time() - s[1] > 240:
        aid = s[2] if s else None
        if not aid:
            r = c.execute("SELECT album_id FROM album_videos WHERE video_id=?", (f"bc:{track_id}",)).fetchone()
            aid = r[0] if r else None
        if not aid:
            return None
        refresh(c, aid, force=True)
        s = STREAMS.get(track_id)
    return s[0] if s else None


def _resolve(url):
    """Links from Bandcamp's app API go through bandcamp.com/stream_redirect: find where it points (bcbits.com)."""
    if not url or not url.startswith("https://bandcamp.com/stream_redirect"):
        return url

    class NoFollow(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(NoFollow).open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=6)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
            return e.headers["Location"]
    except Exception:
        pass
    try:                                                   # turned away: ask the way Chrome does
        from curl_cffi import requests as creq
        r = creq.get(url, impersonate="chrome", allow_redirects=False, timeout=6)
        return r.headers.get("Location") or r.headers.get("location")
    except Exception:
        return None


def proxy(handler, c, track_id):
    """Pass a Bandcamp stream through Digger (so auto gain can work on it), with seeking."""
    url = _resolve(stream_url(c, track_id))
    if not url or not re.match(r"https://[a-z0-9.-]+\.bcbits\.com/", url):
        handler.send_response(404)
        handler.end_headers()
        return
    h = {"User-Agent": UA}
    if handler.headers.get("Range"):
        h["Range"] = handler.headers["Range"]
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)
    except urllib.error.HTTPError as e:
        if e.code in (403, 410):                   # expired link: get a new one once
            STREAMS.pop(track_id, None)
            url = _resolve(stream_url(c, track_id))
            r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30)
        else:
            raise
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


def find_track(artist, title):
    """The same track on Bandcamp, for comparing a download with: {id, url (a working stream), duration, name} or
    None. Uses Bandcamp's search box API; the artist and the title words must both match."""
    import names
    if not title:
        return None
    d = json.loads(_req("https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic",
                        {"search_text": f"{artist} {title}".strip(), "search_filter": "t", "full_page": False,
                         "fan_id": None}))
    want_t = set(names.norm(title).split())
    want_a = names.norm(artist)
    for r in (d.get("auto") or {}).get("results") or []:
        if r.get("type") != "t":
            continue
        got_t = set(names.norm(r.get("name") or "").split())
        band = names.norm(r.get("band_name") or "")
        if not want_t or not want_t <= got_t or (want_a and want_a not in band and band not in want_a
                                                  and want_a not in names.norm(r.get("name") or "")):
            continue
        det = json.loads(_req("https://bandcamp.com/api/mobile/25/tralbum_details",
                              {"band_id": int(r["band_id"]), "tralbum_id": int(r["id"]), "tralbum_type": "t"}))
        tr = (det.get("tracks") or [{}])[0]
        url = _resolve((tr.get("streaming_url") or {}).get("mp3-128"))
        if url:
            return {"id": r["id"], "url": url, "duration": tr.get("duration"),
                    "name": f"{r.get('band_name')} - {r.get('name')}"}
    return None


# ------------------------------------------------------------------ "if you like this, you may also like"
ALSO_DAYS = 14


def _also_from_page(page):
    """The also-bought albums on an album page: [(album id, title, artist, band id, url, cover, fans)], most fans first."""
    out = []
    for m in re.finditer(r'<li class="recommended-album footer-(cc|ar|bcw)"(.*?)</li>', page, re.S):
        kind, b = m.group(1), m.group(2)
        g = lambda k: (re.search(k + r'="([^"]*)"', b) or [None, ""])[1]
        href = (re.search(r'class="album-link" href="([^"?]+)', b) or [None, ""])[1]
        img = (re.search(r'<img class="album-art" src="([^"]+)"', b) or [None, ""])[1]
        fans = re.search(r"supported by (\d+) fans", b)
        if g("data-albumid") and href:
            out.append((g("data-albumid"), htmlmod.unescape(g("data-albumtitle")), htmlmod.unescape(g("data-artist")),
                        g("data-artistid"), href, img.replace("_1x1_120", "_9") if img else None,
                        int(fans.group(1)) if fans else 0, kind))
    out.sort(key=lambda x: ({"cc": 0, "ar": 1}.get(x[7], 2), -x[6]))   # its buyers' other buys first, then the label's picks
    return out


def also_bought(c, aid):
    """Records the buyers of this Bandcamp record also bought (read from its page once a fortnight), saved to the
    library as basic records like Discover's. -> [album ids]"""
    _schema(c)
    if "also" not in [r[1] for r in c.execute("PRAGMA table_info(dg_bc_album)")]:
        c.execute("ALTER TABLE dg_bc_album ADD COLUMN also TEXT")
        c.execute("ALTER TABLE dg_bc_album ADD COLUMN also_at REAL")
    row = c.execute("SELECT url, also, also_at FROM dg_bc_album WHERE album_id=?", (aid,)).fetchone()
    if not row or not row[0]:
        return []
    if row[1] and row[2] and time.time() - row[2] < ALSO_DAYS * 86400:
        return json.loads(row[1])
    page = _req(row[0]).decode("utf-8", "ignore")
    ids = []
    for alb, title, artist, band, url, cover, fans, kind in _also_from_page(page):
        bid = f"bc:a{alb}"
        c.execute("""INSERT INTO albums (discogs_release_id, artist, title, cover_image_url, format) VALUES (?,?,?,?, 'Bandcamp')
                     ON CONFLICT(discogs_release_id) DO UPDATE SET cover_image_url=COALESCE(cover_image_url, excluded.cover_image_url)""",
                  (bid, artist, title, cover))
        c.execute("""INSERT INTO dg_bc_album (album_id, url, band_id) VALUES (?,?,?)
                     ON CONFLICT(album_id) DO UPDATE SET band_id=COALESCE(band_id, excluded.band_id)""",
                  (bid, url, int(band) if str(band).isdigit() else None))
        c.execute("INSERT OR IGNORE INTO dg_release_meta (album_id, origin) VALUES (?, 'bandcamp')", (bid,))
        if bid != aid and bid not in ids:
            ids.append(bid)
    c.execute("UPDATE dg_bc_album SET also=?, also_at=? WHERE album_id=?", (json.dumps(ids), time.time(), aid))
    c.commit()
    return ids

