"""Run with: python -m unittest discover tests
Windows only. Nothing here changes a system setting."""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402


class Parsing(unittest.TestCase):
    def test_gpu_line_with_unreported_power(self):
        gpu = server.parse_gpu("NVIDIA GeForce RTX 4060, 39, 3, [N/A], 210, 1507, 8188, 34")
        self.assertEqual((gpu["temp"], gpu["w"], gpu["fan"]), (39.0, None, 34.0))

    def test_gpu_error_text(self):
        self.assertIsNone(server.parse_gpu("NVIDIA-SMI has failed"))

    def test_librehardwaremonitor_tree(self):
        def sensor(sid, kind, text, value):
            return {"SensorId": sid, "Type": kind, "Text": text, "Value": value}
        tree = {"Children": [
            sensor("/amdcpu/0/temperature/2", "Temperature", "Core (Tctl/Tdie)", "51,5 °C"),
            sensor("/amdcpu/0/power/0", "Power", "Package", "33.0 W"),
            sensor("/lpc/it8/fan/0", "Fan", "Fan #1", "1200 RPM"),
            sensor("/gpu-nvidia/0/fan/1", "Fan", "GPU Fan", "900 RPM")]}
        self.assertEqual(server.parse_lhm(tree), {"cpu_temp": 51.5, "cpu_w": 33.0, "fans": [1200]})

    def test_empty_tree(self):
        self.assertEqual(server.parse_lhm({}), {"cpu_temp": None, "cpu_w": None, "fans": []})


class Settings(unittest.TestCase):
    def test_bad_values_are_rejected_before_anything_changes(self):
        for name, value in (("turbo", 1), ("cpu_cap", 5), ("cpu_cap", True),
                            ("power_mode", "ludicrous"), ("power_mode", []), ("format_c", True)):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                server.apply_setting(name, value)


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = server.create(0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def status(self, path, headers=None, data=None):
        req = urllib.request.Request(self.base + path, headers=headers or {}, data=data)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_page_and_token(self):
        token = {"X-Sanguine-Token": server.TOKEN}
        self.assertEqual(self.status("/"), 200)
        self.assertEqual(self.status("/api/state"), 403)
        self.assertEqual(self.status("/api/state", token), 200)

    def test_other_sites_are_refused(self):
        token = {"X-Sanguine-Token": server.TOKEN}
        self.assertEqual(self.status("/", {"Host": "evil.example"}), 403)
        self.assertEqual(self.status("/api/state", {**token, "Origin": "http://evil.example"}), 403)
        body = json.dumps({"name": "turbo", "value": False}).encode()
        self.assertEqual(self.status("/api/set", data=body), 403)


if __name__ == "__main__":
    unittest.main()
