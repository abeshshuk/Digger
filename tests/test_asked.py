import sqlite3, unittest
import downloads as d

class Asked(unittest.TestCase):
    def test_asked_tracks_are_remembered_per_person(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c)
        c.execute("INSERT INTO dg_queue (id, album_id, video_id, kind, status) VALUES (5,'1','v1','track','notfound')")
        d.note_asked(c, "bob", [5, 99])               # 99 doesn't exist: ignored
        a = d.asked(c)
        self.assertEqual(len(a), 1)
        self.assertTrue(a[0].startswith("bob|1|v1|"))

if __name__ == "__main__":
    unittest.main()
