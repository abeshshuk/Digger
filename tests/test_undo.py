import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads


class Undo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.c = sqlite3.connect(":memory:", check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(downloads.SCHEMA)
        self.c.execute("""CREATE TABLE dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT,
                          bitrate INTEGER, verified INTEGER, normalised REAL)""")
        self.c.execute(downloads.WRONG_SCHEMA)
        self.f = os.path.join(self.tmp, "lib", "a.flac")
        os.makedirs(os.path.dirname(self.f))
        with open(self.f, "wb") as h:
            h.write(b"x")
        self.c.execute("""INSERT INTO dg_queue (id, album_id, video_id, kind, status, user, file, path, log)
                          VALUES (7,'r','v','track','done','u','@@u\\\\a.flac',?, '[]')""", (self.f,))
        self.c.execute("INSERT INTO dg_files (album_id, video_id, path, verified) VALUES ('r','v',?,NULL)", (self.f,))
        self.c.commit()
        for p in (mock.patch.object(downloads, "trash_dir", lambda p: os.path.join(self.tmp, "Trash")),
                  mock.patch.object(downloads.WORKER, "kick", lambda *a: None),
                  mock.patch.object(downloads.WORKER, "cancel", lambda *a: None)):
            p.start(); self.addCleanup(p.stop)
        os.makedirs(os.path.join(self.tmp, "Trash"))

    def test_no_then_undo_brings_file_back(self):
        out = downloads.act_with_undo(self.c, 7, "reject", {})
        self.assertFalse(os.path.exists(self.f))
        self.assertEqual(os.listdir(os.path.join(self.tmp, "Trash")), ["a.flac"])
        self.assertEqual(self.c.execute("SELECT status FROM dg_queue WHERE id=7").fetchone()[0], "queued")
        self.assertEqual(downloads.undo(self.c, out["undo"]), {"ok": True, "id": 7})
        self.assertTrue(os.path.isfile(self.f))
        self.assertEqual(tuple(self.c.execute("SELECT status, path FROM dg_queue WHERE id=7").fetchone()), ("done", self.f))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_files").fetchone()[0], 1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_wrong").fetchone()[0], 0)

    def test_yes_then_undo(self):
        out = downloads.act_with_undo(self.c, 7, "right", {})
        self.assertIsNone(self.c.execute("SELECT 1 FROM dg_queue WHERE id=7").fetchone())
        self.assertEqual(self.c.execute("SELECT verified FROM dg_files").fetchone()[0], 1)
        downloads.undo(self.c, out["undo"])
        self.assertEqual(self.c.execute("SELECT status FROM dg_queue WHERE id=7").fetchone()[0], "done")
        self.assertIsNone(self.c.execute("SELECT verified FROM dg_files").fetchone()[0])

    def test_too_late(self):
        out = downloads.act_with_undo(self.c, 7, "right", {})
        self.c.execute("UPDATE dg_undo SET at=0"); self.c.commit()
        self.assertIn("error", downloads.undo(self.c, out["undo"]))

    def test_other_actions_have_no_undo(self):
        self.assertNotIn("undo", downloads.act_with_undo(self.c, 7, "retry", {}))

    def test_off_the_list_then_undo(self):
        with mock.patch.object(downloads, "remember_cleared", lambda *a: None):
            out = downloads.act_with_undo(self.c, 7, "clear", {})
        self.assertIsNone(self.c.execute("SELECT 1 FROM dg_queue WHERE id=7").fetchone())
        downloads.undo(self.c, out["undo"])
        self.assertEqual(self.c.execute("SELECT status FROM dg_queue WHERE id=7").fetchone()[0], "done")

    def test_delete_then_undo(self):
        with mock.patch.object(downloads, "remember_cleared", lambda *a: None), \
             mock.patch.object(downloads, "prune_empty", lambda *a: 0), \
             mock.patch.object(downloads, "root_dir", lambda s: self.tmp), \
             mock.patch.dict("sys.modules", {"rekordbox": mock.Mock()}):
            out = downloads.act_with_undo(self.c, 7, "delete", {})
        self.assertFalse(os.path.exists(self.f))
        downloads.undo(self.c, out["undo"])
        self.assertTrue(os.path.isfile(self.f))
        self.assertEqual(self.c.execute("SELECT status FROM dg_queue WHERE id=7").fetchone()[0], "done")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_files").fetchone()[0], 1)

    def test_keep_then_undo(self):
        self.c.execute("UPDATE dg_queue SET status='check' WHERE id=7")
        self.c.execute("CREATE TABLE IF NOT EXISTS dg_kept (sha1 TEXT PRIMARY KEY, name TEXT, album_id TEXT, video_id TEXT, path TEXT, at REAL)")
        self.c.commit()
        with mock.patch.object(downloads, "root_dir", lambda s: os.path.join(self.tmp, "lib2")), \
             mock.patch.object(downloads, "maybe_convert", lambda p, s: (p, None)), \
             mock.patch.object(downloads, "settings", lambda c: {"normalise": False}), \
             mock.patch.dict("sys.modules", {"rekordbox": mock.Mock()}):
            out = downloads.act_with_undo(self.c, 7, "keep_stop", {})
        self.assertNotIn("error", out)
        self.assertFalse(os.path.exists(self.f))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_queue").fetchone()[0], 2)     # the kept file's Done row
        downloads.undo(self.c, out["undo"])
        self.assertTrue(os.path.isfile(self.f))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_queue").fetchone()[0], 1)
        self.assertEqual(tuple(self.c.execute("SELECT status, path FROM dg_queue WHERE id=7").fetchone()), ("check", self.f))


if __name__ == "__main__":
    unittest.main()
