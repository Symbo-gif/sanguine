#!/usr/bin/env python3
"""The part of Sanguine that reads sensors, applies settings and serves the page.

app.py (linux/app.py on Linux) runs this and opens the window. To use a browser instead, run
`python server.py` and open http://127.0.0.1:8765. It only listens on this machine.
"""
import argparse
import collections
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

import hardware

WINDOWS = sys.platform == "win32"
if WINDOWS:
    import winapi

__version__ = "3.0.0"
HERE = Path(__file__).resolve().parent
STEP = 2             # seconds between samples
KEEP = 3600 // STEP  # one hour of history
FIELDS = ["t", "cpu_temp", "gpu_temp", "ssd_temp", "ram_temp", "cpu_use", "gpu_use", "cpu_w",
          "gpu_w", "cpu_v", "gpu_v", "fan", "fan1", "fan2", "fan_gpu", "clock", "down", "up",
          "disk_read", "disk_write"]
TOKEN = secrets.token_urlsafe(32)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Adapters that only mirror or tunnel traffic; counting them would count it twice.
VIRTUAL_NIC = re.compile(r"loopback|vethernet|virtual|vmware|vbox|bluetooth|tailscale|wsl|\btap\b|\btun\b|vpn",
                         re.I)


def out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=8, errors="replace",
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def registry(path, name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            return str(winreg.QueryValueEx(key, name)[0]).strip()
    except (ImportError, OSError):
        return ""


def parse_gpu(line):
    """One line of nvidia-smi CSV. Readings the card doesn't report become None."""
    keys = ["temp", "use", "w", "clock", "mem_used", "mem_total", "fan"]
    vals = [v.strip() for v in line.split(",")]
    if len(vals) != len(keys) + 1:
        return None
    gpu = {"name": vals[0]}
    for key, value in zip(keys, vals[1:]):
        try:
            gpu[key] = float(value)
        except ValueError:
            gpu[key] = None
    return gpu


class Monitor:
    platform = "windows"

    def __init__(self):
        self.lock = threading.Lock()
        self.set_lock = threading.Lock()
        self.history = collections.deque(maxlen=KEEP)
        self.latest, self.controls, self.procs, self.link = {}, {}, [], {}
        self.gpu, self.hw, self.zones, self.ssd = {}, {}, [], None
        self.hw_at, self.bluetooth = -99, None
        self.procs_cache = {}
        self.setup()

    def setup(self):
        self.reader, self.setter = hardware.Helper(), hardware.Helper()
        bios = r"HARDWARE\DESCRIPTION\System\BIOS"
        cpu = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        self.model = registry(bios, "SystemProductName")
        self.cpu_name = registry(cpu, "ProcessorNameString") or "CPU"
        try:
            self.base_mhz = float(registry(cpu, "~MHz"))
        except ValueError:
            self.base_mhz = (psutil.cpu_freq().max or 0) if psutil.cpu_freq() else 0
        self.perf = winapi.Counter(r"\Processor Information(_Total)\% Processor Performance")

    def start(self):
        for target in (self.gpu_loop, self.helper_loop, self.sample_loop, self.slow_loop):
            threading.Thread(target=target, daemon=True).start()

    # -- readings ---------------------------------------------------------
    @staticmethod
    def nvidia_smi():
        exe = shutil.which("nvidia-smi")
        query = ("name,temperature.gpu,utilization.gpu,power.draw,clocks.gr,"
                 "memory.used,memory.total,fan.speed")
        return exe and parse_gpu(out(exe, "-i", "0", f"--query-gpu={query}",
                                     "--format=csv,noheader,nounits").strip())

    def gpu_loop(self):
        while shutil.which("nvidia-smi"):
            gpu = self.nvidia_smi()
            if gpu:
                self.gpu = {**gpu, "at": time.monotonic()}
            time.sleep(STEP)

    def helper_loop(self):
        while True:
            try:
                self.hw, self.hw_at = self.reader.call(op="state"), time.monotonic()
                time.sleep(STEP)
            except (RuntimeError, ValueError):
                time.sleep(5)

    def hardware(self):
        """What the helper last said, or {} if it isn't running."""
        return self.hw if time.monotonic() - self.hw_at < 15 else {}

    @staticmethod
    def traffic():
        rx = tx = 0
        for name, c in psutil.net_io_counters(pernic=True).items():
            if not VIRTUAL_NIC.search(name):
                rx, tx = rx + c.bytes_recv, tx + c.bytes_sent
        d = psutil.disk_io_counters()
        return (time.monotonic(), rx, tx,
                d.read_bytes if d else 0, d.write_bytes if d else 0)

    def sample_loop(self):
        psutil.cpu_percent(percpu=True)  # psutil keeps its baseline per thread
        last_io = self.traffic()
        due = time.monotonic() + STEP
        while True:
            time.sleep(max(0.0, due - time.monotonic()))
            due = max(due + STEP, time.monotonic())
            try:
                io = self.traffic()
                dt = max(io[0] - last_io[0], 0.1)
                rates = [max(0, a - b) / dt for a, b in zip(io[1:], last_io[1:])]
                last_io = io
                self.sample(rates)
            except Exception as e:  # one bad reading must not end monitoring
                print("sample failed:", e, file=sys.stderr)

    def sample(self, rates):
        now_m = time.monotonic()
        g = self.gpu if now_m - self.gpu.get("at", -99) < 15 else {}
        hw = self.hardware()
        h = hardware.vitals(hw) if hw else {}
        fans = h.get("fans", [])
        board = [f[1] for f in fans if not f[2]] + [None, None]
        threads = psutil.cpu_percent(percpu=True)
        perf = self.perf.read()
        mem, swap = psutil.virtual_memory(), psutil.swap_memory()
        disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        battery = psutil.sensors_battery()
        self.record({
            "t": round(time.time(), 1),
            "cpu_temp": h.get("cpu_temp"), "gpu_temp": g.get("temp"), "ssd_temp": self.ssd,
            "cpu_use": round(sum(threads) / len(threads), 1), "gpu_use": g.get("use"),
            "cpu_w": h.get("cpu_w"), "gpu_w": g.get("w"),
            "cpu_v": h.get("cpu_v"), "gpu_v": h.get("gpu_v"),
            "gpu_hot": h.get("gpu_hot"), "ram_temp": h.get("ram_temp"),
            "fan": g.get("fan"), "fans": fans, "zones": self.zones,
            "fan1": board[0], "fan2": board[1],
            "fan_gpu": next((f[1] for f in fans if f[2]), None),
            "clock": round(self.base_mhz * perf / 100 / 1000, 2) if perf else None,
            "gpu_clock": g.get("clock"), "gpu_name": g.get("name"),
            "down": round(rates[0]), "up": round(rates[1]),
            "disk_read": round(rates[2]), "disk_write": round(rates[3]),
            "threads": threads,
            "mem": [mem.total - mem.available, mem.total], "swap": [swap.used, swap.total],
            "disk": [disk.used, disk.total],
            "vram": [g["mem_used"] * 2**20, g["mem_total"] * 2**20] if g.get("mem_total") else None,
            "battery": battery and round(battery.percent),
            "plugged_in": battery.power_plugged if battery else True,
            "uptime": time.time() - psutil.boot_time(),
        })

    def record(self, now):
        with self.lock:
            self.latest = now
            self.history.append([now.get(f) for f in FIELDS])

    def slow_loop(self):
        n = 0
        while True:
            for job, every in self.slow_jobs():
                if n % every == 0:
                    try:
                        job()
                    except Exception as e:
                        print(job.__name__, "failed:", e, file=sys.stderr)
            n += 1
            time.sleep(5)

    def slow_jobs(self):
        return ((self.read_procs, 1), (self.read_link, 2), (self.read_drive, 2),
                (self.read_zones, 6), (self.read_bluetooth, 12), (self.read_controls, 1))

    def read_drive(self):
        self.ssd = winapi.drive_temperature(0)

    def read_bluetooth(self):
        self.bluetooth = hardware.bluetooth()

    def read_zones(self):
        """Firmware thermal zones. Which part each one measures is up to the maker."""
        text = out("typeperf", r"\Thermal Zone Information(*)\Temperature", "-sc", "1")
        rows = [r for r in text.splitlines() if r.startswith('"')]
        if len(rows) < 2:
            return
        names = re.findall(r"Thermal Zone Information\(([^)]*)\)", rows[0])
        values = [v.strip('"') for v in rows[1].split(",")[1:]]
        zones = []
        for name, value in zip(names, values):
            try:
                celsius = round(float(value) - 273.15)
            except ValueError:
                continue
            if 0 < celsius < 150:
                zones.append([name.split(".")[-1], celsius])
        self.zones = zones

    def read_procs(self):
        seen, rows, me = {}, [], psutil.Process().username()
        cores = len(self.latest.get("threads", [])) or psutil.cpu_count()
        for p in psutil.process_iter():
            if p.pid == 0:  # "System Idle Process" is the absence of work
                continue
            try:
                key = (p.pid, p.create_time())
                p = self.procs_cache.get(key, p)
                seen[key] = p
                with p.oneshot():
                    try:
                        mine = (p.username() == me and p.pid != os.getpid()
                                and p.name() != "SanguineHelper.exe")
                    except psutil.Error:
                        mine = False
                    rows.append({"pid": p.pid, "started": key[1], "name": p.name(),
                                 "cpu": min(p.cpu_percent(), 100 * cores),
                                 "mem": p.memory_info().rss, "mine": mine})
            except psutil.Error:
                continue
        self.procs_cache = seen
        rows.sort(key=lambda r: (-r["cpu"], -r["mem"]))
        self.procs = rows[:8]

    def read_link(self):
        stats = psutil.net_if_stats()
        up = [(n, s) for n, s in stats.items() if s.isup and not VIRTUAL_NIC.search(n)]
        link = {"iface": None, "rate": None, "signal": None, "ping": None}
        if up:
            name, s = max(up, key=lambda x: x[1].speed)
            link.update(iface=name, rate=s.speed or None)
        signal = re.search(r"^\s*Signal\s*:\s*(\d+)%", out("netsh", "wlan", "show", "interfaces"),
                           re.M)
        link["signal"] = int(signal[1]) if signal else None
        gw = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+(?:\.\d+){3})",
                       out("route", "print", "-4", "0.0.0.0"), re.M)
        if gw:
            ping = re.search(r"[=<](\d+)\s*ms", out("ping", "-n", "1", "-w", "1000", gw[1]))
            link["ping"] = int(ping[1]) if ping else None
        self.link = link

    def read_controls(self):
        c = {}
        for key, read in (
                ("turbo", lambda: winapi.read_processor(winapi.BOOST_MODE) != 0),
                ("cpu_cap", lambda: winapi.read_processor(winapi.MAX_STATE)),
                ("power_mode", winapi.read_overlay)):
            try:
                c[key] = read()
            except (RuntimeError, OSError, AttributeError):
                c[key] = None
        c["bluetooth"] = self.bluetooth
        hw = self.hardware()
        if hw:
            c.update(hardware.controls(hw))
        self.controls = c
        return c

    # -- actions ----------------------------------------------------------
    def set(self, name, value):
        with self.set_lock:
            if hardware.owns(name):
                self.hw = self.setter.call(op="set", name=name, value=value)
                self.hw_at = time.monotonic()
            elif name == "bluetooth":
                if not isinstance(value, bool):
                    raise ValueError("expected true or false")
                self.bluetooth = hardware.bluetooth(value)
            else:
                apply_setting(name, value)
            for wait in (0, 0.3, 1.0, 3.0):
                time.sleep(wait)
                c = self.read_controls()
                if c.get(name) == value:
                    return c
        raise RuntimeError("Windows accepted the change but didn't keep it")

    def tune(self, body):
        """Clock offsets: try, beat (still alive), keep, undo or stock."""
        msg = {"op": "tune", "action": str(body["action"])}
        if msg["action"] == "try":
            msg.update(core=int(body["core"]), mem=int(body["mem"]))
        self.hw = self.setter.call(**msg)
        self.hw_at = time.monotonic()
        return self.hw["tune"]

    def burn(self, action):
        raise ValueError("The page runs the test itself on Windows")

    @staticmethod
    def close_windows(pid):
        return winapi.close_windows(pid)

    def stop(self, pid, started):
        try:
            p = psutil.Process(pid)
            if (p.create_time() != started or pid == os.getpid()
                    or p.username() != psutil.Process().username()):
                raise RuntimeError("That process has changed or isn't yours")
            if not self.close_windows(pid):
                p.terminate()
        except psutil.Error:
            raise RuntimeError("That process is no longer running, or is protected") from None

    def hw_state(self):
        hw = self.hardware()
        return {k: hw.get(k) for k in ("fans", "gpu", "adapters", "nic_name", "too_hot", "tune")}

    def state(self, since):
        with self.lock:
            points = [p for p in self.history if p[0] > since]
            latest = self.latest
        hw = self.hardware()
        return {"fields": FIELDS, "points": points, "latest": latest, "controls": self.controls,
                "procs": self.procs, "link": self.link, "model": self.model,
                "cpu_name": self.cpu_name, "cores": psutil.cpu_count(logical=False),
                "version": __version__, "helper": bool(hw), "sensors": hw.get("sensors", []),
                "hw": self.hw_state(), "os": self.platform}


def apply_setting(name, value):
    """Change one setting. Only these names exist, and each checks its own value."""
    if name == "turbo":
        if not isinstance(value, bool):
            raise ValueError("expected true or false")
        # 2 is "Aggressive", the Windows default; 0 is off.
        winapi.write_processor(winapi.BOOST_MODE, 2 if value else 0)
    elif name == "cpu_cap":
        if isinstance(value, bool) or not isinstance(value, int) or not 40 <= value <= 100:
            raise ValueError("expected a whole number from 40 to 100")
        winapi.write_processor(winapi.MAX_STATE, value)
    elif name == "power_mode":
        if not isinstance(value, str) or value not in winapi.OVERLAYS:
            raise ValueError("not one of the allowed values")
        winapi.write_overlay(value)
    else:
        raise ValueError("Unknown setting")


class Handler(BaseHTTPRequestHandler):
    mon = None
    hosts = ()

    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, token):
        """Refuse other websites: wrong Host (DNS rebinding), Origin, or no token."""
        if self.headers.get("Host") not in self.hosts:
            return False
        origin = self.headers.get("Origin")
        if origin and origin not in [f"http://{h}" for h in self.hosts]:
            return False
        return not token or hmac.compare_digest(
            self.headers.get("X-Sanguine-Token", "").encode("latin-1"), TOKEN.encode())

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if not self.allowed(token=path not in ("/", "/icon.svg", "/ping")):
            return self.reply(403, {"error": "Not allowed"})
        if path == "/":
            page = (HERE / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
            return self.reply(200, page.encode(), "text/html; charset=utf-8")
        if path == "/icon.svg":
            return self.reply(200, (HERE / "sanguine.svg").read_bytes(), "image/svg+xml")
        if path == "/ping":
            return self.reply(200, {"app": "sanguine", "version": __version__})
        if path == "/api/state":
            m = re.fullmatch(r"since=(\d+(?:\.\d+)?)", query)
            return self.reply(200, self.mon.state(float(m[1]) if m else 0))
        self.reply(404, {"error": "Not found"})

    def do_POST(self):
        if not self.allowed(token=True):
            return self.reply(403, {"error": "Not allowed"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size < 4096:
                raise ValueError("Bad request size")
            body = json.loads(self.rfile.read(size))
            if self.path == "/api/set":
                return self.reply(200, {"controls": self.mon.set(body["name"], body["value"])})
            if self.path == "/api/tune":
                return self.reply(200, {"tune": self.mon.tune(body)})
            if self.path == "/api/burn":
                return self.reply(200, self.mon.burn(body["action"]))
            if self.path == "/api/stop":
                self.mon.stop(int(body["pid"]), float(body["started"]))
                return self.reply(200, {})
            self.reply(404, {"error": "Not found"})
        except RuntimeError as e:
            self.reply(409, {"error": str(e), "controls": self.mon.controls})
        except (KeyError, TypeError, ValueError):
            self.reply(400, {"error": "Bad request"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS  # on Windows, reuse would let two apps share the port


def create(port=0):
    """Start monitoring and return the server. Port 0 picks any free port."""
    server = Server(("127.0.0.1", port), Handler)
    port = server.server_address[1]
    Handler.hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
    if WINDOWS:
        Handler.mon = Monitor()
    else:
        from linux.monitor import LinuxSide
        Handler.mon = type("LinuxMonitor", (LinuxSide, Monitor), {})()
    Handler.mon.start()
    return server


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    server = create(ap.parse_args().port)
    print(f"Sanguine is running at http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
