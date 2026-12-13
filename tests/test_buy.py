"""Buy pages: only results whose artist and title both match are listed; searches always come back; cached."""
import json, sqlite3, unittest
from unittest import mock
import buy

BC = {"auto": {"results": [
    {"type": "t", "name": "Monkeywah (Original)", "band_name": "Radical Rob", "item_url_path": "https://rr.bandcamp.com/track/monkeywah"},
    {"type": "t", "name": "Monkey Business", "band_name": "Someone", "item_url_path": "https://x.bandcamp.com/track/mb"}]}}
IT = {"results": [
    {"artistName": "Radical Rob", "trackName": "Monkeywah (Original)", "trackViewUrl": "https://music.apple.com/gb/x", "trackPrice": 0.99, "currency": "GBP"},
    {"artistName": "Other", "trackName": "Monkeywah", "trackViewUrl": "https://music.apple.com/gb/y", "trackPrice": 0.99, "currency": "GBP"}]}

class Resp:
    def __init__(self, d): self.d = d
    def read(self): return json.dumps(self.d).encode()

class Buy(unittest.TestCase):
    def test_find(self):
        c = sqlite3.connect(":memory:"); c.execute(buy.SCHEMA)
        info = {"artist": "Radical Rob", "title": "Monkeywah (Original)", "release": None}
        with mock.patch("bandcamp._req", return_value=json.dumps(BC).encode()), \
                mock.patch("urllib.request.urlopen", return_value=Resp(IT)) as uo:
            r = buy.find(c, "123", "vid", info)
            again = buy.find(c, "123", "vid", info)
        self.assertEqual([(f["store"], f["url"]) for f in r["found"]],
                         [("Bandcamp", "https://rr.bandcamp.com/track/monkeywah"), ("iTunes", "https://music.apple.com/gb/x")])
        self.assertEqual(r["found"][1]["price"], "GBP 0.99")
        self.assertIn("Beatport", [s["store"] for s in r["searches"]])
        self.assertTrue(any("discogs.com/sell/release/123" in s["url"] for s in r["searches"]))
        self.assertEqual(uo.call_count, 1)                  # second time from the cache
        self.assertEqual(again["found"], r["found"])

if __name__ == "__main__":
    unittest.main()
