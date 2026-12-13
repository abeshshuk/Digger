"""Scanning a folder: a WAV that only reaches 16 kHz (made from an MP3) is listed; a full-band one isn't."""
import os, shutil, sqlite3, subprocess, tempfile, time, unittest
import downloads as d

@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Quality(unittest.TestCase):
    def test_finds_low_files(self):
        root = tempfile.mkdtemp()
        full = os.path.join(root, "full.wav"); low = os.path.join(root, "sub", "low.wav"); os.makedirs(os.path.dirname(low))
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "anoisesrc=d=60:c=pink:a=0.3", "-ar", "44100", full], check=True)
        mp3 = os.path.join(root, "x.mp3.tmp")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-i", full, "-b:a", "320k", "-f", "mp3", mp3], check=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "mp3", "-i", mp3, low], check=True)   # a WAV made from a 320
        db = os.path.join(root, "q.db")
        connect = lambda: sqlite3.connect(db, check_same_thread=False)
        c0 = connect(); c0.executescript(d.SCHEMA); d.migrate(c0); c0.close()
        self.assertEqual(d.quality_scan(connect, root), {"ok": True})
        for _ in range(120):
            if not d.QSCAN["running"]:
                break
            time.sleep(0.5)
        r = d.quality_report(connect(), root)
        self.assertEqual(r["measured"], 2)
        self.assertEqual([x["path"] for x in r["low"] if x["bad"]], [low])
        self.assertEqual((r["low"][0]["kind"], r["low"][0]["why"]), ("lossless", "fake"))

if __name__ == "__main__":
    unittest.main()
