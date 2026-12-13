"""A low-quality file from the scan: Trash it; Digger's own downloads are looked for again, not from the same file."""
import json, os, sqlite3, tempfile, unittest
from unittest import mock
import downloads as d
from tests.test_cleared import EXTRA

class QualityReplace(unittest.TestCase):
    def test_trash_and_search(self):
        home = tempfile.mkdtemp()
        ours = os.path.join(home, "A - T.wav"); open(ours, "wb").write(b"x")
        other = os.path.join(home, "Someone else.mp3"); open(other, "wb").write(b"x")
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA); d._quality_table(c)
        c.execute("CREATE TABLE IF NOT EXISTS dg_settings (key TEXT PRIMARY KEY, value TEXT)")
        for p in (ours, other):
            c.execute("INSERT INTO dg_quality (path, khz) VALUES (?, 16)", (p,))
        c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('1','v1',?)", (ours,))
        c.execute("""INSERT INTO dg_queue (album_id, video_id, kind, status, path, user, file)
                     VALUES ('1','v1','track','done',?,'bob','bob\\A - T.wav')""", (ours,))
        with mock.patch.dict(os.environ, {"HOME": home}), mock.patch("rekordbox.mark_dirty"), \
                mock.patch.object(d.WORKER, "kick"):
            r = d.quality_replace(c, [ours, other, "/not/scanned.mp3"])
        self.assertEqual((r["trashed"], r["searching"]), (2, 1))
        self.assertFalse(os.path.exists(ours) or os.path.exists(other))
        j = c.execute("SELECT * FROM dg_queue WHERE status='queued'").fetchone()
        self.assertEqual((j["album_id"], j["video_id"], j["origin"]), ("1", "v1", "better"))
        self.assertIn(f"replace: {ours}", json.loads(j["log"]))
        self.assertEqual(d.wrong_files(c, "1", "v1"), {"bob|bob\\A - T.wav"})
        self.assertEqual(c.execute("SELECT COUNT(*) FROM dg_quality").fetchone()[0], 0)

if __name__ == "__main__":
    unittest.main()


class PruneEmpty(unittest.TestCase):
    def test_folder_with_only_art_goes_too(self):
        home = tempfile.mkdtemp(); root = os.path.join(home, "Digger")
        rel = os.path.join(root, "Artist", "Release (1990)"); os.makedirs(rel)
        keep = os.path.join(root, "Other", "Rel"); os.makedirs(keep); open(os.path.join(keep, "b.wav"), "wb").write(b"x")
        f = os.path.join(rel, "a.wav"); open(f, "wb").write(b"x"); open(os.path.join(rel, "cover.jpg"), "wb").write(b"x")
        open(os.path.join(rel, ".DS_Store"), "wb").write(b"x")
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        c.execute("CREATE TABLE IF NOT EXISTS dg_settings (key TEXT PRIMARY KEY, value TEXT)")
        c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('1','v1',?)", (f,))
        with mock.patch.dict(os.environ, {"HOME": home}), mock.patch("rekordbox.mark_dirty"), \
                mock.patch.object(d, "root_dir", return_value=root):
            self.assertTrue(d.delete_download(c, "1", "v1")["ok"])
        self.assertFalse(os.path.exists(os.path.join(root, "Artist")))      # release folder, then the artist's
        self.assertTrue(os.path.isdir(root) and os.path.isdir(keep))
        self.assertTrue(os.path.isdir(os.path.join(home, ".Trash", "Artist")))


class Sweep(unittest.TestCase):
    def test_empty_folders_go_working_ones_stay(self):
        home = tempfile.mkdtemp(); root = os.path.join(home, "Digger")
        for p in ("Gone/Rel (1990)", "Kept/Rel", ".slskd/x", "_To check", "Art/Only"):
            os.makedirs(os.path.join(root, p))
        open(os.path.join(root, "Kept/Rel/a.wav"), "wb").write(b"x")
        open(os.path.join(root, "Art/Only/cover.jpg"), "wb").write(b"x")
        c = sqlite3.connect(":memory:")
        with mock.patch.dict(os.environ, {"HOME": home}), mock.patch.object(d, "root_dir", return_value=root), \
                mock.patch.object(d, "settings", return_value={}):
            self.assertEqual(d.sweep_empty(c), 2)
        self.assertEqual(sorted(os.listdir(root)), [".slskd", "Kept", "_To check"])
