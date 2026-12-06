"""v0.24.0 : les traits dessinés à l'intérieur d'une forme sont des arêtes du
maillage (lignes de force), avec des boucles de maintien de chaque côté."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plasma_dessin.core import assembly, lignes  # noqa: E402


def C(i, pts, closed=False, guide=False, kind="trace"):
    return {"id": i, "type": kind, "closed": closed, "points": [tuple(map(float, p)) for p in pts],
            "data": ({"role": "guide"} if guide else {})}


RECT = C("r", [(0, 0), (6, 0), (6, 4), (0, 4)], True, kind="rect")
# Face avant du jerrycan de test (cm) : contour, milieu de la rainure du cadre, 4 rainures en X.
OUTLINE = C("o", [(-15, 2), (16, 2), (16, 43), (13, 43), (6, 38.5), (-5, 38.5), (-9, 37), (-15, 33)], True)
FRAME = C("f", [(-5.0, 14.65), (6.1, 14.65), (6.1, 25.9), (-5.0, 25.9)], True, guide=True, kind="rect")
DIAGS = [C("tr", [(6.1, 25.9), (14.3, 36.3), (16, 43)]), C("tl", [(-5.0, 25.9), (-12.1, 32.4), (-15, 33)]),
         C("bl", [(-5.0, 14.65), (-13.1, 4.1), (-15, 2)]), C("br", [(6.1, 14.65), (14.5, 7.4), (16, 2)])]


def edges_of(res):
    out = set()
    for f in res.faces:
        for a, b in zip(f, f[1:] + f[:1]):
            out.add((min(a, b), max(a, b)))
    return out


def on_line(res, a, b, tol=1e-6):
    """Vertices of the mesh on the segment ab, sorted along it."""
    got = []
    for i, p in enumerate(res.vertices):
        d, t, _q = lignes._proj(p, a, b)
        if d <= tol:
            got.append((t, i))
    return [i for _t, i in sorted(got)]


def line_is_edges(res, a, b):
    ids = on_line(res, a, b)
    ed = edges_of(res)
    return len(ids) >= 2 and all((min(x, y), max(x, y)) in ed for x, y in zip(ids, ids[1:]))


def watertight(res):
    count = {}
    for f in res.faces:
        if len(f) != 4 or len(set(f)) != 4:
            return False
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            count[k] = count.get(k, 0) + 1
    return all(n <= 2 for n in count.values())


class TestForceLines(unittest.TestCase):
    def test_line_across_a_rectangle_is_an_edge_loop(self):
        res, why = lignes.fill_lines([RECT, C("v", [(2, 0), (2, 4)])])
        self.assertIsNone(why)
        self.assertEqual(res.info["lines"]["patches"], 2)
        self.assertTrue(line_is_edges(res, (2, 0), (2, 4)))
        self.assertTrue(watertight(res))
        self.assertEqual(res.info["flipped"], 0)

    def test_cross_and_t(self):
        res, _ = lignes.fill_lines([RECT, C("v", [(3, 0), (3, 4)]), C("h", [(0, 2), (6, 2)])])
        self.assertEqual(res.info["lines"]["patches"], 4)
        self.assertTrue(line_is_edges(res, (3, 0), (3, 4)) and line_is_edges(res, (0, 2), (6, 2)))
        res, _ = lignes.fill_lines([RECT, C("v", [(3, 0), (3, 4)]), C("h", [(0, 2), (3, 2)])])
        self.assertEqual(res.info["lines"]["patches"], 3)       # a T: the far side keeps one patch
        self.assertTrue(line_is_edges(res, (0, 2), (3, 2)) and watertight(res))

    def test_short_line_is_carried_on_and_a_loose_one_left_out(self):
        res, _ = lignes.fill_lines([RECT, C("v", [(3, 0.5), (3, 3.5)])])
        self.assertEqual(res.info["lines"]["extended"], 2)
        self.assertTrue(line_is_edges(res, (3, 0), (3, 4)))
        res, _ = lignes.fill_lines([RECT, C("v", [(3, 0), (3, 2)])])
        self.assertEqual(res.info["lines"]["loose"], ["v"])
        self.assertEqual(res.info["lines"]["patches"], 1)

    def test_nothing_inside_is_left_to_the_usual_fill(self):
        self.assertEqual(lignes.fill_lines([RECT]), (None, None))
        hole = C("c", [(2, 1), (4, 1), (4, 3), (2, 3)], True, kind="rect")
        self.assertEqual(lignes.fill_lines([RECT, hole]), (None, None))

    def test_guide_loop_is_filled_on_both_sides_a_shape_stays_a_hole(self):
        loop = C("g", [(2, 1), (4, 1), (4, 3), (2, 3)], True, guide=True, kind="rect")
        res, why = lignes.fill_lines([RECT, loop])
        self.assertIsNone(why)
        self.assertEqual(res.info["lines"]["patches"], 5)     # 4 around (4 corner lines added) + the middle
        self.assertEqual(res.info["lines"]["added"], 4)
        area = sum(abs(lignes.signed_area([res.vertices[i] for i in f])) for f in res.faces)
        self.assertAlmostEqual(area, 24.0, places=6)
        hole = C("c", [(2, 1), (4, 1), (4, 3), (2, 3)], True, kind="rect")
        res, why = lignes.fill_lines([RECT, hole, C("v", [(1, 0), (1, 4)])])
        self.assertIsNone(why)
        area = sum(abs(lignes.signed_area([res.vertices[i] for i in f])) for f in res.faces)
        self.assertAlmostEqual(area, 20.0, places=6)

    def test_fill_regions_uses_the_lines(self):
        res = assembly.fill_regions([RECT, C("v", [(2, 0), (2, 4)])])
        self.assertIn("lines", res.info)
        res = assembly.fill_regions([RECT, C("v", [(2, 0), (2, 4)])], lines=False)
        self.assertNotIn("lines", res.info)
        # a region with 5 corners is refused by the lines; the usual fill answers, with the reason
        penta = C("p", [(0, 0), (6, 0), (7, 3), (3, 6), (-1, 3)], True)
        res = assembly.fill_regions([penta, C("v", [(3, 0), (3, 6)])])
        self.assertTrue("lines" in res.info or res.info.get("lines_note"))


class TestSupportLoops(unittest.TestCase):
    def test_loops_on_both_sides_of_the_line(self):
        res, _ = lignes.fill_lines([RECT, C("v", [(2, 0), (2, 4)])], support=0.3)
        self.assertTrue(line_is_edges(res, (2, 0), (2, 4)))
        self.assertTrue(line_is_edges(res, (1.7, 0), (1.7, 4)))
        self.assertTrue(line_is_edges(res, (2.3, 0), (2.3, 4)))
        self.assertTrue(watertight(res))
        self.assertEqual(res.info["flipped"], 0)

    def test_no_support_along_the_outline(self):
        res, _ = lignes.fill_lines([RECT, C("v", [(2, 0), (2, 4)])], support=0.3)
        self.assertFalse(line_is_edges(res, (0.3, 0), (0.3, 4)))

    def test_held_points(self):
        pts = lignes._held_points([(0, 0), (10, 0)], 5, True, True, 0.6)
        self.assertEqual([round(p[0], 3) for p in pts], [0, 0.6, 3.533, 6.467, 9.4, 10])
        pts = lignes._held_points([(0, 0), (1, 0)], 3, True, True, 0.6)     # too short: the loops come closer
        self.assertEqual(len(pts), 4)
        self.assertLess(pts[1][0], 0.5)


class TestJerrycanFace(unittest.TestCase):
    def comps(self):
        return [OUTLINE, FRAME] + DIAGS

    def test_five_patches_along_the_grooves(self):
        res, why = lignes.fill_lines(self.comps(), support=0.6)
        self.assertIsNone(why)
        self.assertEqual(res.info["lines"]["patches"], 5)
        self.assertEqual(res.info["flipped"], 0)
        self.assertTrue(watertight(res))
        for d in DIAGS:
            a, b = d["points"][0], d["points"][1]
            self.assertTrue(line_is_edges(res, a, b), d["id"])
        f = FRAME["points"]
        for a, b in zip(f, f[1:] + f[:1]):
            self.assertTrue(line_is_edges(res, a, b))
        # the holding loop inside the frame
        self.assertTrue(line_is_edges(res, (-4.4, 15.25), (5.5, 15.25)))

    def test_a_line_bent_just_before_it_joins_is_told(self):
        bent = [C("tl", [(-5.0, 25.9), (-5.3, 28.4), (-12.1, 32.4), (-15, 33)]) if d["id"] == "tl" else d
                for d in DIAGS]
        res, why = lignes.fill_lines([OUTLINE, FRAME] + bent)
        self.assertIsNone(res)
        self.assertIn("segments", why)
        # the usual fill still answers, and the reason is kept for the message
        res = assembly.fill_regions([OUTLINE, FRAME] + bent)
        self.assertIn("segments", res.info.get("lines_note", ""))


if __name__ == "__main__":
    unittest.main()
