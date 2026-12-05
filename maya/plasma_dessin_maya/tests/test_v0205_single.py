"""v0.20.5: Fill d'une forme seule (Romain, 5 déc 2026 21 h 22 : « Une forme seule,
sans trou » choisi en premier)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402


def poly(i, pts, kind="trace"):
    return {"id": i, "type": kind, "closed": True, "points": [tuple(p) for p in pts]}


def circle(i, c, r, n):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, 0.0, n),
            "data": {"center": list(c), "radius": r, "phase": 0.0, "segments": n}}


def star(n, ro, ri):
    return [((ro if k % 2 == 0 else ri) * math.cos(math.pi * k / n),
             (ro if k % 2 == 0 else ri) * math.sin(math.pi * k / n)) for k in range(2 * n)]


def clean(res, outline):
    """Quads only, none flipped, every vertex inside (or on) the outline, edges used twice at most."""
    edges = {}
    for f in res.faces:
        assert len(f) == 4
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            edges[k] = edges.get(k, 0) + 1
    return res.info["flipped"] == 0 and res.info["outside"] == 0 and max(edges.values()) <= 2


class SingleShapeTests(unittest.TestCase):
    def test_shapes_alone_fill(self):
        for name, c in (("star", poly("s", star(5, 6.5, 3.0))),
                        ("rect", poly("r", [(-7, -4), (7, -4), (7, 4), (-7, 4)], "rect")),
                        ("circle", circle("c", (0, 0), 5.5, 24)),
                        ("hexagon", poly("h", geo.circle_points((0, 0), 6, 0.0, 6)))):
            res = assembly.fill_regions([c])
            # v0.20.6 : un rectangle passe par la grille de blocs.
            self.assertTrue(res.info.get("blocks") if name == "rect" else res.info.get("single"), name)
            self.assertTrue(clean(res, c["points"]), name)
            # The outline is kept: every drawn corner is a vertex of the mesh.
            if c["type"] != "circle":
                for p in c["points"]:
                    self.assertTrue(any(math.dist(p, v) < 1e-9 for v in res.vertices), (name, p))

    def test_respected_circle_keeps_its_points(self):
        c = circle("c", (0, 0), 5.0, 20)
        res = fill.fill_components([c])
        for p in c["points"]:
            self.assertTrue(any(math.dist(p, v) < 1e-9 for v in res.vertices))

    def test_odd_circle_says_why(self):
        with self.assertRaises(fill.FillError) as ctx:
            fill.fill_components([circle("c", (0, 0), 2.0, 15)])
        self.assertIn("even count", str(ctx.exception))
        res = fill.fill_components([circle("c", (0, 0), 2.0, 15)], respect_segments=False)
        self.assertEqual(res.info["flipped"], 0)

    def test_two_separate_shapes_and_a_part(self):
        sq = poly("a", [(-3, -2), (3, -2), (3, 2), (-3, 2)], "rect")
        far = circle("b", (10, 0), 2.0, 16)
        res = assembly.fill_regions([sq, far])
        self.assertEqual(res.info["regions"], 2)
        self.assertEqual(res.info["flipped"], 0)
        ring = [poly("o", [(-4, -4), (4, -4), (4, 4), (-4, 4)], "rect"), circle("h", (0, 0), 1.5, 16), far]
        res = assembly.fill_regions(ring)
        self.assertEqual(res.info["regions"], 2)
        # The hole stays a hole: no vertex strictly inside the small circle.
        self.assertFalse(any(math.dist(v, (0, 0)) < 1.4 for v in res.vertices))

    def test_winding_shape_alone_refused_with_a_reason(self):
        line = [(-6.5 + 13.0 * k / 47, 2.5 * math.sin(2 * math.pi * k / 47)) for k in range(48)]
        left, right = [], []
        for k, p in enumerate(line):
            a, b = line[max(0, k - 1)], line[min(47, k + 1)]
            t = (b[0] - a[0], b[1] - a[1])
            lt = math.hypot(*t)
            n = (-t[1] / lt, t[0] / lt)
            left.append((p[0] + n[0], p[1] + n[1]))
            right.append((p[0] - n[0], p[1] - n[1]))
        with self.assertRaises(fill.FillError) as ctx:
            fill.fill_components([poly("s", left + right[::-1])])
        self.assertIn("single shape", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
