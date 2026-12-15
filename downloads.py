"""Download queue: searches Soulseek (through slskd), picks a file by your rules,
downloads it, files it as Root/Artist/Release (Year)/Pos Title.ext, tags it from
Discogs and checks it against the YouTube video."""
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
import urllib.request
import slskd_backend
import soulseek

import names

AUDIO = {"wav", "flac", "aiff", "aif", "mp3", "m4a", "alac", "ogg", "opus", "aac", "wma", "ape", "wv"}
LOSSLESS = {"wav", "flac", "aiff", "aif", "alac", "ape", "wv"}

DEFAULTS = {
    "config": "",                     # blank: <Digger Library>/sockseek.conf (your Soulseek login + download folder)
    "root": "",                       # blank: <sockseek output-dir>/Digger
    "preset": "quick",
    "what": "track",                  # track | release | release_small
    "release_max_tracks": 20,
    "formats": ["wav", "flac", "aiff", "mp3"],
    "quality": "320",                 # lossless | 320 | any
    "length_tol": 8,
    "strict_mix": True,
    "max_step": 6,
    "library_nightly": True,
    "loose_policy": "verify",         # auto | verify | ask   (searches past step 2)
    "auto_on_like": False,
    "like_delay_min": 10,
    "keep_looking": True,
    "retry_hours": 24,
    "max_attempts": 20,
    "verify": True,
    "handpick": False,
    "user_daily_cap": 20,
    "concurrent": 3,
    "parallel": 4,                    # Soulseek downloads at once
    "stall_min": 4, "reject_mix_cuts": True,
    "acoustid_key": "",               # AcoustID application key: names each download from its sound (blank: off)
    "official_lengths": True,         # a length Discogs gets wrong: ask Beatport, Bandcamp, Deezer, Apple
    "release_match": True, "release_match_tracks": 8, "release_match_mb": 800,                   # give up on a source when nothing arrives for this long
    "searches_per_window": 15,          # the Soulseek server bans you for 30 min for searching too fast:
    "window_sec": 300,                  # 15 in 5 minutes, at least 10 s apart, same words never twice in 20 min
    "compilations": "various",        # various | track_artist
    "numbering": "discogs",           # discogs | sequential
    "want_on_notfound": True,         # add releases Soulseek doesn't have to the Discogs wantlist
    "normalise": True,                # peak-normalise lossless downloads
    "normalise_db": -0.3,
    "rb_xml": True,                   # keep a rekordbox XML library of all downloads
    "rb_cues": "both",                # both | hot | memory | none
    "rb_liked_only": False,           # the rekordbox playlists hold only tracks you've liked (the library keeps all)
    "rb_path": "",                    # blank: Digger/rekordbox.xml
    "file_name": "artist_title",      # artist_title: "Artist - Title (Mix)"  | pos_artist_title | pos_title
    "comment_url": False,             # add the Discogs link to the Comment tag
    "offline": False,                 # you disconnected Digger from Soulseek (the button in Downloads)
    "share": True,                    # share the download folder on Soulseek while Digger is logged in
    "share_extra": "",                # other folders to share (one per line)
    "require_sharing": True,          # no Soulseek downloads until sharing is confirmed
    "app_pause": True,                # log out of Soulseek while the Soulseek app is open
    "app_dirs": "",                   # the Soulseek app's download folders (one per line); blank: find them
    "listen_port": 0,                 # 0 = 49998
    "like_on_download": True,         # downloading a track likes it
    "lossless_to": "wav",             # "" keep as downloaded | wav | aiff : convert other lossless formats
    "keep_original": False,           # keep the FLAC etc. next to the converted file
}
PRESETS = {
    "quick": {"what": "track", "quality": "320", "handpick": False, "keep_looking": True},
    "archive": {"what": "release", "quality": "lossless", "handpick": False, "keep_looking": True},
    "handpick": {"what": "track", "quality": "any", "handpick": True, "keep_looking": False},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS dg_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT, album_id TEXT, video_id TEXT, kind TEXT,
    origin TEXT, status TEXT, not_before REAL, attempts INTEGER DEFAULT 0, step INTEGER,
    query TEXT, user TEXT, file TEXT, progress REAL, error TEXT, results TEXT, log TEXT,
    verify_score REAL, path TEXT, created REAL, updated REAL);
CREATE INDEX IF NOT EXISTS idx_dg_queue_status ON dg_queue(status, not_before);
CREATE INDEX IF NOT EXISTS idx_dg_queue_av ON dg_queue(album_id, video_id);
CREATE TABLE IF NOT EXISTS dg_user_counts (user TEXT, day TEXT, n INTEGER, PRIMARY KEY (user, day));
"""
ACTIVE = ("queued", "waiting", "searching", "downloading", "verifying")


def migrate(c):
    try:
        c.execute("ALTER TABLE dg_queue ADD COLUMN locked TEXT")       # slskd: who has the track but only shares it with friends
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE dg_queue ADD COLUMN stage TEXT")        # a file that arrived but wasn't checked yet
    except Exception:
        pass
    ensure_tables(c)


WAIT_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_waituser (job_id INTEGER, user TEXT, path TEXT, size INTEGER, ext TEXT,
    bitrate INTEGER, at REAL, checked REAL, PRIMARY KEY (job_id, user, path))"""
WAIT_DAYS = 30                                  # how long to keep waiting for someone to come back


def ensure_tables(c):
    """Every table Digger keeps beside the main schema, set up in one place when it starts (the first time, some
    are filled in from what older versions left in the queue's logs)."""
    for sch in (UNLIKED_SCHEMA, ASKED_SCHEMA, KEPT_SCHEMA, WAIT_SCHEMA):
        c.execute(sch)
    _cleared_table(c)
    _wrong_table(c)
    _relm_table(c)
    _quality_table(c)
    import archive, bandcamp, buy, messages
    for sch in (buy.SCHEMA, messages.SCHEMA, messages.UNBAN_SCHEMA, messages.PEER_SCHEMA):
        c.execute(sch)
    bandcamp._schema(c)
    c.executescript(archive.SCHEMA)
    c.commit()


class Results(list):
    """Search results; .locked holds the files the uploaders only share with friends (slskd only)."""
    locked = ()


JOB_RESULTS = {}                # job id -> every file its searches found (slskd: to open the uploader's release folder)


def settings(c):
    r = c.execute("SELECT value FROM dg_settings WHERE key='dl'").fetchone()
    s = dict(DEFAULTS)
    if r:
        s.update(json.loads(r[0]))
        if not s.get("_v3"):
            s["max_step"], s["_v3"] = 6, True
        if not s.get("_v4"):
            s["release_match_mb"], s["_v4"] = max(800, s.get("release_match_mb") or 0), True
        if not s.get("_v5"):                     # got a 30-minute server ban at 28 searches / 220 s
            s["searches_per_window"] = min(s.get("searches_per_window") or 15, 15)
            s["window_sec"] = max(s.get("window_sec") or 300, 300)
            s["_v5"] = True
    return s


def save_settings(c, new):
    s = settings(c)
    if new.get("preset") and new["preset"] != s.get("preset") and new["preset"] in PRESETS:
        s.update(PRESETS[new["preset"]])
    s.update({k: v for k, v in new.items() if k in DEFAULTS})
    s["_v3"] = True
    c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('dl', ?)", (json.dumps(s),))
    c.commit()
    return s


HERE = os.path.dirname(os.path.abspath(__file__))


def conf_path(s):
    if s.get("config"):
        return os.path.expanduser(s["config"])
    import paths
    for p in (paths.data("sockseek.conf"), os.path.join(HERE, "sockseek.conf"),
              os.path.expanduser("~/.config/sockseek/sockseek.conf")):
        if os.path.isfile(p):
            return p
    return paths.data("sockseek.conf")


def sockseek_conf(s):
    out = {}
    try:
        for line in open(conf_path(s), encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def root_dir(s):
    if s.get("root"):
        return os.path.expanduser(s["root"])
    od = sockseek_conf(s).get("output-dir")
    return os.path.join(os.path.expanduser(od), "Digger") if od else os.path.expanduser("~/Music/Digger")


def safe(x, n=120):
    x = unicodedata.normalize("NFC", x or "")
    x = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", x)
    x = re.sub(r"\s+", " ", x).strip(" .")
    return x[:n].rstrip(" .") or "Unknown"


def clean(s):
    return re.sub(r"\s*\(\d+\)$", "", (s or "").replace("*", "")).strip()


def now():
    return time.time()


# ------------------------------------------------------------------ queue API

def same_track_file(c, album_id, video_id):
    """A downloaded file of the same track from another video of this release (you liked two uploads of it):
    its path, or None. Same track = the file name ends with the track's full title (mix included). The guessed
    tracklist position alone isn't enough: a remix missing from the tracklist can be guessed to the original's."""
    if not video_id:
        return None
    try:
        lab = c.execute("SELECT position, title FROM dg_video_label WHERE album_id=? AND video_id=?",
                        (album_id, video_id)).fetchone()
        title = (lab[1] if lab else None) or (c.execute("SELECT title FROM youtube_videos WHERE id=?", (video_id,)).fetchone() or [None])[0]
        files = c.execute("SELECT path FROM dg_files WHERE album_id=? AND video_id IS NOT ?", (album_id, video_id)).fetchall()
    except Exception:
        return None
    t = re.sub(r"[^a-z0-9]", "", names.norm(title or ""))
    for (path,) in files:
        if not path:
            continue
        stem = re.sub(r"[^a-z0-9]", "", names.norm(os.path.splitext(os.path.basename(path))[0]))
        if len(t) >= 4 and stem.endswith(t):
            return path
    return None


WHOLE_TITLE = re.compile(r"full\s*(album|ep|lp|release|vinyl)|complete\s*(album|ep|lp)|album\s*complet|all\s+tracks|"
                         r"\(full\)|\[full\]|komplett|integral", re.I)


def _secs(d):
    m = re.match(r"^\s*(\d+):(\d\d)(?::(\d\d))?\s*$", d or "")
    if not m:
        return None
    a, b, h = m.groups()
    return int(a) * 3600 + int(b) * 60 + int(h) if h else int(a) * 60 + int(b)


def whole_release_video(c, album_id, video_id):
    """Is this video the whole record (a full album or EP upload) rather than one track? -> reason, or None.
    By length: about as long as the tracklist added up (3+ tracks), and over twice its longest track.
    By title: "full album", "full EP", "complete LP" and the like, on a video of 15 minutes or more."""
    if not video_id or str(video_id).startswith(("pos:", "bc:", "ia:", "webv:")):
        return None
    try:
        r = c.execute("SELECT duration FROM dg_video_state WHERE video_id=?", (video_id,)).fetchone()
        dur = r[0] if r and r[0] else None
        t = c.execute("SELECT title FROM youtube_videos WHERE id=?", (video_id,)).fetchone()
        title = (t[0] if t else "") or ""
        ds = [x for x in (_secs(d) for (d,) in c.execute("SELECT duration FROM tracks WHERE album_id=?", (album_id,))) if x]
    except sqlite3.OperationalError:
        return None
    if dur and len(ds) >= 3 and 0.85 * sum(ds) <= dur <= 1.25 * sum(ds) and dur > 2 * max(ds):
        return f"the video is {int(dur // 60)} min, the length of all {len(ds)} tracks together"
    if dur and dur >= 15 * 60 and WHOLE_TITLE.search(title):
        return "the video's title says it's the full record"
    return None


def enqueue(c, album_id, video_id=None, origin="grab", kind=None, delay=0):
    s = settings(c)
    kind = kind or ("release" if s["what"] in ("release", "release_small") and origin != "like-track" else "track")
    if kind == "track" and not video_id:
        kind = "release"
    whole = whole_release_video(c, album_id, video_id) if kind == "track" and video_id else None
    if whole:                                   # a full-album or EP upload: get the whole release, split into its tracks
        kind = "release"
    have = c.execute("SELECT 1 FROM dg_files WHERE album_id=? AND video_id IS ?", (album_id, video_id)).fetchone() \
        if kind == "track" else None
    if have or (kind == "track" and origin in ("batch", "like") and same_track_file(c, album_id, video_id)):
        return None
    dup = c.execute(f"""SELECT id FROM dg_queue WHERE album_id=? AND video_id IS ? AND kind=?
                        AND status IN ({','.join('?' * len(ACTIVE))}, 'notfound', 'choose')""",
                    (album_id, video_id if kind == "track" else None, kind, *ACTIVE)).fetchone()
    if dup:
        if not delay:
            c.execute("UPDATE dg_queue SET status='queued', not_before=?, updated=? WHERE id=? AND status IN ('waiting','notfound')",
                      (now(), now(), dup[0]))
            c.commit()
        return dup[0]
    cur = c.execute("""INSERT INTO dg_queue (album_id, video_id, kind, origin, status, not_before, created, updated)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (album_id, video_id if kind == "track" else None, kind, origin,
                     "waiting" if delay else "queued", now() + delay, now(), now()))
    if whole:
        c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps([f"getting the whole release: {whole}"]), cur.lastrowid))
    c.commit()
    WORKER.kick()
    return cur.lastrowid


UNLIKED_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_unliked (album_id TEXT, video_id TEXT, at REAL,
                     PRIMARY KEY (album_id, video_id))"""


def on_like(c, album_id, video_id, liked):
    if liked:
        c.execute("DELETE FROM dg_unliked WHERE album_id=? AND video_id IS ?", (album_id, video_id))
    elif video_id:
        c.execute("INSERT OR REPLACE INTO dg_unliked VALUES (?,?,?)", (album_id, video_id, now()))
    if rb_liked_only_cached(c):
        import rekordbox
        rekordbox.mark_dirty()
    s = settings(c)
    if liked and s["auto_on_like"]:
        enqueue(c, album_id, video_id, origin="like", kind="track", delay=max(0, s["like_delay_min"]) * 60)
    elif not liked:
        c.execute("""UPDATE dg_queue SET status='cancelled', updated=? WHERE album_id=? AND video_id IS ?
                     AND origin='like' AND status IN ('waiting','queued','notfound')""", (now(), album_id, video_id))
        c.commit()


ASKED_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_asked (user TEXT, album_id TEXT, video_id TEXT, at REAL,
                   PRIMARY KEY (user, album_id, video_id))"""


def note_asked(c, user, job_ids):
    """You messaged this person asking for these locked tracks: they're left off the Locked list after that."""
    for jid in job_ids or []:
        if isinstance(jid, str) and "|" in jid:
            r = jid.split("|", 1)
        else:
            r = c.execute("SELECT album_id, video_id FROM dg_queue WHERE id=?", (int(jid),)).fetchone()
        if r:
            c.execute("INSERT OR REPLACE INTO dg_asked VALUES (?,?,?,?)", (user, r[0], r[1], now()))
    c.commit()


def asked(c):
    return [f"{u}|{a}|{v}|{int(t)}" for u, a, v, t in c.execute("SELECT user, album_id, video_id, at FROM dg_asked")]


CLEARED_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_cleared (album_id TEXT, video_id TEXT, status TEXT, error TEXT, at REAL,
                     PRIMARY KEY (album_id, video_id))"""
_KEEP_ON_CLEAR = """video_id IS NOT NULL AND kind='track' AND (status IN ('notfound','failed')
                    OR (status='cancelled' AND (error LIKE 'Wrong track%' OR error LIKE 'Already kept%')))"""


def _cleared_table(c):
    c.execute(CLEARED_SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(dg_cleared)")]
    for col in ("locked", "name"):
        if col not in cols:
            c.execute(f"ALTER TABLE dg_cleared ADD COLUMN {col} TEXT")


def remember_cleared(c, where, args=()):
    """Before entries come off the Downloads list: keep what happened to tracks that weren't found, failed or were
    the wrong track, so your likes still show it; and who had a track locked, so the Locked list keeps them."""
    rows = c.execute(f"""SELECT q.album_id, q.video_id, q.status, q.error, q.locked,
                                COALESCE(l.artist, a.artist) artist, COALESCE(l.title, y.title, a.title) title,
                                ({_KEEP_ON_CLEAR.replace("video_id", "q.video_id").replace("kind", "q.kind").replace("status", "q.status").replace("error", "q.error")}) keep
                         FROM dg_queue q LEFT JOIN albums a ON a.discogs_release_id=q.album_id
                         LEFT JOIN dg_video_label l ON l.album_id=q.album_id AND l.video_id=q.video_id
                         LEFT JOIN youtube_videos y ON y.id=q.video_id
                         WHERE ({where.replace("status", "q.status").replace("id=", "q.id=")}) AND q.kind='track'
                           AND q.video_id IS NOT NULL""", args).fetchall()
    for aid, vid, st, err, locked, artist, title, keep in rows:
        locked = locked if locked and locked != "[]" else None
        if not keep and not locked:
            continue
        old = c.execute("SELECT status, error FROM dg_cleared WHERE album_id=? AND video_id IS ?", (aid, vid)).fetchone()
        status = ("wrong" if st == "cancelled" else st) if keep else (old[0] if old else None)
        c.execute("INSERT OR REPLACE INTO dg_cleared (album_id, video_id, status, error, at, locked, name) VALUES (?,?,?,?,?,?,?)",
                  (aid, vid, status, err if keep else (old[1] if old else None), now(), locked,
                   f"{clean(artist or '')} - {title or ''}"))


LOCK_KEEP_USERS, LOCK_KEEP_FILES = 15, 3


def slim_locked(lst):
    """Who has a track locked, trimmed for the page: the first few files of the first few people (the page shows
    people, not every file). A track can list hundreds of locked copies; the full list stays in the database."""
    out, per = [], {}
    for l in lst or []:
        u = l.get("user")
        if u not in per:
            if len(per) >= LOCK_KEEP_USERS:
                continue
            per[u] = 0
        if per[u] < LOCK_KEEP_FILES:
            per[u] += 1
            out.append({k: l.get(k) for k in ("user", "path", "ext", "bitrate", "size") if l.get(k) is not None})
    return out


_ISFILE = {}


def isfile_cached(path, ttl=60):
    """os.path.isfile, remembered for a minute: the page asks every few seconds, and an external drive is slow."""
    t = time.time()
    hit = _ISFILE.get(path)
    if hit and t - hit[1] < ttl:
        return hit[0]
    ok = os.path.isfile(path)
    _ISFILE[path] = (ok, t)
    if len(_ISFILE) > 20000:
        _ISFILE.clear()
    return ok


def cleared_locked(c):
    """Tracks taken off the Downloads list that someone had locked, still not downloaded or back on the list."""
    out = []
    for aid, vid, locked, name in c.execute("""SELECT x.album_id, x.video_id, x.locked, x.name FROM dg_cleared x
            WHERE x.locked IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=x.album_id AND f.video_id IS x.video_id)
              AND NOT EXISTS (SELECT 1 FROM dg_queue q WHERE q.album_id=x.album_id AND q.video_id IS x.video_id
                              AND q.status!='cancelled')"""):
        try:
            out.append({"album_id": aid, "video_id": vid, "name": name, "locked": slim_locked(json.loads(locked))})
        except ValueError:
            pass
    return out


def job_states(c, album_id):
    out = {}
    for r in c.execute("SELECT * FROM dg_cleared WHERE album_id=? AND status IS NOT NULL", (album_id,)):
        out[r["video_id"]] = {"id": None, "status": r["status"], "progress": None, "error": r["error"], "score": None,
                              "step": None, "not_before": None, "cleared": True}
    for r in c.execute("""SELECT * FROM dg_queue WHERE album_id=? AND status!='cancelled' ORDER BY id""", (album_id,)):
        out[r["video_id"] or "_release"] = {"id": r["id"], "status": r["status"], "progress": r["progress"],
                                            "error": r["error"], "score": r["verify_score"], "step": r["step"],
                                            "not_before": r["not_before"]}
    return out


CERTAINTY_POINTS = ((0.001, 5), (0.003, 20), (0.012, 50), (0.04, 85), (0.1, 95), (0.25, 99))


def certainty(r, log, ac=None):
    """How sure Digger is that a filed (or held) download is the track you wanted: (0-100, why).
    ac: the file's AcoustID result (ac_get), which moves the score but never replaces the other checks."""
    if r["kind"] != "track" or r["status"] not in ("done", "check") or not r["path"]:
        return None, None
    text = " ".join(log[-40:])
    if "you confirmed it" in text:
        return 100, "you confirmed it"
    pct, why = with_acoustid(*_certainty(r), ac)
    if "wrong length:" in text:                       # the length check is the fourth say, after sound, AcoustID and names
        pct, why = int(round(pct * 0.6)), why + ", but the length is off"
    elif "length matches" in text:
        why += ", and the length matches the shop's"
    return pct, why


def with_acoustid(pct, why, ac):
    """Fold AcoustID's answer into a certainty: agreeing closes most of the remaining doubt, disagreeing halves it."""
    v = (ac or {}).get("verdict")
    if v == "match":
        w = min(1.0, max(0.5, float((ac.get("as") or {}).get("score") or 0.8)))
        return int(round(pct + (100 - pct) * 0.7 * w)), why + ", and AcoustID agrees"
    if v == "different":
        if ac.get("ok"):
            return pct, why + " (AcoustID disagreed, you said it's right)"
        rec = ac.get("as") or {}
        name = " - ".join(x for x in (rec.get("artist"), rec.get("title")) if x)
        return int(round(pct * 0.5)), why + (f", but AcoustID hears {name}" if name else ", but AcoustID disagrees")
    return pct, why


def _certainty(r):
    if str(r["album_id"]).startswith("ia:"):
        return 100, "straight from the Internet Archive"
    if "[YT+Apollo]" in (r["path"] or "") or "[YT]" in (r["path"] or ""):
        return 95, "the YouTube audio itself"
    s = r["verify_score"]
    if s is None:
        return 55, "not checked by sound (no video to compare)"
    import math
    pts = CERTAINTY_POINTS
    if s <= pts[0][0]:
        pct = pts[0][1]
    elif s >= pts[-1][0]:
        pct = pts[-1][1]
    else:
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= s <= x1:
                f = (math.log10(s) - math.log10(x0)) / (math.log10(x1) - math.log10(x0))
                pct = y0 + f * (y1 - y0)
                break
    why = "sounds the same" if pct >= 85 else "probably the same" if pct >= 50 else "doesn't sound alike"
    return int(round(pct)), why


def queue_list(c, limit=2000):
    has_q = c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_quality'").fetchone()
    rows = c.execute("""SELECT q.*, a.artist, a.title rtitle, a.cover_image_url cover, COALESCE(l.title, y.title) vtitle,
                        l.artist vartist
                        FROM dg_queue q LEFT JOIN albums a ON a.discogs_release_id=q.album_id
                        LEFT JOIN dg_video_label l ON l.album_id=q.album_id AND l.video_id=q.video_id
                        LEFT JOIN youtube_videos y ON y.id=q.video_id
                        WHERE q.status!='cancelled' ORDER BY
                        CASE q.status WHEN 'downloading' THEN 0 WHEN 'verifying' THEN 1 WHEN 'searching' THEN 2
                          WHEN 'choose' THEN 3 WHEN 'check' THEN 4 WHEN 'queued' THEN 5 WHEN 'waiting' THEN 6
                          WHEN 'failed' THEN 7 WHEN 'notfound' THEN 8 ELSE 9 END, q.updated DESC LIMIT ?""", (limit,))
    out = []
    try:
        import messages
        bans = {b["user"]: b for b in messages.banned_list(c)}
    except Exception:
        bans = {}
    for r in rows:
        d = {k: r[k] for k in ("id", "album_id", "video_id", "kind", "origin", "status", "not_before", "attempts", "step",
                               "query", "user", "file", "progress", "error", "verify_score", "path", "updated")}
        d["artist"] = clean(r["vartist"] or r["artist"])
        d["title"] = r["vtitle"] if r["kind"] == "track" else r["rtitle"]
        d["release"] = r["rtitle"]
        if str(r["album_id"]).startswith("kept:") and not d["title"]:
            ka, _, kt = (r["query"] or "").rpartition(" - ")
            d["artist"], d["title"], d["release"] = ka, kt or r["query"], "Kept"
        d["cover"] = r["cover"]
        full = json.loads(r["log"] or "[]")
        d["log"] = full[-12:]
        d["certainty"], d["certainty_why"] = certainty(r, full, ac_get(c, r["path"]) if r["path"] else None)
        if r["status"] == "downloading":
            d["bps"], d["eta"] = rate_of(r["id"])
        if r["path"] and r["status"] in ("check", "done") and not isfile_cached(r["path"]):
            d["missing"] = True                         # moved or deleted outside Digger: don't offer to play it
        if r["path"] and r["status"] == "done":
            k = c.execute("SELECT khz FROM dg_files WHERE path=?", (r["path"],)).fetchone()
            d["khz"] = k[0] if k and k[0] and k[0] > 0 else None
            # what the checks found, from the stored results (not from message text)
            qi = c.execute("SELECT khz, wall, info, ref FROM dg_quality WHERE path=?", (r["path"],)).fetchone() if has_q else None
            fs = quality_findings(r["path"], qi[0], qi[1], json.loads(qi[2] or "null"), json.loads(qi[3] or "null")) if qi \
                else quality_findings(r["path"], d["khz"], None, None, None)      # not fully checked yet: the top end
            acf = ac_finding(ac_get(c, r["path"]))
            if acf:
                fs.append(acf)
            d["quality"] = [f["t"] for f in fs if f.get("bad")]
            if (d["error"] or "").endswith("look for a better copy (⋯)"):
                d["error"] = None                      # the old way of saying it: the findings above say it now
        if r["status"] == "done" and r["kind"] == "track" and r["path"] and "locked" in r.keys() and r["locked"] \
                and os.path.splitext(r["path"])[1].lower() not in LOSSLESS_EXT and "[YT" not in r["path"]:
            # you got a lossy copy, but someone has it lossless, locked to friends: you can ask them for it
            lb = slim_locked([l for l in json.loads(r["locked"]) if (l.get("ext") or "").lower() in ("wav", "flac", "aiff", "aif", "alac")])
            if lb:
                for l in lb:
                    k = bans.get(l.get("user"))
                    l["banned"] = bool(k and k["kind"] == "banned")
                    l["warned"] = bool(k and k["kind"] == "warned")
                d["locked_better"] = lb
        if r["status"] in ("notfound", "failed", "check", "waiting") and "locked" in r.keys() and r["locked"]:
            d["locked"] = slim_locked(json.loads(r["locked"]))
            try:
                for l in d["locked"]:
                    k = bans.get(l.get("user"))
                    l["banned"] = bool(k and k["kind"] == "banned")
                    l["warned"] = bool(k and k["kind"] == "warned")
            except Exception:
                pass
        if r["status"] == "choose":
            d["results"] = json.loads(r["results"] or "[]")
        out.append(d)
    waits = {}
    for w in waiting_list(c):
        waits.setdefault(w["job_id"], []).append(w["user"])
    for d in out:
        if d["id"] in waits:
            d["wait_users"] = waits[d["id"]]
    gone = cleared_locked(c)
    for g in gone:
        for l in g["locked"]:
            k = bans.get(l.get("user"))
            l["banned"] = bool(k and k["kind"] == "banned")
            l["warned"] = bool(k and k["kind"] == "warned")
    counts = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM dg_queue GROUP BY 1")}
    st = settings(c)
    sl = soulseek.status()
    return {"items": out, "cleared_locked": gone, "counts": counts, "paused": WORKER.paused, "root": root_dir(st),
            "app_open": sl["state"] == "app", "app_scan": APP.get("scan"),
            "slsk_off": sl["state"] == "off", "slsk_up": sl["state"] in ("online", "scanning"), "slsk": sl,
            "share": share_state(st),
            "avoid": {"banned": sum(1 for b in bans.values() if b["kind"] == "banned"),
                      "warned": sum(1 for b in bans.values() if b["kind"] == "warned")},
            "share_block": bool(st.get("require_sharing", True)) and sl["state"] not in ("app", "off") and not soulseek.sharing()}


# ------------------------------------------------------------------ undo (Yes, No) for a few minutes
UNDO_SCHEMA = "CREATE TABLE IF NOT EXISTS dg_undo (id INTEGER PRIMARY KEY AUTOINCREMENT, act TEXT, job TEXT, files TEXT, moves TEXT, at REAL)"
UNDO_ACTS = ("right", "reject", "replace", "keep_retry", "keep_stop", "delete", "clear")
UNDO_MINUTES = 10
class _Moves(threading.local):
    def __init__(self):
        self.list = []


_UM = _Moves()                       # per request thread, so two people acting at once can't mix up their undos


class _MovesView:
    def append(self, x): _UM.list.append(x)
    def __delitem__(self, k): del _UM.list[k]
    def __getitem__(self, k): return _UM.list[k]
    def __iter__(self): return iter(_UM.list)
    def __len__(self): return len(_UM.list)


UNDO_MOVES = _MovesView()            # files an action moved: (from, to), read straight after it


def act_with_undo(c, jid, act, body):
    """action(), plus what's needed to put it back: the job as it was, its library rows, files it moved."""
    if act not in UNDO_ACTS:
        return action(c, jid, act, body)
    r = c.execute("SELECT * FROM dg_queue WHERE id=?", (jid,)).fetchone()
    files = [dict(f) for f in c.execute("SELECT * FROM dg_files WHERE album_id=? AND video_id IS ?",
                                         (r["album_id"], r["video_id"]))] if r else []
    del UNDO_MOVES[:]
    top = c.execute("SELECT COALESCE(MAX(id), 0) FROM dg_queue").fetchone()[0]
    out = action(c, jid, act, body)
    if not r or not isinstance(out, dict) or out.get("error"):
        return out
    c.execute(UNDO_SCHEMA)
    c.execute("DELETE FROM dg_undo WHERE at < ?", (now() - UNDO_MINUTES * 60,))
    cur = c.execute("INSERT INTO dg_undo (act, job, files, moves, at) VALUES (?,?,?,?,?)",
                    (act, json.dumps(dict(r)), json.dumps(files),
                     json.dumps({"moves": UNDO_MOVES[:], "top": top}), now()))
    c.commit()
    return dict(out, undo=cur.lastrowid)


def undo(c, uid):
    """Put back what one Yes or No did."""
    c.execute(UNDO_SCHEMA)
    u = c.execute("SELECT act, job, files, moves, at FROM dg_undo WHERE id=?", (uid,)).fetchone()
    if not u or u[4] < now() - UNDO_MINUTES * 60:
        return {"error": "too late to undo that"}
    act, job, files, m = u[0], json.loads(u[1]), json.loads(u[2]), json.loads(u[3])
    moves, top = (m, None) if isinstance(m, list) else (m.get("moves") or [], m.get("top"))
    WORKER.cancel(job["id"])
    for src, dst in reversed(moves):                    # last moved first: a folder comes back before its file
        if os.path.exists(dst):
            back = src
            if os.path.isfile(dst) and os.path.splitext(dst)[1].lower() != os.path.splitext(src)[1].lower():
                back = os.path.splitext(src)[0] + os.path.splitext(dst)[1]      # it was converted on the way
                if job.get("path") == src:
                    job["path"] = back
            if not os.path.exists(back):
                os.makedirs(os.path.dirname(back), exist_ok=True)
                shutil.move(dst, back)
    if top is not None:                                 # anything the action added: the kept file's Done row
        for (nid, npath) in c.execute("SELECT id, path FROM dg_queue WHERE id > ?", (top,)).fetchall():
            if npath:
                c.execute("DELETE FROM dg_files WHERE path=?", (npath,))
                for t in ("dg_kept", "dg_acoustid"):
                    if c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
                        c.execute(f"DELETE FROM {t} WHERE path=?", (npath,))
            c.execute("DELETE FROM dg_queue WHERE id=?", (nid,))
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_cleared'").fetchone():
        c.execute("DELETE FROM dg_cleared WHERE album_id=? AND video_id IS ?", (job["album_id"], job["video_id"]))
    if act == "right":
        # it stays filed where Yes put it; it just goes back to waiting for your answer
        now_files = c.execute("SELECT path FROM dg_files WHERE album_id=? AND video_id IS ?",
                              (job["album_id"], job["video_id"])).fetchall()
        if job.get("path") and not os.path.isfile(job["path"]) and now_files:
            job["path"] = now_files[0][0]
        c.execute("UPDATE dg_files SET verified=NULL WHERE album_id=? AND video_id IS ?", (job["album_id"], job["video_id"]))
    else:
        c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id IS ?", (job["album_id"], job["video_id"]))
        for f in files:
            c.execute(f"INSERT INTO dg_files ({','.join(f)}) VALUES ({','.join('?' * len(f))})", tuple(f.values()))
        if job.get("user") and job.get("file") and c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_wrong'").fetchone():
            c.execute("DELETE FROM dg_wrong WHERE album_id=? AND video_id IS ? AND user=? AND file=?",
                      (job["album_id"], job["video_id"], job["user"], job["file"]))
    c.execute("DELETE FROM dg_queue WHERE id=?", (job["id"],))
    c.execute(f"INSERT INTO dg_queue ({','.join(job)}) VALUES ({','.join('?' * len(job))})", tuple(job.values()))
    c.execute("DELETE FROM dg_undo WHERE id=?", (uid,))
    c.commit()
    return {"ok": True, "id": job["id"]}


def action(c, jid, act, body):
    r = c.execute("SELECT * FROM dg_queue WHERE id=?", (jid,)).fetchone()
    if not r:
        return {"error": "no such job"}
    if act == "retry":
        c.execute("UPDATE dg_queue SET status='queued', not_before=?, error=NULL, updated=? WHERE id=?", (now(), now(), jid))
    elif act == "yt_upscale":
        if r["status"] in ("searching", "downloading", "verifying"):
            return {"error": "it's busy - try when it has stopped"}
        if r["path"] and is_held(r["path"]):
            return {"error": "decide on the file waiting to be checked first"}
        c.execute("UPDATE dg_queue SET status='downloading', progress=NULL, error=?, updated=? WHERE id=?",
                  ("Getting the YouTube audio to upscale", now(), jid))
        c.commit()
        threading.Thread(target=WORKER.yt_upscale, args=(jid,), daemon=True).start()
    elif act == "better":
        # look for a better copy; the current file stays in the library until one arrives, then it's replaced
        if r["status"] != "done" or not r["path"] or not os.path.isfile(r["path"]):
            return {"error": "no downloaded file to replace"}
        look_for_better(c, r["album_id"], r["video_id"], r["path"], jid=jid, reject=(r["user"], r["file"]))
    elif act == "replace":
        # Find better and No in one: look for another copy, never this one again. The current file stays until a copy
        # arrives that is more sure to be the track, or as sure and better quality (see run_track)
        if r["status"] not in ("done", "check") or not r["path"] or not os.path.isfile(r["path"]):
            return {"error": "no downloaded file to replace"}
        old_score = r["verify_score"]
        jid2 = look_for_better(c, r["album_id"], r["video_id"], r["path"], jid=jid, reject=(r["user"], r["file"]),
                               note=f"Looking for another copy - {os.path.basename(r['path'])} stays until a surer or better one arrives")
        lg = json.loads((c.execute("SELECT log FROM dg_queue WHERE id=?", (jid2,)).fetchone() or ["[]"])[0] or "[]")
        lg.append(f"replace_mode: {'' if old_score is None else old_score}")
        c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps(lg[-60:]), jid2))
        c.commit()
    elif act == "upscale":
        # a lossy download that doesn't reach the top (a low bitrate or a fake 320): rebuild it with Apollo
        if r["status"] != "done" or not r["path"] or not os.path.isfile(r["path"]):
            return {"error": "no downloaded file to upscale"}
        c.execute("UPDATE dg_queue SET status='verifying', progress=NULL, error=?, updated=? WHERE id=?",
                  ("Waiting to upscale with Apollo", now(), jid))
        c.commit()
        threading.Thread(target=WORKER.upscale_file, args=(jid,), daemon=True).start()
    elif act == "by_sound":
        # look for the whole release now and find the track in it by how it sounds
        why = relmatch_tried(c, r["album_id"], r["video_id"])
        if why:
            return {"error": why[0].upper() + why[1:]}
        held = r["path"] if r["status"] == "check" and r["path"] and is_held(r["path"]) \
            and os.path.isfile(r["path"]) else None
        if r["status"] == "done" and r["path"] and is_held(r["path"]):
            return {"error": "decide on the file waiting to be checked first"}
        # a file waiting to be checked stays where it is: it goes back to To check if the release doesn't turn up
        log = json.loads(r["log"] or "[]") + ([f"held while matching: {r['user']}|{r['file']}|{held}"] if held else []) \
            + ["release match requested"]
        c.execute("UPDATE dg_queue SET status='queued', not_before=?, error=NULL, log=?, updated=? WHERE id=?",
                  (now(), json.dumps(log[-60:]), now(), jid))
    elif act == "cancel":
        c.execute("UPDATE dg_queue SET status='cancelled', updated=? WHERE id=?", (now(), jid))
        WORKER.cancel(jid)
    elif act in ("delete", "canceldel"):
        return delete_job(c, r)
    elif act == "clear":
        # take it off the Downloads list (files stay where they are)
        if r["status"] in ("queued", "searching", "downloading", "verifying"):
            return {"error": "it's still going - stop it first"}
        remember_cleared(c, "id=?", (jid,))
        c.execute("DELETE FROM dg_queue WHERE id=?", (jid,))
    elif act == "right":
        # you've listened and it's the track: file it if it was held, mark it confirmed, take it off the list
        if r["status"] == "check":
            out = action(c, jid, "accept", body)
            if out and out.get("error"):
                return out
        elif r["status"] != "done":
            return {"error": "nothing downloaded to confirm yet"}
        c.execute("UPDATE dg_files SET verified=1 WHERE album_id=? AND video_id IS ?", (r["album_id"], r["video_id"]))
        c.execute("DELETE FROM dg_queue WHERE id=?", (jid,))
    elif act == "accept":
        held = r["path"] and is_held(r["path"]) and os.path.isfile(r["path"])
        if held and r["video_id"]:
            # confirmed: now give it its proper name, tags and place in the library
            s = settings(c)
            info = track_info(c, r["album_id"], r["video_id"])
            log = json.loads(r["log"] or "[]")
            acn = ac_sure_name(ac_get(c, r["path"])) if (body or {}).get("acname") else None
            if acn:
                info = dict(info, artist=acn[0] or info["artist"], title=acn[1], base=acn[1], mix="")
                log.append(f"named as AcoustID knows it: {acn[0]} - {acn[1]}")
            ac_keep = ac_get(c, r["path"])
            dest = file_download(c, info, s, root_dir(s), r["path"], None, log, 1)
            if ac_keep:
                ac_keep.pop("ok", None); ac_store(c, dest, ac_keep)
                if acn:
                    c.execute("UPDATE dg_acoustid SET ok=1 WHERE path=?", (dest,))
            like_downloaded(c, info, s, log)
            log.append(("matches by sound after all - filed as " if (body or {}).get("auto") else "you confirmed it - filed as ")
                       + os.path.basename(dest))
            c.execute("UPDATE dg_queue SET status='done', path=?, error=NULL, log=?, updated=? WHERE id=?",
                      (dest, json.dumps(log[-60:]), now(), jid))
        else:
            c.execute("UPDATE dg_queue SET status='done', error=NULL, updated=? WHERE id=?", (now(), jid))
        c.execute("UPDATE dg_files SET verified=1 WHERE album_id=? AND video_id IS ?", (r["album_id"], r["video_id"]))
    elif act in ("keep_retry", "keep_stop"):
        # not the track, but keep it: filed in the library under what it really is, checked like any download, in Done
        # and carry on looking for the track itself (keep_stop: and stop looking)
        if r["kind"] != "track" or not r["path"] or not os.path.isfile(r["path"]):
            return {"error": "no file to keep"}
        s = settings(c)
        try:
            digest = sha1_of(r["path"])
        except OSError:
            digest = None
        same = c.execute("SELECT path FROM dg_kept WHERE sha1=?", (digest,)).fetchone() if digest else None
        if same and same[0] and os.path.isfile(same[0]):
            # exactly the same file is already in _Kept: don't make a second copy
            os.remove(r["path"])
            c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id IS ? AND path=?", (r["album_id"], r["video_id"], r["path"]))
            log = json.loads(r["log"] or "[]") + [f"already kept as {os.path.basename(same[0])} - not kept twice",
                                                  f"rejected {r['user']}: {r['file']}"]
            mark_wrong(c, r)
            if act == "keep_stop":
                c.execute("UPDATE dg_queue SET status='cancelled', path=NULL, verify_score=NULL, log=?, error=?, updated=? WHERE id=?",
                          (json.dumps(log), f"Already kept as {os.path.basename(same[0])} - stopped looking", now(), jid))
            else:
                c.execute("""UPDATE dg_queue SET status='queued', not_before=?, path=NULL, verify_score=NULL, log=?,
                             error=NULL, updated=? WHERE id=?""", (now(), json.dumps(log), now(), jid))
            c.commit()
            WORKER.kick()
            return {"ok": True, "already": os.path.basename(same[0])}
        c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id IS ? AND path=?", (r["album_id"], r["video_id"], r["path"]))
        dest, who = keep_filed(c, r, s, digest)
        log = json.loads(r["log"] or "[]") + [f"not the track, kept and filed as {who}: {os.path.basename(dest)}",
                                              f"rejected {r['user']}: {r['file']}"]
        mark_wrong(c, r)
        if act == "keep_stop":
            log.append("stopped looking for this track")
            c.execute("""UPDATE dg_queue SET status='cancelled', path=NULL, verify_score=NULL, log=?,
                         error=?, updated=? WHERE id=?""",
                      (json.dumps(log), f"Wrong track - kept as {who}, stopped looking",
                       now(), jid))
        else:
            c.execute("""UPDATE dg_queue SET status='queued', not_before=?, path=NULL, verify_score=NULL, log=?,
                         error=NULL, updated=? WHERE id=?""", (now(), json.dumps(log), now(), jid))
        try:
            import rekordbox
            rekordbox.mark_dirty()
        except Exception:
            pass
    elif act == "reject":
        # wrong file: to the Trash (so Undo can bring it back), ban that exact file, look again
        if r["path"] and os.path.isfile(r["path"]):
            binned = unique(os.path.join(trash_dir(r["path"]), os.path.basename(r["path"])))
            try:
                os.makedirs(os.path.dirname(binned), exist_ok=True)
                shutil.move(r["path"], binned)
                UNDO_MOVES.append((r["path"], binned))
            except OSError:
                os.remove(r["path"])
        c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id IS ?", (r["album_id"], r["video_id"]))
        log = json.loads(r["log"] or "[]") + [f"rejected {r['user']}: {r['file']}"]
        mark_wrong(c, r)
        c.execute("""UPDATE dg_queue SET status='queued', not_before=?, path=NULL, verify_score=NULL, log=?,
                     error=NULL, updated=? WHERE id=?""", (now(), json.dumps(log), now(), jid))
    elif act == "choose":
        res = json.loads(r["results"] or "[]")
        k = int(body.get("index", -1))
        if not 0 <= k < len(res):
            return {"error": "bad choice"}
        if f"{res[k].get('user')}|{res[k].get('path')}" in wrong_files(c, r["album_id"], r["video_id"]):
            return {"error": "You marked that file wrong for this track before - pick another"}
        c.execute("UPDATE dg_queue SET status='queued', not_before=?, results=?, updated=? WHERE id=?",
                  (now(), json.dumps([dict(res[k], chosen=True)]), now(), jid))
    else:
        return {"error": "unknown action"}
    c.commit()
    WORKER.kick()
    return {"ok": True}


WRONG_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_wrong (album_id TEXT, video_id TEXT, user TEXT, file TEXT, at REAL,
                   PRIMARY KEY (album_id, video_id, user, file))"""


def wrong_files(c, album_id, video_id):
    """Files you marked wrong for this track, as "user|path". They're never downloaded for it again, even after the
    entry is cleared from the list and the track is added again."""
    return {f"{u}|{f}" for u, f in c.execute("SELECT user, file FROM dg_wrong WHERE album_id=? AND video_id IS ?",
                                             (album_id, video_id))}


def _wrong_table(c):
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_wrong'").fetchone():
        return
    c.execute(WRONG_SCHEMA)
    for a, v, lg in c.execute("SELECT album_id, video_id, log FROM dg_queue").fetchall():   # the ones in old logs
        for x in json.loads(lg or "[]"):
            if x.startswith("rejected ") and ": " in x:
                u, f = x[9:].split(": ", 1)
                c.execute("INSERT OR IGNORE INTO dg_wrong VALUES (?,?,?,?,?)", (a, v, u, f, now()))


def mark_wrong(c, r):
    if r["user"] and r["file"]:
        c.execute("INSERT OR IGNORE INTO dg_wrong VALUES (?,?,?,?,?)", (r["album_id"], r["video_id"], r["user"], r["file"], now()))


RELM_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_relmatch (album_id TEXT, video_id TEXT, result TEXT, at REAL,
                   PRIMARY KEY (album_id, video_id))"""
RELM_AGAIN_DAYS = 7          # a release that wasn't on Soulseek may turn up later; one whose files didn't match won't


def _relm_table(c):
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_relmatch'").fetchone():
        return
    c.execute(RELM_SCHEMA)
    # pick up the tries already in the logs
    for a, v, lg in c.execute("SELECT album_id, video_id, log FROM dg_queue WHERE log LIKE '%release match%'").fetchall():
        at, res = None, None
        for x in json.loads(lg or "[]"):
            if x.startswith("release match tried "):
                try:
                    at = float(x.split()[-1])
                except ValueError:
                    pass
            elif x.startswith("release match: whole release not found"):
                res = "norelease"
            elif x.startswith("release match: no file clearly sounds like it"):
                res = "nomatch"
            elif x.startswith("matched '") and "by sound" in x:
                res = None
        if res and at:
            c.execute("INSERT OR REPLACE INTO dg_relmatch VALUES (?,?,?,?)", (a, v, res, at))
    c.commit()


def relmatch_note(c, album_id, video_id, result):
    if result:
        c.execute("INSERT OR REPLACE INTO dg_relmatch VALUES (?,?,?,?)", (album_id, video_id, result, now()))
    else:
        c.execute("DELETE FROM dg_relmatch WHERE album_id=? AND video_id IS ?", (album_id, video_id))
    c.commit()


def relmatch_tried(c, album_id, video_id):
    """Why finding this track by sound shouldn't be tried again yet, or None. Its release was fetched and nothing
    in it sounded like the track: never again (same files, same answer). The release wasn't on Soulseek: not for
    a week."""
    r = c.execute("SELECT result, at FROM dg_relmatch WHERE album_id=? AND video_id IS ?", (album_id, video_id)).fetchone() \
        or c.execute("""SELECT result, at FROM dg_relmatch WHERE album_id=? AND result='norelease'
                        ORDER BY at DESC LIMIT 1""", (album_id,)).fetchone()        # the release is the same for its other tracks
    if not r:
        return None
    when = datetime.datetime.fromtimestamp(r[1]).strftime("%-d %b")
    if r[0] == "nomatch":
        return f"already tried by sound on {when}: the release came but nothing in it sounded like this track"
    if r[0] == "norelease" and now() - r[1] < RELM_AGAIN_DAYS * 86400:
        again = datetime.datetime.fromtimestamp(r[1] + RELM_AGAIN_DAYS * 86400).strftime("%-d %b")
        return f"already tried by sound on {when}: the whole release wasn't on Soulseek - it can be tried again from {again}"
    return None


def _best_locked(files, wrong):
    """Of one person's locked copies of a track, the one to get: not marked wrong, lossless first, then bitrate."""
    ok = [f for f in files if f"{f.get('user')}|{f.get('path')}" not in wrong]
    rank = lambda f: (f.get("ext") in LOSSLESS, f.get("bitrate") or 0, f.get("size") or 0)
    return max(ok, key=rank) if ok else None


def unlocked_by(c, user):
    """This person has added you as a friend, so their locked files are yours to download now: every track
    you're after that they had locked is queued to get their copy straight away (no new searching)."""
    got, held, skipped = 0, 0, 0
    jobs = c.execute("""SELECT id, album_id, video_id, status, path, locked, log FROM dg_queue
                        WHERE kind='track' AND locked LIKE ? AND status IN ('queued','waiting','notfound','failed','check','choose','done')""",
                     (f'%"{user}"%',)).fetchall()
    todo = [(r[1], r[2], r[0], r[3], r[4], r[5], r[6]) for r in jobs]
    for g in cleared_locked(c):
        if any(l.get("user") == user for l in g["locked"]) and not any(t[0] == g["album_id"] and t[1] == g["video_id"] for t in todo):
            todo.append((g["album_id"], g["video_id"], None, None, None, json.dumps(g["locked"]), "[]"))
    for aid, vid, jid, st, path, locked, lg in todo:
        files = [l for l in json.loads(locked or "[]") if l.get("user") == user]
        upgrade = st == "done"
        if upgrade:                                    # you have an MP3 of it: only their lossless copy is worth getting
            if not path or os.path.splitext(path)[1].lower() in LOSSLESS_EXT:
                continue
            files = [l for l in files if (l.get("ext") or "").lower() in ("wav", "flac", "aiff", "aif", "alac")]
        f = _best_locked(files, wrong_files(c, aid, vid))
        if not f:
            skipped += 1
            continue
        if st == "check" and path and os.path.isfile(path):
            held += 1                                  # a file is waiting for you to check: decide on that first
            continue
        if jid is None:
            jid = enqueue(c, aid, vid, origin="unlocked", kind="track")
            if not jid:
                skipped += 1
                continue
            lg = c.execute("SELECT log FROM dg_queue WHERE id=?", (jid,)).fetchone()[0]
        cand = dict(f, chosen=True)
        log = json.loads(lg or "[]") + [f"{user} added you as a friend - getting their copy: {f.get('path')}"]
        if upgrade:                                    # it replaces the MP3 once it's here and checks out
            c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps(log[-60:]), jid))
            look_for_better(c, aid, vid, path, jid=jid, results=[cand],
                            note=f"Getting {user}'s lossless copy - your current file stays until it arrives")
            got += 1
            continue
        c.execute("""UPDATE dg_queue SET status='queued', not_before=?, results=?, error=NULL, log=?, updated=? WHERE id=?""",
                  (now(), json.dumps([cand]), json.dumps(log[-60:]), now(), jid))
        got += 1
    c.commit()
    WORKER.kick()
    return {"queued": got, "held": held, "skipped": skipped}


def rb_liked_only_cached(c):
    try:
        return bool(settings(c).get("rb_liked_only"))
    except Exception:
        return False


def unliked_files(c):
    """Downloads of tracks you don't like (any more). "unliked": you liked it, then took the like off (Digger keeps
    a note of that since Dec 2026). "alone": the only file from its release and not liked - most likely a like
    you took off before then. The rest came with whole-release downloads."""
    rows = c.execute("""SELECT f.album_id, f.video_id, f.path, f.format, u.at,
                               COALESCE(l.artist, a.artist) artist, COALESCE(l.title, y.title, a.title) title,
                               (SELECT COUNT(*) FROM dg_files g WHERE g.album_id=f.album_id) n
                        FROM dg_files f LEFT JOIN dg_unliked u ON u.album_id=f.album_id AND u.video_id=f.video_id
                        LEFT JOIN albums a ON a.discogs_release_id=f.album_id
                        LEFT JOIN dg_video_label l ON l.album_id=f.album_id AND l.video_id=f.video_id
                        LEFT JOIN youtube_videos y ON y.id=f.video_id
                        WHERE NOT EXISTS (SELECT 1 FROM user_interactions i WHERE i.album_id=f.album_id
                                          AND i.video_id=f.video_id AND i.interaction_type='liked')
                        ORDER BY u.at DESC, f.created_at DESC""").fetchall()
    out = []
    for aid, vid, path, fmt, at, artist, title, n in rows:
        out.append({"album_id": aid, "video_id": vid, "path": path, "format": fmt, "name": f"{clean(artist or '')} - {title or ''}",
                    "why": "unliked" if at else "alone" if n == 1 else "release", "at": at,
                    "exists": bool(path and os.path.isfile(path))})
    return out


def gone_check(c, rb_paths=None):
    """Downloads you've got rid of outside Digger. With no rb_paths: files deleted in Finder (gone from the drive).
    With rb_paths (every file in your exported rekordbox collection): files still on the drive that rekordbox no
    longer has."""
    norm = lambda p: unicodedata.normalize("NFC", p or "")
    have = {norm(p) for p in rb_paths} if rb_paths is not None else None
    rows = c.execute("""SELECT f.album_id, f.video_id, f.path, f.format,
                               COALESCE(l.artist, a.artist) artist, COALESCE(l.title, y.title, a.title) title,
                               EXISTS (SELECT 1 FROM user_interactions i WHERE i.album_id=f.album_id AND i.video_id=f.video_id
                                       AND i.interaction_type='liked') liked
                        FROM dg_files f LEFT JOIN albums a ON a.discogs_release_id=f.album_id
                        LEFT JOIN dg_video_label l ON l.album_id=f.album_id AND l.video_id=f.video_id
                        LEFT JOIN youtube_videos y ON y.id=f.video_id ORDER BY artist, title""").fetchall()
    out = []
    for aid, vid, path, fmt, artist, title, liked in rows:
        exists = bool(path and os.path.isfile(path))
        if have is None and exists:
            continue
        m = re.match(r"(/Volumes/[^/]+)/", path or "")
        if not exists and m and not os.path.isdir(m.group(1)):
            continue                     # its drive isn't plugged in: not deleted, just not here
        if have is not None and (not exists or norm(path) in have):
            continue
        out.append({"album_id": aid, "video_id": vid, "path": path, "format": fmt, "liked": bool(liked),
                    "name": f"{clean(artist or '')} - {title or ''}"})
    return out


def forget_files(c, items, unlike=True, trash=False):
    """Take tracks you've got rid of elsewhere off Digger's books: unlike them, forget the download (so it leaves
    Digger's rekordbox file), and with trash, move a file that's still there to the Trash."""
    n = 0
    for it in items or []:
        aid, vid = str(it.get("album_id") or ""), str(it.get("video_id") or "")
        if not aid or not vid:
            continue
        if unlike:
            c.execute("DELETE FROM user_interactions WHERE album_id=? AND video_id=? AND interaction_type='liked'", (aid, vid))
            c.execute("INSERT OR REPLACE INTO dg_unliked VALUES (?,?,?)", (aid, vid, now()))
        path = (c.execute("SELECT path FROM dg_files WHERE album_id=? AND video_id=?", (aid, vid)).fetchone() or [None])[0]
        if trash and path and os.path.isfile(path):
            if delete_download(c, aid, vid).get("ok"):
                n += 1
            continue
        c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id=?", (aid, vid))
        c.execute("""UPDATE dg_queue SET status='cancelled', error='You got rid of the download', updated=?
                     WHERE album_id=? AND video_id=? AND status='done'""", (now(), aid, vid))
        n += 1
    c.commit()
    import rekordbox
    rekordbox.mark_dirty()
    return {"done": n}


def delete_downloads(c, items):
    done, errors = 0, []
    for it in items or []:
        r = delete_download(c, str(it.get("album_id") or ""), str(it.get("video_id") or ""))
        if r.get("ok"):
            done += 1
        else:
            errors.append(r.get("error"))
    return {"deleted": done, "errors": errors[:5]}


def trash_dir(path):
    """The Trash on the same drive as the file, as Finder uses it: a file on an external drive goes to that drive's
    .Trashes/<your user id> (shown in the Trash, emptied with it) instead of being copied onto the Mac's own disk."""
    m = re.match(r"(/Volumes/[^/]+)/", path)
    if m and os.path.isdir(m.group(1)):
        t = os.path.join(m.group(1), ".Trashes", str(os.getuid()))
        try:
            os.makedirs(t, mode=0o700, exist_ok=True)
            return t
        except OSError:
            pass
    return os.path.expanduser("~/.Trash")


LEFTOVER_EXT = (".jpg", ".jpeg", ".png", ".gif", ".nfo", ".txt", ".m3u", ".m3u8", ".cue", ".log", ".sfv", ".md5", ".url")


def _to_trash(path):
    dest = os.path.join(trash_dir(path), os.path.basename(path.rstrip("/")))
    if os.path.exists(dest):
        b, e = os.path.splitext(dest)
        dest = f"{b} {time.strftime('%H.%M.%S')}{e}"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(path, dest)
    UNDO_MOVES.append((path, dest))


def prune_empty(c, path):
    """After a file leaves Digger's download folder: a folder with no music left in it (only cover art, .DS_Store
    and the like) goes to the Trash too, then its parent (the artist's folder) if that's now empty. Never the
    download folder itself, and never anything outside it."""
    try:
        root = os.path.normpath(root_dir(settings(c)))
    except Exception:
        return 0
    d = os.path.dirname(os.path.normpath(path))
    gone = 0
    while d.startswith(root + os.sep) and os.path.isdir(d):
        try:
            names = os.listdir(d)
        except OSError:
            break
        if any(os.path.isdir(os.path.join(d, n)) for n in names) or \
                any(not (n.startswith(".") or n.lower().endswith(LEFTOVER_EXT)) for n in names):
            break
        try:
            _to_trash(d)
            gone += 1
        except OSError:
            break
        d = os.path.dirname(d)
    return gone


def sweep_empty(c):
    """Folders in Digger's download folder with no music left in them (files deleted in Finder, rekordbox or
    anywhere else): gone, as prune_empty does after Digger deletes something itself. Only what holds nothing
    but leftovers (cover art, .DS_Store and the like); Digger's working folders are left alone."""
    try:
        root = os.path.normpath(root_dir(settings(c)))
    except Exception:
        return 0
    if not os.path.isdir(root):
        return 0
    keep = {".slskd", ".staging", HOLD_DIR, *OLD_HOLDS, "_Kept"}
    empty, gone = {}, 0
    for d, dirs, files in os.walk(root, topdown=False):
        rel = os.path.relpath(d, root)
        if rel == "." or any(p in keep or p.startswith(".") for p in rel.split(os.sep)):
            continue
        real = [f for f in files if not (f.startswith(".") or f.lower().endswith(LEFTOVER_EXT))]
        empty[d] = not real and all(empty.get(os.path.join(d, x), False) for x in dirs)
    for d in sorted((d for d, e in empty.items() if e and not empty.get(os.path.dirname(d), False)), key=len):
        try:
            _to_trash(d)
            gone += 1
        except OSError:
            pass
    if gone:
        print(f"Moved {gone} empty folder{'s' if gone != 1 else ''} from the download folder to the Trash")
    return gone


def delete_download(c, album_id, video_id):
    """You don't want this download: the file goes to the Trash (so it can be put back), Digger forgets it and the
    track shows as not downloaded again. It isn't searched for again unless you ask."""
    rows = c.execute("SELECT path FROM dg_files WHERE album_id=? AND video_id=?", (album_id, video_id)).fetchall()
    if not rows:
        return {"error": "Digger has no download of this track"}
    moved = 0
    for (path,) in rows:
        if path and os.path.isfile(path):
            try:
                _to_trash(path)
                moved += 1
            except OSError as e:
                return {"error": f"Couldn't move it to the Trash: {e}"}
            prune_empty(c, path)
    c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id=?", (album_id, video_id))
    c.execute("""UPDATE dg_queue SET status='cancelled', error='You deleted the download', updated=?
                 WHERE album_id=? AND video_id=? AND status='done'""", (now(), album_id, video_id))
    c.commit()
    import rekordbox
    rekordbox.mark_dirty()
    return {"ok": True, "trashed": moved}


def delete_job(c, r):
    """Delete, from any list: stop it if it's running, move whatever it has to the Trash (a half-done transfer, a
    file waiting to be checked, or the finished download, which Digger then forgets) and take it off the list.
    Nothing is searched for again."""
    jid = r["id"]
    if r["status"] in ("queued", "searching", "downloading", "verifying", "waiting"):
        c.execute("UPDATE dg_queue SET status='cancelled', updated=? WHERE id=?", (now(), jid))
        c.commit()
        WORKER.cancel(jid)
    binned = 0
    try:
        root = root_dir(settings(c))
    except Exception:
        root = None
    if root:
        shutil.rmtree(os.path.join(root, ".staging", str(jid)), ignore_errors=True)
    path = r["path"]
    has_files = bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_files'").fetchone())
    if path and has_files and r["status"] == "done" and r["kind"] == "track" and r["video_id"] is not None \
            and c.execute("SELECT 1 FROM dg_files WHERE album_id=? AND video_id=?", (r["album_id"], r["video_id"])).fetchone():
        out = delete_download(c, r["album_id"], r["video_id"])
        if out.get("error"):
            return out
        binned += out.get("trashed", 0)
    elif path and os.path.exists(path):
        inside = root and os.path.abspath(path).startswith(os.path.abspath(root) + os.sep)
        if os.path.isdir(path) and not inside:
            return {"error": "that folder isn't in Digger's download folder - delete it in Finder"}
        try:
            _to_trash(path)
            binned += 1
        except OSError as e:
            return {"error": f"couldn't move it to the Trash: {e}"}
        if has_files:
            c.execute("DELETE FROM dg_files WHERE path=? OR path LIKE ?", (path, path.rstrip("/") + "/%"))
        if inside:
            prune_empty(c, path)
    remember_cleared(c, "id=?", (jid,))
    c.execute("DELETE FROM dg_queue WHERE id=?", (jid,))
    if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_waituser'").fetchone():
        c.execute("DELETE FROM dg_waituser WHERE job_id=?", (jid,))
    c.commit()
    return {"ok": True, "binned": binned}


def delete_jobs(c, ids):
    done, errors, binned = 0, [], 0
    for jid in ids or []:
        try:
            r = c.execute("SELECT * FROM dg_queue WHERE id=?", (int(jid),)).fetchone()
        except (TypeError, ValueError):
            continue
        if not r:
            continue
        out = delete_job(c, r)
        if out.get("error"):
            errors.append(out["error"])
        else:
            done += 1
            binned += out.get("binned", 0)
    return {"deleted": done, "binned": binned, "errors": errors[:5]}


def by_sound_all(c, which="notfound"):
    """Every not-found track: fetch its release and find it by how it sounds. One job per release (the others on that
    release are filed from the same download); releases with more tracks than the limit are skipped."""
    s = settings(c)
    lim = s["release_match_tracks"]
    rows = c.execute("""SELECT q.id, q.album_id, q.log, (SELECT COUNT(*) FROM tracks t WHERE t.album_id=q.album_id) n,
                               q.status, q.path, q.user, q.file
                        FROM dg_queue q WHERE q.status=? AND q.kind='track' AND q.album_id NOT LIKE 'ia:%'
                        ORDER BY q.id""", ("check" if which == "check" else "notfound",)).fetchall()
    seen, started, big, same, tried = set(), 0, 0, 0, 0
    for jid, aid, lg, n, st, path, user, file in rows:
        if not n or n > lim:
            big += 1
            continue
        vid = c.execute("SELECT video_id FROM dg_queue WHERE id=?", (jid,)).fetchone()[0]
        if relmatch_tried(c, aid, vid):
            tried += 1
            continue
        if aid in seen and st != "check":
            same += 1
            continue
        seen.add(aid)
        held = path if st == "check" and path and os.path.isfile(path) else None
        log = json.loads(lg or "[]") + ([f"held while matching: {user}|{file}|{held}"] if held else []) + ["release match requested"]
        c.execute("UPDATE dg_queue SET status='queued', not_before=?, error=NULL, log=?, updated=? WHERE id=?",
                  (now(), json.dumps(log[-60:]), now(), jid))
        started += 1
    c.commit()
    WORKER.kick()
    return {"started": started, "same_release": same, "too_big": big, "limit": lim, "tried": tried}


KEPT_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_kept (sha1 TEXT PRIMARY KEY, name TEXT, album_id TEXT, video_id TEXT,
                  path TEXT, at REAL)"""


def sha1_of(path):
    import hashlib
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def remote_name(p):
    return (p or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()


def tidy_kept(stem):
    """A kept file's own name, cleaned up: no track numbers, underscores, rip tags or doubled spaces.
    "07 - The Drum Club - Alchemy (Orbital's Phasers On Stun Mix) (1993)" ->
    "The Drum Club - Alchemy (Orbital's Phasers On Stun Mix)". Returns (name, artist, title)."""
    n = stem.replace("_", " ")
    n = re.sub(r"^\s*(?:\d{1,2}[-.]\d{1,3}|\d{1,3})\s*[-.)\]]+\s*", "", n)          # 07 - / 1-03. / 065. / 1.
    n = re.sub(r"^\s*[A-Da-d]\d{1,2}\s+", "", n)                                        # A1 / B2 (vinyl sides)
    n = re.sub(r"\s*[\[(](?:19|20)\d\d[\])]\s*$", "", n)                                   # trailing (1993)
    n = re.sub(r"\s*[\[(](?:flac|wav|aiff?|mp3|320|vinyl|web|cd|cdm|cds|lp|ep|promo|www\.[^)\]]+)[\])]\s*", " ", n, flags=re.I)
    n = re.sub(r"\s*-\s*(?:\d{1,2}[AB]|[A-G][#b]?m?)\s*-\s*\d{2,3}(?:\.\d)?\s*$", "", n)       # " - 7A - 118" key/BPM suffix
    n = re.sub(r"\s+", " ", n).strip(" -.")
    if " - " not in n and re.search(r"\w-\w", n):                    # scene style: artist-title-(mix)
        n = n.replace("-", " - ", 1)
    if n == n.lower():
        n = re.sub(r"(^|[\s(\[])(\w)", lambda m: m.group(1) + m.group(2).upper(), n)
    artist, _, title = n.partition(" - ")
    return n or stem, (artist.strip() if title else ""), (title.strip() if title else n)


def kept_identity(c, r, path):
    """What a kept file really is: AcoustID's answer, else its own tags, else its tidied file name.
    -> (artist, title, album, how)"""
    ac = ac_get(c, path) or {}
    rec = ac.get("as") or {}
    if ac.get("verdict") == "different" and rec.get("title"):
        return rec.get("artist") or "", rec["title"], "", "AcoustID"
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        f = File(path, easy=True)
        t = lambda k: ((f.get(k) or [""])[0] if f is not None and f.tags is not None else "").strip()
        if t("title") and t("artist"):
            return t("artist"), t("title"), t("album"), "its tags"
    except Exception:
        pass
    stem = os.path.splitext(os.path.basename((r["file"] or path).replace("\\", "/")))[0]
    _, artist, title = tidy_kept(stem)
    return artist, title, "", "its file name"


def keep_filed(c, r, s, digest=None):
    """You kept a file that wasn't the track: file it like any download (its own artist and name, converted,
    normalised, tagged, in the library so the quality and AcoustID checks see it) and put it in Done.
    -> (new path, how it was named)"""
    path = r["path"]
    artist, title, album, how = kept_identity(c, r, path)
    folder = os.path.join(root_dir(s), LANE_KEPT, safe(main_artist(artist) or artist or "Unknown artist"))
    if album:
        folder = os.path.join(folder, safe(album))
    name = safe(f"{artist} - {title}" if artist else title) or os.path.splitext(os.path.basename(path))[0]
    dest = unique(os.path.join(folder, name + os.path.splitext(path)[1].lower()))
    os.makedirs(folder, exist_ok=True)
    ac = ac_get(c, path)
    shutil.move(path, dest)
    dest, _ = maybe_convert(dest, s)
    UNDO_MOVES.append((path, dest))
    normalised = None
    if s.get("normalise", True):
        normalised, _ = peak_normalise(dest, s)
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        f = File(dest)
        if f is not None and f.tags is not None and r["status"] == "done":
            f.delete()                                   # none of the wanted track's tags
        f = File(dest, easy=True)
        if f is not None:
            if f.tags is None:
                f.add_tags()
            if artist:
                f["artist"] = artist
            f["title"] = title
            if album:
                f["album"] = album
            f.save()
    except Exception:
        pass
    key = "kept:" + (digest or sha1_of(dest))[:16]
    ext = os.path.splitext(dest)[1].lower().lstrip(".")
    c.execute("""INSERT OR REPLACE INTO dg_files (album_id, video_id, position, path, format, bitrate, verified, normalised)
                 VALUES (?,NULL,NULL,?,?,NULL,NULL,?)""", (key, dest, ext, normalised))
    if ac:
        ac.pop("ok", None)
        ac_store(c, dest, ac)
    if digest:
        c.execute("INSERT OR REPLACE INTO dg_kept VALUES (?,?,?,?,?,?)",
                  (digest, remote_name(r["file"] or r["path"]), r["album_id"], r["video_id"], dest, now()))
    label = f"{artist} - {title}" if artist else title
    c.execute("""INSERT INTO dg_queue (album_id, video_id, kind, origin, status, query, user, file, log, path, created, updated)
                 VALUES (?,NULL,'track','kept','done',?,?,?,?,?,?,?)""",
              (key, label, r["user"], r["file"], json.dumps([f"kept (not the track you wanted), named from {how}"]), dest, now(), now()))
    return dest, how


def redownload(c, names):
    """Delete downloaded files (matched by file name) and download those tracks again; the deleted
    file is never used again."""
    out = []
    for n in names:
        rows = c.execute("SELECT album_id, video_id, path FROM dg_files WHERE path LIKE ?", ("%" + os.sep + n,)).fetchall()
        for aid, vid, path in rows:
            job = c.execute("""SELECT id FROM dg_queue WHERE album_id=? AND video_id IS ? AND kind='track'
                               ORDER BY updated DESC""", (aid, vid)).fetchone()
            if job:
                c.execute("UPDATE dg_queue SET path=?, status='done' WHERE id=?", (path, job[0]))
                action(c, job[0], "reject", {})
                out.append([n, "deleted, searching again", job[0]])
            else:
                if os.path.isfile(path):
                    os.remove(path)
                c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id IS ? AND path=?", (aid, vid, path))
                c.commit()
                jid = enqueue(c, aid, vid, origin="redownload", kind="track")
                out.append([n, "deleted, queued again", jid])
        if not rows:
            out.append([n, "not found in the library", None])
    try:
        import rekordbox
        rekordbox.mark_dirty()
    except Exception:
        pass
    return {"done": out}


def sweep_mix_cuts(connect):
    """Downloads waiting to be checked that are cuts from DJ-mixed CDs: reject them and look for a proper copy."""
    def run():
        time.sleep(20)
        try:
            c = connect()
            # names read from video titles like "Mother...Funk Bomb" were split wrongly before: read them again
            for aid, vid in c.execute("""SELECT l.album_id, l.video_id FROM dg_video_label l JOIN youtube_videos y ON y.id=l.video_id
                                         WHERE l.src='youtube' AND y.title NOT LIKE '% - %'
                                         AND (y.title LIKE '%..%' OR y.title LIKE '%…%' OR y.title LIKE '%--%')""").fetchall():
                c.execute("DELETE FROM dg_video_label WHERE album_id=? AND video_id=?", (aid, vid))
                try:
                    track_info(c, aid, vid)
                except Exception:
                    pass
            c.commit()
            if not settings(c).get("reject_mix_cuts", True):
                c.close()
                return
            rows = c.execute("SELECT id, path FROM dg_queue WHERE status='check' AND path IS NOT NULL").fetchall()
            n = 0
            for jid, path in rows:
                if not os.path.isfile(path):
                    continue
                cut, a, b = mix_cut(path)
                if cut:
                    log = json.loads(c.execute("SELECT log FROM dg_queue WHERE id=?", (jid,)).fetchone()[0] or "[]")
                    log.append(f"looks cut from a DJ-mixed CD: starts ({a:.0f} dB) and ends ({b:.0f} dB) mid-music")
                    c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps(log), jid))
                    action(c, jid, "reject", {})
                    n += 1
            if n:
                print(f"Rejected {n} downloads waiting to be checked that were cut from DJ-mixed CDs; looking again")
            # held files that sound nothing like the track and don't name its artist: wrong songs, look again
            for jid, aid, vid, path, score in c.execute("""SELECT id, album_id, video_id, path, verify_score FROM dg_queue
                                                           WHERE status='check' AND kind='track' AND verify_score IS NOT NULL
                                                           AND verify_score < 0.003 AND path IS NOT NULL""").fetchall():
                try:
                    ma = norm(main_artist(track_info(c, aid, vid)["artist"]))
                except Exception:
                    continue
                if ma and ma not in norm(path.replace("\\", "/")):
                    lg = json.loads(c.execute("SELECT log FROM dg_queue WHERE id=?", (jid,)).fetchone()[0] or "[]")
                    lg.append("sounds nothing like it and the artist isn't in the name - wrong song, looking again")
                    c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps(lg[-60:]), jid))
                    action(c, jid, "reject", {})
            c.commit()
            # the sound check now also tries bigger speed/pitch differences: look at the rest again and file
            # the ones that now clearly match (same as a download that matched first time)
            if settings(c).get("verify", True):
                import verify
                rows = c.execute("""SELECT id, album_id, video_id, path, log FROM dg_queue WHERE status='check'
                                    AND kind='track' AND path IS NOT NULL AND video_id NOT LIKE 'pos:%'""").fetchall()
                m = 0
                for jid, aid, vid, path, lg in rows:
                    log = json.loads(lg or "[]")
                    if not os.path.isfile(path) or any(x.startswith("rechecked with wider speed range") for x in log):
                        continue
                    try:
                        info = track_info(c, aid, vid)
                        ref = WORKER.reference(c, info)
                        if not ref:
                            continue
                        v = verify.compare(ref, path, WORKER.cache)
                    except Exception:
                        continue
                    log.append(f"rechecked with wider speed range: fingerprint {v['score']:.3f} at speed {v['speed']}")
                    c.execute("UPDATE dg_queue SET log=?, verify_score=? WHERE id=?", (json.dumps(log[-60:]), v["score"], jid))
                    c.commit()
                    if verify.verdict(v["score"]) > 0:
                        action(c, jid, "accept", {"auto": True})
                        m += 1
                if m:
                    print(f"{m} downloads waiting to be checked match after all (different speed/pitch) - filed them")
                flag_partials(c)
            # once: remember the files kept before Digger recorded them, so the same file isn't kept twice
            if not c.execute("SELECT 1 FROM dg_settings WHERE key='kept_names_v1'").fetchone():
                k = 0
                for jid_, aid_, vid_, lg_ in c.execute("SELECT id, album_id, video_id, log FROM dg_queue WHERE log LIKE '%kept as it came, in%'").fetchall():
                    lines = json.loads(lg_ or "[]")
                    for i_, x in enumerate(lines):
                        if x.startswith("kept as it came, in") and i_ + 1 < len(lines) and lines[i_ + 1].startswith("rejected ") \
                                and ": " in lines[i_ + 1]:
                            name = remote_name(lines[i_ + 1].split(": ", 1)[1])
                            c.execute("INSERT OR IGNORE INTO dg_kept VALUES (?,?,?,?,?,?)",
                                      (f"name:{aid_}|{vid_}|{name}", name, aid_, vid_, None, now()))
                            k += 1
                c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('kept_names_v1', ?)", (json.dumps({"n": k}),))
                c.commit()
            # once: files kept "as they came" in _Kept were never converted - bring them in line
            if not c.execute("SELECT 1 FROM dg_settings WHERE key='kept_convert_v1'").fetchone():
                st = settings(c)
                kept = os.path.join(root_dir(st), KEEP_DIR)
                done_n, errs = 0, 0
                if st.get("lossless_to") and os.path.isdir(kept):
                    for dp, _, fs in os.walk(kept):
                        for f in fs:
                            p_ = os.path.join(dp, f)
                            if os.path.splitext(f)[1].lower().lstrip(".") not in CONVERTIBLE:
                                continue
                            newp, err = maybe_convert(p_, st)
                            if err:
                                errs += 1
                            elif newp != p_:
                                done_n += 1
                c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('kept_convert_v1', ?)",
                          (json.dumps({"converted": done_n, "errors": errs}),))
                c.commit()
                print(f"Converted {done_n} kept files in {KEEP_DIR}" + (f" ({errs} couldn't be)" if errs else ""))
            c.close()
        except Exception as e:
            print("mix-cut sweep failed:", e)
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ track info

def file_seconds(path):
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        f = File(path)
        if f is not None and f.info and f.info.length:
            return float(f.info.length)
    except Exception:
        pass
    try:
        import verify
        ff = verify.tools()["ffmpeg"]
        r = subprocess.run([ff, "-nostdin", "-i", path, "-f", "null", "-"], capture_output=True, text=True, timeout=300)
        m = re.findall(r"time=(\d+):(\d+):([\d.]+)", r.stderr)
        if m:
            h, mi, se = m[-1]
            return int(h) * 3600 + int(mi) * 60 + float(se)
    except Exception:
        pass
    return None


HOLD_DIR = "Check"              # files waiting for you to say if they're the track (was "_To check", then "Needs you")
OLD_HOLD = "_To check"
OLD_HOLDS = (OLD_HOLD, "Needs you")
# the download folder, split like the Downloads lanes: Done/Artist/Release (Year)/..., Could be better/..., Kept/...
LANE_DONE, LANE_BETTER, LANE_KEPT = "Done", "Could be better", "Kept"
LANES = (LANE_DONE, LANE_BETTER, LANE_KEPT)


def is_held(p):
    return bool(p) and any((os.sep + h + os.sep) in p for h in (HOLD_DIR, *OLD_HOLDS))
KEEP_DIR = "_Kept"            # files you kept that weren't the track you were after


def file_download(c, info, s, root, src, bitrate, log, verified=None):
    """Put a downloaded file in the library: Artist/Release folder, its proper name, converted and tagged."""
    ext = os.path.splitext(src)[1].lower().lstrip(".")
    dest = unique(dest_for(info, s, ext, root))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(src, dest)
    dest, cerr = maybe_convert(dest, s)
    if cerr:
        log.append(cerr)
    elif not dest.endswith("." + ext):
        log.append(f"converted {ext} to {os.path.splitext(dest)[1][1:]}")
    ext = os.path.splitext(dest)[1].lower().lstrip(".")
    normalised = None
    if s.get("normalise", True):
        normalised, nerr = peak_normalise(dest, s)
        if nerr:
            log.append(nerr)
        elif normalised:
            log.append(f"peak-normalised to {s.get('normalise_db', -0.3)} dB ({normalised:+.1f} dB)")
    terr = tag(dest, info, s=s, img=artwork(c, info))
    if terr:
        log.append(terr)
    c.execute("""INSERT OR REPLACE INTO dg_files (album_id, video_id, position, path, format, bitrate, verified, normalised)
                 VALUES (?,?,?,?,?,?,?,?)""", (info["album_id"], info["video_id"], info["position"], dest, ext, bitrate, verified,
                                              normalised if normalised is not None else (0.0 if ext not in NORM_EXT else None)))
    return dest


def like_downloaded(c, info, s, log):
    if s.get("like_on_download", True) and info["video_id"]:
        if not c.execute("""SELECT 1 FROM user_interactions WHERE album_id=? AND video_id=?
                            AND interaction_type='liked'""", (info["album_id"], info["video_id"])).fetchone():
            c.execute("INSERT INTO user_interactions (album_id, interaction_type, video_id) VALUES (?, 'liked', ?)",
                      (info["album_id"], info["video_id"]))
            log.append("liked it")


def flag_short(c, aid, vid, path, L):
    """A downloaded file that's far too short to be the track (a sample or preview that got through
    before the length check existed): put it in the Downloads list as 'check' so you can bin it."""
    msg = f"This file is only {int(L // 60)}:{int(L % 60):02d} long - probably not the track"
    r = c.execute("SELECT id FROM dg_queue WHERE album_id=? AND video_id IS ? ORDER BY id DESC LIMIT 1", (aid, vid)).fetchone()
    if r:
        c.execute("UPDATE dg_queue SET status='check', error=?, path=?, updated=? WHERE id=?", (msg, path, now(), r[0]))
    else:
        c.execute("""INSERT INTO dg_queue (album_id, video_id, kind, origin, status, error, path, file, created, updated)
                     VALUES (?,?,?,?,?,?,?,?,?,?)""", (aid, vid, "track", "grab", "check", msg, path,
                                                     os.path.basename(path), now(), now()))
    c.commit()
    print(f"Flagged {os.path.basename(path)}: {msg}")


LOW_KHZ = 19.0


def measure_khz(c, aid, vid, path):
    """Check a download: how high it really reaches (under 19 kHz: a low bitrate somewhere in its past, or a WAV/FLAC
    made from an MP3) and verify.inspect's other checks. The results go in dg_quality, where Downloads reads them."""
    import verify
    if not os.path.isfile(path):
        return
    lossless = os.path.splitext(path)[1].lower() in LOSSLESS_EXT
    try:
        info = verify.inspect(path)
    except Exception as e:
        print(f"couldn't check {os.path.basename(path)}: {e}")
        info = {"error": str(e)[:150]}
    khz, wall = info.get("khz"), info.get("wall") if lossless else None
    if wall:                                   # made from an MP3: counts as under 19 kHz, so Upscale is offered
        khz = min(khz or wall, LOW_KHZ - 0.1)
    c.execute("UPDATE dg_files SET khz=? WHERE album_id=? AND video_id IS ? AND path=?", (khz or -1, aid, vid, path))
    st = os.stat(path)
    c.execute("""INSERT OR REPLACE INTO dg_quality (path, khz, mtime, size, at, wall, info, ref) VALUES (?,?,?,?,?,?,?,NULL)""",
              (path, khz or -1, st.st_mtime, st.st_size, now(), wall, json.dumps(info)))
    if khz and khz < LOW_KHZ and "[YT" not in path and not c.execute(
            "SELECT 1 FROM dg_queue WHERE album_id=? AND video_id IS ? AND kind='track'", (aid, vid)).fetchone():
        # cleared from the list earlier: bring it back so you can act on it
        c.execute("""INSERT INTO dg_queue (album_id, video_id, kind, origin, status, path, file, created, updated, log)
                     VALUES (?,?,?,?,?,?,?,?,?,?)""", (aid, vid, "track", "quality", "done", path, os.path.basename(path),
                                                       now(), now(), json.dumps([f"measured: the file only reaches {khz} kHz"])))
    c.commit()


# ------------------------------------------------------------ how high the audio reaches, for any folder of music
AUDIO_EXT = (".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav", ".aif", ".aiff", ".alac")
QSCAN = {"running": False, "stop": False, "root": None, "done": 0, "total": 0, "current": "", "error": None}
QUALITY_SCHEMA = """CREATE TABLE IF NOT EXISTS dg_quality (path TEXT PRIMARY KEY, khz REAL, mtime REAL, size INTEGER, at REAL,
                    wall REAL)"""
LOSSLESS_EXT = (".wav", ".aiff", ".aif", ".flac", ".alac")


def _quality_table(c):
    c.execute(QUALITY_SCHEMA)
    cols = [r[1] for r in c.execute("PRAGMA table_info(dg_quality)")]
    if "wall" not in cols:
        c.execute("ALTER TABLE dg_quality ADD COLUMN wall REAL")
        c.execute("DELETE FROM dg_quality")                 # measured before the wall check: measure again
    if "info" not in cols:
        c.execute("ALTER TABLE dg_quality ADD COLUMN info TEXT")     # verify.inspect: what the file really is
        c.execute("ALTER TABLE dg_quality ADD COLUMN ref TEXT")      # verify.reference: against another copy
    c.commit()


def _ref_info(c, path, info):
    """What to look for when comparing a file with another copy: Digger's own record of it, else its tags,
    else its name ("Artist - Title")."""
    f = c.execute("SELECT album_id, video_id FROM dg_files WHERE path=? AND video_id IS NOT NULL", (path,)).fetchone() \
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_files'").fetchone() else None
    if f:
        try:
            t = track_info(c, f[0], f[1])
            return {"artist": main_artist(t["artist"]), "title": t["title"] or t["base"], "seconds": t.get("seconds"),
                    "yt": f[1] if not str(f[1]).startswith(("bc:", "ia:", "webv:")) else None}
        except Exception:
            pass
    artist, title = (info or {}).get("artist") or "", (info or {}).get("title") or ""
    if not (artist and title):
        stem = os.path.splitext(os.path.basename(path))[0]
        stem = re.sub(r"^\s*\d{1,3}[\s.\-_]+", "", stem)              # a leading track number
        if " - " in stem:
            artist, title = [x.strip() for x in stem.split(" - ", 1)]
        else:
            title = title or stem
    return {"artist": artist, "title": title, "seconds": None, "yt": None}


def quality_scan(connect, root, deep=False, only_ac=False):
    """Check every audio file under root, one at a time in the background: how high it reaches (a low bitrate MP3,
    or a WAV/FLAC/320 made from one), plus verify.inspect's checks. With deep, each is also compared with another
    copy of the track (Bandcamp, else YouTube) and its usual length (the release, else MusicBrainz).
    Files checked before and unchanged are skipped."""
    if QSCAN["running"]:
        return {"error": "A scan is already running"}
    root = os.path.expanduser(root or "")
    if not os.path.isdir(root):
        return {"error": f"Couldn't find the folder {root}"}
    QSCAN.update(running=True, stop=False, root=root, done=0, total=0, current="", error=None, deep=bool(deep), only_ac=bool(only_ac))

    def run():
        import verify
        c = connect()
        c.row_factory = sqlite3.Row
        try:
            files = []
            for d, dirs, names_ in os.walk(root):
                dirs[:] = [x for x in dirs if not x.startswith(".")]
                files += [os.path.join(d, n) for n in names_ if n.lower().endswith(AUDIO_EXT) and not n.startswith("._")]
            QSCAN["total"] = len(files)
            for p in files:
                if QSCAN["stop"]:
                    break
                QSCAN["current"] = os.path.basename(p)
                try:
                    ac_scan_one(c, p)
                    if only_ac:
                        QSCAN["done"] += 1
                        continue
                    st = os.stat(p)
                    old = c.execute("SELECT mtime, size, info, ref, khz FROM dg_quality WHERE path=?", (p,)).fetchone()
                    changed = not old or old["mtime"] != st.st_mtime or old["size"] != st.st_size
                    if changed or not old["info"]:
                        try:
                            info = verify.inspect(p)
                        except Exception as e:
                            info = {"error": str(e)[:150]}
                        khz, wall = info.get("khz"), info.get("wall")
                        c.execute("""INSERT OR REPLACE INTO dg_quality (path, khz, mtime, size, at, wall, info, ref)
                                     VALUES (?,?,?,?,?,?,?,?)""", (p, khz or -1, st.st_mtime, st.st_size, now(), wall,
                                                                   json.dumps(info), None if changed else old["ref"]))
                        c.commit()
                    row = c.execute("SELECT khz, info, ref FROM dg_quality WHERE path=?", (p,)).fetchone()
                    if deep and not row["ref"]:
                        QSCAN["current"] = os.path.basename(p) + " (comparing)"
                        info = json.loads(row["info"] or "{}")
                        ri = _ref_info(c, p, info)
                        ri["khz"] = row["khz"] if row["khz"] and row["khz"] > 0 else None
                        import bandcamp
                        try:
                            ref = verify.reference(p, ri, WORKER.cache or os.path.join(os.path.expanduser("~"), ".digger-cache"),
                                                   find_bandcamp=bandcamp.find_track, log=lambda m: None)
                        except Exception as e:
                            ref = {"error": str(e)[:150], "flags": {}, "notes": {}}
                        ref["looked_for"] = f"{ri['artist']} - {ri['title']}"
                        c.execute("UPDATE dg_quality SET ref=? WHERE path=?", (json.dumps(ref), p))
                        c.commit()
                except OSError:
                    pass
                QSCAN["done"] += 1
        except Exception as e:
            QSCAN["error"] = str(e)[:200]
        finally:
            QSCAN.update(running=False, current="")
            c.close()

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


# ------------------------------------------------------------------ AcoustID results, by file
AC_SCHEMA = "CREATE TABLE IF NOT EXISTS dg_acoustid (path TEXT PRIMARY KEY, data TEXT, at REAL, ok INTEGER)"


def ac_store(c, path, res):
    c.execute(AC_SCHEMA)
    c.execute("INSERT OR REPLACE INTO dg_acoustid VALUES (?,?,?,NULL)", (path, json.dumps(res), now()))
    c.commit()


def ac_get(c, path):
    try:
        r = c.execute("SELECT data, ok FROM dg_acoustid WHERE path=?", (path,)).fetchone()
    except sqlite3.OperationalError:
        return None
    if not r:
        return None
    d = json.loads(r[0] or "{}")
    d["ok"] = r[1]
    return d


AC_SURE = 0.9


def ac_sure_name(res):
    """(artist, title) when AcoustID is sure the file is something named differently, else None."""
    if not res or res.get("verdict") != "different":
        return None
    rec = res.get("as") or {}
    if not rec.get("title") or float(rec.get("score") or 0) < AC_SURE:
        return None
    return rec.get("artist") or "", rec["title"]


PATH_TABLES = ("dg_files", "dg_queue", "dg_acoustid", "dg_quality")


def repath(c, old, new, folder=False):
    """A file (or, with folder=True, everything under a folder) moved: everything that points at it follows."""
    for t in PATH_TABLES:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
            continue
        if folder:
            a, b = old.rstrip(os.sep) + os.sep, new.rstrip(os.sep) + os.sep
            # lower(): a Mac's disk ignores case, so "Leftfield/..." and "LeftField/..." can both point into this folder
            c.execute(f"UPDATE OR IGNORE {t} SET path=? || substr(path, ?) WHERE lower(substr(path, 1, ?))=lower(?)", (b, len(a) + 1, len(a), a))
            c.execute(f"UPDATE OR IGNORE {t} SET path=? WHERE lower(path) IN (lower(?), lower(?))", (new.rstrip(os.sep), old.rstrip(os.sep), a))
        else:
            c.execute(f"UPDATE OR IGNORE {t} SET path=? WHERE path=?", (new, old))


def ac_rename(c, path):
    """A filed download AcoustID is sure is named wrong: rename the file and rewrite its artist and title tags
    to AcoustID's, in the same folder. Everything that points at the file follows it."""
    res = ac_get(c, path)
    name = ac_sure_name(res)
    if not name or not os.path.isfile(path):
        return None
    artist, title = name
    new = unique(os.path.join(os.path.dirname(path), safe(f"{artist} - {title}" if artist else title) + os.path.splitext(path)[1]))
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        f = File(path, easy=True)
        if f is not None:
            if f.tags is None:
                f.add_tags()
            if artist:
                f["artist"] = artist
            f["title"] = title
            f.save()
    except Exception:
        pass
    if new != path:
        shutil.move(path, new)
        UNDO_MOVES.append((path, new))
    repath(c, path, new)
    c.execute("UPDATE dg_acoustid SET ok=1 WHERE path=?", (new,))
    for (jid, lg) in c.execute("SELECT id, log FROM dg_queue WHERE path=?", (new,)).fetchall():
        c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps((json.loads(lg or "[]") + [f"renamed as AcoustID knows it: {artist} - {title}"])[-60:]), jid))
    c.commit()
    try:
        import rekordbox
        rekordbox.mark_dirty()
    except Exception:
        pass
    return new


def ac_rename_sure(c):
    """Every download AcoustID is sure is named wrong, and that sounds like its original: take AcoustID's name.
    Files waiting to be checked that match the original get filed under it; filed ones are renamed."""
    c.execute(AC_SCHEMA)
    done = 0
    for p, data, ok in c.execute("SELECT path, data, ok FROM dg_acoustid").fetchall():
        if ok or not ac_sure_name(json.loads(data or "{}")):
            continue
        j = c.execute("SELECT id, status, error FROM dg_queue WHERE path=?", (p,)).fetchone()
        if j and j[1] == "check":
            if "it does match the YouTube audio" in (j[2] or ""):
                if not (action(c, j[0], "accept", {"acname": True}) or {}).get("error"):
                    done += 1
        elif c.execute("SELECT 1 FROM dg_files WHERE path=?", (p,)).fetchone():
            if ac_rename(c, p):
                done += 1
    return {"ok": True, "renamed": done}


def ac_finding(res):
    """The AcoustID line for a file's findings (a flag only when the names disagree and you haven't said it's fine)."""
    import acoustid_check
    if not res or res.get("verdict") not in ("match", "different"):
        return None
    if res["verdict"] == "different" and not res.get("ok"):
        return {"t": acoustid_check.describe(res), "bad": True, "named": True}
    return {"t": acoustid_check.describe(res) + (" (you said it's right)" if res.get("ok") else ""), "ok": True}


def _mmss(sec):
    sec = abs(int(sec))
    return f"{sec // 60}:{sec % 60:02d}" if sec >= 60 else f"{sec} s"


def quality_findings(path, khz, wall, info, ref):
    """Plain-English findings for one file: [{"t": text, "bad": is it a fault}]."""
    out = []
    lossless = os.path.splitext(path)[1].lower() in LOSSLESS_EXT
    if khz and khz > 0:
        if lossless and wall:
            out.append({"t": f"Stops dead at {wall} kHz: made from an MP3 (fake lossless)", "bad": True})
        elif khz < LOW_KHZ:
            out.append({"t": f"Only reaches {khz} kHz: a low-bitrate MP3 somewhere in its past", "bad": True})
    f, n = (info or {}).get("flags") or {}, (info or {}).get("notes") or {}
    if "upsampled" in f:
        out.append({"t": f"{(info.get('sr') or 0) / 1000:g} kHz file with nothing above {f['upsampled']} kHz: upsampled, not real hi-res", "bad": True})
    if "padded" in f:
        out.append({"t": "Says 24-bit, but the bottom 8 bits are empty: really 16-bit", "bad": True})
    if f.get("mono"):
        out.append({"t": "Both channels are identical: mono", "bad": True})
    r = ref or {}
    rf, rn, src = r.get("flags") or {}, r.get("notes") or {}, r.get("ref") or "the other copy"
    if n.get("clipped"):
        # only a fault when it was added after release: the file is more squashed than the store's copy
        added = "louder" in rf or (rn.get("vs_plr") is not None and rn["vs_plr"] < -1.5)
        if added:
            out.append({"t": f"Clips about {n['clipped']} times a minute, and it's more squashed than {src}'s copy: "
                             "the clipping was added after release", "bad": True})
        elif r.get("ref") and rn.get("vs_plr") is not None:
            out.append({"t": f"Clips about {n['clipped']} times a minute, the same as {src}'s copy: the master is made that way", "bad": False})
        else:
            out.append({"t": f"Clips about {n['clipped']} times a minute (may be how it was mastered - compare it to find out)", "bad": False})
    if n.get("crackle"):
        out.append({"t": f"Vinyl crackle (about {round(n['crackle'])} clicks a minute): a vinyl rip", "bad": False})
    if "starts_loud" in n:
        out.append({"t": "Starts in the middle of the music: the beginning may be cut", "bad": False})
    if "ends_loud" in n:
        out.append({"t": "Ends in the middle of the music: cut short, or no fade", "bad": False})
    if n.get("plr") is not None and n["plr"] < 7:
        out.append({"t": f"Very squashed: peaks only {n['plr']} dB above its loudness", "bad": False})
    if "nomatch" in rf:
        out.append({"t": f"Doesn't sound like {rf['nomatch']}'s copy of {r.get('looked_for') or 'the track'}: a different track or version?", "bad": True})
    if "length" in rf:
        d = rf["length"]["diff"]
        out.append({"t": f"{_mmss(d)} {'longer' if d > 0 else 'shorter'} than {rf['length']['vs']} lists: another version or edit", "bad": True})
    if "speed" in rf:
        sp = rf["speed"]
        out.append({"t": f"Plays {abs(sp['pct'])}% {'faster' if sp['pct'] > 0 else 'slower'} than {sp['vs']}" +
                    (" (or the YouTube upload is the one that's off)" if sp["vs"] == "YouTube" else ""), "bad": True})
    if "partial" in rf:
        out.append({"t": "Only part of the track: it " + rf["partial"], "bad": True})
    if "below_ref" in rf:
        out.append({"t": f"Reaches {rf['below_ref']['khz']} kHz, but Bandcamp's own stream reaches {rf['below_ref']['ref']}", "bad": True})
    if "louder" in rf:
        out.append({"t": f"{rf['louder']['db']} dB louder and more squashed than {rf['louder']['vs']}: remastered or re-limited", "bad": False})
    if rn.get("quieter"):
        out.append({"t": f"{abs(rn['quieter'])} dB quieter than {src}: a vinyl rip or an older master?", "bad": False})
    if r.get("error"):
        out.append({"t": f"Not compared: {r['error']}", "bad": False, "info": True})
    elif r.get("ref") and not rf:
        out.append({"t": f"Matches {src}" + (f" and the length {r.get('want_src')} lists" if r.get("want") else ""), "ok": True})
    return out


def ac_scan_one(c, p):
    """AcoustID for one file in a scan, if there's a key and it hasn't been checked since it last changed."""
    try:
        key = (settings(c).get("acoustid_key") or "").strip()
    except sqlite3.OperationalError:
        return
    if not key:
        return
    c.execute(AC_SCHEMA)
    old = c.execute("SELECT at FROM dg_acoustid WHERE path=?", (p,)).fetchone()
    if old and old[0] >= os.path.getmtime(p):
        return
    QSCAN["current"] = os.path.basename(p) + " (AcoustID)"
    f = c.execute("SELECT album_id, video_id FROM dg_files WHERE path=? AND video_id IS NOT NULL", (p,)).fetchone() \
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_files'").fetchone() else None
    info = None
    if f:
        try:
            info = track_info(c, f[0], f[1])
        except Exception:
            info = None
    if not info:
        ri = _ref_info(c, p, None)
        info = {"artist": ri["artist"], "title": ri["title"], "base": ri["title"], "video_id": None}
    import acoustid_check, official
    res = acoustid_check.check(c, key, p, info, official.official_names)
    if res["verdict"] == "error":
        if "key" in (res.get("error") or ""):
            QSCAN["error"] = res["error"]
            QSCAN["stop"] = True
        return
    ac_store(c, p, res)


def quality_report(c, root=None):
    """Every checked file under root with something wrong or worth knowing, worst first."""
    root = os.path.expanduser(root or "")                # no folder: everything checked, downloads included
    rows = c.execute("SELECT path, khz, wall, info, ref FROM dg_quality WHERE path LIKE ?",
                     ((root.rstrip("/") + "/%") if root else "%",)).fetchall()
    low, compared = [], 0
    for p, k, wall, info, ref in rows:
        if not os.path.exists(p):
            continue
        info, ref = json.loads(info or "null"), json.loads(ref or "null")
        compared += bool(ref and ref.get("ref"))
        fs = quality_findings(p, k, wall, info, ref)
        acf = ac_finding(ac_get(c, p))
        if acf:
            fs.append(acf)
        bad = [x for x in fs if x.get("bad")]
        notes = [x for x in fs if not x.get("bad") and not x.get("ok") and not x.get("info")]
        if not bad and not notes:
            continue
        lossless = os.path.splitext(p)[1].lower() in LOSSLESS_EXT
        low.append({"path": p, "khz": (wall if lossless and wall else k) if k and k > 0 else None,
                    "kind": "lossless" if lossless else "lossy", "bad": len(bad),
                    "why": "fake" if lossless and wall else ("low" if k and 0 < k < LOW_KHZ else ("bad" if bad else "note")),
                    "findings": fs})
    seen = {x["path"] for x in low} | {r[0] for r in rows}
    try:
        for p, data, ok in c.execute("SELECT path, data, ok FROM dg_acoustid WHERE path LIKE ?", ((root.rstrip("/") + "/%") if root else "%",)):
            if p in seen or not os.path.exists(p):
                continue
            res = json.loads(data or "{}"); res["ok"] = ok
            f = ac_finding(res)
            if f and f.get("bad"):
                low.append({"path": p, "khz": None, "kind": "lossless" if os.path.splitext(p)[1].lower() in LOSSLESS_EXT else "lossy",
                            "bad": 1, "why": "named", "findings": [f]})
    except sqlite3.OperationalError:
        pass
    low.sort(key=lambda x: (-x["bad"], x["khz"] or 99))
    ours = {}                                  # which of them Digger downloaded (so it knows what to look for)
    paths = [x["path"] for x in low]
    has_files = c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_files'").fetchone()
    for i in range(0, len(paths) if has_files else 0, 500):
        part = paths[i:i + 500]
        for path, aid, vid in c.execute(f"""SELECT path, album_id, video_id FROM dg_files WHERE video_id IS NOT NULL
                                            AND path IN ({','.join('?' * len(part))})""", part):
            ours[path] = (aid, vid)
    for x in low:
        x["digger"] = x["path"] in ours
        if x["digger"]:
            x["album_id"], x["video_id"] = ours[x["path"]]
    return {"scan": dict(QSCAN), "measured": len(rows), "compared": compared, "low": low,
            "unreadable": sum(1 for r in rows if not r[1] or r[1] < 0)}


RATE = {}      # job id -> (first seen time, first pct, last time, last pct, total bytes): speed and time left on the row


def note_rate(jid, pct, total):
    """A download moved on: remember enough to show its speed and time left."""
    t = time.time()
    r = RATE.get(jid)
    if not r or pct < r[3] or pct <= 0:
        RATE[jid] = (t, pct, t, pct, total or 0)
    else:
        RATE[jid] = (r[0], r[1], t, pct, total or r[4])


def rate_of(jid):
    """-> (bytes per second, seconds left) or (None, None), over the last stretch of the download."""
    r = RATE.get(jid)
    if not r or not r[4] or r[2] - r[0] < 2 or r[3] <= r[1]:
        return None, None
    bps = (r[3] - r[1]) / 100 * r[4] / (r[2] - r[0])
    if time.time() - r[2] > 30:
        return 0, None                                        # stalled
    left = (100 - r[3]) / 100 * r[4] / bps if bps > 0 else None
    return bps, left


LOSSY_EXT = ("mp3", "m4a", "aac", "ogg", "opus")


def _khz(c, path):
    r = c.execute("SELECT khz FROM dg_files WHERE path=?", (path,)).fetchone()
    if r and r[0] and r[0] > 0:
        return r[0]
    try:
        import verify
        return verify.bandwidth(verify.decode(path, max(0.0, (file_seconds(path) or 0) * 0.4), 30, sr=44100))
    except Exception:
        return None


def replace_verdict(c, old, old_score, got, ac, new_score):
    """Replace: does the new copy beat the file you have? It must be more sure to be the track (a closer match to the
    original, or AcoustID knows it by its name where it didn't before), or as sure and better quality.
    -> None to take it, else why not."""
    try:
        old_score = float(old_score) if old_score not in (None, "") else None
    except ValueError:
        old_score = None
    old_ac = (ac_get(c, old) or {}).get("verdict")
    new_ac = (ac or {}).get("verdict")
    if new_ac == "match" and old_ac != "match":
        return None                                    # AcoustID now knows it by its name: surer
    import verify
    tier = lambda sc: None if sc is None else verify.verdict(sc)     # 1 matches the original, 0 unsure, -1 doesn't
    nt, ot = tier(new_score), tier(old_score)
    if nt is not None and (ot is None or nt > ot):
        return None                                    # a clearer match with the original than yours: surer
    if nt is not None and ot is not None and nt < ot:
        return f"a looser match than your copy ({new_score:.3f} vs {old_score:.3f})"
    # as sure: it has to be better quality
    ne, oe = os.path.splitext(got)[1].lower().lstrip("."), os.path.splitext(old)[1].lower().lstrip(".")
    if ne not in LOSSY_EXT and oe in LOSSY_EXT:
        return None                                    # lossless for your lossy copy
    if ne in LOSSY_EXT and oe not in LOSSY_EXT:
        return "lossy, and your copy is lossless"
    if ne in LOSSY_EXT:
        was, now_ = _khz(c, old) or 0, _khz(c, got)
        if not now_ or now_ < max(LOW_KHZ, was + 0.5):
            return f"only reaches {now_ or '?'} kHz, no better than yours"
        return None
    return "no surer or better than your copy"


def look_for_better(c, album_id, video_id, replace, jid=None, results=None, note=None, reject=None):
    """The one way Digger replaces a download with a better copy (the ⋯ menu, the quality list, someone unlocking a
    lossless copy): the track's job goes back in the queue as origin 'better'. replace is the file the new copy
    replaces once it arrives and checks out (a lossy copy only counts if it reaches higher); it may already be in
    the Trash. results: a copy already chosen (no new search). reject: (user, file) never to take again."""
    if jid is None:
        r = c.execute("SELECT id FROM dg_queue WHERE album_id=? AND video_id IS ? AND kind='track' ORDER BY id DESC LIMIT 1",
                      (album_id, video_id)).fetchone()
        jid = r[0] if r else enqueue(c, album_id, video_id, origin="better", kind="track")
        if not jid:
            return None
    lg = json.loads((c.execute("SELECT log FROM dg_queue WHERE id=?", (jid,)).fetchone() or ["[]"])[0] or "[]")
    if reject and reject[0] and reject[1]:
        mark_wrong(c, {"album_id": album_id, "video_id": video_id, "user": reject[0], "file": reject[1]})
        lg.append(f"rejected {reject[0]}: {reject[1]}")
    note = note or (f"Looking for a better copy - {os.path.basename(replace)} stays until one arrives"
                    if replace and os.path.isfile(replace) else "Looking for a better copy")
    lg.append(note)
    if replace:
        lg.append(f"replace: {replace}")
    c.execute("""UPDATE dg_queue SET status='queued', origin='better', not_before=?, path=NULL, verify_score=NULL,
                 results=?, error=?, log=?, updated=? WHERE id=?""",
              (now(), json.dumps(results) if results else None, note, json.dumps(lg[-60:]), now(), jid))
    c.commit()
    WORKER.kick()
    return jid


def quality_replace(c, paths, search=True):
    """Low-quality files from a folder scan: move each to the Trash. One Digger downloaded is looked for again,
    never from the same person's same file, and a lossy copy only counts if it reaches 19 kHz or more."""
    trashed, searching, errors = 0, 0, []
    for path in paths or []:
        path = str(path)
        c.execute(AC_SCHEMA)
        if not c.execute("SELECT 1 FROM dg_quality WHERE path=? UNION SELECT 1 FROM dg_acoustid WHERE path=?", (path, path)).fetchone():
            errors.append(f"{os.path.basename(path)} wasn't in the scan"); continue
        f = c.execute("SELECT album_id, video_id FROM dg_files WHERE path=? AND video_id IS NOT NULL", (path,)).fetchone()
        if f:
            aid, vid = f
            j = c.execute("""SELECT * FROM dg_queue WHERE album_id=? AND video_id IS ? AND kind='track'
                             ORDER BY id DESC LIMIT 1""", (aid, vid)).fetchone()
            r = delete_download(c, aid, vid)
            if not r.get("ok"):
                errors.append(r.get("error")); continue
            trashed += 1
            if search and look_for_better(c, aid, vid, path, jid=j["id"] if j else None,
                                          reject=(j["user"], j["file"]) if j else None,
                                          note=f"Low quality ({os.path.basename(path)}): moved to the Trash, looking for a better copy"):
                searching += 1
            elif j:
                mark_wrong(c, j)
        elif os.path.isfile(path):
            try:
                _to_trash(path)
                trashed += 1
            except OSError as e:
                errors.append(f"Couldn't move {os.path.basename(path)} to the Trash: {e}"); continue
            prune_empty(c, path)
        c.execute("DELETE FROM dg_quality WHERE path=?", (path,))
    c.commit()
    return {"trashed": trashed, "searching": searching, "errors": errors[:5]}


APP = {"scan": None, "open": False}          # the Soulseek app: last scan of its downloads; open last we looked


def avoid_users(c):
    """People who've banned you or warned you about sharing: no downloads from them until you mark them sorted."""
    try:
        import messages
        return {u.lower() for u in messages.banned_by(c)}
    except Exception:
        return set()


def below_minimum(user, s):
    """They've said how much you must share (e.g. "1010 files in 51 folders") and you share less right now
    (say the Music 4 drive is unplugged): don't ask them for anything."""
    try:
        import messages
        need = messages.requirements().get(user)
    except Exception:
        return False
    if not need:
        return False
    sh = soulseek.status()
    have_f, have_d = sh.get("files") or 0, sh.get("folders")
    if need.get("files") and have_f < need["files"]:
        return True
    if need.get("folders") and have_d is not None and have_d < need["folders"]:
        return True
    return False


def held():
    """Digger's Soulseek downloads wait: the Soulseek app has the login, or you disconnected."""
    return soulseek.held()


def app_open():
    return soulseek.status()["state"] == "app"


def connect_soulseek(s, force_shares=False):
    """Tell the background service what you want (online or not, what's shared). Safe to call any time."""
    soulseek.apply(s, sockseek_conf(s), root_dir(s), force_shares=force_shares)


def set_connected(c, on):
    """Your Connect/Disconnect button: log out of Soulseek (and stay out, even after a restart) or back in."""
    s = settings(c)
    s["offline"] = not on
    c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('dl', ?)", (json.dumps(s),))
    c.commit()
    if not on:
        print("Disconnected from Soulseek (your choice) - downloads wait until you connect again")
        for jid in list(WORKER.procs):
            WORKER.cancel_soft(jid)
    else:
        print("Connecting to Soulseek again")
    connect_soulseek(s)
    WORKER.kick()
    return {"connected": on, "off": not on, "app_open": app_open()}


def app_watch_loop(connect):
    """Every few seconds: keep the sharing service in step with your settings (a drive plugged in or out),
    notice the Soulseek app opening (the service logs Digger out by itself; running downloads stop and wait)
    and closing (then look through the app's downloads for tracks Digger was still after)."""
    last_scan = last_apply = 0
    while True:
        try:
            c = connect()
            s = settings(c)
            c.close()
            if time.time() - last_apply > 30:
                last_apply = time.time()
                connect_soulseek(s)
            running = app_open()
            if running and not APP["open"]:
                APP["open"] = True
                print("The Soulseek app is open: Digger has logged out of Soulseek so you can use it")
                for jid in list(WORKER.procs):
                    WORKER.cancel_soft(jid)
            elif APP["open"] and not running:
                APP["open"] = False
                print("The Soulseek app has closed: Digger is logging back in")
                last_scan = 0                              # check what you downloaded there
                WORKER.kick()
            f = _app_settings_file()
            m = os.path.getmtime(f) if f else None
            if m != APP.get("dat_mtime"):
                APP["dat_mtime"] = m
                c = connect()
                try:
                    new = app_folders_changed(c)
                    if new and not settings(c).get("app_dirs"):
                        print("The Soulseek app saves to a new folder now: " + ", ".join(new) + " - checking it")
                        scan_app_downloads(c, only=[d for d in new if os.path.isdir(d)] or None)
                finally:
                    c.close()
            if not APP["open"] and time.time() - last_scan > 3600:
                last_scan = time.time()
                c = connect()
                try:
                    scan_app_downloads(c)
                finally:
                    c.close()
                WORKER.kick()
        except Exception:
            traceback.print_exc()
        time.sleep(8)


def _app_settings_file():
    base = os.path.expanduser("~/.SoulseekQt")
    try:
        dats = [os.path.join(dp, f) for dp, _, fs in os.walk(base) for f in fs if f.startswith("soulseek-client.dat")]
        return max(dats, key=os.path.getmtime) if dats else None
    except Exception:
        return None


def _app_folders_now():
    """The download folders named in the Soulseek app's newest settings file (it rewrites it as you change them)."""
    found = []
    f = _app_settings_file()
    if not f:
        return found
    try:
        raw = open(f, "rb").read()
    except OSError:
        return found
    for enc in ("utf-8", "utf-16-be"):
        txt = raw.decode(enc, errors="ignore")
        for m in re.finditer(r"(/(?:Users|Volumes)/[^\x00-\x1f]{2,300}?/complete)(?=[\x00-\x1f/]|$)", txt):
            if m.group(1) not in found:
                found.append(m.group(1))
    return found


def app_download_dirs(s, c=None):
    """Where the Soulseek app saves: your setting, else every folder its settings have named (so an old folder
    still counts after you change it), plus the 'complete' folder in Digger's own download folder."""
    dirs = [d.strip() for d in (s.get("app_dirs") or "").split("\n") if d.strip()]
    if dirs:
        return [os.path.expanduser(d) for d in dirs if os.path.isdir(os.path.expanduser(d))]
    seen = []
    if c is not None:
        r = c.execute("SELECT value FROM dg_settings WHERE key='app_dirs_seen'").fetchone()
        seen = json.loads(r[0]) if r else []
    now_ = _app_folders_now()
    found = [d for d in now_ + [x for x in seen if x not in now_] if os.path.isdir(d)]
    mine = os.path.join(root_dir(s), "complete")
    if os.path.isdir(mine) and mine not in found:
        found.append(mine)
    return found


def app_folders_changed(c):
    """Folders the app's settings name that Digger hasn't seen before (you changed the download folder)."""
    r = c.execute("SELECT value FROM dg_settings WHERE key='app_dirs_seen'").fetchone()
    seen = json.loads(r[0]) if r else []
    new = [d for d in _app_folders_now() if d not in seen]
    if new:
        c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('app_dirs_seen', ?)", (json.dumps(seen + new),))
        c.commit()
    return new if seen else []                 # the first look just records them


def scan_app_downloads(c, full=False, only=None):
    """Tracks Digger is still looking for that you've already got through the Soulseek app: find them by name
    in its download folders, check them by sound, and file a copy (the app's own file is left where it is)."""
    s = settings(c)
    dirs = only or app_download_dirs(s, c)
    APP["scan"] = {"at": now(), "dirs": dirs, "found": 0, "running": True}
    if not dirs:
        APP["scan"]["running"] = False
        return 0
    r = c.execute("SELECT value FROM dg_settings WHERE key='app_scan_at'").fetchone()
    since = 0 if full or only or not r else float(r[0]) - 86400
    files = []
    for d in dirs:
        for dp, dns, fs in os.walk(d):
            dns[:] = [x for x in dns if not x.startswith(".")]
            for f in fs:
                if os.path.splitext(f)[1].lower().lstrip(".") in AUDIO and not f.startswith("."):
                    p_ = os.path.join(dp, f)
                    try:
                        if os.path.getmtime(p_) >= since:
                            files.append((norm(os.path.splitext(f)[0] + " " + os.path.basename(dp)), p_))
                    except OSError:
                        pass
    jobs = c.execute("""SELECT * FROM dg_queue WHERE kind='track' AND video_id IS NOT NULL
                        AND status IN ('queued', 'waiting', 'notfound', 'failed')""").fetchall()
    found = 0
    for j in jobs:
        try:
            info = track_info(c, j["album_id"], j["video_id"])
        except Exception:
            continue
        title, artist = norm(info.get("title") or ""), norm(main_artist(info.get("artist") or ""))
        if len(title) < 3:
            continue
        hits = [p_ for key, p_ in files if title in key and (not artist or artist in key)]
        if not hits:
            continue
        ref = WORKER.reference(c, info) if s.get("verify", True) else None
        log = json.loads(j["log"] or "[]")
        for p_ in hits[:3]:
            verdict = None
            if ref:
                try:
                    import verify
                    if length_problem(p_, info, s):
                        continue
                    v = verify.compare(ref, p_, WORKER.cache)
                    verdict = verify.verdict(v["score"])
                    if verdict <= 0 or verify.partial(v, info.get("seconds")):
                        log.append(f"in your Soulseek downloads but doesn't match by sound: {os.path.basename(p_)}")
                        continue
                except Exception:
                    continue
            elif not artist:
                continue                                  # a name match alone isn't enough without the artist
            staging = os.path.join(root_dir(s), ".staging", f"{j['id']}-app")
            os.makedirs(staging, exist_ok=True)
            tmp = os.path.join(staging, os.path.basename(p_))
            shutil.copy2(p_, tmp)
            log.append(f"found in your Soulseek app downloads: {p_}")
            dest = file_download(c, info, s, root_dir(s), tmp, None, log, verdict)
            shutil.rmtree(staging, ignore_errors=True)
            like_downloaded(c, info, s, log)
            c.execute("""UPDATE dg_queue SET status='done', path=?, progress=100, error=NULL, user='Soulseek app',
                         file=?, log=?, updated=? WHERE id=?""", (dest, p_, json.dumps(log[-60:]), now(), j["id"]))
            c.commit()
            found += 1
            break
    c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('app_scan_at', ?)", (str(now()),))
    c.commit()
    APP["scan"].update(found=found, running=False)
    if found:
        print(f"Found {found} wanted tracks in your Soulseek app downloads and filed them")
    return found


def flag_partials(c):
    """Once: look through downloads that matched only loosely (under 85% sure) for files that are the right
    song but only part of it (start part-way in, or stop early). Done ones go to 'check' so you can reject
    them (Digger then looks for a whole copy) or keep them; held ones are rejected and looked for again."""
    if c.execute("SELECT 1 FROM dg_settings WHERE key='partial_scan_v1'").fetchone():
        return
    import verify
    rows = c.execute("""SELECT id, album_id, video_id, path, status, log FROM dg_queue WHERE kind='track'
                        AND status IN ('done', 'check') AND path IS NOT NULL AND verify_score IS NOT NULL
                        AND verify_score >= 0.012 AND verify_score < 0.04 AND video_id NOT LIKE 'pos:%'
                        AND path NOT LIKE '%[YT+Apollo]%' AND path NOT LIKE '%[YT]%'""").fetchall()
    flagged = rejected = 0
    for jid, aid, vid, path, status, lg in rows:
        if not os.path.isfile(path):
            continue
        try:
            info = track_info(c, aid, vid)
            ref = WORKER.reference(c, info)
            if not ref:
                continue
            v = verify.compare(ref, path, WORKER.cache)
            cut = verify.partial(v, info.get("seconds"))
        except Exception:
            continue
        if not cut:
            continue
        log = json.loads(lg or "[]") + [f"checked again: the file {cut}"]
        c.execute("UPDATE dg_queue SET log=? WHERE id=?", (json.dumps(log[-60:]), jid))
        if status == "check":
            action(c, jid, "reject", {})
            rejected += 1
        else:
            c.execute("UPDATE dg_queue SET status='check', error=?, updated=? WHERE id=?",
                      (f"Part-copy: the file {cut}. Reject to look for a whole copy, or keep it", now(), jid))
            flagged += 1
        c.commit()
    c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('partial_scan_v1', ?)", (json.dumps({"at": now(), "flagged": flagged,
                                                                                               "rejected": rejected}),))
    c.commit()
    print(f"Part-copy check: {flagged} downloaded files start part-way in or stop early (marked 'check'), "
          f"{rejected} held ones rejected and looked for again")


def mix_cut(path):
    """A track cut out of a DJ-mixed CD starts and ends in the middle of the music (the mix carries on either
    side), where a proper copy starts and ends at (or near) silence. Measures the first and last quarter second."""
    try:
        import numpy as np
        import verify
        ff = verify.ffmpeg_exe()

        def level(args):
            raw = subprocess.run([ff, "-nostdin", "-v", "error", *args, "-ac", "1", "-ar", "22050", "-f", "s16le", "-"],
                                 capture_output=True, timeout=60).stdout
            x = np.frombuffer(raw, "<i2").astype("float32") / 32768
            return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9) if len(x) else -99.0
        start = level(["-i", path, "-t", "0.25"])
        end = level(["-sseof", "-0.25", "-i", path])
        return bool(start > -30 and end > -30), float(start), float(end)
    except Exception as e:
        print("couldn't check for a DJ-mix cut:", e)
        return False, None, None


def length_problem(path, info, s, c=None):
    """The file's real length, checked after downloading: catches samples, previews and cut tracks. When it's
    off from the length Digger has (Discogs, else the video), the shops' listings get a say: Discogs is typed in
    by hand and an upload can be an edit, but a shop's length comes from the label."""
    L = file_seconds(path)
    if L is None:
        return None
    if L < 60:
        return f"wrong length: file is {L:.0f}s - too short to be the track"
    want = info.get("seconds")
    tol = max(s["length_tol"], 0.25 * want) if want and s["verify"] and not info["dead"] else \
        max(s["length_tol"], 0.03 * (want or 0))
    if want and abs(L - want) > tol:
        if c is not None and s.get("official_lengths", True):
            import official
            for secs, src in official.lengths(c, info):
                if abs(L - secs) <= max(s["length_tol"], 0.03 * secs):
                    info["length_note"] = f"length matches {src} ({int(secs // 60)}:{int(secs % 60):02d}); Discogs/YouTube say {int(want // 60)}:{int(want % 60):02d}"
                    return None
        return f"wrong length: file is {int(L // 60)}:{int(L % 60):02d}, track is {int(want // 60)}:{int(want % 60):02d}"
    return None


def track_info(c, album_id, video_id):
    a = c.execute("SELECT * FROM albums WHERE discogs_release_id=?", (album_id,)).fetchone()
    tl = [tuple(r) for r in c.execute("SELECT position, title, duration FROM tracks WHERE album_id=? ORDER BY id", (album_id,))]
    styles = [r[0] for r in c.execute("""SELECT st.name FROM album_styles s JOIN styles st ON st.id=s.style_id
                                         WHERE s.album_id=?""", (album_id,))]
    lab = c.execute("SELECT * FROM dg_video_label WHERE album_id=? AND video_id=?", (album_id, video_id)).fetchone() if video_id else None
    yt = c.execute("SELECT title FROM youtube_videos WHERE id=?", (video_id,)).fetchone() if video_id else None
    if video_id and not lab:
        l = names.label_video(yt[0] if yt else "", a["artist"], tl)
        lab = {"artist": l["artist"], "title": l["title"], "position": l.get("position"), "seconds": l.get("seconds")}
        c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)",
                  (album_id, video_id, l["artist"], l["title"], l.get("position"), l.get("seconds"), l["src"]))
        c.commit()
    st = c.execute("SELECT dead, duration FROM dg_video_state WHERE video_id=?", (video_id,)).fetchone() if video_id else None
    rel_artist = clean(a["artist"])
    various = rel_artist.lower() in names.VARIOUS
    t_artist = clean(lab["artist"]) if lab and lab["artist"] else rel_artist
    pos = lab["position"] if lab else None
    extra = c.execute("SELECT artist FROM dg_track_extra WHERE album_id=? AND position=?", (album_id, pos)).fetchone() if pos else None
    if extra:
        t_artist = clean(extra[0])
    title = (lab["title"] if lab else "") or (yt[0] if yt else "")
    base, mix = names.base_mix(title)
    b2, m2 = strip_labels(base), strip_labels(mix, whole=True)
    if (b2, m2) != (base.strip(), mix.strip()):
        base, mix, title = b2, m2, b2 + (f" ({m2})" if m2 else "")
    secs = (lab["seconds"] if lab else None) or (st["duration"] if st and st["duration"] else None)
    remixers = credits_for(c, album_id, pos, "Remix")
    vocalists = credits_for(c, album_id, pos, "Vocal")
    return {"album_id": album_id, "video_id": video_id, "artist": t_artist or rel_artist, "rel_artist": rel_artist,
            "remixers": remixers, "vocalists": vocalists,
            "various": various, "title": title, "base": base.strip(), "mix": mix.strip(), "position": pos,
            "seconds": secs, "release": a["title"], "label": clean(a["label"]), "catno": a["catalog_number"],
            "year": a["released_year"], "styles": styles, "cover": a["cover_image_url"], "tracklist": tl,
            "dead": bool(st and st["dead"]), "discogs": f"https://www.discogs.com/release/{album_id}",
            "track_index": next((i for i, t in enumerate(tl) if t[0] == pos), None)}


# words uploaders add to titles that aren't part of the track's name ("Didn't I Vinyl", "(Full Version)",
# "(1994 Music Video)", "(EXCLUSIVE)")
LABEL_WORDS = r"(?:vinyl(?: rip)?|full(?: length)? version|full version|original version|album version|" \
              r"(?:\d{4} )?(?:official )?music video|official(?: video| audio)?|video|audio|hq|hd|exclusive|" \
              r"remaster(?:ed)?(?: \d{4})?|\d{4} remaster(?:ed)?)"


def strip_labels(x, whole=False):
    x = x or ""
    if whole:     # mix part: drop label phrases anywhere ("Remix '97 Vinyl" -> "Remix '97")
        x = re.sub(r"(?i)\b" + LABEL_WORDS + r"\b", " ", x)
    else:         # title: only trailing ones ("Didn't I Vinyl" -> "Didn't I"; keeps "Video Killed...")
        y = re.sub(r"(?i)[\s\-–]+" + LABEL_WORDS + r"\s*$", "", x)
        x = y if y.strip() else x
    return re.sub(r"\s+", " ", x).strip(" -–")


def credits_for(c, album_id, pos, role):
    """Names credited with a role on this track: track-level credits, plus release-level ones that list
    this position (or no positions at all)."""
    out = []
    for name, cpos in c.execute("SELECT name, position FROM dg_credits WHERE album_id=? AND role LIKE ?",
                                (album_id, f"%{role}%")):
        if cpos:
            parts = {p.strip().upper() for p in re.split(r",|&|\bto\b", cpos) if p.strip()}
            if not pos or pos.upper() not in parts:
                continue
        if name not in out:
            out.append(name)
    return out


# ------------------------------------------------------------------ search queries (ladder)

def q_clean(s):
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", s or "")
    s = s.replace(",", " ").replace("=", " ")
    return re.sub(r"\s+", " ", s).strip()


def main_artist(a):
    return re.split(r"\s+(?:feat\.?|ft\.?|featuring|presents|pres\.|vs\.?|&|and|with|x)\s+", a or "", flags=re.I)[0].strip()


def qn(x):
    """search-friendly text: no brackets or punctuation (Love-Inc. -> Love Inc)"""
    x = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", x or "")
    x = unicodedata.normalize("NFKD", x).encode("ascii", "ignore").decode() or x
    x = re.sub(r"['’`]s\b", "", x)
    x = re.sub(r"['’`]", "", x)
    x = re.sub(r"[-_.,:;/\\=!?*\"'`’+~|#@]+", " ", x)
    return re.sub(r"\s+", " ", x).strip()


GENERIC_MIXWORDS = {"original", "club", "vocal", "extended", "radio", "dub", "instrumental", "12", "inch", "7",
                    "album", "single", "main", "full", "long", "short", "the", "a", "version", "mix", "remix", "edit",
                    "reprise", "acid", "house", "garage", "deep", "dance", "disco", "a1", "b1"}


def remixer_from_mix(mix):
    m = re.match(r"(.+?)\s+(?:re-?mix|mix|dub|edit|re-?work|version|remake|treatment|vocal)\b", mix or "", re.I)
    if not m:
        return None
    name = m.group(1).strip(" '’s")
    name = re.sub(r"['’]s$", "", name)
    if not name or set(names.norm(name).split()) <= GENERIC_MIXWORDS:
        return None
    return name


def featured(artist):
    m = re.search(r"\b(?:feat\.?|ft\.?|featuring|with)\s+(.+)$", artist or "", re.I)
    return m.group(1).strip() if m else None


SPELL = [(r"\s&\s", " and "), (r"\band\b", "&"), (r"\bluv\b", "love"), (r"\blove\b", "luv"), (r"\b2\b", "to"),
         (r"\bto\b", "2"), (r"\bu\b", "you"), (r"\byou\b", "u"), (r"\bn\b", "and"), (r"^the\s+", ""),
         (r"\bvs\b", "versus"), (r"\bfeat\b.*$", ""), (r"\bdj\s+", "")]


def variants(q):
    out = []
    for pat, rep_ in SPELL:
        v = re.sub(r"\s+", " ", re.sub(pat, rep_, q, flags=re.I)).strip()
        if v and v.lower() != q.lower() and v.lower() not in [o.lower() for o in out]:
            out.append(v)
    return out[:3]


def alt_title(info):
    """Words of a bracket that is an alternative name rather than a remix ("Spillerose"), else []."""
    m = info.get("mix") or ""
    if not m or names.MIXWORD.search(m) or re.fullmatch(r"[\d\s'’]+", m):
        return []
    w = [x for x in norm(m).split() if x not in GENERIC_MIX and x not in TITLE_STOP]
    return w if w and sum(len(x) for x in w) >= 5 else []


def ladder(info, s):
    """[(step, search)] from exact to loose. Steps 3+ only accept files with an artist/label/release
    clue in the path (see allowed), and their downloads are checked against YouTube."""
    A = qn(info["artist"])
    base = qn(info["base"] or info["title"])
    mix = qn(info["mix"])
    MA = qn(main_artist(info["artist"]))
    joined = re.sub(r"(?<=\w)[-.:'’]+(?=\w)", "", main_artist(info["artist"])).strip(" .")   # D:Ream -> DReam
    steps = []
    steps.append((1, f"{A} {base} {mix}".strip()))
    if alt_title(info):                       # the bracket may be what the file is called: "Spillerose"
        steps.append((2, f"{A} {mix}"))
    distinct = [w for w in norm(info["mix"]).split() if w not in GENERIC_MIX and len(w) >= 4]
    if distinct and base:                     # "rose rouge (spillerose)" in a folder without the artist's name
        steps.append((2, f"{base} {mix}"))    # specific enough to need no artist clue; checked by sound
    if alt_title(info):
        steps.append((3, mix))
    steps.append((2, f"{A} {base}"))
    if MA:
        steps.append((2, f"{MA} {base}"))
    if joined and qn(joined).lower() != MA.lower():
        steps.append((2, f"{qn(joined)} {base}"))
    for v in variants(base):
        steps.append((3, f"{MA or A} {v}"))
    for f_ in [featured(info["artist"])] + list(info.get("vocalists") or []):
        if f_:
            steps.append((4, f"{qn(f_)} {base}"))
    rmx = [remixer_from_mix(info["mix"])] + list(info.get("remixers") or [])
    for r_ in rmx:
        if r_:
            steps.append((5, f"{qn(r_)} {base}"))
    if len(base) >= 6 or len(base.split()) >= 2:
        steps.append((6, base))
    seen, out = set(), []
    for st, q in steps:
        k = q.lower()
        if st <= int(s["max_step"]) and q and k not in seen:
            seen.add(k)
            out.append((st, q))
    return out


# ------------------------------------------------------------------ Soulseek

class RateLimit:
    def __init__(self):
        self.lock = threading.Lock()
        self.times = []

    def wait(self, per, window, gap=10):
        while True:
            with self.lock:
                t = now()
                self.times = [x for x in self.times if t - x < window]
                if self.times and t - self.times[-1] < gap:
                    left = gap - (t - self.times[-1]) + 0.1
                elif len(self.times) < per:
                    self.times.append(t)
                    return
                else:
                    left = window - (t - self.times[0]) + 0.5
            time.sleep(min(left, 5))


SEARCHES = RateLimit()

# When the Mac runs short of network connections (too many Soulseek peer connections at once - "Can't assign
# requested address"), everything online gets slow: pause new searches and run fewer downloads for a while.
NET = {"until": 0, "calm_until": 0}
NET_ERR = re.compile(r"Can't assign requested address|Network is unreachable|Too many open files|No buffer space")


def net_trouble(text):
    if not NET_ERR.search(text or ""):
        return False
    t = time.time()
    NET["until"] = t + 120
    NET["calm_until"] = t + 1800
    return True


def share_dirs(s):
    return soulseek.share_dirs(s, root_dir(s))


def share_state(s):
    """For the sharing icon: on / scanning / none / off / app, with a sentence."""
    st = soulseek.status()
    state = {"app": "app", "off": "off", "error": "off", "starting": "off", "scanning": "scanning"}.get(st["state"])
    if not state:
        state = "on" if st.get("files") else ("none" if not st.get("dirs") else "scanning")
    return {"state": state, "text": st["text"], "files": st.get("files"), "folders": st.get("folders"),
            "progress": st.get("progress"), "fallback": bool(st.get("fallback"))}


ALLFMT = "mp3,flac,ogg,m4a,opus,wav,aac,alac,aiff,aif,wma,ape,wv"


def search(s, query, log):
    SEARCHES.wait(s["searches_per_window"], s["window_sec"])
    if not soulseek.online():
        raise RuntimeError("not logged in to Soulseek: " + soulseek.status()["text"])
    try:
        res, locked = slskd_backend.search(query)
    except Exception as e:
        net_trouble(str(e))
        raise RuntimeError(f"slskd search failed: {e}")
    log.append(f"search [{query}] -> {len(res)} files" + (f" (+{len(locked)} locked)" if locked else ""))
    out = Results(res)
    out.locked = locked
    return out


def norm(x):
    n = names.norm(x)
    # "20 Hz" / "20hz", "808 s" / "808s", "2 nd" / "2nd": a number and a short unit are one word
    return re.sub(r"\b(\d+) (hz|khz|bpm|s|st|nd|rd|th|am|pm|ft|bit|k)\b", r"\1\2", n)


SYN = {"luv": "love", "2": "to", "u": "you", "n": "and", "4": "for", "r": "are", "ur": "your", "da": "the", "tha": "the",
       "nite": "night", "thru": "through"}
GENERIC_MIX = {"original", "mix", "version", "vocal", "club", "12", "inch", "extended", "the", "a", "remix", "edit",
               "full", "length", "album", "single", "long", "vinyl"}
OTHER_VERSIONS = {"dub", "instrumental", "acapella", "acappella", "radio", "edit", "reprise", "beats", "bonus", "live", "demo"}


TITLE_STOP = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "is", "it", "my", "your", "me", "you", "de", "la",
              "le", "el", "les", "der", "die", "das", "y", "et", "und"}


def allowed(r, info, s, step, today_counts, banned, rejected):
    ext = r["ext"]
    if ext not in AUDIO:
        return "not audio"
    q = s["quality"]
    br = r.get("bitrate")
    try:
        br = int(br) if br is not None else None
    except (TypeError, ValueError):
        br = None
    if q == "lossless" and ext not in LOSSLESS:
        return "not lossless"
    if q == "320" and ext not in LOSSLESS:
        if ext != "mp3" or (br is not None and br < 315):
            return "below 320"
    if s["formats"] and ext not in [f.lower() for f in s["formats"]] and not (ext == "aif" and "aiff" in s["formats"]):
        return "format not wanted"
    if r["user"].lower() in banned:
        return "banned user"
    if today_counts.get(r["user"], 0) >= s["user_daily_cap"]:
        return "user daily cap"
    if f"{r['user']}|{r['path']}" in rejected:
        return "rejected before"
    L = r.get("length")
    try:
        L = float(L) if L not in (None, "") else None
    except (TypeError, ValueError):
        L = None
    if L and info.get("seconds"):
        want = info["seconds"]
        # YouTube uploads carry extra silence, intros and fades: when the download will be checked by sound,
        # allow a quarter either way (the sound check catches a wrong track); otherwise stay strict
        tol = max(s["length_tol"], 0.25 * want) if (s["verify"] and not info["dead"]) else s["length_tol"]
        if abs(L - want) > tol:
            return "length"
    p = norm(r["path"].replace("\\", "/"))
    fname = norm(re.sub(r"[’'`´]", "", os.path.splitext(os.path.basename(r["path"].replace("\\", "/")))[0]))
    fw = set(fname.split()) | {SYN.get(w, w) for w in fname.split()}
    # the song title has to be in the file name itself - not just in a folder name
    base = [w for w in norm(re.sub(r"[’'`´]", "", info["base"] or "")).split() if w]       # "Don't" = "Dont"
    if base and all(len(w) == 1 for w in base) and len(base) > 1:
        base = ["".join(base)]                    # initials: "U.C.I.D." is one word, "ucid"
    if base:
        joined = fname.replace(" ", "")
        # a word counts if it's a whole word in the file name, or (4+ letters) written joined up ("Monkeywah" /
        # "Monkey Wah"); short words never count from inside other words ("ucid" isn't in "casablanca")
        hit = lambda w: w in fw or SYN.get(w, w) in fw or (len(w) >= 4 and w in joined)
        miss = [w for w in base if not hit(w)]
        key = [w for w in base if w not in TITLE_STOP] or base
        bad = len(miss) > (1 if len(base) >= 4 else 0) or not any(hit(w) for w in key)
        # a bracket that isn't a remix name ("Rose Rouge (Spillerose)") can be the name the file goes by
        alt = alt_title(info)
        if bad and alt and all(hit(w) for w in alt):
            bad = False
        if bad:
            return "title not in file name"
    # DJ-mixed compilations: the track is cut into a continuous mix, so skip them
    raw = r["path"].lower()
    if re.search(r"\bmixed\b|\bdj[ -]?mix\b|continuous mix|\bmix cd\b|\bnon[- ]?stop\b", raw) \
            and not re.search(r"mixed|dj mix|continuous", (info["release"] or "").lower()):
        return "DJ-mixed compilation"
    mixw = set(norm(info["mix"]).split()) - GENERIC_MIX
    # brackets that aren't a mix at all ("Boys Own 1991", "1990", "12\" Vinyl") mustn't be required in the file name
    if mixw and not names.MIXWORD.search(info["mix"] or ""):
        mixw = set()
    if s["strict_mix"]:
        if mixw and len(mixw & fw) < max(1, len(mixw) // 2):
            return "mix name not in name"
        extra = (OTHER_VERSIONS & fw) - set(norm(info["title"]).split())
        if extra:
            return "other version (" + ", ".join(sorted(extra)) + ")"
    if step >= 3:
        clues = [norm(main_artist(info["artist"])), norm(info["label"] or ""), norm(info["release"] or ""),
                 norm(featured(info["artist"]) or "")] + [norm(x) for x in (info.get("remixers") or []) + (info.get("vocalists") or [])] \
            + [norm(remixer_from_mix(info["mix"]) or "")]
        tw = set(norm(info["base"]).split()) | set(norm(info["title"]).split())
        named = [c2 for c2 in clues if c2 and set(c2.split()) <= tw]       # self-titled: "Deep Forest - Deep Forest"
        clues = [c2 for c2 in clues if c2 and not set(c2.split()) <= tw]
        if not any(c2 in p for c2 in clues) and not any(p.count(c2) >= 2 for c2 in named):
            return "no artist/label/release clue"
    return None


def mix_closeness(path, info):
    """How well a file's name fits the wanted version: higher is better (words of the mix found in the name).
    With no mix wanted, files that name some other remix/dub come after plain ones."""
    fw = norm(os.path.splitext(os.path.basename(path.replace("\\", "/")))[0]).split()
    want = [w for w in norm(info["mix"]).split() if w not in GENERIC_MIX and len(w) >= 3]
    if want:
        hit = sum(1 for w in want if w in fw or SYN.get(w, w) in fw)
        return hit
    if (info["mix"] or "").strip():                  # e.g. "Club Mix": nothing distinctive to look for
        return 0
    return -1 if re.search(r"\b(remix|rmx|dub|mix|edit|version|rework)\b", " ".join(fw)) else 0


def rank(r, info, s, today_counts):
    fmts = [f.lower() for f in s["formats"]] or ["wav", "flac", "aiff", "mp3"]
    ext = "aiff" if r["ext"] == "aif" else r["ext"]
    fi = fmts.index(ext) if ext in fmts else len(fmts)
    try:
        br = int(r.get("bitrate") or 0)
    except (TypeError, ValueError):
        br = 0
    p = norm(r["path"])
    bonus = (norm(main_artist(info["artist"])) in p) + (bool(info["release"]) and norm(info["release"]) in p) \
        + (bool(info["label"]) and norm(info["label"]) in p)
    try:
        q = int(r.get("queue") or 0)
    except (TypeError, ValueError):
        q = 0
    try:
        sp = int(r.get("speed") or 0)
    except (TypeError, ValueError):
        sp = 0
    # the right version first (by name), then format and quality
    return (-mix_closeness(r["path"], info), fi, -min(br, 1411), 0 if r.get("free") in (True, "true", "True", 1) else 1,
            -bonus, min(q, 50), today_counts.get(r["user"], 0), -sp)


def kill_proc(p):
    """Stop sockseek and anything it started (its own process group), so its output pipe closes."""
    import signal
    try:
        os.killpg(os.getpgid(p.pid), signal.SIGTERM)
    except Exception:
        try:
            p.terminate()
        except Exception:
            pass


# ------------------------------------------------------------------ waiting for someone to come back online
# Soulseek has no list of who has what: only people online answer a search. When the one person with a track goes
# offline mid-download (or before it starts), Digger remembers them and the file, checks every few minutes whether
# they're back, and then asks them for that exact file, with no new search.
OFFLINE_WORDS = ("offline", "failed to establish", "unable to connect", "connection refused", "timed out", "timedout",
                 "couldn't queue", "no route", "unreachable", "disconnected", "errored", "peer")


def offline_error(msg):
    m = (msg or "").lower()
    return any(w in m for w in OFFLINE_WORDS) and "cancelled" not in m


def wait_for_user(c, jid, cand):
    c.execute(WAIT_SCHEMA)
    c.execute("INSERT OR REPLACE INTO dg_waituser VALUES (?,?,?,?,?,?,?,?)",
              (jid, cand["user"], cand["path"], cand.get("size"), cand.get("ext"), cand.get("bitrate"), now(), now()))
    c.commit()


def waiting_for(c, jid):
    try:
        return [r[0] for r in c.execute("SELECT DISTINCT user FROM dg_waituser WHERE job_id=?", (jid,))]
    except Exception:
        return []


def waiting_list(c):
    """[{job_id, user, path, since}] for the Downloads page."""
    try:
        return [dict(job_id=r[0], user=r[1], path=r[2], since=r[3]) for r in
                c.execute("SELECT job_id, user, path, at FROM dg_waituser ORDER BY at DESC")]
    except Exception:
        return []


def wait_once(c, status=None):
    """One look: drop old or finished waits; anyone back online gets asked for their file. -> users back."""
    status = status or slskd_backend.user_status
    c.execute(WAIT_SCHEMA)
    c.execute("DELETE FROM dg_waituser WHERE at < ?", (now() - WAIT_DAYS * 86400,))
    c.execute("""DELETE FROM dg_waituser WHERE job_id NOT IN
                 (SELECT id FROM dg_queue WHERE status IN ('notfound', 'failed', 'queued', 'waiting'))""")
    c.commit()
    back = []
    for (user,) in c.execute("SELECT DISTINCT user FROM dg_waituser").fetchall():
        st = status(user)
        c.execute("UPDATE dg_waituser SET checked=? WHERE user=?", (now(), user))
        if st not in ("online", "away"):
            continue
        back.append(user)
        for jid, path, size, ext, br in c.execute(
                "SELECT job_id, path, size, ext, bitrate FROM dg_waituser WHERE user=?", (user,)).fetchall():
            cand = {"user": user, "path": path, "size": size, "ext": ext, "bitrate": br, "chosen": True, "waited": True}
            j = c.execute("SELECT log FROM dg_queue WHERE id=?", (jid,)).fetchone()
            lg = json.loads((j and j[0]) or "[]") + [f"{user} is back online - asking them for {remote_name(path)}"]
            c.execute("""UPDATE dg_queue SET status='queued', not_before=0, results=?, error=?, log=?, updated=?
                         WHERE id=? AND status IN ('notfound', 'failed', 'waiting')""",
                      (json.dumps([cand]), f"{user} is back online - asking for the file", json.dumps(lg[-60:]), now(), jid))
            c.execute("DELETE FROM dg_waituser WHERE job_id=? AND user=?", (jid, user))
    c.commit()
    return back


# ------------------------------------------------------------------ spotting when someone adds you as a friend
UNLOCK_SCHEMA = "CREATE TABLE IF NOT EXISTS dg_unlockcheck (user TEXT PRIMARY KEY, at REAL, result TEXT, unlocked_at REAL)"
UNLOCK_ASKED_DAYS = 60


def _folder(path):
    p = (path or "").replace("/", "\\")
    return p.rsplit("\\", 1)[0] if "\\" in p else p


def unlock_targets(c):
    """{user: [folders]}: people you've asked for locked tracks (last 60 days), and the folders those tracks sit in."""
    c.execute(ASKED_SCHEMA)
    users = {u for (u,) in c.execute("SELECT DISTINCT user FROM dg_asked WHERE at > ?", (now() - UNLOCK_ASKED_DAYS * 86400,))}
    out = {}
    lists = [r[0] for r in c.execute("""SELECT locked FROM dg_queue WHERE kind='track' AND locked IS NOT NULL AND locked != '[]'
                 AND status IN ('queued','waiting','notfound','failed','check','choose','done')""")]
    lists += [json.dumps(g["locked"]) for g in cleared_locked(c)]
    for lst in lists:
        for l in json.loads(lst or "[]"):
            if l.get("user") in users and l.get("path"):
                f = _folder(l["path"])
                if f not in out.setdefault(l["user"], []):
                    out[l["user"]].append(f)
    return out


def unlock_once(c, state=None, status=None, only=None):
    """One look at everyone you've asked: if a folder they had locked now opens for you, do what
    "They added me" does. Every look is stored, so it can be checked later. -> {user: result}"""
    state = state or slskd_backend.unlock_state
    status = status or slskd_backend.user_status
    c.execute(UNLOCK_SCHEMA)
    done = {}
    for user, folders in unlock_targets(c).items():
        if only and user != only:
            continue
        st = status(user)
        if st not in ("online", "away"):
            res = {"status": st or "unknown"}
        else:
            got = state(user, folders)
            res = {"status": st, "folders": got} if got is not None else {"status": st, "error": "couldn't browse"}
        opened = [f for f, v in (res.get("folders") or {}).items() if v == "open"]
        row = c.execute("SELECT unlocked_at FROM dg_unlockcheck WHERE user=?", (user,)).fetchone()
        when = row[0] if row else None
        if opened:
            res["queued"] = unlocked_by(c, user)
            when = now()
        c.execute("INSERT OR REPLACE INTO dg_unlockcheck VALUES (?,?,?,?)", (user, now(), json.dumps(res), when))
        done[user] = res
    c.commit()
    return done


def unlock_checks(c):
    c.execute(UNLOCK_SCHEMA)
    return [{"user": u, "at": at, "result": json.loads(r or "{}"), "unlocked_at": ua}
            for u, at, r, ua in c.execute("SELECT * FROM dg_unlockcheck ORDER BY at DESC")]


def unlock_check(connect, every=3600):
    """Every hour: has anyone you asked added you as a friend? Then get their copies without you pressing anything."""
    while True:
        time.sleep(every)
        if held():
            continue
        c = connect()
        try:
            if any(r.get("queued") for r in unlock_once(c).values()):
                WORKER.kick()
        except Exception as e:
            print(f"Unlock check: {e}")
        finally:
            c.close()


# ------------------------------------------------------------------ People: everyone you've tried to get tracks from
WANT_ST = ("queued", "waiting", "searching", "downloading", "verifying", "check", "choose", "notfound", "failed")
BUSY_ST = ("queued", "waiting", "searching", "downloading", "verifying")


def people_list(c):
    """One row per person you've tried to download from, or who has a track you want locked: what of yours they
    have (locked, or a download that failed), what you got from them, whether Digger is still trying any of it,
    and whether you've asked. Ready to ask = nothing of theirs is still being tried, so one message covers it all."""
    by = {}

    def person(u):
        return by.setdefault(u, {"user": u, "want": {}, "got": 0, "busy": 0, "asked": None})

    rows = c.execute("""SELECT q.id, q.status, q.kind, q.user, q.file, q.locked, q.log, q.album_id, q.video_id, q.path,
                               COALESCE(l.artist, a.artist) artist, COALESCE(l.title, y.title, a.title) title
                        FROM dg_queue q LEFT JOIN albums a ON a.discogs_release_id=q.album_id
                        LEFT JOIN dg_video_label l ON l.album_id=q.album_id AND l.video_id=q.video_id
                        LEFT JOIN youtube_videos y ON y.id=q.video_id
                        WHERE q.status NOT IN ('cancelled', 'split')""").fetchall()
    for r in rows:
        name = f"{clean(r['artist'] or '')} - {r['title'] or ''}".strip(" -")
        tried, wrong = {}, set()
        for line in json.loads(r["log"] or "[]"):
            m = re.match(r"^(trying|rejected) (.+?): (.+)$", line)
            if m:
                (wrong.add if m.group(1) == "rejected" else lambda u: tried.setdefault(u, m.group(3)))(m.group(2))
        locked = {}
        for l in json.loads(r["locked"] or "[]") if r["locked"] else []:
            locked.setdefault(l.get("user"), l)
        if r["status"] == "done":
            if r["user"]:
                person(r["user"])["got"] += 1
            if r["path"] and os.path.splitext(r["path"])[1].lower() not in LOSSLESS_EXT:     # you have an MP3 of it:
                for u, l in locked.items():                                               # who has it lossless?
                    if u and (l.get("ext") or "").lower() in ("wav", "flac", "aiff", "aif", "alac"):
                        person(u)["want"][r["id"]] = {"id": r["id"], "name": name, "why": "better", "album_id": r["album_id"],
                                                      "video_id": r["video_id"], "ext": l.get("ext"),
                                                      "file": (l.get("path") or "").replace("\\", "/").split("/")[-1]}
            continue
        if r["status"] not in WANT_ST:
            continue
        for u, l in locked.items():
            if u:
                person(u)["want"][r["id"]] = {"id": r["id"], "name": name, "why": "locked", "album_id": r["album_id"], "video_id": r["video_id"],
                                              "file": (l.get("path") or "").replace("\\", "/").split("/")[-1], "ext": l.get("ext")}
        for u, f in tried.items():
            if u in wrong:
                continue                                   # they had a wrong file, not the track
            p = person(u)
            if r["status"] in BUSY_ST:
                p["busy"] += 1
            p["want"].setdefault(r["id"], {"id": r["id"], "name": name, "why": "failed", "album_id": r["album_id"], "video_id": r["video_id"],
                                            "file": f.replace("\\", "/").split("/")[-1]})
        if r["status"] in BUSY_ST:
            for u in locked:
                if u:
                    person(u)["busy"] += 1
    for g in cleared_locked(c):
        for l in g["locked"]:
            if l.get("user"):
                person(l["user"])["want"].setdefault(f"{g['album_id']}|{g['video_id']}", {
                    "id": f"{g['album_id']}|{g['video_id']}", "name": g.get("name") or "", "why": "locked",
                    "album_id": g["album_id"], "video_id": g["video_id"],
                    "file": (l.get("path") or "").replace("\\", "/").split("/")[-1], "ext": l.get("ext")})
    try:
        c.execute(ASKED_SCHEMA)
        for u, at in c.execute("SELECT user, MAX(at) FROM dg_asked GROUP BY user"):
            if u in by:
                by[u]["asked"] = at
    except sqlite3.OperationalError:
        pass
    out = []
    for p in by.values():
        if not p["want"] and not p["got"]:
            continue
        w = list(p["want"].values())
        out.append({"user": p["user"], "want": w[:60], "want_n": len(w), "locked_n": sum(1 for x in w if x["why"] == "locked"),
                    "better_n": sum(1 for x in w if x["why"] == "better"),
                    "got": p["got"], "busy": p["busy"], "asked": p["asked"], "ready": bool(w) and not p["busy"]})
    out.sort(key=lambda p: (-p["want_n"], p["user"].lower()))
    return out


# ------------------------------------------------------------------ Library check: files gone from the drive
def library_gone(c):
    """Downloads Digger has on its list whose file isn't on the drive any more (moved or deleted in Finder)."""
    out = []
    try:
        rows = c.execute("""SELECT f.album_id, f.video_id, f.path, COALESCE(l.artist, a.artist) artist, COALESCE(l.title, y.title, a.title) title
                            FROM dg_files f LEFT JOIN albums a ON a.discogs_release_id=f.album_id
                            LEFT JOIN dg_video_label l ON l.album_id=f.album_id AND l.video_id=f.video_id
                            LEFT JOIN youtube_videos y ON y.id=f.video_id""").fetchall()
    except sqlite3.OperationalError:
        rows = []
    drives = {}
    for aid, vid, path, artist, title in rows:
        if not path or isfile_cached(path, 300):
            continue
        m = re.match(r"(/Volumes/[^/]+)/", path)
        if m:                                           # a drive that isn't plugged in: not gone, just away
            if m.group(1) not in drives:
                drives[m.group(1)] = os.path.isdir(m.group(1))
            if not drives[m.group(1)]:
                continue
        out.append({"album_id": aid, "video_id": vid, "path": path, "artist": clean(artist or ""), "title": title or os.path.basename(path)})
    for r in c.execute("SELECT id, album_id, video_id, path, status FROM dg_queue WHERE status='check' AND path IS NOT NULL"):
        if not os.path.isfile(r[3]) and not any(o["path"] == r[3] for o in out):
            out.append({"job": r[0], "album_id": r[1], "video_id": r[2], "path": r[3], "artist": "", "title": os.path.basename(r[3]), "held": True})
    return {"gone": out, "away": [d for d, ok in drives.items() if not ok]}


def library_gone_fix(c, act, keys):
    """again: forget the missing file and download the track again. forget: just forget it."""
    n = 0
    for k in keys or []:
        aid, _, vid = str(k).partition("|")
        vid = vid or None
        c.execute("DELETE FROM dg_files WHERE album_id=? AND video_id IS ?", (aid, vid))
        held = c.execute("SELECT id FROM dg_queue WHERE album_id=? AND video_id IS ? AND status IN ('check','done')", (aid, vid)).fetchall()
        for (jid,) in held:
            if act == "again":
                c.execute("""UPDATE dg_queue SET status='queued', path=NULL, not_before=?, error='The file had gone - looking again',
                             updated=? WHERE id=?""", (now(), now(), jid))
            else:
                remember_cleared(c, "id=?", (jid,))
                c.execute("DELETE FROM dg_queue WHERE id=?", (jid,))
        if act == "again" and not held and vid:
            enqueue(c, aid, vid, origin="library", kind="track")
        n += 1
    c.commit()
    if act == "again":
        WORKER.kick()
    return {"ok": True, "n": n}


LIB_NIGHT_HOUR = 4


def library_night(connect, every=900):
    """Once a night (about 4 am), check the whole download folder: quality and names of new files."""
    last = None
    while True:
        time.sleep(every)
        t = time.localtime()
        if t.tm_hour != LIB_NIGHT_HOUR or last == t.tm_yday or held() or QSCAN.get("running"):
            continue
        c = connect()
        try:
            s = settings(c)
            if not s.get("library_nightly", True):
                continue
            last = t.tm_yday
            out = quality_scan(connect, root_dir(s))
            print("Library check (nightly):", out.get("error") or "started")
            c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('library_last', ?)", (json.dumps(now()),))
            c.commit()
        except Exception as e:
            print("Library check (nightly):", e)
        finally:
            c.close()


def quality_bad(c, path):
    """The findings that would put a finished download under "Could be better" (low quality, names disagree)."""
    k = c.execute("SELECT khz FROM dg_files WHERE path=?", (path,)).fetchone()
    khz = k[0] if k and k[0] and k[0] > 0 else None
    qi = c.execute("SELECT khz, wall, info, ref FROM dg_quality WHERE path=?", (path,)).fetchone() \
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_quality'").fetchone() else None
    fs = quality_findings(path, qi[0], qi[1], json.loads(qi[2] or "null"), json.loads(qi[3] or "null")) if qi \
        else quality_findings(path, khz, None, None, None)
    acf = ac_finding(ac_get(c, path))
    if acf:
        fs.append(acf)
    return [f["t"] for f in fs if f.get("bad")]


LANE_LOCK = threading.Lock()


def _move_into(c, src, dst, moved):
    """Move a file or folder to dst, merging into a folder already there; names that clash get " (2)"."""
    if os.path.isdir(src) and not os.path.islink(src):
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            repath(c, src, dst, folder=True)
            moved[0] += 1
            return
        for n in os.listdir(src):
            _move_into(c, os.path.join(src, n), os.path.join(dst, n), moved)
        try:
            leftovers = os.listdir(src)
            if all(n.startswith(".") for n in leftovers):
                for n in leftovers:
                    os.remove(os.path.join(src, n))
                os.rmdir(src)
        except OSError:
            pass
        return
    if os.path.basename(src) == ".DS_Store":
        return
    new = unique(dst) if os.path.exists(dst) else dst
    os.makedirs(os.path.dirname(new), exist_ok=True)
    shutil.move(src, new)
    repath(c, src, new)
    moved[0] += 1


def _lane_of(c, path, root):
    """(lane folder the file is in, its path inside that lane), or (None, None) outside the lanes."""
    rel = os.path.relpath(path, root).split(os.sep)
    if len(rel) < 2 or rel[0] not in LANES:
        return None, None
    return rel[0], os.path.join(*rel[1:])


def sort_lanes(c):
    """Keep the download folder split like the Downloads lanes. First time: everything that was loose in it
    (Artist/Release folders) goes into Done, and _To check / Needs you become Check. Then each finished download sits in
    Done, Could be better (a quality or name finding) or Kept ("Not it, keep it"). Every path Digger knows follows."""
    if not LANE_LOCK.acquire(blocking=False):
        return {"ok": False, "busy": True}
    try:
        s = settings(c)
        root = os.path.normpath(root_dir(s))
        if not os.path.isdir(root):
            return {"ok": False, "error": "no download folder"}
        moved = [0]
        reserved = {".slskd", ".staging", HOLD_DIR, *OLD_HOLDS, "_Kept", *LANES}
        for n in sorted(os.listdir(root)):
            src = os.path.join(root, n)
            if n.startswith(".") or n in reserved or not os.path.isdir(src):
                continue
            _move_into(c, src, os.path.join(root, LANE_DONE, n), moved)
        for old in OLD_HOLDS:
            if os.path.isdir(os.path.join(root, old)):
                _move_into(c, os.path.join(root, old), os.path.join(root, HOLD_DIR), moved)
        # anything still pointing at the old loose layout that now lives in Done (another spelling of the folder)
        for t in PATH_TABLES:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
                continue
            for (p,) in c.execute(f"SELECT DISTINCT path FROM {t} WHERE path LIKE ?", (root + os.sep + "%",)).fetchall():
                top = os.path.relpath(p, root).split(os.sep)[0]
                if top in reserved or os.path.exists(p):
                    continue
                cand = os.path.join(root, LANE_DONE, os.path.relpath(p, root))
                if os.path.exists(cand):
                    repath(c, p, cand)
                    moved[0] += 1
        c.commit()
        rows = c.execute("SELECT DISTINCT path, album_id FROM dg_queue WHERE status='done' AND path IS NOT NULL AND path != ''").fetchall()
        for path, album_id in rows:
            if not path.startswith(root + os.sep) or not os.path.isfile(path):
                continue
            lane, inside = _lane_of(c, path, root)
            if not lane:
                continue
            want = LANE_KEPT if str(album_id).startswith("kept:") else LANE_BETTER if quality_bad(c, path) else LANE_DONE
            if want == lane:
                continue
            src_dir = os.path.dirname(path)
            _move_into(c, path, os.path.join(root, want, inside), moved)
            # the release's cover art and the like go with its last track
            try:
                rest = os.listdir(src_dir)
                if rest and not any(n.lower().endswith(AUDIO_EXT) or os.path.isdir(os.path.join(src_dir, n)) for n in rest):
                    for n in rest:
                        if not n.startswith("."):
                            _move_into(c, os.path.join(src_dir, n), os.path.join(root, want, os.path.dirname(inside), n), moved)
                    if not [n for n in os.listdir(src_dir) if not n.startswith(".")]:
                        prune_empty(c, os.path.join(src_dir, "x"))
            except OSError:
                pass
        c.commit()
        if moved[0]:
            try:
                import rekordbox
                rekordbox.mark_dirty()
            except Exception:
                pass
            print(f"Lanes: moved {moved[0]} files/folders into Done, Could be better, Kept and Check")
        return {"ok": True, "moved": moved[0]}
    finally:
        LANE_LOCK.release()


def lane_loop(connect, every=600):
    """At start, then every 10 minutes: keep the download folder sorted into its lanes."""
    time.sleep(20)
    while True:
        c = connect()
        try:
            sort_lanes(c)
        except Exception as e:
            print("Lanes:", e)
        finally:
            c.close()
        time.sleep(every)


def wait_check(connect, every=600):
    """Every 10 minutes: anyone Digger is waiting for back online? Then ask them for the file straight away."""
    while True:
        time.sleep(every)
        if held():
            continue
        c = connect()
        try:
            if wait_once(c):
                WORKER.kick()
        except Exception as e:
            print(f"Waiting for users: {e}")
        finally:
            c.close()


def download_file(s, cand, staging, jid, progress):
    h = slskd_backend.Handle()
    WORKER.procs[jid] = h
    try:
        return slskd_backend.download(cand, staging, progress, max(1, int(s.get("stall_min", 4))) * 60, h)
    except Exception as e:
        net_trouble(str(e))
        raise
    finally:
        WORKER.procs.pop(jid, None)


# ------------------------------------------------------------------ filing and tags

def file_stem(info, s, position=None, title=None, artist=None):
    pos = position if position is not None else info.get("position")
    if s["numbering"] == "sequential":
        idx = next((i for i, t in enumerate(info["tracklist"]) if t[0] == pos), None)
        pos = f"{idx + 1:02d}" if idx is not None else ""
    ar, t = safe(artist or info["artist"], 80), safe(title or info["title"])
    style = s.get("file_name", "artist_title")
    if style == "pos_title":
        return (f"{pos} " if pos else "") + (f"{ar} - " if info["various"] else "") + t
    if style == "pos_artist_title":
        return (f"{pos} " if pos else "") + f"{ar} - {t}"
    return f"{ar} - {t}"


def dest_for(info, s, ext, root, position=None, title=None, artist=None):
    folder_artist = main_artist(info["rel_artist"]) or info["rel_artist"]
    if info["various"]:
        folder_artist = "Various Artists" if s["compilations"] == "various" else main_artist(artist or info["artist"])
    rel = safe(info["release"]) + (f" ({info['year']})" if info.get("year") else "")
    return os.path.join(root, LANE_DONE, safe(folder_artist), rel, f"{file_stem(info, s, position, title, artist)}.{ext}")


def unique(path):
    if not os.path.exists(path):
        return path
    b, e = os.path.splitext(path)
    k = 2
    while os.path.exists(f"{b} ({k}){e}"):
        k += 1
    return f"{b} ({k}){e}"


_cover_cache = {}


ART = {"last_error": None, "fixed": 0, "checked": 0, "running": False}
BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0 Safari/537.36")


def is_image(b):
    return bool(b) and len(b) > 2000 and (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n")


def cover_bytes(url):
    """Download a cover image. Discogs' image server turns away some non-browser requests, so ask
    like a browser would, and only accept a real JPEG/PNG. Failures are retried after 10 minutes."""
    if not url:
        return None
    hit = _cover_cache.get(url)
    if hit is not None and (hit[0] or time.time() - hit[1] < 600):
        return hit[0]
    data = None
    for headers in ({"User-Agent": BROWSER_UA, "Referer": "https://www.discogs.com/", "Accept": "image/jpeg,image/png,image/*;q=0.8"},
                    {"User-Agent": "Digger/1.0 +https://www.discogs.com"}):
        try:
            b = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20).read()
            if is_image(b):
                data = b
                break
            ART["last_error"] = f"not an image from {url[:60]}"
        except Exception as e:
            ART["last_error"] = f"{e} ({url[:60]})"
    _cover_cache[url] = (data, time.time())
    return data


def has_cover(path):
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        f = File(path)
        if f is None:
            return True                       # unreadable: leave it alone
        if getattr(f, "pictures", None):
            return True
        t = f.tags
        return bool(t) and any(str(k).startswith(("APIC", "covr", "metadata_block_picture")) for k in t.keys())
    except Exception:
        return True


def embed_cover(path, img):
    """Add just the cover to a file, leaving its other tags as they are."""
    from mutagen import File
    ext = os.path.splitext(path)[1].lower()
    if ext == ".flac":
        from mutagen.flac import FLAC, Picture
        f = FLAC(path)
        f.clear_pictures()
        pic = Picture(); pic.type = 3; pic.mime = img_mime(img); pic.data = img
        f.add_picture(pic); f.save()
    elif ext in (".m4a", ".alac", ".aac", ".mp4"):
        from mutagen.mp4 import MP4, MP4Cover
        f = MP4(path)
        f["covr"] = [MP4Cover(img, imageformat=MP4Cover.FORMAT_PNG if img_mime(img) == "image/png" else MP4Cover.FORMAT_JPEG)]
        f.save()
    elif ext in (".mp3", ".wav", ".aiff", ".aif"):
        from mutagen import id3
        f = File(path)
        if f.tags is None:
            f.add_tags()
        f.tags.delall("APIC")
        f.tags.add(id3.APIC(encoding=3, mime=img_mime(img), type=3, desc="Cover", data=img))
        f.save(v2_version=3) if ext == ".mp3" else f.save()
    else:
        return False
    cov = os.path.join(os.path.dirname(path), "cover.jpg")
    if not os.path.exists(cov):
        try:
            open(cov, "wb").write(img)
        except OSError:
            pass
    return True


def fill_missing_covers(c):
    """Downloaded files with no artwork: get the release cover from Discogs and embed it."""
    if ART["running"]:
        return
    ART.update(running=True, checked=0)
    try:
        rows = c.execute("""SELECT f.album_id, f.path, a.cover_image_url FROM dg_files f
                            LEFT JOIN albums a ON a.discogs_release_id=f.album_id""").fetchall()
        done_albums = {}
        for aid, path, url in rows:
            if not path or not os.path.isfile(path):
                continue
            ART["checked"] += 1
            if has_cover(path):
                continue
            if aid not in done_albums:
                done_albums[aid] = artwork(c, {"album_id": aid, "cover": url}, near=os.path.dirname(path))
            img = done_albums[aid]
            if img:
                try:
                    if embed_cover(path, img):
                        ART["fixed"] += 1
                except Exception as e:
                    ART["last_error"] = f"{os.path.basename(path)}: {e}"
    finally:
        ART["running"] = False


def tag(path, info, title=None, artist=None, position=None, s=None, img=None):
    """Write Discogs metadata the way Rekordbox reads it: Title, Artist, Album, Genre (styles), Label,
    Year, Remixer, Track number (numeric), Comment, and embedded artwork."""
    try:
        ensure("mutagen", "mutagen")
    except Exception:
        return "tagging skipped (mutagen not installed)"
    from mutagen import File
    s = s or DEFAULTS
    ext = os.path.splitext(path)[1].lower()
    t = title or info["title"]
    ar = artist or info["artist"]
    pos = position if position is not None else (info.get("position") or "")
    tl = info.get("tracklist") or []
    idx = next((i for i, x in enumerate(tl) if x[0] == pos), None) if pos else None
    trck = f"{idx + 1}/{len(tl)}" if idx is not None else ""
    genre = ", ".join(info["styles"][:3])
    bits = [pos, " ".join(x for x in (info["label"], info["catno"]) if x), str(info["year"] or "")]
    comment = " | ".join(b for b in bits if b)
    if s.get("comment_url"):
        comment += f" | {info['discogs']}"
    remixer = ", ".join(info.get("remixers") or [])
    album_artist = "Various Artists" if info["various"] else info["rel_artist"]
    if img is None:
        img = cover_bytes(info.get("cover"))
    try:
        if ext in (".mp3", ".wav", ".aiff", ".aif"):
            from mutagen import id3
            K = {".mp3": "mutagen.mp3:MP3", ".wav": "mutagen.wave:WAVE"}.get(ext, "mutagen.aiff:AIFF")
            mod, cls = K.split(":")
            f = getattr(__import__(mod, fromlist=[cls]), cls)(path)
            if f.tags is None:
                f.add_tags()
            T = f.tags
            for key in [k for k in list(T.keys()) if k.split(":")[0] in
                        ("TIT2", "TPE1", "TALB", "TPE2", "TCON", "TPUB", "TRCK", "COMM", "TDRC", "TYER", "TPE4", "APIC", "TIT3")]:
                del T[key]
            frames = [id3.TIT2(encoding=3, text=t), id3.TPE1(encoding=3, text=ar), id3.TALB(encoding=3, text=info["release"]),
                      id3.TPE2(encoding=3, text=album_artist), id3.TCON(encoding=3, text=genre),
                      id3.TPUB(encoding=3, text=info["label"] or ""), id3.COMM(encoding=3, lang="eng", desc="", text=comment),
                      id3.TXXX(encoding=3, desc="CATALOGNUMBER", text=info["catno"] or ""),
                      id3.TXXX(encoding=3, desc="DISCOGS_RELEASE_ID", text=str(info["album_id"])),
                      id3.TXXX(encoding=3, desc="VINYL_POSITION", text=str(pos))]
            if trck:
                frames.append(id3.TRCK(encoding=3, text=trck))
            if remixer:
                frames.append(id3.TPE4(encoding=3, text=remixer))
            if info.get("year"):
                frames.append(id3.TDRC(encoding=3, text=str(info["year"])))
            if img:
                frames.append(id3.APIC(encoding=3, mime=img_mime(img), type=3, desc="Cover", data=img))
            for fr in frames:
                T.add(fr)
            f.save(v2_version=3) if ext == ".mp3" else f.save()
        elif ext == ".flac":
            from mutagen.flac import FLAC, Picture
            f = FLAC(path)
            for k in ("title", "artist", "album", "albumartist", "genre", "label", "organization", "publisher",
                      "catalognumber", "tracknumber", "tracktotal", "totaltracks", "comment", "description", "date",
                      "year", "remixer", "discogs_release_id"):
                f.pop(k, None)
            f.update({"title": t, "artist": ar, "album": info["release"], "albumartist": album_artist, "genre": genre,
                      "label": info["label"] or "", "organization": info["label"] or "", "publisher": info["label"] or "",
                      "catalognumber": info["catno"] or "", "comment": comment, "description": comment,
                      "discogs_release_id": str(info["album_id"])})
            if idx is not None:
                f["tracknumber"], f["tracktotal"] = str(idx + 1), str(len(tl))
            if remixer:
                f["remixer"] = remixer
            if info.get("year"):
                f["date"] = str(info["year"])
            if img:
                pic = Picture(); pic.type = 3; pic.mime = img_mime(img); pic.data = img
                f.clear_pictures(); f.add_picture(pic)
            f.save()
        elif ext in (".m4a", ".alac", ".aac", ".mp4"):
            from mutagen.mp4 import MP4, MP4Cover
            f = MP4(path)
            f.update({"\xa9nam": t, "\xa9ART": ar, "\xa9alb": info["release"], "aART": album_artist,
                      "\xa9gen": genre, "\xa9cmt": comment})
            if idx is not None:
                f["trkn"] = [(idx + 1, len(tl))]
            if info.get("year"):
                f["\xa9day"] = str(info["year"])
            if img:
                f["covr"] = [MP4Cover(img, imageformat=MP4Cover.FORMAT_PNG if img_mime(img) == "image/png" else MP4Cover.FORMAT_JPEG)]
            f.save()
        else:
            f = File(path, easy=True)
            if f is not None:
                f.update({"title": t, "artist": ar, "album": info["release"], "genre": genre})
                f.save()
    except Exception as e:
        return f"tagging failed: {e}"
    return None


CONVERTIBLE = {"flac", "alac", "ape", "wv", "aif", "aiff", "m4a", "wav"}


def maybe_convert(path, s):
    """FLAC/AIFF/ALAC/APE/WavPack -> WAV (or AIFF), same sample rate and bit depth. Returns the new path
    (or the old one if nothing to do / it failed). Lossy files (MP3 etc.) are never converted."""
    target = (s.get("lossless_to") or "").lower()
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if not target or ext not in CONVERTIBLE or ext == target or (target == "aiff" and ext == "aif"):
        return path, None
    bits = 16
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        f = File(path)
        if ext == "m4a" and (not f or "alac" not in str(getattr(f.info, "codec", "")).lower()):
            return path, None                     # AAC in .m4a is lossy: leave it
        bits = int(getattr(f.info, "bits_per_sample", 0) or 16)
    except Exception:
        pass
    codec = {16: "s16", 24: "s24", 32: "s32"}.get(bits, "s24" if bits > 16 else "s16")
    codec = ("pcm_" + codec + ("le" if target == "wav" else "be"))
    out = unique(os.path.splitext(path)[0] + "." + target)
    try:
        ff = __import__("verify").ffmpeg_exe()
        r = subprocess.run([ff, "-nostdin", "-loglevel", "error", "-y", "-i", path, "-vn", "-map_metadata", "-1",
                            "-c:a", codec, out], capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) < 10000:
            if os.path.exists(out):
                os.remove(out)
            return path, f"convert to {target} failed: {(r.stderr or '').strip()[-150:]}"
    except Exception as e:
        return path, f"convert to {target} failed: {e}"
    if not s.get("keep_original"):
        try:
            os.remove(path)
        except OSError:
            pass
    return out, None


NORM_EXT = {"wav", "aiff", "aif", "flac", "mp3"}
NORM = {"running": False, "done": 0, "total": 0, "changed": 0, "errors": []}


def peak_normalise(path, s):
    """Scale a lossless file so its loudest point (true peak) sits at the target, e.g. -0.3 dB.
    Same format, sample rate and bit depth; no limiting, so nothing is squashed or clipped. MP3s are
    adjusted losslessly in 1.5 dB steps (see mp3gain.py); other lossy files are left alone. Returns (gain_db, error)."""
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext not in NORM_EXT:
        return None, None
    import verify
    try:
        _, pk = verify.loudness(path)
    except Exception as e:
        return None, f"normalise: couldn't measure: {e}"
    if pk is None:
        return None, None
    gain = float(s.get("normalise_db", -0.3)) - pk
    if ext == "mp3":
        # MP3s change in exact 1.5 dB steps without re-encoding (lossless); round down so the peak
        # never ends up above the target
        import math
        import mp3gain
        steps = math.floor(gain / 1.5 + 1e-9)
        lo, hi, n = mp3gain.headroom(path)
        if not n:
            return None, None
        steps = max(min(steps, 255 - hi), -(lo - 1) if lo > 0 else 0)
        if not steps:
            return 0.0, None
        if not mp3gain.apply(path, steps):
            return None, None
        return steps * 1.5, None
    if abs(gain) < 0.05:
        return 0.0, None
    bits = 16
    try:
        ensure("mutagen", "mutagen")
        from mutagen import File
        bits = int(getattr(File(path).info, "bits_per_sample", 0) or 16)
    except Exception:
        pass
    if ext == "flac":
        codec = ["-c:a", "flac", "-sample_fmt", "s32" if bits > 16 else "s16"] + (["-bits_per_raw_sample", "24"] if bits == 24 else [])
    else:
        w = {16: "s16", 24: "s24", 32: "s32"}.get(bits, "s24" if bits > 16 else "s16")
        codec = ["-c:a", "pcm_" + w + ("le" if ext == "wav" else "be")]
    tmp = path + ".norm." + ext
    try:
        ff = __import__("verify").ffmpeg_exe()
        r = subprocess.run([ff, "-nostdin", "-loglevel", "error", "-y", "-i", path, "-map", "0:a:0", "-map_metadata", "-1",
                            "-af", f"volume={gain:.3f}dB", *codec, "-f", {"aif": "aiff"}.get(ext, ext), tmp],
                           capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) < 10000:
            if os.path.exists(tmp):
                os.remove(tmp)
            return None, f"normalise failed: {(r.stderr or '').strip()[-150:]}"
        os.replace(tmp, path)
    except Exception as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        return None, f"normalise failed: {e}"
    return gain, None


def normalise_all(c, s):
    """Peak-normalise the lossless files already downloaded, re-tagging them afterwards."""
    if NORM["running"]:
        return
    NORM.update(running=True, done=0, changed=0, errors=[])
    try:
        rows = c.execute("SELECT album_id, video_id, path FROM dg_files WHERE normalised IS NULL").fetchall()
        rows = [r for r in rows if r[2] and os.path.isfile(r[2]) and os.path.splitext(r[2])[1].lower().lstrip(".") in NORM_EXT]
        NORM["total"] = len(rows)
        for aid, vid, path in rows:
            try:
                gain, err = peak_normalise(path, s)
                if err:
                    NORM["errors"].append(f"{os.path.basename(path)}: {err}")
                    continue
                if gain:
                    info = track_info(c, aid, vid if vid and not str(vid).startswith("pos:") else None)
                    tag(path, info, s=s, img=artwork(c, info, near=os.path.dirname(path)))
                    NORM["changed"] += 1
                c.execute("UPDATE dg_files SET normalised=?, lufs=NULL, peak=NULL WHERE album_id=? AND video_id=?",
                          (gain or 0.0, aid, vid))
                c.commit()
            finally:
                NORM["done"] += 1
        import rekordbox
        rekordbox.mark_dirty()
    finally:
        NORM["running"] = False


def img_mime(b):
    return "image/png" if b[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def folder_image(folder):
    """cover/folder/front image sitting next to a file, if any"""
    try:
        imgs = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in (".jpg", ".jpeg", ".png")]
    except OSError:
        return None
    if not imgs:
        return None
    pref = sorted(imgs, key=lambda f: (0 if re.search(r"cover|folder|front", f, re.I) else 1,
                                       -os.path.getsize(os.path.join(folder, f))))
    try:
        data = open(os.path.join(folder, pref[0]), "rb").read()
        return data if len(data) > 5000 else None
    except OSError:
        return None


def ensure(pkg, module):
    try:
        return __import__(module)
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--user", "--quiet", pkg])
        import site, importlib
        site.addsitedir(site.getusersitepackages())
        importlib.invalidate_caches()
        return __import__(module)


# ------------------------------------------------------------------ worker

class Ctx:
    """What one track job's steps share: the job, its settings, its log, and who/what to avoid."""
    def __init__(self, **kw):
        self.last_err = None
        self.stop = False
        self.__dict__.update(kw)


class Worker:
    def __init__(self):
        self.connect = None
        self.cache = None
        self.ev = threading.Event()
        self.running = {}
        self.ia_jobs = set()            # running Internet Archive jobs (they skip the Soulseek limits)
        self.procs = {}
        self.lock = threading.Lock()
        self.paused = False
        self.refresh_cover = None

    def start(self, connect, cache_dir):
        self.connect, self.cache = connect, cache_dir
        c = connect()
        c.executescript(SCHEMA)
        migrate(c)
        c.execute("UPDATE dg_queue SET status='queued' WHERE status IN ('searching','downloading','verifying')")
        for col in ("lufs REAL", "peak REAL", "bpm REAL", "cues TEXT", "normalised REAL", "khz REAL"):
            try:
                c.execute(f"ALTER TABLE dg_files ADD COLUMN {col}")
            except Exception:
                pass
        if settings(c).get("like_on_download", True):
            c.execute("""INSERT INTO user_interactions (album_id, interaction_type, video_id)
                         SELECT DISTINCT f.album_id, 'liked', f.video_id FROM dg_files f
                         WHERE f.video_id NOT LIKE 'pos:%' AND NOT EXISTS (SELECT 1 FROM user_interactions u
                           WHERE u.album_id=f.album_id AND u.video_id=f.video_id AND u.interaction_type='liked')""")
        c.commit(); c.close()
        sweep_mix_cuts(connect)
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.measure_loop, daemon=True).start()
        threading.Thread(target=wait_check, args=(connect,), daemon=True).start()
        threading.Thread(target=unlock_check, args=(connect,), daemon=True).start()
        threading.Thread(target=library_night, args=(connect,), daemon=True).start()
        threading.Thread(target=lane_loop, args=(connect,), daemon=True).start()
        c = connect()
        r = c.execute("SELECT value FROM dg_settings WHERE key='dl_paused'").fetchone()
        self.paused = bool(json.loads(r[0])) if r else self.paused       # you paused downloads: still paused
        c.close()
        threading.Thread(target=app_watch_loop, args=(connect,), daemon=True).start()
        import rekordbox
        rekordbox.start(connect, settings)
        c2 = connect()
        st = settings(c2)
        c2.close()
        threading.Thread(target=lambda: (connect_soulseek(st, force_shares=True), self.kick()), daemon=True).start()

    def measure_loop(self):
        """For each downloaded file, one at a time: measure loudness (auto gain in the player), then find
        the tempo and DJ cue points (for the rekordbox library). Rewrites the rekordbox XML after."""
        import verify
        import rekordbox
        failed = set()
        n_files = None
        try:
            c0 = self.connect()
            flagged = {r[0] for r in c0.execute("SELECT path FROM dg_queue WHERE status='check' AND path IS NOT NULL")}
            for aid, vid, path in c0.execute("SELECT album_id, video_id, path FROM dg_files").fetchall():
                if path and path not in flagged and os.path.isfile(path):
                    L = file_seconds(path)
                    if L is not None and L < 60:
                        flag_short(c0, aid, vid, path, L)
            c0.close()
        except Exception:
            traceback.print_exc()
        while True:
            try:
                c = self.connect()
                now_n = c.execute("SELECT COUNT(*) FROM dg_files").fetchone()[0]
                if now_n != n_files:                        # files added or removed: refresh the XML
                    n_files = now_n
                    rekordbox.mark_dirty()
                rows = c.execute("""SELECT album_id, video_id, path, lufs IS NULL, cues IS NULL, khz IS NULL FROM dg_files
                                    WHERE lufs IS NULL OR cues IS NULL LIMIT 20""").fetchall()
                todo = [r for r in rows if r[2] and (r[0], r[1]) not in failed]
                if not todo and time.time() - getattr(self, "_art_at", 0) > 3600:
                    self._art_at = time.time()
                    fill_missing_covers(c)
                    sweep_empty(c)                 # folders emptied outside Digger, once an hour
                for aid, vid, path, need_lufs, need_cues, need_khz in todo:
                    if not os.path.isfile(path):
                        failed.add((aid, vid))
                        continue
                    L = file_seconds(path)
                    if L is not None and L < 60:
                        flag_short(c, aid, vid, path, L)
                        failed.add((aid, vid))
                        continue
                    try:
                        if need_lufs:
                            i, pk = verify.loudness(path)
                            c.execute("UPDATE dg_files SET lufs=?, peak=? WHERE album_id=? AND video_id=?", (i, pk, aid, vid))
                            c.commit()
                        if need_cues:
                            import cues as cuemod
                            r = cuemod.analyse(verify.decode(path))
                            c.execute("UPDATE dg_files SET bpm=?, cues=? WHERE album_id=? AND video_id=?",
                                      (r["bpm"], json.dumps(r["cues"]), aid, vid))
                            c.commit()
                            rekordbox.mark_dirty()
                        if need_khz:                     # straight after: the whole-file decode is reused
                            measure_khz(c, aid, vid, path)
                    except Exception as e:
                        print(f"Couldn't analyse {os.path.basename(path)} (skipped): {e}")
                        failed.add((aid, vid))
                lossy = [] if todo else c.execute(
                    """SELECT album_id, video_id, path FROM dg_files WHERE khz IS NULL
                       AND lower(format) IN ('mp3', 'm4a', 'aac', 'ogg', 'opus', 'wav', 'aiff', 'aif', 'flac', 'alac') LIMIT 20""").fetchall()
                for aid, vid, path in lossy:
                    measure_khz(c, aid, vid, path)
                unchecked = []
                if not todo and not lossy:             # downloads from before the full checks: check them too
                    unchecked = [r for r in c.execute(
                        """SELECT f.album_id, f.video_id, f.path FROM dg_files f LEFT JOIN dg_quality q ON q.path=f.path
                           WHERE (q.info IS NULL) AND f.path IS NOT NULL AND f.path NOT LIKE '%[YT%' LIMIT 40""").fetchall()
                                 if (r[0], r[1]) not in failed][:10]
                    for aid, vid, path in unchecked:
                        if not os.path.isfile(path):
                            failed.add((aid, vid))
                            continue
                        measure_khz(c, aid, vid, path)
                        if not c.execute("SELECT 1 FROM dg_quality WHERE path=? AND info IS NOT NULL", (path,)).fetchone():
                            failed.add((aid, vid))
                todo = todo or lossy or unchecked
                c.close()
                time.sleep(3 if todo else 20)
            except Exception:
                traceback.print_exc()
                time.sleep(30)

    def kick(self):
        self.ev.set()

    def cancel(self, jid):
        p = self.procs.get(jid)
        if p:
            kill_proc(p)

    def loop(self):
        while True:
            self.ev.wait(5)
            self.ev.clear()
            if self.paused:
                continue
            try:
                c = self.connect()
                s = settings(c)
                # Internet Archive files don't need Soulseek: start them whatever state it's in (two at a time)
                for (jid,) in c.execute("""SELECT id FROM dg_queue WHERE status='queued' AND album_id LIKE 'ia:%'
                                           AND not_before<=? ORDER BY id LIMIT 2""", (now(),)).fetchall():
                    with self.lock:
                        if jid in self.running or sum(1 for k in self.running if k in self.ia_jobs) >= 2:
                            continue
                        self.running[jid] = True
                        self.ia_jobs.add(jid)
                    threading.Thread(target=self.run, args=(jid,), daemon=True).start()
                if not soulseek.online():                 # the app has the login, you disconnected, or not in yet
                    c.close()
                    continue
                if s.get("require_sharing", True) and not soulseek.sharing():
                    c.close()                             # don't take from people until we're sharing back
                    continue
                limit = max(1, min(int(s.get("parallel", 4) or 1), 100))
                if time.time() < NET["calm_until"]:
                    limit = min(limit, 2)                     # recovering from a connection shortage
                with self.lock:
                    free = limit - len(self.running)
                if time.time() < NET["until"]:
                    free = 0                              # backing off: the Mac ran short of connections
                if free > 0:
                    c.execute("UPDATE dg_queue SET status='queued' WHERE status='waiting' AND not_before<=?", (now(),))
                    c.execute("UPDATE dg_queue SET status='queued' WHERE status='notfound' AND not_before<=? AND not_before>0", (now(),))
                    c.commit()
                    ids = [r[0] for r in c.execute("""SELECT id FROM dg_queue WHERE status='queued' AND not_before<=?
                                                      ORDER BY CASE origin WHEN 'grab' THEN 0 WHEN 'like' THEN 1 ELSE 2 END, id
                                                      LIMIT ?""", (now(), free + len(self.running)))]
                    for jid in ids:
                        with self.lock:
                            if jid in self.running or len(self.running) >= limit:
                                continue
                            self.running[jid] = True
                        threading.Thread(target=self.run, args=(jid,), daemon=True).start()
                c.close()
            except Exception:
                traceback.print_exc()

    def run(self, jid):
        c = self.connect()
        log = []

        def setj(**kw):
            kw["updated"] = now()
            if kw.get("status") in ("notfound", "failed"):
                # Find better / Replace that came up empty: you keep the file you had, back in Done
                o = c.execute("SELECT origin FROM dg_queue WHERE id=?", (jid,)).fetchone()
                old = next((y[9:] for y in reversed(log) if y.startswith("replace: ")), None) if o and o[0] == "better" else None
                if old and os.path.isfile(old):
                    log.append("no surer or better copy found - your file stays")
                    kw.update(status="check" if is_held(old) else "done", path=old, not_before=0,
                              error="Nothing surer found - this is still the best copy, check it" if is_held(old) else None)
                    sc = next((y[14:] for y in reversed(log) if y.startswith("replace_mode: ")), "")
                    try:
                        kw["verify_score"] = float(sc) if sc else None
                    except ValueError:
                        pass
            if "log" not in kw:
                kw["log"] = json.dumps(log[-60:])
            c.execute(f"UPDATE dg_queue SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), jid))
            c.commit()
            if kw.get("status") and kw["status"] != "downloading":
                RATE.pop(jid, None)
            if kw.get("status") in ("done", "cancelled", "failed", "check"):
                JOB_RESULTS.pop(jid, None)                # only needed while it's still being looked for
        try:
            j = c.execute("SELECT * FROM dg_queue WHERE id=?", (jid,)).fetchone()
            if not j or j["status"] != "queued":
                return
            log = json.loads(j["log"] or "[]")
            s = settings(c)
            root = root_dir(s)
            parent = os.path.dirname(root.rstrip("/")) or root
            if not os.path.isdir(parent):
                setj(status="waiting", not_before=now() + 600, error=f"Download drive not connected: {parent}")
                return
            if str(j["album_id"]).startswith("ia:"):
                return self.run_archive(c, j, s, root, log, setj)
            if j["kind"] == "release":
                return self.run_release(c, j, s, root, log, setj)
            dup = same_track_file(c, j["album_id"], j["video_id"]) if j["origin"] != "better" else None
            if dup:                                      # liked twice (two uploads of one track): you have it
                log.append(f"you already have this track: {dup}")
                setj(status="cancelled", error=f"You already have it: {os.path.basename(dup)}")
                return
            info = track_info(c, j["album_id"], j["video_id"])
            if log and log[-1] == "release match requested":
                log.pop()
                hold = None
                if log and log[-1].startswith("held while matching: "):
                    hu, hf, hp = log.pop()[21:].split("|", 2)
                    hold = (hu, hf, hp) if os.path.isfile(hp) else None
                if self.release_match(c, j, info, s, root, log, setj, self.reference(c, info), force=True):
                    if hold:
                        # found by sound: the held copy was the wrong one
                        try:
                            os.remove(hold[2])
                        except OSError:
                            pass
                        mark_wrong(c, {"album_id": j["album_id"], "video_id": j["video_id"], "user": hold[0], "file": hold[1]})
                        log.append(f"rejected {hold[0]}: {hold[1]}")
                        setj(log=json.dumps(log[-60:]))
                    return
                if hold:
                    log.append("not found in the whole release - the held file is back for you to check")
                    setj(status="check", path=hold[2], user=hold[0], file=hold[1], not_before=0, log=json.dumps(log[-60:]),
                         error="Not found in the whole release either - check this file")
                    return
                # back on the normal schedule: its own searches are tried again later, as before
                retry = s["keep_looking"] and (j["attempts"] or 0) < s["max_attempts"]
                setj(status="notfound", not_before=now() + s["retry_hours"] * 3600 if retry else 0,
                     error="Not found in the whole release either")
                return
            setj(status="searching", attempts=(j["attempts"] or 0) + 1, error=None, progress=None)
            conf = sockseek_conf(s)
            banned = {u.strip().lower() for u in conf.get("banned-users", "").split(",") if u.strip()}
            banned |= avoid_users(c)
            day = datetime.date.today().isoformat()
            today = {r[0]: r[1] for r in c.execute("SELECT user, n FROM dg_user_counts WHERE day=?", (day,))}
            rejected = {x.split(": ", 1)[0].replace("rejected ", "") + "|" + x.split(": ", 1)[1]
                        for x in log if x.startswith("rejected ") and ": " in x}
            rejected |= wrong_files(c, j["album_id"], j["video_id"])
            kept_names = {n for (n,) in c.execute("SELECT name FROM dg_kept WHERE album_id=? AND video_id IS ?",
                                                  (j["album_id"], j["video_id"])) if n}
            kept_hashes = {h for (h,) in c.execute("SELECT sha1 FROM dg_kept WHERE album_id=? AND video_id IS ?",
                                                   (j["album_id"], j["video_id"]))}
            ctx = Ctx(c=c, j=j, jid=jid, info=info, s=s, root=root, log=log, setj=setj, banned=banned, today=today,
                      day=day, rejected=rejected, kept_names=kept_names, kept_hashes=kept_hashes)
            resume = json.loads(j["stage"] or "null") if "stage" in j.keys() else None
            if resume and resume.get("got") and os.path.isfile(resume["got"]):
                # Digger stopped after this file arrived: carry on from the check, no new download
                log.append("carrying on with the file that had arrived: " + os.path.basename(resume["got"]))
                step = resume.get("step") or 1
                if self.vet_and_place(ctx, resume["cand"], resume["got"], step) != "next":
                    return
                setj(stage=None)
            found = self.find(ctx)
            if not found:
                return
            cands, step = found
            last_err = ctx.last_err
            for cand in cands[:4]:
                if held():
                    setj(status="queued", not_before=now() + 60, stage=None,
                         error="Waiting: the Soulseek app is open" if app_open() else "Waiting: Digger is disconnected from Soulseek")
                    return
                got = self.fetch(ctx, cand)
                if got is None:
                    if ctx.stop:
                        return
                    continue
                setj(stage=json.dumps({"got": got, "cand": cand, "step": step}))     # survives a restart
                if self.vet_and_place(ctx, cand, got, step) != "next":
                    return
                setj(stage=None)
            extra = {"results": None} if any(cd.get("chosen") for cd in cands) else {}   # a picked copy that failed: search next time
            who = waiting_for(c, jid)
            setj(status="failed" if not s["keep_looking"] and not who else "notfound", stage=None,
                 not_before=now() + 3600 if s["keep_looking"] else 0,
                 error=(f"Waiting for {', '.join(who)} to come back online (they have it)" if who else None)
                 or ctx.last_err or last_err or "download failed", **extra)
        except Exception as e:
            if net_trouble(str(e)):
                log.append("the Mac ran short of network connections - pausing searches for 2 minutes")
                try:
                    setj(status="queued", not_before=now() + 180, error="Network busy - trying again shortly")
                except Exception:
                    pass
                return
            if "Soulseek busy" in str(e):
                log.append("Soulseek didn't answer in time - trying again in 10 minutes")
                try:
                    setj(status="queued", not_before=now() + 600, error="Soulseek busy - trying again shortly")
                except Exception:
                    pass
                return
            if "listening port" in str(e) or "Failed to start listening" in str(e):
                log.append("Soulseek port busy for a moment - trying again in a minute")
                try:
                    setj(status="queued", not_before=now() + 60, error=None)
                except Exception:
                    pass
                return
            traceback.print_exc()
            log.append(str(e))
            try:
                setj(status="failed", error=str(e)[:300])
            except Exception:
                pass
        finally:
            with self.lock:
                self.running.pop(jid, None)
                self.ia_jobs.discard(jid)
            c.close()
            self.kick()

    # ------------------------------------------------------------------ a track, step by step
    # find: search Soulseek, keep the copies your rules allow, best first
    # fetch: download one copy into staging
    # vet_and_place: is it the whole right track (kept before? length, DJ-mix cut, sound check, part copy,
    #                a better copy?), then file it (done) or park it for you to check
    # Each step logs what it did and why; after fetch the arrived file is saved in dg_queue.stage, so if Digger
    # stops, the job carries on from the check instead of downloading again.

    def find(self, x):
        c, j, info, s, log, setj = x.c, x.j, x.info, x.s, x.log, x.setj
        prev = json.loads(j["results"] or "[]")
        chosen = [r for r in prev if r.get("chosen")]
        if chosen:
            return chosen, j["step"] or 1
        cands, step, query, why = [], None, None, {}
        lenient = dict(s, quality="any", formats=[], length_tol=1000, strict_mix=False)
        locked_ok, seen_all = {}, []
        for st, q in ladder(info, s):
            res = search(s, q, log)
            setj(query=q, step=st)
            seen_all += list(res)
            for r in getattr(res, "locked", ()):
                if (r["user"] or "").lower() not in x.banned and not allowed(r, info, lenient, st, {}, x.banned, set()):
                    locked_ok.setdefault((r["user"], r["path"]), r)
            ok = []
            for r in res:
                reason = allowed(r, info, s, st, x.today, x.banned, x.rejected)
                if not reason and remote_name(r["path"]) in x.kept_names:
                    reason = "the file you already kept"
                if not reason and below_minimum(r["user"], s):
                    reason = "your share is below their minimum"
                if reason:
                    why[reason] = why.get(reason, 0) + 1
                else:
                    ok.append(r)
            if ok:
                cands, step, query = sorted(ok, key=lambda r: rank(r, info, s, x.today)), st, q
                break
            if res:
                log.append("all rejected: " + ", ".join(f"{k} x{v}" for k, v in sorted(why.items(), key=lambda kv: -kv[1])[:5]))
        JOB_RESULTS[x.jid] = seen_all[-3000:]
        while len(JOB_RESULTS) > 150:             # never grows without limit
            JOB_RESULTS.pop(next(iter(JOB_RESULTS)))
        setj(locked=json.dumps([{k: r.get(k) for k in ("user", "path", "ext", "bitrate", "size")}
                                for r in list(locked_ok.values())[:30]]))
        if not cands:
            ref = self.reference(c, info)
            if s["release_match"] and s["verify"] and ref and self.release_match(c, j, info, s, x.root, log, setj, ref):
                return None
            retry = s["keep_looking"] and (j["attempts"] or 0) + 1 < s["max_attempts"]
            setj(status="notfound", not_before=now() + s["retry_hours"] * 3600 if retry else 0,
                 error="Not found" + (f" - trying again in {s['retry_hours']}h" if retry else ""))
            return None
        if s["handpick"] or (step >= 3 and s["loose_policy"] == "ask"):
            setj(status="choose", results=json.dumps(cands[:40]), step=step, query=query)
            return None
        return cands, step

    def fetch(self, x, cand):
        """Download one copy. -> its path, or None (x.last_err says why; x.stop: don't try other copies)."""
        c, jid, s, log, setj = x.c, x.jid, x.s, x.log, x.setj
        staging = os.path.join(x.root, ".staging", str(jid))
        setj(status="downloading", user=cand["user"], file=cand["path"], progress=0)
        log.append(f"trying {cand['user']}: {cand['path']}")
        try:
            shutil.rmtree(staging, ignore_errors=True)
            got = download_file(s, cand, staging, jid,
                                lambda p: (note_rate(jid, p, int(cand.get("size") or 0)),
                                           c.execute("UPDATE dg_queue SET progress=? WHERE id=?", (p, jid)), c.commit()))
        except Exception as e:
            x.last_err = str(e)
            log.append(x.last_err)
            if offline_error(x.last_err) and slskd_backend.user_status(cand["user"]) == "offline":
                wait_for_user(c, jid, cand)
                log.append(f"{cand['user']} went offline - Digger will ask them for it when they're back")
            if c.execute("SELECT status FROM dg_queue WHERE id=?", (jid,)).fetchone()[0] == "cancelled":
                x.stop = True
            elif held():
                log.append("stopped: Soulseek disconnected - carries on when it's back")
                setj(status="queued", not_before=now() + 60,
                     error="Waiting: the Soulseek app is open" if app_open() else "Waiting: Digger is disconnected from Soulseek")
                x.stop = True
            return None
        c.execute("""INSERT INTO dg_user_counts VALUES (?,?,1) ON CONFLICT(user, day) DO UPDATE SET n=n+1""",
                  (cand["user"], x.day))
        return got

    def vet_and_place(self, x, cand, got, step):
        """-> "next" (try another copy), "done" or "check" (or "release": handed to the whole-release search)."""
        c, j, info, s, root, log, setj = x.c, x.j, x.info, x.s, x.root, x.log, x.setj
        staging = os.path.dirname(got) if os.path.dirname(got).startswith(os.path.join(root, ".staging")) else None

        def reject(why, err=None):
            if why:
                log.append(why)
            log.append(f"rejected {cand['user']}: {cand['path']}")
            if err:
                x.last_err = err
            if staging:
                shutil.rmtree(staging, ignore_errors=True)
            return "next"
        if x.kept_hashes:
            try:
                dup = sha1_of(got) in x.kept_hashes
            except OSError:
                dup = False
            if dup:
                return reject("the same file you already kept (under another name) - next file",
                              "Only found the file you already kept")
        bad = length_problem(got, info, s, c)
        if info.get("length_note"):
            log.append(info.pop("length_note"))
        if not bad and s.get("reject_mix_cuts", True):
            cut, a, b = mix_cut(got)
            if cut:
                bad = f"looks cut from a DJ-mixed CD: starts ({a:.0f} dB) and ends ({b:.0f} dB) mid-music"
        if bad:
            return reject(bad, bad)
        # check it against YouTube first, while it still has its original name
        status, verdict, new_score = "done", None, None
        check_id, gone = info["video_id"], info["dead"] or str(info["video_id"]).startswith(("pos:", "webv:"))
        if gone:                                    # the record's video is gone: use the other upload, if found
            try:
                alt = c.execute("SELECT alt_id FROM dg_alt_video WHERE video_id=? AND alt_id IS NOT NULL",
                                (info["video_id"],)).fetchone()
                if alt:
                    check_id, gone = alt[0], False
            except Exception:
                pass
        if s["verify"] and not gone:
            setj(status="verifying")
            try:
                import verify
                if check_id.startswith("bc:"):
                    import bandcamp
                    verify.SOURCES[check_id] = bandcamp.stream_url(c, check_id[3:])
                v = verify.compare(check_id, got, self.cache)
                verdict = verify.verdict(v["score"])
                log.append(f"fingerprint {v['score']:.3f} at speed {v['speed']}")
                c.execute("""INSERT INTO dg_video_state (video_id, duration) VALUES (?,?)
                             ON CONFLICT(video_id) DO UPDATE SET duration=excluded.duration""",
                          (info["video_id"], v["yt_duration"]))
                setj(verify_score=v["score"])
                new_score = v["score"]
                ma = norm(main_artist(info["artist"]))
                if v["score"] < 0.003 and ma and ma not in norm(cand["path"].replace("\\", "/")):
                    # sounds nothing like it and the artist isn't in the name: a different song that only
                    # shares a word ("Paris Version" -> Mica Paris). Don't hold it, try the next file.
                    return reject("sounds nothing like it and the artist isn't in the name - wrong song, next file")
                cut = verify.partial(v, info.get("seconds"))
                if cut:
                    # the right song, but only part of it (ripped from a mix, or a broken copy): next file
                    return reject(f"right song, but the file {cut} - next file", f"Only part-copies found (the file {cut})")
                if verdict < 0 or (verdict == 0 and step >= 3):
                    status = "check"
            except Exception as e:
                msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e))
                if re.search(r"Invalid data found|Error opening input|could not find codec|moov atom not found", msg):
                    # the download itself is broken (not the YouTube side): try the next file
                    return reject("the downloaded file is damaged - it can't be read")
                log.append("couldn't check against YouTube: " + msg[:150])
                if step >= 3:
                    status = "check"
        ac = None
        if (s.get("acoustid_key") or "").strip():
            # independent of YouTube: what AcoustID says the file is, against every name Digger has for the track
            setj(status="verifying")
            import acoustid_check, official
            ac = acoustid_check.check(c, s["acoustid_key"].strip(), got, info, official.official_names)
            log.append(acoustid_check.describe(ac))
            if ac["verdict"] == "match" and status == "check" and verdict is None:
                status = "done"                        # nothing to listen to, but AcoustID knows it by its name
            elif ac["verdict"] == "different" and status == "done" and ac_sure_name(ac):
                an = ac_sure_name(ac)                  # sounds right, and AcoustID is sure of its name: use that name
                info = dict(info, artist=an[0] or info["artist"], title=an[1], base=an[1], mix="")
                log.append(f"named as AcoustID knows it: {an[0]} - {an[1]}")
            elif ac["verdict"] == "different" and status == "done":
                status = "check"                       # sounds right to YouTube, but the names disagree: you decide
        bitrate = int(cand["bitrate"]) if str(cand.get("bitrate") or "").isdigit() else None
        if status == "check" and verdict is not None and verdict < 0 and s["release_match"] \
                and self.release_match(c, j, info, s, root, log, setj, check_id):
            log.append(f"rejected {cand['user']}: {cand['path']}")
            if staging:
                shutil.rmtree(staging, ignore_errors=True)
            setj(stage=None)
            return "release"
        if status == "check" and j["origin"] == "better":
            # Replace: an unsure copy only bothers you if it's still surer than the file you have
            old_ = next((y[9:] for y in reversed(log) if y.startswith("replace: ")), None)
            mode_ = next((y[14:] for y in reversed(log) if y.startswith("replace_mode: ")), None)
            if old_ and mode_ is not None and os.path.isfile(old_):
                why = replace_verdict(c, old_, mode_, got, ac, new_score)
                if why:
                    return reject(why + " - next file", "Nothing surer or better found yet (your file stays)")
        if status == "check":
            # not sure it's the right track: park it untouched (original name, no tags, no conversion)
            # until you confirm it in the Downloads panel
            hold = unique(os.path.join(root, HOLD_DIR, safe(os.path.basename(got))))
            os.makedirs(os.path.dirname(hold), exist_ok=True)
            shutil.move(got, hold)
            if staging:
                shutil.rmtree(staging, ignore_errors=True)
            log.append(f"kept as it came, in {HOLD_DIR}, until you confirm it")
            if ac and ac.get("verdict") in ("match", "different", "unknown"):
                ac_store(c, hold, ac)
            named = ac and ac.get("verdict") == "different"
            setj(path=hold, progress=100, status="check", stage=None,
                 error=("Names disagree: " + acoustid_check.describe(ac) + (" (it does match the YouTube audio)" if verdict and verdict > 0 else "") + " - check it") if named else
                 "Doesn't match the YouTube audio - check it" if verdict is not None else
                 "Loose match that couldn't be checked against YouTube - check it")
            return "check"
        old = next((y[9:] for y in reversed(log) if y.startswith("replace: ")), None) if j["origin"] == "better" else None
        mode = next((y[14:] for y in reversed(log) if y.startswith("replace_mode: ")), None) if old else None
        if old and mode is not None and os.path.isfile(old):
            why = replace_verdict(c, old, mode, got, ac, new_score)
            if why:
                return reject(why + " - next file", "Nothing surer or better found yet (your file stays)")
        elif old and os.path.splitext(got)[1].lower().lstrip(".") in ("mp3", "m4a", "aac", "ogg", "opus"):
            # replacing a dull copy: a lossy one only counts if it really reaches higher
            import verify
            ok_ = c.execute("SELECT khz FROM dg_files WHERE path=?", (old,)).fetchone()
            was = ok_[0] if ok_ and ok_[0] and ok_[0] > 0 else 0
            try:
                khz = verify.bandwidth(verify.decode(got, max(0.0, (file_seconds(got) or 0) * 0.4), 30, sr=44100))
            except Exception:
                khz = None
            if not khz or khz < max(LOW_KHZ, was + 0.5):
                return reject(f"this copy only reaches {khz or '?'} kHz - no better, next file",
                              "No better copy found yet (the current file stays)")
        dest = file_download(c, info, s, root, got, bitrate, log, verdict)
        if ac and ac.get("verdict") in ("match", "different", "unknown"):
            ac_store(c, dest, ac)
            if ac_sure_name(ac) and any(l.startswith("named as AcoustID knows it") for l in log[-6:]):
                c.execute("UPDATE dg_acoustid SET ok=1 WHERE path=?", (dest,))      # renamed: nothing left to flag
        if staging:
            shutil.rmtree(staging, ignore_errors=True)
        if old and os.path.normpath(old) != os.path.normpath(dest) and os.path.isfile(old):
            os.remove(old)                         # the better copy replaces it
            prune_empty(c, old)
            log.append(f"replaced the old copy: {os.path.basename(old)}")
        like_downloaded(c, info, s, log)
        setj(path=dest, progress=100, status="done", error=None, stage=None)
        return "done"


    def run_release(self, c, j, s, root, log, setj):
        a = c.execute("SELECT * FROM albums WHERE discogs_release_id=?", (j["album_id"],)).fetchone()
        tl = [tuple(r) for r in c.execute("SELECT position, title, duration FROM tracks WHERE album_id=? ORDER BY id", (j["album_id"],))]
        info = track_info(c, j["album_id"], None)
        n = len(tl)
        if s["what"] == "release_small" and n > s["release_max_tracks"]:
            setj(status="failed", error=f"{n} tracks - over your {s['release_max_tracks']}-track limit for whole releases")
            return
        artist = q_clean(main_artist(clean(a["artist"]))) if not info["various"] else ""
        q = (f"artist={artist}, " if artist else "") + f"album={q_clean(a['title'])}"
        staging = os.path.join(root, ".staging", str(j["id"]))
        resume = json.loads(j["stage"] or "null") if "stage" in j.keys() else None
        if resume and resume.get("files") and all(os.path.isfile(f) for f in resume["files"]):
            # Digger stopped after the folder arrived: file it now, no new download
            log.append(f"carrying on with the {len(resume['files'])} files that had arrived")
            setj(stage=None)
            return self.place_release(c, j, s, root, log, setj, a, tl, info, resume["files"], [], staging)
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
        fmt = {"lossless": "flac,wav,aiff,aif,alac,ape,wv", "320": ALLFMT, "any": ALLFMT}[s["quality"]]
        setj(status="searching", attempts=(j["attempts"] or 0) + 1, query=q, step=1, error=None)
        spec = {"query": q, "formats": fmt.split(","), "pref": s["formats"] or ["flac"],
                "min_tracks": max(1, n - 1) if n else 1,
                "max_tracks": s["release_max_tracks"] if s["what"] == "release_small" else None,
                "min_bitrate": 315 if s["quality"] == "320" else 0}
        files, tail = self.fetch_album(j["id"], s, staging, log, setj, spec=spec)
        if files:
            setj(stage=json.dumps({"files": files}))          # survives a restart
        out = self.place_release(c, j, s, root, log, setj, a, tl, info, files, tail, staging)
        setj(stage=None)
        return out

    def fetch_album(self, jid, s, staging, log, setj, max_bytes=None, spec=None):
        """Run a whole-folder (album) download into staging; returns (audio files, last output lines)."""
        SEARCHES.wait(s["searches_per_window"], s["window_sec"])
        if spec:
            log.append(f"album search [{spec['query']}]")
            conf = sockseek_conf(s)
            banned = {u.strip().lower() for u in conf.get("banned-users", "").split(",") if u.strip()}
            try:
                c_ = self.connect()
                banned |= avoid_users(c_)
                c_.close()
            except Exception:
                pass
            got, nfolders = slskd_backend.pick_folder(spec["query"], spec.get("formats"), spec.get("pref") or [],
                                                      spec.get("min_tracks") or 1, spec.get("max_tracks"),
                                                      spec.get("min_bitrate") or 0, banned)
            if not got:
                log.append(f"no matching folder ({nfolders} folders in the results)")
                return [], []
            user, folder, files = got
            try:                                   # the search only lists matching files: open the folder for the rest
                remote_folder = files[0]["path"].rsplit("\\", 1)[0] if "\\" in files[0]["path"] else folder
                full = [f for f in slskd_backend.browse_folder(user, remote_folder) if f["ext"] in AUDIO
                        and (not spec.get("formats") or f["ext"] in spec["formats"])]
                if len(full) > len(files) and (not spec.get("max_tracks") or len(full) <= spec["max_tracks"]):
                    files = full
            except Exception as e:
                log.append(f"couldn't open the folder for the full list: {str(e)[:80]}")
            log.append(f"folder from {user}: {folder} ({len(files)} files)")
            setj(status="downloading", user=user, file=folder, progress=0)
            h = slskd_backend.Handle()
            self.procs[jid] = h
            try:
                tot = sum(int(f.get("size") or 0) for f in files)
                out = slskd_backend.download_folder(user, files, staging, h, max_bytes=max_bytes,
                                                    on_progress=lambda p: (note_rate(jid, p, tot), setj(progress=p)))
            except Exception as e:
                log.append(str(e))
                out = []
            finally:
                self.procs.pop(jid, None)
            return out, []
        return [], []

    def run_archive(self, c, j, s, root, log, setj):
        """Internet Archive records: no searching, just fetch the best file the Archive has for each track."""
        import archive
        archive.refresh(c, j["album_id"])
        if j["kind"] == "release":
            vids = [r[0] for r in c.execute("SELECT video_id FROM album_videos WHERE album_id=? ORDER BY order_index",
                                            (j["album_id"],))]
        else:
            vids = [j["video_id"]]
        staging = os.path.join(root, ".staging", f"{j['id']}-ia")
        os.makedirs(staging, exist_ok=True)
        done, last = 0, None
        try:
            for n, vid in enumerate(vids):
                if c.execute("SELECT 1 FROM dg_files WHERE album_id=? AND video_id=?", (j["album_id"], vid)).fetchone():
                    done += 1
                    continue
                t = archive.track(c, vid)
                if not t:
                    log.append(f"no file on the Archive for {vid}")
                    continue
                info = track_info(c, j["album_id"], vid)
                label = f"{t['best']} ({t['best_format']}{', %d MB' % (t['best_size'] // 1000000) if t['best_size'] else ''})"
                setj(status="downloading", user="Internet Archive", file=t["best"], progress=0, error=None,
                     step=n + 1 if len(vids) > 1 else None)
                tmp = os.path.join(staging, safe(os.path.basename(t["best"])))

                def prog(p, n=n):
                    whole = (n + p / 100) / len(vids) * 100
                    c.execute("UPDATE dg_queue SET progress=?, updated=? WHERE id=?", (round(whole, 1), now(), j["id"]))
                    c.commit()
                archive.download(t["best_url"], tmp, prog)
                if tmp.lower().endswith(".shn"):                 # Shorten: turn it into FLAC first
                    flac = os.path.splitext(tmp)[0] + ".flac"
                    import verify
                    subprocess.run([verify.tools()["ffmpeg"], "-nostdin", "-loglevel", "error", "-y", "-i", tmp, flac], check=True)
                    os.remove(tmp)
                    tmp = flac
                log.append(f"from the Internet Archive: {label}")
                last = file_download(c, info, s, root, tmp, None, log, verified=1)
                if j["kind"] == "track":
                    like_downloaded(c, info, s, log)
                done += 1
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        log.append("straight from the Internet Archive")
        if not done:
            setj(status="failed", error="The Archive had no file for this", progress=None)
        else:
            setj(status="done", path=last if j["kind"] == "track" else (os.path.dirname(last) if last else None),
                 progress=100, error=None if done == len(vids) else f"Got {done} of {len(vids)} files")

    def yt_upscale(self, jid):
        """No good copy on Soulseek: take the YouTube audio itself, rebuild its top end with Apollo
        and file it like a download, named "... [YT+Apollo]" so it's clear where it came from."""
        c = self.connect()
        r = c.execute("SELECT * FROM dg_queue WHERE id=?", (jid,)).fetchone()
        log = json.loads(r["log"] or "[]")

        def setj(**kw):
            kw["updated"] = now()
            kw.setdefault("log", json.dumps(log[-60:]))
            c.execute(f"UPDATE dg_queue SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), jid))
            c.commit()
        tmp = None
        try:
            import apollo_run
            import verify
            s = settings(c)
            info = track_info(c, r["album_id"], r["video_id"])
            ref = self.reference(c, info)
            if not ref or str(ref).startswith("bc:"):
                raise RuntimeError("no YouTube video for this track")
            tmp = os.path.join(root_dir(s), ".staging", f"{jid}-yt")
            shutil.rmtree(tmp, ignore_errors=True)
            # other uploads of the same track can be much cleaner (an official upload vs a re-uploaded MP3)
            setj(status="searching", error="Comparing YouTube uploads of this track for the cleanest one",
                 progress=None, user="YouTube", file=ref)
            q = " ".join(x for x in (main_artist(info["artist"] or ""), info["title"] or "") if x)
            log.append(f"looking at YouTube uploads of \"{q}\":")
            try:
                pick, why, khz = verify.best_upload(ref, q, self.cache, info.get("seconds"), log=log.append)
            except Exception as e:
                pick, why, khz = ref, f"couldn't compare uploads ({str(e)[:80]})", None
            log.append(f"using {pick}: {why}")
            setj(status="downloading", error="Getting the YouTube audio", file=pick)
            src = verify.youtube_download(pick, tmp)
            log.append(f"YouTube audio: {os.path.basename(src)} ({os.path.getsize(src) // 1000} kB)")
            if khz and khz >= 19:
                # it already reaches the top: Apollo would add little, so file it as it is
                log.append(f"it already reaches {khz} kHz - no upscaling needed")
                out, tag_ = src, " [YT]"
            else:
                if apollo_run.JOB_LOCK.locked():
                    setj(status="verifying", error="Waiting for Apollo (another track is being upscaled)")
                setj(status="verifying", error="Upscaling with Apollo (roughly 2-3x the track's length)")
                out, tag_ = apollo_run.upscale(src, os.path.join(tmp, "apollo.wav"), log=log.append), " [YT+Apollo]"
            dest = file_download(c, info, s, root_dir(s), out, None, log)
            stem, ext = os.path.splitext(dest)
            marked = unique(stem + tag_ + ext)
            os.rename(dest, marked)
            c.execute("UPDATE dg_files SET path=?, verified=NULL WHERE path=?", (marked, dest))
            log.append(("filed the upscaled YouTube audio: " if tag_ == " [YT+Apollo]" else "filed the YouTube audio: ")
                       + os.path.basename(marked))
            like_downloaded(c, info, s, log)
            setj(status="done", path=marked, progress=100, error=None, verify_score=None)
            import rekordbox
            rekordbox.mark_dirty()
        except Exception as e:
            log.append("YouTube + upscale failed: " + str(e)[:200])
            setj(status="failed", error="YouTube + upscale failed: " + str(e)[:160])
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            c.close()

    def cancel_soft(self, jid):
        """Stop a running Soulseek transfer and put the job back in the queue (it isn't cancelled)."""
        r = None
        try:
            c = self.connect()
            r = c.execute("SELECT album_id FROM dg_queue WHERE id=?", (jid,)).fetchone()
            c.close()
        except Exception:
            pass
        if r and str(r[0]).startswith("ia:"):
            return                                       # Internet Archive downloads don't use Soulseek
        p = self.procs.get(jid)
        if p is not None:
            try:
                p.terminate()
            except Exception:
                pass

    def upscale_file(self, jid):
        """Rebuild the top end of a lossy download with Apollo and file the result as a WAV,
        "... [Apollo]". The original goes to _Kept, so nothing is lost."""
        c = self.connect()
        r = c.execute("SELECT * FROM dg_queue WHERE id=?", (jid,)).fetchone()
        log = json.loads(r["log"] or "[]")

        def setj(**kw):
            kw["updated"] = now()
            kw.setdefault("log", json.dumps(log[-60:]))
            c.execute(f"UPDATE dg_queue SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), jid))
            c.commit()
        tmp = None
        try:
            import apollo_run
            s = settings(c)
            src = r["path"]
            info = track_info(c, r["album_id"], r["video_id"])
            old = c.execute("SELECT verified FROM dg_files WHERE path=?", (src,)).fetchone()
            tmp = os.path.join(root_dir(s), ".staging", f"{jid}-apollo")
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp, exist_ok=True)
            if apollo_run.JOB_LOCK.locked():
                setj(status="verifying", error="Waiting for Apollo (another track is being upscaled)")
            setj(status="verifying", error="Upscaling with Apollo (roughly 2-3x the track's length)")
            out = apollo_run.upscale(src, os.path.join(tmp, "apollo.wav"), log=log.append)
            kept = unique(os.path.join(root_dir(s), KEEP_DIR, os.path.basename(src)))
            os.makedirs(os.path.dirname(kept), exist_ok=True)
            shutil.move(src, kept)
            c.execute("DELETE FROM dg_files WHERE path=?", (src,))
            log.append(f"original kept in {KEEP_DIR}: {os.path.basename(kept)}")
            dest = file_download(c, info, s, root_dir(s), out, None, log, old[0] if old else None)
            stem, ext = os.path.splitext(dest)
            marked = unique(stem + " [Apollo]" + ext)
            os.rename(dest, marked)
            c.execute("UPDATE dg_files SET path=?, khz=-1 WHERE path=?", (marked, dest))
            log.append("filed the upscaled file: " + os.path.basename(marked))
            setj(status="done", path=marked, progress=100, error=None)
            import rekordbox
            rekordbox.mark_dirty()
        except Exception as e:
            log.append("upscaling failed: " + str(e)[:200])
            setj(status="done", error="Upscaling failed: " + str(e)[:160])
        finally:
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            c.close()

    def folder_from_results(self, j, a, n, s, staging, log, setj, results):
        """slskd only: among the files the track's searches found, a folder named like this release
        (title words or catalogue number) - list everything in it and download it."""
        title_w = [w for w in norm(a["title"] or "").split() if len(w) >= 3 and w not in GENERIC_MIX]
        cat = re.sub(r"[^a-z0-9]", "", (a["catalog_number"] or "").lower())
        if cat in ("none", "na"):
            cat = ""
        artist_w = [w for w in norm(main_artist(clean(a["artist"] or ""))).split() if len(w) >= 3]
        folders = {}
        for r in results:
            path = r["path"].replace("\\", "/")
            folder = path.rsplit("/", 1)[0]
            fw = set(norm(folder).split())
            flat = re.sub(r"[^a-z0-9]", "", folder.lower())
            by_cat = len(cat) >= 4 and cat in flat
            by_title = title_w and all(w in fw for w in title_w) and (len(title_w) >= 2 or (artist_w and all(w in fw for w in artist_w)))
            if by_cat or by_title:
                folders.setdefault((r["user"], r["path"].rsplit("\\", 1)[0] if "\\" in r["path"] else folder), r)
        if not folders:
            return []
        conf = sockseek_conf(s)
        banned = {u.strip().lower() for u in conf.get("banned-users", "").split(",") if u.strip()}
        order = sorted(folders.items(), key=lambda kv: (0 if kv[1].get("free") else 1, kv[1].get("queue") or 0, -(kv[1].get("speed") or 0)))
        max_bytes = s["release_match_mb"] * 1_000_000
        for (user, folder), _ in order[:3]:
            if (user or "").lower() in banned:
                continue
            try:
                listing = [f for f in slskd_backend.browse_folder(user, folder) if f["ext"] in AUDIO]
            except Exception as e:
                log.append(f"couldn't open {user}'s folder: {str(e)[:80]}")
                continue
            total = sum(int(f.get("size") or 0) for f in listing)
            if not listing or len(listing) > n + 2 or total > max_bytes:
                log.append(f"{user}'s folder {folder.split(chr(92))[-1]}: {len(listing)} files, {total // 1_000_000} MB - not this release")
                continue
            log.append(f"release folder from the track's search: {user}: {folder} ({len(listing)} files)")
            shutil.rmtree(staging, ignore_errors=True)
            os.makedirs(staging, exist_ok=True)
            setj(status="downloading", user=user, file=folder, progress=0)
            h = slskd_backend.Handle()
            self.procs[j["id"]] = h
            try:
                tot = sum(int(f.get("size") or 0) for f in listing)
                got = slskd_backend.download_folder(user, listing, staging, h, max_bytes=max_bytes,
                                                    on_progress=lambda p: (note_rate(j["id"], p, tot), setj(progress=p)))
            finally:
                self.procs.pop(j["id"], None)
            if got:
                return got
        return []

    def reference(self, c, info):
        """The video (or Bandcamp track) to compare downloads with, or None if there's nothing to listen to."""
        if str(info["video_id"]).startswith("pos:"):            # no video for this track: nothing to listen to
            return None
        if not info["dead"] and not str(info["video_id"]).startswith("webv:"):   # a DJ web track has only its YouTube match
            return info["video_id"]
        try:
            alt = c.execute("SELECT alt_id FROM dg_alt_video WHERE video_id=? AND alt_id IS NOT NULL",
                            (info["video_id"],)).fetchone()
            return alt[0] if alt else None
        except Exception:
            return None

    def release_match(self, c, j, info, s, root, log, setj, check_id, force=False):
        """The track isn't on Soulseek under its Discogs name (or the file was wrong): fetch the whole release
        (singles/EPs only) and find the track by how it sounds. Files matching other tracks of this release
        that are still being looked for are filed too; everything else is deleted. True if the track was filed."""
        why = relmatch_tried(c, j["album_id"], j["video_id"])
        if why:
            log.append("release match: " + why)
            return False
        tried = [x for x in log if x.startswith("release match tried ")]
        if tried and not force:
            try:
                if now() - float(tried[-1].split()[-1]) < s["retry_hours"] * 3600:
                    return False
            except ValueError:
                pass
        a = c.execute("SELECT * FROM albums WHERE discogs_release_id=?", (j["album_id"],)).fetchone()
        n = c.execute("SELECT COUNT(*) FROM tracks WHERE album_id=?", (j["album_id"],)).fetchone()[0]
        if not a or not n or n > s["release_match_tracks"] or not check_id:
            if force:
                lim = s["release_match_tracks"]
                log.append("release match: not tried - " + ("no audio to compare with" if not check_id else
                                                            f"release has {n} tracks (limit {lim})"))
            return False
        log.append(f"release match tried {now()}")
        artist = q_clean(main_artist(clean(a["artist"]))) if not info["various"] else ""
        title = a["title"] or ""
        # a few ways the release's folder may be named on Soulseek, most likely first
        queries = [(f"artist={artist}, " if artist else "") + f"album={q_clean(title)}"]
        if "/" in title:                                       # "Much Betta Man / Swingtown": folders use one side
            queries += [(f"artist={artist}, " if artist else "") + f"album={q_clean(part)}"
                        for part in title.split("/") if part.strip()]
        if a["catalog_number"] and a["catalog_number"].lower() not in ("none", "n/a"):
            queries.append(q_clean(a["catalog_number"]))       # folders often carry the catalogue number
        if artist:
            queries.append(f"{artist} {q_clean(title)}")         # loose words, any folder layout
        staging = os.path.join(root, ".staging", f"{j['id']}-release")
        setj(status="searching", error="Looking for the whole release to find the track by its sound")
        files = []
        if JOB_RESULTS.get(j["id"]):
            # the track's own searches often turned up the release's folder under other names: open it directly
            try:
                files = self.folder_from_results(j, a, n, s, staging, log, setj, JOB_RESULTS.get(j["id"]))
            except Exception as e:
                log.append(f"release folder: {str(e)[:120]}")
                files = []
        for q in (list(dict.fromkeys(queries))[:4] if not files else []):
            shutil.rmtree(staging, ignore_errors=True)
            os.makedirs(staging, exist_ok=True)
            try:
                spec = {"query": q, "formats": ALLFMT.split(","), "pref": s["formats"] or ["flac"],
                        "min_tracks": 1, "max_tracks": n + 2}
                files, tail = self.fetch_album(j["id"], s, staging, log, setj,
                                               max_bytes=s["release_match_mb"] * 1_000_000, spec=spec)
            except Exception as e:
                log.append(f"release match: {e}")
                shutil.rmtree(staging, ignore_errors=True)
                return False
            if files:
                break
        if not files:
            log.append("release match: whole release not found")
            relmatch_note(c, j["album_id"], j["video_id"], "norelease")
            shutil.rmtree(staging, ignore_errors=True)
            return False
        import verify
        setj(status="verifying", error=f"Comparing {len(files)} files from the release by sound")

        def best_for(vid, pool):
            sc = []
            for f in pool:
                try:
                    sc.append((verify.compare(vid, f, self.cache)["score"], f))
                except Exception as e:
                    log.append(f"couldn't compare {os.path.basename(f)}: {str(e)[:80]}")
            sc.sort(reverse=True)
            if not sc:
                return None, 0, 0
            first, second = sc[0][0], (sc[1][0] if len(sc) > 1 else 0.0)
            # a clear winner: plausibly the same audio, and well ahead of every other file in the folder
            ok = first >= verify.UNSURE and first >= 3 * second and first - second >= 0.01
            return (sc[0][1] if ok else None), first, second

        pool = list(files)
        hit, first, second = best_for(check_id, pool)
        if not hit:
            log.append(f"release match: no file clearly sounds like it (best {first:.3f}, next {second:.3f})")
            relmatch_note(c, j["album_id"], j["video_id"], "nomatch")
            shutil.rmtree(staging, ignore_errors=True)
            return False
        log.append(f"matched '{os.path.basename(hit)}' by sound ({first:.3f}, next best {second:.3f})")
        pool.remove(hit)
        dest = file_download(c, info, s, root, hit, None, log, verify.verdict(first) if first >= verify.MATCH else 0)
        like_downloaded(c, info, s, log)
        setj(path=dest, progress=100, status="done", user=None, file=os.path.basename(hit), verify_score=first,
             error=None)
        # other tracks from this release you're after
        others = c.execute("""SELECT id, video_id, log FROM dg_queue WHERE album_id=? AND kind='track' AND id!=?
                              AND status IN ('notfound','queued','waiting') AND video_id NOT LIKE 'pos:%'""",
                           (j["album_id"], j["id"])).fetchall()
        for o in others:
            if not pool:
                break
            oinfo = track_info(c, j["album_id"], o["video_id"])
            if oinfo.get("position") and oinfo.get("position") == info.get("position"):
                # another upload of this same track: it's done too
                c.execute("""UPDATE dg_queue SET status='done', path=?, progress=100, error=NULL, updated=? WHERE id=?""",
                          (dest, now(), o["id"]))
                c.commit()
                continue
            if oinfo["dead"]:
                continue
            ohit, of, osec = best_for(o["video_id"], pool)
            if not ohit:
                relmatch_note(c, j["album_id"], o["video_id"], "nomatch")     # its release came: nothing sounded like it
                continue
            pool.remove(ohit)
            olog = json.loads(o["log"] or "[]") + [f"matched '{os.path.basename(ohit)}' by sound ({of:.3f}, next {osec:.3f}) "
                                                   f"from the release fetched for another of its tracks"]
            odest = file_download(c, oinfo, s, root, ohit, None, olog, verify.verdict(of) if of >= verify.MATCH else 0)
            like_downloaded(c, oinfo, s, olog)
            c.execute("""UPDATE dg_queue SET status='done', path=?, progress=100, verify_score=?, error=NULL, log=?,
                         updated=? WHERE id=?""", (odest, of, json.dumps(olog[-60:]), now(), o["id"]))
            c.commit()
            log.append(f"also filed {oinfo['title']} from the same release")
        if pool:
            log.append(f"deleted {len(pool)} other files from the release")
        shutil.rmtree(staging, ignore_errors=True)
        return True

    def place_release(self, c, j, s, root, log, setj, a, tl, info, files, tail, staging):
        if not files:
            msg = next((t for t in reversed(tail) if t and not t.startswith("{")), "not found")
            log.append(msg[:200])
            # not there as a whole release: go after its tracks one by one (each with the full search ladder)
            vids = [r[0] for r in c.execute("SELECT video_id FROM album_videos WHERE album_id=? ORDER BY order_index", (j["album_id"],))]
            if vids:
                n_q = sum(1 for v in vids if enqueue(c, j["album_id"], v, origin=j["origin"] or "grab", kind="track"))
                log.append(f"queued {n_q} of its tracks to search one by one")
                setj(status="split", not_before=0,
                     error=f"Not on Soulseek as a whole release - looking for its {len(vids)} tracks one by one instead")
                return
            retry = s["keep_looking"] and (j["attempts"] or 0) + 1 < s["max_attempts"]
            setj(status="notfound", not_before=now() + s["retry_hours"] * 3600 if retry else 0,
                 error="Release not found" + (f" - trying again in {s['retry_hours']}h" if retry else ""))
            return
        vids = {r["position"]: r["video_id"] for r in c.execute(
            "SELECT position, video_id FROM dg_video_label WHERE album_id=? AND position IS NOT NULL", (j["album_id"],))}
        extra = {r[0]: r[1] for r in c.execute("SELECT position, artist FROM dg_track_extra WHERE album_id=?", (j["album_id"],))}
        used, placed = set(), 0
        folder = None
        for fpath in sorted(files):
            fname = os.path.splitext(os.path.basename(fpath))[0]
            guess = re.sub(r"^\s*(?:[A-Da-d]{1,2}\d{0,2}|\d{1,3})\s*[-_.)\s]+\s*", "", fname).replace("_", " ")
            ya, t = names.tidy(guess, info["rel_artist"])
            m = names.match(t, [x for x in tl if x[0] not in used]) or names.match(guess, [x for x in tl if x[0] not in used])
            ext = os.path.splitext(fpath)[1].lower().lstrip(".")
            if m:
                pos, title = m[1], m[2]
                used.add(pos)
                tartist = clean(extra.get(pos) or info["rel_artist"])
                dest = unique(dest_for(info, s, ext, root, position=pos, title=title, artist=tartist))
            else:
                pos, title, tartist = None, guess, info["rel_artist"]
                dest = unique(os.path.join(os.path.dirname(dest_for(info, s, ext, root, position="", title="x")),
                                           safe(os.path.basename(fpath))))
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.move(fpath, dest)
            folder = os.path.dirname(dest)
            dest, cerr = maybe_convert(dest, s)
            if cerr:
                log.append(cerr)
            ext = os.path.splitext(dest)[1].lower().lstrip(".")
            tag(dest, info, title=title, artist=tartist, position=pos or "", s=s,
                img=artwork(c, info, near=os.path.dirname(fpath)))
            vid = vids.get(pos) if pos else None
            c.execute("""INSERT OR REPLACE INTO dg_files (album_id, video_id, position, path, format, verified)
                         VALUES (?,?,?,?,?,NULL)""", (j["album_id"], vid or f"pos:{pos or fname}", pos, dest, ext))
            placed += 1
        # artwork and other files from the folder
        for dp, _, fs in os.walk(staging):
            for f in fs:
                if folder and os.path.splitext(f)[1].lower() in (".jpg", ".jpeg", ".png"):
                    shutil.move(os.path.join(dp, f), unique(os.path.join(folder, safe(f))))
        shutil.rmtree(staging, ignore_errors=True)
        log.append(f"placed {placed} files, matched {len(used)} of {len(tl)} tracks")
        setj(status="done", path=folder, progress=100,
             error=None if len(used) >= max(1, len(tl) - 1) else f"Only matched {len(used)} of {len(tl)} tracks to the tracklist")


def artwork(c, info, near=None):
    """Discogs cover -> image in the file's folder -> fresh image links from the Discogs release."""
    img = cover_bytes(info.get("cover"))
    if not img and near:
        img = folder_image(near)
    if not img and WORKER.refresh_cover:
        try:
            for url in WORKER.refresh_cover(c, info["album_id"]) or []:
                img = cover_bytes(url)
                if img:
                    info["cover"] = url
                    break
        except Exception as e:
            ART["last_error"] = f"Discogs release {info['album_id']}: {e}"
    return img


TIDY = {"running": False, "done": 0, "total": 0, "moved": 0, "art": 0, "missing": 0, "errors": [], "finished": None}


def tidy(c, album_ids=None, move=True):
    """Re-tag, rename and add artwork to downloaded files; optionally move them into Artist/Release folders."""
    s = settings(c)
    root = root_dir(s)
    q = "SELECT * FROM dg_files"
    args = []
    if album_ids:
        q += f" WHERE album_id IN ({','.join('?' * len(album_ids))})"
        args = list(album_ids)
    rows = [dict(r) for r in c.execute(q, args)]
    TIDY.update(running=True, done=0, total=len(rows), moved=0, art=0, missing=0, converted=0, errors=[], finished=None)
    old_dirs = set()
    for r in rows:
        try:
            path = r["path"]
            if not path or not os.path.isfile(path):
                TIDY["missing"] += 1
                continue
            aid, vid, pos = r["album_id"], r["video_id"], r["position"]
            title = artist = None
            if vid and not vid.startswith("pos:"):
                info = track_info(c, aid, vid)
                pos = info["position"] or pos
            else:
                info = track_info(c, aid, None)
                entry = next((t for t in info["tracklist"] if t[0] == pos), None) if pos else None
                if entry:
                    title = entry[1]
                    ex = c.execute("SELECT artist FROM dg_track_extra WHERE album_id=? AND position=?", (aid, pos)).fetchone()
                    artist = clean(ex[0]) if ex else info["rel_artist"]
                    info.update(title=title, artist=artist, position=pos)
                    info["remixers"] = credits_for(c, aid, pos, "Remix")
            img = artwork(c, info, near=os.path.dirname(path))
            if img:
                TIDY["art"] += 1
            newp, cerr = maybe_convert(path, s)
            if cerr:
                TIDY["errors"].append(f"{os.path.basename(path)}: {cerr}")
            elif newp != path:
                c.execute("UPDATE dg_files SET path=?, format=?, lufs=NULL WHERE album_id=? AND video_id=?",
                          (newp, os.path.splitext(newp)[1].lower().lstrip("."), aid, vid))
                c.execute("UPDATE dg_queue SET path=? WHERE path=?", (newp, path))
                TIDY["converted"] = TIDY.get("converted", 0) + 1
                path = newp
            ext = os.path.splitext(path)[1].lower().lstrip(".")
            known = bool(pos) and (title or info["title"])
            if known:
                err = tag(path, info, title=title, artist=artist, position=pos, s=s, img=img)
                if err:
                    TIDY["errors"].append(f"{os.path.basename(path)}: {err}")
            if move:
                if known:
                    new = dest_for(info, s, ext, root, position=pos, title=title, artist=artist)
                else:
                    new = os.path.join(os.path.dirname(dest_for(info, s, ext, root, position="", title="x")),
                                       os.path.basename(path))
            else:
                new = os.path.join(os.path.dirname(path), file_stem(info, s, pos, title, artist) + "." + ext) if known else path
            if os.path.normpath(new) != os.path.normpath(path):
                new = unique(new)
                os.makedirs(os.path.dirname(new), exist_ok=True)
                shutil.move(path, new)
                old_dirs.add(os.path.dirname(path))
                c.execute("UPDATE dg_files SET path=? WHERE album_id=? AND video_id=?", (new, aid, vid))
                c.execute("UPDATE dg_queue SET path=? WHERE path=?", (new, path))
                TIDY["moved"] += 1
                path = new
            cov = os.path.join(os.path.dirname(path), "cover.jpg")
            if img and not os.path.exists(cov):
                open(cov, "wb").write(img)
            c.commit()
        except Exception as e:
            TIDY["errors"].append(f"{os.path.basename(r.get('path') or '')}: {e}")
        finally:
            TIDY["done"] += 1
    # remove folders left empty (only ones with nothing but images/logs left are kept for you to check)
    for d in sorted(old_dirs, key=len, reverse=True):
        try:
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
        except OSError:
            pass
    TIDY.update(running=False, finished=now())
    TIDY["errors"] = TIDY["errors"][:40]
    return dict(TIDY)


WORKER = Worker()


def test_search(c, query):
    if not soulseek.online():
        return {"problem": "Not logged in to Soulseek: " + soulseek.status()["text"]}
    try:
        res, locked = slskd_backend.search(query)
    except Exception as e:
        return {"problem": str(e)}
    return {"problem": None, "cmd": "slskd search: " + query, "exit": 0, "parsed": len(res), "locked": len(locked),
            "first": res[:5], "locked_first": locked[:5]}


# ------------------------------------------------------------------ link earlier sockseek downloads

def _key(a, t):
    return names.norm(names.clean_artist(a or "")) + "|" + names.norm(t or "")


def link_existing(c, label_fn, base=None):
    """Read sockseek's _index.csv files under its output folder and record the files they list
    as downloads of your liked tracks/releases, so Digger doesn't fetch them again.
    label_fn(album_id) makes sure the release's videos are labelled."""
    import csv
    s = settings(c)
    base = base or os.path.expanduser(sockseek_conf(s).get("output-dir") or "")
    if not base or not os.path.isdir(base):
        return {"error": f"Can't open the sockseek download folder: {base or '(not set)'}"}
    indexes = []
    for dp, dns, fs in os.walk(base):
        dns[:] = [d for d in dns if not d.startswith(".") and dp.count(os.sep) - base.count(os.sep) < 2]
        if "_index.csv" in fs:
            indexes.append(os.path.join(dp, "_index.csv"))
    liked = c.execute("""SELECT DISTINCT album_id, video_id FROM user_interactions
                         WHERE interaction_type='liked' AND video_id IS NOT NULL""").fetchall()
    for aid in {r[0] for r in liked}:
        label_fn(aid)
    by_key, by_title = {}, {}
    for aid, vid in liked:
        l = c.execute("SELECT artist, title, position FROM dg_video_label WHERE album_id=? AND video_id=?", (aid, vid)).fetchone()
        if not l:
            continue
        by_key.setdefault(_key(l[0], l[1]), (aid, vid, l[2]))
        by_title.setdefault(names.norm(l[1]), []).append((aid, vid, l[2]))
    rel_by_key, rel_rows = {}, []
    for r in c.execute("""SELECT DISTINCT a.discogs_release_id, a.artist, a.title FROM albums a
                          JOIN user_interactions u ON u.album_id=a.discogs_release_id"""):
        art = names.clean_artist(r[1])
        arts = {art, main_artist(art), "" if art.lower() in names.VARIOUS else art}
        if art.lower() in names.VARIOUS:
            arts.add("")
        titles = {r[2], re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", r[2]).strip(), r[2].split(" / ")[0].strip(),
                  re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", r[2].split(" / ")[0]).strip()}
        for a_ in arts:
            for t_ in titles:
                rel_by_key.setdefault(_key(a_, t_), r[0])
        rel_rows.append((r[0], {names.norm(x) for x in arts}, names.norm(r[2])))

    def find_release(artist, album):
        hit = rel_by_key.get(_key(artist, album))
        if hit:
            return hit
        na, nt = names.norm(names.clean_artist(artist)), names.norm(album)
        import difflib
        best, score = None, 0.0
        for aid, arts, t in rel_rows:
            if na not in arts and na:
                continue
            sc = difflib.SequenceMatcher(None, nt, t).ratio()
            if t.startswith(nt) or nt.startswith(t):
                sc = max(sc, 0.9)
            if sc > score:
                best, score = aid, sc
        return best if score >= 0.85 else None
    out = {"indexes": len(indexes), "tracks": 0, "releases": 0, "release_files": 0, "unmatched": [], "missing": 0}

    def add(aid, vid, pos, path):
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        c.execute("""INSERT OR IGNORE INTO dg_files (album_id, video_id, position, path, format, verified)
                     VALUES (?,?,?,?,?,NULL)""", (aid, vid, pos, path, ext))

    for idx in indexes:
        folder = os.path.dirname(idx)
        rows = list(csv.DictReader(open(idx, encoding="utf-8-sig")))
        # sockseek sometimes files two different releases into one folder: keep only the row the folder is named after
        by_path = {}
        for r in rows:
            if r.get("state") in ("1", "3") and r.get("filepath"):
                by_path.setdefault(r["filepath"], []).append(r)
        skip = set()
        for fp, rs in by_path.items():
            if len(rs) > 1:
                fn = names.norm(fp)
                good = [r for r in rs if names.norm(r.get("album") or r.get("title") or "") in fn]
                for r in rs:
                    if len(good) != 1 or r is not good[0]:
                        skip.add(id(r))
                        out["unmatched"].append(f"{r['artist']} - {r.get('album') or r.get('title')} (shared folder, skipped)")
        for r in rows:
            if id(r) in skip or r.get("state") not in ("1", "3") or not r.get("filepath"):
                continue
            path = os.path.normpath(os.path.join(folder, r["filepath"]))
            if not os.path.exists(path):
                out["missing"] += 1
                continue
            if r.get("tracktype") == "0":
                hit = by_key.get(_key(r["artist"], r["title"]))
                if not hit:
                    cands = by_title.get(names.norm(r["title"]), [])
                    hit = cands[0] if len(cands) == 1 else None
                if hit and os.path.splitext(path)[1].lower().lstrip(".") in AUDIO:
                    add(hit[0], hit[1], hit[2], path)
                    out["tracks"] += 1
                else:
                    out["unmatched"].append(f"{r['artist']} - {r['title']}")
            else:
                aid = find_release(r["artist"], r["album"])
                if not aid or not os.path.isdir(path):
                    out["unmatched"].append(f"{r['artist']} - {r['album']} (release)")
                    continue
                label_fn(aid)
                tl = [tuple(x) for x in c.execute("SELECT position, title, duration FROM tracks WHERE album_id=? ORDER BY id", (aid,))]
                vids = {x[0]: x[1] for x in c.execute(
                    "SELECT position, video_id FROM dg_video_label WHERE album_id=? AND position IS NOT NULL", (aid,))}
                artist = c.execute("SELECT artist FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()[0]
                used = set()
                for dp, _, fs in os.walk(path):
                    for f in sorted(fs):
                        if os.path.splitext(f)[1].lower().lstrip(".") not in AUDIO:
                            continue
                        fname = os.path.splitext(f)[0]
                        guess = names.re.sub(r"^\s*(?:[A-Da-d]{1,2}\d{0,2}|\d{1,3})\s*[-_.)\s]+\s*", "", fname).replace("_", " ")
                        _, t = names.tidy(guess, names.clean_artist(artist))
                        left = [x for x in tl if x[0] not in used]
                        m = names.match(t, left) or names.match(guess, left)
                        if not m:
                            out["release_files_unmatched"] = out.get("release_files_unmatched", 0) + 1
                            continue        # not on this release's tracklist: leave it alone
                        pos = m[1]
                        used.add(pos)
                        add(aid, vids.get(pos) or f"pos:{pos}", pos, os.path.join(dp, f))
                        out["release_files"] += 1
                out["releases"] += 1
    # jobs already queued for something we now have: mark done
    c.execute("""UPDATE dg_queue SET status='done', error='already downloaded earlier'
                 WHERE status IN ('queued','waiting','notfound','failed') AND kind='track' AND origin IS NOT 'better'
                 AND EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=dg_queue.album_id AND f.video_id=dg_queue.video_id)""")
    c.commit()
    out["unmatched"] = out["unmatched"][:50]
    return out
