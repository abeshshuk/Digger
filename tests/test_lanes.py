import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads


class Lanes(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.c = sqlite3.connect(":memory:")
        self.c.executescript(downloads.SCHEMA)
        self.c.execute("CREATE TABLE dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT, bitrate INTEGER, verified INTEGER, normalised REAL, khz REAL)")
        self.mk = lambda *p: (os.makedirs(os.path.dirname(os.path.join(self.root, *p)), exist_ok=True),
                              open(os.path.join(self.root, *p), "wb").close(), os.path.join(self.root, *p))[2]
        self.good = self.mk("Artist", "Rel (1990)", "A - Good.flac")
        self.mk("Artist", "Rel (1990)", "cover.jpg")
        self.bad = self.mk("Other", "Low (1995)", "B - Bad.mp3")
        self.kept = self.mk("Someone", "S - Kept.mp3")
        self.loose = self.mk("Old", "Never queued.mp3")
        self.held = self.mk("_To check", "held.mp3")
        for i, (p, a) in enumerate([(self.good, "1"), (self.bad, "2"), (self.kept, "kept:abc")]):
            self.c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES (?,?,?)", (a, "v", p))
            self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status, path, log) VALUES (?,?,'v','track','done',?,'[]')", (i + 1, a, p))
        self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status, path, log) VALUES (9,'3','v','track','check',?,'[]')", (self.held,))

    def run_sort(self):
        bad = lambda c, p: ["Low quality"] if p.endswith("Bad.mp3") else []
        with mock.patch.object(downloads, "root_dir", lambda s: self.root), mock.patch.object(downloads, "settings", lambda c: {}), mock.patch.object(downloads, "quality_bad", bad), \
                mock.patch.dict("sys.modules", {"rekordbox": mock.Mock()}):
            return downloads.sort_lanes(self.c)

    def path(self, jid):
        return self.c.execute("SELECT path FROM dg_queue WHERE id=?", (jid,)).fetchone()[0]

    def test_sorts_into_lanes_and_paths_follow(self):
        self.assertTrue(self.run_sort()["ok"])
        R = self.root
        self.assertEqual(sorted(n for n in os.listdir(R) if not n.startswith(".")), ["Check", "Could be better", "Done", "Kept"])
        self.assertEqual(self.path(1), os.path.join(R, "Done", "Artist", "Rel (1990)", "A - Good.flac"))
        self.assertTrue(os.path.isfile(os.path.join(R, "Done", "Artist", "Rel (1990)", "cover.jpg")))
        self.assertEqual(self.path(2), os.path.join(R, "Could be better", "Other", "Low (1995)", "B - Bad.mp3"))
        self.assertTrue(os.path.isfile(os.path.join(R, "Could be better", "Other", "Low (1995)", "cover.jpg")) is False)
        self.assertEqual(self.path(3), os.path.join(R, "Kept", "Someone", "S - Kept.mp3"))
        self.assertEqual(self.path(9), os.path.join(R, "Check", "held.mp3"))
        self.assertTrue(os.path.isfile(os.path.join(R, "Done", "Old", "Never queued.mp3")))
        for jid in (1, 2, 3, 9):
            self.assertTrue(os.path.isfile(self.path(jid)))
        files = [r[0] for r in self.c.execute("SELECT path FROM dg_files")]
        self.assertTrue(all(os.path.isfile(p) for p in files))
        self.assertEqual(self.run_sort()["moved"], 0)     # second run: nothing to do

    def test_merges_into_existing_lane(self):
        self.mk("Done", "Artist", "Rel (1990)", "A - Good.flac")       # same name already there
        self.run_sort()
        self.assertEqual(self.path(1), os.path.join(self.root, "Done", "Artist", "Rel (1990)", "A - Good (2).flac"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "Artist")))


if __name__ == "__main__":
    unittest.main()
