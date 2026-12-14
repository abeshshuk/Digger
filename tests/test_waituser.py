import json, sqlite3, unittest
import downloads


class T(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.execute("CREATE TABLE dg_queue (id INTEGER PRIMARY KEY, status TEXT, not_before REAL, results TEXT, error TEXT, log TEXT, updated REAL)")
        self.c.execute("INSERT INTO dg_queue (id, status, log) VALUES (1, 'notfound', '[]'), (2, 'done', '[]')")

    def test_offline_words(self):
        self.assertTrue(downloads.offline_error("download failed: errored (Failed to establish a direct or indirect connection)"))
        self.assertFalse(downloads.offline_error("cancelled"))

    def test_back_online_requeues_with_that_file(self):
        downloads.wait_for_user(self.c, 1, {"user": "vinylhead", "path": "Music\\\\A - B.flac", "size": 10, "ext": "flac", "bitrate": None})
        downloads.wait_for_user(self.c, 2, {"user": "vinylhead", "path": "x.mp3", "size": 1})
        self.assertEqual(downloads.waiting_for(self.c, 1), ["vinylhead"])
        self.assertEqual(downloads.wait_once(self.c, status=lambda u: "offline"), [])
        self.assertEqual(self.c.execute("SELECT status FROM dg_queue WHERE id=1").fetchone()[0], "notfound")
        self.assertEqual(downloads.wait_once(self.c, status=lambda u: "online"), ["vinylhead"])
        st, res, err = self.c.execute("SELECT status, results, error FROM dg_queue WHERE id=1").fetchone()
        self.assertEqual(st, "queued")
        r = json.loads(res)[0]
        self.assertTrue(r["chosen"]); self.assertEqual(r["path"], "Music\\\\A - B.flac")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM dg_waituser").fetchone()[0], 0)
