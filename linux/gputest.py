#!/usr/bin/env python3
"""The graphics card stability test, run on the NVIDIA card itself.

Laptops usually draw their windows on the processor's graphics, so a test inside the window
would check the wrong chip. This opens the card directly through EGL, without a window, and
runs the same shaders as index.html. It prints a line of JSON when the right answers are
known, waits for "go", then reports as it checks. It ends when its input closes.
"""
import argparse
import array
import ctypes as C
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

TEX, FBO, COLOR, RGBA32UI, RGBA_INT, UINT = 0x0DE1, 0x8D40, 0x8CE0, 0x8D70, 0x8D99, 0x1405
OUT = 512


def say(**kw):
    print(json.dumps(kw), flush=True)


def give_up(why):
    say(error=why)
    os._exit(1)


def shaders():
    here = Path(__file__).resolve().parent.parent
    page = (here / "index.html").read_text(encoding="utf-8")
    return {n: re.search(rf"const {n} = `(.*?)`;", page, re.S)[1].encode() for n in ("VS", "FILL", "WORK")}


def open_card(vendor):
    egl = C.CDLL("libEGL.so.1")
    egl.eglGetProcAddress.restype = egl.eglCreateContext.restype = C.c_void_p
    egl.eglQueryString.restype = C.c_char_p
    query = C.CFUNCTYPE(C.c_uint, C.c_int, C.POINTER(C.c_void_p), C.POINTER(C.c_int))(
        egl.eglGetProcAddress(b"eglQueryDevicesEXT"))
    display = C.CFUNCTYPE(C.c_void_p, C.c_int, C.c_void_p, C.c_void_p)(
        egl.eglGetProcAddress(b"eglGetPlatformDisplayEXT"))
    devices, n = (C.c_void_p * 16)(), C.c_int()
    query(16, devices, C.byref(n))
    for dev in devices[:n.value]:
        dpy = C.c_void_p(display(0x313F, dev, None))
        if not dpy or not egl.eglInitialize(dpy, None, None):
            continue
        if vendor not in egl.eglQueryString(dpy, 0x3053).lower():
            egl.eglTerminate(dpy)
            continue
        egl.eglBindAPI(0x30A0)
        want = (C.c_int * 5)(0x3033, 1, 0x3040, 0x40, 0x3038)
        config = C.c_void_p()
        egl.eglChooseConfig(dpy, want, C.byref(config), 1, C.byref(n))
        ctx = C.c_void_p(egl.eglCreateContext(dpy, config, None, (C.c_int * 3)(0x3098, 3, 0x3038)))
        if ctx and egl.eglMakeCurrent(dpy, None, None, ctx):
            gl = C.CDLL("libGLESv2.so.2")
            gl.glGetString.restype = C.c_char_p
            return gl
    give_up("The test couldn't open the graphics card")


class Test:
    def __init__(self, gl, size):
        self.gl, src = gl, shaders()
        work = src["WORK"].replace(b"4095u", b"%du" % (size - 1))
        self.work, fill = self.program(src["VS"], work), self.program(src["VS"], src["FILL"])
        vao = C.c_uint()
        gl.glGenVertexArrays(1, C.byref(vao))
        gl.glBindVertexArray(vao)
        self.big, self.out = [self.texture(size), self.texture(size)], self.texture(OUT)
        gl.glUseProgram(fill)
        for i, (_, fbo) in enumerate(self.big):
            gl.glBindFramebuffer(FBO, fbo)
            gl.glViewport(0, 0, size, size)
            gl.glUniform1ui(gl.glGetUniformLocation(fill, b"seed"), 77 + i * 991)
            gl.glDrawArrays(4, 0, 3)
        gl.glFinish()
        if gl.glGetError():
            give_up("There isn't enough free video memory for the test")
        self.px, self.loops = C.create_string_buffer(OUT * OUT * 16), 4

    def program(self, *sources):
        gl, p, ok = self.gl, self.gl.glCreateProgram(), C.c_int()
        for kind, text in zip((0x8B31, 0x8B30), sources):
            s = gl.glCreateShader(kind)
            gl.glShaderSource(s, 1, C.byref(C.c_char_p(text)), None)
            gl.glCompileShader(s)
            gl.glAttachShader(p, s)
        gl.glLinkProgram(p)
        gl.glGetProgramiv(p, 0x8B82, C.byref(ok))
        if not ok.value:
            give_up("The test couldn't start on this graphics card")
        return p

    def texture(self, n):
        gl, t, f = self.gl, C.c_uint(), C.c_uint()
        gl.glGenTextures(1, C.byref(t))
        gl.glBindTexture(TEX, t)
        gl.glTexStorage2D(TEX, 1, RGBA32UI, n, n)
        for name in (0x2801, 0x2800):
            gl.glTexParameteri(TEX, name, 0x2600)
        gl.glGenFramebuffers(1, C.byref(f))
        gl.glBindFramebuffer(FBO, f)
        gl.glFramebufferTexture2D(FBO, COLOR, TEX, t, 0)
        return t, f

    def run(self):
        """One block of work, then its answer."""
        gl = self.gl
        gl.glUseProgram(self.work)
        gl.glBindFramebuffer(FBO, self.out[1])
        gl.glViewport(0, 0, OUT, OUT)
        for i, (t, _) in enumerate(self.big):
            gl.glActiveTexture(0x84C0 + i)
            gl.glBindTexture(TEX, t)
        for name, v in ((b"a", 0), (b"b", 1), (b"loops", self.loops)):
            gl.glUniform1i(gl.glGetUniformLocation(self.work, name), v)
        gl.glDrawArrays(4, 0, 3)
        C.memset(self.px, 0, len(self.px))   # so a failed read can't pass as a right answer
        gl.glReadPixels(0, 0, OUT, OUT, RGBA_INT, UINT, self.px)
        if gl.glGetError():
            give_up("The graphics driver reset during the test, so the setting was undone")
        return self.px.raw

    def learn(self):
        while True:
            self.run()
            t = time.monotonic()
            answer = self.run()
            ms = 1000 * (time.monotonic() - t)
            if ms > 120 or self.loops >= 1 << 16:
                break
            self.loops = int(self.loops * min(4, 170 / max(ms, 1))) + 1
        if not any(answer) or self.run() != answer:
            give_up("The card gave different answers before the new setting was applied. "
                    "Go back to stock and try again")
        return answer


def free_mb():
    try:
        class Memory(C.Structure):
            _fields_ = [(k, C.c_ulonglong) for k in ("total", "free", "used")]
        nv, dev, m = C.CDLL("libnvidia-ml.so.1"), C.c_void_p(), Memory()
        nv.nvmlInit_v2()
        nv.nvmlDeviceGetHandleByIndex_v2(0, C.byref(dev))
        return m.free >> 20 if nv.nvmlDeviceGetMemoryInfo(dev, C.byref(m)) == 0 else 0
    except OSError:
        return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--size", type=int, choices=(256, 512, 1024, 2048, 4096), help="texture width; default by free memory")
    ap.add_argument("--vendor", default="nvidia")
    args = ap.parse_args()
    free = free_mb()
    size = args.size or (4096 if free >= 900 else 2048 if free >= 350 else None)
    if not size:
        give_up(f"Only {free} MB of video memory is free. Close whatever is using the graphics card and try again")
    test = Test(open_card(args.vendor.encode()), size)
    answer = test.learn()
    say(phase="ready", card=test.gl.glGetString(0x1F01).decode(), mb=size * size * 32 >> 20)
    if sys.stdin.readline().strip() != "go":
        return
    threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()
    n = told = 0
    while True:
        got = test.run()
        n += 1
        if got != answer:
            a, b = array.array("I", got), array.array("I", answer)
            say(phase="running", passes=n, bad=sum(x != y for x, y in zip(a, b)))
            return
        if time.monotonic() - told > 0.5:
            told = time.monotonic()
            say(phase="running", passes=n)


if __name__ == "__main__":
    main()
