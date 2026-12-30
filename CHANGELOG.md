# Changelog

## 3.0.0 - 2026-12-30

- Linux edition for the MSI Creator Z16: the same dashboard, with a sensor list, fan curves, GPU tuning
  and profiles, plus laptop controls
- The Linux helper is now a root-owned service instead of a script started through sudo
- The page only redraws what is on screen

## 2.2.0 - 2026-12-30

- Graphics card tuning: core and memory clock offsets with a built-in stability test
- Automatic undo after an error, crash, freeze or driver reset
- Simulated tests for every undo path

Update with `install.ps1 -WithHelper`; the helper has changed.

## 2.1.0 - 2026-12-30

- Fan curves: drag points on a graph, follow CPU, GPU or the hotter one, start from a preset
- Curves run in the helper, so they work with the window closed and resume at sign-in
- Simulated tests for curves and the overheating safeguard

Update with `install.ps1 -WithHelper`; the helper has changed.

## 2.0.0 - 2026-12-30

- Administrator helper with every sensor, including voltages
- Fan speeds and Max fans, GPU power limit and clock cap
- Wi-Fi, Ethernet and Bluetooth switches, wired card tuning
- Profiles; new fan, voltage and disk charts
- Security: no longer uses LibreHardwareMonitor's web server, which lets any web page change fan
  speeds. If you turned it on for 1.0, turn it off.

## 1.0.0 - 2026-12-29

First Windows release: dashboard, history charts, CPU turbo, speed cap and power mode controls,
desktop shortcut, optional LibreHardwareMonitor readings.
