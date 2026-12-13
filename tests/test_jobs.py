"""A track download, step by step (find, fetch, check, file), with Soulseek, YouTube and tagging stood in for:
the right copy is filed, a wrong or damaged one is skipped for the next, and a job that stopped after its file
arrived carries on from the check without downloading again."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import downloads as d  # noqa: E402

INFO = {"album_id": "1", "video_id": "vid", "artist": "Agents Of Soul", "rel_artist": "Agents Of Soul", "remixers": [],
        "vocalists": [], "various": False, "title": "Waking Up The House (Twisted House Remix)",
        "base": "Waking Up The House", "mix": "Twisted House Remix", "position": "A1", "seconds": 60,
        "release": "Waking Up The House", "label": "Flying Records", "catno": "FLY-011", "year": 1994, "styles": [],
        "cover": None, "tracklist": [("A1", "Waking Up The House", "1:00")], "dead": False, "discogs": "", "track_index": 0}


def tone(path, secs=60):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={secs}", "-af", f"afade=t=in:d=0.5,afade=t=out:st={secs - 1}:d=1", path],
                   check=True)


def cand(user, name):
    return {"user": user, "path": f"@@x\\Flying Records\\{name}", "ext": "wav", "bitrate": None, "length": 60, "size": 1000}


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class TrackJob(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, "t.db")
        c = self.connect()
        c.executescript(d.SCHEMA)
        d.migrate(c)
        c.executescript(d.KEPT_SCHEMA + ";CREATE TABLE dg_settings (key TEXT PRIMARY KEY, value TEXT);"
                        "CREATE TABLE dg_video_state (video_id TEXT PRIMARY KEY, duration REAL, dead INT);"
                        "CREATE TABLE dg_alt_video (video_id TEXT, alt_id TEXT);")
        s = dict(d.DEFAULTS, root=os.path.join(self.d, "Digger"), verify=True, release_match=False, quality="any",
                 formats=[], like_on_download=False)
        c.execute("INSERT INTO dg_settings VALUES ('dl', ?)", (json.dumps(s),))
        c.execute("INSERT INTO dg_queue (album_id, video_id, kind, origin, status, not_before, created) "
                  "VALUES ('1','vid','track','like','queued',0,0)")
        c.commit()
        c.close()
        self.w = d.Worker()
        self.w.connect, self.w.cache = self.connect, self.d
        self.downloads = []

    def connect(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def job(self):
        c = self.connect()
        r = dict(c.execute("SELECT * FROM dg_queue WHERE id=1").fetchone())
        c.close()
        return r

    def fake_download(self, s, cnd, staging, jid, progress):
        os.makedirs(staging, exist_ok=True)
        p = os.path.join(staging, cnd["path"].split("\\")[-1])
        tone(p)
        self.downloads.append(cnd["user"])
        return p

    def filed(self, c, info, s, root, got, bitrate, log, verdict):
        dest = os.path.join(root, "Agents Of Soul", os.path.basename(got))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(got, dest)
        return dest

    def run_job(self, results, scores):
        compare = mock.Mock(side_effect=[{"score": x, "speed": 1.0, "yt_duration": 60} for x in scores])
        with mock.patch.object(d, "track_info", return_value=dict(INFO)), \
             mock.patch.object(d, "search", return_value=d.Results(results)), \
             mock.patch.object(d, "download_file", side_effect=self.fake_download), \
             mock.patch.object(d, "file_download", side_effect=self.filed), \
             mock.patch.object(d, "like_downloaded"), \
             mock.patch.object(d, "below_minimum", return_value=False), \
             mock.patch.object(d, "avoid_users", return_value=set()), \
             mock.patch.object(d, "held", return_value=False), \
             mock.patch.object(d, "mix_cut", return_value=(False, 0, 0)), \
             mock.patch("verify.compare", compare), mock.patch("verify.partial", return_value=None):
            self.w.running[1] = True
            self.w.run(1)
        return compare

    def test_files_the_right_copy(self):
        self.run_job([cand("alice", "Agents Of Soul - Waking Up The House (Twisted House Remix).wav")], [0.2])
        j = self.job()
        self.assertEqual(j["status"], "done", j["log"])
        self.assertTrue(os.path.isfile(j["path"]))
        self.assertIsNone(j["stage"])

    def test_wrong_song_tries_the_next_copy(self):
        self.run_job([cand("alice", "Waking Up The House (Twisted House Remix).wav"),
                      cand("bob", "Waking Up The House (Twisted House Remix).wav")], [0.0001, 0.2])
        j = self.job()
        self.assertEqual(len(self.downloads), 2, j["log"])
        self.assertEqual(j["status"], "done", j["log"])
        self.assertIn("rejected " + self.downloads[0], j["log"])
        self.assertIn("wrong song", j["log"])

    def test_carries_on_after_a_restart(self):
        staged = os.path.join(self.d, "Digger", ".staging", "1")
        os.makedirs(staged)
        got = os.path.join(staged, "Agents Of Soul - Waking Up The House (Twisted House Remix).wav")
        tone(got)
        c = self.connect()
        c.execute("UPDATE dg_queue SET stage=? WHERE id=1", (json.dumps({"got": got, "step": 1,
                  "cand": cand("alice", "Agents Of Soul - Waking Up The House (Twisted House Remix).wav")}),))
        c.commit()
        c.close()
        self.run_job([], [0.2])
        j = self.job()
        self.assertEqual(self.downloads, [], "downloaded again after a restart")
        self.assertEqual(j["status"], "done", j["log"])
        self.assertIn("carrying on with the file that had arrived", j["log"])

    def held_by_sound(self, found):
        held = os.path.join(self.d, "Digger", "_To check", "held.wav")
        os.makedirs(os.path.dirname(held))
        open(held, "wb").write(b"x")
        c = self.connect()
        c.execute("UPDATE dg_queue SET status='check', path=?, user='carol', file='x\\held.wav' WHERE id=1", (held,))
        c.commit()
        r = d.action(c, 1, "by_sound", {})
        self.assertEqual(r, {"ok": True})
        c.close()

        def rm(w, c, j, info, s, root, log, setj, ref, force=False):
            if found:
                setj(status="done", path=os.path.join(root, "found.wav"), user=None, file="found.wav")
            return found
        with mock.patch.object(d.Worker, "release_match", rm), mock.patch.object(d.Worker, "reference", return_value="vid"):
            self.run_job([], [])
        return held

    def test_check_file_found_by_sound_drops_the_held_copy(self):
        held = self.held_by_sound(True)
        j = self.job()
        self.assertEqual(j["status"], "done", j["log"])
        self.assertFalse(os.path.exists(held))
        c = self.connect()
        self.assertIn("carol|x\\held.wav", d.wrong_files(c, "1", "vid"))

    def test_check_file_not_in_release_comes_back_to_check(self):
        held = self.held_by_sound(False)
        j = self.job()
        self.assertEqual((j["status"], j["path"], j["user"]), ("check", held, "carol"), j["log"])
        self.assertTrue(os.path.isfile(held))

    def test_nothing_found(self):
        self.run_job([], [])
        self.assertEqual(self.job()["status"], "notfound")


class ReleaseJob(unittest.TestCase):
    """A whole release that stopped after its folder arrived is filed on the next run, not downloaded again."""
    def test_carries_on_after_a_restart(self):
        t = TrackJob()
        t.setUp()
        c = t.connect()
        c.executescript("CREATE TABLE albums (discogs_release_id TEXT, artist TEXT, title TEXT);"
                        "CREATE TABLE tracks (id INTEGER PRIMARY KEY, album_id TEXT, position TEXT, title TEXT, duration TEXT);"
                        "INSERT INTO albums VALUES ('1', 'Agents Of Soul', 'Waking Up The House');")
        got = os.path.join(t.d, "a.wav")
        tone(got, 5)
        c.execute("UPDATE dg_queue SET kind='release', stage=? WHERE id=1", (json.dumps({"files": [got]}),))
        c.commit()
        c.close()
        with mock.patch.object(d, "track_info", return_value=dict(INFO)), \
             mock.patch.object(d.Worker, "fetch_album") as fetch, \
             mock.patch.object(d.Worker, "place_release", return_value=None) as place:
            t.w.running[1] = True
            t.w.run(1)
        fetch.assert_not_called()
        self.assertEqual(place.call_args[0][9], [got])


if __name__ == "__main__":
    unittest.main()
