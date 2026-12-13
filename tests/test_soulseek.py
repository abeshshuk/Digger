"""What gets shared, how the scan is read from slskd's log, and the one Soulseek status."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ.setdefault("DIGGER_DATA", TMP)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import soulseek  # noqa: E402


class ShareList(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(TMP, "root", "Digger")
        for d in ("root/Digger", "a/Music 2", "b/Music 2", "a/Flacs", "a/Flacs/inner"):
            os.makedirs(os.path.join(TMP, d), exist_ok=True)

    def test_folder_names_that_collide_get_aliases(self):
        s = {"share": True, "share_extra": f"{TMP}/a/Music 2\n{TMP}/b/Music 2"}
        out = soulseek.share_dirs(s, self.root)
        self.assertIn(f"[Music 2 (a)]{TMP}/a/Music 2", out)
        self.assertIn(f"[Music 2 (b)]{TMP}/b/Music 2", out)

    def test_working_folders_never_shared(self):
        out = soulseek.share_dirs({"share": True, "share_extra": ""}, self.root)
        for x in (".slskd", ".staging", "_To check"):
            self.assertIn("!" + os.path.join(self.root, x), out)

    def test_missing_nested_and_repeated_folders(self):
        s = {"share": True, "share_extra": f"{TMP}/a/Flacs\n{TMP}/a/Flacs/inner\n{TMP}/a/Flacs\n{TMP}/gone"}
        out = [d for d in soulseek.share_dirs(s, self.root) if not d.startswith("!")]
        self.assertEqual(out, [self.root, f"{TMP}/a/Flacs"])

    def test_sharing_off(self):
        self.assertEqual(soulseek.share_dirs({"share": False}, self.root), [])

    def test_unmounted_drive_counts_as_missing(self):
        with mock.patch("os.path.ismount", return_value=False):
            self.assertFalse(soulseek._present("/Volumes/SFX/Music 4"))


class ScanProgress(unittest.TestCase):
    def log(self, text):
        with open(soulseek.paths.data("slskd.log"), "w") as f:
            f.write(text)

    def test_reads_percentage(self):
        self.log("[x] Enumerating shared directories\n[x] Scanned 41% of shared directories. Found 5302 files so far.\n")
        self.assertEqual(soulseek.scan_progress(), 41)

    def test_finished(self):
        self.log("[x] Scanned 100% of shared directories.\n[x] Shares scanned successfully. Found 3390 directories\n")
        self.assertIsNone(soulseek.scan_progress())

    def test_just_started(self):
        self.log("[x] Shares scanned successfully.\n[x] Starting shared file scan\n")
        self.assertEqual(soulseek.scan_progress(), 0)


class Status(unittest.TestCase):
    def setUp(self):
        soulseek._cache.update(at=0, val=None, shares_at=0, shares=None)
        soulseek._cache.pop("good", None)
        soulseek.ERROR["text"] = None
        open(soulseek.paths.data("slskd.log"), "w").close()

    def state(self, conf, st, server, shares=(1000, 50, False)):
        st = dict(st, at=time.time())
        with mock.patch.object(soulseek, "_read", side_effect=lambda p: conf if p == soulseek.CONF else st), \
             mock.patch.object(soulseek.sb, "api", side_effect=lambda m, p, **k: server if p == "/server" else {}), \
             mock.patch.object(soulseek, "_share_counts", return_value=shares):
            soulseek._cache["at"] = 0
            return soulseek.status()

    def test_online(self):
        v = self.state({"want": True, "env": {"SLSKD_SHARED_DIR": "/x/Digger"}}, {"running": True}, {"isLoggedIn": True})
        self.assertEqual(v["state"], "online")
        self.assertEqual(v["files"], 1000)

    def test_app_open(self):
        v = self.state({"want": True}, {"running": False, "app_open": True}, {})
        self.assertEqual(v["state"], "app")

    def test_disconnected(self):
        v = self.state({"want": False}, {"running": False}, {})
        self.assertEqual(v["state"], "off")

    def test_slow_answer_keeps_sharing(self):
        """slskd too busy to answer must not flip you to 'not sharing'."""
        conf = {"want": True, "env": {"SLSKD_SHARED_DIR": "/x/Digger"}}
        self.assertEqual(self.state(conf, {"running": True}, {"isLoggedIn": True})["state"], "online")
        self.assertEqual(self.state(conf, {"running": True}, {})["state"], "online")

    def test_logged_out_is_not_sharing(self):
        conf = {"want": True, "env": {"SLSKD_SHARED_DIR": "/x/Digger"}}
        self.assertNotEqual(self.state(conf, {"running": True}, {"isLoggedIn": False})["state"], "online")


if __name__ == "__main__":
    unittest.main()
