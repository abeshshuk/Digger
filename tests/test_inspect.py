"""verify.inspect: upsampled hi-res, padded 24-bit, fake stereo, clipping, crackle and cut edges are found;
a clean stereo file has none of them."""
import os, shutil, subprocess, tempfile, unittest
import numpy as np
import verify

def ff(*a):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *a], check=True)

@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Inspect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = cls.d = tempfile.mkdtemp()
        j = lambda n: os.path.join(d, n)
        ff("-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:a=0.5:s=1", "-f", "lavfi", "-i", "anoisesrc=d=40:c=pink:a=0.5:s=2",
           "-filter_complex", "[0][1]amerge=inputs=2,afade=t=in:d=2,afade=t=out:st=37:d=3", "-ar", "44100", "-c:a", "pcm_s16le", j("good.wav"))
        ff("-i", j("good.wav"), "-ar", "96000", "-c:a", "pcm_s24le", j("up96.wav"))
        ff("-i", j("good.wav"), "-c:a", "pcm_s24le", j("pad24.wav"))
        ff("-i", j("good.wav"), "-af", "volume=20dB", "-c:a", "pcm_s16le", j("clip.wav"))
        ff("-i", j("good.wav"), "-ss", "5", "-t", "25", "-c:a", "pcm_s16le", j("cut.wav"))
        ff("-i", j("good.wav"), "-af", "pan=stereo|c0=c0|c1=c0", "-c:a", "pcm_s16le", j("mono.wav"))
        y = np.frombuffer(subprocess.run(["ffmpeg", "-loglevel", "error", "-i", j("good.wav"), "-f", "s16le", "-"],
                                         capture_output=True).stdout, dtype="<i2").astype(float).reshape(-1, 2) * 0.2
        rng = np.random.default_rng(1)
        for i in rng.integers(44100 * 3, len(y) - 44100 * 4, 1200):
            y[i] += rng.choice([-1, 1]) * 20000
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar", "44100", "-ac", "2", "-i", "-",
                        "-c:a", "pcm_s16le", j("vinyl.wav")], input=np.clip(y, -32767, 32767).astype("<i2").tobytes(), check=True)

    def test_reference_speed(self):
        from unittest import mock
        j = lambda n: os.path.join(self.d, n)
        ff("-i", j("good.wav"), "-af", "asetrate=44100*1.03,aresample=44100", j("fast.wav"))
        bc = lambda a, t: {"id": 7, "url": j("good.wav"), "duration": 40.0}
        with mock.patch.object(verify, "musicbrainz_length", return_value=None):
            same = verify.reference(j("good.wav"), {"artist": "A", "title": "T"}, tempfile.mkdtemp(), bc, log=lambda m: None)
            fast = verify.reference(j("fast.wav"), {"artist": "A", "title": "T"}, tempfile.mkdtemp(), bc, log=lambda m: None)
        self.assertEqual((same["ref"], same["flags"]), ("Bandcamp", {}))
        self.assertEqual(fast["flags"]["speed"], {"pct": 3.0, "vs": "Bandcamp"})

    def r(self, n):
        x = verify.inspect(os.path.join(self.d, n))
        return x["flags"], x["notes"]

    def test_clean(self):
        f, n = self.r("good.wav")
        self.assertEqual(f, {})
        self.assertFalse({"clipped", "crackle", "starts_loud", "ends_loud"} & set(n))

    def test_each_fault(self):
        self.assertIn("upsampled", self.r("up96.wav")[0])
        self.assertEqual(self.r("pad24.wav")[0], {"padded": 16})
        self.assertEqual(self.r("mono.wav")[0], {"mono": True})
        self.assertIn("clipped", self.r("clip.wav")[1])
        self.assertIn("crackle", self.r("vinyl.wav")[1])
        n = self.r("cut.wav")[1]
        self.assertIn("starts_loud", n); self.assertIn("ends_loud", n)

    def test_clipping_only_counts_in_lossless(self):
        j = lambda n: os.path.join(self.d, n)
        ff("-i", j("clip.wav"), "-b:a", "320k", j("clip.mp3"))
        self.assertIn("clipped", self.r("clip.wav")[1])
        self.assertNotIn("clipped", self.r("clip.mp3")[1])
        import downloads as d
        info = {"flags": {}, "notes": {"clipped": 300}}
        red = lambda ref: [x["bad"] for x in d.quality_findings("/x/a.wav", 21, None, info, ref) if "Clips" in x["t"]]
        self.assertEqual(red(None), [False])
        self.assertEqual(red({"ref": "Bandcamp", "flags": {}, "notes": {"vs_plr": 0.2}}), [False])
        self.assertEqual(red({"ref": "Bandcamp", "flags": {}, "notes": {"vs_plr": -3.0}}), [True])

    def test_findings_text(self):
        import downloads as d
        fs = d.quality_findings("/x/a.wav", 16.0, 16.0, {"sr": 96000, "flags": {"upsampled": 22.1}, "notes": {}},
                                {"ref": "Bandcamp", "flags": {"speed": {"pct": 2.5, "vs": "Bandcamp"},
                                                              "length": {"diff": -95, "vs": "the release"}}, "notes": {}})
        t = " | ".join(x["t"] for x in fs)
        for want in ("fake lossless", "upsampled", "2.5% faster than Bandcamp", "1:35 shorter than the release"):
            self.assertIn(want, t)

if __name__ == "__main__":
    unittest.main()
