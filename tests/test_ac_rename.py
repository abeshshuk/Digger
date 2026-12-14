import json, os, sqlite3, tempfile, unittest
from unittest import mock
import downloads


class AcRename(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.c = sqlite3.connect(":memory:")
        self.c.executescript(downloads.SCHEMA)
        self.c.execute("CREATE TABLE dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT, bitrate INTEGER, verified INTEGER, normalised REAL)")
        self.p = os.path.join(self.tmp, "Wrong Name - Song.mp3")
        open(self.p, "wb").close()
        self.c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('1','v',?)", (self.p,))
        self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status, path, log) VALUES (5,'1','v','track','done',?,'[]')", (self.p,))

    def store(self, score):
        downloads.ac_store(self.c, self.p, {"verdict": "different", "as": {"artist": "Ultra Naté", "title": "Free", "score": score}})

    def test_sure_renames_everything(self):
        self.store(0.97)
        with mock.patch.dict("sys.modules", {"rekordbox": mock.Mock()}):
            out = downloads.ac_rename_sure(self.c)
        self.assertEqual(out["renamed"], 1)
        new = os.path.join(self.tmp, "Ultra Naté - Free.mp3")
        self.assertTrue(os.path.isfile(new))
        self.assertEqual(self.c.execute("SELECT path FROM dg_files").fetchone()[0], new)
        self.assertEqual(self.c.execute("SELECT path FROM dg_queue").fetchone()[0], new)
        self.assertEqual(downloads.ac_get(self.c, new)["ok"], 1)

    def test_unsure_left_alone(self):
        self.store(0.6)
        self.assertEqual(downloads.ac_rename_sure(self.c)["renamed"], 0)
        self.assertTrue(os.path.isfile(self.p))


if __name__ == "__main__":
    unittest.main()
