"""The background sharing service, run for real with a stand-in for slskd (a script that just waits)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SERVICE = os.path.join(os.path.dirname(HERE), "slskd_service.py")


def wait_for(cond, secs=15):
    t = time.time()
    while time.time() - t < secs:
        if cond():
            return True
        time.sleep(0.3)
    return False


@unittest.skipIf(sys.platform == "win32", "needs pgrep/pkill")
class Service(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.exe = os.path.join(self.d, "fake-slskd")
        with open(self.exe, "w") as f:
            f.write("#!/bin/sh\necho \"started $SLSKD_SHARED_DIR\"\nexec sleep 600\n")
        os.chmod(self.exe, 0o755)
        self.conf(want=True, shares="/a")
        self.svc = subprocess.Popen([sys.executable, SERVICE, self.d], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def tearDown(self):
        self.svc.terminate()
        self.svc.wait(30)
        subprocess.run(["pkill", "-f", self.exe])

    def conf(self, want=True, shares="/a"):
        cfg = {"want": want, "exe": self.exe, "env": {"SLSKD_SHARED_DIR": shares}, "log": os.path.join(self.d, "slskd.log"),
               "awake": False}
        with open(os.path.join(self.d, "service.json.tmp"), "w") as f:
            json.dump(cfg, f)
        os.replace(os.path.join(self.d, "service.json.tmp"), os.path.join(self.d, "service.json"))

    def status(self):
        try:
            with open(os.path.join(self.d, "status.json")) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def pid(self):
        return self.status().get("pid")

    def test_lifecycle(self):
        self.assertTrue(wait_for(lambda: self.status().get("running")), "slskd didn't start")
        first = self.pid()
        os.kill(first, 9)                                          # it crashes: started again
        self.assertTrue(wait_for(lambda: self.pid() and self.pid() != first), "not restarted after a crash")
        second = self.pid()
        self.conf(want=True, shares="/a")                          # same settings rewritten: left alone
        time.sleep(7)
        self.assertEqual(self.pid(), second, "restarted although nothing changed")
        self.conf(want=True, shares="/a;/b")                       # what's shared changed: restarted
        self.assertTrue(wait_for(lambda: self.pid() and self.pid() != second, 20), "not restarted for new shares")
        self.conf(want=False, shares="/a;/b")                      # you disconnected: stopped
        self.assertTrue(wait_for(lambda: not self.status().get("running"), 30), "not stopped on disconnect")

    def test_only_one_service(self):
        self.assertTrue(wait_for(lambda: self.status().get("running")))
        other = subprocess.run([sys.executable, SERVICE, self.d], capture_output=True, text=True, timeout=60)
        self.assertIn("already running", other.stdout + other.stderr)


if __name__ == "__main__":
    unittest.main()
