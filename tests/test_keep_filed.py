import json, os, sqlite3, tempfile, unittest
from unittest import mock
import downloads


class KeepFiled(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.executescript(downloads.SCHEMA if hasattr(downloads, "SCHEMA") else "")
        self.c.execute("""CREATE TABLE IF NOT EXISTS dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT,
                          format TEXT, bitrate INTEGER, verified INTEGER, normalised REAL)""")
        self.c.execute("CREATE TABLE IF NOT EXISTS dg_kept (sha1 TEXT PRIMARY KEY, name TEXT, album_id TEXT, video_id TEXT, path TEXT, at REAL)")
        for p in (mock.patch.object(downloads, "root_dir", lambda s: self.root),
                  mock.patch.object(downloads, "maybe_convert", lambda p, s: (p, None))):
            p.start(); self.addCleanup(p.stop)
        self.src = os.path.join(self.root, "_To check", "07 - kerri_chandler-rain (1993).mp3")
        os.makedirs(os.path.dirname(self.src))
        open(self.src, "wb").write(b"x" * 100)

    def row(self, **k):
        r = {"path": self.src, "file": "@@u\\x\\07 - kerri_chandler-rain (1993).mp3", "user": "u", "status": "check",
             "album_id": "1", "video_id": "v"}
        r.update(k)
        return r

    def test_named_from_file_name_and_put_in_done(self):
        dest, how = downloads.keep_filed(self.c, self.row(), {"normalise": False}, "abc123")
        self.assertEqual(how, "its file name")
        self.assertTrue(os.path.isfile(dest))
        self.assertFalse(os.path.exists(self.src))
        self.assertNotIn("_Kept", dest)
        self.assertEqual(os.path.basename(dest), "Kerri Chandler - Rain.mp3")
        q = self.c.execute("SELECT status, query, path, album_id FROM dg_queue").fetchone()
        self.assertEqual((q[0], q[1], q[2]), ("done", "Kerri Chandler - Rain", dest))
        self.assertTrue(q[3].startswith("kept:"))
        self.assertEqual(self.c.execute("SELECT path FROM dg_files").fetchone()[0], dest)

    def test_acoustid_name_wins(self):
        downloads.ac_store(self.c, self.src, {"verdict": "different", "as": {"artist": "Ultra Naté", "title": "Free"}})
        dest, how = downloads.keep_filed(self.c, self.row(), {"normalise": False})
        self.assertEqual(how, "AcoustID")
        self.assertEqual(os.path.basename(dest), "Ultra Naté - Free.mp3")
        self.assertIsNotNone(downloads.ac_get(self.c, dest))          # the AcoustID result follows the file


if __name__ == "__main__":
    unittest.main()
