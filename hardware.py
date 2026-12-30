"""The dashboard's side of the administrator helper, plus the Bluetooth switch."""
import json
import os
import subprocess
import threading

PIPE = r"\\.\pipe\sanguine-helper"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# The settings the helper owns; everything else is applied without administrator rights.
PREFIXES = ("fan:", "curve:", "nic:", "adapter:")
NAMES = ("fan_max", "gpu_power", "gpu_clock")


class Helper:
    """One connection to the helper, one request at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pipe = None

    def connect(self):
        return open(PIPE, "r+b", buffering=0)

    def call(self, **msg):
        with self.lock:
            try:
                if self.pipe is None:
                    self.pipe = self.connect()
                self.pipe.write(json.dumps(msg).encode() + b"\n")
                parts = []
                while not parts or not parts[-1].endswith(b"\n"):
                    part = self.pipe.read(1 << 16)
                    if not part:
                        raise OSError("closed")
                    parts.append(part)
            except OSError:
                if self.pipe:
                    self.pipe.close()
                self.pipe = None
                raise RuntimeError("The Sanguine helper isn't running") from None
        reply = json.loads(b"".join(parts))
        if not reply["ok"]:
            raise RuntimeError(reply["error"])
        return reply["data"]


def owns(name):
    return name in NAMES or name.startswith(PREFIXES)


def controls(hw):
    """The helper's settings as one flat {name: value}."""
    c = {"fan_max": hw["fan_max"], "gpu_power": hw["gpu"].get("power"),
         "gpu_clock": hw["gpu"].get("clock_cap")}
    for f in hw["fans"]:
        c["fan:" + f["id"]] = f["manual"] if f["mode"] == "manual" else f["mode"]
        c["curve:" + f["id"]] = f["curve"]
    for a in hw["adapters"]:
        c["adapter:" + a["name"]] = a["enabled"]
    for key, on in hw["nic"].items():
        c["nic:" + key] = on
    return c


def vitals(hw):
    """The headline readings, picked out of the full sensor list.

    A sensor is [hardware, id, type, name, value, min, max]."""
    names = {f["id"].replace("/control/", "/fan/"): f["name"] for f in hw["fans"]}
    v = {"cpu_temp": None, "gpu_hot": None, "ram_temp": None, "cpu_w": None,
         "cpu_v": None, "gpu_v": None, "fans": []}
    cpu_temps, vids, dimms = {}, [], []
    for _, sid, kind, name, value, _, _ in hw["sensors"]:
        if value is None:
            continue
        cpu = sid.startswith(("/amdcpu/", "/intelcpu/"))
        if kind == "Temperature":
            if cpu:
                cpu_temps[name] = value
            elif sid.startswith("/gpu") and name == "GPU Hot Spot":
                v["gpu_hot"] = value
            elif sid.startswith("/memory/dimm") and name.startswith("DIMM"):
                dimms.append(value)
        elif kind == "Power" and cpu and "Package" in name:
            v["cpu_w"] = value
        elif kind == "Voltage":
            if cpu and name.endswith("VID"):
                vids.append(value)
            elif sid.startswith("/gpu") and name == "GPU Core Voltage":
                v["gpu_v"] = value
        elif kind == "Fan" and value > 0:
            v["fans"].append([names.get(sid, name), round(value), sid.startswith("/gpu")])
    v["cpu_temp"] = next((cpu_temps[n] for n in ("Core (Tctl/Tdie)", "CPU Package", "Core (Tctl)")
                          if n in cpu_temps), max(cpu_temps.values(), default=None))
    v["cpu_v"] = max(vids, default=None)
    v["ram_temp"] = max(dimms, default=None)
    return v


# -- Bluetooth: the same switch as Windows' quick settings, no administrator rights -------
RADIO = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$as = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $as.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(5000); $t.Result }
[void][Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime]
$all = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$bt = $all | Where-Object { $_.Kind -eq 'Bluetooth' } | Select-Object -First 1
if ($bt) {
  if ($env:SANGUINE_RADIO) {
    [void](Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]))
    [void](Await ($bt.SetStateAsync($env:SANGUINE_RADIO)) ([Windows.Devices.Radios.RadioAccessStatus]))
  }
  "$($bt.State)"
}
"""


def bluetooth(turn=None):
    """Read the Bluetooth switch, or set it first. None if there is no adapter."""
    env = {**os.environ, "SANGUINE_RADIO": "" if turn is None else "On" if turn else "Off"}
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                       r"System32\WindowsPowerShell\v1.0\powershell.exe")
    try:
        text = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", RADIO], env=env,
                              capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {"On": True, "Off": False}.get(text)
