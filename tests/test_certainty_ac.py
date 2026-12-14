import unittest
import downloads


def row(**k):
    r = {"kind": "track", "status": "done", "path": "/x/a.flac", "album_id": "123", "verify_score": 0.04}
    r.update(k)
    return r


class CertaintyAcoustID(unittest.TestCase):
    def test_no_acoustid_keeps_old_score(self):
        self.assertEqual(downloads.certainty(row(), []), (85, "sounds the same"))

    def test_match_raises_but_keeps_reason(self):
        pct, why = downloads.certainty(row(verify_score=None), [], {"verdict": "match", "as": {"score": 0.9}})
        self.assertGreater(pct, 55)
        self.assertLess(pct, 100)
        self.assertIn("not checked by sound", why)
        self.assertIn("AcoustID agrees", why)

    def test_different_lowers_and_names_it(self):
        pct, why = downloads.certainty(row(), [], {"verdict": "different", "as": {"artist": "A", "title": "B", "score": 0.9}})
        self.assertEqual(pct, 42)
        self.assertIn("AcoustID hears A - B", why)

    def test_different_but_you_said_fine(self):
        pct, why = downloads.certainty(row(), [], {"verdict": "different", "ok": 1, "as": {}})
        self.assertEqual(pct, 85)

    def test_confirmed_wins(self):
        self.assertEqual(downloads.certainty(row(), ["you confirmed it"], {"verdict": "different", "as": {}})[0], 100)

    def test_unknown_or_error_changes_nothing(self):
        for v in ("unknown", "error"):
            self.assertEqual(downloads.certainty(row(), [], {"verdict": v})[0], 85)


if __name__ == "__main__":
    unittest.main()
