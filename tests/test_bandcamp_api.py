"""Bandcamp album pages turn Digger away, so a release's tracks come from Bandcamp's app API."""
import sqlite3, unittest
from unittest import mock
import bandcamp as bc

D = {"title": "Selection Part Five", "tralbum_artist": "Framewerk", "art_id": 123, "label": "Framewerk Records",
     "release_date": 1700000000, "tags": [{"name": "house"}, {"name": "deep house"}], "band": {"name": "Framewerk"},
     "tracks": [{"track_id": 11, "title": "One", "track_num": 1, "duration": 300.5, "band_name": "Framewerk",
                 "streaming_url": {"mp3-128": "https://bandcamp.com/stream_redirect?x"}, "is_streamable": True,
                 "track_url": "https://framewerk.bandcamp.com/track/one"}]}

class BandcampApi(unittest.TestCase):
    def test_release_loads_from_the_app_api(self):
        c = sqlite3.connect(":memory:")
        c.executescript("""CREATE TABLE albums (discogs_release_id TEXT PRIMARY KEY, artist TEXT, title TEXT, label TEXT,
                             released_year INT, cover_image_url TEXT, format TEXT, country TEXT);
                           CREATE TABLE youtube_videos (id TEXT PRIMARY KEY, title TEXT, url TEXT);
                           CREATE TABLE album_videos (album_id TEXT, video_id TEXT, order_index INT, UNIQUE(album_id, video_id));
                           CREATE TABLE dg_video_label (album_id TEXT, video_id TEXT, artist TEXT, title TEXT, position TEXT,
                             seconds INT, source TEXT, PRIMARY KEY (album_id, video_id));
                           CREATE TABLE dg_video_state (video_id TEXT PRIMARY KEY, dead INT, dead_reason TEXT);
                           CREATE TABLE dg_release_meta (album_id TEXT PRIMARY KEY, details_at TEXT, has_videos INT, origin TEXT);
                           INSERT INTO albums (discogs_release_id, artist, title) VALUES ('bc:a99', 'Framewerk', 'x');""")
        bc._schema(c)
        c.execute("INSERT INTO dg_bc_album (album_id, url, band_id) VALUES ('bc:a99','https://framewerk.bandcamp.com/album/x', 5)")
        import json
        with mock.patch.object(bc, "_req", return_value=json.dumps(D).encode()) as g, mock.patch.object(bc, "_album_page") as page:
            bc.refresh(c, "bc:a99", force=True)
        self.assertEqual(g.call_args[0][1], {"band_id": 5, "tralbum_id": 99, "tralbum_type": "a"})
        page.assert_not_called()
        self.assertEqual(c.execute("SELECT video_id FROM album_videos").fetchall(), [("bc:11",)])
        self.assertEqual(c.execute("SELECT label, released_year FROM albums").fetchone(), ("Framewerk Records", 2023))
        self.assertIn("11", bc.STREAMS)

    def test_stream_redirect_is_followed_to_bcbits(self):
        import urllib.error, email.message
        hdr = email.message.Message(); hdr["Location"] = "https://t4.bcbits.com/stream/abc/mp3-128/1?p=0"
        err = urllib.error.HTTPError("u", 302, "Found", hdr, None)
        opener = mock.Mock(); opener.open.side_effect = err
        with mock.patch("urllib.request.build_opener", return_value=opener):
            self.assertEqual(bc._resolve("https://bandcamp.com/stream_redirect?enc=mp3-128&track_id=1"),
                             "https://t4.bcbits.com/stream/abc/mp3-128/1?p=0")
        self.assertEqual(bc._resolve("https://t4.bcbits.com/x"), "https://t4.bcbits.com/x")

if __name__ == "__main__":
    unittest.main()
