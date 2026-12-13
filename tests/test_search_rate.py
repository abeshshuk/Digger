"""The Soulseek server bans you for 30 minutes for searching too fast or repeating a search: Digger spaces its
searches and reuses an answer for the same words."""
import unittest
from unittest import mock
import downloads as d
import slskd_backend as sb

class SearchRate(unittest.TestCase):
    def test_same_words_are_not_searched_twice(self):
        sb._RECENT.clear()
        with mock.patch.object(sb, "_search", return_value=([{"user": "a"}], [])) as m:
            sb.search("artist=Baldo, album=Ride The Night")
            sb.search("Baldo  ride the night")             # same words, other form
            self.assertEqual(m.call_count, 1)

    def test_searches_are_spaced_and_capped(self):
        clock = [1000.0]
        rl = d.RateLimit()
        slept = []
        with mock.patch.object(d, "now", side_effect=lambda: clock[0]), \
             mock.patch.object(d.time, "sleep", side_effect=lambda x: (slept.append(x), clock.__setitem__(0, clock[0] + x))):
            for _ in range(16):
                rl.wait(15, 300)
        self.assertTrue(all(b - a >= 10 for a, b in zip(rl.times, rl.times[1:])))
        self.assertLessEqual(len([x for x in rl.times if x > clock[0] - 300]), 15)

if __name__ == "__main__":
    unittest.main()
