"""Downloads of tracks you don't like: listed by why, deleted in bulk; rekordbox playlists can hold only liked ones."""
import os, sqlite3, tempfile, unittest
from unittest import mock
import downloads as d, rekordbox
from tests.test_cleared import EXTRA

class Unliked(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        c = self.c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
        c.executescript(d.SCHEMA); d.migrate(c); c.executescript(EXTRA)
        c.executescript("DROP TABLE dg_files; CREATE TABLE dg_files (album_id TEXT, video_id TEXT, position TEXT, path TEXT, format TEXT,"
                        " bitrate INTEGER, verified INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP, lufs REAL, peak REAL,"
                        " bpm REAL, cues TEXT, normalised REAL, khz REAL, PRIMARY KEY (album_id, video_id));")
        c.executescript("CREATE TABLE user_interactions (album_id TEXT, interaction_type TEXT, video_id TEXT);"
                        "CREATE TABLE IF NOT EXISTS album_styles (album_id TEXT, style_id INT);"
                        "CREATE TABLE IF NOT EXISTS styles (id INT, name TEXT);"
                        "ALTER TABLE albums ADD COLUMN label TEXT; ALTER TABLE albums ADD COLUMN released_year INT;")
        for aid, vid in (("1", "a"), ("1", "b"), ("2", "c"), ("3", "d")):
            p = os.path.join(self.dir, f"{vid}.mp3"); open(p, "wb").write(b"x")
            c.execute("INSERT INTO dg_files (album_id, video_id, path) VALUES (?,?,?)", (aid, vid, p))
        c.execute("INSERT INTO user_interactions VALUES ('1','liked','a')")
        c.execute("INSERT INTO user_interactions VALUES ('3','liked','d')")
        with mock.patch.object(d, "settings", return_value={"auto_on_like": False}):
            d.on_like(c, "3", "d", False)                      # unliked now
        c.execute("DELETE FROM user_interactions WHERE video_id='d'")

    def test_listed_by_why(self):
        got = {x["video_id"]: x["why"] for x in d.unliked_files(self.c)}
        self.assertEqual(got, {"d": "unliked", "c": "alone", "b": "release"})

    def test_bulk_delete(self):
        with mock.patch.dict(os.environ, {"HOME": self.dir}), mock.patch("rekordbox.mark_dirty"):
            r = d.delete_downloads(self.c, [{"album_id": "3", "video_id": "d"}, {"album_id": "2", "video_id": "c"}])
        self.assertEqual(r["deleted"], 2)
        self.assertEqual({x["video_id"] for x in d.unliked_files(self.c)}, {"b"})

    def test_playlists_only_liked(self):
        with mock.patch.object(rekordbox, "read_tags", return_value={}):
            xml, n, _ = rekordbox.build(self.c, {"rb_liked_only": True})
        self.assertEqual(n, 4)                                  # the library keeps every file
        self.assertIn('Name="All liked" Type="1" KeyType="0" Entries="1"', xml)
        self.assertIn('Name="Liked" Type="1" KeyType="0" Entries="1"', xml)

if __name__ == "__main__":
    unittest.main()
