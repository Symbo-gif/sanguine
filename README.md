# Sanguine

A blood-red system monitor for Windows: temperatures, usage and history in one window, with a few
safe controls for CPU speed and power mode. No administrator rights, no account, no telemetry.

![The Sanguine dashboard](docs/screenshot.png)

## Features

- Large temperature readout whose background warms from black to red
- GPU temperature, use, clock, memory and fan (NVIDIA, through `nvidia-smi`)
- CPU use per thread and average clock, memory, page file, drives, network
- SSD temperature, firmware thermal zones, router response time
- History charts for 5 minutes, 15 minutes or 1 hour, with a table view
- Busiest processes, with a Stop button for your own
- Controls: CPU turbo, CPU speed cap, Windows power mode, and a one-click reset
- Desktop and Start menu shortcuts with their own icon

## Install

You need Windows 10 or 11, [Python 3.10+](https://www.python.org/downloads/) and Microsoft Edge
(already part of Windows).

```powershell
git clone https://github.com/Symbo-gif/sanguine
```

```powershell
powershell -ExecutionPolicy Bypass -File sanguine\install.ps1
```

The installer adds [psutil](https://pypi.org/project/psutil/) if it is missing and creates the
shortcuts. Sanguine runs from the folder you cloned, so keep it (or run the installer again after
moving it). To remove it: `install.ps1 -Remove`, then delete the folder.

## CPU temperature

Windows does not let a normal program read the processor's temperature. Without extra help,
Sanguine shows the GPU temperature as its headline and leaves CPU temperature blank.

To add it, run [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
as administrator and turn on **Options > Remote Web Server > Run** (port 8085). Sanguine picks it up
within a few seconds and shows CPU temperature, CPU power and any fan speeds it reports. It needs
a kernel driver, so read its notes and decide for yourself. Its web server is reachable from your
network unless your firewall blocks it.

This route is covered by a parser test but has not yet been tried against a live
LibreHardwareMonitor.

## Limits

- Fan speed **control** is not included. On HP OMEN desktops use OMEN Gaming Hub.
- GPU readings need an NVIDIA card. Without one those fields show a dash.
- Developed on one machine: an HP OMEN 16L (Ryzen 7 8700F, RTX 4060), Windows 11.

## Documentation

- [How it works](docs/how-it-works.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Contributing](CONTRIBUTING.md)
- [Security](SECURITY.md)
- [Changelog](CHANGELOG.md)

Sanguine began as a Linux app for an MSI laptop; this is its Windows desktop edition.

## License

[MIT](LICENSE)
