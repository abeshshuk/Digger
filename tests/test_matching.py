"""Matching, checked against what really happened: for every track Digger downloaded (and you kept), the file it
picked must still pass the name rules, and the version ranking must still put it at or near the top against
the files you rejected for the same track."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import downloads  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "history.json")       # made from your own library by make_fixtures.py
HISTORY = json.load(open(FIXTURE, encoding="utf-8")) if os.path.exists(FIXTURE) else []
S = dict(downloads.DEFAULTS, quality="any", formats=[], user_daily_cap=10 ** 6)


def cand(f):
    path = f["path"]
    return {"user": f["user"], "path": path, "ext": os.path.splitext(path.replace("\\", "/"))[1].lower().lstrip("."),
            "bitrate": None, "length": None, "size": None}


@unittest.skipUnless(HISTORY, "no download history yet (run tests/make_fixtures.py on a copy of digger.db)")
class Matching(unittest.TestCase):
    def test_names_still_match(self):
        """The file Digger picked (and you kept) still passes the name and version rules."""
        fails = []
        for h in HISTORY:
            if h["status"] != "done":
                continue
            why = downloads.allowed(cand(h["picked"]), dict(h["info"], dead=True), S, h.get("step") or S["max_step"], {}, set(), set())
            if why:
                fails.append((h["id"], why, h["info"]["title"], h["picked"]["path"][-70:]))
        done = sum(1 for h in HISTORY if h["status"] == "done")
        rate = 1 - len(fails) / max(done, 1)
        self.assertGreaterEqual(rate, MIN_NAME_RATE, "\n".join(map(str, fails[:25])))

    def test_mix_closeness_prefers_kept(self):
        """Where you rejected other files for a track, the version Digger kept scores at least as close
        to the wanted mix as most of them."""
        better = total = 0
        for h in HISTORY:
            if h["status"] != "done" or not h["rejected"]:
                continue
            k = downloads.mix_closeness(h["picked"]["path"], h["info"])
            for r in h["rejected"]:
                total += 1
                better += downloads.mix_closeness(r["path"], h["info"]) <= k
        self.assertGreaterEqual(better / max(total, 1), MIN_MIX_RATE)


class LooseSearches(unittest.TestCase):
    """Searches past step 3 only use the title, so the file must also name the artist, label or release."""
    def check(self, artist, title, path, release=None):
        base, mix = downloads.names.base_mix(title)
        info = {"artist": artist, "title": title, "base": base.strip(), "mix": mix.strip(), "seconds": None, "dead": True,
                "release": release or base, "label": "", "remixers": [], "vocalists": []}
        return downloads.allowed(cand({"user": "u", "path": path}), info, S, 6, {}, set(), set())

    def test_self_titled_tracks_pass(self):
        self.assertIsNone(self.check("Deep Forest", "Deep Forest (Flying Away Mix)",
                                     "Normal\\Deep Forest - Deeper Deep Forest\\05 - Deep Forest (Flying Away mix).flac"))
        self.assertIsNone(self.check("Solar Plexus", "Solar Plexus", "radio\\08. Solar Plexus - Solar Plexus.wav",
                                     "Submerged / Solar Plexus"))

    def test_same_title_other_artist_is_refused(self):
        self.assertEqual(self.check("Fathers Of Sound", "Water (Main Vocal Mix)", "Pop\\Martika - Water (Main Vocal Mix).mp3"),
                         "no artist/label/release clue")


# today's figures (10 Dec 2026, 584 tracks): a change that makes matching worse fails these
MIN_NAME_RATE = 0.99       # all 557 pass at the search step they were found on
MIN_MIX_RATE = 0.96        # 123 of 127

if __name__ == "__main__":
    unittest.main()
