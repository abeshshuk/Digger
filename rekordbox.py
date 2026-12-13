"""Write a rekordbox XML library of everything Digger has downloaded.

Rekordbox reads it under Preferences > Advanced > Database > rekordbox xml. It shows up in the
sidebar as "rekordbox xml"; importing the Digger folder from there brings in the tracks with their
tags, the cue points Digger found (as hot cues and/or memory cues) and one playlist per style.
"""
import json
import os
import threading
import time
import urllib.parse
from xml.sax.saxutils import quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))

# hot-cue colours, the way Rekordbox shows them
COLOURS = {"Start": (40, 226, 20), "Mix in": (48, 90, 255), "Break": (224, 100, 27),
           "Drop": (230, 40, 40), "Outro": (180, 50, 255)}
KIND = {"wav": "WAV File", "aiff": "AIFF File", "aif": "AIFF File", "mp3": "MP3 File", "flac": "FLAC File",
        "m4a": "M4A File", "alac": "M4A File", "ogg": "OGG File"}

STATE = {"last": None, "tracks": 0, "playlists": 0, "error": None, "path": None}
_dirty = threading.Event()


def xml_path(s):
    p = (s.get("rb_path") or "").strip()
    import paths
    return os.path.expanduser(p) if p else paths.data("rekordbox.xml")


def location(path):
    # rekordbox wants file://localhost/ + the absolute path, percent-encoded
    return "file://localhost" + urllib.parse.quote(os.path.abspath(path), safe="/")


def read_tags(path):
    """Title, artist etc. from the file's own tags (Digger wrote them, so they match the library)."""
    out = {}
    try:
        from mutagen import File
        f = File(path)
    except Exception:
        return out
    if f is None:
        return out
    try:
        out["seconds"] = float(f.info.length)
        out["bitrate"] = int(getattr(f.info, "bitrate", 0) or 0) // 1000
        out["samplerate"] = int(getattr(f.info, "sample_rate", 0) or 0)
    except Exception:
        pass
    T = f.tags
    if T is None:
        return out

    def g(*keys):
        for k in keys:
            try:
                v = T.get(k)
            except Exception:
                v = None
            if v is None:
                continue
            v = getattr(v, "text", v)
            if isinstance(v, (list, tuple)):
                v = v[0] if v else ""
            if str(v).strip():
                return str(v).strip()
        return ""
    if hasattr(T, "getall"):          # ID3 (mp3 / wav / aiff)
        out.update(title=g("TIT2"), artist=g("TPE1"), album=g("TALB"), label=g("TPUB"), remixer=g("TPE4"),
                   year=g("TDRC", "TYER"), track=g("TRCK"))
        com = T.getall("COMM")
        out["comment"] = str(com[0].text[0]) if com and com[0].text else ""
    else:                              # vorbis (flac) / mp4
        out.update(title=g("title", "\xa9nam"), artist=g("artist", "\xa9ART"), album=g("album", "\xa9alb"),
                   label=g("organization", "label", "publisher"), remixer=g("remixer"),
                   year=g("date", "year", "\xa9day"), track=g("tracknumber", "trkn"), comment=g("comment", "\xa9cmt"))
    return out


def marks(cues, mode):
    """POSITION_MARK elements: hot cues are Num 0..7 (A..H), memory cues Num -1."""
    out = []
    if mode == "none" or not cues:
        return out
    for i, (name, sec) in enumerate(cues[:8]):
        if mode in ("both", "memory"):
            out.append(f'      <POSITION_MARK Name={quoteattr(name)} Type="0" Start="{sec:.3f}" Num="-1"/>')
        if mode in ("both", "hot"):
            r, g, b = COLOURS.get(name, (255, 255, 255))
            out.append(f'      <POSITION_MARK Name={quoteattr(name)} Type="0" Start="{sec:.3f}" Num="{i}" '
                       f'Red="{r}" Green="{g}" Blue="{b}"/>')
    return out


def build(c, s):
    rows = c.execute("""SELECT f.album_id, f.video_id, f.position, f.path, f.format, f.bpm, f.cues, f.created_at,
                               a.title AS release, a.artist AS rel_artist, a.label, a.released_year
                        FROM dg_files f LEFT JOIN albums a ON a.discogs_release_id=f.album_id
                        ORDER BY f.created_at""").fetchall()
    styles_of = {}
    for aid, st in c.execute("""SELECT s.album_id, st.name FROM album_styles s JOIN styles st ON st.id=s.style_id
                                WHERE s.album_id IN (SELECT album_id FROM dg_files)"""):
        styles_of.setdefault(str(aid), []).append(st)
    mode = s.get("rb_cues", "both")
    liked = {(str(a), v) for a, v in c.execute(
        "SELECT album_id, video_id FROM user_interactions WHERE interaction_type='liked' AND video_id IS NOT NULL")}
    only_liked = bool(s.get("rb_liked_only"))
    tracks, by_style, seen, liked_ids, all_ids_pl = [], {}, set(), [], []
    for r in rows:
        path = r["path"]
        if not path or path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        tid = len(tracks) + 1
        t = read_tags(path)
        styles = styles_of.get(str(r["album_id"]), [])
        is_liked = (str(r["album_id"]), r["video_id"]) in liked
        if is_liked:
            liked_ids.append(tid)
        if is_liked or not only_liked:                  # the playlists: everything, or only what you like
            all_ids_pl.append(tid)
            for st in styles:
                by_style.setdefault(st, []).append(tid)
        ext = (r["format"] or os.path.splitext(path)[1].lstrip(".")).lower()
        try:
            cues = [tuple(x) for x in json.loads(r["cues"])] if r["cues"] else []
        except Exception:
            cues = []
        year = "".join(ch for ch in (t.get("year") or str(r["released_year"] or ""))[:4] if ch.isdigit())
        attrs = {
            "TrackID": tid, "Name": t.get("title") or os.path.splitext(os.path.basename(path))[0],
            "Artist": t.get("artist") or (r["rel_artist"] or ""), "Album": t.get("album") or (r["release"] or ""),
            "Genre": ", ".join(styles[:3]), "Kind": KIND.get(ext, ext.upper() + " File"),
            "Size": os.path.getsize(path), "TotalTime": int(round(t.get("seconds") or 0)),
            "Year": year, "DateAdded": (r["created_at"] or "")[:10], "BitRate": t.get("bitrate") or "",
            "SampleRate": t.get("samplerate") or "", "Comments": t.get("comment") or "",
            "Label": t.get("label") or (r["label"] or ""), "Remixer": t.get("remixer") or "",
            "TrackNumber": (t.get("track") or "").split("/")[0],
            "Location": location(path),
        }
        if r["bpm"]:
            attrs["AverageBpm"] = f"{r['bpm']:.2f}"
        a = " ".join(f"{k}={quoteattr(str(v))}" for k, v in attrs.items() if v != "")
        m = marks(cues, mode)
        tracks.append(f"    <TRACK {a}>\n" + "\n".join(m) + "\n    </TRACK>" if m else f"    <TRACK {a}/>")

    def playlist(name, ids):
        inner = "".join(f'\n          <TRACK Key="{i}"/>' for i in ids)
        return f'        <NODE Name={quoteattr(name)} Type="1" KeyType="0" Entries="{len(ids)}">{inner}\n        </NODE>'
    style_nodes = [playlist(st, ids) for st, ids in sorted(by_style.items(), key=lambda kv: kv[0].lower())]
    all_ids = all_ids_pl
    xml = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<DJ_PLAYLISTS Version="1.0.0">',
           '  <PRODUCT Name="Digger" Version="1.0" Company=""/>',
           f'  <COLLECTION Entries="{len(tracks)}">', *tracks, '  </COLLECTION>',
           '  <PLAYLISTS>',
           '    <NODE Type="0" Name="ROOT" Count="1">',
           '      <NODE Type="0" Name="Digger" Count="3">',
           f'        <NODE Name="{"All liked" if only_liked else "All downloads"}" Type="1" KeyType="0" Entries="{len(all_ids)}">' +
           "".join(f'\n          <TRACK Key="{i}"/>' for i in all_ids) + '\n        </NODE>',
           playlist("Liked", liked_ids),
           f'        <NODE Type="0" Name="Styles" Count="{len(style_nodes)}">',
           *["  " + n.replace("\n", "\n  ") for n in style_nodes],
           '        </NODE>',
           '      </NODE>',
           '    </NODE>',
           '  </PLAYLISTS>',
           '</DJ_PLAYLISTS>', '']
    return "\n".join(xml), len(tracks), len(style_nodes)


def write(c, s):
    path = xml_path(s)
    try:
        text, n, np_ = build(c, s)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        STATE.update(last=time.strftime("%Y-%m-%d %H:%M:%S"), tracks=n, playlists=np_, error=None, path=path)
    except Exception as e:
        STATE.update(error=str(e), path=path)
    return dict(STATE)


def mark_dirty():
    _dirty.set()


def start(connect, settings_fn):
    """Rewrite the XML a few seconds after anything changes (new download, new cues, settings)."""
    def loop():
        _dirty.set()
        while True:
            _dirty.wait()
            time.sleep(5)
            _dirty.clear()
            try:
                c = connect()
                s = settings_fn(c)
                if s.get("rb_xml", True):
                    write(c, s)
                c.close()
            except Exception as e:
                STATE["error"] = str(e)
    threading.Thread(target=loop, daemon=True).start()
