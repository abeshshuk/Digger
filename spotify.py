"""A Spotify playlist or album link -> a Digger source, "Spotify · <name>".

Spotify's public player page (the one sites embed) carries the track list as JSON, so no login or developer app is
needed; it only works for public playlists. Each track becomes a record like a DJ web one: played from YouTube,
with its details (Discogs, Bandcamp, Deezer...) looked up when you open it.
"""
import json
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/17.0 Safari/605.1.15")


def parse(url):
    """('playlist'|'album', id) for a Spotify link or URI, else None."""
    u = (url or "").strip()
    m = re.match(r"spotify:(playlist|album):([A-Za-z0-9]{10,40})$", u)
    if m:
        return m.group(1), m.group(2)
    if not re.match(r"https?://", u):
        u = "https://" + u
    p = urllib.parse.urlparse(u)
    if not p.netloc.lower().endswith("spotify.com"):
        return None
    m = re.search(r"/(playlist|album)/([A-Za-z0-9]{10,40})", p.path)
    return (m.group(1), m.group(2)) if m else None


def clean_title(t):
    """Spotify's 'Song - Someone Remix' -> 'Song (Someone Remix)', the way Discogs and file names write it;
    '(feat. X)' stays."""
    t = (t or "").replace(" ", " ").strip()
    m = re.match(r"^(.*?)\s+-\s+(.+)$", t)
    if m and not re.search(r"[\(\[]", m.group(2)):
        rest = m.group(2).strip()
        if re.search(r"\b(mix|remix|edit|version|dub|rework|remaster(ed)?|instrumental|live|vocal|extended|radio|club)\b", rest, re.I):
            if re.match(r"^\d{4}\s+remaster(ed)?$|^remaster(ed)?(\s+\d{4})?$", rest, re.I):
                return m.group(1).strip()               # '- 2011 Remaster': same recording, drop it
            return f"{m.group(1).strip()} ({rest})"
    return t


def fetch(kind, sid):
    """-> {name, kind, tracks: [{artist, title, seconds, spotify}]}. The player page lists up to about 100 tracks."""
    req = urllib.request.Request(f"https://open.spotify.com/embed/{kind}/{sid}", headers={"User-Agent": UA, "Accept-Language": "en"})
    html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("Spotify's page had no track list (private playlist, or the page changed)")
    ent = (((json.loads(m.group(1)).get("props") or {}).get("pageProps") or {}).get("state") or {}).get("data", {}).get("entity") or {}
    tracks = []
    for t in ent.get("trackList") or []:
        artists = [a.strip() for a in (t.get("subtitle") or "").replace(" ", " ").split(",") if a.strip()]
        title = clean_title(t.get("title"))
        if not title or not artists:
            continue
        tracks.append({"artist": ", ".join(artists[:2]), "title": title,
                       "seconds": round(t["duration"] / 1000) if isinstance(t.get("duration"), (int, float)) else None,
                       "spotify": (t.get("uri") or "").rpartition(":")[2]})
    if not tracks:
        raise RuntimeError("No tracks found - is the playlist public?")
    return {"name": ent.get("name") or ent.get("title") or "Spotify", "kind": kind, "tracks": tracks}


def import_source(c, url):
    """Make (or refresh) the source for a Spotify link. -> {source, n, name} or {error}."""
    import webdig
    got = parse(url)
    if not got:
        return {"error": "That isn't a Spotify playlist or album link"}
    kind, sid = got
    try:
        data = fetch(kind, sid)
    except Exception as e:
        return {"error": f"Couldn't read that from Spotify: {str(e)[:150]}"}
    name = f"Spotify · {data['name']}"
    row = c.execute("SELECT id FROM dg_sources WHERE kind='spotify' AND ref=?", (f"{kind}:{sid}",)).fetchone()
    src = row[0] if row else c.execute("INSERT INTO dg_sources (kind, ref, name, status) VALUES ('spotify', ?, ?, 'done')",
                                       (f"{kind}:{sid}", name)).lastrowid
    c.execute("UPDATE dg_sources SET name=?, status='done' WHERE id=?", (name, src))
    n = 0
    for t in data["tracks"]:
        aid = webdig.ensure_album(c, {"artist": t["artist"], "title": t["title"]}, origin="spotify")
        if t.get("seconds"):
            c.execute("UPDATE dg_video_label SET seconds=COALESCE(seconds, ?) WHERE album_id=?", (t["seconds"], aid))
        c.execute("INSERT OR IGNORE INTO dg_release_sources (album_id, source_id) VALUES (?,?)", (aid, src))
        n += 1
    c.execute("UPDATE dg_sources SET total=?, done=? WHERE id=?", (n, n, src))
    c.commit()
    return {"source": src, "n": n, "name": name, "spotify": True, "capped": len(data["tracks"]) >= 100}
