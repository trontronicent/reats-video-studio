"""Only the studio's own pages may talk to the studio: foreign web pages (Origin) and DNS rebinding (Host) are refused."""
import http.client
import json
import os
import sys
import threading
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import server  # noqa: E402


class TestRequestAllowed(unittest.TestCase):
    def test_own_pages_and_scripts_pass(self):
        ok = server.request_allowed
        self.assertTrue(ok("127.0.0.1:8190", None))
        self.assertTrue(ok("localhost:8190", "http://localhost:8190"))
        self.assertTrue(ok("127.0.0.1:8190", "http://127.0.0.1:8190"))
        self.assertTrue(ok("localhost:9000", "http://localhost:9000"))     # port forward / ssh tunnel
        self.assertTrue(ok("[::1]:8190", "http://[::1]:8190"))
        self.assertTrue(ok("LOCALHOST:8190", "http://localhost:8190"))
        self.assertTrue(ok(None, None))                                    # HTTP/1.0 script without Host

    def test_foreign_pages_and_rebinding_are_refused(self):
        ok = server.request_allowed
        self.assertFalse(ok("127.0.0.1:8190", "https://evil.example"))
        self.assertFalse(ok("127.0.0.1:8190", "null"))
        self.assertFalse(ok("127.0.0.1:8190", "http://localhost:8190"))    # another local name is another origin
        self.assertFalse(ok("127.0.0.1:8190", "http://127.0.0.1:3480"))    # another local service
        self.assertFalse(ok("evil.example:8190", None))                    # DNS rebinding
        self.assertFalse(ok("evil.example:8190", "http://evil.example:8190"))
        self.assertFalse(ok("127.0.0.1.evil.example", None))
        self.assertFalse(ok("127.0.0.1:8190", "file://"))


class TestGuardOnTheServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(("127.0.0.1", 0), server.H)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, method, path, headers, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest(method, path, skip_host=True)
        for k, v in headers.items():
            c.putheader(k, v)
        data = json.dumps(body).encode() if body is not None else b""
        if method == "POST":
            c.putheader("Content-Type", "text/plain")                      # what a foreign page can send without asking
            c.putheader("Content-Length", str(len(data)))
        c.endheaders(data if method == "POST" else None)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_get(self):
        own = {"Host": "127.0.0.1:%d" % self.port}
        self.assertEqual(self.req("GET", "/api/prefs", own), 200)
        self.assertEqual(self.req("GET", "/api/prefs", {"Host": "evil.example:%d" % self.port}), 403)

    def test_post(self):
        host = "127.0.0.1:%d" % self.port
        body = {"aspect": "16:9", "fps": 24}
        self.assertEqual(self.req("POST", "/api/advisor", {"Host": host, "Origin": "http://" + host}, body), 200)
        self.assertEqual(self.req("POST", "/api/advisor", {"Host": host}, body), 200)
        self.assertEqual(self.req("POST", "/api/advisor", {"Host": host, "Origin": "https://evil.example"}, body), 403)
        self.assertEqual(self.req("POST", "/api/advisor", {"Host": host, "Origin": "null"}, body), 403)

    def test_upload_is_refused_before_the_body_is_read(self):
        host = "127.0.0.1:%d" % self.port
        self.assertEqual(self.req("POST", "/api/audio_lib/upload?name=x.wav", {"Host": host, "Origin": "https://evil.example"}, {}), 403)


if __name__ == "__main__":
    unittest.main()
