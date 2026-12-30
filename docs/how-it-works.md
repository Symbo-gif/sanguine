# How it works

`app.py` starts a small web server on `127.0.0.1:8765` (another free port if that is taken) and
opens it in Microsoft Edge's app mode with a private profile in `%LOCALAPPDATA%\Sanguine`.
Closing the window stops the server. Opening Sanguine again while it runs opens a second window.

| File | Job |
|---|---|
| `app.py` | Window and lifetime |
| `server.py` | Sampling, settings, HTTP |
| `hardware.py` | Talks to the helper; Bluetooth switch |
| `helper/Cooling.cs` | Fan curves and the overheating safeguard |
| `helper/Tuning.cs` | When a clock offset is kept or undone |
| `helper/SanguineHelper.cs` | Administrator side: sensors, fans, GPU, network |
| `winapi.py` | Power settings, drive temperature, performance counters |
| `index.html` | The dashboard, with no external resources |

## Where readings come from

| Reading | Source |
|---|---|
| CPU use, memory, drives, network, processes | psutil |
| CPU clock | base clock x the `% Processor Performance` counter |
| GPU | `nvidia-smi` |
| SSD temperature | the drive's storage temperature property (first physical drive) |
| Thermal zones | `typeperf`; the PC maker decides what each zone measures |
| Everything else | the helper, through LibreHardwareMonitorLib |

Samples are taken every 2 seconds and one hour is kept in memory. Nothing is written to disk.

## What the controls change

| Control | Windows setting |
|---|---|
| CPU turbo | Processor performance boost mode (on = Aggressive, off = Disabled) |
| CPU speed cap | Maximum processor state |
| Windows power mode | The power mode overlay |

The first two edit your **active power plan** and stay in effect after Sanguine closes.
"Reset cooling and performance" sets turbo on, cap 100% and power mode Balanced.
Turbo "on" means Aggressive, so a custom boost mode you had set is not restored.

## The helper

`install-helper.ps1` compiles the C# files with the C# compiler built into Windows, puts it in
`C:\Program Files\Sanguine Helper` with a copy of your LibreHardwareMonitor libraries, and starts it at
sign-in with administrator rights through the scheduled task "Sanguine Helper".

- It listens on a named pipe that only you can open, only from this PC. There is no network port.
- It accepts a fixed list of settings and checks every value.
- Fans: on HP OMEN desktops HP's own fan service keeps pulling speeds back to automatic, so the
  helper writes a held speed again every second. If the helper stops, HP's service takes over.
- GPU: `nvidia-smi` power limit and clock lock. Network: `Enable-`/`Disable-NetAdapter` and
  `Set-NetAdapterAdvancedProperty`.

Settings hold when the dashboard window is closed.

### Fan curves

A curve has 2 to 8 points and follows the CPU, the GPU or the hotter of the two. The helper checks it
every second. Rising temperatures are eased in over a few seconds so short spikes don't rev the fan;
falling ones wait for a 3-degree drop, and speed then eases down by at most 2% a second. Curves are
saved in `C:\Program Files\Sanguine Helper\curves.json` and resume at sign-in. Profiles leave fans that
are on a curve alone; "Reset cooling and performance" returns them to automatic but keeps the curve.

### Graphics card tuning

Offsets shift the card's clock at each voltage, through NVIDIA's management library (NVML). To
undervolt, combine a positive core offset with a clock cap: the card reaches the capped speed at a
lower voltage.

1. The page uses WebGL to work out a set of answers at the current setting: integer and decimal maths
   plus scattered reads across 512 MB of video memory.
2. It asks the helper to apply the new offset **on trial**.
3. For 3 minutes it repeats the work, and every answer must match bit for bit.
4. It sends the helper a sign of life every couple of seconds. After 10 seconds of silence the helper
   goes back to the last kept setting by itself, so a frozen page or driver can't leave it applied.
5. Only then can it be kept. The helper refuses to keep anything tested for under 50 seconds.

While an offset is active the helper also watches the Windows event log for graphics driver resets
and returns to stock if it sees one. The last setting that passed is offered again after a restart,
but has to be retested.

## Linux

`server.py`, `hardware.py` and `index.html` are shared. The rest is in `linux/`:

| File | Job |
|---|---|
| `app.py` | The window (GTK and WebKitGTK) |
| `monitor.py` | Readings from `/sys` and psutil |
| `helper.py` | Root service: sensors, fans, GPU, power, network |
| `rules.py` | Fan tables and when a clock offset is kept or undone |
| `gputest.py` | The stability test, on the NVIDIA card through EGL |

- `sanguine-helper.service` runs root-owned files from `/usr/local/lib/sanguine`. It listens on
  `/run/sanguine/helper.sock`, which only you and root can open, and can't open network connections.
- Fans, MSI power mode and charge limit are registers in the embedded controller, reached with `ec_sys`. The
  map comes from the msi-ec driver. Factory fan tables are saved before the first change and put
  back when the helper stops.
- The window is usually drawn by the Intel chip, so the GPU test runs in its own process.
- Driver faults are spotted as `NVRM: Xid` lines in the kernel log.

## Preview in a browser

`python server.py`, then open <http://127.0.0.1:8765>.
