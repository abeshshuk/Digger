import json, os, sqlite3, tempfile, unittest
import acoustid_check as ac
import official


class Judge(unittest.TestCase):
    def test_match_and_mix_names(self):
        recs = [{"title": "Rain (Club Mix)", "artist": "Kerri Chandler", "score": 0.9}]
        self.assertEqual(ac.judge(recs, [("Kerri Chandler", "Rain", "Discogs")])["verdict"], "match")

    def test_named_differently(self):
        recs = [{"title": "Sunshine", "artist": "Someone Else", "score": 0.95}]
        r = ac.judge(recs, [("Kerri Chandler", "Rain", "Discogs")])
        self.assertEqual(r["verdict"], "different"); self.assertEqual(r["as"]["title"], "Sunshine")

    def test_shop_name_rescues(self):
        recs = [{"title": "Bar A Thym", "artist": "Kerri Chandler", "score": 0.9}]
        names_ = [("Kerri Chandler", "Bar-A-Thym (Original Mix)", "Beatport")]
        self.assertEqual(ac.judge(recs, names_)["verdict"], "match")

    def test_unknown(self):
        self.assertEqual(ac.judge([], [("a", "b", "x")])["verdict"], "unknown")


class Official(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")

    def test_filters_and_orders(self):
        def fake(artist, title):
            return [{"src": "Beatport", "artist": "Kerri Chandler", "title": "Rain", "mix": "Original Mix", "seconds": 412, "url": "u"},
                    {"src": "Beatport", "artist": "Kerri Chandler", "title": "Rain", "mix": "Dub", "seconds": 390, "url": "u"},
                    {"src": "Beatport", "artist": "Other", "title": "Snow", "mix": "", "seconds": 100, "url": "u"}]
        fake.__name__ = "beatport"
        got = official.lookup(self.c, "Kerri Chandler", "Rain", "Dub", shops=[fake])
        self.assertEqual([g["mix"] for g in got], ["Dub", "Original Mix"])
        # cached: a broken shop isn't asked again within 30 days
        def broken(a, t):
            raise RuntimeError("x")
        self.assertEqual(len(official.lookup(self.c, "Kerri Chandler", "Rain", "", shops=[broken])), 2)

    def test_length_rescue(self):
        import downloads
        orig = official.lengths
        official.lengths = lambda c, info: [(410, "Beatport")]
        orig_fs = downloads.file_seconds
        downloads.file_seconds = lambda p: 411
        try:
            s = dict(downloads.DEFAULTS)
            info = {"seconds": 300, "dead": False}
            self.assertIsNotNone(downloads.length_problem("x", dict(info), s))
            i2 = dict(info)
            self.assertIsNone(downloads.length_problem("x", i2, s, self.c))
            self.assertIn("Beatport", i2["length_note"])
        finally:
            official.lengths, downloads.file_seconds = orig, orig_fs
