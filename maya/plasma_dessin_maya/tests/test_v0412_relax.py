"""v0.41.2 (Romain, 7 déc 2026 13 h 59: « La topo produite est bien, il
manquerait juste un Relax comme à droite »): Relax after the Fill."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import assembly  # noqa: E402
from plasma_dessin.core.fill import signed_area  # noqa: E402
from plasma_dessin.core.relax import _border, relax  # noqa: E402


def blob(n=40):
    pts = []
    for k in range(n):
        a = 2 * math.pi * k / n
        r = 10 * (1 + 0.35 * math.cos(2 * a) + 0.1 * math.sin(3 * a))
        pts.append((r * math.cos(a), 0.6 * r * math.sin(a)))
    return [{"id": "a", "type": "trace", "closed": True, "points": pts, "data": {}}]


def areas(res):
    return [abs(signed_area([res.vertices[i] for i in f])) for f in res.faces]


class Relax(unittest.TestCase):
    def test_sizes_even_out(self):
        a = assembly.fill_regions(blob())
        b = assembly.fill_regions(blob(), relax=True)
        self.assertEqual(a.faces, b.faces)
        ra, rb = areas(a), areas(b)
        self.assertLess(max(rb) / min(rb), max(ra) / min(ra))
        self.assertTrue(b.info.get("relaxed"))

    def test_border_stays_and_nothing_flips(self):
        a = assembly.fill_regions(blob())
        b = assembly.fill_regions(blob(), relax=True)
        for i in _border(a.faces):
            self.assertEqual(a.vertices[i], b.vertices[i])
        s0 = [signed_area([a.vertices[i] for i in f]) for f in a.faces]
        s1 = [signed_area([b.vertices[i] for i in f]) for f in b.faces]
        self.assertTrue(all(x * y > 0 for x, y in zip(s0, s1)))

    def test_interior_line_stays(self):
        # a 2 x 1 grid of quads, a line drawn through the middle column
        verts = [(0, 0), (1, 0), (2, 0), (0, 1), (1.2, 1), (2, 1), (0, 2), (1, 2), (2, 2)]
        faces = [(0, 1, 4, 3), (1, 2, 5, 4), (3, 4, 7, 6), (4, 5, 8, 7)]
        line = [{"id": "l", "type": "trace", "closed": False, "points": [(1.2, -1), (1.2, 3)], "data": {}}]
        out = relax(verts, faces, line)
        self.assertEqual(out[4], (1.2, 1))
        free = relax(verts, faces, ())
        self.assertNotEqual(free[4], (1.2, 1))

    def test_off_by_default(self):
        a = assembly.fill_regions(blob())
        self.assertFalse(a.info.get("relaxed"))


if __name__ == "__main__":
    unittest.main()
