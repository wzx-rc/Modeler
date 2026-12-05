"""v0.18.5 (v0.18.4 bench on HEAD_BOSS: one freehand curve that ran off the
scan cost 400 000 rays, 4.8 s for the first image after the release, and the
same again at W):
- a point outside the scan's box seen from the axis casts no ray;
- a point off the scan takes the depth of its nearest lifted neighbour in one
  pass (same result as before);
- the stroke fit never returns a curve whose control points run far off the
  stroke when a tame one exists, and keeps the closest curve when the
  tolerance is never met."""
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import spline as sp                       # noqa: E402
from plasma_dessin.core.surface import Lifter, TriangleSurface    # noqa: E402


def plate(n=20, size=10.0):
    """Flat square y = 1 over [0, size]^2, seen from the top."""
    v, t = [], []
    for i in range(n + 1):
        for j in range(n + 1):
            v.append((size * i / n, 1.0, size * j / n))
    for i in range(n):
        for j in range(n):
            a, b, c, d = i * (n + 1) + j, (i + 1) * (n + 1) + j, (i + 1) * (n + 1) + j + 1, i * (n + 1) + j + 1
            t += [(a, b, c), (a, c, d)]
    return TriangleSurface(v, t)


class CountingPlate(TriangleSurface):
    def __init__(self, base):
        super().__init__(base.v, base.t)
        self.lifts = 0

    def lift(self, frame, u, v):
        self.lifts += 1
        return super().lift(frame, u, v)


class Drape(unittest.TestCase):
    def test_points_outside_the_box_cast_no_ray(self):
        surf = CountingPlate(plate())
        lf = Lifter(surf)
        far = [(30.0 + k, 40.0 + k) for k in range(50)]
        out = lf.lift_all(far)
        self.assertEqual(surf.lifts, 0)
        self.assertEqual(len(out), 50)
        # Inside the box: rays as before.
        lf.lift_all([(5.0, 5.0)])
        self.assertEqual(surf.lifts, 1)

    def test_a_curve_off_the_scan_is_cheap(self):
        surf = CountingPlate(plate())
        lf = Lifter(surf)
        line = [(5.0, -100.0 + 0.5 * k) for k in range(400)]     # runs far past the plate
        lf.drape(line)
        # The part over the plate (plus the search just around its border).
        self.assertLess(surf.lifts, 3000)

    def test_missing_points_take_the_nearest_lifted_depth(self):
        lf = Lifter(plate())
        rnd = random.Random(4)
        pts = []
        for k in range(300):
            inside = rnd.random() < 0.4
            pts.append((rnd.uniform(1, 9), rnd.uniform(1, 9)) if inside else (rnd.uniform(20, 30), rnd.uniform(20, 30)))
        out = lf.lift_all(pts, near=False)
        known = [i for i, p in enumerate(pts) if 1 <= p[0] <= 9]
        for i, p in enumerate(pts):
            if i in known:
                continue
            j = min(known, key=lambda k: abs(k - i))        # the former rule
            self.assertAlmostEqual(out[i][1], out[j][1], places=9)


class StrokeFit(unittest.TestCase):
    def test_wild_control_points_are_never_chosen_when_a_tame_curve_exists(self):
        pts = [(-20 + 40 * i / 240.0, 10 * math.sin(9 * i / 240.0)) for i in range(241)]
        keep = sp._fit_n

        def wild(points, n, params, smooth):
            ctrl = keep(points, n, params, smooth)
            if ctrl is not None and n >= 3:
                ctrl = list(ctrl)
                ctrl[2] = (ctrl[2][0], ctrl[2][1] + 500.0)         # runs far off the stroke
            return ctrl
        sp._fit_n = wild
        try:
            ctrl = sp.fit_stroke(pts, 0.05)
        finally:
            sp._fit_n = keep
        self.assertTrue(ctrl)
        self.assertLess(max(abs(c[1]) for c in ctrl), 40.0)

    def test_tolerance_never_met_keeps_the_closest_curve(self):
        rnd = random.Random(9)
        pts = [(i * 0.1, rnd.uniform(-3, 3)) for i in range(120)]   # noise: no smooth curve fits
        ctrl = sp.fit_stroke(pts, 0.01, max_controls=12)
        self.assertTrue(ctrl)
        err = sp.max_error(ctrl, sp.smooth_stroke(sp.clean_stroke(pts, 0.0025)))
        self.assertLess(err, 6.0)


if __name__ == "__main__":
    unittest.main()
