import json, sqlite3, unittest
from unittest import mock
import downloads, slskd_backend


def db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE dg_queue (id INTEGER PRIMARY KEY, album_id TEXT, video_id TEXT, kind TEXT, status TEXT,
                 path TEXT, locked TEXT, log TEXT)""")
    c.execute(downloads.ASKED_SCHEMA)
    lk = [{"user": "vinylhead", "path": "@@a\\Music\\Kerri\\01 Rain.flac", "ext": "flac"},
          {"user": "stranger", "path": "@@b\\X\\02 Rain.flac", "ext": "flac"}]
    c.execute("INSERT INTO dg_queue VALUES (1,'r1','v1','track','notfound',NULL,?,'[]')", (json.dumps(lk),))
    c.execute("INSERT INTO dg_asked VALUES ('vinylhead','r1','v1',?)", (downloads.now(),))
    return c


class UnlockCheck(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(downloads, "cleared_locked", lambda c: [])
        p.start(); self.addCleanup(p.stop)

    def test_only_people_you_asked(self):
        self.assertEqual(downloads.unlock_targets(db()), {"vinylhead": ["@@a\\Music\\Kerri"]})

    def test_still_locked_does_nothing(self):
        c = db()
        with mock.patch.object(downloads, "unlocked_by") as ub:
            r = downloads.unlock_once(c, state=lambda u, f: {f[0]: "locked"}, status=lambda u: "online")
        ub.assert_not_called()
        self.assertEqual(r["vinylhead"]["folders"], {"@@a\\Music\\Kerri": "locked"})
        self.assertIsNone(downloads.unlock_checks(c)[0]["unlocked_at"])

    def test_open_folder_queues_their_copy(self):
        c = db()
        with mock.patch.object(downloads, "unlocked_by", return_value={"got": 1}) as ub:
            r = downloads.unlock_once(c, state=lambda u, f: {f[0]: "open"}, status=lambda u: "online")
        ub.assert_called_once_with(c, "vinylhead")
        self.assertEqual(r["vinylhead"]["queued"], {"got": 1})
        self.assertIsNotNone(downloads.unlock_checks(c)[0]["unlocked_at"])

    def test_offline_is_not_browsed(self):
        def boom(u, f):
            raise AssertionError("browsed an offline user")
        r = downloads.unlock_once(db(), state=boom, status=lambda u: "offline")
        self.assertEqual(r["vinylhead"], {"status": "offline"})


class UnlockState(unittest.TestCase):
    def test_reads_slskd_browse(self):
        answer = {"directories": [{"name": "@@a\\Music\\Kerri", "files": [{"filename": "01 Rain.flac"}]}],
                  "lockedDirectories": [{"name": "@@a\\Music\\Locked", "files": []}]}
        with mock.patch.object(slskd_backend, "api", return_value=answer):
            got = slskd_backend.unlock_state("u", ["@@a\\Music\\Kerri", "@@a/Music/Locked", "@@a\\Nope"])
        self.assertEqual(got, {"@@a\\Music\\Kerri": "open", "@@a/Music/Locked": "locked", "@@a\\Nope": "gone"})

    def test_no_answer(self):
        with mock.patch.object(slskd_backend, "api", return_value=None):
            self.assertIsNone(slskd_backend.unlock_state("u", ["x"]))


if __name__ == "__main__":
    unittest.main()
