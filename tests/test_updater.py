import io, json, os, stat, tempfile, unittest, zipfile
from unittest import mock
import updater


class FakeResp:
    def __init__(self, b): self.b = b
    def read(self): return self.b


class T(unittest.TestCase):
    def test_versions(self):
        self.assertTrue(updater._ver("2026.12.13.2") > updater._ver("2026.12.13.1"))
        self.assertTrue(updater._ver("2026.12.14") > updater._ver("2026.12.13.9"))

    def test_install_writes_code_keeps_rest(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "VERSION"), "w").write("1")
        open(os.path.join(d, "mine.txt"), "w").write("keep")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("digger-main/digger.py", "print(1)")
            z.writestr("digger-main/VERSION", "2")
            z.writestr("digger-main/Open Digger.command", "#!/bin/bash")
            z.writestr("digger-main/static/app.js", "x")
            z.writestr("digger-main/tests/test_x.py", "no")
        with mock.patch.object(updater, "HERE", d), mock.patch("urllib.request.urlopen", return_value=FakeResp(buf.getvalue())):
            r = updater.install()
        self.assertTrue(r["ok"]); self.assertEqual(r["version"], "2")
        self.assertTrue(os.path.exists(os.path.join(d, "static/app.js")))
        self.assertFalse(os.path.exists(os.path.join(d, "tests/test_x.py")))
        self.assertEqual(open(os.path.join(d, "mine.txt")).read(), "keep")
        self.assertTrue(os.stat(os.path.join(d, "Open Digger.command")).st_mode & stat.S_IXUSR)

    def test_refuses_other_zip(self):
        d = tempfile.mkdtemp(); buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("x-main/readme", "hi")
        with mock.patch.object(updater, "HERE", d), mock.patch("urllib.request.urlopen", return_value=FakeResp(buf.getvalue())):
            self.assertIn("error", updater.install())
        self.assertEqual(os.listdir(d), [])
