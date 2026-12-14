import threading, time, unittest
import remote


class T(unittest.TestCase):
    def setUp(self):
        remote._pages.clear(); remote._cmds.clear(); remote._now.update(at=0, page=None, state={})

    def test_no_mac_open(self):
        self.assertFalse(remote.send({"cmd": "toggle"})["ok"])

    def test_command_reaches_the_mac_page(self):
        self.assertEqual(remote.wait("mac", -1, True)["cmds"], [])
        seq = remote._seq
        got = {}
        th = threading.Thread(target=lambda: got.update(remote.wait("mac", seq, True, timeout=5)))
        th.start(); time.sleep(0.2)
        self.assertTrue(remote.send({"cmd": "track", "album_id": "5", "video_id": "abc"})["ok"])
        th.join(3)
        self.assertEqual(got["cmds"][0]["cmd"], "track"); self.assertEqual(got["cmds"][0]["video_id"], "abc")

    def test_prefers_playing_then_local_page(self):
        remote.wait("laptop", -1, False); remote.wait("mac", -1, True)
        self.assertEqual(remote.target(), "mac")
        self.assertEqual(remote.target("laptop"), "laptop")

    def test_now_only_from_the_target(self):
        remote.wait("mac", -1, True)
        remote.set_now("mac", {"title": "A"})
        self.assertEqual(remote.now()["state"]["title"], "A")
        remote.set_now("other", {"title": "B"})
        self.assertEqual(remote.now()["state"], {})

    def test_bad_command(self):
        with self.assertRaises(ValueError):
            remote.send({"cmd": "rm -rf"})
