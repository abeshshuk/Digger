#!/usr/bin/env python3
"""
Digger - a local record-digging player built on your Discogs Player database.

    python3 ~/Digger/digger.py            (or double-click "Open Digger.command")

Opens http://localhost:4790 in your browser. Uses only the Python standard library.

First run copies the Discogs Player database to ~/Digger/digger.db, so the old app
keeps working untouched. Options:
    --port 4790
    --db PATH          use a different database file
    --from PATH        copy from a different discogs.db on first run
    --no-browser       don't open the browser
"""
import time as _boot_time
BOOT = int(_boot_time.time() * 1000)            # changes on every start: pages use it to notice a restart
import argparse
import hmac
import html
import http.server
import json
import os
import random
import subprocess
import re
import sqlite3
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import names  # noqa: E402
import downloads  # noqa: E402
import youtube  # noqa: E402
import rekordbox  # noqa: E402
import altvideo  # noqa: E402
import imports  # noqa: E402
import djweb  # noqa: E402
import webdig  # noqa: E402
import webinfo  # noqa: E402
import updater  # noqa: E402
import remote  # noqa: E402
import bandcamp  # noqa: E402
import archive  # noqa: E402
import messages  # noqa: E402

OLD_DB = os.path.expanduser("~/Library/Application Support/com.discogs-player.app/discogs.db")
import paths  # noqa: E402
DB = paths.data("digger.db")
LEGACY_DIRS = [HERE, "~/Digger", "~/Downloads/Digger", "~/Desktop/Digger", "~/Documents/Digger",
               "~/Applications/Digger", "/Applications/Digger"]
UA = "Digger/0.1 +local"

SCHEMA = """
CREATE TABLE IF NOT EXISTS dg_release_entity (album_id TEXT, kind TEXT, ref_id INTEGER, name TEXT,
    PRIMARY KEY (album_id, kind, ref_id));
CREATE TABLE IF NOT EXISTS dg_release_meta (
    album_id TEXT PRIMARY KEY, master_id TEXT, details_at DATETIME,
    has_videos INTEGER, origin TEXT);
CREATE TABLE IF NOT EXISTS dg_track_extra (
    album_id TEXT, position TEXT, artist TEXT, PRIMARY KEY (album_id, position));
CREATE TABLE IF NOT EXISTS dg_credits (
    album_id TEXT, position TEXT, name TEXT, role TEXT);
CREATE INDEX IF NOT EXISTS idx_dg_credits_album ON dg_credits(album_id);
CREATE INDEX IF NOT EXISTS idx_dg_credits_name ON dg_credits(name);
CREATE TABLE IF NOT EXISTS dg_video_label (
    album_id TEXT, video_id TEXT, artist TEXT, title TEXT, position TEXT, seconds INTEGER,
    src TEXT, PRIMARY KEY (album_id, video_id));
CREATE TABLE IF NOT EXISTS dg_video_state (
    video_id TEXT PRIMARY KEY, dead INTEGER DEFAULT 0, dead_reason TEXT, duration REAL);
CREATE TABLE IF NOT EXISTS dg_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, ref TEXT, name TEXT,
    status TEXT, total INTEGER DEFAULT 0, done INTEGER DEFAULT 0, error TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS dg_release_sources (
    album_id TEXT, source_id INTEGER, PRIMARY KEY (album_id, source_id));
CREATE TABLE IF NOT EXISTS dg_files (
    album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT, bitrate INTEGER,
    verified INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (album_id, video_id));
CREATE TABLE IF NOT EXISTS dg_settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS dg_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sig TEXT UNIQUE, mode TEXT, filters TEXT, total INTEGER,
    uses INTEGER DEFAULT 1, used_at DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_ui_album_video ON user_interactions(album_id, video_id);
CREATE INDEX IF NOT EXISTS idx_albums_label ON albums(label);
"""


# ------------------------------------------------------------------ database

def merge_downloads(src):
    """Bring another Digger library's downloads (files, queue, the releases they belong to) into this one."""
    o = sqlite3.connect(f"file:{urllib.parse.quote(src)}?mode=ro", uri=True)
    o.row_factory = sqlite3.Row
    c = sqlite3.connect(DB)
    for t in ("dg_files", "dg_queue"):
        if not o.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
            return 0
    c.executescript(downloads.SCHEMA)
    downloads.migrate(c)
    for col in ("lufs REAL", "peak REAL", "bpm REAL", "cues TEXT", "normalised REAL"):
        try:
            c.execute(f"ALTER TABLE dg_files ADD COLUMN {col}")
        except sqlite3.Error:
            pass

    def cols(t):
        a = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
        b = {r[1] for r in o.execute(f"PRAGMA table_info({t})")}
        return [x for x in a if x in b]

    def copy(t, where, args, skip=()):
        cl = [x for x in cols(t) if x not in skip]
        if not cl:
            return 0
        n = 0
        for r in o.execute(f"SELECT {', '.join(cl)} FROM {t} WHERE {where}", args):
            n += c.execute(f"INSERT OR IGNORE INTO {t} ({', '.join(cl)}) VALUES ({', '.join('?' * len(cl))})", tuple(r)).rowcount
        return n
    added = 0
    aids = {r[0] for r in o.execute("SELECT album_id FROM dg_files UNION SELECT album_id FROM dg_queue")}
    for aid in aids:
        if not c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (aid,)).fetchone():
            if copy("albums", "discogs_release_id=?", (aid,)):
                copy("tracks", "album_id=?", (aid,), skip=("id",))
                for kind, link, key in (("styles", "album_styles", "style_id"), ("genres", "album_genres", "genre_id")):
                    for (name,) in o.execute(f"SELECT t.name FROM {link} l JOIN {kind} t ON t.id=l.{key} WHERE l.album_id=?", (aid,)):
                        c.execute(f"INSERT OR IGNORE INTO {kind} (name) VALUES (?)", (name,))
                        tid = c.execute(f"SELECT id FROM {kind} WHERE name=?", (name,)).fetchone()[0]
                        c.execute(f"INSERT OR IGNORE INTO {link} (album_id, {key}) VALUES (?,?)", (aid, tid))
        if not c.execute("SELECT 1 FROM album_videos WHERE album_id=?", (aid,)).fetchone():
            copy("youtube_videos", "id IN (SELECT video_id FROM album_videos WHERE album_id=?)", (aid,))
            copy("album_videos", "album_id=?", (aid,))
    for t in ("dg_video_label",):
        if o.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone():
            copy(t, "1", ())
    added = copy("dg_files", "1", ())
    qcols = [x for x in cols("dg_queue") if x != "id"]
    for r in o.execute(f"SELECT {', '.join(qcols)} FROM dg_queue"):
        r = dict(zip(qcols, r))
        if not c.execute("SELECT 1 FROM dg_queue WHERE album_id=? AND video_id IS ? AND kind IS ?",
                         (r["album_id"], r["video_id"], r["kind"])).fetchone():
            if r.get("status") in ("searching", "downloading", "verifying"):
                r["status"] = "queued"
            c.execute(f"INSERT INTO dg_queue ({', '.join(qcols)}) VALUES ({', '.join('?' * len(qcols))})", tuple(r.values()))
    c.commit()
    c.close()
    o.close()
    return added


def migrate_data():
    """Earlier versions kept everything inside the app folder. Move it to the Digger Library folder
    (once). The library comes from the folder this copy of Digger runs from, else the biggest one found;
    downloads recorded by any other old copies are merged in, so no download is forgotten."""
    if os.path.exists(DB):
        return
    found = []
    for d in LEGACY_DIRS:
        d = os.path.abspath(os.path.expanduser(d))
        f = os.path.join(d, "digger.db")
        if os.path.isfile(f) and d not in [x[1] for x in found]:
            found.append((1 if d == HERE else 0, os.path.getsize(f), d))
    if not found:
        return
    old = max(found)[2]
    os.makedirs(paths.DATA, exist_ok=True)
    print(f"Moving your Digger data\n  from {old}\n  to   {paths.DATA}")
    src = sqlite3.connect(os.path.join(old, "digger.db"))
    dst = sqlite3.connect(DB)
    src.backup(dst)
    src.close()
    moved = ["digger.db"]
    for name in ("sockseek.conf", "rekordbox.xml"):
        f = os.path.join(old, name)
        if os.path.isfile(f) and not os.path.exists(paths.data(name)):
            import shutil
            shutil.copy2(f, paths.data(name))
            moved.append(name)
    if os.path.exists(paths.data("sockseek.conf")):
        os.chmod(paths.data("sockseek.conf"), 0o600)
    # settings that pointed into the old folder now point into the library folder
    r = dst.execute("SELECT value FROM dg_settings WHERE key='dl'").fetchone() \
        if dst.execute("SELECT 1 FROM sqlite_master WHERE name='dg_settings'").fetchone() else None
    if r:
        st = json.loads(r[0])
        for k in ("config", "rb_path"):
            v = st.get(k) or ""
            if v and os.path.abspath(os.path.expanduser(v)).startswith(old + os.sep):
                st[k] = paths.data(os.path.basename(v))
        dst.execute("UPDATE dg_settings SET value=? WHERE key='dl'", (json.dumps(st),))
    dst.commit()
    dst.close()
    for _, _, other in found:
        if other != old:
            try:
                n = merge_downloads(os.path.join(other, "digger.db"))
                print(f"Merged {n} downloads from the copy in {other}")
                os.replace(os.path.join(other, "digger.db"), os.path.join(other, "digger.db.merged"))
            except Exception as e:
                print(f"Couldn't merge {other}: {e}")
    # leave the old copies renamed, so nothing uses them by mistake
    for name in moved:
        try:
            os.replace(os.path.join(old, name), os.path.join(old, name + ".moved"))
        except OSError:
            pass
    for ext in ("-wal", "-shm"):
        try:
            os.remove(os.path.join(old, "digger.db" + ext))
        except OSError:
            pass
    try:
        with open(os.path.join(old, "Your data has moved.txt"), "w") as f:
            f.write(f"Digger now keeps your library, likes and settings in:\n{paths.DATA}\n\n"
                    "The .moved files here are the old copies; you can delete them.\n")
    except OSError:
        pass


def first_run(src):
    """Make the database on first start: empty (with Discogs' style names), or a copy of a
    Discogs Player database when started with --from PATH (or --from discogs-player)."""
    if os.path.exists(DB):
        return
    if not src:
        print(f"First run: creating an empty library at {DB}")
        d = sqlite3.connect(DB)
        d.executescript(open(os.path.join(HERE, "schema.sql"), encoding="utf-8").read())
        d.commit(); d.close()
        return
    src = os.path.expanduser(OLD_DB if src == "discogs-player" else src)
    if not os.path.exists(src):
        sys.exit(f"Can't find the Discogs Player database at:\n  {src}")
    print(f"First run: copying your Discogs Player database\n  from {src}\n  to   {DB}")
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(DB)
    s.backup(d)
    d.close(); s.close()


def connect():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=OFF")
    return c


LABEL_VERSION = 2      # bump when names.py matching changes, so cached video labels are redone


def setup():
    c = connect()
    c.executescript(SCHEMA)
    c.executescript(altvideo.SCHEMA)
    c.executescript(altvideo.SCHEMA_FOUND)
    for col in ("dead_at REAL", "lufs REAL"):
        try:
            c.execute(f"ALTER TABLE dg_video_state ADD COLUMN {col}")
        except sqlite3.Error:
            pass
    for col in ("saved INTEGER DEFAULT 0", "name TEXT"):         # saved searches live in the history table
        try:
            c.execute(f"ALTER TABLE dg_history ADD COLUMN {col}")
        except sqlite3.Error:
            pass
    if not c.execute("SELECT 1 FROM dg_settings WHERE key='dp_sources_1'").fetchone():
        # sellers Discogs Player scraped, and its synced wantlist, become sources you can filter by
        try:
            for sid_, name in c.execute("""SELECT s.id, s.name FROM sellers s
                                           WHERE EXISTS (SELECT 1 FROM collection_items ci WHERE ci.seller_id=s.id)""").fetchall():
                cur = c.execute("INSERT INTO dg_sources (kind, ref, name, status) VALUES ('seller', ?, ?, 'done')",
                                (name, f"Seller {name} (from Discogs Player)"))
                new = cur.lastrowid
                c.execute("""INSERT OR IGNORE INTO dg_release_sources (album_id, source_id)
                             SELECT DISTINCT album_id, ? FROM collection_items WHERE seller_id=?""", (new, sid_))
                n = c.execute("SELECT COUNT(*) FROM dg_release_sources WHERE source_id=?", (new,)).fetchone()[0]
                c.execute("UPDATE dg_sources SET total=?, done=? WHERE id=?", (n, n, new))
            if c.execute("SELECT 1 FROM user_collection WHERE type='wantlist' LIMIT 1").fetchone():
                cur = c.execute("""INSERT INTO dg_sources (kind, ref, name, status) VALUES ('wantlist', ?, 'My wantlist (from Discogs Player)', 'done')""", (setting(c, "discogs_username") or "",))
                new = cur.lastrowid
                c.execute("""INSERT OR IGNORE INTO dg_release_sources (album_id, source_id)
                             SELECT DISTINCT discogs_release_id, ? FROM user_collection WHERE type='wantlist'""", (new,))
                n = c.execute("SELECT COUNT(*) FROM dg_release_sources WHERE source_id=?", (new,)).fetchone()[0]
                c.execute("UPDATE dg_sources SET total=?, done=? WHERE id=?", (n, n, new))
        except sqlite3.Error:
            pass                                    # an empty library has none of these tables' contents
        c.execute("INSERT INTO dg_settings VALUES ('dp_sources_1', '1')")
    if not c.execute("SELECT 1 FROM dg_settings WHERE key='dead_reset_1'").fetchone():
        # a burst of false "embedding blocked" skips: let every skipped video be tried again
        n = c.execute("UPDATE dg_video_state SET dead=0 WHERE dead=1 AND dead_reason='embedding blocked'").rowcount
        c.execute("DELETE FROM dg_alt_video")
        c.execute("INSERT INTO dg_settings VALUES ('dead_reset_1', '1')")
        if n:
            print(f"Gave {n} skipped videos another chance (most were skipped by mistake)")
    v = c.execute("SELECT value FROM dg_settings WHERE key='label_version'").fetchone()
    if not v or json.loads(v[0]) != LABEL_VERSION:
        c.execute("DELETE FROM dg_video_label")
        c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('label_version', ?)", (json.dumps(LABEL_VERSION),))
    c.commit()
    c.close()


def setting(c, key, default=None):
    r = c.execute("SELECT value FROM dg_settings WHERE key=?", (key,)).fetchone()
    if r:
        return json.loads(r[0])
    if key in ("discogs_token", "discogs_username"):
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if r and r[0]:
            v = r[0].strip()
            if v.startswith("["):          # Discogs Player stores tokens as a JSON list
                try:
                    v = next((t for t in json.loads(v) if t), "")
                except ValueError:
                    pass
            return v or default
    return default


def clean(s):
    return re.sub(r"\s*\(\d+\)$", "", (s or "").replace("*", "")).strip()


# ------------------------------------------------------------------ Discogs API

class Discogs:
    """Discogs allows 60 requests a minute. What you're looking at goes first: background work (filling in
    imported records, the wantlist, looking ahead) waits while you're loading something, and leaves a reserve."""
    RESERVE = 20

    def __init__(self):
        self.lock = threading.Lock()
        self.last = 0.0
        self.remaining = 60
        self.local = threading.local()
        self.fg = 0

    def background(self, on=True):
        self.local.bg = on

    def _turn(self):
        """-> True for a foreground request (count it while it waits); background ones wait their turn here."""
        if getattr(self.local, "bg", False):
            while self.fg > 0 or (self.remaining < self.RESERVE and time.time() - self.last < 60):
                time.sleep(0.5)
            return False
        self.fg += 1
        return True

    def get(self, path, params=None, token=None):
        url = path if path.startswith("http") else "https://api.discogs.com" + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(
                {k: v for k, v in params.items() if v not in (None, "")})
        headers = {"User-Agent": UA}
        if token:
            headers["Authorization"] = f"Discogs token={token}"
        fg = self._turn()
        try:
            return self._get(url, headers)
        finally:
            if fg:
                self.fg -= 1

    def _get(self, url, headers):
        for attempt in range(4):
            with self.lock:
                gap = 1.05 if self.remaining > 5 else 3.0
                wait = self.last + gap - time.time()
                if wait > 0:
                    time.sleep(wait)
                self.last = time.time()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                    self.remaining = int(r.headers.get("X-Discogs-Ratelimit-Remaining", 60))
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    time.sleep(10 * (attempt + 1))
                    continue
                if e.code == 404:
                    return None
                raise
        raise RuntimeError("Discogs rate limit: try again in a minute")

    def send(self, method, path, params=None, token=None):
        """PUT/POST/DELETE with the same pacing as get(). Returns the parsed reply (or {})."""
        url = "https://api.discogs.com" + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        headers = {"User-Agent": UA, "Authorization": f"Discogs token={token}", "Content-Length": "0"}
        fg = self._turn()
        try:
            return self._send(method, url, headers)
        finally:
            if fg:
                self.fg -= 1

    def _send(self, method, url, headers):
        for attempt in range(4):
            with self.lock:
                wait = self.last + (1.05 if self.remaining > 5 else 3.0) - time.time()
                if wait > 0:
                    time.sleep(wait)
                self.last = time.time()
            try:
                req = urllib.request.Request(url, data=b"", headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=30) as r:
                    self.remaining = int(r.headers.get("X-Discogs-Ratelimit-Remaining", 60))
                    body = r.read()
                    return json.loads(body) if body.strip() else {}
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    time.sleep(10 * (attempt + 1))
                    continue
                raise
        raise RuntimeError("Discogs rate limit: try again in a minute")


API = Discogs()


# ------------------------------------------------------------------ likes from the Discogs Player app

DP_IMPORT = {"running": False, "last": None, "added": 0, "albums": 0, "error": None}


def import_dp_likes(src=None):
    """Bring in likes made in the Discogs Player app since Digger copied its database (or since the
    last import), with the releases they belong to if Digger doesn't have them yet. Likes you removed
    in Digger aren't brought back: only likes newer than the last import count."""
    src = os.path.expanduser(src or OLD_DB)
    if not os.path.isfile(src) or DP_IMPORT["running"]:
        return dict(DP_IMPORT, error=None if os.path.isfile(src) else "Discogs Player database not found")
    DP_IMPORT.update(running=True, error=None)
    added = albums = 0
    try:
        dp = sqlite3.connect(f"file:{urllib.parse.quote(src)}?mode=ro", uri=True, timeout=30)
        dp.row_factory = sqlite3.Row
        c = connect()
        cut = setting(c, "dp_import_until")
        if not cut:
            # where the copy was made: the newest interaction both databases share (same id, same row)
            mine = {(r[0], r[1], r[2], r[3], r[4]) for r in c.execute(
                "SELECT id, album_id, interaction_type, video_id, created_at FROM user_interactions")}
            shared = [r[4] for r in dp.execute(
                "SELECT id, album_id, interaction_type, video_id, created_at FROM user_interactions")
                if (r[0], r[1], r[2], r[3], r[4]) in mine and r[4]]
            cut = max(shared) if shared else ""
        rows = dp.execute("""SELECT album_id, video_id, created_at FROM user_interactions
                             WHERE interaction_type='liked' AND created_at > ? ORDER BY created_at""", (cut,)).fetchall()
        newest = cut

        def cols(table):
            a = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            b = {r[1] for r in dp.execute(f"PRAGMA table_info({table})")}
            return [x for x in a if x in b]

        def copy(table, where, args, skip=()):
            cl = [x for x in cols(table) if x not in skip]
            if not cl:
                return 0
            n = 0
            for r in dp.execute(f"SELECT {', '.join(cl)} FROM {table} WHERE {where}", args):
                cur = c.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(cl)}) VALUES ({', '.join('?' * len(cl))})", tuple(r))
                n += cur.rowcount
            return n

        for r in rows:
            aid, vid, at = r["album_id"], r["video_id"], r["created_at"]
            newest = max(newest or "", at or "")
            if not c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (aid,)).fetchone():
                if copy("albums", "discogs_release_id=?", (aid,)):
                    albums += 1
                    copy("tracks", "album_id=?", (aid,), skip=("id",))
                    for kind, link, key in (("styles", "album_styles", "style_id"), ("genres", "album_genres", "genre_id")):
                        for (name,) in dp.execute(f"""SELECT t.name FROM {link} l JOIN {kind} t ON t.id=l.{key}
                                                      WHERE l.album_id=?""", (aid,)):
                            c.execute(f"INSERT OR IGNORE INTO {kind} (name) VALUES (?)", (name,))
                            tid = c.execute(f"SELECT id FROM {kind} WHERE name=?", (name,)).fetchone()[0]
                            c.execute(f"INSERT OR IGNORE INTO {link} (album_id, {key}) VALUES (?,?)", (aid, tid))
            if not c.execute("SELECT 1 FROM album_videos WHERE album_id=?", (aid,)).fetchone():
                copy("youtube_videos", "id IN (SELECT video_id FROM album_videos WHERE album_id=?)", (aid,))
                copy("album_videos", "album_id=?", (aid,))
            if vid and not c.execute("SELECT 1 FROM youtube_videos WHERE id=?", (vid,)).fetchone():
                copy("youtube_videos", "id=?", (vid,))
                copy("album_videos", "album_id=? AND video_id=?", (aid, vid))
            if not c.execute("""SELECT 1 FROM user_interactions WHERE album_id=? AND video_id IS ?
                                AND interaction_type='liked'""", (aid, vid)).fetchone():
                c.execute("INSERT INTO user_interactions (album_id, interaction_type, video_id, created_at) VALUES (?, 'liked', ?, ?)",
                          (aid, vid, at))
                added += 1
                downloads.on_like(c, aid, vid, True)
        c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('dp_import_until', ?)", (json.dumps(newest or cut or ""),))
        c.commit()
        c.close()
        dp.close()
        DP_IMPORT.update(last=time.strftime("%Y-%m-%d %H:%M:%S"), added=added, albums=albums)
    except Exception as e:
        traceback.print_exc()
        DP_IMPORT["error"] = str(e)
    finally:
        DP_IMPORT["running"] = False
    return dict(DP_IMPORT)


# ------------------------------------------------------------------ wantlist for tracks Soulseek doesn't have

WANT = {"added": 0, "already": 0, "last": None, "error": None, "user": None}


def discogs_user(c, token):
    u = setting(c, "dg_discogs_user")
    if not u:
        u = (API.get("/oauth/identity", token=token) or {}).get("username")
        if u:
            c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('dg_discogs_user', ?)", (json.dumps(u),))
            c.commit()
    return u


def wantlist_ids(user, token):
    ids, page = set(), 1
    while True:
        j = API.get(f"/users/{user}/wants", {"page": page, "per_page": 100}, token=token) or {}
        ids.update(str(w.get("id")) for w in j.get("wants", []))
        pages = (j.get("pagination") or {}).get("pages", 1)
        if page >= pages or page >= 50:
            return ids
        page += 1


def want_loop(connect):
    """Releases whose download ended 'not found' go on the Discogs wantlist (once each), with a note
    naming the tracks. Releases already on the wantlist are left alone, so your own notes stay."""
    API.background()
    have, have_at = None, 0
    c = connect()
    c.execute("""CREATE TABLE IF NOT EXISTS dg_wanted (album_id TEXT PRIMARY KEY, status TEXT,
                 at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
    c.commit(); c.close()
    while True:
        wait = 60
        try:
            c = connect()
            s = downloads.settings(c)
            token = setting(c, "discogs_token")
            if s.get("want_on_notfound", True) and token:
                rows = c.execute("""
                    SELECT q.album_id, GROUP_CONCAT(DISTINCT COALESCE(NULLIF(l.title, ''), y.title))
                    FROM dg_queue q
                    LEFT JOIN dg_video_label l ON l.album_id=q.album_id AND l.video_id=q.video_id
                    LEFT JOIN youtube_videos y ON y.id=q.video_id
                    WHERE q.status='notfound' AND q.album_id NOT LIKE 'bc:%' AND q.album_id NOT LIKE 'ia:%'
                      AND NOT EXISTS (SELECT 1 FROM dg_wanted w WHERE w.album_id=q.album_id)
                      AND NOT EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=q.album_id AND f.video_id IS q.video_id)
                    GROUP BY q.album_id LIMIT 25""").fetchall()
                if rows:
                    user = discogs_user(c, token)
                    WANT["user"] = user
                    if not user:
                        raise RuntimeError("couldn't read your Discogs username from the token")
                    if have is None or time.time() - have_at > 3600:
                        have, have_at = wantlist_ids(user, token), time.time()
                    for aid, titles in rows:
                        aid = str(aid)
                        if aid in have:
                            st = "already"
                            WANT["already"] += 1
                        else:
                            note = "Digger: not on Soulseek" + (f" - {titles.replace(',', ' / ')}" if titles else "")
                            API.send("PUT", f"/users/{user}/wants/{aid}", {"notes": note[:250]}, token=token)
                            have.add(aid)
                            st = "added"
                            WANT["added"] += 1
                        c.execute("INSERT OR REPLACE INTO dg_wanted (album_id, status) VALUES (?,?)", (aid, st))
                        c.commit()
                    WANT.update(last=time.strftime("%Y-%m-%d %H:%M:%S"), error=None)
                    wait = 5
            c.close()
        except urllib.error.HTTPError as e:
            WANT["error"] = f"Discogs said {e.code} {e.reason}" + (" - check your token in Settings" if e.code in (401, 403) else "")
            wait = 900
        except Exception as e:
            WANT["error"] = str(e)
            wait = 300
        time.sleep(wait)


def save_release(c, j, origin="live"):
    """Store a full /releases/{id} response in the local tables."""
    aid = str(j["id"])
    artist = "".join(clean(a.get("anv") or a["name"]) + (f" {a['join']} " if a.get("join") and a["join"] != "," else (", " if a.get("join") == "," else ""))
                     for a in j.get("artists", [])).strip() or "Unknown Artist"
    labels = j.get("labels") or [{}]
    try:                                        # Discogs ids of the artists and labels, for exact artist/label pages
        c.execute("DELETE FROM dg_release_entity WHERE album_id=?", (aid,))
        for kind, lst in (("artist", j.get("artists") or []), ("label", j.get("labels") or [])):
            for e in lst:
                if e.get("id"):
                    c.execute("INSERT OR IGNORE INTO dg_release_entity VALUES (?,?,?,?)", (aid, kind, e["id"], clean(e.get("name"))))
    except Exception:
        pass
    fmt = "; ".join(", ".join([f.get("name", "")] + (f.get("descriptions") or [])) for f in j.get("formats", []))
    img = (j.get("images") or [{}])[0].get("uri") or j.get("thumb")
    comm = j.get("community") or {}
    c.execute("""INSERT INTO albums (discogs_release_id, artist, title, label, catalog_number, format, country,
                   released_year, cover_image_url, resource_url, have_count, want_count, avg_rating, ratings_count,
                   num_for_sale, enriched_at)
                 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
                 ON CONFLICT(discogs_release_id) DO UPDATE SET artist=excluded.artist, title=excluded.title,
                   label=excluded.label, catalog_number=excluded.catalog_number, format=excluded.format,
                   country=excluded.country, released_year=excluded.released_year,
                   cover_image_url=COALESCE(excluded.cover_image_url, albums.cover_image_url),
                   have_count=excluded.have_count, want_count=excluded.want_count,
                   avg_rating=excluded.avg_rating, ratings_count=excluded.ratings_count,
                   num_for_sale=excluded.num_for_sale, enriched_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP""",
              (aid, artist, j.get("title", ""), clean(labels[0].get("name")), labels[0].get("catno"), fmt,
               j.get("country"), j.get("year") or None, img, j.get("resource_url"), comm.get("have", 0),
               comm.get("want", 0), (comm.get("rating") or {}).get("average", 0),
               (comm.get("rating") or {}).get("count", 0), j.get("num_for_sale")))
    # tracks
    tl = [t for t in j.get("tracklist", []) if t.get("type_", "track") == "track"]
    if tl:
        c.execute("DELETE FROM tracks WHERE album_id=?", (aid,))
        c.execute("DELETE FROM dg_track_extra WHERE album_id=?", (aid,))
        c.execute("DELETE FROM dg_credits WHERE album_id=?", (aid,))
        for t in tl:
            pos = t.get("position") or ""
            c.execute("INSERT INTO tracks (album_id, position, title, duration, side) VALUES (?,?,?,?,?)",
                      (aid, pos, t.get("title", ""), t.get("duration", ""), re.sub(r"\d.*", "", pos)[:2]))
            if t.get("artists"):
                ta = "".join(clean(a.get("anv") or a["name"]) + (f" {a['join']} " if a.get("join") else "")
                             for a in t["artists"]).strip()
                c.execute("INSERT OR REPLACE INTO dg_track_extra VALUES (?,?,?)", (aid, pos, ta))
            for e in t.get("extraartists", []):
                c.execute("INSERT INTO dg_credits VALUES (?,?,?,?)", (aid, pos, clean(e.get("name")), e.get("role", "")))
    for e in j.get("extraartists", []):
        c.execute("INSERT INTO dg_credits VALUES (?,?,?,?)",
                  (aid, e.get("tracks") or None, clean(e.get("name")), e.get("role", "")))
    # styles / genres
    for table, link, col, vals in (("styles", "album_styles", "style_id", j.get("styles") or []),
                                   ("genres", "album_genres", "genre_id", j.get("genres") or [])):
        for v in vals:
            c.execute(f"INSERT OR IGNORE INTO {table} (name) VALUES (?)", (v,))
            sid = c.execute(f"SELECT id FROM {table} WHERE name=?", (v,)).fetchone()[0]
            c.execute(f"INSERT OR IGNORE INTO {link} (album_id, {col}) VALUES (?,?)", (aid, sid))
    # videos
    vids = []
    for v in j.get("videos", []):
        m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", v.get("uri", ""))
        if m and m.group(1) not in vids:
            vids.append(m.group(1))
            c.execute("INSERT OR IGNORE INTO youtube_videos (id, title, url) VALUES (?,?,?)",
                      (m.group(1), v.get("title"), f"https://www.youtube.com/watch?v={m.group(1)}"))
    if vids:
        c.execute("DELETE FROM album_videos WHERE album_id=?", (aid,))
        for i, v in enumerate(vids):
            c.execute("INSERT OR IGNORE INTO album_videos (album_id, video_id, order_index) VALUES (?,?,?)", (aid, v, i))
        c.execute("DELETE FROM dg_video_label WHERE album_id=?", (aid,))
    c.execute("""INSERT INTO dg_release_meta (album_id, master_id, details_at, has_videos, origin)
                 VALUES (?,?,CURRENT_TIMESTAMP,?,?) ON CONFLICT(album_id) DO UPDATE SET
                 master_id=excluded.master_id, details_at=excluded.details_at, has_videos=excluded.has_videos""",
              (aid, str(j.get("master_id") or "") or None, 1 if vids else 0, origin))
    c.commit()
    return aid


def ensure_details(c, aid, force=False):
    """Fetch tracklist/videos from Discogs for a release we only know from search."""
    meta = c.execute("SELECT details_at FROM dg_release_meta WHERE album_id=?", (aid,)).fetchone()
    has = c.execute("SELECT 1 FROM album_videos WHERE album_id=? LIMIT 1", (aid,)).fetchone()
    known = c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
    if not force and known and (has or (meta and meta[0])):
        return
    j = API.get(f"/releases/{aid}", token=setting(c, "discogs_token"))
    if j:
        save_release(c, j)


# ------------------------------------------------------------------ queries

def styles_of(c, aids):
    out = {}
    if not aids:
        return out
    q = ",".join("?" * len(aids))
    for r in c.execute(f"""SELECT s.album_id, st.name FROM album_styles s JOIN styles st ON st.id=s.style_id
                           WHERE s.album_id IN ({q})""", aids):
        out.setdefault(r[0], []).append(r[1])
    return out


def states_of(c, aids):
    out = {a: {"liked": 0, "played": 0, "files": 0} for a in aids}
    if not aids:
        return out
    q = ",".join("?" * len(aids))
    for a, t, n in c.execute(f"""SELECT album_id, interaction_type, COUNT(DISTINCT COALESCE(video_id,''))
                                FROM user_interactions WHERE album_id IN ({q}) GROUP BY 1,2""", aids):
        if t in ("liked", "played"):
            out[a][t] = n
    for a, n in c.execute(f"SELECT album_id, COUNT(*) FROM dg_files WHERE album_id IN ({q}) GROUP BY 1", aids):
        out[a]["files"] = n
    return out


def row_out(r, styles, states):
    a = r["discogs_release_id"]
    return {"id": a, "artist": clean(r["artist"]), "title": r["title"], "label": clean(r["label"]),
            "catno": r["catalog_number"], "year": r["released_year"], "country": r["country"],
            "format": r["format"], "cover": r["cover_image_url"], "styles": styles.get(a, []),
            "nvideos": r["nvideos"] if "nvideos" in r.keys() else None, **states.get(a, {})}


def browse_where(c, p, skip=()):
    """The WHERE clause for the current filters (leaving out any named in skip)."""
    where, args = ["1=1"], []
    styles = [s for s in p.get("style", []) if s]
    if styles and "style" not in skip:
        mode = (p.get("style_mode") or ["any"])[0]
        q = ",".join("?" * len(styles))
        if mode == "all":
            where.append(f"""a.discogs_release_id IN (SELECT s.album_id FROM album_styles s JOIN styles st ON st.id=s.style_id
                             WHERE st.name IN ({q}) GROUP BY s.album_id HAVING COUNT(*)={len(styles)})""")
        else:
            where.append(f"""a.discogs_release_id IN (SELECT s.album_id FROM album_styles s JOIN styles st ON st.id=s.style_id
                             WHERE st.name IN ({q}))""")
        args += styles
    nost = [s for s in p.get("nostyle", []) if s]
    if nost and "style" not in skip:             # leave out records tagged with any of these styles
        where.append(f"""a.discogs_release_id NOT IN (SELECT s.album_id FROM album_styles s JOIN styles st ON st.id=s.style_id
                         WHERE st.name IN ({','.join('?' * len(nost))}))""")
        args += nost
    one = lambda k: (p.get(k) or [""])[0].strip()
    if one("genre") and "genre" not in skip:
        where.append("""a.discogs_release_id IN (SELECT ag.album_id FROM album_genres ag JOIN genres g ON g.id=ag.genre_id
                        WHERE g.name=?)""")
        args.append(one("genre"))
    if one("country") and "country" not in skip:
        where.append("a.country = ?"); args.append(one("country"))
    if one("year_from"):
        where.append("a.released_year >= ?"); args.append(int(one("year_from")))
    if one("year_to"):
        where.append("a.released_year <= ?"); args.append(int(one("year_to")))
    if one("label"):
        where.append("a.label LIKE ?"); args.append(f"%{one('label')}%")
    if one("artist"):
        where.append("a.artist LIKE ?"); args.append(f"%{one('artist')}%")
    if one("country"):
        where.append("a.country LIKE ?"); args.append(f"%{one('country')}%")
    if one("format"):
        where.append("a.format LIKE ?"); args.append(f"%{one('format')}%")
    if one("q"):
        for w in one("q").split():
            # each word: the release's artist, title, label or cat no., or any of its track titles
            where.append("(a.artist LIKE ? OR a.title LIKE ? OR a.label LIKE ? OR a.catalog_number LIKE ?"
                         " OR EXISTS (SELECT 1 FROM tracks t WHERE t.album_id=a.discogs_release_id AND t.title LIKE ?))")
            args += [f"%{w}%"] * 5
    excl = [x for x in p.get("exclude", []) if x]
    if excl:
        where.append(f"a.discogs_release_id NOT IN ({','.join('?' * len(excl))})")
        args += excl
    if one("source"):
        where.append("a.discogs_release_id IN (SELECT album_id FROM dg_release_sources WHERE source_id=?)")
        args.append(int(one("source")))
    if one("added_before"):
        where.append("a.created_at < ?"); args.append(one("added_before"))
    status = one("status") or "all"
    if status == "unplayed":
        where.append("a.discogs_release_id NOT IN (SELECT album_id FROM user_interactions)")
    elif status in ("liked", "played"):
        where.append("a.discogs_release_id IN (SELECT album_id FROM user_interactions WHERE interaction_type=?)")
        args.append(status)
    elif status == "downloaded":
        where.append("a.discogs_release_id IN (SELECT album_id FROM dg_files)")
    elif status == "skipped":
        # records with a video that wouldn't play and no other upload found (yet)
        where.append("""a.discogs_release_id IN (SELECT av.album_id FROM album_videos av JOIN dg_video_state vs ON vs.video_id=av.video_id
                     WHERE vs.dead=1 AND (vs.dead_at IS NULL OR vs.dead_at > strftime('%s','now') - 14*86400)
                     AND av.video_id NOT IN (SELECT video_id FROM dg_alt_video WHERE alt_id IS NOT NULL))""")
    elif status == "not_liked":
        where.append("a.discogs_release_id NOT IN (SELECT album_id FROM user_interactions WHERE interaction_type='liked')")
    elif status == "liked_not_downloaded":
        where.append("""a.discogs_release_id IN (SELECT album_id FROM user_interactions WHERE interaction_type='liked')
                        AND a.discogs_release_id NOT IN (SELECT album_id FROM dg_files)""")
    # liked tracks by where their download is: records with at least one liked track in that state
    dl = one("dl") or ""
    LIKED = "SELECT album_id, video_id FROM user_interactions WHERE interaction_type='liked' AND video_id IS NOT NULL"
    QST = {"queued": ("queued", "waiting", "searching", "downloading", "verifying"), "check": ("check", "choose"),
           "notfound": ("notfound",), "failed": ("failed",)}
    if dl == "downloaded":
        where.append(f"EXISTS (SELECT 1 FROM ({LIKED}) l JOIN dg_files f ON f.album_id=l.album_id AND f.video_id=l.video_id WHERE l.album_id=a.discogs_release_id)")
    elif dl == "not_downloaded":
        where.append(f"""EXISTS (SELECT 1 FROM ({LIKED}) l WHERE l.album_id=a.discogs_release_id
                         AND NOT EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=l.album_id AND f.video_id=l.video_id))""")
    elif dl in QST or dl == "wrong":
        # still on the Downloads list, or taken off it (cleared entries keep what happened to them)
        sts = QST.get(dl, ())
        q_part = f"""EXISTS (SELECT 1 FROM dg_queue q WHERE q.album_id=l.album_id AND q.video_id=l.video_id
                     AND q.status IN ({",".join("?" * len(sts))}))""" if sts else "0"
        where.append(f"""EXISTS (SELECT 1 FROM ({LIKED}) l WHERE l.album_id=a.discogs_release_id
                         AND NOT EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=l.album_id AND f.video_id=l.video_id)
                         AND ({q_part} OR (NOT EXISTS (SELECT 1 FROM dg_queue q2 WHERE q2.album_id=l.album_id AND q2.video_id=l.video_id
                                                           AND q2.status NOT IN ('cancelled','split'))
                                           AND EXISTS (SELECT 1 FROM dg_cleared x WHERE x.album_id=l.album_id AND x.video_id=l.video_id
                                                       AND x.status=?))))""")
        args.extend(sts)
        args.append(dl)
    elif dl == "never":
        where.append(f"""EXISTS (SELECT 1 FROM ({LIKED}) l WHERE l.album_id=a.discogs_release_id
                         AND NOT EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=l.album_id AND f.video_id=l.video_id)
                         AND NOT EXISTS (SELECT 1 FROM dg_queue q WHERE q.album_id=l.album_id AND q.video_id=l.video_id
                                         AND q.status NOT IN ('cancelled','split'))
                         AND NOT EXISTS (SELECT 1 FROM dg_cleared x WHERE x.album_id=l.album_id AND x.video_id=l.video_id))""")
    # normally only records with videos; but a source you've imported is shown in full, since its records
    # only get their videos once Digger has looked them up (and ones with none get searched on YouTube)
    if one("videos") != "any" and not one("source"):
        where.append("a.discogs_release_id IN (SELECT album_id FROM album_videos)")
    # your library: records you've done more than play - a liked track, a download (done or on its way), or
    # brought in from a source you imported (DJ web, Spotify, Bandcamp, a list). The rest stay in the background.
    if status not in ("played", "everything") and not one("source"):
        where.append("""(a.discogs_release_id IN (SELECT album_id FROM user_interactions WHERE interaction_type='liked')
                        OR a.discogs_release_id IN (SELECT album_id FROM dg_files)
                        OR a.discogs_release_id IN (SELECT album_id FROM dg_queue WHERE status NOT IN ('cancelled'))
                        OR a.discogs_release_id IN (SELECT album_id FROM dg_release_sources)
                        OR a.discogs_release_id IN (SELECT album_id FROM dg_release_meta WHERE origin IN ('djweb', 'import', 'bandcamp', 'spotify')))""")
    return where, args


def local_facets(c, p):
    """Styles and genres among the records your other filters leave, with counts, for the menus."""
    w, a = browse_where(c, p, skip=("style",))
    st = [dict(name=r[0], n=r[1]) for r in c.execute(
        f"""SELECT st.name, COUNT(*) n FROM album_styles s JOIN styles st ON st.id=s.style_id
            WHERE s.album_id IN (SELECT a.discogs_release_id FROM albums a WHERE {' AND '.join(w)})
            GROUP BY st.id ORDER BY n DESC, st.name""", a)]
    w, a = browse_where(c, p, skip=("genre",))
    gn = [dict(name=r[0], n=r[1]) for r in c.execute(
        f"""SELECT g.name, COUNT(*) n FROM album_genres ag JOIN genres g ON g.id=ag.genre_id
            WHERE ag.album_id IN (SELECT a.discogs_release_id FROM albums a WHERE {' AND '.join(w)})
            AND g.name NOT GLOB '[0-9]*' GROUP BY g.id ORDER BY g.name""", a)]
    w, a = browse_where(c, p, skip=("country",))
    co = [dict(name=r[0], n=r[1]) for r in c.execute(
        f"""SELECT a.country, COUNT(*) n FROM albums a WHERE {' AND '.join(w)} AND a.country IS NOT NULL
            AND a.country != '' GROUP BY a.country ORDER BY n DESC""", a)]
    return {"styles": st, "genres": gn, "countries": co}


def browse(c, p):
    where, args = browse_where(c, p)
    one = lambda k: (p.get(k) or [""])[0].strip()
    order = one("order") or "shuffle"
    seed = int(one("seed") or 1) % 2147483629 + 7
    K = "(CASE WHEN CAST(a.discogs_release_id AS INTEGER) > 0 THEN CAST(a.discogs_release_id AS INTEGER) ELSE a.rowid * 104729 + 7 END)"
    orders = {
        # squared hash: a plain id*seed ordering keeps neighbouring release ids together, so different
        # seeds still served much the same records first
        # Bandcamp, Archive and DJ web records have text ids (CAST gives 0): they shuffle by their row number
        "shuffle": f"((({K} * {seed}) % 2147483647) * (({K} * {seed}) % 2147483647) + {seed}) % 2147483629",
        "year": "a.released_year, a.artist", "year_desc": "a.released_year DESC, a.artist",
        "artist": "a.artist, a.released_year", "label": "a.label, a.catalog_number",
        "added": "a.created_at DESC",
        "liked_new": "lk IS NULL, lk DESC", "liked_old": "lk IS NULL, lk", "played_new": "pl IS NULL, pl DESC",
        "wanted": "a.want_count DESC", "rating": "a.avg_rating * MIN(a.ratings_count, 20) DESC",
    }
    w = " AND ".join(where)
    limit = min(int(one("limit") or 60), 200)
    offset = int(one("offset") or 0)
    total = c.execute(f"SELECT COUNT(*) FROM albums a WHERE {w}", args).fetchone()[0]
    extra = ""
    if order in ("liked_new", "liked_old"):      # when you liked (the latest like on the record)
        extra = """, (SELECT MAX(created_at) FROM user_interactions u WHERE u.album_id=a.discogs_release_id
                      AND u.interaction_type='liked') lk"""
    elif order == "played_new":
        extra = """, (SELECT MAX(created_at) FROM user_interactions u WHERE u.album_id=a.discogs_release_id
                      AND u.interaction_type='played') pl"""
    rows = c.execute(f"""SELECT a.*, (SELECT COUNT(*) FROM album_videos v WHERE v.album_id=a.discogs_release_id) nvideos{extra}
                         FROM albums a WHERE {w} ORDER BY {orders.get(order, orders['shuffle'])}
                         LIMIT ? OFFSET ?""", args + [limit, offset]).fetchall()
    aids = [r["discogs_release_id"] for r in rows]
    st, ss = styles_of(c, aids), states_of(c, aids)
    return {"total": total, "items": [row_out(r, st, ss) for r in rows]}


STYLE_COUNTS = {}   # how many Discogs releases each style search has, to search the rarest first


def live_search(c, p):
    one = lambda k: (p.get(k) or [""])[0].strip()
    styles = [s for s in p.get("style", []) if s]
    params = {"type": "release", "per_page": 50, "page": int(one("page") or 1),
              "q": one("q"), "artist": one("artist"), "label": one("label"),
              "format": (one("format") or None) if "format" in p else "Vinyl",     # "" = any format
              "style": styles[0] if styles else None, "genre": one("genre") or None,
              "country": one("country") or None,
              "sort": one("sort") or None, "sort_order": one("sort_order") or None}
    yf, yt = one("year_from"), one("year_to")
    if yf and yt and yf == yt:
        params["year"] = yf
    elif yf or yt:
        params["year"] = f"{yf or 1900}-{yt or 2030}"
    mode_any = (one("style_mode") or "any") == "any"
    # Discogs search takes one style. "any": one search per style, merged; "all": search the rarest, filter the rest
    lead = styles[0] if styles else None
    if len(styles) > 1 and not mode_any:
        base = {k: v for k, v in params.items() if k not in ("page", "style", "sort", "sort_order")}
        def count(st_):
            key = json.dumps(dict(base, style=st_), sort_keys=True)
            if key not in STYLE_COUNTS:
                j = API.get("/database/search", dict(base, style=st_, per_page=1, page=1), token=setting(c, "discogs_token"))
                STYLE_COUNTS[key] = ((j or {}).get("pagination") or {}).get("items", 0)
            return STYLE_COUNTS[key]
        lead = min(styles, key=count)
    searches = styles if (mode_any and len(styles) > 1) else [lead]
    results, total, pages = [], 0, 1
    # each Discogs page is remembered for two weeks: running the same search again starts where it is, not from scratch
    c.execute("CREATE TABLE IF NOT EXISTS dg_live_cache (key TEXT PRIMARY KEY, data TEXT, at REAL)")
    ckey = json.dumps([params, searches], sort_keys=True, default=str)
    hit = c.execute("SELECT data FROM dg_live_cache WHERE key=? AND at > ?", (ckey, time.time() - 14 * 86400)).fetchone()
    if hit:
        results, total, pages = json.loads(hit[0])
    else:
        for st_ in searches:
            j = API.get("/database/search", dict(params, style=st_), token=setting(c, "discogs_token"))
            if not j:
                continue
            pg = j.get("pagination", {})
            total += pg.get("items", 0)
            pages = max(pages, pg.get("pages", 1))
            results.append(j.get("results", []))
        if results:
            c.execute("INSERT OR REPLACE INTO dg_live_cache VALUES (?,?,?)", (ckey, json.dumps([results, total, pages]), time.time()))
            if random.random() < 0.02:
                c.execute("DELETE FROM dg_live_cache WHERE at < ?", (time.time() - 14 * 86400,))
    merged, seen_ids = [], set()
    for k in range(max((len(r) for r in results), default=0)):      # interleave so each style gets a fair share
        for r in results:
            if k < len(r) and r[k]["id"] not in seen_ids:
                seen_ids.add(r[k]["id"])
                merged.append(r[k])
    items = []
    for r in merged:
        aid = str(r["id"])
        artist, _, title = (r.get("title") or "").partition(" - ")
        if not title:
            artist, title = "", artist
        known = c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
        if not known:
            c.execute("""INSERT OR IGNORE INTO albums (discogs_release_id, artist, title, label, catalog_number, format,
                         country, released_year, cover_image_url, resource_url, have_count, want_count)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (aid, clean(artist), title, clean((r.get("label") or [""])[0]), r.get("catno"),
                       ", ".join(r.get("format") or []), r.get("country"), int(r["year"]) if str(r.get("year", "")).isdigit() else None,
                       r.get("cover_image") or r.get("thumb"), r.get("resource_url"),
                       (r.get("community") or {}).get("have", 0), (r.get("community") or {}).get("want", 0)))
            c.execute("INSERT OR IGNORE INTO dg_release_meta (album_id, origin) VALUES (?, 'live')", (aid,))
            for s in r.get("style") or []:
                c.execute("INSERT OR IGNORE INTO styles (name) VALUES (?)", (s,))
                sid = c.execute("SELECT id FROM styles WHERE name=?", (s,)).fetchone()[0]
                c.execute("INSERT OR IGNORE INTO album_styles VALUES (?,?)", (aid, sid))
        items.append(aid)
    c.commit()
    scanned = len(items)
    if styles[1:] and not mode_any:
        want = set(styles) - {lead}
        st = styles_of(c, items)
        tagged = {str(r["id"]): set(r.get("style") or []) for r in merged}
        items = [a for a in items if want <= (set(st.get(a, [])) | tagged.get(a, set()))]
    nost = {s for s in p.get("nostyle", []) if s}
    if nost:                                     # Discogs can't exclude: drop them from each page here
        st = styles_of(c, items)
        items = [a for a in items if not (nost & set(st.get(a, [])))]
    hide = one("hide")
    if hide in ("liked", "seen"):                # leave out records you've liked (or played) a track from
        ss = states_of(c, items)
        items = [a for a in items if not (ss[a]["liked"] or (hide == "seen" and ss[a]["played"]))]
    rows = {r["discogs_release_id"]: r for r in c.execute(
        f"""SELECT a.*, (SELECT COUNT(*) FROM album_videos v WHERE v.album_id=a.discogs_release_id) nvideos
            FROM albums a WHERE discogs_release_id IN ({','.join('?' * len(items))})""", items)} if items else {}
    st, ss = styles_of(c, items), states_of(c, items)
    meta = {r[0]: r[1] for r in c.execute(
        f"SELECT album_id, has_videos FROM dg_release_meta WHERE album_id IN ({','.join('?' * len(items))})", items)} if items else {}
    gone = unplayable(c, [a for a in items if a in rows])
    out = []
    for a in items:
        if a in rows:
            d = row_out(rows[a], st, ss)
            d["checked"] = meta.get(a) is not None or bool(d["nvideos"])
            if (meta.get(a) == 0 and not d["nvideos"]) or a in gone:
                d["novideos"] = True
            out.append(d)
    return {"total": total or len(out), "pages": pages, "page": params["page"], "items": out,
            "lead": lead, "scanned": scanned}


def playable_copy(path):
    """AIFF doesn't play in most browsers: keep a WAV copy to play from (in the library's cache, newest 30)."""
    import hashlib
    d = paths.data("cache", "play")
    os.makedirs(d, exist_ok=True)
    st = os.stat(path)
    out = os.path.join(d, hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()[:20] + ".wav")
    if not os.path.exists(out):
        try:
            import verify
            tmp = out + ".tmp.wav"
            subprocess.run([verify.ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", path, "-vn",
                            "-c:a", "pcm_s24le", tmp], check=True, timeout=300)
            os.replace(tmp, out)
        except Exception as e:
            print("couldn't make a playable copy:", e)
            return None
        old = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".wav")), key=os.path.getmtime)
        for f in old[:-30]:
            try:
                os.remove(f)
            except OSError:
                pass
    return out


def entity_id(c, aid, kind, name):
    """Discogs id of a release's artist or label (by name), reading the release once if Digger doesn't know it yet."""
    want = re.sub(r"\s*\(\d+\)$", "", (name or "").replace("*", "")).strip().lower()

    def look():
        rows = c.execute("SELECT ref_id, name FROM dg_release_entity WHERE album_id=? AND kind=?", (aid, kind)).fetchall()
        for r in rows:
            if (r[1] or "").strip().lower() == want:
                return r[0]
        return rows[0][0] if len(rows) == 1 else None
    if aid.startswith("bc:") or not aid.isdigit():
        return None
    got = look()
    if got is None and not c.execute("SELECT 1 FROM dg_release_entity WHERE album_id=?", (aid,)).fetchone():
        j = API.get(f"/releases/{aid}", token=setting(c, "discogs_token"))
        if j:
            save_release(c, j)
            c.commit()
            got = look()
    return got


def entity_releases(c, p):
    """An artist's or label's releases straight from Discogs (exact, not a name search), as list rows."""
    one = lambda k: (p.get(k) or [""])[0].strip()
    kind = "artist" if one("artist_id") else "label"
    ref = one("artist_id") or one("label_id")
    page = int(one("page") or 1)
    sort, order = one("sort") or "year", one("sort_order") or "asc"
    if sort not in ("year", "title", "format"):
        sort, order = "year", "asc"
    path = f"/artists/{ref}/releases" if kind == "artist" else f"/labels/{ref}/releases"
    fmt = one("format").lower() if "format" in p else ""
    yf, yt = one("year_from"), one("year_to")
    items, rels, pages = [], [], 1
    for _ in range(4):                  # skip ahead past pages where nothing matches (e.g. only appearances)
        j = API.get(path, {"page": page, "per_page": 100, "sort": sort, "sort_order": order},
                    token=setting(c, "discogs_token")) or {}
        pages = (j.get("pagination") or {}).get("pages", 1)
        rels = j.get("releases") or []
        before = len(items)
        items += _entity_rows(c, rels, kind, fmt, yf, yt)
        if len(items) > before or page >= pages:
            break
        page += 1
    c.commit()
    seen = set()
    items = [a for a in items if not (a in seen or seen.add(a))]
    total = (j.get("pagination") or {}).get("items", len(items))
    return _rows_for(c, items, total, pages, page)


def _entity_rows(c, rels, kind, fmt, yf, yt):
    import imports
    items = []
    for r in rels:
        role = r.get("role") or "Main"
        if kind == "artist" and role not in ("Main", "Remix", "Producer", "Co-producer"):
            continue                              # leave out compilation appearances
        rid = r.get("main_release") if r.get("type") == "master" else r.get("id")
        if not rid:
            continue
        y = r.get("year") or 0
        if (yf and y and y < int(yf)) or (yt and y and y > int(yt)):
            continue
        if fmt and fmt not in (r.get("format") or "").lower() and r.get("type") != "master":
            continue
        imports.save_min(c, rid, r.get("artist"), r.get("title"), r.get("label"), r.get("catno"), y or None,
                         r.get("format"), r.get("thumb"))
        items.append(str(rid))
    return items


def _rows_for(c, items, total, pages, page):
    rows = {r["discogs_release_id"]: r for r in c.execute(
        f"""SELECT a.*, (SELECT COUNT(*) FROM album_videos v WHERE v.album_id=a.discogs_release_id) nvideos
            FROM albums a WHERE discogs_release_id IN ({','.join('?' * len(items))})""", items)} if items else {}
    st, ss = styles_of(c, items), states_of(c, items)
    meta = {r[0]: r[1] for r in c.execute(
        f"SELECT album_id, has_videos FROM dg_release_meta WHERE album_id IN ({','.join('?' * len(items))})", items)} if items else {}
    gone = unplayable(c, [a for a in items if a in rows])
    out = []
    for a in items:
        if a in rows:
            d = row_out(rows[a], st, ss)
            d["checked"] = bool(d["nvideos"]) or bool(meta.get(a))
            if (meta.get(a) == 0 and not d["nvideos"]) or a in gone:
                d["novideos"] = True
            out.append(d)
    return {"total": total, "pages": pages, "page": page, "items": out}


def unplayable(c, ids):
    """Records where nothing can be found to play: every video gone, another upload already looked for and
    not found, and no file of yours. A gone video that hasn't been looked for yet doesn't count."""
    if not ids:
        return set()
    q = ",".join("?" * len(ids))
    return {r[0] for r in c.execute(f"""
        SELECT av.album_id FROM album_videos av LEFT JOIN dg_video_state s ON s.video_id=av.video_id
        WHERE av.album_id IN ({q}) GROUP BY av.album_id
        HAVING SUM(CASE WHEN s.dead=1 AND av.video_id NOT LIKE 'bc:%' AND av.video_id NOT LIKE 'webv:%'
                        AND av.video_id IN (SELECT video_id FROM dg_alt_video WHERE alt_id IS NULL AND at > datetime('now', '-3 days'))
                        AND NOT EXISTS (SELECT 1 FROM dg_files f WHERE f.album_id=av.album_id AND f.video_id=av.video_id)
                   THEN 1 ELSE 0 END) = COUNT(*)""", list(ids))}


def bandcamp_search(c, p):
    one = lambda k: (p.get(k) or [""])[0].strip()
    tags = [s for s in p.get("style", []) if s] + [g for g in p.get("genre", []) if g]
    yf, yt = int(one("year_from") or 0), int(one("year_to") or 9999)
    cursor = one("cursor") or "*"
    r = bandcamp.discover(c, tags, one("bc_sort") or "top", one("bc_format"), cursor)
    if yf or yt < 9999:          # Bandcamp can't filter by year: keep its releases from those years, reading on a few pages
        kept, pages = [], 0
        while True:
            kept += [i for i in r["items"] if i.get("year") and yf <= i["year"] <= yt]
            pages += 1
            if len(kept) >= 20 or pages >= 6 or not r.get("cursor") or r["cursor"] == cursor:
                break
            cursor = r["cursor"]
            r = bandcamp.discover(c, tags, one("bc_sort") or "top", one("bc_format"), cursor)
        r["items"] = kept
    ids = [i["id"] for i in r["items"]]
    ss = states_of(c, ids)
    for i in r["items"]:
        i.update(ss.get(i["id"], {}))
        i["checked"] = True
    return r


def archive_search(c, p):
    one = lambda k: (p.get(k) or [""])[0].strip()
    tags = [s for s in p.get("style", []) if s] + [g for g in p.get("genre", []) if g]
    r = archive.search(c, tags, one("q"), one("artist"), one("year_from"), one("year_to"), one("ia_coll"),
                       one("ia_sort") or "downloads", int(one("page") or 1), [s for s in p.get("nostyle", []) if s])
    ids = [i["id"] for i in r["items"]]
    ss = states_of(c, ids)
    hide = one("hide")
    if hide:
        r["items"] = [i for i in r["items"] if not (ss.get(i["id"], {}).get("liked") or
                                                    (hide == "seen" and ss.get(i["id"], {}).get("played")))]
    for i in r["items"]:
        i.update(ss.get(i["id"], {}))
        i["checked"] = True
    return r


_BC_FINDING = set()


def bc_prefind(aid, n=6):
    """Find YouTube uploads for the first few tracks of a Bandcamp record, in the background, so play starts at once."""
    if aid in _BC_FINDING:
        return
    _BC_FINDING.add(aid)

    def go():
        c = connect()
        try:
            vids = [r[0] for r in c.execute("""SELECT av.video_id FROM album_videos av WHERE av.album_id=? AND (av.video_id LIKE 'bc:%' OR av.video_id LIKE 'webv:%')
                                              AND av.video_id NOT IN (SELECT video_id FROM dg_alt_video) ORDER BY av.order_index""", (aid,))]
            for vid in vids[:n]:
                try:
                    altvideo.find(c, aid, vid)
                except Exception as e:
                    print(f"Bandcamp → YouTube: {vid}: {e}")
        finally:
            c.close()
            _BC_FINDING.discard(aid)
    threading.Thread(target=go, daemon=True).start()


def release(c, aid, fetch=True):
    if fetch:
        try:
            if aid.startswith("bc:"):
                bandcamp.refresh(c, aid)
            elif aid.startswith("ia:"):
                archive.refresh(c, aid)
            elif aid.startswith("web:"):
                pass                                 # a DJ web record: nothing to fetch, it plays from YouTube
            else:
                ensure_details(c, aid)
        except Exception as e:
            err = str(e)
        else:
            err = None
    else:
        err = None
    a = c.execute("SELECT * FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
    if not a:
        return {"error": err or "not found"}
    tl = [tuple(r) for r in c.execute("SELECT position, title, duration FROM tracks WHERE album_id=? ORDER BY id", (aid,))]
    extra = {r[0]: r[1] for r in c.execute("SELECT position, artist FROM dg_track_extra WHERE album_id=?", (aid,))}
    labels = {r["video_id"]: dict(r) for r in c.execute("SELECT * FROM dg_video_label WHERE album_id=?", (aid,))}
    vids = c.execute("""SELECT v.id, v.title, av.order_index,
                               CASE WHEN s.dead=1 AND (s.dead_at IS NULL OR s.dead_at > strftime('%s','now') - 14*86400)
                                    THEN 1 ELSE 0 END AS dead, s.dead_reason FROM album_videos av
                        JOIN youtube_videos v ON v.id=av.video_id LEFT JOIN dg_video_state s ON s.video_id=v.id
                        WHERE av.album_id=? ORDER BY av.order_index""", (aid,)).fetchall()
    liked = {r[0] for r in c.execute("SELECT video_id FROM user_interactions WHERE album_id=? AND interaction_type='liked'", (aid,))}
    played = {r[0] for r in c.execute("SELECT video_id FROM user_interactions WHERE album_id=? AND interaction_type='played'", (aid,))}
    files = {r["video_id"]: dict(r) for r in c.execute("SELECT * FROM dg_files WHERE album_id=?", (aid,))}
    alts = altvideo.known(c, aid)
    searched = altvideo.searched(c, aid)
    found_by_search = {r[0] for r in c.execute("SELECT video_id FROM dg_found_video WHERE album_id=?", (aid,))}
    videos_searched = bool(c.execute("SELECT 1 FROM dg_video_search WHERE album_id=?", (aid,)).fetchone())
    videos = []
    for v in vids:
        lab = labels.get(v["id"])
        if not lab:
            lab = names.label_video(v["title"], a["artist"], tl)
            if lab.get("position") and extra.get(lab["position"]):
                lab["artist"] = extra[lab["position"]]
            c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)",
                      (aid, v["id"], lab["artist"], lab["title"], lab.get("position"), lab.get("seconds"), lab["src"]))
        f = files.get(v["id"])
        videos.append({"id": v["id"], "yt_title": v["title"], "artist": clean(lab["artist"]) or clean(a["artist"]),
                       "title": lab["title"], "position": lab.get("position"), "seconds": lab.get("seconds"),
                       "whole": downloads.whole_release_video(c, aid, v["id"]),
                       "dead": 0 if v["id"] in alts else (v["dead"] or 0), "liked": v["id"] in liked, "played": v["id"] in played,
                       "alt": alts[v["id"]][0] if v["id"] in alts else None,
                       "alt_searched": v["id"] in searched, "found": v["id"] in found_by_search,
                       "alt_title": alts[v["id"]][1] if v["id"] in alts else None,
                       "file": f and {"path": f["path"], "format": f["format"], "verified": f["verified"],
                                     "lufs": f.get("lufs"), "peak": f.get("peak")}})
    c.commit()
    st = [r[0] for r in c.execute("""SELECT st.name FROM album_styles s JOIN styles st ON st.id=s.style_id
                                    WHERE s.album_id=?""", (aid,))]
    gn = [r[0] for r in c.execute("""SELECT g.name FROM album_genres s JOIN genres g ON g.id=s.genre_id
                                    WHERE s.album_id=?""", (aid,))]
    jobs = downloads.job_states(c, aid)
    for v in videos:
        v["job"] = jobs.get(v["id"])
    credits = [dict(r) for r in c.execute("SELECT position, name, role FROM dg_credits WHERE album_id=?", (aid,))]
    srcs = [dict(r) for r in c.execute("""SELECT s.id, s.kind, s.name FROM dg_release_sources rs JOIN dg_sources s
                                          ON s.id=rs.source_id WHERE rs.album_id=?""", (aid,))]
    if aid.startswith("ia:"):
        tags, ia_url = archive.info_of(c, aid)
        for v in videos:
            if v["id"].startswith("ia:"):
                v["stream"] = f"/api/iastream/{v['id'][3:]}"
        return {"id": aid, "artist": clean(a["artist"]), "title": a["title"], "label": clean(a["label"]),
                "catno": None, "year": a["released_year"], "country": None, "format": a["format"],
                "cover": a["cover_image_url"], "styles": tags, "genres": [], "have": None, "want": None, "rating": None,
                "tracks": [], "videos": videos, "videos_searched": True, "credits": [], "sources": srcs, "error": err,
                "release_job": jobs.get("_release"), "archive": ia_url, "discogs": None}
    if aid.startswith("bc:"):
        tags, bc_url = bandcamp.tags_of(c, aid)
        # Bandcamp turns Digger's stream requests away (a bot check), so its tracks play from YouTube:
        # the record lists Bandcamp's tracks, and each is matched to an upload (looked for ahead, in the background)
        for v in videos:
            if v["id"].startswith("bc:") and not v["alt"]:
                v["dead"], v["bc_yt"] = 1, True
        if any(v.get("bc_yt") and not v["alt_searched"] for v in videos):
            bc_prefind(aid)
        return {"id": aid, "artist": clean(a["artist"]), "title": a["title"], "label": clean(a["label"]),
                "catno": None, "year": a["released_year"], "country": a["country"], "format": a["format"],
                "cover": a["cover_image_url"], "styles": tags, "genres": [], "have": None, "want": None, "rating": None,
                "tracks": [], "videos": videos, "videos_searched": True, "credits": [], "sources": srcs, "error": err,
                "release_job": jobs.get("_release"), "bandcamp": bc_url, "discogs": None}
    web = None
    if aid.startswith("web:"):                       # a DJ web record: its one track is matched on YouTube when played
        for v in videos:
            if not v["alt"]:
                v["dead"], v["bc_yt"] = 1, True
        if any(v.get("bc_yt") and not v["alt_searched"] for v in videos):
            bc_prefind(aid, 1)
        web = webinfo.info(c, aid)                   # its details, from Discogs, Bandcamp, Deezer, Apple Music or MusicBrainz
        if web is None and fetch:
            webinfo.start(sys.modules[__name__], aid)
        if web:
            st = st + [x for x in web.get("styles") or [] if x not in st]
            a = c.execute("SELECT * FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
    out_web = None if not aid.startswith("web:") else (
        {"looking": True} if web is None else {"src": web.get("src"), "url": web.get("url"), "release": web.get("release")} if web else {"none": True})
    return {"id": aid, "found_on": out_web, "artist": clean(a["artist"]), "title": a["title"], "label": clean(a["label"]),
            "catno": a["catalog_number"], "year": a["released_year"], "country": a["country"],
            "format": a["format"], "cover": a["cover_image_url"], "styles": st, "genres": gn,
            "have": a["have_count"], "want": a["want_count"], "rating": a["avg_rating"],
            "tracks": [{"position": t[0], "title": t[1], "duration": t[2], "artist": extra.get(t[0])} for t in tl],
            "videos": videos, "videos_searched": videos_searched, "credits": credits, "sources": srcs, "error": err, "release_job": jobs.get("_release"),
            "discogs": (web.get("url") if web and web.get("src") == "Discogs" else None) if aid.startswith("web:") else f"https://www.discogs.com/release/{aid}"}


def similar(c, aid, limit=30, unplayed=False, offset=0):
    a = c.execute("SELECT * FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
    if not a:
        return []
    bc_first = []
    if str(aid).startswith("bc:a") and offset == 0:  # Bandcamp: what its buyers also bought leads the list
        try:
            bc_first = bandcamp.also_bought(c, aid)
        except Exception as e:
            print("Bandcamp also-bought:", e)
    st = [r[0] for r in c.execute("""SELECT s.style_id FROM album_styles s JOIN
             (SELECT style_id, COUNT(*) n FROM album_styles GROUP BY style_id) f ON f.style_id=s.style_id
             WHERE s.album_id=? ORDER BY f.n""", (aid,))]
    extra_names = []
    if str(aid).startswith("web:"):              # a DJ web record: its styles come from where it was found (Bandcamp, Discogs...)
        w = webinfo.info(c, aid) or {}
        extra_names = [x for x in (w.get("styles") or []) + (w.get("genres") or []) if x]
        if extra_names and not st:
            st = [r[0] for r in c.execute(f"""SELECT s.id FROM styles s JOIN (SELECT style_id, COUNT(*) n FROM album_styles GROUP BY style_id) f
                     ON f.style_id=s.id WHERE s.name IN ({','.join('?' * len(extra_names))}) ORDER BY f.n""", extra_names)]
    gn = [r[0] for r in c.execute("SELECT genre_id FROM album_genres WHERE album_id=?", (aid,))]
    if not gn and extra_names:
        gn = [r[0] for r in c.execute(f"SELECT id FROM genres WHERE name IN ({','.join('?' * len(extra_names))})", extra_names)]
    people = [r[0] for r in c.execute("""SELECT DISTINCT name FROM dg_credits WHERE album_id=? AND
             (role LIKE '%Remix%' OR role LIKE '%Producer%' OR role LIKE '%Vocal%' OR role LIKE '%Written%')""", (aid,))]
    cand = set()
    q = lambda sql, args: cand.update(r[0] for r in c.execute(sql, args))
    if a["label"]:
        q("SELECT discogs_release_id FROM albums WHERE label=? LIMIT 400", (a["label"],))
    q("SELECT discogs_release_id FROM albums WHERE artist=? LIMIT 200", (a["artist"],))
    if people:
        q(f"SELECT DISTINCT album_id FROM dg_credits WHERE name IN ({','.join('?' * len(people))}) LIMIT 400", people)
    if len(st) >= 2:
        q("""SELECT x.album_id FROM album_styles x JOIN album_styles y ON y.album_id=x.album_id
             JOIN albums b ON b.discogs_release_id=x.album_id
             WHERE x.style_id=? AND y.style_id=? AND ABS(COALESCE(b.released_year,0)-?)<=3 LIMIT 600""",
          (st[0], st[1], a["released_year"] or 0))
    elif st:
        q("""SELECT x.album_id FROM album_styles x JOIN albums b ON b.discogs_release_id=x.album_id
             WHERE x.style_id=? AND ABS(COALESCE(b.released_year,0)-?)<=2 LIMIT 600""", (st[0], a["released_year"] or 0))
    if st:                                       # a wider ring for scrolling on: any of its styles, any year
        q(f"SELECT DISTINCT album_id FROM album_styles WHERE style_id IN ({','.join('?' * len(st))}) LIMIT 3000", st)
    if gn and len(cand) < 1500:                  # rarer styles: its genre (Electronic, Funk...) from around its time
        q(f"""SELECT g.album_id FROM album_genres g JOIN albums b ON b.discogs_release_id=g.album_id
              WHERE g.genre_id IN ({','.join('?' * len(gn))}) AND ABS(COALESCE(b.released_year,0)-?)<=4 LIMIT 2000""",
          gn + [a["released_year"] or 0])
    if len(cand) < 300 and str(aid).startswith("web:"):   # a DJ web record with nothing known about it: the rest of its run
        q("""SELECT r2.album_id FROM dg_release_sources r1 JOIN dg_release_sources r2 ON r2.source_id=r1.source_id
             WHERE r1.album_id=? LIMIT 1500""", (aid,))
    if len(cand) < 300 and a["released_year"]:   # nothing to go on: records from the same few years
        q("SELECT discogs_release_id FROM albums WHERE ABS(COALESCE(released_year,0)-?)<=2 LIMIT 1500", (a["released_year"],))
    cand.discard(aid)
    if not cand:
        return bc_rows(c, bc_first)
    cl = list(cand)
    rows = c.execute(f"""SELECT a.*, (SELECT COUNT(*) FROM album_videos v WHERE v.album_id=a.discogs_release_id) nvideos
                         FROM albums a WHERE discogs_release_id IN ({','.join('?' * len(cl))})""", cl).fetchall()
    sty = styles_of(c, cl)
    mine = set(r[0] for r in c.execute("""SELECT st.name FROM album_styles s JOIN styles st ON st.id=s.style_id
                                         WHERE s.album_id=?""", (aid,))) | set(extra_names)
    cred = {}
    if people:
        for r in c.execute(f"SELECT DISTINCT album_id, name FROM dg_credits WHERE name IN ({','.join('?' * len(people))})", people):
            cred.setdefault(r[0], set()).add(r[1])
    scored = []
    rnd = random.Random(aid)                     # the same order every time, so pages follow on
    for r in rows:
        b = r["discogs_release_id"]
        if not r["nvideos"]:
            continue
        theirs = set(sty.get(b, []))
        s = 2 * (r["label"] == a["label"] and bool(a["label"])) + 2 * (r["artist"] == a["artist"])
        s += 2.5 * len(cred.get(b, ()))
        s += 5 * (len(mine & theirs) / len(mine | theirs) if mine | theirs else 0)
        if a["released_year"] and r["released_year"]:
            s += max(-1, 2 - 0.5 * abs(a["released_year"] - r["released_year"]))
        s += rnd.random() * 0.3
        scored.append((s, r))
    scored.sort(key=lambda x: -x[0])
    want = offset + limit
    ids = [r["discogs_release_id"] for _, r in scored[:want * 3 if not unplayed else len(scored)]]
    states = {}
    for i in range(0, len(ids), 500):
        states.update(states_of(c, ids[i:i + 500]))
    out = []
    for s, r in scored:
        if r["discogs_release_id"] not in states:
            break
        d = row_out(r, sty, states)
        if unplayed and (d["played"] or d["liked"]):
            continue
        d["score"] = round(s, 1)
        out.append(d)
        if len(out) >= want:
            break
    if bc_first:
        first = bc_rows(c, bc_first)
        seen = {x["id"] for x in first}
        out = first + [x for x in out if x["id"] not in seen]
    out = out[offset:]
    return out


def bc_rows(c, ids):
    """Bandcamp also-bought records as list rows, in the order Bandcamp gave them."""
    if not ids:
        return []
    rows = {r["discogs_release_id"]: r for r in c.execute(f"""SELECT a.*, (SELECT COUNT(*) FROM album_videos v
                WHERE v.album_id=a.discogs_release_id) nvideos FROM albums a WHERE discogs_release_id IN ({','.join('?' * len(ids))})""", ids)}
    sty, st = styles_of(c, ids), states_of(c, ids)
    out = []
    for i in ids:
        if i in rows:
            d = row_out(rows[i], sty, st)
            d["also_bought"] = True
            out.append(d)
    return out


# ------------------------------------------------------------------ what the owners of a record also have

OWNERS = {}
OWNERS_IMP = ["chrome"]


def owners_of(aid):
    """Usernames Discogs lists under "members have this" on the release's stats page (up to ~20)."""
    req = urllib.request.Request(f"https://www.discogs.com/release/stats/{aid}", headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-GB,en;q=0.9"})
    try:
        html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429, 503):
            raise
        # Discogs' website turns away plain Python requests; curl_cffi makes the request the way Chrome
        # does (same TLS handshake), which it lets through
        downloads.ensure("curl_cffi", "curl_cffi")
        from curl_cffi import requests as creq
        html, last = None, None
        # Discogs' bot shield lets some browser fingerprints through and not others, and that changes:
        # try several (the one that worked last time first)
        for imp in [OWNERS_IMP[0]] + [x for x in ("chrome", "safari", "chrome131", "safari18_0", "safari17_0",
                                                   "chrome124", "firefox133", "edge101", "chrome116") if x != OWNERS_IMP[0]]:
            try:
                r = creq.get(f"https://www.discogs.com/release/stats/{aid}", impersonate=imp, timeout=25,
                             headers={"Accept-Language": "en-GB,en;q=0.9"})
            except Exception as e:          # this curl_cffi doesn't know that browser
                last = str(e)[:60]
                continue
            if r.status_code == 200 and "have this" in r.text:
                html, OWNERS_IMP[0] = r.text, imp
                break
            last = f"Discogs said {r.status_code}"
        if html is None:
            raise RuntimeError(last or "Discogs turned the request away")
    i = html.find("have this")
    j = html.find("want this", i + 1)
    part = html[i:j if j > i else None] if i >= 0 else html
    names = []
    for u in re.findall(r'href="/user/([^"/?#]+)"', part):
        u = urllib.parse.unquote(u)
        if u not in names:
            names.append(u)
    return names


def save_basic(c, bi):
    """Store a release from a collection listing (Discogs' 'basic_information') if we don't have it."""
    aid = str(bi["id"])
    if c.execute("SELECT 1 FROM albums WHERE discogs_release_id=?", (aid,)).fetchone():
        return aid
    artist = " ".join(clean(x.get("anv") or x.get("name") or "") + (f" {x['join']}" if x.get("join") and x["join"] != "," else ("," if x.get("join") == "," else ""))
                      for x in bi.get("artists") or []).strip() or "Unknown Artist"
    lab = (bi.get("labels") or [{}])[0]
    fmt = "; ".join(", ".join([f.get("name", "")] + (f.get("descriptions") or [])) for f in bi.get("formats") or [])
    c.execute("""INSERT OR IGNORE INTO albums (discogs_release_id, artist, title, label, catalog_number, format,
                 released_year, cover_image_url, resource_url) VALUES (?,?,?,?,?,?,?,?,?)""",
              (aid, artist, bi.get("title") or "", clean(lab.get("name") or ""), lab.get("catno"), fmt,
               bi.get("year") or None, bi.get("cover_image") or bi.get("thumb"), bi.get("resource_url")))
    c.execute("INSERT OR IGNORE INTO dg_release_meta (album_id, origin) VALUES (?, 'owners')", (aid,))
    for kind, link, key, vals in (("styles", "album_styles", "style_id", bi.get("styles") or []),
                                  ("genres", "album_genres", "genre_id", bi.get("genres") or [])):
        for v in vals:
            c.execute(f"INSERT OR IGNORE INTO {kind} (name) VALUES (?)", (v,))
            tid = c.execute(f"SELECT id FROM {kind} WHERE name=?", (v,)).fetchone()[0]
            c.execute(f"INSERT OR IGNORE INTO {link} (album_id, {key}) VALUES (?,?)", (aid, tid))
    return aid


def owners_list(c, aid, max_owners=8, limit=150):
    """Records from the collections of people who own this one. Records several of them own come first
    (a good sign they're related), then the rest shuffled."""
    if aid in OWNERS:
        ids, info = OWNERS[aid]
    else:
        try:
            names = owners_of(aid)
        except Exception as e:
            return {"error": f"couldn't read who owns this on Discogs ({e})"}
        if not names:
            return {"error": "Discogs doesn't list anyone who owns this record (or the page couldn't be read)"}
        token = setting(c, "discogs_token")
        random.shuffle(names)
        count, used, private = {}, [], 0
        for u in names:
            if len(used) >= max_owners:
                break
            try:
                j = API.get(f"/users/{urllib.parse.quote(u)}/collection/folders/0/releases",
                            {"per_page": 100, "sort": "added", "sort_order": "desc"}, token=token)
            except Exception:
                j = None
            if not j or not j.get("releases"):
                private += 1
                continue
            used.append(u)
            for r in j["releases"]:
                bi = r.get("basic_information") or {}
                if not bi.get("id") or str(bi["id"]) == str(aid):
                    continue
                rid = save_basic(c, bi)
                count[rid] = count.get(rid, 0) + 1
        c.commit()
        ranked = sorted(count, key=lambda k: (-count[k], random.random()))[:limit]
        ids, info = ranked, {"owners": used, "of": len(names), "private": private, "shared": count}
        OWNERS[aid] = (ids, info)
    if not ids:
        return {"error": "the owners Digger could see keep their collections private"}
    rows = {r["discogs_release_id"]: r for r in c.execute(
        f"""SELECT a.*, (SELECT COUNT(*) FROM album_videos v WHERE v.album_id=a.discogs_release_id) nvideos
            FROM albums a WHERE discogs_release_id IN ({','.join('?' * len(ids))})""", ids)}
    sty, states = styles_of(c, ids), states_of(c, ids)
    items = []
    for k in ids:
        if k in rows:
            d = row_out(rows[k], sty, states)
            d["owners"] = info["shared"].get(k, 1)
            items.append(d)
    return {"items": items, "owners": info["owners"], "of": info["of"]}


def skipped_counts(c):
    live = "vs.dead=1 AND (vs.dead_at IS NULL OR vs.dead_at > strftime('%s','now') - 14*86400)"
    try:
        skipped = c.execute(f"""SELECT COUNT(*) FROM dg_video_state vs WHERE {live}
                               AND vs.video_id NOT IN (SELECT video_id FROM dg_alt_video WHERE alt_id IS NOT NULL)""").fetchone()[0]
        replaced = c.execute("SELECT COUNT(*) FROM dg_alt_video WHERE alt_id IS NOT NULL").fetchone()[0]
        skipped_recs = c.execute(f"""SELECT COUNT(DISTINCT av.album_id) FROM album_videos av JOIN dg_video_state vs
                                    ON vs.video_id=av.video_id WHERE {live} AND av.video_id NOT IN
                                    (SELECT video_id FROM dg_alt_video WHERE alt_id IS NOT NULL)""").fetchone()[0]
    except sqlite3.Error:
        skipped = replaced = skipped_recs = 0
    return {"skipped": skipped, "replaced": replaced, "skipped_records": skipped_recs}


def facets(c):
    st = [dict(name=r[0], n=r[1]) for r in c.execute(
        """SELECT st.name, COUNT(s.album_id) n FROM styles st LEFT JOIN album_styles s ON st.id=s.style_id
           GROUP BY st.id ORDER BY n DESC, st.name""")]
    gn = [dict(name=r[0], n=r[1]) for r in c.execute(
        """SELECT g.name, COUNT(DISTINCT av.album_id) n FROM genres g
           LEFT JOIN album_genres ag ON g.id=ag.genre_id LEFT JOIN album_videos av ON av.album_id=ag.album_id
           WHERE g.name NOT GLOB '[0-9]*' GROUP BY g.id ORDER BY g.name""")]
    yr = c.execute("SELECT MIN(released_year), MAX(released_year) FROM albums WHERE released_year>1900").fetchone()
    src = [dict(r) for r in c.execute("SELECT id, kind, name, status, total, done FROM dg_sources ORDER BY id DESC")]
    tot = c.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
    likes = c.execute("SELECT COUNT(*) FROM (SELECT DISTINCT album_id, video_id FROM user_interactions WHERE interaction_type='liked')").fetchone()[0]
    sc = skipped_counts(c)
    skipped, replaced, skipped_recs = sc["skipped"], sc["replaced"], sc["skipped_records"]
    return {"styles": st, "genres": gn, "years": list(yr), "sources": src, "albums": tot, "likes": likes,
            "skipped": skipped, "replaced": replaced, "skipped_records": skipped_recs,
            "token": bool(setting(c, "discogs_token")), "user": setting(c, "discogs_username")}


def interact(c, body):
    aid, vid, kind = str(body["album_id"]), body.get("video_id"), body["type"]
    if kind == "liked":
        if body.get("on", True):
            if not c.execute("SELECT 1 FROM user_interactions WHERE album_id=? AND video_id IS ? AND interaction_type='liked'",
                             (aid, vid)).fetchone():
                c.execute("INSERT INTO user_interactions (album_id, interaction_type, video_id) VALUES (?, 'liked', ?)", (aid, vid))
        else:
            c.execute("DELETE FROM user_interactions WHERE album_id=? AND video_id IS ? AND interaction_type='liked'", (aid, vid))
        try:
            downloads.on_like(c, aid, vid, bool(body.get("on", True)))
        except Exception:
            pass
    elif kind == "played":
        c.execute("INSERT INTO user_interactions (album_id, interaction_type, video_id) VALUES (?, 'played', ?)", (aid, vid))
    elif kind == "undead":
        c.execute("UPDATE dg_video_state SET dead=0 WHERE video_id=?", (vid,))
        c.execute("DELETE FROM dg_alt_video WHERE video_id=? AND alt_id IS NULL", (vid,))
    elif kind == "dead":
        c.execute("""INSERT INTO dg_video_state (video_id, dead, dead_reason, dead_at) VALUES (?,1,?,strftime('%s','now'))
                     ON CONFLICT(video_id) DO UPDATE SET dead=1, dead_reason=excluded.dead_reason,
                     dead_at=excluded.dead_at""", (vid, body.get("reason")))
    c.commit()
    return {"ok": True}


def likes_list(c, p):
    rows = c.execute("""SELECT ui.album_id, ui.video_id, MAX(ui.created_at) at FROM user_interactions ui
                        WHERE ui.interaction_type='liked' GROUP BY 1,2 ORDER BY at DESC LIMIT 2000""").fetchall()
    aids = list({r[0] for r in rows})
    al = {r["discogs_release_id"]: r for r in c.execute(
        f"SELECT * FROM albums WHERE discogs_release_id IN ({','.join('?' * len(aids))})", aids)} if aids else {}
    lab = {(r[0], r[1]): r for r in c.execute("SELECT album_id, video_id, artist, title FROM dg_video_label")}
    yt = {r[0]: r[1] for r in c.execute(
        f"SELECT id, title FROM youtube_videos WHERE id IN ({','.join('?' * len(rows))})", [r[1] for r in rows])} if rows else {}
    files = {(r[0], r[1]) for r in c.execute("SELECT album_id, video_id FROM dg_files")}
    out = []
    for r in rows:
        a = al.get(r[0])
        if not a:
            continue
        l = lab.get((r[0], r[1]))
        out.append({"album_id": r[0], "video_id": r[1], "at": r[2], "artist": clean(l[2] if l else a["artist"]),
                    "title": l[3] if l else (yt.get(r[1]) or ""), "release": a["title"], "label": clean(a["label"]),
                    "year": a["released_year"], "cover": a["cover_image_url"], "file": (r[0], r[1]) in files})
    return out


def setup_status(c):
    st = downloads.settings(c)
    conf = downloads.sockseek_conf(st)
    return {"discogs": bool(setting(c, "discogs_token")), "discogs_user": setting(c, "discogs_username"),
            "soulseek": bool(conf.get("username")), "soulseek_user": conf.get("username"),
            "sockseek_found": True, "root": downloads.root_dir(st),
            "albums": c.execute("SELECT COUNT(*) FROM albums").fetchone()[0]}


def setup_save(c, body):
    """First-run setup: Discogs token, Soulseek login (written to Digger's own sockseek.conf), download folder."""
    out = {}
    tok = (body.get("discogs_token") or "").strip()
    if tok:
        try:
            me = API.get("/oauth/identity", token=tok)
            c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('discogs_token', ?)", (json.dumps(tok),))
            c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('discogs_username', ?)", (json.dumps(me.get("username")),))
            out["discogs_user"] = me.get("username")
        except Exception as e:
            out["discogs_error"] = "Discogs didn't accept that token" if "401" in str(e) else str(e)[:200]
    folder = os.path.expanduser((body.get("download_dir") or "").strip())
    user, pw = (body.get("slsk_user") or "").strip(), (body.get("slsk_pass") or "").strip()
    if user and pw:
        st = downloads.settings(c)
        os.makedirs(paths.DATA, exist_ok=True)
        conf = paths.data("sockseek.conf")
        lines = [f"username = {user}", f"password = {pw}",
                 f"output-dir = {folder or os.path.expanduser('~/Music/Digger')}"]
        with open(conf, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(conf, 0o600)
        downloads.save_settings(c, {"config": conf})
        out["soulseek_user"] = user
    if folder:
        os.makedirs(folder, exist_ok=True)
        downloads.save_settings(c, {"root": folder})
    c.commit()
    out.update(setup_status(c))
    return out



def grab_youtube(c, body):
    """Queue a download for a YouTube video that isn't on a Discogs release (from a pasted playlist or channel).
    It gets its own one-track record "yt:<video id>", named from the video title (or the uploader)."""
    vid = str(body.get("video_id") or "")
    if not re.fullmatch(r"[\w-]{11}", vid):
        return {"error": "bad video id"}
    title = (body.get("title") or "").strip()
    chan = re.sub(r"\s*-\s*Topic$", "", (body.get("channel") or "").strip())
    lab = names.label_video(title, "Various", [])
    artist, track = (lab.get("artist") or "").strip(), (lab.get("title") or title).strip()
    if not artist:                     # "Song Name" on "Artist - Topic" or the artist's own channel
        artist = chan
    secs = int(body["seconds"]) if str(body.get("seconds") or "").isdigit() else None
    aid = "yt:" + vid
    c.execute("""INSERT INTO albums (discogs_release_id, artist, title, label, format, cover_image_url)
                 VALUES (?,?,?,?,?,?) ON CONFLICT(discogs_release_id) DO UPDATE SET artist=excluded.artist, title=excluded.title""",
              (aid, artist or "Unknown", track or vid, "", "YouTube", f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"))
    c.execute("DELETE FROM tracks WHERE album_id=?", (aid,))
    c.execute("INSERT INTO tracks (album_id, position, title, duration) VALUES (?,?,?,?)",
              (aid, "1", track or vid, f"{secs // 60}:{secs % 60:02d}" if secs else None))
    c.execute("INSERT OR IGNORE INTO youtube_videos (id, title, url) VALUES (?,?,?)",
              (vid, title, f"https://www.youtube.com/watch?v={vid}"))
    c.execute("INSERT OR IGNORE INTO album_videos (album_id, video_id, order_index) VALUES (?,?,0)", (aid, vid))
    c.execute("INSERT OR REPLACE INTO dg_video_label VALUES (?,?,?,?,?,?,?)", (aid, vid, artist, track, "1", secs, "youtube"))
    c.execute("""INSERT INTO dg_release_meta (album_id, details_at, has_videos, origin) VALUES (?, CURRENT_TIMESTAMP, 1, 'youtube')
                 ON CONFLICT(album_id) DO NOTHING""", (aid,))
    c.commit()
    jid = downloads.enqueue(c, aid, vid, origin="grab", kind="track")
    return {"ok": True, "job": jid, "already": jid is None, "artist": artist, "title": track}


def grab_batch(c, body):
    """Queue downloads for everything in the current view: liked tracks only, or every track."""
    p = {k: (v if isinstance(v, list) else [str(v)]) for k, v in (body.get("filter") or {}).items()}
    p["limit"], p["offset"] = ["200"], ["0"]
    scope = body.get("scope", "liked")
    n, off = 0, 0
    while True:
        p["offset"] = [str(off)]
        items = browse(c, p)["items"]
        if not items:
            break
        for it in items:
            aid = it["id"]
            if scope == "liked":
                for (vid,) in c.execute("""SELECT DISTINCT video_id FROM user_interactions WHERE album_id=?
                                           AND interaction_type='liked' AND video_id IS NOT NULL""", (aid,)).fetchall():
                    release(c, aid, fetch=False)
                    if downloads.enqueue(c, aid, vid, origin="batch", kind="track"):
                        n += 1
            else:
                if downloads.enqueue(c, aid, None, origin="batch", kind="release"):
                    n += 1
        off += len(items)
        if off >= int(body.get("max", 2000)):
            break
    return {"queued": n}


# ------------------------------------------------------------------ HTTP

# ------------------------------------------------------------------ phone access

SHUTDOWN = None         # set in main()
PLAYER = {"id": None}   # the Digger page (window/tab) that last started playing: only one plays at a time: stops downloads and the server (used by the menu bar app's Quit)
ACCESS_KEY = None        # set in main(); phones must present it once (from the link/QR), then a cookie remembers it


def key_ok(k):
    return bool(ACCESS_KEY and k) and hmac.compare_digest(str(k).encode(), ACCESS_KEY.encode())


def access_key(c):
    import secrets
    r = c.execute("SELECT value FROM dg_settings WHERE key='access_key'").fetchone()
    if r:
        return json.loads(r[0])
    k = secrets.token_urlsafe(18)
    c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('access_key', ?)", (json.dumps(k),))
    c.commit()
    return k


def phone_urls(port):
    """Addresses the phone can use: Tailscale (works anywhere) first, then home Wi-Fi."""
    import socket
    out = []
    ts = None
    for exe in ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale"):
        if os.path.exists(exe):
            try:
                r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=8)
                me = json.loads(r.stdout).get("Self") or {}
                name = (me.get("DNSName") or "").rstrip(".")
                ips = [ip for ip in me.get("TailscaleIPs") or [] if "." in ip]
                ts = {"name": name, "ip": ips[0] if ips else None, "online": me.get("Online")}
            except Exception:
                pass
            break
    if ts and ts.get("name"):
        out.append({"kind": "tailscale", "label": "Anywhere (Tailscale)", "url": f"http://{ts['name']}:{port}"})
    if ts and ts.get("ip"):
        out.append({"kind": "tailscale-ip", "label": "Anywhere (Tailscale, by address)", "url": f"http://{ts['ip']}:{port}"})
    # 100.x addresses mean Tailscale even if its command-line tool wasn't found
    try:
        r = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5)
        ips = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", r.stdout)
    except Exception:
        ips = []
    for ip in ips:
        if ip.startswith("100.") and not any(ip in o["url"] for o in out):
            out.append({"kind": "tailscale-ip", "label": "Anywhere (Tailscale, by address)", "url": f"http://{ip}:{port}"})
    host = socket.gethostname()
    if host:
        host = host if host.endswith(".local") else host.split(".")[0] + ".local"
        out.append({"kind": "lan", "label": "Home Wi-Fi", "url": f"http://{host}:{port}"})
    for ip in ips:
        if ip.startswith(("192.168.", "10.", "172.")):
            out.append({"kind": "lan-ip", "label": "Home Wi-Fi, by address", "url": f"http://{ip}:{port}"})
    return {"urls": out, "tailscale": bool(ts) or any(o["kind"].startswith("tailscale") for o in out)}


# what a request with a wrong shape raises (missing field, list where a dict was expected, a word where a number
# was expected): answered 400 with a one-line log, not a 500 with a traceback
BAD_INPUT = (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError, sqlite3.InterfaceError, sqlite3.ProgrammingError)


class BadRequest(Exception):
    pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60                                  # a client that stops sending (or never sends the body it promised) is dropped

    def allowed(self, parsed):
        """Requests from this Mac are always fine; others need the access key (link once, then cookie).
        Never from another website: a page open in a browser could otherwise drive Digger (change what's
        shared, send messages) without you knowing."""
        if self.is_local():
            # from this Mac no key is asked, so the request must come from Digger's own page (or no page at all,
            # like the menu bar app). Elsewhere the key cookie does that job: it's never sent by another site.
            if self.headers.get("Sec-Fetch-Site") == "cross-site" or not self.same_origin():
                self.send(403, {"error": "not from Digger"})
                return False
            return True
        if ACCESS_KEY and key_ok(self.headers.get("X-Digger-Key")):     # a laptop whose Dock app opens this Mac's Digger
            return True
        cookies = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            cookies[k] = v
        if ACCESS_KEY and key_ok(cookies.get("dgkey")):
            return True
        q = urllib.parse.parse_qs(parsed.query)
        if ACCESS_KEY and key_ok(q.get("key", [""])[0]):
            # remember this phone, and drop the key from the address bar
            self.send_response(302)
            self.send_header("Set-Cookie", f"dgkey={ACCESS_KEY}; Max-Age=31536000; Path=/; SameSite=Lax; HttpOnly")
            self.send_header("Location", parsed.path or "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        msg = (b"<html><body style='font-family:-apple-system;background:#111;color:#eee;padding:40px'>"
               b"<h2>Digger</h2><p>Open Digger on your Mac, go to Settings, and scan the phone QR code "
               b"(or open the link it shows) to connect this device.</p></body></html>")
        self.send(401, msg, "text/html; charset=utf-8")
        return False

    def same_origin(self):
        """A request that says where it comes from (browsers do for POSTs) must come from this same address."""
        o = self.headers.get("Origin")
        if not o or o == "null":
            return o is None
        return urllib.parse.urlparse(o).netloc.lower() == (self.headers.get("Host") or "").lower()

    def is_local(self):
        """This Mac itself, opened as localhost. Requests through the Cloudflare tunnel also arrive from
        127.0.0.1, but carry forwarding headers: those count as outside visitors (key needed, no shutdown etc.).
        A page on another website that points its own name at this Mac ("DNS rebinding") arrives with that
        name in Host: that's not local either."""
        if self.client_address[0] not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return False
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("localhost", "127.0.0.1", "::1", ""):
            return False
        return not any(self.headers.get(h) for h in ("Cf-Connecting-Ip", "Cf-Ray", "X-Forwarded-For", "Cdn-Loop"))

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        self._sent = True
        data = body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode()
        zipped = len(data) > 16384 and ctype.startswith(("application/json", "text/")) \
            and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if zipped:                                 # the Downloads list is megabytes: a phone or laptop away gets a tenth of it
            import gzip
            data = gzip.compress(data, 5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if zipped:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def static(self, rel):
        path = os.path.normpath(os.path.join(HERE, "static", rel))
        if not path.startswith(os.path.join(HERE, "static") + os.sep) or not os.path.isfile(path):
            return self.send(404, {"error": "not found"})
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".mp3": "audio/mpeg",
                 ".wav": "audio/wav", ".png": "image/png", ".webmanifest": "application/manifest+json",
                 ".json": "application/json"}.get(os.path.splitext(path)[1], "application/octet-stream")
        self.send(200, open(path, "rb").read(), ctype)

    def media(self, aid, vid):
        c = connect()
        if aid == "q" and vid.isdigit():            # a download (or one held for checking), by its queue id
            r = c.execute("SELECT path FROM dg_queue WHERE id=?", (int(vid),)).fetchone()
        else:
            r = c.execute("SELECT path FROM dg_files WHERE album_id=? AND video_id=?", (aid, vid)).fetchone()
        c.close()
        if not r or not r[0] or not os.path.isfile(r[0]):
            return self.send(404, {"error": "no file"})
        path = r[0]
        if os.path.splitext(path)[1].lower() in (".aif", ".aiff"):
            path = playable_copy(path) or path
        size = os.path.getsize(path)
        ctype = {".flac": "audio/flac", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".aiff": "audio/aiff",
                 ".aif": "audio/aiff", ".m4a": "audio/mp4", ".ogg": "audio/ogg"}.get(os.path.splitext(path)[1].lower(), "audio/mpeg")
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and (m := re.match(r"bytes=(\d*)-(\d*)", rng)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = size - int(m.group(2))
        end = min(end, size - 1)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 16, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return                         # the player skipped ahead or stopped: normal
                left -= len(chunk)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        parts = [x for x in u.path.split("/") if x]
        if not self.allowed(u):
            return
        try:
            if not parts:                         # phones get the phone version; ?desktop=1 for the full one
                ua = self.headers.get("User-Agent") or ""
                phone = re.search(r"iPhone|iPod|Android.+Mobile|Mobile Safari", ua) and "desktop" not in p
                return self.static("phone/phone.html" if phone or "phone" in p else "index.html")
            if parts[0] == "oauth" and len(parts) > 1 and parts[1] == "youtube":
                c = connect()
                try:
                    if p.get("error"):
                        raise RuntimeError(p["error"][0])
                    youtube.finish_auth(c, p["code"][0], self.server.server_address[1])
                    msg = "<h2>YouTube connected</h2><p>New likes in Digger will now be liked on YouTube too. You can close this tab.</p>"
                except Exception as e:
                    msg = f"<h2>Couldn't connect YouTube</h2><p>{html.escape(str(e)[:300])}</p>"
                finally:
                    c.close()
                return self.send(200, ("<html><body style='font-family:-apple-system;background:#111;color:#eee;padding:40px'>"
                                       + msg + "</body></html>").encode(), "text/html; charset=utf-8")
            if parts[0] == "manifest.webmanifest":
                # a Home Screen icon has its own cookies, separate from the browser it was added from: start it at
                # the key link, so it lets itself in (only served to a device that's already in)
                m = json.load(open(os.path.join(HERE, "static", "manifest.webmanifest"), encoding="utf-8"))
                if ACCESS_KEY and not self.is_local():
                    m["start_url"] = "/?key=" + ACCESS_KEY
                return self.send(200, json.dumps(m).encode(), "application/manifest+json")
            if parts[0] == "static":
                return self.static("/".join(parts[1:]))
            if parts[0] == "media" and len(parts) == 3:
                return self.media(parts[1], parts[2])
            if parts[0] != "api":
                return self.send(404, {"error": "not found"})
            if len(parts) == 3 and parts[1] == "iastream" and re.fullmatch(r"[0-9a-f]{12}", parts[2]):
                c = connect()
                try:
                    return archive.proxy(self, c, "ia:" + parts[2])
                finally:
                    c.close()
            if len(parts) == 3 and parts[1] == "bcstream" and parts[2].isdigit():
                c = connect()
                try:
                    return bandcamp.proxy(self, c, parts[2])
                finally:
                    c.close()
            c = connect()
            try:
                ep = parts[1] if len(parts) > 1 else ""
                for name, cond, fn in GET_ROUTES:
                    if ep == name and (cond is None or cond(self, parts)):
                        self._sent = False
                        out = getattr(self, fn)(c, p, parts, u, ep)
                        if self._sent:
                            return
                        break
                else:
                    return self.send(404, {"error": "unknown endpoint"})
            finally:
                c.close()
            self.send(200, out)
        except (BrokenPipeError, ConnectionResetError):
            pass                                   # the browser went away mid-reply: nothing to do
        except BadRequest as e:
            self._reply_bad(str(e))
        except BAD_INPUT as e:
            print(f"Bad request {self.command} {self.path[:120]}: {type(e).__name__}: {str(e)[:200]}")
            self._reply_bad(f"bad request ({type(e).__name__}: {str(e)[:200]})")
        except Exception as e:
            import traceback
            traceback.print_exc()
            try:
                self.send(500, {"error": str(e)})
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _reply_bad(self, msg):
        try:
            self.send(400, {"error": msg})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        parts = [x for x in u.path.split("/") if x]
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 50_000_000:
            self.close_connection = True
            return self._reply_bad("bad Content-Length")
        if not self.allowed(u):
            return
        try:
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, UnicodeDecodeError) as e:
                raise BadRequest(f"the body isn't JSON: {e}")
            if not isinstance(body, dict):
                raise BadRequest("the body must be a JSON object")
            c = connect()
            try:
                ep = parts[1] if len(parts) > 1 else ""
                for name, cond, fn in POST_ROUTES:
                    if ep == name and (cond is None or cond(self, parts)):
                        self._sent = False
                        out = getattr(self, fn)(c, body, parts, u, ep)
                        if self._sent:
                            return
                        break
                else:
                    return self.send(404, {"error": "unknown endpoint"})
            finally:
                c.close()
            self.send(200, out)
        except (BrokenPipeError, ConnectionResetError):
            pass                                   # the browser went away mid-reply: nothing to do
        except BadRequest as e:
            self._reply_bad(str(e))
        except BAD_INPUT as e:
            print(f"Bad request {self.command} {self.path[:120]}: {type(e).__name__}: {str(e)[:200]}")
            self._reply_bad(f"bad request ({type(e).__name__}: {str(e)[:200]})")
        except Exception as e:
            import traceback
            traceback.print_exc()
            try:
                self.send(500, {"error": str(e)})
            except (BrokenPipeError, ConnectionResetError):
                pass


    # ------------------------------------------------------------------ endpoints (see GET_ROUTES / POST_ROUTES)

    def get_facets(self, c, p, parts, u, ep):
        out = facets(c)
        return out

    def get_browse(self, c, p, parts, u, ep):
        out = browse(c, p)
        return out

    def get_live(self, c, p, parts, u, ep):
        out = entity_releases(c, p) if (p.get("artist_id") or p.get("label_id")) else live_search(c, p)
        return out

    def get_entity(self, c, p, parts, u, ep):
        one = lambda k: (p.get(k) or [""])[0]
        out = {"id": entity_id(c, one("release"), one("kind"), one("name"))}
        return out

    def get_bandcamp(self, c, p, parts, u, ep):
        out = bandcamp_search(c, p)
        return out

    def get_archive(self, c, p, parts, u, ep):
        out = archive_search(c, p)
        return out

    def get_yt_loudness(self, c, p, parts, u, ep):
        # how loud a YouTube video is, so the player can level it like your own files
        vid = (p.get("id") or [""])[0]
        if not re.fullmatch(r"[\w-]{6,20}|bc:\d+|ia:[0-9a-f]{12}", vid):
            out = {"error": "bad id"}
        else:
            r = c.execute("SELECT lufs FROM dg_video_state WHERE video_id=?", (vid,)).fetchone()
            if r and r[0] is not None:
                out = {"lufs": r[0]}
            else:
                import verify
                try:
                    if vid.startswith("bc:"):        # a Bandcamp track: measure its stream
                        verify.SOURCES[vid] = bandcamp.stream_url(c, vid[3:])
                    elif vid.startswith("ia:"):      # an Internet Archive file
                        verify.SOURCES[vid] = archive.stream_url(c, vid)
                    x, _ = verify.youtube_audio(vid, downloads.WORKER.cache or paths.data("cache", "yt"))
                    lu = round(verify.clip_lufs(x), 1)
                    c.execute("""INSERT INTO dg_video_state (video_id, lufs) VALUES (?,?)
                                 ON CONFLICT(video_id) DO UPDATE SET lufs=excluded.lufs""", (vid, lu))
                    c.commit()
                    out = {"lufs": lu}
                except Exception as e:
                    out = {"error": str(e)[:120]}
        return out

    def get_yt_check(self, c, p, parts, u, ep):
        ids = [x for x in ((p.get("ids") or [""])[0]).split(",") if re.fullmatch(r"[\w-]{6,20}", x)][:12]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(6) as ex:
            out = dict(zip(ids, ex.map(altvideo.yt_status, ids)))
        return out

    def get_bc_tags(self, c, p, parts, u, ep):
        out = bandcamp.related_tags([s for s in p.get("style", []) if s])
        return out

    def get_release(self, c, p, parts, u, ep):
        out = release(c, parts[2], fetch=(p.get("fetch", ["1"])[0] != "0"))
        return out

    def get_owners(self, c, p, parts, u, ep):
        out = owners_list(c, parts[2])
        return out

    def get_similar(self, c, p, parts, u, ep):
        out = similar(c, parts[2], unplayed=p.get("unplayed", ["0"])[0] == "1",
                      limit=min(100, int(p.get("limit", ["30"])[0])), offset=int(p.get("offset", ["0"])[0]))
        return out

    def get_likes(self, c, p, parts, u, ep):
        out = likes_list(c, p)
        return out

    def get_settings(self, c, p, parts, u, ep):
        out = {r[0]: json.loads(r[1]) for r in c.execute("SELECT key, value FROM dg_settings")}
        return out

    def get_queue(self, c, p, parts, u, ep):
        sig = "/".join(str(x) for x in c.execute(
            """SELECT COUNT(*), MAX(updated), TOTAL(progress), TOTAL(id * length(status)), TOTAL(length(log))
               FROM dg_queue""").fetchone()) + f"/{downloads.WORKER.paused}/{downloads.soulseek.status()['text']}" \
            + f"/{messages.unread_total(c)}/{len(messages.all_asks())}/{len(downloads.asked(c))}"
        if (p.get("sig") or [""])[0] == sig:
            out = {"same": True, "sig": sig}
        else:
            out = downloads.queue_list(c)
            out["sig"] = sig
            out["msg_unread"] = messages.unread_total(c)
            out["msg_asks"] = {u: v[-1]["word"] for u, v in messages.all_asks().items()}
            out["asked"] = downloads.asked(c)
        out["player"] = PLAYER["id"]
        return out

    def get_messages(self, c, p, parts, u, ep):  # Soulseek private messages (and what you tried to get from each)
        who = (p.get("user") or [""])[0]
        out = messages.thread(c, who) if who else messages.conversations(c)
        return out

    def get_status_lite(self, c, p, parts, u, ep):  # for the menu bar app: cheap to ask every few seconds
        counts = {r[0]: r[1] for r in c.execute("SELECT status, COUNT(*) FROM dg_queue GROUP BY 1")}
        out = {"ok": True, "counts": counts, "paused": downloads.WORKER.paused, "pid": os.getpid(), "boot": BOOT}
        return out

    def get_tunnel(self, c, p, parts, u, ep):
        import tunnel
        info = tunnel.status()
        if info.get("url"):
            info["link"] = info["url"] + "/?key=" + (ACCESS_KEY or "")
        out = info
        return out

    def get_phone(self, c, p, parts, u, ep):
        info = phone_urls(self.server.server_address[1])
        for o in info["urls"]:
            o["url"] += f"/?key={ACCESS_KEY}"
        out = info
        return out

    def get_apollo(self, c, p, parts, u, ep):
        import apollo_run
        out = apollo_run.status()
        return out

    def get_history(self, c, p, parts, u, ep):
        out = [dict(r, filters=json.loads(r["filters"])) for r in c.execute(
            """SELECT id, mode, filters, total, uses, used_at, saved, name FROM dg_history
               WHERE saved=1 OR id IN (SELECT id FROM dg_history ORDER BY used_at DESC LIMIT 100)
               ORDER BY saved DESC, CASE WHEN saved=1 THEN LOWER(COALESCE(name, '')) END, used_at DESC""")]
        return out

    def get_yt(self, c, p, parts, u, ep):
        out = youtube.status(c)
        out["link"] = youtube.auth_link(c, self.server.server_address[1])
        out["redirect"] = youtube.redirect_uri(self.server.server_address[1])
        return out

    def get_setup(self, c, p, parts, u, ep):
        out = setup_status(c)
        return out

    def get_tidy_status(self, c, p, parts, u, ep):
        out = downloads.TIDY
        return out

    def get_share_folders(self, c, p, parts, u, ep):
        st = downloads.settings(c)
        return {"folders": downloads.soulseek.folders(st, downloads.root_dir(st)), "status": downloads.soulseek.status()}

    def get_dlsettings(self, c, p, parts, u, ep):
        st = downloads.settings(c)
        import official
        out = {"settings": st, "presets": downloads.PRESETS, "root": downloads.root_dir(st), "shops_failing": dict(official.LAST),
               "config_found": os.path.isfile(downloads.conf_path(st)), "config_path": downloads.conf_path(st),
               "soulseek": downloads.soulseek.status(),
               "app": {"open": downloads.app_open(), "scan": downloads.APP.get("scan"),
                       "dirs": downloads.app_download_dirs(st, c)},
               "slskd": {"installed": bool(downloads.slskd_backend.exe()),
                         "version": downloads.soulseek.version()}}
        return out

    def get_dp_import(self, c, p, parts, u, ep):
        out = dict(DP_IMPORT, found=os.path.isfile(OLD_DB))
        return out

    def get_normalise_status(self, c, p, parts, u, ep):
        out = dict(downloads.NORM)
        return out

    def get_local_facets(self, c, p, parts, u, ep):
        out = local_facets(c, p)
        return out

    def get_sources(self, c, p, parts, u, ep):
        out = [dict(r, running=r["id"] in imports.RUNNING) for r in c.execute(
            "SELECT id, kind, ref, name, status, total, done, error, created_at FROM dg_sources ORDER BY id DESC")]
        return out

    def get_skipped_count(self, c, p, parts, u, ep):
        out = skipped_counts(c)
        return out

    def get_artwork(self, c, p, parts, u, ep):
        out = dict(downloads.ART)
        return out

    def get_wantlist(self, c, p, parts, u, ep):
        n = c.execute("SELECT COUNT(*), SUM(status='added') FROM dg_wanted").fetchone() \
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='dg_wanted'").fetchone() else (0, 0)
        out = dict(WANT, total=n[0], added_total=n[1] or 0, token=bool(setting(c, "discogs_token")))
        return out

    def get_rekordbox(self, c, p, parts, u, ep):
        st = downloads.settings(c)
        n = c.execute("SELECT COUNT(*), SUM(cues IS NOT NULL) FROM dg_files").fetchone()
        out = dict(rekordbox.STATE, path=rekordbox.xml_path(st), files=n[0], analysed=n[1] or 0)
        return out

    def post_delete_jobs(self, c, body, parts, u, ep):
        return downloads.delete_jobs(c, body.get("ids") or [])

    def post_acoustid(self, c, body, parts, u, ep):
        act = body.get("action")
        if act == "ok":                              # you've listened: the name's fine, take the flag off
            downloads._quality_table(c)
            c.execute(downloads.AC_SCHEMA)
            c.execute("UPDATE dg_acoustid SET ok=1 WHERE path=?", (str(body.get("path") or ""),))
            c.commit()
            return {"ok": True}
        if act == "rename_sure":                     # take AcoustID's name wherever it's sure and the sound agrees
            return downloads.ac_rename_sure(c)
        if act == "rename":                          # this one file
            new = downloads.ac_rename(c, str(body.get("path") or ""))
            return {"ok": True, "path": new} if new else {"error": "AcoustID isn't sure of another name for that file"}
        if act == "scan":
            if not (downloads.settings(c).get("acoustid_key") or "").strip():
                return {"error": "Add your AcoustID key first: Settings → Finding tracks"}
            root = str(body.get("root") or "") or downloads.root_dir(downloads.settings(c))
            return downloads.quality_scan(connect, root, only_ac=True)
        if act == "test":                            # the key works and fpcalc is there
            import acoustid_check
            key = str(body.get("key") or downloads.settings(c).get("acoustid_key") or "").strip()
            if not key:
                return {"error": "No key yet"}
            try:
                acoustid_check.fpcalc()
            except Exception as e:
                return {"error": f"Couldn't get fpcalc (Chromaprint): {e}"}
            data = urllib.parse.urlencode({"client": key, "duration": 30, "fingerprint": "AQAAAA", "format": "json"}).encode()
            try:
                j = json.loads(urllib.request.urlopen(urllib.request.Request(acoustid_check.API, data=data), timeout=15).read())
            except urllib.error.HTTPError as e:
                j = json.loads(e.read() or b"{}")
            msg = ((j.get("error") or {}).get("message") or "").lower()
            if "api key" in msg or "client" in msg:
                return {"error": "AcoustID doesn't know that key"}
            return {"ok": True}
        return {"error": "unknown action"}

    def get_friends(self, c, p, parts, u, ep):
        return {"friends": downloads.slskd_backend.friends()}

    def post_friends(self, c, body, parts, u, ep):
        return {"friends": downloads.slskd_backend.set_friend(body.get("user"), bool(body.get("on", True)))}

    def get_remote_cmds(self, c, p, parts, u, ep):
        after = int((p.get("after") or ["-1"])[0])
        return remote.wait((p.get("id") or [""])[0], after, self.is_local())

    def get_remote_now(self, c, p, parts, u, ep):
        return remote.now(PLAYER["id"])

    def post_remote_now(self, c, body, parts, u, ep):
        remote.set_now(body.get("id"), body.get("state"))
        return {"ok": True}

    def post_remote_cmd(self, c, body, parts, u, ep):
        try:
            return remote.send(body, PLAYER["id"])
        except ValueError as e:
            return {"error": str(e)}

    def post_claim(self, c, body, parts, u, ep):
        PLAYER["id"] = str(body.get("id") or "")[:40] or None
        out = {"ok": True}
        return out

    def post_apollo(self, c, body, parts, u, ep):
        import apollo_run
        out = apollo_run.start(body.get("path"))
        return out

    def post_use_main_mac(self, c, body, parts, u, ep):
        """On another Mac: its Dock app opens this main Mac's Digger instead of its own (quit and reopen to switch).
        The link is the main Mac's, from its Settings → Devices, key included."""
        import urllib.parse
        link = (body.get("link") or "").strip()
        if "://" not in link:
            link = "http://" + link
        p_ = urllib.parse.urlparse(link)
        key = (urllib.parse.parse_qs(p_.query).get("key") or [""])[0]
        if not key or not p_.hostname:
            return {"error": "That link has no access key: copy the whole link from the main Mac's Settings → Devices"}
        url = f"{p_.scheme}://{p_.hostname}:{p_.port or 4790}"
        pf = os.path.expanduser("~/Library/Application Support/Digger/prefs.json")
        try:
            prefs = json.load(open(pf))
        except Exception:
            prefs = {}
        prefs["main_mac"] = {"url": url, "key": key}
        os.makedirs(os.path.dirname(pf), exist_ok=True)
        with open(pf, "w") as f:
            json.dump(prefs, f)
        return {"ok": True, "url": url}

    def post_messages_read_all(self, c, body, parts, u, ep):
        out = messages.read_all(c)
        return out

    def post_unbanned(self, c, body, parts, u, ep):
        out = messages.set_unbanned(c, str(body.get("user") or ""), bool(body.get("on", True)))
        return out

    def post_message(self, c, body, parts, u, ep):
        user = str(body.get("user") or "")
        out = messages.send(user, str(body.get("text") or "")[:2000])
        if (not (out or {}).get("error") or (out or {}).get("duplicate")) and body.get("ask"):
            downloads.note_asked(c, user, [x for x in body["ask"] if str(x).isdigit() or (isinstance(x, str) and "|" in x)])
        return out

    def post_slsk_connect(self, c, body, parts, u, ep):
        out = downloads.set_connected(c, bool(body.get("on")))
        return out

    def post_app_scan(self, c, body, parts, u, ep):
        threading.Thread(target=lambda: downloads.scan_app_downloads(connect(), full=True), daemon=True).start()
        out = {"ok": True}
        return out

    def post_tunnel(self, c, body, parts, u, ep):
        import tunnel
        out = tunnel.start(self.server.server_address[1]) if body.get("on", True) else tunnel.stop()
        if out.get("url"):
            out["link"] = out["url"] + "/?key=" + (ACCESS_KEY or "")
        return out

    def post_restart(self, c, body, parts, u, ep):
        # Digger.app notices the engine has stopped and starts it again (fresh code, fresh login)
        print("Restarting (from the Restart button in Settings)", flush=True)
        # slskd is left running, so you stay logged in and shared while Digger restarts
        threading.Timer(0.5, lambda: os._exit(3)).start()
        out = {"ok": True}
        return out

    def get_update(self, c, p, parts, u, ep):
        return updater.check(force=p.get("force", ["0"])[0] == "1")

    def post_update(self, c, body, parts, u, ep):
        out = updater.install()
        if out.get("ok") and out.get("can_restart"):
            print(f"Updated to {out['version']}: restarting", flush=True)
            threading.Timer(0.8, lambda: os._exit(3)).start()
        return out

    def post_shutdown(self, c, body, parts, u, ep):
        threading.Timer(0.3, lambda: (SHUTDOWN and SHUTDOWN(), os._exit(0))).start()
        out = {"ok": True}
        return out

    def post_interact(self, c, body, parts, u, ep):
        out = interact(c, body)
        return out

    def post_settings(self, c, body, parts, u, ep):
        for k, v in body.items():
            c.execute("INSERT OR REPLACE INTO dg_settings VALUES (?,?)", (k, json.dumps(v)))
        c.commit()
        out = {"ok": True}
        return out

    def post_grab(self, c, body, parts, u, ep):
        if not isinstance(body.get("album_id"), (str, int)) or not re.fullmatch(r"[\w:.-]{1,80}", str(body["album_id"])):
            raise BadRequest("album_id should be a release id")
        ensure_details(c, str(body["album_id"]))
        if body.get("video_id"):
            release(c, str(body["album_id"]), fetch=False)       # makes sure the video is labelled
        jid = downloads.enqueue(c, str(body["album_id"]), body.get("video_id"), origin="grab", kind=body.get("kind"))
        out = {"ok": True, "job": jid, "already": jid is None}
        return out

    def post_grab_yt(self, c, body, parts, u, ep):
        out = grab_youtube(c, body)
        return out

    def post_grab_batch(self, c, body, parts, u, ep):
        out = grab_batch(c, body)
        return out

    def post_queue(self, c, body, parts, u, ep):
        out = downloads.act_with_undo(c, int(parts[2]), parts[3], body)
        return out

    def post_undo(self, c, body, parts, u, ep):
        return downloads.undo(c, int(body.get("undo") or 0))

    def post_import(self, c, body, parts, u, ep):
        out = imports.start(connect, sys.modules[__name__], body.get("url", ""))
        return out

    def post_source_remove(self, c, body, parts, u, ep):
        sid = int(body["id"])
        c.execute("DELETE FROM dg_release_sources WHERE source_id=?", (sid,))
        c.execute("DELETE FROM dg_sources WHERE id=?", (sid,))
        c.commit()
        out = {"ok": True}
        return out

    def post_yt_context(self, c, body, parts, u, ep):
        out = altvideo.context(body["video_id"])
        return out

    def post_find_videos(self, c, body, parts, u, ep):
        n = altvideo.find_for_release(c, str(body["album_id"]))
        out = {"found": n}
        return out

    def post_alt_video(self, c, body, parts, u, ep):
        aid, vid = str(body["album_id"]), body["video_id"]
        if aid in _BC_FINDING and not body.get("exclude"):   # already being looked for in the background: wait for that
            for _ in range(40):
                r = c.execute("SELECT alt_id, alt_title FROM dg_alt_video WHERE video_id=?", (vid,)).fetchone()
                if r or aid not in _BC_FINDING:
                    break
                time.sleep(0.5)
            if r and r[0]:
                return {"alt": r[0], "title": r[1]}
        best = altvideo.find(c, aid, vid, body.get("exclude") or [])
        if best:
            return {"alt": best["id"], "title": best["title"]}
        return {"alt": None, "retry": bool(getattr(altvideo.find, "failed", False))}

    def post_normalise_all(self, c, body, parts, u, ep):
        st = downloads.settings(c)
        threading.Thread(target=lambda: downloads.normalise_all(connect(), st), daemon=True).start()
        out = {"started": True}
        return out

    def post_queue_retry(self, c, body, parts, u, ep):
        n = c.execute("""UPDATE dg_queue SET status='queued', not_before=?, error=NULL, attempts=0, updated=?
                         WHERE status IN ('failed','notfound')""", (time.time(), time.time())).rowcount
        c.commit()
        downloads.WORKER.kick()
        out = {"retried": n}
        return out

    def get_userinfo(self, c, p, parts, u, ep):
        user = (p.get("user") or [""])[0]
        if not user:
            return {"error": "no user"}
        if not downloads.slskd_backend.ok():
            return {"error": "Not connected to Soulseek - their info can only be read while you're online"}
        try:
            info = downloads.slskd_backend.user_info(user)
        except Exception as e:
            return {"error": f"Couldn't get their info (they may be offline): {str(e)[:120]}"}
        info["need"] = messages.parse_requirement(info["description"])
        return info

    def get_unliked_files(self, c, p, parts, u, ep):
        return {"items": downloads.unliked_files(c)}

    def get_quality(self, c, p, parts, u, ep):
        return downloads.quality_report(c, (p.get("root") or [None])[0])

    def post_quality_scan(self, c, body, parts, u, ep):
        if body.get("stop"):
            downloads.QSCAN["stop"] = True
            return {"ok": True}
        return downloads.quality_scan(connect, str(body.get("root") or ""), bool(body.get("deep")))

    def get_buy(self, c, p, parts, u, ep):
        import buy
        jid = int((p.get("job") or ["0"])[0] or 0)
        j = c.execute("SELECT album_id, video_id, kind FROM dg_queue WHERE id=?", (jid,)).fetchone()
        if not j:
            return {"error": "no such download"}
        aid, vid = j[0], j[1]
        if vid:
            t = downloads.track_info(c, aid, vid)
            info = {"artist": downloads.main_artist(t["artist"]), "title": t["title"] or t["base"], "release": t["release"]}
        else:
            a = c.execute("SELECT artist, title FROM albums WHERE discogs_release_id=?", (aid,)).fetchone()
            info = {"artist": downloads.main_artist(downloads.clean(a[0] or "")) if a else "", "title": a[1] if a else "",
                    "release": a[1] if a else None}
        return buy.find(c, aid, vid, info, refresh=(p.get("refresh") or [""])[0] == "1")

    def post_quality_replace(self, c, body, parts, u, ep):
        return downloads.quality_replace(c, body.get("paths") or [], bool(body.get("search", True)))

    def post_reveal(self, c, body, parts, u, ep):
        # only files Digger knows about: its downloads, files in the queue, and files a quality scan checked
        path = str(body.get("path") or "")
        known = path and any(c.execute(q, (path,)).fetchone() for q in (
            "SELECT 1 FROM dg_files WHERE path=?", "SELECT 1 FROM dg_queue WHERE path=?", "SELECT 1 FROM dg_quality WHERE path=?"))
        if not (sys.platform == "darwin" and known and os.path.exists(path)):
            return {"error": "Can't show that file"}
        subprocess.Popen(["open", "-R", path])
        return {"ok": True}

    def get_gone_finder(self, c, p, parts, u, ep):
        return {"items": downloads.gone_check(c)}

    def post_gone_rekordbox(self, c, body, parts, u, ep):
        paths = body.get("paths")
        if not isinstance(paths, list) or not paths:
            return {"error": "That file has no tracks in it - export your collection from rekordbox (File › Export Collection in xml format)"}
        return {"items": downloads.gone_check(c, [str(x) for x in paths]), "in_rekordbox": len(paths)}

    def post_forget_files(self, c, body, parts, u, ep):
        return downloads.forget_files(c, body.get("items") or [], bool(body.get("unlike", True)), bool(body.get("trash")))

    def post_delete_downloads(self, c, body, parts, u, ep):
        return downloads.delete_downloads(c, body.get("items") or [])

    def post_delete_download(self, c, body, parts, u, ep):
        return downloads.delete_download(c, str(body.get("album_id") or ""), str(body.get("video_id") or ""))

    def post_unlocked_by(self, c, body, parts, u, ep):
        return downloads.unlocked_by(c, str(body.get("user") or ""))

    def get_people(self, c, p, parts, u, ep):
        out = downloads.people_list(c)
        try:
            convs = {v["user"]: v for v in messages.conversations(c)["convs"]}
        except Exception:
            convs = {}
        for x in out:
            v = convs.get(x["user"]) or {}
            x["replied"] = bool(v.get("last_in") and x["asked"] and (v.get("last_at") or 0) > x["asked"])
            x["unread"] = v.get("unread", 0)
            x["messaged"] = bool(v.get("n"))
            x["banned"] = (v.get("banned") or {}).get("kind")
        return {"people": out}

    def get_library_gone(self, c, p, parts, u, ep):
        out = downloads.library_gone(c)
        r = c.execute("SELECT value FROM dg_settings WHERE key='library_last'").fetchone()
        out["last"] = json.loads(r[0]) if r else None
        return out

    def post_library_gone(self, c, body, parts, u, ep):
        return downloads.library_gone_fix(c, str(body.get("action") or ""), body.get("keys") or [])

    def get_unlock_checks(self, c, p, parts, u, ep):
        return {"checks": downloads.unlock_checks(c), "targets": downloads.unlock_targets(c)}

    def post_unlock_check(self, c, body, parts, u, ep):
        return downloads.unlock_once(c, only=str(body.get("user") or "") or None)

    def post_queue_by_sound(self, c, body, parts, u, ep):
        return downloads.by_sound_all(c, "check" if body.get("which") == "check" else "notfound")

    def post_redownload(self, c, body, parts, u, ep):
        out = downloads.redownload(c, body.get("names") or [])
        return out

    def post_queue_clear(self, c, body, parts, u, ep):
        groups = {"done": ("done", "split"), "failed": ("notfound", "failed"), "cancelled": ("cancelled",),
                  "all": ("done", "split", "notfound", "failed", "cancelled", "check", "choose")}
        if body.get("what") == "everything":
            for jid in list(downloads.WORKER.procs):
                downloads.WORKER.cancel(jid)
            c.execute("UPDATE dg_queue SET status='cancelled'")
            c.commit()
            sts = tuple(r[0] for r in c.execute("SELECT DISTINCT status FROM dg_queue")) or ("cancelled",)
        else:
            sts = groups.get(body.get("what"), ())
        if sts:
            downloads.remember_cleared(c, f"status IN ({','.join('?' * len(sts))})", sts)
        n = c.execute(f"DELETE FROM dg_queue WHERE status IN ({','.join('?' * len(sts))})", sts).rowcount if sts else 0
        c.commit()
        out = {"cleared": n}
        return out

    def post_queue_pause(self, c, body, parts, u, ep):
        downloads.WORKER.paused = bool(body.get("paused"))
        c.execute("INSERT OR REPLACE INTO dg_settings VALUES ('dl_paused', ?)",
                  (json.dumps(downloads.WORKER.paused),))         # stays paused after a restart
        c.commit()
        downloads.WORKER.kick()
        out = {"paused": downloads.WORKER.paused}
        return out

    def post_dlsettings(self, c, body, parts, u, ep):
        before = downloads.share_dirs(downloads.settings(c))
        out = {"settings": downloads.save_settings(c, body)}
        st = out["settings"]
        threading.Thread(target=downloads.connect_soulseek,     # the service picks up what's shared / login changes
                         args=(st, downloads.share_dirs(st) != before), daemon=True).start()
        downloads.WORKER.kick()
        rekordbox.mark_dirty()
        return out

    def post_rekordbox(self, c, body, parts, u, ep):
        out = rekordbox.write(c, downloads.settings(c))
        return out

    def post_dp_import(self, c, body, parts, u, ep):
        out = import_dp_likes()
        return out

    def post_dltest(self, c, body, parts, u, ep):
        out = downloads.test_search(c, body.get("query") or "artist=Kim English, title=Learn 2 Luv")
        return out

    def post_history(self, c, body, parts, u, ep):
        if body.get("delete") == "all":
            c.execute("DELETE FROM dg_history WHERE COALESCE(saved, 0)=0")       # saved searches stay
        elif body.get("save"):
            c.execute("UPDATE dg_history SET saved=?, name=COALESCE(?, name) WHERE id=?",
                      (1 if body.get("on", True) else 0, (body.get("name") or "").strip() or None, int(body["save"])))
        elif body.get("delete"):
            c.execute("DELETE FROM dg_history WHERE id=?", (int(body["delete"]),))
        else:
            f = body.get("filters") or {}
            sig = json.dumps([body.get("mode"), f], sort_keys=True)
            c.execute("""INSERT INTO dg_history (sig, mode, filters, total) VALUES (?,?,?,?)
                         ON CONFLICT(sig) DO UPDATE SET uses=uses+1, used_at=CURRENT_TIMESTAMP,
                         total=excluded.total""", (sig, body.get("mode"), json.dumps(f), body.get("total")))
            if body.get("saved"):            # "★ Save this search"
                c.execute("UPDATE dg_history SET saved=1, name=COALESCE(?, name) WHERE sig=?",
                          ((body.get("name") or "").strip() or None, sig))
            c.execute("""DELETE FROM dg_history WHERE id NOT IN
                         (SELECT id FROM dg_history ORDER BY used_at DESC LIMIT 300) AND COALESCE(saved, 0)=0""")
        c.commit()
        out = {"ok": True}
        return out

    def post_yt(self, c, body, parts, u, ep):
        for k in ("client_id", "client_secret"):
            if body.get(k):
                youtube.put(c, "yt_" + k, body[k].strip())
        if "sync" in body:
            youtube.put(c, "yt_sync", bool(body["sync"]))
        if "backfill" in body:
            youtube.put(c, "yt_backfill", bool(body["backfill"]))
        if body.get("disconnect"):
            youtube.put(c, "yt_refresh_token", None)
            youtube.put(c, "yt_access", {})
        out = youtube.status(c)
        out["link"] = youtube.auth_link(c, self.server.server_address[1])
        return out

    def post_setup(self, c, body, parts, u, ep):
        out = setup_save(c, body)
        return out

    def post_link_existing(self, c, body, parts, u, ep):
        out = downloads.link_existing(c, lambda aid: release(c, aid, fetch=False))
        return out

    def post_tidy(self, c, body, parts, u, ep):
        if downloads.TIDY["running"]:
            out = {"error": "Already fixing files - wait for it to finish"}
        else:
            ids = [str(body["album_id"])] if body.get("album_id") else None
            move = bool(body.get("move", True))

            def job(ids=ids, move=move):
                cc = connect()
                try:
                    downloads.tidy(cc, ids, move)
                finally:
                    cc.close()
            threading.Thread(target=job, daemon=True).start()
            out = {"started": True}
        return out

    def post_random(self, c, body, parts, u, ep):
        # one random release from the whole search (not just the loaded pages), skipping ones heard
        p = {k: (v if isinstance(v, list) else [str(v)]) for k, v in (body.get("filter") or {}).items()}
        p["exclude"] = [str(x) for x in (body.get("exclude") or [])][-5000:]
        p["limit"], p["order"] = ["1"], ["added"]
        p["offset"] = ["0"]
        total = browse(c, dict(p, limit=["0"]))["total"]
        if not total:
            out = {"total": 0, "item": None}
        else:
            p["offset"] = [str(random.randrange(total))]
            r = browse(c, p)
            out = {"total": total, "item": (r["items"] or [None])[0]}
        return out

    def post_prefetch(self, c, body, parts, u, ep):
        API.background()                         # looking ahead: never in the way of what's loading now
        try:
            for aid in body.get("ids", [])[:3]:
                ensure_details(c, str(aid))
        finally:
            API.background(False)
        out = {"ok": True}
        return out


    # ------------------------------------------------------------------ DJ web (webdig.py)
    def get_web(self, c, p, parts, u, ep):
        one = lambda k: (p.get(k) or [""])[0].strip()
        what = parts[2] if len(parts) > 2 else ""
        if what == "runs":
            return {"runs": webdig.runs(), "blocked": webdig.blocked_list()}
        if what == "run" and len(parts) > 3 and parts[3].isdigit():
            return webdig.get_run(int(parts[3]))
        if what == "record":
            return webdig.record(one("artist"), one("title"), live=one("live") != "0")
        if what == "dj":
            return webdig.dj(one("name"), live=one("live") != "0")
        if what == "djs":
            return {"names": webdig.known_djs(one("q"))}
        return {"error": "unknown"}

    def post_web(self, c, body, parts, u, ep):
        what = parts[2] if len(parts) > 2 else ""
        if what == "run":
            return webdig.start_run(body.get("seeds") or [], body.get("name"))
        if what == "rename":
            return webdig.rename_run(int(body["id"]), body.get("name") or "")
        if what == "delete":
            return webdig.delete_run(int(body["id"]))
        if what == "block":
            return webdig.set_blocked(body.get("name") or "", bool(body.get("on", True)))
        if what == "source":
            return webdig.as_source(c, int(body["id"]))
        if what == "more":
            return webdig.more_djs(int(body["id"]))
        if what == "album":                       # one record, ready to play
            t = {k: str(body.get(k) or "") for k in ("artist", "title", "label", "version", "key")}
            aid = webdig.ensure_album(c, t)
            c.commit()
            return {"id": aid}
        return {"error": "unknown"}


GET_ROUTES = [            # endpoint, extra condition, Handler method: first match wins
    ("facets", None, "get_facets"),
    ("browse", None, "get_browse"),
    ("live", None, "get_live"),
    ("entity", None, "get_entity"),
    ("bandcamp", None, "get_bandcamp"),
    ("archive", None, "get_archive"),
    ("yt_loudness", None, "get_yt_loudness"),
    ("yt_check", None, "get_yt_check"),
    ("bc_tags", None, "get_bc_tags"),
    ("release", None, "get_release"),
    ("web", None, "get_web"),
    ("update", None, "get_update"),
    ("owners", lambda h, parts: len(parts) > 2, "get_owners"),
    ("similar", None, "get_similar"),
    ("likes", None, "get_likes"),
    ("settings", None, "get_settings"),
    ("queue", None, "get_queue"),
    ("messages", None, "get_messages"),
    ("userinfo", None, "get_userinfo"),
    ("unliked_files", None, "get_unliked_files"),
    ("gone_finder", None, "get_gone_finder"),
    ("quality", None, "get_quality"),
    ("buy", None, "get_buy"),
    ("status_lite", None, "get_status_lite"),
    ("tunnel", lambda h, parts: h.is_local(), "get_tunnel"),
    ("phone", None, "get_phone"),
    ("apollo", None, "get_apollo"),
    ("history", None, "get_history"),
    ("yt", None, "get_yt"),
    ("setup", None, "get_setup"),
    ("tidy_status", None, "get_tidy_status"),
    ("dlsettings", None, "get_dlsettings"),
    ("share_folders", None, "get_share_folders"),
    ("dp_import", None, "get_dp_import"),
    ("normalise_status", None, "get_normalise_status"),
    ("local_facets", None, "get_local_facets"),
    ("sources", None, "get_sources"),
    ("skipped_count", None, "get_skipped_count"),
    ("artwork", None, "get_artwork"),
    ("wantlist", None, "get_wantlist"),
    ("rekordbox", None, "get_rekordbox"),
    ("remote_cmds", None, "get_remote_cmds"),
    ("unlock_checks", None, "get_unlock_checks"),
    ("library_gone", None, "get_library_gone"),
    ("people", None, "get_people"),
    ("friends", None, "get_friends"),
    ("remote_now", None, "get_remote_now"),
]


POST_ROUTES = [            # endpoint, extra condition, Handler method: first match wins
    ("web", None, "post_web"),
    ("update", lambda h, parts: True, "post_update"),
    ("claim", None, "post_claim"),
    ("remote_now", None, "post_remote_now"),
    ("remote_cmd", None, "post_remote_cmd"),
    ("friends", None, "post_friends"),
    ("acoustid", None, "post_acoustid"),
    ("delete_jobs", None, "post_delete_jobs"),
    ("apollo", lambda h, parts: h.is_local(), "post_apollo"),
    ("use_main_mac", lambda h, parts: h.is_local(), "post_use_main_mac"),
    ("messages_read_all", None, "post_messages_read_all"),
    ("unbanned", None, "post_unbanned"),
    ("message", None, "post_message"),
    ("slsk_connect", None, "post_slsk_connect"),
    ("app_scan", None, "post_app_scan"),
    ("tunnel", lambda h, parts: h.is_local(), "post_tunnel"),
    ("restart", None, "post_restart"),            # any device signed in with the access key (shut down stays on this Mac)
    ("shutdown", lambda h, parts: h.is_local(), "post_shutdown"),
    ("interact", None, "post_interact"),
    ("settings", None, "post_settings"),
    ("grab", None, "post_grab"),
    ("grab_yt", None, "post_grab_yt"),
    ("grab_batch", None, "post_grab_batch"),
    ("queue", lambda h, parts: len(parts) == 4, "post_queue"),
    ("import", None, "post_import"),
    ("source_remove", None, "post_source_remove"),
    ("yt_context", None, "post_yt_context"),
    ("find_videos", None, "post_find_videos"),
    ("alt_video", None, "post_alt_video"),
    ("normalise_all", None, "post_normalise_all"),
    ("queue_retry", None, "post_queue_retry"),
    ("queue_by_sound", None, "post_queue_by_sound"),
    ("unlocked_by", None, "post_unlocked_by"),
    ("unlock_check", None, "post_unlock_check"),
    ("undo", None, "post_undo"),
    ("library_gone", None, "post_library_gone"),
    ("delete_download", None, "post_delete_download"),
    ("delete_downloads", None, "post_delete_downloads"),
    ("gone_rekordbox", None, "post_gone_rekordbox"),
    ("forget_files", None, "post_forget_files"),
    ("quality_scan", None, "post_quality_scan"),
    ("quality_replace", None, "post_quality_replace"),
    ("reveal", None, "post_reveal"),
    ("redownload", None, "post_redownload"),
    ("queue_clear", None, "post_queue_clear"),
    ("queue_pause", None, "post_queue_pause"),
    ("dlsettings", None, "post_dlsettings"),
    ("rekordbox", None, "post_rekordbox"),
    ("dp_import", None, "post_dp_import"),
    ("dltest", None, "post_dltest"),
    ("history", None, "post_history"),
    ("yt", None, "post_yt"),
    ("setup", None, "post_setup"),
    ("link_existing", None, "post_link_existing"),
    ("tidy", None, "post_tidy"),
    ("random", None, "post_random"),
    ("prefetch", None, "post_prefetch"),
]

def main():
    global DB
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4790)
    ap.add_argument("--db")
    ap.add_argument("--from", dest="src", help="start from a copy of this database ('discogs-player' for the app's own)")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--local-only", action="store_true", help="don't allow phones/other devices to connect")
    a = ap.parse_args()
    if a.db:
        DB = os.path.expanduser(a.db)
    url = f"http://localhost:{a.port}"
    try:
        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, client_address):
                if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)):
                    return                         # browser or phone dropped the connection: normal
                super().handle_error(request, client_address)
        srv = Server(("127.0.0.1" if a.local_only else "0.0.0.0", a.port), Handler)
    except OSError:
        print(f"Digger is already running - opening {url}")
        if not a.no_browser:
            webbrowser.open(url)
        return
    if not a.db:
        migrate_data()
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    first_run(a.src)
    setup()
    print(f"Your library: {os.path.dirname(os.path.abspath(DB))}")
    def refresh_cover(c, aid):
        """Fresh image links for a release from the Discogs API: the primary image first, then the rest."""
        j = API.get(f"/releases/{aid}", token=setting(c, "discogs_token"))
        if not j:
            return []
        save_release(c, j)
        imgs = sorted(j.get("images") or [], key=lambda i: 0 if i.get("type") == "primary" else 1)
        urls = [u for i in imgs for u in (i.get("uri"), i.get("uri150")) if u]
        return urls + ([j["thumb"]] if j.get("thumb") else [])
    downloads.WORKER.refresh_cover = refresh_cover
    downloads.WORKER.start(connect, paths.data("cache", "youtube"))
    youtube.start(connect)
    threading.Thread(target=want_loop, args=(connect,), daemon=True).start()
    threading.Thread(target=import_dp_likes, daemon=True).start()     # pick up likes made in Discogs Player
    imports.start_enrich(connect, sys.modules[__name__])
    # "searched, no other upload" answers saved before 13 Dec 2026 could be YouTube not answering: clear them once
    try:
        flag = paths.data("alt-none-cleared-1")
        if not os.path.exists(flag):
            c1 = connect()
            n = c1.execute("DELETE FROM dg_alt_video WHERE alt_id IS NULL").rowcount
            c1.commit(); c1.close()
            open(flag, "w").write(str(n))
            print(f"Cleared {n} old 'no other upload' answers so those tracks are looked for again")
    except Exception as e:
        print(f"Couldn't clear old 'no other upload' answers: {e}")
    try:
        downloads.slskd_backend.write_friends()                    # slskd's settings file carries your Soulseek friends
    except Exception as e:
        print(f"Couldn't write the friends list for slskd: {e}")
    djweb.start(connect, sys.modules[__name__])          # DJ web records -> Discogs sources, at background pace
    try:
        webdig.import_first_scan(os.path.join(os.path.dirname(os.path.abspath(__file__)), "djweb"))
    except Exception as e:
        print(f"DJ web: couldn't bring in the first scan: {e}")
    global ACCESS_KEY
    c0 = connect()
    ACCESS_KEY = access_key(c0)
    c0.close()
    print(f"Digger is running at {url}\nLeave this window open. Press Ctrl+C to stop.")
    if not a.local_only:
        print("Phone: open Settings in Digger and scan the QR code.")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    def stop_children(*_):
        # stop Digger's own transfers; slskd itself belongs to the sharing service and keeps sharing
        for p in list(downloads.WORKER.procs.values()):
            downloads.kill_proc(p)
        try:
            import tunnel
            tunnel.stop()
        except Exception:
            pass
    global SHUTDOWN
    SHUTDOWN = stop_children
    import atexit
    import signal
    atexit.register(stop_children)
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, lambda *_: (stop_children(), os._exit(0)))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        stop_children()
        print("\nStopped.")


if __name__ == "__main__":
    main()
