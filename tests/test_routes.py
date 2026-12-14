"""The web API's route tables: every endpoint points at a real handler, and local-only ones stay local-only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import digger  # noqa: E402

LOCAL_ONLY = {("POST", "shutdown"), ("POST", "apollo"), ("POST", "tunnel"),
              ("POST", "use_main_mac"), ("GET", "tunnel")}


class FakeHandler:
    def __init__(self, local):
        self.local = local

    def is_local(self):
        return self.local


class Routes(unittest.TestCase):
    def test_every_route_has_a_handler(self):
        for kind, table in (("GET", digger.GET_ROUTES), ("POST", digger.POST_ROUTES)):
            for name, cond, fn in table:
                self.assertTrue(callable(getattr(digger.Handler, fn, None)), f"{kind} {name} -> {fn}")

    def test_local_only_routes_refuse_others(self):
        for kind, table in (("GET", digger.GET_ROUTES), ("POST", digger.POST_ROUTES)):
            for name, cond, fn in table:
                if (kind, name) in LOCAL_ONLY:
                    self.assertIsNotNone(cond, f"{kind} {name} must be local-only")
                    self.assertFalse(cond(FakeHandler(False), ["api", name]), f"{kind} {name}")
                    self.assertTrue(cond(FakeHandler(True), ["api", name]), f"{kind} {name}")


if __name__ == "__main__":
    unittest.main()


class BadInput(unittest.TestCase):
    """Found by fuzzing: a body that isn't a JSON object, or a bad Content-Length, gets a 400, not a 500 or a hang."""
    @classmethod
    def setUpClass(cls):
        import http.server, threading
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), digger.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def post(self, raw, headers=None):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=5)
        c.request("POST", "/api/interact", body=raw, headers={"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse(); r.read(); c.close()
        return r.status

    def test_not_an_object(self):
        self.assertEqual(self.post(b"[1]"), 400)
        self.assertEqual(self.post(b"{x"), 400)

    def test_bad_length(self):
        self.assertEqual(self.post(b"{}", {"Content-Length": "-5"}), 400)
