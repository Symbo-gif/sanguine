"""The few Windows calls Sanguine needs, through ctypes. None need administrator rights."""
import ctypes
import uuid
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
powrprof = ctypes.WinDLL("powrprof")
user32 = ctypes.WinDLL("user32")
pdh = ctypes.WinDLL("pdh")

kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.LocalFree.argtypes = [ctypes.c_void_p]


class GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text):
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)

    def __str__(self):
        return str(uuid.UUID(bytes_le=bytes(self.bytes)))


# -- power -------------------------------------------------------------------
PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
MAX_STATE = "bc5038f7-23e0-4960-96da-33abaf5935ec"   # "Maximum processor state", percent
BOOST_MODE = "be337238-0d82-4146-a960-4f3749d470c7"  # "Processor performance boost mode"

OVERLAYS = {  # the "Power mode" list in Windows Settings
    "efficiency": "961cc777-2547-4f9d-8174-7d86181b8a7a",
    "balanced": "00000000-0000-0000-0000-000000000000",
    "performance": "ded574b5-45a0-4f42-8737-46345c09c238",
}


def _check(code, what):
    if code:
        raise RuntimeError(f"Windows refused to {what} (error {code})")


def _scheme():
    scheme = ctypes.POINTER(GUID)()
    _check(powrprof.PowerGetActiveScheme(None, ctypes.byref(scheme)), "read the power plan")
    copy = GUID.from_buffer_copy(scheme.contents)
    kernel32.LocalFree(scheme)
    return copy


def read_processor(setting):
    """The plugged-in value of a processor power setting in the active plan."""
    value = wintypes.DWORD()
    _check(powrprof.PowerReadACValueIndex(
        None, ctypes.byref(_scheme()), ctypes.byref(GUID.of(PROCESSOR)),
        ctypes.byref(GUID.of(setting)), ctypes.byref(value)), "read a processor setting")
    return value.value


def write_processor(setting, value):
    scheme = _scheme()
    sub, key = GUID.of(PROCESSOR), GUID.of(setting)
    for write in (powrprof.PowerWriteACValueIndex, powrprof.PowerWriteDCValueIndex):
        _check(write(None, ctypes.byref(scheme), ctypes.byref(sub), ctypes.byref(key),
                     wintypes.DWORD(value)), "change a processor setting")
    _check(powrprof.PowerSetActiveScheme(None, ctypes.byref(scheme)), "apply the power plan")


def read_overlay():
    guid = GUID()
    if powrprof.PowerGetEffectiveOverlayScheme(ctypes.byref(guid)):
        return None
    return next((name for name, g in OVERLAYS.items() if g == str(guid)), "other")


def write_overlay(name):
    powrprof.PowerSetActiveOverlayScheme.argtypes = [GUID]
    _check(powrprof.PowerSetActiveOverlayScheme(GUID.of(OVERLAYS[name])), "change the power mode")


# -- drive temperature ---------------------------------------------------------
def drive_temperature(index=0):
    """Temperature of a physical drive in degrees C, or None."""
    handle = kernel32.CreateFileW(rf"\\.\PhysicalDrive{index}", 0, 3, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        return None
    try:
        query = (wintypes.DWORD * 3)(52, 0, 0)  # StorageDeviceTemperatureProperty
        out = ctypes.create_string_buffer(512)
        got = wintypes.DWORD()
        ok = kernel32.DeviceIoControl(handle, 0x2D1400, query, ctypes.sizeof(query),
                                      out, len(out), ctypes.byref(got), None)
        # STORAGE_TEMPERATURE_DATA_DESCRIPTOR: 24-byte header, then {index, temperature}
        if not ok or got.value < 28 or int.from_bytes(out.raw[12:14], "little") == 0:
            return None
        temp = int.from_bytes(out.raw[26:28], "little", signed=True)
        return temp if 0 < temp < 150 else None
    finally:
        kernel32.CloseHandle(handle)


# -- performance counters ------------------------------------------------------
class _Value(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("double", ctypes.c_double)]


class Counter:
    """One performance counter, by its English name so it works in any language."""

    def __init__(self, path):
        self.query, self.counter = wintypes.HANDLE(), wintypes.HANDLE()
        self.ok = (pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) == 0 and
                   pdh.PdhAddEnglishCounterW(self.query, path, 0,
                                             ctypes.byref(self.counter)) == 0)
        if self.ok:
            pdh.PdhCollectQueryData(self.query)

    def read(self):
        if not self.ok or pdh.PdhCollectQueryData(self.query):
            return None
        value = _Value()
        # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100: turbo clocks are above 100 %
        if pdh.PdhGetFormattedCounterValue(self.counter, 0x8200, None, ctypes.byref(value)):
            return None
        return value.double


# -- windows of a process ------------------------------------------------------
def close_windows(pid):
    """Ask every visible window of a process to close. Returns how many were asked."""
    asked = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            asked.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    return len(asked)
