#!/usr/bin/env python3
"""Sanguine's administrator side on Linux, run by systemd as sanguine-helper.service.

Reads every sensor and applies the settings in SETTERS. It listens on a Unix socket that
only root and the user who installed it can open; there is no network port. One JSON
object per line. Installed root-owned in /usr/local/lib/sanguine.
"""
import ctypes
import glob
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves this out
from rules import Refused, Tuning, parse_curve, table, whole  # noqa: E402

SOCKET = "/run/sanguine/helper.sock"
KEEP = "/var/lib/sanguine"                 # fan curves and factory tables; survives a restart
STATE = "/run/sanguine-state.json"         # GPU clock cap; cleared on reboot, like the cap
CPU = "/sys/devices/system/cpu"
RAPL = "/sys/class/powercap/intel-rapl:0"
RAPL_MMIO = "/sys/class/powercap/intel-rapl-mmio:0"
ASPM = "/sys/module/pcie_aspm/parameters/policy"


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


def write(path, value):
    with open(path, "w") as f:
        f.write(str(value))


def load(path):
    try:
        return json.loads(read(path) or "{}")
    except ValueError:
        return {}


def save(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write(path + ".new", json.dumps(value))
    os.replace(path + ".new", path)


def run(*cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    if p.returncode:
        raise Refused(" ".join((p.stderr or p.stdout).split())[:200] or f"{cmd[0]} failed")
    return p.stdout


def quietly(f, *args):
    try:
        return f(*args)
    except Exception as e:
        print(f"{getattr(f, '__name__', f)}: {e}", file=sys.stderr, flush=True)


# -- embedded controller: fans, MSI modes, charge limit ----------------------------------
class EC:
    """MSI Creator Z16 A11UE. Map from the msi-ec driver (CONF_G2_10); fan tables and the
    0x4D custom mode confirmed on this model. Never used on any other firmware."""
    IO = "/sys/kernel/debug/ec/ec0/io"
    FIRMWARE = b"1571EMS1.1"
    BOOST, SHIFT, MODE, CHARGE = 0x98, 0xD2, 0xD4, 0xD7
    MODES = {"auto": 0x0D, "silent": 0x1D}
    CUSTOM = (0x4D, 0x8D)
    SHIFTS = {"eco": 0xC2, "comfort": 0xC1, "turbo": 0xC4}
    CHARGES = {"off": 0x80, "80": 0x80 | 80, "60": 0x80 | 60}
    # first of six temperatures, first of seven speeds, temperature now, speed now
    FANS = {"cpu": (0x6A, 0x72, 0x68, 0x71), "gpu": (0x82, 0x8A, 0x80, 0x89)}
    HOT, COOL = 95, 85

    def __init__(self):
        self.lock, self.f = threading.RLock(), None
        self.plans = {k: {"manual": None, "points": None, "on": False} for k in self.FANS}
        self.base, self.too_hot, self.boost_wanted = "auto", False, False

    def open(self):
        if not (read("/sys/class/dmi/id/sys_vendor") or "").startswith("Micro-Star"):
            return False
        if os.path.isdir("/sys/module/ec_sys"):
            run("modprobe", "-r", "ec_sys")
        run("modprobe", "ec_sys", "write_support=1")
        self.f = open(self.IO, "r+b", buffering=0)
        if not bytes(self.get(0xA0, 10)).startswith(self.FIRMWARE):
            self.close()
            return False
        kept = load(f"{KEEP}/fans.json")
        self.factory = kept.get("factory")
        if not self.factory:
            if self.get(self.MODE)[0] in self.CUSTOM:
                raise Refused("The fan tables were already changed by something else")
            self.factory = {k: [self.get(t, 6), self.get(s, 7)]
                            for k, (t, s, _, _) in self.FANS.items()}
        for k, c in kept.get("curves", {}).items():
            self.plans[k] = {"manual": None, "points": parse_curve(c), "on": bool(c.get("on"))}
        self.boost_wanted = bool(self.get(self.BOOST)[0] & 0x80)
        if self.custom or self.get(self.MODE)[0] in self.CUSTOM:
            self.apply()
        else:
            self.base = self.name(self.MODES, self.get(self.MODE)[0])
        self.save()
        return True

    def close(self):
        if self.f:
            self.f.close()
            self.f = None
        quietly(run, "modprobe", "-r", "ec_sys")

    def get(self, addr, n=1):
        with self.lock:
            self.f.seek(addr)
            return list(self.f.read(n))

    def put(self, addr, *values):
        with self.lock:
            self.f.seek(addr)
            self.f.write(bytes(values))
            if self.get(addr, len(values)) != list(values):
                raise Refused("The laptop's controller didn't take the change")

    @staticmethod
    def name(choices, value):
        return next((n for n, v in choices.items() if v == value), "other")

    @property
    def custom(self):
        return any(p["on"] or p["manual"] is not None for p in self.plans.values())

    def apply(self):
        with self.lock:
            for k, p in self.plans.items():
                t, s = self.factory[k]
                if p["on"]:
                    t, s = table(self.factory[k], points=p["points"])
                elif p["manual"] is not None:
                    t, s = table(self.factory[k], manual=p["manual"])
                self.put(self.FANS[k][0], *t)
                self.put(self.FANS[k][1], *s)
            self.put(self.MODE, 0x4D if self.custom else self.MODES.get(self.base, 0x0D))

    def save(self):
        save(f"{KEEP}/fans.json", {"factory": self.factory, "curves": {
            k: {"points": p["points"], "on": p["on"]} for k, p in self.plans.items() if p["points"]}})

    def set_plan(self, k, **plan):
        with self.lock:
            self.plans[k].update(manual=None, on=False)
            self.plans[k].update(plan)
            self.apply()
            self.save()

    def set_boost(self, on):
        with self.lock:
            old = self.get(self.BOOST)[0]
            self.put(self.BOOST, old | 0x80 if on else old & 0x7F)

    def watch(self, n):
        """With custom fans, fall back to Cooler Boost when hot. Runs every 2 seconds."""
        with self.lock:
            temp = self.get(self.FANS["cpu"][2])[0]
            if self.custom and temp >= self.HOT and not self.too_hot:
                self.too_hot = True
                self.set_boost(True)
            elif self.too_hot and (temp < self.COOL or not self.custom):
                self.too_hot = False
                self.set_boost(self.boost_wanted)
            # The controller forgets its mode over a suspend.
            if n % 15 == 0 and self.custom and self.get(self.MODE)[0] != 0x4D:
                self.apply()

    def factory_reset(self):
        with self.lock:
            for p in self.plans.values():
                p.update(manual=None, on=False)
            self.base = self.base if self.base in self.MODES else "auto"
            self.apply()

    def fans(self):
        return [{"id": k, "name": k.upper() + " fan", "manual": p["manual"],
                 "mode": "curve" if p["on"] else "auto" if p["manual"] is None else "manual",
                 "curve": p["points"] and {"source": k, "points": p["points"]},
                 "duty": self.get(self.FANS[k][3])[0]} for k, p in self.plans.items()]

    def controls(self):
        c = {"fan_max": self.boost_wanted if self.too_hot else bool(self.get(self.BOOST)[0] & 0x80),
             "fan_mode": "custom" if self.custom else self.name(self.MODES, self.get(self.MODE)[0]),
             "shift_mode": self.name(self.SHIFTS, self.get(self.SHIFT)[0]),
             "charge_limit": self.name(self.CHARGES, self.get(self.CHARGE)[0])}
        for f in self.fans():
            c["fan:" + f["id"]] = f["manual"] if f["mode"] == "manual" else f["mode"]
            c["curve:" + f["id"]] = f["curve"]
        return c


# -- NVIDIA ------------------------------------------------------------------------------
class Offset(ctypes.Structure):
    _fields_ = [(k, ctypes.c_uint) for k in ("version", "type", "pstate")] + \
               [(k, ctypes.c_int) for k in ("offset", "min", "max")]


class Memory(ctypes.Structure):
    _fields_ = [(k, ctypes.c_ulonglong) for k in ("total", "free", "used")]


class Nvidia:
    def __init__(self):
        self.lib, self.dev, self.lock = None, ctypes.c_void_p(), threading.Lock()

    def open(self):
        self.lib = ctypes.CDLL("libnvidia-ml.so.1")
        self.need(self.lib.nvmlInit_v2())
        self.need(self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.dev)))
        name = ctypes.create_string_buffer(96)
        self.lib.nvmlDeviceGetName(self.dev, name, 96)
        self.name = name.value.decode()
        self.max_clock = self.ask("nvmlDeviceGetMaxClockInfo", 0)
        return True

    @staticmethod
    def need(code):
        if code:
            raise Refused(f"The graphics driver refused (error {code})")

    def ask(self, func, *args):
        v = ctypes.c_uint()
        return v.value if getattr(self.lib, func)(self.dev, *args, ctypes.byref(v)) == 0 else None

    def readings(self):
        with self.lock:
            mem, use = Memory(), (ctypes.c_uint * 2)()
            self.lib.nvmlDeviceGetMemoryInfo(self.dev, ctypes.byref(mem))
            ok = self.lib.nvmlDeviceGetUtilizationRates(self.dev, use) == 0
            w = self.ask("nvmlDeviceGetPowerUsage")
            r = {"name": self.name, "temp": self.ask("nvmlDeviceGetTemperature", 0),
                 "use": use[0] if ok else None, "mem_use": use[1] if ok else None,
                 "w": None if w is None else w / 1000, "clock": self.ask("nvmlDeviceGetClockInfo", 0),
                 "mem_clock": self.ask("nvmlDeviceGetClockInfo", 2),
                 "video_clock": self.ask("nvmlDeviceGetClockInfo", 3),
                 "pstate": self.ask("nvmlDeviceGetPerformanceState"),
                 "rx": self.ask("nvmlDeviceGetPcieThroughput", 1),
                 "tx": self.ask("nvmlDeviceGetPcieThroughput", 0),
                 "mem_used": mem.used, "mem_total": mem.total, "mem_free": mem.free}
            return r

    def offsets(self):
        out = []
        for kind in (0, 2):
            o = Offset(ctypes.sizeof(Offset) | 1 << 24, kind, 0)
            self.need(self.lib.nvmlDeviceGetClockOffsets(self.dev, ctypes.byref(o)))
            out.append(o.offset)
        return out

    def set_offsets(self, core, mem):
        with self.lock:
            for kind, v in ((0, core), (2, mem)):
                o = Offset(ctypes.sizeof(Offset) | 1 << 24, kind, 0, v)
                self.need(self.lib.nvmlDeviceSetClockOffsets(self.dev, ctypes.byref(o)))
            if self.offsets() != [core, mem]:
                raise Refused("The graphics card didn't take the clock offset")


class Faults:
    """Graphics driver faults ("Xid") as the kernel logs them."""

    def __init__(self):
        self.fd = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK)
        os.lseek(self.fd, 0, os.SEEK_END)

    def seen(self):
        found = False
        while True:
            try:
                found |= b"NVRM: Xid" in os.read(self.fd, 8192)
            except BlockingIOError:
                return found
            except BrokenPipeError:    # messages were overwritten before we got to them
                continue


# -- the service -------------------------------------------------------------------------
class Service:
    def __init__(self):
        self.lock = threading.RLock()
        self.ec, self.gpu, self.tuning, self.faults = None, None, None, None
        self.range, self.energy, self.cached = {}, {}, {}
        self.tune_lock = threading.Lock()

    def start(self):
        ec = EC()
        if quietly(ec.open):
            self.ec = ec
        gpu = Nvidia()
        if quietly(gpu.open):
            self.gpu = gpu
            quietly(self.start_tuning)
        quietly(run, "modprobe", "msr")
        self.aspm = self.aspm_allowed()
        threading.Thread(target=self.watch, daemon=True).start()

    @staticmethod
    def aspm_allowed():
        """Some firmware keeps PCIe power saving to itself; writing the current value shows it."""
        now = re.search(r"\[(\w+)\]", read(ASPM, ""))
        try:
            write(ASPM, now[1])
            return True
        except (OSError, TypeError):
            return False

    def start_tuning(self):
        if self.gpu.offsets() != [0, 0]:
            self.gpu.set_offsets(0, 0)       # start from a known state
        self.faults = Faults()
        t = Tuning(self.gpu.set_offsets)
        last = load(f"{KEEP}/tune.json").get("saved")
        if isinstance(last, list) and len(last) == 2 and all(type(v) is int for v in last):
            t.saved = last                   # offered again, never applied by itself
        self.tuning = t

    def watch(self):
        n = 0
        while True:
            time.sleep(1)
            n += 1
            if self.ec and n % 2 == 0:
                quietly(self.ec.watch, n // 2)
            if self.tuning and self.tuning.active:
                quietly(self.watch_tuning)

    def watch_tuning(self):
        with self.tune_lock:
            self.tuning.watch(time.monotonic(), self.faults.seen())

    def stop(self, *_):
        if self.tuning and self.tuning.active:
            quietly(self.gpu.set_offsets, 0, 0)
        if self.ec:
            if self.ec.custom:
                quietly(self.ec.factory_reset)
            if self.ec.too_hot:
                quietly(self.ec.set_boost, self.ec.boost_wanted)
            self.ec.close()
        os._exit(0)

    # -- readings --
    def cache(self, name, seconds, job):
        at, value = self.cached.get(name, (-1e9, None))
        if time.monotonic() - at > seconds:
            value = quietly(job)
            self.cached[name] = (time.monotonic(), value)
        return value

    def watts(self, zone):
        uj, now = num(f"{zone}/energy_uj"), time.monotonic()
        old = self.energy.get(zone)
        if uj is None:
            return None
        if old and now - old[1] < 0.5:       # too soon for a fair average
            return old[2]
        w = old and ((uj - old[0]) % (num(f"{zone}/max_energy_range_uj") or 1 << 60)) / 1e6 / (now - old[1])
        self.energy[zone] = (uj, now, w)
        return w

    @staticmethod
    def voltage(cpu):
        """Core voltage from IA32_PERF_STATUS."""
        try:
            with open(f"/dev/cpu/{cpu}/msr", "rb", buffering=0) as f:
                f.seek(0x198)
                return round((struct.unpack("<Q", f.read(8))[0] >> 32 & 0xFFFF) / 8192, 3) or None
        except OSError:
            return None

    def sensors(self, gpu):
        out = []

        def add(hw, sid, kind, name, value):
            if value is None:
                return
            value = round(value, 3)
            lo, hi = self.range.get(sid, (value, value))
            lo, hi = self.range[sid] = (min(lo, value), max(hi, value))
            out.append([hw, sid, kind, name, value, lo, hi])

        titles = {"coretemp": "Processor", "nvme": "SSD", "msi_wmi_platform": "Laptop fans",
                  "acpitz": "Firmware", "iwlwifi_1": "Wi-Fi card", "BAT1": "Battery", "ADP1": "Charger"}
        kinds = {"temp": ("Temperature", 1000), "fan": ("Fan", 1), "in": ("Voltage", 1000),
                 "curr": ("Current", 1000), "power": ("Power", 1e6)}
        fan_names = {"1": "CPU fan", "2": "GPU fan", "3": "GPU fan 2"} if self.ec else {}
        count = {}
        for d in sorted(glob.glob("/sys/class/hwmon/hwmon*"), key=lambda p: int(p.rsplit("hwmon", 1)[1])):
            chip = read(f"{d}/name", "?")
            i = count[chip] = count.get(chip, -1) + 1
            for path in sorted(glob.glob(f"{d}/*_input")):
                m = re.fullmatch(r"([a-z]+)(\d+)_input", os.path.basename(path))
                if not m or m[1] not in kinds:
                    continue
                kind, scale = kinds[m[1]]
                value = num(path, scale)
                if kind == "Fan" and not value and m[2] not in fan_names:
                    continue                  # a channel with no fan on it
                name = read(path.replace("_input", "_label")) or \
                    (fan_names.get(m[2]) if kind == "Fan" else None) or f"{kind} {m[2]}"
                add(titles.get(chip, chip), f"/{chip}/{i}/{kind.lower()}/{m[2]}", kind, name, value)
        cpu = "Processor"
        for i, (zone, name) in enumerate(((RAPL, "Package"), (f"{RAPL}:0", "Cores"), (f"{RAPL}:1", "Uncore"))):
            add(cpu, f"/coretemp/0/power/{i}", "Power", name, self.watts(zone))
        for i in range(os.cpu_count() or 0):
            add(cpu, f"/coretemp/0/clock/{i}", "Clock", f"Thread {i}", num(f"{CPU}/cpu{i}/cpufreq/scaling_cur_freq", 1000))
        seen = set()
        for i in range(os.cpu_count() or 0):
            core = read(f"{CPU}/cpu{i}/topology/core_id")
            if core not in seen:
                seen.add(core)
                add(cpu, f"/coretemp/0/voltage/{core}", "Voltage", f"Core {core}", self.voltage(i))
        add(cpu, "/coretemp/0/factor/0", "Factor", "Times slowed by heat",
            num(f"{CPU}/cpu0/thermal_throttle/package_throttle_count"))
        for z in sorted(glob.glob("/sys/class/thermal/thermal_zone*"), key=lambda p: int(p.rsplit("zone", 1)[1])):
            add("Thermal zones", f"/zones/0/temperature/{z.rsplit('zone', 1)[1]}", "Temperature",
                read(f"{z}/type", "?"), num(f"{z}/temp", 1000))
        if self.ec:
            for k, (_, _, t, s) in EC.FANS.items():
                add("Laptop fans", f"/msi_wmi_platform/0/temperature/{k}", "Temperature",
                    f"{k.upper()} as the fans see it", self.ec.get(t)[0])
                add("Laptop fans", f"/msi_wmi_platform/0/control/{k}", "Control", f"{k.upper()} fan", self.ec.get(s)[0])
        if gpu:
            g = "/gpu-nvidia/0"
            for sid, kind, name, key, scale in (
                    ("temperature/0", "Temperature", "GPU Core", "temp", 1), ("power/0", "Power", "GPU Board", "w", 1),
                    ("clock/0", "Clock", "GPU Core", "clock", 1), ("clock/1", "Clock", "GPU Memory", "mem_clock", 1),
                    ("clock/2", "Clock", "GPU Video", "video_clock", 1), ("load/0", "Load", "GPU Core", "use", 1),
                    ("load/1", "Load", "GPU Memory Controller", "mem_use", 1),
                    ("smalldata/0", "SmallData", "GPU Memory Used", "mem_used", 2**20),
                    ("smalldata/1", "SmallData", "GPU Memory Free", "mem_free", 2**20),
                    ("throughput/0", "Throughput", "PCIe Receive", "rx", 1e-3),
                    ("throughput/1", "Throughput", "PCIe Send", "tx", 1e-3),
                    ("factor/0", "Factor", "Performance state (0 is fastest)", "pstate", 1)):
                if gpu[key] is not None:
                    add(gpu["name"], f"{g}/{sid}", kind, name, gpu[key] / scale)
        for card in glob.glob("/sys/class/drm/card?"):
            if read(f"{card}/device/vendor") == "0x8086":
                add("Intel graphics", "/gpu-intel/0/clock/0", "Clock", "Graphics core", num(f"{card}/gt_act_freq_mhz"))
                add("Intel graphics", "/gpu-intel/0/clock/1", "Clock", "Requested", num(f"{card}/gt_cur_freq_mhz"))
        for b in glob.glob("/sys/class/power_supply/BAT*"):
            i = f"/{os.path.basename(b)}/0"
            full, design = num(f"{b}/charge_full"), num(f"{b}/charge_full_design")
            amps, volts = num(f"{b}/current_now", 1e6), num(f"{b}/voltage_now", 1e6)
            add("Battery", f"{i}/level/0", "Level", "Charge", num(f"{b}/capacity"))
            if full and design:
                add("Battery", f"{i}/level/1", "Level", "Health", 100 * full / design)
            if amps is not None and volts:
                add("Battery", f"{i}/power/0", "Power", "Flow", amps * volts)
        m = re.search(r"^\s*(\w+):\s+\d+\s+[\d.]+\s+(-?\d+)", read("/proc/net/wireless", ""), re.M)
        if m:
            add("Wi-Fi card", "/iwlwifi_1/0/signal/0", "Signal", "Signal", int(m[2]))
        return out

    # -- settings --
    def controls(self):
        rf = {read(f"{d}/type"): read(f"{d}/soft") for d in glob.glob("/sys/class/rfkill/*")}
        bl = next(iter(glob.glob("/sys/class/backlight/*")), "/nonexistent")
        bright, top = num(f"{bl}/brightness"), num(f"{bl}/max_brightness")
        prof = re.search(r"Power Profile: (\w+)", self.cache("profile", 15, lambda: run("system76-power", "profile")) or "")
        # The burst limit is the one that sticks; see set_watts.
        watts, cap = num(f"{RAPL_MMIO}/constraint_1_power_limit_uw", 1e6), num(f"{CPU}/intel_pstate/max_perf_pct")
        power_save = self.cache("powersave", 15, lambda: run("iw", "dev", wifi(), "get", "power_save"))
        igpu, aspm = intel(), self.aspm and re.search(r"\[(\w+)\]", read(ASPM, ""))
        c = {"turbo": read(f"{CPU}/intel_pstate/no_turbo") == "0", "cpu_cap": cap and int(cap),
             "cpu_watts": watts and min(45, round(watts)),
             "epp": read(f"{CPU}/cpu0/cpufreq/energy_performance_preference"),
             "gpu_clock": load(STATE).get("gpu_cap", 0) if self.gpu else None,
             "igpu_max": igpu and int(num(f"{igpu}/gt_max_freq_mhz") or 0),
             "profile": prof and prof[1].lower(), "aspm": aspm[1] if aspm else None,
             "wifi": rf.get("wlan") and rf["wlan"] == "0", "bluetooth": rf.get("bluetooth") and rf["bluetooth"] == "0",
             "wifi_powersave": None if not power_save else "on" in power_save.split(":")[-1],
             "bbr": read("/proc/sys/net/ipv4/tcp_congestion_control") == "bbr",
             "brightness": round(100 * bright / top) if top else None}
        if self.ec:
            c.update(self.ec.controls())
        return c

    def set(self, name, value):
        if not isinstance(name, str):
            raise Refused("Unknown setting")
        if name in SETTERS:
            SETTERS[name](value)
        elif not self.ec:
            raise Refused("Unknown setting" if name not in EC_SETTINGS else "Not available on this laptop")
        elif name == "fan_max":
            with self.ec.lock:
                self.ec.boost_wanted = flag(value)
                self.ec.set_boost(self.ec.boost_wanted or self.ec.too_hot)
        elif name == "fan_mode":
            choice(value, EC.MODES)
            with self.ec.lock:
                self.ec.base = value
                for p in self.ec.plans.values():
                    p.update(manual=None, on=False)
                self.ec.apply()
                self.ec.save()
        elif name in ("shift_mode", "charge_limit"):
            addr, table_ = (EC.SHIFT, EC.SHIFTS) if name == "shift_mode" else (EC.CHARGE, EC.CHARGES)
            self.ec.put(addr, table_[choice(value, table_)])
        elif name in ("fan:cpu", "fan:gpu"):
            k = name[4:]
            if value == "curve":
                if not self.ec.plans[k]["points"]:
                    raise Refused("Set up a curve for this fan first")
                self.ec.set_plan(k, on=True)
            else:
                self.ec.set_plan(k, manual=None if value == "auto" else whole(value, 30, 100))
        elif name in ("curve:cpu", "curve:gpu"):
            self.ec.set_plan(name[6:], points=parse_curve(value), on=True)
        else:
            raise Refused("Unknown setting")
        self.cached.clear()

    def tune(self, msg):
        if not self.tuning:
            raise Refused("This graphics card doesn't support clock offsets")
        now, t, action = time.monotonic(), self.tuning, msg.get("action")
        with self.tune_lock:
            if action == "try":
                if not t.active:
                    self.faults.seen()       # forget anything from before
                t.attempt(msg.get("core"), msg.get("mem"), now)
            elif action == "beat":
                t.beat(now)
            elif action == "keep":
                t.watch(now, self.faults.seen())
                t.keep(now)
                save(f"{KEEP}/tune.json", {"saved": t.saved})
            elif action == "undo":
                t.undo()
            elif action == "stock":
                t.stock()
            else:
                raise Refused("Unknown request")

    def state(self):
        with self.lock:
            gpu = quietly(self.gpu.readings) if self.gpu else None
            return {"sensors": self.sensors(gpu), "controls": self.controls(), "gpu": gpu,
                    "gpu_max": self.gpu and self.gpu.max_clock,
                    "igpu_range": intel() and [int(num(f"{intel()}/gt_RPn_freq_mhz") or 0), int(num(f"{intel()}/gt_RP0_freq_mhz") or 0)],
                    "fans": self.ec.fans() if self.ec else [], "too_hot": bool(self.ec and self.ec.too_hot),
                    "tune": self.tuning and self.tuning.plain()}

    def answer(self, line):
        try:
            msg = json.loads(line)
            op = msg.get("op")
            if op == "set":
                self.set(msg.get("name"), msg.get("value"))
            elif op == "tune":
                self.tune(msg)
                return {"ok": True, "data": self.tuning.plain()}
            elif op != "state":
                raise Refused("Unknown request")
            return {"ok": True, "data": self.state()}
        except Refused as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:
            print(f"request failed: {e!r}", file=sys.stderr, flush=True)
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}

    def talk(self, conn):
        with conn, conn.makefile("rb") as f:
            while line := f.readline(4096):
                conn.sendall(json.dumps(self.answer(line)).encode() + b"\n")

    def serve(self):
        os.makedirs(os.path.dirname(SOCKET), exist_ok=True)
        if os.path.exists(SOCKET):
            os.unlink(SOCKET)
        s = socket.socket(socket.AF_UNIX)
        old = os.umask(0o177)
        s.bind(SOCKET)
        os.umask(old)
        os.chown(SOCKET, int(os.environ["SANGUINE_UID"]), 0)
        s.listen(8)
        while True:
            conn, _ = s.accept()
            threading.Thread(target=lambda c: quietly(self.talk, c), args=(conn,), daemon=True).start()


# -- settings that don't involve the controller --------------------------------------------
def flag(v):
    if not isinstance(v, bool):
        raise Refused("Expected on or off")
    return v


def choice(v, choices):
    if not isinstance(v, str) or v not in choices:
        raise Refused("Not one of the allowed values")
    return v


def wifi():
    found = glob.glob("/sys/class/net/*/wireless")
    if not found:
        raise Refused("No Wi-Fi adapter found")
    return found[0].split("/")[4]


def intel():
    return next((c for c in glob.glob("/sys/class/drm/card?") if os.path.exists(f"{c}/gt_max_freq_mhz")), None)


def set_watts(v):
    """45 W is stock, with its 55 W burst limit. Below that the burst limit
    (constraint 1) does the capping: thermald keeps rewriting constraint 0."""
    whole(v, 15, 45)
    write(f"{RAPL_MMIO}/constraint_0_power_limit_uw", v * 1_000_000)
    write(f"{RAPL_MMIO}/constraint_1_power_limit_uw", (55 if v == 45 else v) * 1_000_000)


def set_epp(v):
    choice(v, (read(f"{CPU}/cpu0/cpufreq/energy_performance_available_preferences") or "").split())
    if v != "performance" and read(f"{CPU}/cpu0/cpufreq/scaling_governor") == "performance":
        raise Refused("The Performance power profile keeps this on High. Choose another profile first")
    for path in glob.glob(f"{CPU}/cpu[0-9]*/cpufreq/energy_performance_preference"):
        write(path, v)


def set_gpu_clock(v):
    if whole(v, 0, 5000):
        whole(v, 600, 5000)
        run("nvidia-smi", "-i", "0", "-lgc", f"210,{v}")
    else:
        run("nvidia-smi", "-i", "0", "-rgc")
    write(STATE, json.dumps({"gpu_cap": v}))


def set_igpu(v):
    card = intel()
    if not card:
        raise Refused("No Intel graphics found")
    write(f"{card}/gt_max_freq_mhz", whole(v, int(num(f"{card}/gt_RPn_freq_mhz")), int(num(f"{card}/gt_RP0_freq_mhz"))))


def set_bbr(v):
    if flag(v):
        run("modprobe", "tcp_bbr")
    run("sysctl", "-w", f"net.ipv4.tcp_congestion_control={'bbr' if v else 'cubic'}")


def set_brightness(v):
    whole(v, 5, 100)
    found = glob.glob("/sys/class/backlight/*")
    if not found:
        raise Refused("No screen brightness control found")
    write(f"{found[0]}/brightness", round(int(read(f"{found[0]}/max_brightness")) * v / 100))


EC_SETTINGS = ("fan_max", "fan_mode", "shift_mode", "charge_limit", "fan:cpu", "fan:gpu", "curve:cpu", "curve:gpu")
SETTERS = {
    "turbo": lambda v: write(f"{CPU}/intel_pstate/no_turbo", 0 if flag(v) else 1),
    "cpu_cap": lambda v: write(f"{CPU}/intel_pstate/max_perf_pct", whole(v, 40, 100)),
    "cpu_watts": set_watts,
    "epp": set_epp,
    "gpu_clock": set_gpu_clock,
    "igpu_max": set_igpu,
    "profile": lambda v: run("system76-power", "profile", choice(v, ("battery", "balanced", "performance"))),
    "aspm": lambda v: write(ASPM, choice(v, ("default", "performance", "powersave", "powersupersave"))),
    "wifi": lambda v: run("nmcli", "radio", "wifi", "on" if flag(v) else "off"),
    "bluetooth": lambda v: run("rfkill", "unblock" if flag(v) else "block", "bluetooth"),
    "wifi_powersave": lambda v: run("iw", "dev", wifi(), "set", "power_save", "on" if flag(v) else "off"),
    "bbr": set_bbr,
    "brightness": set_brightness,
}


if __name__ == "__main__":
    service = Service()
    signal.signal(signal.SIGTERM, service.stop)
    signal.signal(signal.SIGINT, service.stop)
    service.start()
    service.serve()
