import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads


class Replace(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.executescript(downloads.SCHEMA)
        self.c.execute("CREATE TABLE dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT, bitrate INTEGER, verified INTEGER, normalised REAL, khz REAL)")
        self.c.execute(downloads.WRONG_SCHEMA)
        self.d = tempfile.mkdtemp()
        self.old_mp3 = os.path.join(self.d, "old.mp3"); open(self.old_mp3, "wb").close()
        self.old_wav = os.path.join(self.d, "old.wav"); open(self.old_wav, "wb").close()

    def v(self, old, old_score, got, new_score, ac=None, khz=None):
        with mock.patch.object(downloads, "_khz", lambda c, p: khz.get(p) if khz else None):
            return downloads.replace_verdict(self.c, old, old_score, got, ac, new_score)

    def test_surer_wins_even_if_lossy(self):
        self.assertIsNone(self.v(self.old_wav, "0.02", "/x/new.mp3", 0.06))       # unsure -> match

    def test_acoustid_name_counts_as_surer(self):
        self.assertIsNone(self.v(self.old_mp3, "0.05", "/x/new.mp3", 0.05, ac={"verdict": "match"}))

    def test_looser_match_skipped(self):
        self.assertIn("looser", self.v(self.old_mp3, "0.05", "/x/new.wav", 0.02))

    def test_as_sure_needs_better_quality(self):
        self.assertIsNone(self.v(self.old_mp3, "0.05", "/x/new.flac", 0.06))       # lossless for lossy
        self.assertIn("lossless", self.v(self.old_wav, "0.05", "/x/new.mp3", 0.06))
        self.assertIn("no surer or better", self.v(self.old_wav, "0.05", "/x/new.flac", 0.06))
        self.assertIn("kHz", self.v(self.old_mp3, "0.05", "/x/new.mp3", 0.06, khz={self.old_mp3: 19.5, "/x/new.mp3": 19.6}))
        self.assertIsNone(self.v(self.old_mp3, "0.05", "/x/new.mp3", 0.06, khz={self.old_mp3: 16.0, "/x/new.mp3": 20.0}))

    def test_replace_action_keeps_file_and_marks_wrong(self):
        self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status, path, user, file, verify_score, log) VALUES (1,'a','v','track','done',?,'u','f.mp3',0.05,'[]')", (self.old_mp3,))
        with mock.patch.object(downloads.WORKER, "kick", lambda: None):
            downloads.action(self.c, 1, "replace", {})
        r = self.c.execute("SELECT status, origin, path, log FROM dg_queue WHERE id=1").fetchone()
        self.assertEqual((r["status"], r["origin"], r["path"]), ("queued", "better", None))
        self.assertIn(f"replace: {self.old_mp3}", r["log"]); self.assertIn("replace_mode: 0.05", r["log"])
        self.assertTrue(os.path.isfile(self.old_mp3))

    def test_replace_works_in_check(self):
        held = os.path.join(self.d, "Check", "x.mp3"); os.makedirs(os.path.dirname(held)); open(held, "wb").close()
        self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status, path, user, file, verify_score, log) VALUES (2,'a','v','track','check',?,'u','x.mp3',0.02,'[]')", (held,))
        with mock.patch.object(downloads.WORKER, "kick", lambda: None):
            out = downloads.action(self.c, 2, "replace", {})
        self.assertFalse((out or {}).get("error"))
        self.assertEqual(self.c.execute("SELECT status FROM dg_queue WHERE id=2").fetchone()[0], "queued")
        self.assertTrue(os.path.isfile(held))


if __name__ == "__main__":
    unittest.main()
