"""Discogs allows 60 requests a minute: what you're loading goes before background work."""
import threading, time, unittest
from unittest import mock
import digger

class Priority(unittest.TestCase):
    def test_background_waits_for_foreground_and_keeps_a_reserve(self):
        api = digger.Discogs()
        order = []
        def fake_get(url, headers):
            order.append(url); time.sleep(0.2); return {}
        api._get = fake_get
        def bg():
            api.background()
            api.get("/bg")
        api.fg = 1                                  # something you opened is waiting
        t = threading.Thread(target=bg); t.start()
        time.sleep(0.3)
        self.assertEqual(order, [])                 # background held back
        api.fg = 0
        t.join(3)
        self.assertEqual(order, ["https://api.discogs.com/bg"])
        # low on requests: background waits, foreground still goes
        api.remaining, api.last = 5, time.time()
        api.get("/fg")
        self.assertEqual(order[-1], "https://api.discogs.com/fg")
        t = threading.Thread(target=bg, daemon=True); t.start(); time.sleep(0.6)
        self.assertEqual(len(order), 2)

if __name__ == "__main__":
    unittest.main()
