#!/usr/bin/env python3
"""Sanguine: this laptop's temperatures, usage and settings in one window.

The window is GTK 3 with a WebKitGTK view. Only WebKitGTK's library is needed, not its
Python bindings, so the few calls that have no GObject property go through ctypes.
"""
import ctypes
import os
import signal
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# WebKit's GPU buffer path often shows a blank window with NVIDIA's driver on Wayland.
os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, GObject, Gtk

import server

NAME, ID = "Sanguine", "sanguine"
CSS = b"""
window, headerbar { background: #000; }
headerbar { min-height: 38px; border: 0; box-shadow: none; padding: 0 8px; }
headerbar button { background: none; border: 0; box-shadow: none; color: #ae9693; }
headerbar button:hover { background: #8f0b18; color: #fff; }
"""

wk = ctypes.CDLL("libwebkit2gtk-4.1.so.0")
wk.webkit_web_view_get_type.restype = ctypes.c_size_t
wk.webkit_web_view_load_uri.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
wk.webkit_web_view_set_background_color.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
ctypes.pythonapi.PyCapsule_GetPointer.restype = ctypes.c_void_p
ctypes.pythonapi.PyCapsule_GetPointer.argtypes = [ctypes.py_object, ctypes.c_char_p]


def pointer(obj):
    return ctypes.pythonapi.PyCapsule_GetPointer(obj.__gpointer__, None)


def web_view(url):
    for kind in ("web_view", "web_context", "website_data_manager"):
        getattr(wk, f"webkit_{kind}_get_type")()  # registers the type with GObject
    data = GObject.new(GObject.type_from_name("WebKitWebsiteDataManager"), is_ephemeral=True)
    context = GObject.new(GObject.type_from_name("WebKitWebContext"), website_data_manager=data)
    view = GObject.new(GObject.type_from_name("WebKitWebView"), web_context=context)
    black = (ctypes.c_double * 4)(0, 0, 0, 1)
    wk.webkit_web_view_set_background_color(pointer(view), black)
    view.connect("context-menu", lambda *a: True)
    wk.webkit_web_view_load_uri(pointer(view), url.encode())
    return view


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="local.sanguine.Sanguine")
        self.window = None

    def do_activate(self):
        if self.window:  # opened a second time: bring the first window forward
            return self.window.present()
        srv = server.create()
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.window = Gtk.ApplicationWindow(application=self, title=NAME, icon_name=ID)
        self.window.set_default_size(1240, 900)
        bar = Gtk.HeaderBar(show_close_button=True, custom_title=Gtk.Label())
        self.window.set_titlebar(bar)
        self.view = web_view(f"http://127.0.0.1:{srv.server_address[1]}/")
        self.window.add(self.view)
        self.window.show_all()
        self.view.grab_focus()


def main():
    GLib.set_prgname(ID)  # ties the window to sanguine.desktop, and so to its icon
    GLib.set_application_name(NAME)
    app = App()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: app.quit())
    return app.run(None)


if __name__ == "__main__":
    raise SystemExit(main())
