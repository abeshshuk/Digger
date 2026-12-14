"""Delete, from any list: a held file goes to the Trash, a job with nothing is just taken off, files outside
Digger's folder aren't touched."""
import os, sqlite3, tempfile, unittest
import downloads as d


class DeleteJob(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:"); self.c.row_factory = sqlite3.Row
        self.c.executescript(d.SCHEMA); d.migrate(self.c)
        self.root = tempfile.mkdtemp()
        self.trash = tempfile.mkdtemp()
        self._td, self._rd, self._rc = d.trash_dir, d.root_dir, d.remember_cleared
        d.remember_cleared = lambda *a: None          # needs the full library schema
        d.trash_dir = lambda p: self.trash
        d.root_dir = lambda s: self.root

    def tearDown(self):
        d.trash_dir, d.root_dir, d.remember_cleared = self._td, self._rd, self._rc

    def test_held_file_and_plain_job(self):
        held = os.path.join(self.root, d.HOLD_DIR, "x.mp3"); os.makedirs(os.path.dirname(held))
        open(held, "w").write("x")
        self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status, path) VALUES (1,'1','v','track','check',?)", (held,))
        self.c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status) VALUES (2,'1','w','track','notfound')")
        out = d.delete_jobs(self.c, [1, 2, "x", 99])
        self.assertEqual((out["deleted"], out["binned"]), (2, 1))
        self.assertFalse(os.path.exists(held))
        self.assertTrue(os.path.exists(os.path.join(self.trash, "x.mp3")))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_queue").fetchone()[0], 0)

    def test_folder_outside_is_refused(self):
        outside = tempfile.mkdtemp()
        self.c.execute("INSERT INTO dg_queue (id, album_id, kind, status, path) VALUES (3,'1','release','done',?)", (outside,))
        out = d.delete_jobs(self.c, [3])
        self.assertEqual(out["deleted"], 0); self.assertTrue(os.path.isdir(outside))
