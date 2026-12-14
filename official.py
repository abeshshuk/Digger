"""What the shops that sell a track call it: Beatport, Bandcamp, Deezer and Apple Music.

Discogs is typed in by people and YouTube uploads are named by whoever uploaded them; a shop's listing comes from
the label or its distributor. Used where Discogs and YouTube may be wrong: the track's real length, and the names
an AcoustID result is compared with. Each answer is kept for 30 days.
"""
import json
import re
import time
import urllib.parse
import urllib.request

import names

SCHEMA = "CREATE TABLE IF NOT EXISTS dg_official (key TEXT PRIMARY KEY, data TEXT, at REAL)"
KEEP = 30 * 86400
UA_BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
              "Version/17.0 Safari/605.1.15")
LAST = {}                                       # source -> last error, shown in Settings


def _get(url, ua="Digger/1.0 (personal record digging app)", timeout=12):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "en"}),
                                  timeout=timeout).read()


def _w(s):
    return set(names.norm(s or "").split())


def _base(t):
    return re.sub(r"\s*[\(\[].*?[\)\]]", "", t or "").strip() or (t or "")


def _first(a):
    return re.split(r"\s+(?:feat\.?|ft\.?|&|vs\.?|and|x)\s+|,", re.sub(r"\(\d+\)", "", a or ""), flags=re.I)[0].strip()


def same(artist, title, got_artist, got_title):
    """The title's main words are all there and the artist matches (either way round, or named in the title)."""
    wt, a, ga = _w(_base(title)), names.norm(_first(artist)), names.norm(got_artist or "")
    return bool(wt) and wt <= _w(got_title) and (not a or a in ga or (ga and ga in a) or a in names.norm(got_title or ""))


def _secs(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return round(v / 1000) if v > 3000 else round(v)          # milliseconds or seconds
    m = re.match(r"^(\d+):(\d\d)$", str(v).strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


# ------------------------------------------------------------------ each shop: [{src, artist, title, mix, seconds, url}]
def beatport(artist, title):
    """Beatport's search page carries its results as JSON (Next.js); there is no open API."""
    q = urllib.parse.quote(f"{_first(artist)} {_base(title)}")
    html = _get(f"https://www.beatport.com/search/tracks?q={q}", ua=UA_BROWSER).decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("Beatport's page had no results data (blocked, or the page changed)")
    found = []

    def walk(o):
        if isinstance(o, dict):
            name = o.get("track_name") or (o.get("name") if "mix_name" in o else None)
            if name and ("mix_name" in o or "length" in o or "length_ms" in o):
                arts = o.get("artists") or []
                an = ", ".join((a.get("artist_name") or a.get("name") or "") for a in arts if isinstance(a, dict))
                tid, slug = o.get("track_id") or o.get("id"), o.get("slug") or o.get("track_slug") or "track"
                found.append({"src": "Beatport", "artist": an, "title": name, "mix": o.get("mix_name") or "",
                              "seconds": _secs(o.get("length_ms") or o.get("length")),
                              "url": f"https://www.beatport.com/track/{slug}/{tid}" if tid else None})
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(json.loads(m.group(1)))
    return found[:15]


def bandcamp(artist, title):
    import bandcamp as bc
    d = json.loads(bc._req("https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic",
                           {"search_text": f"{_first(artist)} {_base(title)}", "search_filter": "t",
                            "full_page": False, "fan_id": None}))
    out = []
    for r in ((d.get("auto") or {}).get("results") or [])[:8]:
        if r.get("type") != "t":
            continue
        e = {"src": "Bandcamp", "artist": r.get("band_name") or "", "title": r.get("name") or "", "mix": "",
             "seconds": None, "url": r.get("item_url_path")}
        if same(artist, title, e["artist"], e["title"]):
            try:
                det = json.loads(bc._req("https://bandcamp.com/api/mobile/25/tralbum_details",
                                         {"band_id": int(r["band_id"]), "tralbum_id": int(r["id"]), "tralbum_type": "t"}))
                tr = (det.get("tracks") or [{}])[0]
                e["seconds"] = _secs(tr.get("duration"))
                e["artist"] = tr.get("band_name") or det.get("tralbum_artist") or e["artist"]
            except Exception:
                pass
        out.append(e)
    return out


def deezer(artist, title):
    q = urllib.parse.quote(f"{_first(artist)} {_base(title)}")
    d = json.loads(_get(f"https://api.deezer.com/search?q={q}&limit=15"))
    return [{"src": "Deezer", "artist": (r.get("artist") or {}).get("name") or "", "title": r.get("title_short") or r.get("title") or "",
             "mix": (r.get("title_version") or "").strip("() "), "seconds": _secs(r.get("duration")), "url": r.get("link"), "isrc": r.get("isrc")}
            for r in d.get("data") or []]


def apple(artist, title):
    q = urllib.parse.urlencode({"term": f"{_first(artist)} {_base(title)}", "entity": "song", "limit": 15, "country": "GB"})
    d = json.loads(_get("https://itunes.apple.com/search?" + q))
    return [{"src": "Apple Music", "artist": r.get("artistName") or "", "title": r.get("trackName") or "", "mix": "",
             "seconds": _secs(r.get("trackTimeMillis")), "url": r.get("trackViewUrl")} for r in d.get("results") or []]


SHOPS = [beatport, bandcamp, deezer, apple]


def lookup(c, artist, title, mix="", shops=None):
    """Listings for this track in the shops, best match first: [{src, artist, title, mix, seconds, url}]. Only
    listings whose artist and title match are kept; the mix (Original, a remix) is used to order them."""
    c.execute(SCHEMA)
    key = names.norm(f"{_first(artist)} | {_base(title)}")
    if not key.strip(" |"):
        return []
    row = c.execute("SELECT data, at FROM dg_official WHERE key=?", (key,)).fetchone()
    if row and time.time() - row[1] < KEEP:
        got = json.loads(row[0])
    else:
        got, ok = [], False
        for shop in shops or SHOPS:
            try:
                got += [x for x in shop(artist, title) if same(artist, title, x["artist"], f"{x['title']} {x.get('mix') or ''}")]
                ok = True
                LAST.pop(shop.__name__, None)
            except Exception as e:
                LAST[shop.__name__] = str(e)[:150]
        if ok:
            c.execute("INSERT OR REPLACE INTO dg_official VALUES (?,?,?)", (key, json.dumps(got), time.time()))
            c.commit()
    want = _w(mix) - {"original", "mix", "version", "the"}
    full = lambda x: f"{x['title']} {x.get('mix') or ''}"
    return sorted(got, key=lambda x: (-len(want & _w(full(x))) if want else (0 if not (_w(x.get("mix")) - {"original", "mix"}) else 1),
                                      x["src"] != "Beatport"))


def lengths(c, info):
    """The track's length as the shops list it (seconds), the version asked for first."""
    try:
        got = lookup(c, info.get("artist") or "", info.get("base") or info.get("title") or "", info.get("mix") or "")
    except Exception:
        return []
    return [(x["seconds"], x["src"]) for x in got if x.get("seconds")]


def official_names(c, info):
    """'Artist - Title (Mix)' as each shop lists it (for comparing with what AcoustID says the file is)."""
    try:
        got = lookup(c, info.get("artist") or "", info.get("base") or info.get("title") or "", info.get("mix") or "")
    except Exception:
        return []
    return [(x["artist"], f"{x['title']} ({x['mix']})" if x.get("mix") else x["title"], x["src"]) for x in got]
