import sqlite3, unittest
from unittest import mock
import digger


class LiveCache(unittest.TestCase):
    def test_second_run_uses_the_cache(self):
        c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        calls = []
        page = {"pagination": {"items": 3, "pages": 1}, "results": [{"id": 1, "title": "A - B", "style": ["Trance", "Ambient"]}]}
        p = {"style": ["Trance", "Ambient"], "style_mode": ["all"], "page": ["1"]}
        with mock.patch.object(digger.API, "get", side_effect=lambda *a, **k: calls.append(a) or page), \
             mock.patch.object(digger, "setting", lambda c, k: "t"):
            try:
                digger.live_search(c, p)
            except sqlite3.OperationalError:
                pass                                    # no albums table here: only the cache matters
            n1 = len(calls)
            try:
                digger.live_search(c, p)
            except sqlite3.OperationalError:
                pass
        self.assertGreater(n1, 0)
        self.assertEqual(len(calls), n1)               # nothing asked of Discogs the second time
        self.assertEqual(c.execute("SELECT COUNT(*) FROM dg_live_cache").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
