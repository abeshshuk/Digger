import unittest
import webinfo


class T(unittest.TestCase):
    def test_same(self):
        self.assertTrue(webinfo.same("Red Axes feat. Abrao", "Sipoor (Original Mix)", "Red Axes", "Sipoor"))
        self.assertFalse(webinfo.same("Red Axes", "Sipoor", "Someone Else", "Sipoor"))
        self.assertFalse(webinfo.same("Red Axes", "Sipoor", "Red Axes", "Other Song"))

    def test_lookup_falls_through_and_stores(self):
        import os, tempfile, paths
        d = tempfile.mkdtemp(); old = paths.data; paths.data = lambda *a: os.path.join(d, *a)
        try:
            import sqlite3
            c = sqlite3.connect(os.path.join(d, "x.db"))
            c.executescript("""CREATE TABLE albums (discogs_release_id TEXT PRIMARY KEY, artist, title, label, catalog_number,
                released_year, cover_image_url, country, format);
                CREATE TABLE styles (id INTEGER PRIMARY KEY, name TEXT UNIQUE); CREATE TABLE album_styles (album_id, style_id, PRIMARY KEY(album_id, style_id));
                INSERT INTO styles (name) VALUES ('Balearic');
                INSERT INTO albums (discogs_release_id, artist, title) VALUES ('web:1', 'A', 'B');""")
            calls = []
            saved = webinfo.FINDERS
            webinfo.FINDERS = [lambda dg, c, t: calls.append(1),
                               lambda dg, c, t: (_ for _ in ()).throw(RuntimeError("down")),
                               lambda dg, c, t: {"src": "Deezer", "url": "u", "cover": "img", "year": 1991, "label": "L", "styles": ["Balearic", "Pop"]}]
            f = webinfo.lookup(None, c, "web:1")
            self.assertEqual(f["src"], "Deezer")
            self.assertEqual(c.execute("SELECT cover_image_url, released_year, label FROM albums").fetchone(), ("img", 1991, "L"))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM album_styles").fetchone()[0], 1)
            self.assertEqual(webinfo.info(c, "web:1")["src"], "Deezer")
            webinfo.FINDERS = [lambda dg, c, t: None]
            webinfo.lookup(None, c, "web:1")
            self.assertEqual(webinfo.info(c, "web:1"), {})
        finally:
            webinfo.FINDERS = saved; paths.data = old
