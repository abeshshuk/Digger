"""Two liked uploads of the same track: the second isn't downloaded again."""
import sqlite3, unittest
from unittest import mock
import downloads as d
from tests.test_cleared import EXTRA

class SameTrack(unittest.TestCase):
    def test_skips_second_upload(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE dg_video_label (album_id TEXT, video_id TEXT, artist TEXT, title TEXT, position TEXT, seconds REAL, src TEXT)")
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        c.execute("CREATE TABLE IF NOT EXISTS dg_settings (key TEXT PRIMARY KEY, value TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS youtube_videos (id TEXT PRIMARY KEY, title TEXT)")
        c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('1','a','/x/Stateside - Gonna Make It (Original).wav')")
        c.execute("INSERT INTO youtube_videos VALUES ('b', 'Gonna Make It (Original)')")
        c.execute("INSERT INTO youtube_videos VALUES ('c', 'Gonna Make It (Drop Down Mix)')")
        self.assertTrue(d.same_track_file(c, "1", "b"))
        self.assertIsNone(d.same_track_file(c, "1", "c"))
        with mock.patch.object(d, "WORKER"):
            self.assertIsNone(d.enqueue(c, "1", "b", origin="batch", kind="track"))
            self.assertTrue(d.enqueue(c, "1", "c", origin="batch", kind="track"))

if __name__ == "__main__":
    unittest.main()
