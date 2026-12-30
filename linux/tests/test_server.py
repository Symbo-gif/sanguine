"""The web server and GPU test on Linux. Reads the system; changes nothing."""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


@unittest.skipUnless(sys.platform == "linux", "Linux only")
class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.token = {"X-Sanguine-Token": server.TOKEN}
        cls.server = server.create(0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def ask(self, path, headers=None, data=None):
        req = urllib.request.Request(self.base + path, headers=headers or {}, data=data and json.dumps(data).encode())
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_only_this_page_may_ask(self):
        self.assertEqual(self.ask("/")[0], 200)
        self.assertEqual(self.ask("/api/state")[0], 403)
        self.assertEqual(self.ask("/", {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.ask("/api/state", {**self.token, "Origin": "http://evil.example"})[0], 403)
        for path in ("/api/set", "/api/tune", "/api/burn", "/api/stop"):
            self.assertEqual(self.ask(path, data={"action": "status"})[0], 403)

    def test_state(self):
        code, body = self.ask("/api/state", self.token)
        self.assertEqual((code, json.loads(body)["os"]), (200, "linux"))

    def test_bad_requests(self):
        self.assertEqual(self.ask("/api/burn", self.token, {"action": "explode"})[0], 400)
        self.assertEqual(self.ask("/api/burn", self.token, {"action": "go"})[0], 409)


class Shaders(unittest.TestCase):
    def test_gpu_test_finds_the_page_shaders(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import gputest
        s = gputest.shaders()
        self.assertTrue(all(v.startswith(b"#version 300 es") for v in s.values()))
        self.assertEqual(s["WORK"].count(b"4095u"), 2)


if __name__ == "__main__":
    unittest.main()
