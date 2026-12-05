"""v0.19.1 (Romain, 5 Dec 2026 18:16): "le cercle et le carre ... ne doit pas
suivre totalement le scan mais conserver leur forme primitive et juste
s'aligner sur le scan en restant bien droit". A circle / rectangle drawn on a
scan lies flat on the scan's plane under it, keeps its true shape and size,
and its fill keeps the outline exactly."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface as S  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, heightfield  # noqa: E402


def circle(c, r, n=24):
    return [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n))
            for k in range(n)]


def dist(a, b):
    return math.sqrt(sum((a[i] - b[i]) ** 2 for i in range(3)))


def normal_of(pts):
    c = [sum(p[i] for p in pts) / len(pts) for i in range(3)]
    n = S._smallest_axis(pts)[1]
    return c, n


class Primitives(unittest.TestCase):
    def test_circle_on_a_tilted_face_keeps_its_radius(self):
        t = math.tan(math.radians(20))
        lf = Lifter(heightfield(lambda x, z: 2.0 + t * x, -4, 4, -4, 4, 40, 40))
        pts = circle((0.3, -0.2), 1.0)
        prim = S.primitive_on(lf, (0.3, -0.2), 1.0, pts)
        self.assertIsNotNone(prim)
        self.assertAlmostEqual(prim.tilt(), 20.0, delta=0.5)
        p3 = prim.map(pts)
        centre = prim.map([(0.3, -0.2)])[0]
        for q in p3:
            self.assertAlmostEqual(dist(q, centre), 1.0, places=9)   # a circle, not an ellipse
        _, n = normal_of(p3)
        for q in p3:
            self.assertLess(abs(sum(n[i] * (q[i] - centre[i]) for i in range(3))), 1e-9)  # flat
        # ... and it lies on the face (the face is a plane here).
        for q in p3:
            self.assertAlmostEqual(q[1], 2.0 + t * q[0], places=6)

    def test_nearly_flat_face_snaps_straight(self):
        t = math.tan(math.radians(5))
        lf = Lifter(heightfield(lambda x, z: 1.0 + t * x, -4, 4, -4, 4, 40, 40))
        pts = circle((0.0, 0.0), 1.5)
        prim = S.primitive_on(lf, (0.0, 0.0), 1.5, pts)
        self.assertEqual(prim.n, (0.0, 1.0, 0.0))
        ys = {round(q[1], 9) for q in prim.map(pts)}
        self.assertEqual(len(ys), 1)                  # straight, one height

    def test_circle_on_a_dome_sits_on_its_outline(self):
        lf = Lifter(heightfield(lambda x, z: 3.0 - 0.1 * (x * x + z * z), -4, 4, -4, 4, 60, 60))
        pts = circle((0.0, 0.0), 2.0, 32)
        prim = S.primitive_on(lf, (0.0, 0.0), 2.0, pts)
        ys = [q[1] for q in prim.map(pts)]
        self.assertAlmostEqual(min(ys), max(ys), places=9)
        # The dome is 2.6 high under the outline: the circle sits there, not at
        # the mean height of the disc (which would sink the outline into the scan).
        self.assertAlmostEqual(ys[0], 2.6, delta=0.02)

    def test_offset_moves_along_the_face_normal(self):
        t = math.tan(math.radians(30))
        lf = Lifter(heightfield(lambda x, z: t * x, -4, 4, -4, 4, 40, 40), offset=0.1)
        prim = S.primitive_on(lf, (0.0, 0.0), 1.0, circle((0.0, 0.0), 1.0))
        q = prim.map([(0.0, 0.0)])[0]
        self.assertAlmostEqual(q[1] - t * q[0], 0.1 / math.cos(math.radians(30)), places=4)

    def test_not_on_a_flat_plane_nor_the_ground(self):
        self.assertIsNone(S.primitive_on(Lifter(None), (0, 0), 1.0))
        lf = Lifter(heightfield(lambda x, z: 1.0, -4, 4, -4, 4, 10, 10))
        lf.set_plane(S.PlaneSurface((0, 1, 0), (0, 1, 0), 10))
        self.assertIsNone(S.primitive_on(lf, (0, 0), 1.0))

    def test_dict_round_trip(self):
        lf = Lifter(heightfield(lambda x, z: 0.2 * x, -4, 4, -4, 4, 40, 40))
        prim = S.primitive_on(lf, (0.5, 0.5), 1.0, circle((0.5, 0.5), 1.0))
        back = S.Primitive.from_dict(prim.to_dict(), lf.frame)
        for a, b in zip(prim.map(circle((0.5, 0.5), 1.0)), back.map(circle((0.5, 0.5), 1.0))):
            self.assertLess(dist(a, b), 1e-12)

    def test_extent(self):
        c, r = S.primitive_extent("circle", [], {"center": [1, 2], "radius": 3})
        self.assertEqual((c, r), ((1, 2), 3.0))
        c, r = S.primitive_extent("rect", [(0, 0), (4, 0), (4, 2), (0, 2)])
        self.assertEqual(c, (2.0, 1.0))
        self.assertAlmostEqual(r, math.hypot(4, 2) / 2)


class FillVertices(unittest.TestCase):
    def setUp(self):
        t = math.tan(math.radians(20))
        self.t = t
        self.lf = Lifter(heightfield(lambda x, z: 2.0 + t * x + 0.05 * math.sin(4 * z), -4, 4, -4, 4, 60, 60))
        self.ring = circle((0.0, 0.0), 1.0, 16)
        self.prim = S.primitive_on(self.lf, (0.0, 0.0), 1.0, self.ring)
        self.comp = {"id": "c", "type": "circle", "closed": True, "points": self.ring,
                     "data": {"center": [0.0, 0.0], "radius": 1.0,
                              "surface": {"primitive": self.prim.to_dict()}}}

    def test_outline_exact_inside_on_the_scan(self):
        verts = list(self.ring) + [(0.0, 0.0), (0.4, 0.1), (3.0, 3.0)]
        out = S.primitive_vertices([self.comp], verts, self.lf.frame, lift=self.lf.lift_all)
        drawn = self.prim.map(self.ring)
        for i in range(len(self.ring)):
            self.assertLess(dist(out[i], drawn[i]), 1e-12)     # the fill meets the drawing
        n = len(self.ring)
        self.assertIn(n, out)
        self.assertIn(n + 1, out)
        self.assertNotIn(n + 2, out)                            # outside: left to the scan
        # Inside: back on the scan, where the turned grid puts it.
        q = out[n + 1]
        hit = self.lf.lift_all([(q[0], q[2])])[0]
        self.assertLess(dist(q, hit), 1e-9)
        # Without lift: on the plane.
        flat = S.primitive_vertices([self.comp], verts, self.lf.frame)
        self.assertLess(dist(flat[n + 1], self.prim.map([(0.4, 0.1)])[0]), 1e-12)

    def test_vertex_on_a_draped_drawing_stays_on_the_scan(self):
        line = {"id": "l", "type": "freehand", "closed": False,
                "points": [(-0.5, 0.0), (0.5, 0.0)], "data": {}}
        verts = [(0.0, 0.0), (0.0, 0.3)]
        out = S.primitive_vertices([self.comp, line], verts, self.lf.frame, lift=self.lf.lift_all)
        self.assertNotIn(0, out)
        self.assertIn(1, out)

    def test_rectangle_outline(self):
        rect = [(-1.0, -0.5), (1.0, -0.5), (1.0, 0.5), (-1.0, 0.5)]
        prim = S.primitive_on(self.lf, (0.0, 0.0), math.hypot(1, 0.5), rect)
        comp = {"id": "r", "type": "rect", "closed": True, "points": rect,
                "data": {"surface": {"primitive": prim.to_dict()}}}
        verts = rect + [(0.0, -0.5), (1.0, 0.0)]
        out = S.primitive_vertices([comp], verts, self.lf.frame)
        p3 = prim.map(verts)
        for i in range(len(verts)):
            self.assertLess(dist(out[i], p3[i]), 1e-12)
        # A rectangle stays a rectangle: right angles, true side lengths.
        a, b, c = p3[0], p3[1], p3[3]
        ab = [b[i] - a[i] for i in range(3)]
        ac = [c[i] - a[i] for i in range(3)]
        self.assertAlmostEqual(sum(ab[i] * ac[i] for i in range(3)), 0.0, places=9)
        self.assertAlmostEqual(dist(a, b), 2.0, places=9)
        self.assertAlmostEqual(dist(a, c), 1.0, places=9)


if __name__ == "__main__":
    unittest.main()


class FittedCircle(unittest.TestCase):
    def test_fitted_circle_keeps_the_fit_plane(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from plasma_dessin.core import piece_essai as pe
        from plasma_dessin.core.session import CIRCLE
        from plasma_dessin.core.surface import TriangleSurface
        from test_v016_fit import press_ray, session_on
        v, t = pe.build(n=96)
        s, _ = session_on(TriangleSurface(v, t))
        s.set_tool(CIRCLE)
        for name, tool, rays, _expect in pe.CLICKS:
            if tool == "circle":
                break
        for o, d in rays:
            press_ray(s, o, d)
        self.assertIsNotNone(s.pending, s.message)
        f = s._fit_live()["res"]["fit"]
        data = s.export(s.pending)
        self.assertIn("fit_plane", data)
        prim = S.Primitive.from_fit(data["fit_plane"], s.fitter.frame, tuple(data["center"]))
        p3 = prim.map([tuple(q) for q in data["points"]])
        for q in p3:
            # On the fit's plane, around its centre.
            self.assertLess(abs(sum(prim.n[i] * (q[i] - f["center"][i]) for i in range(3))), 1e-9)
            self.assertAlmostEqual(dist(q, f["center"]), data["radius"], places=9)
