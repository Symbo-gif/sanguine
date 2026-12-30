#!/usr/bin/env python3
"""Sanguine: this PC's temperatures, usage and settings in one window.

The window is Microsoft Edge in app mode (no tabs, no address bar) with its own
profile. Edge ships with Windows, so there is nothing extra to install. The
server stops when the window is closed.
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

PORT = 8765
DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Sanguine"


def message(text):
    ctypes.windll.user32.MessageBoxW(None, text, "Sanguine", 0x10)


def find_edge():
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        exe = Path(os.environ.get(root, "")) / "Microsoft/Edge/Application/msedge.exe"
        if exe.is_file():
            return str(exe)
    return shutil.which("msedge")


def already_running(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url + "ping", timeout=2) as r:
            return json.load(r).get("app") == "sanguine"
    except (OSError, ValueError, AttributeError):
        return False


def window(edge, url):
    return subprocess.Popen([
        edge, f"--app={url}", f"--user-data-dir={DATA / 'window'}", "--window-size=1280,920",
        "--no-first-run", "--no-default-browser-check", "--disable-background-mode",
        "--disable-sync", "--disable-extensions"])


def main():
    # Without this the taskbar groups the window with Edge.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Symbo.Sanguine")
    url = f"http://127.0.0.1:{PORT}/"
    edge = find_edge()
    if already_running(url):
        return window(edge, url) if edge else webbrowser.open(url)

    try:
        import server
        try:
            srv = server.create(PORT)
        except OSError:  # something else owns the usual port
            srv = server.create(0)
            url = f"http://127.0.0.1:{srv.server_address[1]}/"
    except ImportError as e:
        return message(f"A part is missing: {e}\n\nRun install.ps1 again.")

    if not edge:
        webbrowser.open(url)
        return srv.serve_forever()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    DATA.mkdir(parents=True, exist_ok=True)
    window(edge, url).wait()
    srv.shutdown()


if __name__ == "__main__":
    sys.exit(main() and None)
