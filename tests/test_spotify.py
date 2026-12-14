import unittest
import spotify


class Spotify(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(spotify.parse("https://open.spotify.com/intl-de/playlist/37i9dQZF1DXcBWIGoYBM5M?si=x"), ("playlist", "37i9dQZF1DXcBWIGoYBM5M"))
        self.assertEqual(spotify.parse("spotify:album:4aawyAB9vmqN3uQ7FjRGTy"), ("album", "4aawyAB9vmqN3uQ7FjRGTy"))
        self.assertIsNone(spotify.parse("https://www.youtube.com/playlist?list=x"))

    def test_titles(self):
        self.assertEqual(spotify.clean_title("Rain - Club Mix"), "Rain (Club Mix)")
        self.assertEqual(spotify.clean_title("Rain - 2011 Remaster"), "Rain")
        self.assertEqual(spotify.clean_title("A - B"), "A - B")
        self.assertEqual(spotify.clean_title("Rain (feat. X) - Dub"), "Rain (feat. X) (Dub)")
