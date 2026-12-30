# Sanguine

A blood-red control dashboard for Windows gaming PCs: every sensor, live history, and real control
of fans, graphics card, processor and network in one window. No account, no telemetry.

![The Sanguine dashboard](docs/screenshot.png)

## Features

- **Vitals:** CPU, GPU, hot spot, SSD and memory temperatures, fan speeds, CPU power, voltages,
  clocks, load, network and disk, with up to an hour of charts
- **All sensors:** everything the hardware reports (192 on the test PC), with low, high and a filter
- **Cooling:** a drag-to-edit curve, fixed speed or automatic mode for each fan, and a Max fans switch
- **Graphics card:** power limit, clock cap, and core and memory clock offsets with a stability test
  that undoes a bad setting (NVIDIA)
- **Processor:** turbo, speed cap, Windows power mode
- **Network:** Wi-Fi, Ethernet and Bluetooth switches, plus wired card tuning (Energy-Efficient
  Ethernet, Green Ethernet, interrupt moderation, flow control, Wake on LAN)
- **Profiles:** Quiet, Balanced, Cool and Performance in one click
- Busiest processes, with a Stop button for your own

![Editing a fan curve](docs/fan-curve.jpg)

![Testing a graphics card setting](docs/gpu-test.jpg)

## Install

You need Windows 10 or 11, [Python 3.10+](https://www.python.org/downloads/) and Microsoft Edge
(already part of Windows). For fan, GPU and network controls you also need
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor), which
installs the PawnIO kernel driver:

```powershell
winget install --id LibreHardwareMonitor.LibreHardwareMonitor -e
```

```powershell
git clone https://github.com/Symbo-gif/sanguine
```

```powershell
powershell -ExecutionPolicy Bypass -File sanguine\install.ps1 -WithHelper
```

Windows asks for administrator approval once. Leave out `-WithHelper` for a basic monitor that never
needs it: you lose fan, GPU and adapter controls, CPU temperature, voltages and the sensor list.

Sanguine runs from the folder you cloned, so keep it. To remove everything, run
`helper\install-helper.ps1 -Remove` as administrator, then `install.ps1 -Remove`, and delete the folder.

## Coming from 1.0

Version 1.0 suggested turning on LibreHardwareMonitor's **Remote Web Server**. Please turn it off.
In 0.9.6 it accepts fan commands without a password and lets any web page call it. The helper
replaces it.

## Safety

- Fixed speeds and curves can't go below 30%, and a curve can't slow down as it gets hotter.
- At 95°C CPU or 87°C GPU, fans on a fixed speed or curve go to full speed until things cool by 10°C. If the CPU
  temperature can't be read, fans return to automatic.
- GPU power and clock limits stay within the range the card itself reports. Voltage is never changed.
- Clock offsets are limited to -300 to +200 MHz (core) and -500 to +1000 MHz (memory). A new one is
  only kept after a 3-minute test. If the test finds an error, crashes or freezes, it is undone.
- If the graphics driver resets later, for example in a game, offsets go back to stock. They are never
  applied at startup.
- **Overclocking can still crash games, the driver or the PC, and lose unsaved work.** It may affect
  your warranty.
- Fixed fan speeds and GPU limits return to normal after a restart. Fan curves, CPU, power mode and
  network card settings stay.
- Changing hardware settings is at your own risk.

## Limits

- Tested on one machine: an HP OMEN 16L (board 8D31, Ryzen 7 8700F, RTX 4060), Windows 11. Other
  boards show whichever fans LibreHardwareMonitor can control.
- The "CPU fan" and "Case fan" names on that board are inferred from how they behave.
- Not yet tried on real hardware: turning off Ethernet or Bluetooth, the wired card tuning switches. The
  overheating safeguard and the undo after a real driver reset have been tested in simulation only.
- The stability test is a good first check, not proof. Some games push a card harder.
- Ryzen package power in watts can be read but not set. Use turbo, the speed cap and power mode.
- Some cards, including the test one, don't report GPU power draw.

## Documentation

- [How it works](docs/how-it-works.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Contributing](CONTRIBUTING.md)
- [Security](SECURITY.md)
- [Changelog](CHANGELOG.md)

Sanguine began as a Linux app for an MSI laptop; this is its Windows desktop edition.

## License

[MIT](LICENSE)
