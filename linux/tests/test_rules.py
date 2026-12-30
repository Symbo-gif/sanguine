"""Run with: python3 -m unittest discover linux/tests   (touches no hardware)"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rules import Refused, Tuning, curve_at, parse_curve, table  # noqa: E402

FACTORY = ([55, 60, 65, 70, 80, 90], [0, 50, 60, 65, 70, 75, 80])


class Curves(unittest.TestCase):
    def test_bad_curves(self):
        for points in ([[40, 0], [60, 50]], [[40, 60], [60, 50]], [[40, 40], [40, 50]], [[40, 40]],
                       [[40, 40], [120, 50]], "4050", [["40", 40], [50, 50]], [[40, True], [50, 50]],
                       [[t, 50] for t in range(40, 49)]):
            with self.subTest(points=points), self.assertRaises(Refused):
                parse_curve({"points": points})
        for junk in (None, [], {}, 5):
            with self.assertRaises(Refused):
                parse_curve(junk)

    def test_tables_are_valid_and_never_slower_than_asked(self):
        curves = ([[40, 32], [60, 45], [75, 70], [85, 100]], [[45, 30], [88, 100]], [[20, 30], [21, 30]],
                  [[95, 40], [100, 50]], [[20, 100], [100, 100]], [[30, 30], [50, 60]], [[80, 30], [90, 31]])
        for points in curves:
            t, s = table(FACTORY, points=points)
            with self.subTest(points=points, t=t, s=s):
                self.assertEqual((len(t), len(s)), (6, 7))
                self.assertTrue(all(a < b for a, b in zip(t, t[1:])), "temperatures rise")
                self.assertTrue(all(a <= b for a, b in zip(s, s[1:])), "speeds never fall")
                self.assertTrue(all(type(v) is int and 0 <= v <= 100 for v in t + s))
                self.assertEqual(t[5], 90)
                self.assertGreaterEqual(s[6], 80, "hottest step keeps the factory speed")
                for temp in range(20, 101):
                    step = s[sum(temp >= x for x in t)]
                    self.assertGreaterEqual(step + 1, curve_at(points, temp))

    def test_fixed_speed_still_speeds_up_when_hot(self):
        self.assertEqual(table(FACTORY, manual=40), ([55, 60, 65, 70, 80, 90], [40] * 6 + [80]))
        self.assertEqual(table(FACTORY, manual=100)[1], [100] * 7)


class Offsets(unittest.TestCase):
    def setUp(self):
        self.card, self.dead = [0, 0], False
        self.t = Tuning(self.apply)

    def apply(self, core, mem):
        if self.dead:
            raise Refused("gone")
        self.card = [core, mem]

    def passed(self, core, mem, start):
        self.t.attempt(core, mem, start)
        for s in range(61):
            self.t.beat(start + s)
            self.t.watch(start + s, False)
        self.t.keep(start + 60)

    def test_limits(self):
        for core, mem in ((500, 0), (0, 3000), ("30", 0), (True, 0), (None, 0)):
            with self.assertRaises(Refused):
                self.t.attempt(core, mem, 0)
        self.assertEqual((self.card, self.t.active), ([0, 0], False))

    def test_keep_needs_a_full_test(self):
        self.t.attempt(60, 200, 0)
        self.assertRaises(Refused, self.t.keep, 20)
        self.assertRaises(Refused, self.t.attempt, 30, 0, 21)
        self.t.undo()
        self.passed(60, 200, 100)
        self.assertEqual((self.t.kept, self.card, self.t.saved), ([60, 200], [60, 200], [60, 200]))

    def test_silence_goes_back_to_the_kept_setting(self):
        self.passed(60, 200, 0)
        self.t.attempt(120, 0, 100)
        self.t.watch(109, False)
        self.assertEqual(self.card, [120, 0])
        self.t.watch(111, False)
        self.assertEqual((self.card, self.t.trial), ([60, 200], None))
        self.assertRaises(Refused, self.t.beat, 112)
        self.assertRaises(Refused, self.t.keep, 200)

    def test_driver_fault_means_stock(self):
        self.passed(60, 200, 0)
        self.t.watch(9999, True)
        self.assertEqual((self.card, self.t.active, self.t.saved), ([0, 0], False, [60, 200]))

    def test_undo_waits_for_a_dead_driver(self):
        self.t.attempt(90, 0, 0)
        self.dead = True
        self.t.watch(20, False)
        self.assertTrue(self.t.active)
        self.dead = False
        self.t.watch(21, False)
        self.assertEqual((self.card, self.t.active), ([0, 0], False))


if __name__ == "__main__":
    unittest.main()
