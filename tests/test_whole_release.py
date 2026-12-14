import sqlite3, unittest
from unittest import mock
import downloads


class WholeRelease(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.executescript(downloads.SCHEMA)
        self.c.executescript("""CREATE TABLE dg_video_state (video_id TEXT PRIMARY KEY, dead INTEGER, dead_reason TEXT, duration REAL);
            CREATE TABLE youtube_videos (id TEXT, title TEXT, url TEXT);
            CREATE TABLE tracks (id INTEGER PRIMARY KEY, album_id TEXT, position TEXT, title TEXT, duration TEXT);
            CREATE TABLE dg_files (album_id TEXT, video_id TEXT, path TEXT);""")
        for p, d in (("A1", "6:40"), ("A2", "7:10"), ("B1", "6:30")):
            self.c.execute("INSERT INTO tracks (album_id, position, duration) VALUES ('9', ?, ?)", (p, d))

    def vid(self, vid, secs, title=""):
        self.c.execute("INSERT INTO dg_video_state VALUES (?,0,NULL,?)", (vid, secs))
        self.c.execute("INSERT INTO youtube_videos VALUES (?,?,'')", (vid, title))

    def test_length_of_the_whole_ep(self):
        self.vid("ep", 20 * 60 + 30)
        self.assertIn("20 min", downloads.whole_release_video(self.c, "9", "ep"))

    def test_one_track_is_not(self):
        self.vid("t", 7 * 60)
        self.assertIsNone(downloads.whole_release_video(self.c, "9", "t"))

    def test_title_says_full_album(self):
        self.vid("fa", 40 * 60, "Artist - Record (Full Album)")
        self.assertTrue(downloads.whole_release_video(self.c, "nolist", "fa"))

    def test_enqueue_gets_the_release(self):
        self.vid("ep", 20 * 60 + 30)
        with mock.patch.object(downloads, "settings", lambda c: {"what": "track"}), mock.patch.object(downloads.WORKER, "kick", lambda: None):
            jid = downloads.enqueue(self.c, "9", "ep", origin="like", kind="track")
        self.assertEqual(self.c.execute("SELECT kind, video_id FROM dg_queue WHERE id=?", (jid,)).fetchone(), ("release", None))


if __name__ == "__main__":
    unittest.main()
