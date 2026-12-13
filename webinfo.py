"""Details for a DJ web record (a track from someone's set, with no release attached): looked for on Discogs first,
then Bandcamp, Deezer, Apple Music (iTunes) and MusicBrainz, until one has it. The first good match fills in the
cover, year, label and styles, and gives a link to the page. Looked up once, in the background; kept in dg_web_info."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import names

SCHEMA = "CREATE TABLE IF NOT EXISTS dg_web_info (album_id TEXT PRIMARY KEY, src TEXT, url TEXT, data TEXT, at REAL)"
UA = "Digger/1.0 (personal record digging app)"
SOURCES = ["Discogs", "Bandcamp", "Deezer", "Apple Music", "MusicBrainz"]
_busy = set()


def _get(url, timeout=15):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout).read())


def _words(s):
    return set(names.norm(s).split())


def base(title):
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", title or "").strip() or (title or "")


def first_artist(a):
    a = re.sub(r"\(\d+\)", "", a or "")
    return re.split(r"\s+(?:feat\.?|ft\.?|&|vs\.?|and|x)\s+|,", a, flags=re.I)[0].strip()


def same(artist, title, got_artist, got_title):
    """The title's main words are all there, and the artist matches (either way round)."""
    wt, a, ga = _words(base(title)), names.norm(first_artist(artist)), names.norm(got_artist)
    return bool(wt) and wt <= _words(got_title) and (not a or a in ga or ga in a or a in names.norm(got_title))


def _year(s):
    m = re.search(r"(19|20)\d\d", str(s or ""))
    return int(m.group(0)) if m else None


# ------------------------------------------------------------------ each source: dict or None
def discogs(digger, c, t):
    import djweb
    api, token = digger.API, digger.setting(c, "discogs_token")
    if not token:
        return None
    api.background()
    try:
        x, how = djweb.match(api, token, t)
    finally:
        api.background(False)
    if not x:
        return None
    lab = (x.get("label") or [None])[0]
    return {"src": "Discogs", "url": f"https://www.discogs.com/release/{x['id']}", "discogs_id": x["id"],
            "cover": x.get("cover_image") or x.get("thumb"), "year": _year(x.get("year")), "label": lab,
            "catno": x.get("catno"), "country": x.get("country"), "format": ", ".join(x.get("format") or []),
            "styles": x.get("style") or [], "genres": x.get("genre") or [], "release": (x.get("title") or "").partition(" - ")[2]}


def bandcamp(digger, c, t):
    import bandcamp as bc
    d = json.loads(bc._req("https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic",
                           {"search_text": f"{first_artist(t['artist'])} {base(t['title'])}", "search_filter": "t",
                            "full_page": False, "fan_id": None}))
    for r in (d.get("auto") or {}).get("results") or []:
        if r.get("type") != "t" or not same(t["artist"], t["title"], r.get("band_name") or "", r.get("name") or ""):
            continue
        out = {"src": "Bandcamp", "url": r.get("item_url_path"), "cover": r.get("img"), "release": r.get("album_name")}
        try:
            det = json.loads(bc._req("https://bandcamp.com/api/mobile/25/tralbum_details",
                                     {"band_id": int(r["band_id"]), "tralbum_id": int(r["id"]), "tralbum_type": "t"}))
            if isinstance(det.get("release_date"), (int, float)):
                out["year"] = int(time.strftime("%Y", time.gmtime(det["release_date"])))
            out["label"] = det.get("label") or (det.get("band") or {}).get("name")
            out["styles"] = [x.get("name") for x in det.get("tags") or [] if x.get("name")][:6]
            if det.get("art_id"):
                out["cover"] = f"https://f4.bcbits.com/img/a{det['art_id']}_10.jpg"
        except Exception:
            pass
        return out
    return None


def deezer(digger, c, t):
    q = urllib.parse.quote(f'{first_artist(t["artist"])} {base(t["title"])}')     # Deezer's artist:"" track:"" form misses a lot
    for r in (_get(f"https://api.deezer.com/search?q={q}&limit=10").get("data") or []):
        if not same(t["artist"], t["title"], (r.get("artist") or {}).get("name") or "", r.get("title") or ""):
            continue
        alb = r.get("album") or {}
        out = {"src": "Deezer", "url": r.get("link"), "cover": alb.get("cover_xl") or alb.get("cover_big"), "release": alb.get("title")}
        try:
            a = _get(f"https://api.deezer.com/album/{alb['id']}")
            out.update(year=_year(a.get("release_date")), label=a.get("label"),
                       styles=[g.get("name") for g in (a.get("genres") or {}).get("data") or [] if g.get("name")])
        except Exception:
            pass
        return out
    return None


def apple(digger, c, t):
    q = urllib.parse.urlencode({"term": f"{first_artist(t['artist'])} {base(t['title'])}", "entity": "song", "limit": 15, "country": "GB"})
    for r in _get("https://itunes.apple.com/search?" + q).get("results") or []:
        if same(t["artist"], t["title"], r.get("artistName") or "", r.get("trackName") or ""):
            return {"src": "Apple Music", "url": r.get("trackViewUrl"), "release": r.get("collectionName"),
                    "cover": (r.get("artworkUrl100") or "").replace("100x100bb", "600x600bb") or None,
                    "year": _year(r.get("releaseDate")), "styles": [r["primaryGenreName"]] if r.get("primaryGenreName") else []}
    return None


MB = {"last": 0.0}


def musicbrainz(digger, c, t):
    q = urllib.parse.quote(f'recording:"{base(t["title"])}" AND artist:"{first_artist(t["artist"])}"')
    for attempt in range(2):                         # MusicBrainz asks for one request a second, and says 503 when busy
        time.sleep(max(0.0, MB["last"] + 1.2 - time.time()))
        MB["last"] = time.time()
        try:
            d = _get(f"https://musicbrainz.org/ws/2/recording?fmt=json&limit=8&query={q}")
            break
        except urllib.error.HTTPError as e:
            if e.code != 503 or attempt:
                raise
            time.sleep(2)
    for r in d.get("recordings") or []:
        art = " ".join(a.get("name", "") for a in r.get("artist-credit") or [])
        if r.get("score", 0) < 85 or not same(t["artist"], t["title"], art, r.get("title") or ""):
            continue
        rels = sorted(r.get("releases") or [], key=lambda x: x.get("date") or "9999")
        rel = rels[0] if rels else {}
        return {"src": "MusicBrainz", "url": f"https://musicbrainz.org/recording/{r['id']}", "release": rel.get("title"),
                "year": _year(rel.get("date") or r.get("first-release-date")),
                "cover": f"https://coverartarchive.org/release/{rel['id']}/front-250" if rel.get("id") else None}
    return None


FINDERS = [discogs, bandcamp, deezer, apple, musicbrainz]


# ------------------------------------------------------------------ looking up and keeping it
def lookup(digger, c, aid):
    """Try each source in turn; store the first match on the record. Returns the match or None."""
    c.execute(SCHEMA)
    a = c.execute("SELECT artist, title, label FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
    if not a:
        return None
    lab = a[2] or ""
    t = {"artist": a[0] or "", "title": a[1] or "", "label": lab}
    m = re.search(r"\b(19[5-9]\d|20[0-3]\d)\b", lab)    # tracklists often say "Label - 1988": a match decades off is another track
    want_year = int(m.group(1)) if m else None
    found, tried = None, []
    for fn in FINDERS:
        try:
            found = fn(digger, c, t)
        except Exception as e:
            tried.append(f"{fn.__name__}: {str(e)[:80]}")
            found = None
        if found and want_year and found.get("year") and abs(found["year"] - want_year) > 3:
            tried.append(f"{fn.__name__}: {found.get('release')} ({found['year']}) is another record")
            found = None
        if found:
            break
    if not found and any("another record" not in x for x in tried):
        return None                                  # a source was down: ask again next time rather than keep "not found"
    c.execute("INSERT OR REPLACE INTO dg_web_info VALUES (?,?,?,?,?)",
              (aid, found["src"] if found else None, found.get("url") if found else None,
               json.dumps(found or {"tried": tried}), time.time()))
    if found:
        c.execute("""UPDATE albums SET cover_image_url=COALESCE(?, cover_image_url), released_year=COALESCE(released_year, ?),
                     catalog_number=COALESCE(catalog_number, ?), country=COALESCE(country, ?) WHERE discogs_release_id=?""",
                  (found.get("cover"), found.get("year"), found.get("catno"), found.get("country"), aid))
        if not lab and found.get("label"):
            c.execute("UPDATE albums SET label=? WHERE discogs_release_id=?", (found["label"], aid))
        for s in found.get("styles") or []:              # Discogs-named styles also make the record filterable
            row = c.execute("SELECT id FROM styles WHERE name=?", (s,)).fetchone()
            if row:
                c.execute("INSERT OR IGNORE INTO album_styles (album_id, style_id) VALUES (?,?)", (aid, row[0]))
    c.commit()
    return found


def info(c, aid):
    """What was found for this record: the stored match, {} when nothing was found, None if not looked up yet."""
    try:
        r = c.execute("SELECT src, data FROM dg_web_info WHERE album_id=?", (aid,)).fetchone()
    except Exception:
        return None
    if not r:
        return None
    return json.loads(r[1]) if r[0] else {}


def start(digger, aid):
    """Look a record up in the background (once at a time per record)."""
    if aid in _busy:
        return
    _busy.add(aid)

    def go():
        c = digger.connect()
        try:
            lookup(digger, c, aid)
        except Exception as e:
            print(f"DJ web details for {aid}: {e}")
        finally:
            c.close()
            _busy.discard(aid)
    threading.Thread(target=go, daemon=True).start()
