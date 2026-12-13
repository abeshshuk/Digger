"""Someone added you as a friend: their locked copies are queued straight away, without searching again."""
import json, sqlite3, unittest
from unittest import mock
import downloads as d
from tests.test_cleared import EXTRA

class Unlocked(unittest.TestCase):
    def test_queues_their_copies(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        lk = [{"user": "amy", "path": "a\\\\one.mp3", "ext": "mp3", "bitrate": 320},
              {"user": "amy", "path": "a\\\\one.flac", "ext": "flac"},
              {"user": "bob", "path": "b\\\\one.flac", "ext": "flac"}]
        c.execute("INSERT INTO dg_queue (album_id, video_id, kind, status, locked, log) VALUES ('1','v1','track','notfound',?,'[]')", (json.dumps(lk),))
        c.execute("INSERT INTO dg_queue (album_id, video_id, kind, status, locked, log) VALUES ('1','v2','track','done',?,'[]')", (json.dumps(lk),))
        d.mark_wrong(c, {"album_id": "1", "video_id": "v1", "user": "amy", "file": "a\\\\one.flac"})
        with mock.patch.object(d, "WORKER"):
            r = d.unlocked_by(c, "amy")
        self.assertEqual(r["queued"], 1)
        st, res = c.execute("SELECT status, results FROM dg_queue WHERE video_id='v1'").fetchone()
        res = json.loads(res)
        self.assertEqual(st, "queued")
        self.assertEqual((res[0]["user"], res[0]["path"], res[0]["chosen"]), ("amy", "a\\\\one.mp3", True))  # the flac was marked wrong
        self.assertEqual(c.execute("SELECT status FROM dg_queue WHERE video_id='v2'").fetchone()[0], "done")

    def test_lossless_replaces_your_mp3(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        lk = [{"user": "amy", "path": "a\\\\one.mp3", "ext": "mp3", "bitrate": 320},
              {"user": "amy", "path": "a\\\\one.wav", "ext": "wav"}]
        c.execute("""INSERT INTO dg_queue (album_id, video_id, kind, status, locked, path, log)
                     VALUES ('1','v1','track','done',?,'/x/One.mp3','[]')""", (json.dumps(lk),))
        with mock.patch.object(d, "WORKER"):
            self.assertEqual(d.unlocked_by(c, "amy")["queued"], 1)
        j = c.execute("SELECT * FROM dg_queue").fetchone()
        self.assertEqual((j["status"], j["origin"], json.loads(j["results"])[0]["ext"]), ("queued", "better", "wav"))
        self.assertIn("replace: /x/One.mp3", json.loads(j["log"]))

if __name__ == "__main__":
    unittest.main()
