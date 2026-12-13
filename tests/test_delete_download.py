"""Deleting a download: the file goes to the Trash and the track counts as not downloaded."""
import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads as d
from tests.test_cleared import EXTRA

class DeleteDownload(unittest.TestCase):
    def test_moves_to_trash_and_forgets(self):
        home = tempfile.mkdtemp()
        f = os.path.join(home, "Artist - Track.flac"); open(f, "wb").write(b"x")
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('1','v1',?)", (f,))
        c.execute("INSERT INTO dg_queue (album_id, video_id, kind, status, path) VALUES ('1','v1','track','done',?)", (f,))
        with mock.patch.dict(os.environ, {"HOME": home}), mock.patch("rekordbox.mark_dirty") as rb:
            r = d.delete_download(c, "1", "v1")
        self.assertEqual(r, {"ok": True, "trashed": 1})
        self.assertFalse(os.path.exists(f))
        self.assertTrue(os.path.exists(os.path.join(home, ".Trash", "Artist - Track.flac")))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM dg_files").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT status FROM dg_queue").fetchone()[0], "cancelled")
        rb.assert_called_once()
        self.assertIn("error", d.delete_download(c, "1", "v1"))

    def test_external_drive_uses_its_own_trash(self):
        with mock.patch("os.path.isdir", return_value=True), mock.patch("os.makedirs") as mk, mock.patch("os.getuid", return_value=501):
            self.assertEqual(d.trash_dir("/Volumes/SSD 3/Soulseek/Digger/a.wav"), "/Volumes/SSD 3/.Trashes/501")
        mk.assert_called_once()

if __name__ == "__main__":
    unittest.main()
