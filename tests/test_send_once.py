"""The same message never goes to the same person twice, and messages are spaced out (flooding private chat
gets you banned from the Soulseek server)."""
import unittest
from unittest import mock
import messages as m

class SendOnce(unittest.TestCase):
    def setUp(self):
        m._SENT.clear(); m._LAST["at"] = 0

    def test_same_text_to_same_person_is_refused(self):
        with mock.patch.object(m.slskd_backend, "ok", return_value=True), \
             mock.patch.object(m.slskd_backend, "message") as send, \
             mock.patch.object(m, "_db", return_value=None), mock.patch.object(m, "_app_log", return_value=[]):
            self.assertEqual(m.send("bob", "Hi! Could you unlock it?"), {"ok": True})
            m._LAST["at"] = 0
            r = m.send("bob", "hi!  could you unlock it?")
            self.assertTrue(r.get("duplicate"))
            self.assertEqual(send.call_count, 1)
            self.assertEqual(m.send("amy", "Hi! Could you unlock it?"), {"ok": True})   # someone else is fine

    def test_too_fast_is_refused(self):
        with mock.patch.object(m.slskd_backend, "ok", return_value=True), \
             mock.patch.object(m.slskd_backend, "message") as send, \
             mock.patch.object(m, "_db", return_value=None), mock.patch.object(m, "_app_log", return_value=[]):
            m.send("bob", "one")
            r = m.send("amy", "two")
            self.assertIn("Wait", r["error"])
            self.assertEqual(send.call_count, 1)

    def test_sent_from_the_app_counts(self):
        with mock.patch.object(m, "_db", return_value=None), \
             mock.patch.object(m, "_app_log", return_value=[{"in": False, "text": "Hello there", "at": 1}]):
            self.assertTrue(m.already_sent("bob", "hello  there"))

if __name__ == "__main__":
    unittest.main()
