import os, tempfile, unittest
import paths, webdig
from progweb import db as pdb


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = paths.data
        paths.data = lambda *a: os.path.join(self.d, *a)

    def tearDown(self):
        paths.data = self.old

    def mix(self, c, sid, djs, tracks):
        pdb.add_mix(c, "mixesdb", sid, "u", sid, "2020", djs, [{"artist": a, "title": t, "version": None, "label": None} for a, t in tracks])

    def test_rank_finds_dj_sharing_seed_records(self):
        c = webdig.con()
        common = [("A", "One"), ("B", "Two"), ("C", "Three"), ("D", "Four")]
        self.mix(c, "1", ["Seed One"], common + [("X", "x1")])
        self.mix(c, "2", ["Seed Two"], common + [("Y", "y1")])
        self.mix(c, "3", ["Other"], common + [("Z", "z1"), ("Q", "q")])
        self.mix(c, "4", ["Stranger"], [("M", "m%d" % i) for i in range(8)])
        r = webdig.rank(c, ["Seed One", "Seed Two"])
        names = [d["name"] for d in r["djs"]]
        self.assertIn("Other", names)
        self.assertNotIn("Stranger", names)
        titles = {x["title"] for x in r["records"]}
        self.assertTrue({"One", "Two"} <= titles)
        webdig.set_blocked("Other", True)
        self.assertNotIn("Other", [d["name"] for d in webdig.rank(c, ["Seed One", "Seed Two"])["djs"]])

    def test_dj_and_record_views_offline(self):
        c = webdig.con()
        self.mix(c, "1", ["Seed One"], [("A", "One"), ("B", "Two"), ("C", "Three")])
        self.mix(c, "2", ["Other"], [("A", "One")])
        c.close()
        d = webdig.dj("Seed One", live=False)
        self.assertEqual(len(d["records"]), 3)
        self.assertEqual([r for r in d["records"] if r["title"] == "One"][0]["others"], 1)
        r = webdig.record("A", "One", live=False)
        self.assertEqual({x["name"] for x in r["djs"]}, {"Seed One", "Other"})


class FirstScan(unittest.TestCase):
    def test_import_once(self):
        d = tempfile.mkdtemp(); old = paths.data; paths.data = lambda *a: os.path.join(d, *a)
        try:
            open(os.path.join(d, "web_tracks.csv"), "w").write("artist,title,version,label,web_score,djs,played_by\nA,One,,L - 1,3.5,2,Baldo; X\nB,Two,,,1,1,Y\n")
            open(os.path.join(d, "web_djs.csv"), "w").write("rank,name,status,score,shared,total,affinity,anti,seeds,top shared\n1,X,new,9.5,10,20,0.5,0,Baldo; Midland,A – One | B – Two\n")
            self.assertEqual(webdig.import_first_scan(d), 1)
            self.assertIsNone(webdig.import_first_scan(d))
            r = webdig.get_run(webdig.runs()[0]["id"])
            self.assertEqual(r["records"][0]["players"], ["Baldo", "X"]); self.assertEqual(r["djs"][0]["seeds"], ["Baldo", "Midland"])
        finally:
            paths.data = old


class SeedRecords(T):
    def test_records_more_seeds_first(self):
        c = webdig.con()
        self.mix(c, "1", ["S1"], [("A", "One"), ("B", "Two")])
        self.mix(c, "2", ["S1"], [("B", "Two")])
        self.mix(c, "3", ["S2"], [("A", "One"), ("C", "Three")])
        recs, found = webdig.seed_records(c, ["S1", "S2", "Nobody"])
        self.assertEqual(found, ["S1", "S2"])
        self.assertEqual([r["title"] for r in recs], ["One", "Two", "Three"])
        self.assertEqual(recs[1]["plays"], 2)
