import json, sqlite3, unittest
from unittest import mock
import downloads as d

class BySound(unittest.TestCase):
    def test_one_job_per_release_and_skips_big_ones(self):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE dg_queue (id INTEGER PRIMARY KEY, album_id TEXT, kind TEXT, status TEXT, log TEXT, not_before REAL, error TEXT, updated REAL, path TEXT, user TEXT, file TEXT, video_id TEXT)")
        c.execute("CREATE TABLE tracks (album_id TEXT)")
        for a, n in (("1", 3), ("2", 20)):
            c.executemany("INSERT INTO tracks VALUES (?)", [(a,)] * n)
        rows = [(1, "1", "track", "notfound"), (2, "1", "track", "notfound"), (3, "2", "track", "notfound"),
                (4, "ia:x", "track", "notfound"), (5, "1", "track", "done")]
        c.executemany("INSERT INTO dg_queue VALUES (?,?,?,?, '[]', 0, 'x', 0, NULL, NULL, NULL, 'v')", rows)
        d._relm_table(c); d._wrong_table(c)           # what Digger sets up when it starts
        with mock.patch.object(d, "settings", return_value={"release_match_tracks": 8}), mock.patch.object(d, "WORKER"):
            r = d.by_sound_all(c)
        self.assertEqual((r["started"], r["same_release"], r["too_big"]), (1, 1, 1))
        st, lg = c.execute("SELECT status, log FROM dg_queue WHERE id=1").fetchone()
        self.assertEqual(st, "queued"); self.assertEqual(json.loads(lg)[-1], "release match requested")
        self.assertEqual(c.execute("SELECT status FROM dg_queue WHERE id=2").fetchone()[0], "notfound")

    def test_check_files_keep_the_held_file(self):
        import tempfile, os
        held = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False).name
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE dg_queue (id INTEGER PRIMARY KEY, album_id TEXT, kind TEXT, status TEXT, log TEXT, not_before REAL, error TEXT, updated REAL, path TEXT, user TEXT, file TEXT, video_id TEXT)")
        c.execute("CREATE TABLE tracks (album_id TEXT)")
        c.executemany("INSERT INTO tracks VALUES (?)", [("1",)] * 2)
        c.execute("INSERT INTO dg_queue VALUES (1,'1','track','check','[]',0,NULL,0,?,'bob','a\\b.mp3','v')", (held,))
        c.execute("INSERT INTO dg_queue VALUES (2,'1','track','notfound','[]',0,NULL,0,NULL,NULL,NULL,'v2')")
        d._relm_table(c); d._wrong_table(c)
        with mock.patch.object(d, "settings", return_value={"release_match_tracks": 8}), mock.patch.object(d, "WORKER"):
            r = d.by_sound_all(c, "check")
        self.assertEqual(r["started"], 1)
        lg = json.loads(c.execute("SELECT log FROM dg_queue WHERE id=1").fetchone()[0])
        self.assertEqual(lg[-2], f"held while matching: bob|a\\b.mp3|{held}")
        self.assertTrue(os.path.isfile(held))                 # nothing deleted up front
        self.assertEqual(c.execute("SELECT status FROM dg_queue WHERE id=2").fetchone()[0], "notfound")
        os.remove(held)

    def test_already_tried_is_skipped_everywhere(self):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE dg_queue (id INTEGER PRIMARY KEY, album_id TEXT, video_id TEXT, kind TEXT, status TEXT, log TEXT, not_before REAL, error TEXT, updated REAL, path TEXT, user TEXT, file TEXT)")
        c.execute("CREATE TABLE tracks (album_id TEXT)")
        c.executemany("INSERT INTO tracks VALUES (?)", [("1",), ("1",), ("2",)])
        # an old log that already tried and found nothing that sounded like it
        c.execute("INSERT INTO dg_queue (id,album_id,video_id,kind,status,log) VALUES (1,'1','v1','track','notfound',?)",
                  (json.dumps(["release match tried 1000", "release match: no file clearly sounds like it (best 0.1, next 0.0)"]),))
        c.execute("INSERT INTO dg_queue (id,album_id,video_id,kind,status,log) VALUES (2,'1','v2','track','notfound','[]')")
        c.execute("INSERT INTO dg_queue (id,album_id,video_id,kind,status,log) VALUES (3,'2','v3','track','notfound','[]')")
        d._relm_table(c); d._wrong_table(c)           # Digger's startup picks up the old logs
        self.assertIn("nothing in it sounded like", d.relmatch_tried(c, "1", "v1"))
        self.assertIsNone(d.relmatch_tried(c, "1", "v2"))
        d.relmatch_note(c, "2", "v3", "norelease")
        self.assertIn("wasn't on Soulseek", d.relmatch_tried(c, "2", "v3"))
        with mock.patch.object(d, "settings", return_value={"release_match_tracks": 8}), mock.patch.object(d, "WORKER"):
            r = d.by_sound_all(c)
        self.assertEqual((r["started"], r["tried"]), (1, 2))
        self.assertEqual(c.execute("SELECT status FROM dg_queue WHERE id=2").fetchone()[0], "queued")
        # a week on, a release that wasn't there can be tried again; a mismatch never
        c.execute("UPDATE dg_relmatch SET at=at-8*86400")
        self.assertIsNone(d.relmatch_tried(c, "2", "v3"))
        self.assertIsNotNone(d.relmatch_tried(c, "1", "v1"))

if __name__ == "__main__":
    unittest.main()
