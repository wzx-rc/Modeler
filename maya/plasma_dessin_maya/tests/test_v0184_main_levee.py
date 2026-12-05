"""v0.18.4: vectorizing a freehand stroke (released after a drag) no longer
walks 1.4 M Python distance calls: the distances come from numpy, the result
is the same as the plain loops (kept for a Maya without numpy)."""
import math
import os
import random
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import spline as sp      # noqa: E402


def stroke(n=241, seed=1):
    rnd = random.Random(seed)
    return [(-20 + 40 * i / (n - 1) + rnd.gauss(0, 0.04),
             97 + 10 * math.sin(9 * i / (n - 1)) + 3 * math.sin(31 * i / (n - 1)) + rnd.gauss(0, 0.04))
            for i in range(n)]


class FreehandSpeed(unittest.TestCase):
    def test_same_curve_with_and_without_numpy(self):
        pts = stroke()
        fast = sp.fit_stroke(pts, 0.43)
        keep = sp._np
        sp._np = lambda: None
        try:
            slow = sp.fit_stroke(pts, 0.43)
        finally:
            sp._np = keep
        self.assertEqual(len(fast), len(slow))
        for a, b in zip(fast, slow):
            self.assertAlmostEqual(a[0], b[0], places=9)
            self.assertAlmostEqual(a[1], b[1], places=9)

    def test_max_error_matches_the_plain_loop(self):
        pts = stroke(120, 3)
        ctrl = sp.fit_stroke(pts, 0.3)
        fast = sp.max_error(ctrl, pts)
        keep = sp._np
        sp._np = lambda: None
        try:
            slow = sp.max_error(ctrl, pts)
        finally:
            sp._np = keep
        self.assertAlmostEqual(fast, slow, places=9)

    def test_a_long_stroke_is_vectorized_quickly(self):
        sp._np()                     # numpy imported (Maya: at idle, after the scan is taken)
        pts = stroke()
        t0 = time.perf_counter()
        ctrl = sp.fit_stroke(pts, 0.43)
        dt = time.perf_counter() - t0
        self.assertTrue(ctrl)
        # v0.18.3: 1.6 s here (1.36 s in Maya on HEAD_BOSS)
        self.assertLess(dt, 0.8)


if __name__ == "__main__":
    unittest.main()
