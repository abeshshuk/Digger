import sqlite3, unittest
import downloads as d

EXTRA = ("CREATE TABLE IF NOT EXISTS albums (discogs_release_id TEXT, artist TEXT, title TEXT, cover_image_url TEXT);"
         "CREATE TABLE IF NOT EXISTS dg_video_label (album_id TEXT, video_id TEXT, artist TEXT, title TEXT);"
         "CREATE TABLE IF NOT EXISTS youtube_videos (id TEXT, title TEXT);"
         "CREATE TABLE IF NOT EXISTS dg_files (album_id TEXT, video_id TEXT, path TEXT);")


class Cleared(unittest.TestCase):
    def test_cleared_not_found_and_wrong_stay_on_likes(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        rows = [("1", "v1", "notfound", None), ("1", "v2", "cancelled", "Wrong track - kept in _Kept as x.mp3, stopped looking"),
                ("1", "v3", "cancelled", None), ("1", "v4", "done", None)]
        for a, v, st, err in rows:
            c.execute("INSERT INTO dg_queue (album_id, video_id, kind, status, error) VALUES (?,?,'track',?,?)", (a, v, st, err))
        d.remember_cleared(c, "1=1")
        c.execute("DELETE FROM dg_queue")
        js = d.job_states(c, "1")
        self.assertEqual(js["v1"]["status"], "notfound"); self.assertTrue(js["v1"]["cleared"])
        self.assertEqual(js["v2"]["status"], "wrong")
        self.assertNotIn("v3", js)                    # plain cancels and finished ones aren't kept
        self.assertNotIn("v4", js)
        # queued again: the live entry wins
        c.execute("INSERT INTO dg_queue (album_id, video_id, kind, status) VALUES ('1','v1','track','queued')")
        self.assertEqual(d.job_states(c, "1")["v1"]["status"], "queued")

    def test_cleared_tracks_keep_who_had_them_locked(self):
        import json
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        c.executescript("INSERT INTO albums VALUES ('1','Baby Ford','Beach Bump',NULL);"
                        "INSERT INTO dg_video_label VALUES ('1','v1','Baby Ford','Beach Bump (Full Version)');")
        lk = json.dumps([{"user": "waxwax", "path": "x\\bb.mp3"}])
        c.execute("INSERT INTO dg_queue (album_id, video_id, kind, status, locked) VALUES ('1','v1','track','notfound',?)", (lk,))
        d.remember_cleared(c, "status IN (?)", ("notfound",))
        c.execute("DELETE FROM dg_queue")
        g = d.cleared_locked(c)
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0]["name"], "Baby Ford - Beach Bump (Full Version)")
        self.assertEqual(g[0]["locked"][0]["user"], "waxwax")
        # asking by track key works for cleared ones
        d.note_asked(c, "waxwax", ["1|v1"])
        self.assertTrue(d.asked(c)[0].startswith("waxwax|1|v1|"))
        # downloaded later: off the list
        c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES ('1','v1','/x.mp3')")
        self.assertEqual(d.cleared_locked(c), [])

if __name__ == "__main__":
    unittest.main()
