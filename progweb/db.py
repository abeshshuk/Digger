"""SQLite schema, HTTP cache, inserts."""
import json
import sqlite3
import time
import urllib.parse
import urllib.request

from .parse import keys, norm

SCHEMA = """
CREATE TABLE IF NOT EXISTS djs (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, norm TEXT UNIQUE NOT NULL,
  role TEXT DEFAULT 'found',          -- seed | expanded | anti | found
  generation INTEGER,                 -- 0 = your seeds, 1.. = snowball rounds
  added_at TEXT DEFAULT CURRENT_TIMESTAMP, scraped_at TEXT
);
CREATE TABLE IF NOT EXISTS mixes (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_id TEXT NOT NULL,
  url TEXT, title TEXT, date TEXT, raw_djs TEXT,
  UNIQUE(source, source_id)
);
CREATE TABLE IF NOT EXISTS mix_djs (
  mix_id INTEGER REFERENCES mixes(id), dj_id INTEGER REFERENCES djs(id),
  PRIMARY KEY (mix_id, dj_id)
);
CREATE TABLE IF NOT EXISTS tracks (
  id INTEGER PRIMARY KEY, artist TEXT, title TEXT, version TEXT, label TEXT,
  norm_artist TEXT, norm_title TEXT, track_key TEXT UNIQUE, work_key TEXT
);
CREATE INDEX IF NOT EXISTS tracks_work ON tracks(work_key);
CREATE TABLE IF NOT EXISTS mix_tracks (
  mix_id INTEGER REFERENCES mixes(id), track_id INTEGER REFERENCES tracks(id),
  position INTEGER, PRIMARY KEY (mix_id, position)
);
CREATE INDEX IF NOT EXISTS mt_track ON mix_tracks(track_id);
CREATE TABLE IF NOT EXISTS http_cache (
  url TEXT PRIMARY KEY, status INTEGER, body TEXT, fetched_at REAL
);
CREATE TABLE IF NOT EXISTS expansion_queries (
  source TEXT, query TEXT, PRIMARY KEY (source, query)
);
"""

UA = "progweb/0.1 (personal tracklist research; contact via MixesDB talk page)"


def connect(path):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


class Http:
    def __init__(self, con, delay=1.0, max_age_days=30, offline=False):
        self.con, self.delay, self.max_age = con, delay, max_age_days * 86400
        self.offline = offline
        self._last = {}

    def get(self, url, params=None, headers=None, data=None, as_json=True):
        if params:
            url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        cache_key = url + ("\n" + data if data else "")
        row = self.con.execute("SELECT status, body, fetched_at FROM http_cache WHERE url=?", (cache_key,)).fetchone()
        if row and (self.offline or time.time() - row["fetched_at"] < self.max_age):
            body = row["body"]
        elif self.offline:
            return None
        else:
            host = urllib.parse.urlparse(url).netloc
            gap = {"www.googleapis.com": 0.05, "api.mixcloud.com": 0.3}.get(host, self.delay)
            wait = gap - (time.time() - self._last.get(host, 0))
            if wait > 0:
                time.sleep(wait)
            h = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.9"}
            h.update(headers or {})
            req = urllib.request.Request(url, headers=h, data=data.encode() if data else None)
            status, body = 0, None
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(req, timeout=30) as r:
                        status, body = r.status, r.read().decode("utf-8", "replace")
                    break
                except urllib.error.HTTPError as e:
                    status = e.code
                    if e.code in (429, 503):
                        time.sleep(10 * (attempt + 1))
                        continue
                    break
                except Exception as e:  # network down / blocked
                    print(f"  ! {host}: {e}")
                    break
            self._last[host] = time.time()
            if body is None:
                return None
            self.con.execute("INSERT OR REPLACE INTO http_cache VALUES (?,?,?,?)", (cache_key, status, body, time.time()))
            self.con.commit()
        if not as_json:
            return body
        try:
            return json.loads(body)
        except Exception:
            return None


def upsert_dj(con, name, role="found", generation=None):
    n = norm(name)
    if not n:
        return None
    row = con.execute("SELECT id, role, generation FROM djs WHERE norm=?", (n,)).fetchone()
    rank = {"anti": 4, "seed": 3, "expanded": 2, "found": 1}
    if row:
        if rank.get(role, 0) > rank.get(row["role"], 0):
            con.execute("UPDATE djs SET role=?, generation=COALESCE(?, generation) WHERE id=?", (role, generation, row["id"]))
        return row["id"]
    return con.execute("INSERT INTO djs(name, norm, role, generation) VALUES (?,?,?,?)", (name, n, role, generation)).lastrowid


def add_mix(con, source, source_id, url, title, date, dj_names, tracks):
    """Insert a mix with its parsed tracks. Returns mix id, or None if no tracks."""
    if not tracks:
        return None
    row = con.execute("SELECT id FROM mixes WHERE source=? AND source_id=?", (source, source_id)).fetchone()
    if row:
        mix_id = row["id"]
        con.execute("DELETE FROM mix_tracks WHERE mix_id=?", (mix_id,))
        con.execute("DELETE FROM mix_djs WHERE mix_id=?", (mix_id,))
    else:
        mix_id = con.execute(
            "INSERT INTO mixes(source, source_id, url, title, date, raw_djs) VALUES (?,?,?,?,?,?)",
            (source, source_id, url, title, date, " | ".join(dj_names)),
        ).lastrowid
    for name in dj_names:
        dj = upsert_dj(con, name)
        if dj:
            con.execute("INSERT OR IGNORE INTO mix_djs VALUES (?,?)", (mix_id, dj))
    seen = set()
    for pos, t in enumerate(tracks, 1):
        k = keys(t)
        if k["track_key"] in seen:
            continue
        seen.add(k["track_key"])
        r = con.execute("SELECT id FROM tracks WHERE track_key=?", (k["track_key"],)).fetchone()
        if r:
            tid = r["id"]
            if t.get("label"):
                con.execute("UPDATE tracks SET label=COALESCE(label, ?) WHERE id=?", (t["label"], tid))
        else:
            tid = con.execute(
                "INSERT INTO tracks(artist,title,version,label,norm_artist,norm_title,track_key,work_key) VALUES (?,?,?,?,?,?,?,?)",
                (t["artist"], t["title"], t.get("version"), t.get("label"), k["norm_artist"], k["norm_title"], k["track_key"], k["work_key"]),
            ).lastrowid
        con.execute("INSERT OR REPLACE INTO mix_tracks VALUES (?,?,?)", (mix_id, tid, pos))
    con.commit()
    return mix_id
