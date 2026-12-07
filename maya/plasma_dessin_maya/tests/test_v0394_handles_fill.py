"""v0.39.4 (Romain, 7 déc 6 h 39, Pen fermée sur la plaque de la mâchoire):

- « C'est quoi ces points toujours là ? » : les sommets enregistrés (points
  roses après W) étaient relevés le long de l'axe, à côté de la ligne posée ;
- « les poignées ne doivent pas se snap au scan » ;
- « Les Fill ne fonctionnent jamais » : forme seule concave refusée.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from plasma_dessin.core import assembly, autocut, pose3d  # noqa: E402
from plasma_dessin.core.surface import Lifter  # noqa: E402
from test_v0380_pose3d import EYE, Field, sight  # noqa: E402

DOME = lambda x, y: 4.0 * math.exp(-(x * x + y * y) / 30.0)  # noqa: E731

# outline of the jaw plate of Romain's capture (pixels / 10, y up): a V notch,
# a small notch at the bottom right, a bend at the left
PLATE = [(9.0, -12.8), (57.0, -11.5), (61.0, -14.0), (72.0, -38.0), (76.0, -56.0), (95.0, -64.0),
         (126.5, -34.5), (128.5, -50.0), (123.0, -114.0), (120.0, -109.0), (118.0, -117.0),
         (102.5, -121.0), (83.0, -91.0), (33.0, -74.0), (18.0, -68.0), (17.0, -60.0), (19.0, -58.0),
         (10.0, -17.0)]


class VerticesOnTheLine(unittest.TestCase):
    def test_lay_tells_where_its_points_are(self):
        clicks = [(-6, -2), (0, 3), (5, -1)]
        an = [sight(x, y, DOME) for x, y in clicks]
        out = pose3d.lay(Field(DOME), an, 0.2, offset=0.1, base=[a[0] for a in an],
                         view=(EYE, (0.0, 0.0, -1.0), False))
        self.assertEqual(len(out.at), 3)
        self.assertEqual(out.at[0], 0)
        self.assertEqual(out.at[-1], len(out) - 1)
        for i, a in zip(out.at, an):
            self.assertLess(math.dist(out[i], a[0]), 0.15)    # the click, 0.1 off the scan

    def test_closed_line_has_one_index_per_point(self):
        clicks = [(-5, -4), (5, -4), (5, 4), (-5, 4)]
        an = [sight(x, y, DOME) for x, y in clicks]
        out = pose3d.lay(Field(DOME), an, 0.2, offset=0.1, closed=True, base=[a[0] for a in an],
                         view=(EYE, (0.0, 0.0, -1.0), False))
        self.assertEqual(len(out.at), 4)
        self.assertTrue(all(0 <= i < len(out) for i in out.at))
        for i, a in zip(out.at, an):
            self.assertLess(math.dist(out[i], a[0]), 0.15)


class HandlesInTheAir(unittest.TestCase):
    def lifter(self):
        lf = Lifter(offset=0.1)
        lf.set_surface(Field(DOME), "dome")
        lf.set_frame("+Z")
        return lf

    def test_float_handle_keeps_its_depth(self):
        lf = self.lifter()
        lf.float_at((7.0, 7.0), 3.5)                 # over a low part of the dome
        self.assertEqual(lf.to3d((7.0, 7.0)), (7.0, 7.0, 3.5))
        self.assertEqual(lf.lift_all([(7.0, 7.0)])[0], (7.0, 7.0, 3.5))
        # not dropped on the scan (z ~ 0.1 there)
        self.assertGreater(lf.to3d((7.0, 7.0))[2] - DOME(7.0, 7.0), 3.0)

    def test_plane_uv_under_the_mouse(self):
        lf = self.lifter()
        o, d = (0.0, 0.0, 60.0), (0.1, 0.05, -1.0)
        uv = lf.plane_uv((o, d), 2.0)
        t = (2.0 - 60.0) / -1.0
        self.assertAlmostEqual(uv[0], 0.1 * t, places=9)
        self.assertAlmostEqual(uv[1], 0.05 * t, places=9)

    def test_floats_cleared_with_the_scan(self):
        lf = self.lifter()
        lf.float_at((1.0, 1.0), 2.0)
        lf.set_surface(Field(DOME), "dome")
        self.assertIsNone(lf.floating((1.0, 1.0)))


class ConcaveShapeFilled(unittest.TestCase):
    def test_reflex_corners_found(self):
        rx = autocut.reflex_corners(autocut._clean(PLATE))
        self.assertIn(5, rx)                         # the bottom of the V
        self.assertGreaterEqual(len(rx), 3)

    def test_plate_fills_clean(self):
        comp = {"id": "a", "type": "polyline", "points": PLATE, "closed": True, "data": {}}
        res = assembly.fill_regions([comp])
        self.assertEqual(res.info.get("flipped"), 0)
        self.assertEqual(res.info.get("outside"), 0)
        self.assertGreater(res.info.get("min_angle"), 25.0)
        self.assertTrue(res.info.get("auto_cuts"))
        self.assertTrue(all(len(f) == 4 for f in res.faces))

    def test_convex_shape_unchanged(self):
        sq = [(0.0, 0.0), (10.0, 0.0), (10.0, 6.0), (0.0, 6.0)]
        res = assembly.fill_regions([{"id": "a", "type": "polyline", "points": sq, "closed": True, "data": {}}])
        self.assertNotIn("auto_cuts", res.info)


if __name__ == "__main__":
    unittest.main()


class PureLineOnASphere(unittest.TestCase):
    """v0.39.5 (Romain, 7 déc 8 h 08, rectangle on a sphere): a pure line between
    the corners, bent by the scan, no break."""

    def test_rectangle_follows_the_sphere_without_break(self):
        R = 30.0
        f = lambda x, y: math.sqrt(max(R * R - x * x - y * y, 0.0)) - 20.0  # noqa: E731
        F = Field(f)
        F.lo, F.hi = (-30, -30, -21), (30, 30, 11)
        lf = Lifter(offset=0.1)
        lf.set_surface(F, "sphere")
        lf.set_frame("+Z")
        eye = (40.0, 10.0, 40.0)
        L = math.sqrt(sum(c * c for c in eye))
        lf.view = (eye, tuple(-c / L for c in eye), False)
        c = [(-5, -12), (15, -12), (15, 4), (-5, 4)]
        pts = []
        for i in range(4):
            a, b = c[i], c[(i + 1) % 4]
            pts += [(a[0] + (b[0] - a[0]) * k / 6.0, a[1] + (b[1] - a[1]) * k / 6.0, 5.0) for k in range(6)]
        out = lf.press_line(pts, closed=True)
        self.assertEqual(len(out.at), len(pts))
        radial = [math.dist(q, (0, 0, -20)) - R for q in out]
        self.assertGreater(min(radial), 0.09)
        self.assertLess(max(radial), 0.15)
        turns = []
        n = len(out)
        for i in range(n):
            a, b, cc = out[i - 1], out[i], out[(i + 1) % n]
            u = [b[k] - a[k] for k in range(3)]
            v = [cc[k] - b[k] for k in range(3)]
            lu, lv = math.sqrt(sum(x * x for x in u)), math.sqrt(sum(x * x for x in v))
            if lu > 1e-9 and lv > 1e-9:
                turns.append(math.degrees(math.acos(max(-1, min(1, sum(x * y for x, y in zip(u, v)) / (lu * lv))))))
        turns.sort()
        self.assertEqual(sum(1 for t in turns if t > 45), 4)   # its 4 corners
        self.assertLess(turns[-5], 1.0)                       # nothing else breaks
