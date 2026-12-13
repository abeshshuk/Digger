"""Where to buy a track Soulseek doesn't have: real pages found on Bandcamp and iTunes (checked: the artist and
the title both match), plus ready-made searches on the download stores that don't offer a search API
(Beatport, Juno, Traxsource, Qobuz, 7digital) and the record itself on Discogs."""
import json
import time
import urllib.parse
import urllib.request

import names

SCHEMA = "CREATE TABLE IF NOT EXISTS dg_buy (album_id TEXT, video_id TEXT, found TEXT, at REAL, PRIMARY KEY (album_id, video_id))"
KEEP_DAYS = 7
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"


def _words(s):
    return set(names.norm(s).split())


def _match(want_artist, want_title, artist, title):
    """Both the title's words and the artist are there (a remix name in brackets counts as part of the title)."""
    wt = _words(want_title)
    a, wa = names.norm(artist), names.norm(want_artist)
    return bool(wt) and wt <= _words(title) and (not wa or wa in a or a in wa or wa in names.norm(title))


def bandcamp(artist, title, release=None):
    import bandcamp as bc
    out = []
    for q, kind in ((f"{artist} {title}", "t"), (f"{artist} {release}", "a") if release else (None, None)):
        if not q:
            continue
        d = json.loads(bc._req("https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic",
                               {"search_text": q.strip(), "search_filter": kind, "full_page": False, "fan_id": None}))
        for r in (d.get("auto") or {}).get("results") or []:
            if r.get("type") != kind or not r.get("item_url_path"):
                continue
            ok = _match(artist, title, r.get("band_name") or "", r.get("name") or "") if kind == "t" else \
                _match(artist, release, r.get("band_name") or "", r.get("name") or "")
            if ok:
                out.append({"store": "Bandcamp", "what": "track" if kind == "t" else "release",
                            "name": f"{r.get('band_name')} - {r.get('name')}", "url": r["item_url_path"]})
    return out[:4]


def itunes(artist, title, country="GB"):
    q = urllib.parse.urlencode({"term": f"{artist} {title}", "entity": "song", "limit": 15, "country": country})
    req = urllib.request.Request("https://itunes.apple.com/search?" + q, headers={"User-Agent": UA})
    d = json.loads(urllib.request.urlopen(req, timeout=15).read())
    out = []
    for r in d.get("results") or []:
        if r.get("trackViewUrl") and _match(artist, title, r.get("artistName") or "", r.get("trackName") or ""):
            price = r.get("trackPrice")
            out.append({"store": "iTunes", "what": "track", "name": f"{r.get('artistName')} - {r.get('trackName')}",
                        "url": r["trackViewUrl"], "price": f"{r.get('currency', '')} {price}".strip() if price and price > 0 else None,
                        "album": r.get("collectionName")})
    return out[:4]


def searches(artist, title, discogs_id=None):
    q = f"{artist} {title}".strip()
    e = urllib.parse.quote_plus
    out = [("Beatport", f"https://www.beatport.com/search?q={e(q)}"),
           ("Juno Download", f"https://www.junodownload.com/search/?q%5Ball%5D%5B%5D={e(q)}"),
           ("Traxsource", f"https://www.traxsource.com/search?term={e(q)}"),
           ("Bandcamp", f"https://bandcamp.com/search?q={e(q)}"),
           ("Qobuz", f"https://www.qobuz.com/gb-en/search?q={e(q)}"),
           ("7digital", f"https://uk.7digital.com/search?q={e(q)}")]
    res = [{"store": s, "url": u, "search": True} for s, u in out]
    if discogs_id and str(discogs_id).isdigit():
        res.append({"store": "Discogs", "url": f"https://www.discogs.com/sell/release/{discogs_id}", "search": True,
                    "note": "the record itself, from sellers"})
    return res


def find(c, album_id, video_id, info, refresh=False):
    """Cached for a week. info: artist, title (with the mix), release."""
    row = c.execute("SELECT found, at FROM dg_buy WHERE album_id=? AND video_id IS ?", (album_id, video_id)).fetchone()
    if row and not refresh and time.time() - row[1] < KEEP_DAYS * 86400:
        return json.loads(row[0])
    artist, title = info.get("artist") or "", info.get("title") or ""
    found, errors = [], []
    for name, fn in (("Bandcamp", lambda: bandcamp(artist, title, info.get("release"))), ("iTunes", lambda: itunes(artist, title))):
        try:
            found += fn()
        except Exception as e:
            errors.append(name)
            print(f"buy pages: {name} failed: {str(e)[:150]}")
    out = {"looked_for": f"{artist} - {title}", "found": found, "searches": searches(artist, title, album_id),
           "errors": errors, "at": time.time()}
    if not errors:                                   # don't keep a result that a hiccup left short
        c.execute("INSERT OR REPLACE INTO dg_buy VALUES (?,?,?,?)", (album_id, video_id, json.dumps(out), time.time()))
        c.commit()
    return out
