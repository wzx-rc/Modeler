"""v0.22.0 : Fill sur des traits ouverts et non connectés (fermeture fictive).

Romain, 6 déc 2026 : « Il ne doit pas y avoir nécessité que les path soient
fermés, c'est l'algo qui ferme "fictivement" s'il a besoin [...] On peut donc
avoir plein de draw non connectés et ça peut quand même fill. »"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402
from plasma_dessin.core.fermeture import close_open  # noqa: E402


def seg(i, a, b):
    return {"id": i, "type": "segment", "closed": False, "points": [tuple(a), tuple(b)], "data": {}}


def line(i, pts, kind="polyline"):
    return {"id": i, "type": kind, "closed": False, "points": [tuple(p) for p in pts], "data": {}}


def circle(i, c, r, n):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, 0.0, n),
            "data": {"center": list(c), "radius": r, "phase": 0.0, "segments": n}}


def arc(i, c, r, a0, a1, n=16):
    pts = [(c[0] + r * math.cos(a0 + (a1 - a0) * k / n), c[1] + r * math.sin(a0 + (a1 - a0) * k / n))
           for k in range(n + 1)]
    return line(i, pts, "arc")


def area(res):
    tot = 0.0
    for f in res.faces:
        pts = [res.vertices[i] for i in f]
        tot += abs(fill.signed_area(pts))
    return tot


def min_angle(res):
    worst = 180.0
    for f in res.faces:
        pts = [res.vertices[i] for i in f]
        n = len(pts)
        for k in range(n):
            a, b, c = pts[k - 1], pts[k], pts[(k + 1) % n]
            v1, v2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
            cos = (v1[0] * v2[0] + v1[1] * v2[1]) / (math.hypot(*v1) * math.hypot(*v2))
            worst = min(worst, math.degrees(math.acos(max(-1.0, min(1.0, cos)))))
    return worst


def four_sides(gap=0.3):
    """A 6 x 4 rectangle drawn as 4 segments that do not touch."""
    return [seg("b", (gap, 0), (6 - gap, 0)), seg("r", (6, gap), (6, 4 - gap)),
            seg("t", (6 - gap, 4), (gap, 4)), seg("l", (0, 4 - gap), (0, gap))]


def diese():
    """# : two horizontal and two vertical lines crossing, ends sticking out."""
    return [seg("h1", (-1, 0), (7, 0)), seg("h2", (-1, 6), (7, 6)),
            seg("v1", (0, -1), (0, 7)), seg("v2", (6, -1), (6, 7))]


class TestCloseOpen(unittest.TestCase):
    def test_nothing_open_untouched(self):
        comps = [circle("c", (0, 0), 2, 16)]
        out, info = close_open(comps)
        self.assertIs(out, comps)
        self.assertIsNone(info)

    def test_guides_are_not_borders(self):
        g = seg("g", (0, 0), (5, 0))
        g["role"] = "guide"
        comps = [circle("c", (0, 0), 2, 16), g]
        out, info = close_open(comps)
        self.assertIsNone(info)

    def test_four_sides_gaps_bridged(self):
        out, info = close_open(four_sides())
        self.assertEqual(info["open"], 4)
        self.assertEqual(info["gaps_closed"], 4)
        self.assertEqual(info["loops"], 1)
        loops = [c for c in out if c["data"].get("fictive")]
        self.assertEqual(len(loops), 1)
        self.assertTrue(loops[0]["closed"])
        self.assertEqual(sorted(loops[0]["data"]["from"]), ["b", "l", "r", "t"])
        # Straight lines carried on to their crossing: sharp corners, area 24.
        a = abs(fill.signed_area(loops[0]["points"]))
        self.assertAlmostEqual(a, 24.0, places=6)

    def test_arc_ends_get_a_straight_bridge(self):
        # Curved ends are not carried on: the ( ) stays flat at the top and bottom.
        left = arc("l", (3, 0), 3, math.radians(120), math.radians(240))
        right = arc("r", (2, 0), 3, math.radians(-60), math.radians(60))
        out, info = close_open([left, right])
        loop = [c for c in out if c["data"].get("fictive")][0]
        ys = [p[1] for p in loop["points"]]
        self.assertAlmostEqual(max(ys), 3 * math.sin(math.radians(120)), places=6)

    def test_short_stroke_extended_to_the_next(self):
        # A side stops short of the next one: carried on to it, the tail cut.
        comps = [seg("b", (0, 0), (5.6, 0)), seg("r", (6, -0.5), (6, 4.5)),
                 seg("t", (6.5, 4), (-0.5, 4)), seg("l", (0, 4.4), (0, -0.4))]
        out, info = close_open(comps)
        self.assertEqual(info["extended"], 1)
        loop = [c for c in out if c["data"].get("fictive")][0]
        self.assertAlmostEqual(abs(fill.signed_area(loop["points"])), 24.0, places=6)

    def test_overshoots_cut(self):
        out, info = close_open(diese())
        self.assertEqual(info["trimmed"], 8)
        self.assertEqual(info["gaps_closed"], 0)
        loop = [c for c in out if c["data"].get("fictive")][0]
        self.assertAlmostEqual(abs(fill.signed_area(loop["points"])), 36.0, places=6)

    def test_closed_shapes_kept(self):
        comps = diese() + [circle("c", (3, 3), 1, 16)]
        out, info = close_open(comps)
        self.assertTrue(any(c["id"] == "c" for c in out))
        self.assertEqual(info["loops"], 1)

    def test_interior_line_dropped(self):
        comps = four_sides(0.0) + [seg("m", (0, 2), (6, 2))]
        out, info = close_open(comps)
        self.assertEqual(info["loops"], 1)
        loop = [c for c in out if c["data"].get("fictive")][0]
        self.assertAlmostEqual(abs(fill.signed_area(loop["points"])), 24.0, places=6)
        self.assertFalse(any(c["id"] == "m" for c in out))

    def test_lines_inside_a_closed_shape_ignored(self):
        # A + drawn inside a closed rectangle: not a hole (it stays out, as before).
        rect = {"id": "r", "type": "rectangle", "closed": True,
                "points": [(0, 0), (6, 0), (6, 4), (0, 4)], "data": {}}
        comps = [rect, seg("h", (1, 2), (5, 2)), seg("v", (3, 1), (3, 3))]
        out, info = close_open(comps)
        self.assertIs(out, comps)
        self.assertIsNone(info)
        res = assembly.fill_regions(comps)
        self.assertAlmostEqual(area(res), 24.0, delta=1e-6)

    def test_closed_shape_inside_open_lines_is_a_hole(self):
        rect = {"id": "r", "type": "rectangle", "closed": True,
                "points": [(2, 2), (4, 2), (4, 4), (2, 4)], "data": {}}
        res = assembly.fill_regions(diese() + [rect])
        self.assertAlmostEqual(area(res), 32.0, delta=1e-6)


class TestFillOpenLines(unittest.TestCase):
    def test_four_sides_fill(self):
        res = assembly.fill_regions(four_sides())
        self.assertGreater(len(res.faces), 10)
        self.assertTrue(all(len(f) == 4 for f in res.faces))
        self.assertAlmostEqual(area(res), 24.0, delta=1e-6)
        self.assertGreater(min_angle(res), 89.0)
        self.assertEqual(res.info["closing"]["open"], 4)

    def test_diese_fill_grid(self):
        res = assembly.fill_regions(diese())
        self.assertAlmostEqual(area(res), 36.0, delta=1e-6)
        self.assertGreater(min_angle(res), 89.0)
        self.assertEqual(res.info["closing"]["trimmed"], 8)

    def test_diese_with_hole(self):
        res = assembly.fill_regions(diese() + [circle("c", (3, 3), 1, 16)])
        hole = math.pi * 1.0 * math.sin(2 * math.pi / 16) * 16 / (2 * math.pi)   # 16-gon area
        self.assertAlmostEqual(area(res), 36.0 - hole, delta=1e-3)
        self.assertGreater(min_angle(res), 30.0)

    def test_open_u(self):
        res = assembly.fill_regions([line("u", [(0, 6), (0, 0), (6, 0), (6, 6)])])
        self.assertAlmostEqual(area(res), 36.0, delta=1e-6)
        self.assertEqual(res.info["closing"]["gaps_closed"], 1)

    def test_arc_alone(self):
        res = assembly.fill_regions([arc("a", (0, 0), 3, 0.0, math.pi)])
        self.assertGreater(len(res.faces), 4)
        self.assertGreater(min_angle(res), 15.0)
        self.assertLess(area(res), math.pi * 9 / 2 + 1e-6)

    def test_two_arcs(self):
        # ( ) : a barrel 5 wide, the top and bottom left open (gaps of 2).
        left = arc("l", (3, 0), 3, math.radians(120), math.radians(240))
        right = arc("r", (2, 0), 3, math.radians(-60), math.radians(60))
        res = assembly.fill_regions([left, right])
        self.assertGreater(len(res.faces), 4)
        self.assertEqual(res.info["closing"]["open"], 2)
        self.assertEqual(res.info["closing"]["gaps_closed"], 2)

    def test_single_segment_refused(self):
        with self.assertRaises(fill.FillError):
            assembly.fill_regions([seg("s", (0, 0), (5, 0))])

    def test_closed_shapes_alone_unchanged(self):
        res = assembly.fill_regions([circle("c", (0, 0), 3, 16)])
        self.assertNotIn("closing", res.info)


if __name__ == "__main__":
    unittest.main()
