"""v0.18: Circle, Arc and Bevel on the scan with plasma_retopo's own fits (robust
3D circle, cylinder, planes), its region angle / tolerance / phase, refitted live.
Off Maya: TriangleSurface stands for the scan."""
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from plasma_dessin.core import fit, retopo_fit as rf                  # noqa: E402
from plasma_dessin.core import geometry as geo                        # noqa: E402
from plasma_dessin.core.session import ARC, BEVEL, CANCEL, CIRCLE, VALIDATE  # noqa: E402
from plasma_dessin.core.surface import TriangleSurface               # noqa: E402
from test_v016_fit import prism, press_ray, session_on               # noqa: E402


def rings_mesh(rings, cap_center=None, closed_bottom=False):
    """Rings of points (same count) joined by quads; optional fan to a center."""
    n = len(rings[0])
    verts = [p for ring in rings for p in ring]
    tris = []
    for k in range(len(rings) - 1):
        for i in range(n):
            j = (i + 1) % n
            a, b, c, d = k * n + i, k * n + j, (k + 1) * n + j, (k + 1) * n + i
            tris += [(a, b, c), (a, c, d)]
    if cap_center is not None:
        verts.append(cap_center)
        ci = len(verts) - 1
        tris += [(i, (i + 1) % n, ci) for i in range(n)]
    return TriangleSurface(verts, tris)


def ring(r, y, n=48, c=(0.0, 0.0)):
    return [(c[0] + r * math.cos(2 * math.pi * i / n), y, c[1] + r * math.sin(2 * math.pi * i / n))
            for i in range(n)]


def cup():
    """Blind hole r = 1.5, depth 1, in a round boss r = 4: floor, wall, top ring, outer wall."""
    rings = [ring(1.5, 0.0), ring(1.5, 1.0), ring(4.0, 1.0), ring(4.0, 0.0)]
    return rings_mesh(rings, cap_center=(0.0, 0.0, 0.0))


def rotate_x(surface, deg, about=(0.0, 1.0, 0.0)):
    a = math.radians(deg)
    out = []
    for x, y, z in surface.v:
        y0, z0 = y - about[1], z - about[2]
        out.append((x, about[1] + y0 * math.cos(a) - z0 * math.sin(a), about[2] + y0 * math.sin(a) + z0 * math.cos(a)))
    return TriangleSurface(out, surface.t)


def rim_angle(p):
    c, r = p.points
    return math.degrees(math.atan2(r[1] - c[1], r[0] - c[0]))


class RetopoFits(unittest.TestCase):
    def test_hole_floor_gives_the_hole_radius(self):
        s, _ = session_on(cup())
        s.set_tool(CIRCLE)
        press_ray(s, (0.3, 10.0, 0.2), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)
        self.assertAlmostEqual(s.pending.radius(), 1.5, delta=0.01)
        self.assertIn("rim", s.message)

    def test_ring_top_takes_the_outer_rim(self):
        s, _ = session_on(cup())
        s.set_tool(CIRCLE)
        press_ray(s, (3.0, 10.0, 0.1), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)
        self.assertAlmostEqual(s.pending.radius(), 4.0, delta=0.01)

    def test_tilted_rim_asks_for_another_projection(self):
        boss = rotate_x(prism(geo.circle_points((0.0, 0.0), 3.0, 0.0, 48)), 30.0)
        s, _ = session_on(boss)
        s.set_tool(CIRCLE)
        press_ray(s, (0.2, 10.0, 0.6), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)          # drawn by hand from the click
        self.assertEqual(len(s.pending.points), 1)
        self.assertIn("by hand", s.message)
        self.assertIn("tilted 30 deg", s.message)
        # A cylinder lying along Z, its side clicked from the top: the section is
        # not seen from this axis, plasma_retopo's free axis says which one.
        lying = rings_mesh([[(2.0 * math.cos(2 * math.pi * i / 48), 2.0 * math.sin(2 * math.pi * i / 48), z * 0.5)
                             for i in range(48)] for z in range(9)])
        s, _ = session_on(lying)
        s.set_tool(CIRCLE)
        press_ray(s, (1.97, 10.0, 2.0), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)          # drawn by hand from the click
        self.assertEqual(len(s.pending.points), 1)
        self.assertIn("by hand", s.message)
        self.assertIn("set Projection to Front (+Z)", s.message)

    def test_slightly_tilted_rim_is_fitted_in_its_own_plane(self):
        boss = rotate_x(prism(geo.circle_points((0.0, 0.0), 3.0, 0.0, 48)), 8.0)
        s, _ = session_on(boss)
        s.set_tool(CIRCLE)
        press_ray(s, (0.2, 10.0, 0.4), (0.0, -1.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)
        # The true radius of the rim, not the ellipse it makes once projected.
        self.assertIn("radius 3.00", s.message)
        self.assertIn("8 deg off the view", s.message)

    def test_noisy_side_is_robust(self):
        rnd = random.Random(3)
        rings = []
        for k in range(7):
            pts = []
            for x, y, z in ring(2.0, k * 0.5, 64):
                f = 1.0 + rnd.uniform(-0.004, 0.004)
                pts.append((x * f, y, z * f))
            rings.append(pts)
        for i in (5, 70, 200):      # a few scan spikes
            k, j = divmod(i, 64)
            x, y, z = rings[k][j]
            rings[k][j] = (x * 1.12, y, z * 1.12)
        s, _ = session_on(rings_mesh(rings))
        s.set_tool(CIRCLE)
        press_ray(s, (10.0, 1.6, 0.3), (-1.0, 0.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)
        self.assertAlmostEqual(s.pending.radius(), 2.0, delta=0.02)
        self.assertLess(geo.dist(s.pending.points[0], (0.0, 0.0)), 0.02)

    def test_phase_turns_the_rim(self):
        s, _ = session_on(prism(geo.circle_points((0.0, 0.0), 2.0, 0.0, 48)))
        s.set_tool(CIRCLE)
        press_ray(s, (10.0, 1.0, 0.3), (-1.0, 0.0, 0.0))
        p = s.pending
        a0, r0 = rim_angle(p), p.radius()
        s.set_fit_option("phase", 90.0)
        self.assertIs(s.pending, p)
        d = (rim_angle(p) - a0) % 360.0
        self.assertAlmostEqual(min(d, 360.0 - d), 90.0, delta=0.01)
        self.assertAlmostEqual(p.radius(), r0, places=6)

    def test_angle_refits_and_keeps_the_segments(self):
        s, _ = session_on(prism(geo.circle_points((0.0, 0.0), 2.0, 0.0, 48)))
        s.set_tool(CIRCLE)
        press_ray(s, (10.0, 1.0, 0.3), (-1.0, 0.0, 0.0))
        s.set_segments(24)
        s.set_fit_option("angle", 10.0)
        self.assertEqual(s.settings.fit_angle, 10.0)
        self.assertIsNotNone(s.pending)
        self.assertEqual(s.pending.segments, 24)
        self.assertAlmostEqual(s.pending.radius(), 2.0, delta=0.01)
        self.assertIsNotNone(s._fit_live())

    def test_arc_on_a_full_side_says_full_turn(self):
        s, _ = session_on(prism(geo.circle_points((0.0, 0.0), 2.0, 0.0, 48)))
        s.set_tool(ARC)
        press_ray(s, (10.0, 1.0, 0.3), (-1.0, 0.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)
        self.assertIn("Full turn probable", s.message)

    def test_half_cylinder_gives_a_half_arc(self):
        half = [(2 * math.cos(a), 2 * math.sin(a)) for a in [math.pi * k / 24 for k in range(25)]]
        s, _ = session_on(prism(half))
        s.set_tool(ARC)
        press_ray(s, (0.3, 1.0, 10.0), (0.0, 0.0, -1.0))
        self.assertIsNotNone(s.pending, s.message)
        self.assertIn("180 deg", s.message)
        self.assertNotIn("Full turn", s.message)
        for q in s.pending.polyline()[0]:
            self.assertAlmostEqual(geo.dist(q, (0.0, 0.0)), 2.0, delta=0.02)

    def test_bevel_edge_must_be_seen_end_on(self):
        box = prism([(0, 0), (4, 0), (4, 4), (0, 4)])
        s, _ = session_on(box)
        s.set_tool(BEVEL)
        press_ray(s, (2.0, 10.0, 2.0), (0.0, -1.0, 0.0))     # top
        press_ray(s, (2.0, 1.0, -10.0), (0.0, 0.0, 1.0))     # side z = 0: edge along X
        self.assertIsNone(s.pending)
        self.assertIn("Projection", s.message)

    def test_region_drawn_while_fitting(self):
        outline = geo.fillet_polygon([(0, 0), (8, 0), (8, 6), (0, 6)], 2.0, 12, corners=[1])
        s, _ = session_on(prism(outline))
        s.set_tool(BEVEL)
        press_ray(s, (3.0, 1.0, -10.0), (0.0, 0.0, 1.0))
        self.assertTrue(s.overlay().fit_region)
        s.on_key(CANCEL)
        self.assertFalse(s.overlay().fit_region)
        press_ray(s, (3.0, 1.0, -10.0), (0.0, 0.0, 1.0))
        press_ray(s, (20.0, 1.0, 4.0), (-1.0, 0.0, 0.0))
        self.assertIsNotNone(s.pending, s.message)
        n = len(s.overlay().fit_region)
        self.assertGreater(n, 4)
        s.set_fit_option("tolerance", 0.02)         # refit both sides
        self.assertIsNotNone(s.pending, s.message)
        self.assertAlmostEqual(s.pending.points[1][0], 8.0, delta=0.05)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertFalse(s.overlay().fit_region)

    def test_retopo_fit_numerics(self):
        # Same numbers as plasma_retopo on a clean cylinder and a plane.
        pts, nrm = [], []
        for k in range(3):
            for i in range(32):
                a = 2 * math.pi * i / 32
                pts.append((3 + 1.5 * math.cos(a), k * 0.4, -2 + 1.5 * math.sin(a)))
                nrm.append((math.cos(a), 0.0, math.sin(a)))
        f = rf.robust_cylinder(pts, nrm)
        self.assertAlmostEqual(f["radius"], 1.5, places=6)
        self.assertAlmostEqual(abs(f["axis"][1]), 1.0, places=6)
        cov = rf.analyze_cylinder_coverage(pts, f)
        self.assertTrue(cov["complete_candidate"])
        pl = rf.robust_plane([(x, 0.5 * x + 0.1 * z, z) for x in range(5) for z in range(5)])
        self.assertAlmostEqual(abs(pl["normal"] @ rf.unit((-0.5, 1.0, -0.1))), 1.0, places=6)
        self.assertEqual(fit.projection_for((0.1, 0.2, -0.9)), "Back (-Z)")


if __name__ == "__main__":
    unittest.main()
