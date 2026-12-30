# How it works

`app.py` starts a small web server on `127.0.0.1:8765` (another free port if that is taken) and
opens it in Microsoft Edge's app mode with a private profile in `%LOCALAPPDATA%\Sanguine`.
Closing the window stops the server. Opening Sanguine again while it runs opens a second window.

| File | Job |
|---|---|
| `app.py` | Window and lifetime |
| `server.py` | Sampling, settings, HTTP |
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
| CPU temperature, CPU power, case fans | LibreHardwareMonitor, if running |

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

## Preview in a browser

`python server.py`, then open <http://127.0.0.1:8765>.
