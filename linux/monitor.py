"""The Linux side of the dashboard: readings from /sys, settings through the helper."""
import glob
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

import hardware

SOCKET = "/run/sanguine/helper.sock"
CPU = "/sys/devices/system/cpu"


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return default


def num(path, scale=1):
    try:
        return int(read(path)) / scale
    except (TypeError, ValueError):
        return None


def out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=8,
                              stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def hwmon(name):
    return next((d for d in glob.glob("/sys/class/hwmon/hwmon*") if read(f"{d}/name") == name),
                "/nonexistent")


class Helper(hardware.Helper):
    """The same protocol as on Windows, over a Unix socket."""

    def connect(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(40)
        try:
            s.connect(SOCKET)
            return s.makefile("rwb", buffering=0)
        finally:
            s.close()                # the file object keeps the connection open


class GpuTest:
    """Runs gputest.py. The window may draw on another chip, so the page can't test the card."""

    def __init__(self):
        self.proc, self.state = None, {}

    def __call__(self, action):
        if action == "start":
            self.stop()
            p = self.proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("gputest.py"))], text=True, bufsize=1,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.state = state = {"phase": "learning", "passes": 0, "bad": 0, "error": None}
            threading.Thread(target=self.follow, args=(p, state), daemon=True).start()
        elif action == "go":
            try:
                self.proc.stdin.write("go\n")
            except (AttributeError, OSError):
                raise RuntimeError("The test isn't running") from None
        elif action == "stop":
            self.stop()
        elif action != "status":
            raise ValueError("Unknown request")
        return self.state

    @staticmethod
    def follow(p, state):
        for line in p.stdout:
            state.update(json.loads(line))
        p.wait()
        state["phase"] = "ended"

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


class LinuxSide:
    """Mixed into server.Monitor; replaces the parts that ask Windows."""
    platform = "linux"

    def setup(self):
        self.reader, self.setter, self.burn = Helper(), Helper(), GpuTest()
        self.model = read("/sys/class/dmi/id/product_name", "")
        self.cpu_name = next((line.split(":", 1)[1].strip() for line in read("/proc/cpuinfo", "").splitlines()
                              if line.startswith("model name")), "CPU")
        self.throttles = None

    def gpu_loop(self):
        """Without the helper, ask nvidia-smi; with it, the readings are already there."""
        while True:
            if not self.hardware():
                gpu = self.nvidia_smi()
                if gpu:
                    self.gpu = {**gpu, "at": time.monotonic()}
            time.sleep(2)

    @staticmethod
    def traffic():
        rx = tx = 0
        for name, c in psutil.net_io_counters(pernic=True).items():
            if os.path.exists(f"/sys/class/net/{name}/device"):
                rx, tx = rx + c.bytes_recv, tx + c.bytes_sent
        d = psutil.disk_io_counters()
        return (time.monotonic(), rx, tx, d.read_bytes if d else 0, d.write_bytes if d else 0)

    def hw_state(self):
        hw = self.hardware()
        return {"fans": hw.get("fans", []), "gpu": {"clock_max": hw.get("gpu_max")}, "adapters": [],
                "too_hot": hw.get("too_hot"), "tune": hw.get("tune"), "igpu": hw.get("igpu_range")}

    def sample(self, rates):
        hw = self.hardware()
        g = hw.get("gpu") or {}
        if g:
            g = {**g, "mem_used": g["mem_used"] / 2**20, "mem_total": g["mem_total"] / 2**20}
        elif time.monotonic() - self.gpu.get("at", -99) < 15:
            g = self.gpu
        by_id = {s[1]: s[4] for s in hw.get("sensors", [])}
        volts = [v for k, v in by_id.items() if k.startswith("/coretemp/0/voltage/")]
        msi, core = hwmon("msi_wmi_platform"), hwmon("coretemp")
        rpm = [num(f"{msi}/fan{i}_input") for i in (1, 2, 3)]
        threads = psutil.cpu_percent(percpu=True)
        clocks = [c for c in (num(f"{CPU}/cpu{i}/cpufreq/scaling_cur_freq", 1e6)
                              for i in range(len(threads))) if c]
        count = num(f"{CPU}/cpu0/thermal_throttle/package_throttle_count")
        slowed = None not in (count, self.throttles) and count > self.throttles
        self.throttles = count
        mem, swap, disk = psutil.virtual_memory(), psutil.swap_memory(), psutil.disk_usage("/")
        bat = next(iter(glob.glob("/sys/class/power_supply/BAT*")), "/nonexistent")
        full, design = num(f"{bat}/charge_full"), num(f"{bat}/charge_full_design")
        amps, volt = num(f"{bat}/current_now", 1e6), num(f"{bat}/voltage_now", 1e6)
        plug = [read(p) for p in glob.glob("/sys/class/power_supply/A*/online")]
        fans = [[n, round(v), n.startswith("GPU")] for n, v in
                zip(("CPU fan", "GPU fan", "GPU fan 2"), rpm) if v]
        self.record({
            "t": round(time.time(), 1),
            "cpu_temp": num(f"{core}/temp1_input", 1000), "gpu_temp": g.get("temp"),
            "ssd_temp": num(f"{hwmon('nvme')}/temp1_input", 1000),
            "wifi_temp": num(f"{hwmon('iwlwifi_1')}/temp1_input", 1000),
            "cpu_use": round(sum(threads) / len(threads), 1), "gpu_use": g.get("use"),
            "cpu_w": by_id.get("/coretemp/0/power/0"), "gpu_w": g.get("w"),
            "cpu_v": max(volts, default=None),
            "fans": fans, "fan1": rpm[0], "fan2": None, "fan_gpu": rpm[1], "zones": [],
            "clock": round(sum(clocks) / len(clocks), 2) if clocks else None,
            "gpu_clock": g.get("clock"), "gpu_name": g.get("name"),
            "down": round(rates[0]), "up": round(rates[1]),
            "disk_read": round(rates[2]), "disk_write": round(rates[3]),
            "slowed": slowed, "threads": threads,
            "mem": [mem.total - mem.available, mem.total], "swap": [swap.used, swap.total],
            "disk": [disk.used, disk.total],
            "vram": [g["mem_used"] * 2**20, g["mem_total"] * 2**20] if g.get("mem_total") else None,
            "battery": num(f"{bat}/capacity"), "battery_status": read(f"{bat}/status"),
            "battery_health": round(100 * full / design) if full and design else None,
            "battery_w": round(amps * volt, 1) if amps is not None and volt is not None else None,
            "plugged_in": "1" in plug or not plug,
            "load": os.getloadavg(), "uptime": time.time() - psutil.boot_time(),
        })

    def slow_jobs(self):
        return (self.read_procs, 1), (self.read_link, 2), (self.read_controls, 1)

    def read_link(self):
        dev = next((p.split("/")[4] for p in glob.glob("/sys/class/net/*/wireless")), None)
        link = {"iface": None, "rate": None, "signal": None, "ping": None}
        route = out("ip", "-4", "route", "show", "default")
        if m := re.search(r"default via (\S+) dev (\S+)", route):
            link["iface"] = m[2]
            ping = re.search(r"time=([\d.]+)", out("ping", "-c1", "-W1", m[1]))
            link["ping"] = float(ping[1]) if ping else None
            link["rate"] = num(f"/sys/class/net/{m[2]}/speed")
        if dev and link["iface"] == dev:
            info = out("iw", "dev", dev, "link")
            if m := re.search(r"rx bitrate: ([\d.]+)", info):
                link["rate"] = float(m[1])
            if m := re.search(r"signal: (-?\d+)", info):   # the scale Windows uses
                link["signal"] = max(0, min(100, 2 * (int(m[1]) + 100)))
        self.link = link

    def read_controls(self):
        self.controls = c = dict(self.hardware().get("controls") or {})
        return c

    def set(self, name, value):
        with self.set_lock:
            for wait in (None, 0.4, 1.0, 2.0):
                if wait is None:
                    hw = self.setter.call(op="set", name=name, value=value)
                else:
                    time.sleep(wait)
                    hw = self.setter.call(op="state")
                self.hw, self.hw_at = hw, time.monotonic()
                if self.read_controls().get(name) == value:
                    return self.controls
        raise RuntimeError("The laptop accepted the change but didn't keep it")

    def tune(self, body):
        msg = {"op": "tune", "action": str(body["action"])}
        if msg["action"] == "try":
            msg.update(core=int(body["core"]), mem=int(body["mem"]))
        t = self.setter.call(**msg)
        if self.hw:
            self.hw = {**self.hw, "tune": t}
        return t

    @staticmethod
    def close_windows(pid):
        return False                 # terminate() already asks politely here
