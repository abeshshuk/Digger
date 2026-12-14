import os, tempfile, unittest
try:
    import yaml
except ImportError:
    raise unittest.SkipTest("needs PyYAML")
import slskd_backend as sb


class Friends(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = (sb.APP_DIR, sb.FRIENDS_FILE, sb.YML)
        sb.APP_DIR = self.d; sb.FRIENDS_FILE = os.path.join(self.d, "f.json"); sb.YML = os.path.join(self.d, "slskd.yml")

    def tearDown(self):
        sb.APP_DIR, sb.FRIENDS_FILE, sb.YML = self.old

    def members(self):
        return yaml.safe_load(open(sb.YML))["transfers"]["groups"]["user_defined"]["friends"]["members"]

    def test_add_remove(self):
        sb.set_friend("bob", True); sb.set_friend('Al: "x"', True); sb.set_friend("BOB", True)
        self.assertEqual(sb.friends(), ['Al: "x"', "BOB"])
        self.assertEqual(self.members(), ['Al: "x"', "BOB"])
        sb.set_friend("bob", False)
        self.assertEqual(self.members(), ['Al: "x"'])

    def test_keeps_someones_own_settings(self):
        open(sb.YML, "w").write("# example\nweb:\n  port: 5030\n")
        sb.set_friend("x", True)
        self.assertTrue(os.path.exists(sb.YML + ".before-digger"))
        os.remove(sb.YML + ".before-digger")
        open(sb.YML, "w").write("# only comments\n# web:\n")
        sb.write_friends()
        self.assertFalse(os.path.exists(sb.YML + ".before-digger"))

    def test_bad_name(self):
        for bad in ("", "  ", "a\nb", "x" * 200):
            with self.assertRaises(ValueError):
                sb.set_friend(bad, True)
