"""Tracks got rid of in Finder or rekordbox: found, unliked and taken off Digger's list."""
import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads as d
from tests import test_unliked

class Gone(unittest.TestCase):
    setUp = test_unliked.Unliked.setUp

    def test_finder_and_rekordbox(self):
        c = self.c
        os.remove(os.path.join(self.dir, "a.mp3"))                       # deleted in Finder
        self.assertEqual([x["video_id"] for x in d.gone_check(c)], ["a"])
        keep = [os.path.join(self.dir, "b.mp3"), os.path.join(self.dir, "c.mp3")]
        self.assertEqual(sorted(x["video_id"] for x in d.gone_check(c, keep)), ["d"])   # d not in rekordbox; a is already gone
        with mock.patch("rekordbox.mark_dirty"):
            r = d.forget_files(c, [{"album_id": "1", "video_id": "a"}], unlike=True)
        self.assertEqual(r["done"], 1)
        self.assertIsNone(c.execute("SELECT 1 FROM user_interactions WHERE video_id='a'").fetchone())
        self.assertIsNone(c.execute("SELECT 1 FROM dg_files WHERE video_id='a'").fetchone())
        with mock.patch.dict(os.environ, {"HOME": self.dir}), mock.patch("rekordbox.mark_dirty"):
            d.forget_files(c, [{"album_id": "3", "video_id": "d"}], unlike=True, trash=True)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "d.mp3")))

    def test_unplugged_drive_is_not_deleted(self):
        self.c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('9','z','/Volumes/NotPluggedIn/x.mp3')")
        self.assertNotIn("z", [x["video_id"] for x in d.gone_check(self.c)])

if __name__ == "__main__":
    unittest.main()
