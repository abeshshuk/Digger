import json, os, sqlite3, tempfile, unittest
import djweb, imports


class FakeAPI:
    def __init__(self, res): self.res, self.calls = res, []
    def background(self, on=True): pass
    def get(self, path, params=None, token=None):
        self.calls.append(params)
        return {"results": self.res.get(params.get("catno") or params.get("track") or "", [])}


class Dig:
    def __init__(self, api): self.API = api
    def setting(self, c, k): return ""


class T(unittest.TestCase):
    def test_pick_prefers_catno_and_vinyl(self):
        r = {"artist": "Eden Burns", "title": "Free Your Mind", "label": "Public Possession - PP082"}
        res = [{"id": 1, "title": "Eden Burns - Free Your Mind", "label": ["Other"], "catno": "X1", "format": ["File"], "year": "2019"},
               {"id": 2, "title": "Eden Burns - Free Your Mind", "label": ["Public Possession"], "catno": "PP 082", "format": ["Vinyl"], "year": "2019"},
               {"id": 3, "title": "Someone Else - Thing", "label": ["Public Possession"], "catno": "PP082", "format": ["Vinyl"]}]
        self.assertEqual(djweb.pick(r, res)["id"], 2)

    def test_run_adds_sources(self):
        d = tempfile.mkdtemp()
        db = os.path.join(d, "t.db")
        def connect():
            c = sqlite3.connect(db); return c
        c = connect()
        c.executescript("""CREATE TABLE albums (discogs_release_id TEXT PRIMARY KEY, artist, title, label, catalog_number, format, released_year, cover_image_url);
            CREATE TABLE dg_release_meta (album_id TEXT PRIMARY KEY, origin, details_at);
            CREATE TABLE dg_sources (id INTEGER PRIMARY KEY AUTOINCREMENT, kind, ref, name, status, total INTEGER DEFAULT 0, done INTEGER DEFAULT 0, error, created_at);
            CREATE TABLE dg_release_sources (album_id, source_id, PRIMARY KEY(album_id, source_id));""")
        c.commit(); c.close()
        rows = [{"artist": "A", "title": "T%d" % i, "label": "L - C%d" % i, "weight": 1, "played_by": "DJ One; DJ Two"} for i in range(20)]
        f = os.path.join(d, "records.json"); json.dump({"rows": rows}, open(f, "w"))
        res = {"C%d" % i: [{"id": 100 + i, "title": "A - Rel %d" % i, "label": ["L"], "catno": "C%d" % i, "format": ["Vinyl"], "year": "1999"}] for i in range(19)}
        old = djweb.FILE; djweb.FILE = f
        try:
            api = FakeAPI(res)
            djweb.run(connect, Dig(api))
            c = connect()
            srcs = dict(c.execute("SELECT ref, (SELECT COUNT(*) FROM dg_release_sources WHERE source_id=dg_sources.id) FROM dg_sources"))
            self.assertEqual(srcs["top"], 19)
            self.assertEqual(srcs["dj:DJ One"], 19)
            n = len(api.calls)
            djweb.run(connect, Dig(api))        # second run: no new lookups
            self.assertEqual(len(api.calls), n)
        finally:
            djweb.FILE = old


class Names(unittest.TestCase):
    def test_first_artist_and_base_title(self):
        self.assertEqual(djweb.first_artist("Red Axes feat. Abrao (2)"), "Red Axes")
        self.assertEqual(djweb.first_artist("Lindstrøm & Prins Thomas"), "Lindstrøm")
        self.assertEqual(djweb.base_title("Sipoor (Original Mix)"), "Sipoor")
