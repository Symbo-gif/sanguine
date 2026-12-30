"""Decisions only, no hardware: fan curves, and when a clock offset is kept or undone.

tests/test_rules.py simulates these. The Windows edition has the same rules in C#."""

MIN_FAN = 30


class Refused(Exception):
    """A request that can't be done, with a reason fit to show the user."""


def whole(v, lo, hi):
    if type(v) is not int or not lo <= v <= hi:
        raise Refused(f"Expected a whole number from {lo} to {hi}")
    return v


def parse_curve(value):
    if not isinstance(value, dict) or not isinstance(value.get("points"), list):
        raise Refused("Not a fan curve")
    points = value["points"]
    if not 2 <= len(points) <= 8:
        raise Refused("A curve needs 2 to 8 points")
    last = None
    for p in points:
        if not isinstance(p, list) or len(p) != 2:
            raise Refused("Each point needs a temperature and a speed")
        whole(p[0], 20, 100)
        whole(p[1], MIN_FAN, 100)
        if last and (p[0] <= last[0] or p[1] < last[1]):
            raise Refused("A curve can't go down as it gets hotter")
        last = p
    return [list(p) for p in points]


def curve_at(points, t):
    if t <= points[0][0]:
        return points[0][1]
    for a, b in zip(points, points[1:]):
        if t <= b[0]:
            return a[1] + (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0])
    return points[-1][1]


def table(factory, manual=None, points=None):
    """The controller's own format: six rising temperatures and seven speeds.

    It steps rather than slopes, so each step takes the speed from its hot end and is never
    slower than the curve. The hottest step keeps at least the factory's speed whatever was
    asked for: the controller enforces that by itself, even if this program is gone."""
    temps, speeds = factory
    top = max(speeds[6], manual or 0)
    if manual is not None:
        return list(temps), [manual] * 6 + [top]
    hot = temps[5]
    hi = min(points[-1][0], hot - 2)
    lo = min(points[0][0], hi - 8)
    t = [round(lo + (hi - lo) * i / 4) for i in range(5)] + [hot]
    s = [curve_at(points, t[0])] + [curve_at(points, x) for x in t[1:]]
    s = [round(x) for x in s] + [max(speeds[6], round(curve_at(points, 100)))]
    return t, s


class Tuning:
    PATIENCE = 10   # undo a trial after this long without a sign of life
    MIN_TEST = 50   # a trial can't be kept before this
    CORE, MEM = (-300, 200), (-500, 1000)

    def __init__(self, apply):
        self.apply = apply        # sets core and memory offsets; raises if the card refuses
        self.kept, self.trial, self.saved = [0, 0], None, None
        self.note, self.owed = "", False
        self.started = self.beat_at = 0

    @property
    def active(self):
        return bool(self.trial or any(self.kept) or self.owed)

    def attempt(self, core, mem, now):
        whole(core, *self.CORE)
        whole(mem, *self.MEM)
        if self.trial:
            raise Refused("A test is already running")
        self.trial, self.started, self.beat_at, self.note = [core, mem], now, now, ""
        try:
            self.apply(core, mem)
        except Exception:
            self.trial = None
            self.restore()
            raise

    def beat(self, now):
        if not self.trial:
            raise Refused(self.note or "No test is running")
        self.beat_at = now

    def keep(self, now):
        self.beat(now)
        if now - self.started < self.MIN_TEST:
            raise Refused("The test hasn't run long enough")
        self.kept = self.saved = self.trial
        self.trial, self.note = None, ""

    def undo(self, why=""):
        self.trial, self.note = None, why
        self.restore()

    def stock(self, why=""):
        self.kept = [0, 0]
        self.undo(why)

    def restore(self):
        self.owed = True
        try:
            self.apply(*self.kept)
            self.owed = False
        except Exception:
            pass                  # the driver may be restarting; watch() tries again

    def watch(self, now, driver_fault):
        if driver_fault and self.active:
            self.stock("The graphics driver hit a fault, so the card is back to stock.")
        elif self.trial and now - self.beat_at > self.PATIENCE:
            self.undo("The test stopped responding, so its setting was undone.")
        elif self.owed:
            self.restore()

    def plain(self):
        return {"core": self.kept[0], "mem": self.kept[1], "trial": self.trial,
                "saved": self.saved, "note": self.note, "core_range": self.CORE,
                "mem_range": self.MEM, "min_test": self.MIN_TEST}
