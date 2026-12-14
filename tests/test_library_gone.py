import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads


class LibraryGone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.c = sqlite3.connect(":memory:")
        self.c.executescript(downloads.SCHEMA)
        self.c.executescript("""CREATE TABLE dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT,
                                bitrate INTEGER, verified INTEGER, normalised REAL);
                                CREATE TABLE albums (discogs_release_id TEXT, artist TEXT, title TEXT);
                                CREATE TABLE dg_video_label (album_id TEXT, video_id TEXT, artist TEXT, title TEXT);
                                CREATE TABLE youtube_videos (id TEXT, title TEXT);""")
        self.here = os.path.join(self.tmp, "here.flac")
        open(self.here, "w").close()
        for aid, p in (("1", self.here), ("2", os.path.join(self.tmp, "gone.flac")), ("3", "/Volumes/NotPluggedIn/x.flac")):
            self.c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES (?, 'v', ?)", (aid, p))
        self.c.execute("INSERT INTO albums VALUES ('2', 'Kerri Chandler', 'Rain')")

    def test_only_really_gone(self):
        out = downloads.library_gone(self.c)
        self.assertEqual([g["album_id"] for g in out["gone"]], ["2"])
        self.assertEqual(out["away"], ["/Volumes/NotPluggedIn"])

    def test_again_queues_it(self):
        with mock.patch.object(downloads, "enqueue") as enq, mock.patch.object(downloads.WORKER, "kick", lambda *a: None):
            downloads.library_gone_fix(self.c, "again", ["2|v"])
        enq.assert_called_once()
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_files WHERE album_id='2'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
