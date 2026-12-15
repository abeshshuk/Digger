import unittest
import bandcamp

PAGE = '''<p class="section-title">Vive La Musique recommends:</p><ul class="horizontal">
<li class="recommended-album footer-ar" id="id-1" data-albumtitle="Pinheiro edits" data-albumid="1270741932" data-artist="Kampana" data-artistid="888575933">
<img class="album-art" src="https://f4.bcbits.com/img/a55810339_1x1_120.jpg"><a class="album-link" href="https://kampana.bandcamp.com/album/pinheiro-edits?from=x">x</a></li></ul>
<ul><li class="recommended-album footer-cc" data-albumtitle="TAKEN AWAY" data-albumid="1786920669" data-artist="Moodymann" data-artistid="506389692">
<img class="album-art" src="https://f4.bcbits.com/img/a1_1x1_120.jpg"><a class="album-link" href="https://moodymann.bandcamp.com/album/taken-away?from=y">x</a>
<p class="supporters-text">supported by 36 fans who also own it</p></li>
<li class="recommended-album footer-cc" data-albumtitle="Psychemagik Archive 2009-2017" data-albumid="4057638098" data-artist="Psychemagik" data-artistid="922632802">
<img class="album-art" src="https://f4.bcbits.com/img/a2_1x1_120.jpg"><a class="album-link" href="https://psychemagik.bandcamp.com/album/psychemagik-archive-2009-2017?from=z">x</a>
<p class="supporters-text">supported by 47 fans who also own it</p></li>
<li class="recommended-album footer-bcw" data-albumtitle="Nyako" data-albumid="3099423709" data-artist="Makadem &amp; Behr" data-artistid="2557328279">
<a class="album-link" href="https://makadembehr.bandcamp.com/album/nyako?from=w">x</a></li></ul>'''


class AlsoBought(unittest.TestCase):
    def test_parse_and_order(self):
        got = bandcamp._also_from_page(PAGE)
        self.assertEqual([g[2] for g in got], ["Psychemagik", "Moodymann", "Kampana", "Makadem & Behr"])
        self.assertEqual(got[0][4], "https://psychemagik.bandcamp.com/album/psychemagik-archive-2009-2017")
        self.assertEqual(got[0][6], 47)
        self.assertEqual(got[0][5], "https://f4.bcbits.com/img/a2_9.jpg")


if __name__ == "__main__":
    unittest.main()
