# Troubleshooting

**Nothing opens.** Run `python app.py` in the Sanguine folder to see the error. Run `install.ps1`
again if Python has been upgraded or the folder moved.

**GPU fields show a dash.** Check that `nvidia-smi` runs in a terminal.

**GPU power is missing.** Some cards do not report it; the Power chart is then hidden.

**CPU temperature, fans or GPU controls are missing.** The helper isn't running. Check that "Sanguine
Helper" is running in Task Scheduler, or run `install.ps1 -WithHelper` again. The result is in
`C:\Users\Public\sanguine-helper-install.log`.

**I turned off my network and can't get back online.** Sanguine works offline: turn it back on there,
or in Settings > Network & internet > Advanced network settings.

**My graphics card tuning is gone.** Offsets last until a restart, or until the graphics driver
resets. Use "Retest last good" to bring the last one back.

**A control says it was not changed.** A group policy or the PC maker's software may own that
setting. OMEN Gaming Hub can also change the power mode.

**Linux: there are no controls.** Check the helper with `systemctl status sanguine-helper` and
`journalctl -u sanguine-helper`, or run `linux/install.sh` again.

**Linux: a control is missing.** Hidden controls aren't available on that laptop. For example, some
firmware blocks PCIe power saving.

**"Sanguine has stopped receiving readings."** Close the window and open it again.
