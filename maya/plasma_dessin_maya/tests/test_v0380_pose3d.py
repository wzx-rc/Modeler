"""v0.38.0: lines laid on the scan in 3D (core/pose3d, Lifter anchors).

Romain, 21 h 46: « entre deux point le trait doit rester stable, il ne doit pas
chercher à faire des formes extrement et bizarre, les tracé devront rester
fluide et evident ». Analytic height field z = f(x, y), camera above.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from plasma_dessin.core import pose3d  # noqa: E402
from plasma_dessin.core.surface import Lifter, UV, mouse_ground  # noqa: E402


class Field:
    """z = f(x, y), hit by marching then bisection."""

    def __init__(self, f):
        self.f = f
        self.lo, self.hi, self.size = (-20, -20, -5), (20, 20, 10), 40.0

    def _hit(self, o, d, reach):
        def g(t):
            p = (o[0] + d[0] * t, o[1] + d[1] * t, o[2] + d[2] * t)
            return p[2] - self.f(p[0], p[1])
        step = 0.01
        t, s0 = 0.0, g(0.0)
        if abs(s0) < 1e-9:
            return 0.0
        while t < reach:
            t2 = min(t + step, reach)
            s1 = g(t2)
            if (s0 > 0) != (s1 > 0):
                a, b = t, t2
                for _ in range(40):
                    m = 0.5 * (a + b)
                    if (g(m) > 0) == (s0 > 0):
                        a = m
                    else:
                        b = m
                return 0.5 * (a + b)
            t, s0 = t2, s1
        return None

    def ray_hit_near(self, o, d, reach):
        t = self._hit(o, d, reach)
        if t is None:
            return None
        p = (o[0] + d[0] * t, o[1] + d[1] * t, o[2] + d[2] * t)
        e = 1e-3
        n = (-(self.f(p[0] + e, p[1]) - self.f(p[0] - e, p[1])) / (2 * e),
             -(self.f(p[0], p[1] + e) - self.f(p[0], p[1] - e)) / (2 * e), 1.0)
        L = math.sqrt(sum(c * c for c in n))
        return p, tuple(c / L for c in n)

    def ray_hit(self, o, d):
        return self.ray_hit_near(o, d, 200.0)


EYE = (0.0, 0.0, 60.0)


def sight(x, y, f):
    """Anchor (point, normal) under (x, y) seen from EYE."""
    d = (x - EYE[0], y - EYE[1], f(x, y) - EYE[2])
    L = math.sqrt(sum(c * c for c in d))
    d = tuple(c / L for c in d)
    return Field(f).ray_hit(EYE, d)


def screen(p):
    return ((p[0] - EYE[0]) / (EYE[2] - p[2]), (p[1] - EYE[1]) / (EYE[2] - p[2]))


def lay(f, clicks, offset=0.1):
    an = [sight(x, y, f) for x, y in clicks]
    return pose3d.lay(Field(f), an, 0.2, offset=offset, base=[a[0] for a in an],
                      view=(EYE, (0.0, 0.0, -1.0), False)), an


class Pose3d(unittest.TestCase):
    def test_noise_is_not_followed(self):
        """A rough scan (ripples of 0.05): the line between two clicks stays
        smooth, exactly through its clicks."""
        f = lambda x, y: 0.05 * math.sin(9 * x) * math.cos(7 * y)  # noqa: E731
        out, an = lay(f, [(-8, 0), (8, 1)], offset=0.1)
        # the ends: their clicks, 0.1 off the scan along the line of sight
        for q, a in ((out[0], an[0]), (out[-1], an[-1])):
            self.assertGreaterEqual(math.dist(q, a[0]), 0.1 - 1e-9)
            self.assertLess(math.dist(q, a[0]), 0.13)
        zs = [p[2] for p in out]
        steps = [abs(a - b) for a, b in zip(zs, zs[1:])]
        self.assertLess(max(steps), 0.02)
        # never sunk under the scan by more than the sink allowance
        for p in out[1:-1]:
            self.assertGreater(p[2], f(p[0], p[1]) - 0.06)

    def test_stays_where_drawn_on_screen(self):
        """Pressed along the line of sight: on the screen, the line between two
        clicks is the straight segment between them."""
        f = lambda x, y: 4.0 * math.exp(-(x * x + y * y) / 30.0)  # noqa: E731  dome
        out, an = lay(f, [(-6, -2), (5, 3)])
        a, b = screen(an[0][0]), screen(an[1][0])
        for p in out:
            s = screen(p)
            # distance of s to the screen segment ab
            ux, uy = b[0] - a[0], b[1] - a[1]
            t = max(0.0, min(1.0, ((s[0] - a[0]) * ux + (s[1] - a[1]) * uy) / (ux * ux + uy * uy)))
            self.assertLess(math.hypot(s[0] - a[0] - t * ux, s[1] - a[1] - t * uy), 1e-3)

    def test_follows_a_dome_visible(self):
        """Between two clicks on each side of a dome, the line goes over it (in
        front of the scan, visible), not through it."""
        f = lambda x, y: 4.0 * math.exp(-(x * x + y * y) / 30.0)  # noqa: E731
        out, _ = lay(f, [(-7, 0), (7, 0)])
        top = max(p[2] for p in out)
        self.assertGreater(top, 3.5)
        for p in out:
            self.assertGreater(p[2], f(p[0], p[1]) - 0.06)

    def test_a_narrow_spike_is_not_followed(self):
        """A thin spike (a tooth tip, a crack edge) under one sample: the line
        does not jump on it."""
        f = lambda x, y: 2.0 if abs(x - 0.5) < 0.08 else 0.0  # noqa: E731
        out, _ = lay(f, [(-6, 0), (6, 0)], offset=0.0)
        self.assertLess(max(p[2] for p in out), 0.5)

    def test_without_view_pressed_along_normals(self):
        f = lambda x, y: 0.0  # noqa: E731
        an = [((-5.0, 0.0, 0.0), (0.0, 0.0, 1.0)), ((5.0, 0.0, 0.0), (0.0, 0.0, 1.0))]
        out = pose3d.lay(Field(f), an, 0.5, offset=0.2, base=[a[0] for a in an])
        for p in out:
            self.assertAlmostEqual(p[2], 0.2, places=6)


class Anchors(unittest.TestCase):
    def test_mouse_ground_keeps_the_place_and_the_view(self):
        f = lambda x, y: 1.0  # noqa: E731
        lf = Lifter()
        lf.set_surface(Field(f), "field")
        lf.set_frame("+Z")
        got = mouse_ground(lf, EYE, (0.0, 0.0, -1.0), lambda o, d: None)
        self.assertIsInstance(got, UV)
        self.assertAlmostEqual(got.p3[2], 1.0, places=4)
        a = lf.anchor(tuple(got))
        self.assertIsNotNone(a)
        self.assertAlmostEqual(a[0][2], 1.0, places=4)
        self.assertIsNotNone(lf.view)

    def test_remember_data(self):
        f = lambda x, y: 0.0  # noqa: E731
        lf = Lifter()
        lf.set_surface(Field(f), "field")
        lf.set_frame("+Z")
        data = {"points": [[1.0, 2.0], [3.0, 4.0]],
                "surface": {"axis": "+Z", "anchors3d": [[1, 2, -3, 0, 0, -1], None]}}
        lf.remember_data(data)
        a = lf.anchor((1.0, 2.0))
        self.assertIsNotNone(a)
        self.assertAlmostEqual(a[0][2], -3.0)
        self.assertIsNone(lf.anchor((3.0, 4.0)))


if __name__ == "__main__":
    unittest.main()


class CircleFromStart(unittest.TestCase):
    """v0.38.0: Circle « par le point de départ (comme pour le rectangle) »."""

    def test_two_clicks_corner_to_corner(self):
        from test_v017_circle_edge import session, click, ev
        s, sc = session("corner")
        click(s, 2.0, 1.0)
        self.assertIn("opposite corner", s.hint())
        s.on_move(ev(8.0, 5.0))
        (gc, gr) = s.overlay().ghost_circle
        self.assertAlmostEqual(gr, 3.0)                  # square of side 6 (the larger span)
        self.assertAlmostEqual(gc[0], 5.0)
        self.assertAlmostEqual(gc[1], 4.0)
        click(s, 8.0, 5.0)
        p = s.pending
        self.assertAlmostEqual(p.radius(), 3.0)
        self.assertEqual(p.points[0], (5.0, 4.0))
        self.assertIsNone(p.edge)

    def test_drag_toward_lower_left(self):
        from test_v017_circle_edge import session, ev
        s, sc = session("corner")
        s.on_move(ev(0.0, 0.0))
        s.on_press(ev(0.0, 0.0))
        s.on_move(ev(-2.0, -4.0))
        s.on_release(ev(-2.0, -4.0))
        p = s.pending
        self.assertAlmostEqual(p.radius(), 2.0)
        self.assertAlmostEqual(p.points[0][0], -2.0)
        self.assertAlmostEqual(p.points[0][1], -2.0)


class SnappedPoints(unittest.TestCase):
    """v0.38.1 (PC test of 0.38.0): a grid-snapped point has no anchor of its
    own; it takes its depth from where the cursor went near it."""

    def test_snapped_point_lies_on_the_front_face(self):
        # two layers: the front at z = 2, a "tooth layer" behind at z = -6
        class Two(Field):
            def ray_hit_near(self, o, d, reach):
                best = None
                for zz in (2.0, -6.0):
                    if abs(d[2]) < 1e-12:
                        continue
                    t = (zz - o[2]) / d[2]
                    if 0 <= t <= reach and (best is None or t < best[0]):
                        best = (t, zz)
                if best is None:
                    return None
                t = best[0]
                return (o[0] + d[0] * t, o[1] + d[1] * t, best[1]), (0.0, 0.0, 1.0)
        lf = Lifter()
        lf.set_surface(Two(lambda x, y: 0.0), "two")
        lf.set_frame("+Z")
        lf.offset = 0.0
        for x in (0.0, 0.3, 4.0, 4.3):
            d = (x - EYE[0], 0.0 - EYE[1], 2.0 - EYE[2])
            L = math.sqrt(sum(c * c for c in d))
            mouse_ground(lf, EYE, tuple(c / L for c in d), lambda o, dd: None)
        lf.view = (EYE, (0.0, 0.0, -1.0), False)
        pts = [(0.5, 0.0), (4.5, 0.0)]           # snapped: no anchor of their own
        self.assertIsNone(lf.anchor(pts[0]))
        out = lf.drape(pts)
        for q in out:
            self.assertAlmostEqual(q[2], 2.0, delta=0.05)

    def test_start_turns_the_fit_off(self):
        from test_v017_circle_edge import session
        s, sc = session("center")
        s.settings.scan_fit = True
        s.set_circle_from("corner")
        self.assertFalse(s.settings.scan_fit)


class GridOffOnScan(unittest.TestCase):
    def test_grid_snap_ignored_on_a_scan(self):
        """v0.38.2: on a scan the grid does not move the clicked point."""
        from test_v017_circle_edge import session, ev
        s, sc = session("center")
        s.settings.grid_snap, s.settings.grid_step = True, 1.0
        self.assertEqual(s.resolve(ev(2.3, 1.6)).kind, "grid")
        lf = Lifter()
        lf.set_surface(Field(lambda x, y: 0.0), "field")
        sc.lifter = lf
        t = s.resolve(ev(2.3, 1.6))
        self.assertEqual(t.kind, "free")
        self.assertEqual(tuple(t.pos), (2.3, 1.6))


class StrokeAnchors(unittest.TestCase):
    def test_auto_path_points_take_the_stroke_place(self):
        """v0.38.4: the points of an Auto Path curve take the place on the scan
        of the nearest stroke sample (the closed curve was laid from one point)."""
        from test_v017_circle_edge import session
        s, sc = session("center")
        lf = Lifter()
        lf.set_surface(Field(lambda x, y: 0.0), "field")
        lf.set_frame("+Z")
        sc.lifter = lf
        raw = [UV((x * 0.5, 1.0), (x * 0.5, 1.0, 3.0), (0.0, 0.0, 1.0)) for x in range(10)]
        s._anchor_from_stroke([(0.7, 1.1), (3.9, 0.9)], raw)
        a = lf.anchor((0.7, 1.1))
        self.assertIsNotNone(a)
        self.assertEqual(a[0], (0.5, 1.0, 3.0))
        self.assertEqual(lf.anchor((3.9, 0.9))[0], (4.0, 1.0, 3.0))


class PlaceNear(unittest.TestCase):
    def test_point_put_where_it_is(self):
        """v0.38.5: an Auto Path point takes the scan under ITSELF, at the depth
        of the stroke sample beside it."""
        lf = Lifter()
        lf.set_surface(Field(lambda x, y: 0.1 * x), "field")
        lf.set_frame("+Z")
        lf.view = (EYE, (0.0, 0.0, -1.0), False)
        p3 = lf.place_near((2.0, 1.0), (1.8, 1.0, 0.18))
        self.assertIsNotNone(p3)
        self.assertAlmostEqual(p3[2], 0.1 * p3[0], places=4)
        self.assertAlmostEqual(p3[0], 2.0, delta=0.01)
