import json, sqlite3, unittest
import downloads as d

class Wrong(unittest.TestCase):
    def test_marked_wrong_outlives_the_job(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE dg_queue (id INTEGER PRIMARY KEY, album_id TEXT, video_id TEXT, log TEXT)")
        c.execute("INSERT INTO dg_queue VALUES (1,'a1','v1',?)", (json.dumps(["rejected olduser: x\\old.flac"]),))
        d._wrong_table(c)                               # old logs are picked up when Digger starts
        self.assertEqual(d.wrong_files(c, "a1", "v1"), {"olduser|x\\old.flac"})
        r = {"album_id": "a1", "video_id": "v1", "user": "bob", "file": "Music\\Bob\\01 track.mp3"}
        d.mark_wrong(c, r)
        c.execute("DELETE FROM dg_queue")                     # cleared from the list
        w = d.wrong_files(c, "a1", "v1")
        self.assertIn("bob|Music\\Bob\\01 track.mp3", w)
        self.assertEqual(d.wrong_files(c, "a1", "v2"), set())  # only for that track
        # and the search rules skip it
        s = {"quality": "any", "formats": [], "user_daily_cap": 99}
        cand = {"user": "bob", "path": "Music\\Bob\\01 track.mp3", "length": None, "ext": "mp3", "bitrate": 320}
        self.assertEqual(d.allowed(cand, {"artist": "x", "title": "y"}, s, 1, {}, set(), w), "rejected before")

if __name__ == "__main__":
    unittest.main()
