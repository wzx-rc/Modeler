"""v0.16: Circle, Arc and Bevel fitted on the scan in one click (like plasma_retopo),
Bevel point corner by corner. Off Maya: TriangleSurface stands for the scan."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import fit                                    # noqa: E402
from plasma_dessin.core import geometry as geo                        # noqa: E402
from plasma_dessin.core.session import (ARC, BEVEL, CIRCLE, LifterFitter, Pointer,  # noqa: E402
                                        Session, VALIDATE)
from plasma_dessin.core.surface import Lifter, TriangleSurface        # noqa: E402


def prism(outline, height=2.0):
    """Closed outline (x, z) extruded along +Y from 0 to height: side wall + top cap."""
    n = len(outline)
    verts = [(x, 0.0, z) for x, z in outline] + [(x, height, z) for x, z in outline]
    cx = sum(p[0] for p in outline) / n
    cz = sum(p[1] for p in outline) / n
    verts.append((cx, height, cz))
    top = len(verts) - 1
    tris = []
    for i in range(n):
        j = (i + 1) % n
        tris += [(i, j, n + j), (i, n + j, n + i)]
        tris.append((n + i, n + j, top))
    return TriangleSurface(verts, tris)


class FakeScene:
    def __init__(self):
        self.created = []

    def snap_points(self):
        return []

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)


def session_on(surface):
    lifter = Lifter(surface)
    sc = FakeScene()
    s = Session(sc)
    s.settings.grid_snap = False
    s.fitter = LifterFitter(lifter)
    return s, sc


def press_ray(s, origin, direction):
    ev = Pointer((0.0, 0.0), (origin[0], origin[2]), lambda p: (p[0] * 20.0, p[1] * 20.0),
                 ray=(origin, direction))
    s.on_press(ev)
    s.on_release(ev)


class Fits(unittest.TestCase):
    def test_circle_fit_math(self):
        pts = [(3 + 2 * math.cos(a), -1 + 2 * math.sin(a)) for a in [k * 0.3 for k in range(21)]]
        c, r, rms = fit.fit_circle(pts)
        self.assertAlmostEqual(c[0], 3.0, places=6)
        self.assertAlmostEqual(c[1], -1.0, places=6)
        self.assertAlmostEqual(r, 2.0, places=6)
        start, sweep = fit.coverage(pts[:6], c)
        self.assertAlmostEqual(math.degrees(sweep), math.degrees(1.5), places=6)

    def test_circle_from_the_top_cap(self):
        boss = prism(geo.circle_points((1.0, 2.0), 3.0, 0.0, 48))
        s, sc = session_on(boss)
        s.set_tool(CIRCLE)
        self.assertTrue(s.fit_active())
        press_ray(s, (1.5, 10.0, 2.2), (0.0, -1.0, 0.0))       # straight down on the cap
        p = s.pending
        self.assertIsNotNone(p, s.message)
        self.assertEqual(p.kind, CIRCLE)
        self.assertAlmostEqual(p.points[0][0], 1.0, places=3)
        self.assertAlmostEqual(p.points[0][1], 2.0, places=3)
        self.assertAlmostEqual(p.radius(), 3.0, delta=0.01)
        self.assertIn("rim", s.message)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(sc.created[0]["type"], "circle")

    def test_circle_from_the_side(self):
        boss = prism(geo.circle_points((0.0, 0.0), 2.0, 0.0, 48))
        s, sc = session_on(boss)
        s.set_tool(CIRCLE)
        press_ray(s, (10.0, 1.0, 0.3), (-1.0, 0.0, 0.0))       # horizontal, onto the wall
        self.assertIsNotNone(s.pending, s.message)
        self.assertAlmostEqual(s.pending.radius(), 2.0, delta=0.01)
        self.assertIn("side", s.message)

    def test_arc_on_a_rounded_corner(self):
        # 8 x 6 box, corner (8, 0) rounded with radius 2: the side of that corner is a quarter circle.
        outline = geo.fillet_polygon([(0, 0), (8, 0), (8, 6), (0, 6)], 2.0, 12, corners=[1])
        box = prism(outline)
        s, sc = session_on(box)
        s.set_tool(ARC)
        d = (-math.cos(math.radians(-45)), 0.0, -math.sin(math.radians(-45)))
        press_ray(s, (6 + 2 * 0.7071 + 5 * 0.7071, 1.0, 2 - 2 * 0.7071 - 5 * 0.7071), d)
        p = s.pending
        self.assertIsNotNone(p, s.message)
        self.assertEqual(p.kind, ARC)
        line, _ = p.polyline()
        for q in line:
            self.assertAlmostEqual(geo.dist(q, (6.0, 2.0)), 2.0, delta=0.02)
        self.assertIn("90 deg", s.message)

    def test_bevel_from_two_flat_sides(self):
        outline = geo.fillet_polygon([(0, 0), (8, 0), (8, 6), (0, 6)], 2.0, 12, corners=[1])
        box = prism(outline)
        s, sc = session_on(box)
        s.set_tool(BEVEL)
        press_ray(s, (3.0, 1.0, -10.0), (0.0, 0.0, 1.0))      # side z = 0
        self.assertIsNone(s.pending)
        self.assertIsNotNone(s.fit_a)
        self.assertIn("second flat side", s.hint())
        press_ray(s, (20.0, 1.0, 4.0), (-1.0, 0.0, 0.0))      # side x = 8
        p = s.pending
        self.assertIsNotNone(p, s.message)
        self.assertEqual(p.kind, BEVEL)
        self.assertAlmostEqual(p.points[1][0], 8.0, delta=0.03)  # the sharp corner the two sides make
        self.assertAlmostEqual(p.points[1][1], 0.0, delta=0.03)
        self.assertAlmostEqual(p.bevel_radius(), 2.0, delta=0.3)
        self.assertIn("90 deg", s.message)

    def test_no_scan_draws_by_hand(self):
        s = Session(FakeScene())
        s.fitter = LifterFitter(Lifter(None))
        s.set_tool(CIRCLE)
        self.assertFalse(s.fit_active())
        s.set_scan_fit(False)
        self.assertFalse(s.settings.scan_fit)

    def test_square_top_is_not_a_circle(self):
        box = prism([(0, 0), (4, 0), (4, 4), (0, 4)])
        s, sc = session_on(box)
        s.set_tool(CIRCLE)
        press_ray(s, (2.0, 10.0, 2.0), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)          # drawn by hand from the click
        self.assertEqual(len(s.pending.points), 1)
        self.assertIn("by hand", s.message)
        self.assertIn("not round", s.message)

    def test_slanted_face_is_refused(self):
        # A roof at 45 degrees: neither a cap nor a wall from the top axis.
        verts = [(0, 0, 0), (4, 0, 0), (4, 2, 2), (0, 2, 2)]
        roof = TriangleSurface(verts, [(0, 1, 2), (0, 2, 3)])
        s, sc = session_on(roof)
        s.set_tool(CIRCLE)
        press_ray(s, (2.0, 50.0, 1.0), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)          # drawn by hand from the click
        self.assertEqual(len(s.pending.points), 1)
        self.assertIn("by hand", s.message)
        self.assertIn("slanted", s.message)


if __name__ == "__main__":
    unittest.main()
