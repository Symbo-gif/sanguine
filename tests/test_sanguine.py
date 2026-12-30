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
import hardware  # noqa: E402
import server  # noqa: E402


class Parsing(unittest.TestCase):
    def test_gpu_line_with_unreported_power(self):
        gpu = server.parse_gpu("NVIDIA GeForce RTX 4060, 39, 3, [N/A], 210, 1507, 8188, 34")
        self.assertEqual((gpu["temp"], gpu["w"], gpu["fan"]), (39.0, None, 34.0))

    def test_gpu_error_text(self):
        self.assertIsNone(server.parse_gpu("NVIDIA-SMI has failed"))


class Hardware(unittest.TestCase):
    HW = {"fan_max": False, "gpu": {"power": 115, "clock_cap": 0}, "nic": {"*EEE": False},
          "adapters": [{"name": "Wi-Fi", "enabled": True}],
          "fans": [{"id": "/lpc/x/0/control/0", "name": "CPU fan", "manual": None,
                    "mode": "curve", "curve": {"source": "cpu", "points": [[40, 30], [80, 100]]}},
                   {"id": "/gpu-nvidia/0/control/1", "name": "GPU fan", "manual": 70,
                    "mode": "manual", "curve": None}],
          "sensors": [
              ["CPU", "/amdcpu/0/temperature/2", "Temperature", "Core (Tctl/Tdie)", 51.5, 40, 60],
              ["CPU", "/amdcpu/0/power/0", "Power", "Package", 33.0, 10, 80],
              ["CPU", "/amdcpu/0/voltage/2", "Voltage", "Core #1 VID", 0.6, 0.5, 1.2],
              ["CPU", "/amdcpu/0/voltage/3", "Voltage", "Core #2 VID", 1.1, 0.5, 1.2],
              ["RAM", "/memory/dimm/0/temperature/0", "Temperature", "DIMM #0", 39.5, 30, 40],
              ["RAM", "/memory/dimm/0/temperature/5", "Temperature", "Thermal Sensor Critical High Limit", 85, 85, 85],
              ["Board", "/lpc/x/0/fan/0", "Fan", "Fan #1", 1063.2, 900, 2500],
              ["Board", "/lpc/x/0/fan/1", "Fan", "Fan #2", 0, 0, 0],
              ["GPU", "/gpu-nvidia/0/fan/1", "Fan", "GPU Fan", 1128, 0, 2700],
              ["GPU", "/gpu-nvidia/0/temperature/2", "Temperature", "GPU Hot Spot", None, None, None]]}

    def test_vitals(self):
        v = hardware.vitals(self.HW)
        self.assertEqual((v["cpu_temp"], v["cpu_w"], v["cpu_v"], v["ram_temp"], v["gpu_hot"]),
                         (51.5, 33.0, 1.1, 39.5, None))
        self.assertEqual(v["fans"], [["CPU fan", 1063, False], ["GPU fan", 1128, True]])

    def test_controls_are_all_routed_to_the_helper(self):
        c = hardware.controls(self.HW)
        self.assertEqual(c["fan:/lpc/x/0/control/0"], "curve")
        self.assertEqual(c["curve:/lpc/x/0/control/0"]["source"], "cpu")
        self.assertEqual(c["fan:/gpu-nvidia/0/control/1"], 70)
        self.assertTrue(all(hardware.owns(name) for name in c))
        self.assertFalse(hardware.owns("turbo") or hardware.owns("bluetooth"))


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
