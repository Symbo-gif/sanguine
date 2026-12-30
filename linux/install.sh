#!/bin/sh
# Installs Sanguine for the current user, and its helper service for the settings that need
# administrator rights. Run it again to update. To remove everything: sh install.sh --remove
set -eu
src=$(dirname "$(dirname "$(readlink -f "$0")")")
data=${XDG_DATA_HOME:-${HOME:?}/.local/share}
app=$data/sanguine
icon=$data/icons/hicolor/scalable/apps/sanguine.svg
entry=$data/applications/sanguine.desktop
files="server.py hardware.py index.html sanguine.svg linux/app.py linux/monitor.py linux/gputest.py
linux/helper.py linux/rules.py linux/install.sh"

if [ "$(id -u)" = 0 ]; then
  echo "Run this as yourself, not root. It asks for sudo when it needs it." >&2
  exit 1
fi

if [ "${1:-}" = "--remove" ]; then
  sudo systemctl disable --now sanguine-helper 2>/dev/null || true
  sudo rm -f /etc/systemd/system/sanguine-helper.service
  sudo rm -f /usr/local/lib/sanguine/helper.py /usr/local/lib/sanguine/rules.py
  sudo rm -f /var/lib/sanguine/fans.json /var/lib/sanguine/tune.json
  sudo rmdir /usr/local/lib/sanguine /var/lib/sanguine 2>/dev/null || true
  sudo systemctl daemon-reload
  for f in $files; do rm -f "${app:?}/${f:?}"; done
  rm -f "${app:?}"/__pycache__/*.pyc "${app:?}"/linux/__pycache__/*.pyc
  rmdir "$app/linux/__pycache__" "$app/__pycache__" "$app/linux" "$app" 2>/dev/null || true
  rm -f "${icon:?}" "${entry:?}"
  echo "Sanguine has been removed. Fans are back under the laptop's own control."
  exit
fi

python3 - <<'PY' || { echo "Install what's missing with: sudo apt install python3-psutil python3-gi gir1.2-gtk-3.0 libwebkit2gtk-4.1-0" >&2; exit 1; }
import ctypes, gi, psutil
gi.require_version("Gtk", "3.0")
ctypes.CDLL("libwebkit2gtk-4.1.so.0")
PY

mkdir -p "$app/linux" "$(dirname "$icon")" "$(dirname "$entry")"
if [ "$src" != "$app" ]; then
  for f in $files; do cp "$src/$f" "$app/$f"; done
  # version 1 kept these here
  rm -f "${app:?}/app.py" "${app:?}/helper.py" "${app:?}/install.sh"
fi
cp "$app/sanguine.svg" "$icon"
cat > "$entry" <<END
[Desktop Entry]
Type=Application
Name=Sanguine
GenericName=System Monitor
Comment=Watch temperatures and control fans, power and network
Exec=/usr/bin/python3 "$app/linux/app.py"
Icon=sanguine
Terminal=false
Categories=System;Monitor;
Keywords=vitals;temperature;fan;cooling;cpu;gpu;performance;heat;
StartupNotify=true
StartupWMClass=sanguine
END
update-desktop-database "$data/applications" 2>/dev/null || true
desk=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
if [ -d "$desk" ] && [ "$desk" != "$HOME" ]; then
  cp "$entry" "$desk/sanguine.desktop"
  chmod +x "$desk/sanguine.desktop"
fi

# The helper runs as root, so it lives where only root can change it.
sudo install -d -m 755 /usr/local/lib/sanguine
sudo install -m 644 "$app/linux/helper.py" "$app/linux/rules.py" /usr/local/lib/sanguine/
sudo tee /etc/systemd/system/sanguine-helper.service >/dev/null <<END
[Unit]
Description=Sanguine helper (fans, power and sensors)
After=system76-power.service thermald.service

[Service]
ExecStart=/usr/bin/python3 -B -I /usr/local/lib/sanguine/helper.py
Environment=SANGUINE_UID=$(id -u)
RuntimeDirectory=sanguine
StateDirectory=sanguine
StateDirectoryMode=0700
UMask=0022
Restart=on-failure
RestartSec=3
TimeoutStopSec=15
NoNewPrivileges=yes
ProtectHome=yes
ProtectSystem=full
PrivateTmp=yes
RestrictAddressFamilies=AF_UNIX AF_NETLINK

[Install]
WantedBy=multi-user.target
END
sudo systemctl daemon-reload
sudo systemctl enable --quiet sanguine-helper
sudo systemctl restart sanguine-helper
echo "Sanguine is installed. Open it from your app launcher or desktop."
