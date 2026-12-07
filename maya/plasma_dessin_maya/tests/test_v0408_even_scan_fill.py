"""v0.40.8 (Romain, 7 déc 2026 12 h 22, closed Pen on a sphere): « trop de
point de segmentation » (points bunched at the ends of each span) and « il ne
veut pas prendre le path alors que c'est une forme assez simple » (the shape
drawn round the sphere, seen in the axis of its drawing, folds: no fill)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import air, assembly  # noqa: E402
from plasma_dessin.core.session import CURVE, Pending  # noqa: E402


def pen(points, handles, segments=6, straight=()):
    p = Pending(CURVE, [tuple(q) for q in points], segments=segments, closed=True, mode="pen")
    p.tangents = {i: tuple(h) for i, h in handles.items()}
    p.straight = set(straight)
    return p


class EvenPen(unittest.TestCase):
    def test_points_evenly_spaced_on_curved_spans(self):
        # long handles: the old cut (equal t) bunched points at the ends
        p = pen([(0, 0), (10, 0), (10, 10), (0, 10)],
                {0: (6, -3), 1: (3, 6), 2: (-6, 3), 3: (-3, -6)}, segments=8)
        line = p._curve_polyline(marks=[])
        n = len(p.points)
        for k in range(n):
            a = line.index(p.points[k])
            b = line.index(p.points[(k + 1) % n]) if k < n - 1 else len(line)
            span = line[a:b + 1] if k < n - 1 else line[a:] + [line[0]]
            lens = [math.dist(u, v) for u, v in zip(span, span[1:])]
            self.assertLess(max(lens) / min(lens), 1.3, (k, lens))

    def test_straight_spans_are_cut_too(self):
        p = pen([(0, 0), (10, 0), (10, 10), (0, 10)], {}, segments=4, straight={0, 1, 2, 3})
        line = p._curve_polyline(marks=[])
        self.assertEqual(len(line), 16)
        lens = [math.dist(u, v) for u, v in zip(line, line[1:] + line[:1])]
        self.assertAlmostEqual(max(lens), 2.5)
        self.assertAlmostEqual(min(lens), 2.5)

    def test_force_points_kept(self):
        pts = [(0, 0), (10, 0), (10, 10), (0, 10)]
        p = pen(pts, {0: (4, -2), 2: (-4, 2)}, segments=5)
        marks = []
        line = p._curve_polyline(marks=marks)
        for q in pts:
            self.assertIn(q, line)


# A sphere, and a closed line drawn on its front (+Z), stored in the frame of -X.
C, R = (0.0, 0.0, 0.0), 10.0
OFF = 0.3


def sphere_hit(o, d, reach):
    oc = [o[i] - C[i] for i in range(3)]
    b = sum(oc[i] * d[i] for i in range(3))
    c = sum(x * x for x in oc) - R * R
    disc = b * b - c
    if disc < 0:
        return None
    for t in (-b - math.sqrt(disc), -b + math.sqrt(disc)):
        if 0 <= t <= reach:
            p = tuple(o[i] + t * d[i] for i in range(3))
            return p, tuple((p[i] - C[i]) / R for i in range(3))
    return None


def front_loop(n=60, spread=0.9):
    """A wavy closed loop round +Z on the sphere (at the offset), 3D and seen in -X."""
    pts3 = []
    for k in range(n):
        a = 2 * math.pi * k / n
        th = spread * (1 + 0.15 * math.sin(3 * a))
        x, y = math.sin(th) * math.cos(a), math.sin(th) * math.sin(a)
        z = math.cos(th)
        pts3.append(tuple((R + OFF) * v for v in (x, y, z)))
    pts2 = [(-p[2], p[1]) for p in pts3]      # seen along X: (z, y)
    return pts2, pts3


class ScanFill(unittest.TestCase):
    def comps(self):
        p2, p3 = front_loop()
        c2 = {"id": "a", "type": "curve", "closed": True, "points": p2, "data": {}}
        return [c2], [dict(c2, points3=p3)]

    def test_side_on_detected(self):
        c2, c3 = self.comps()
        self.assertTrue(air.side_on(c2, c3))

    def test_same_axis_not_side_on(self):
        _c2, c3 = self.comps()
        seen = [dict(c3[0], points=[(p[0], p[1]) for p in c3[0]["points3"]])]   # seen along Z
        self.assertFalse(air.side_on(seen, c3))

    def test_filled_on_the_scan(self):
        _c2, c3 = self.comps()
        v3, faces, info, _res = air.fill_on_scan(c3, sphere_hit, OFF)
        self.assertGreater(len(faces), 20)
        self.assertEqual(info["scan"]["missed"], 0)
        self.assertEqual(info.get("flipped", 0), 0)
        for v in v3:
            self.assertAlmostEqual(math.dist(v, C), R + OFF, delta=0.02)   # border: on chords
        out = 0
        for f in faces:
            p = [v3[i] for i in f]
            e1 = [p[1][i] - p[0][i] for i in range(3)]
            e2 = [p[2][i] - p[0][i] for i in range(3)]
            n = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
            m = [sum(q[i] for q in p) / len(p) for i in range(3)]
            out += sum(n[i] * m[i] for i in range(3)) > 0
        self.assertEqual(out, len(faces))

    def test_border_on_the_lines(self):
        _c2, c3 = self.comps()
        v3, faces, info, _res = air.fill_on_scan(c3, sphere_hit, OFF)
        self.assertGreaterEqual(info["scan"]["on_lines"], len(c3[0]["points3"]))

    def test_flat_drawing_unchanged(self):
        # a square on the ground: the usual 2D fill still does it
        sq = [(0, 0), (4, 0), (4, 4), (0, 4)]
        c2 = [{"id": "s", "type": "trace", "closed": True, "points": sq, "data": {}}]
        c3 = [dict(c2[0], points3=[(x, 0.0, y) for x, y in sq])]
        self.assertFalse(air.side_on(c2, c3))
        assembly.fill_regions(c2)




class SideFree(unittest.TestCase):
    """v0.40.9 (Romain, 12 h 37 : « Enlève le fait qu'il y ait un côté auto ou un
    plan -X etc ») : WZX Retopo shows no side and is not limited by one."""
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def src(self, name):
        with open(os.path.join(self.ROOT, "plasma_dessin", "maya_tool", name), encoding="utf-8") as f:
            return f.read()

    def test_palette_sets_side_free(self):
        self.assertIn("self.ctrl.side_free = True", self.src("retopo_ui.py"))
        self.assertNotIn("set_auto_side", self.src("retopo_ui.py"))

    def test_controller_side_free(self):
        c = self.src("controller.py")
        self.assertIn("self.side_free = False", c)
        self.assertIn('("" if c.side_free else', c)           # no side in the viewport label
        self.assertIn("Frame.free_name((-d[0], -d[1], -d[2]))", c)   # v0.41.0: the view, no axis
        self.assertIn("or self.side_free)", c)                  # container: every side


if __name__ == "__main__":
    unittest.main()
