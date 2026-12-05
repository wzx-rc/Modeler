"""v0.20.6 : Fill par blocs en grille (contours à angles droits, un bloc par trou),
Rings respecté pour une forme seule. Romain, 5 déc 2026 (comparaison Algo contre IA)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plasma_dessin.core import assembly, blocks, fill, geometry as geo  # noqa: E402


def poly(i, pts, kind="trace"):
    return {"id": i, "type": kind, "closed": True, "points": [tuple(p) for p in pts]}


def circle(i, c, r, n):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, 0.0, n),
            "data": {"center": list(c), "radius": r, "phase": 0.0, "segments": n}}


def angles(res):
    out = []
    for f in res.faces:
        pts = [res.vertices[i] for i in f]
        for k in range(4):
            a, b, c = pts[k - 1], pts[k], pts[(k + 1) % 4]
            v1, v2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
            cos = (v1[0] * v2[0] + v1[1] * v2[1]) / (math.hypot(*v1) * math.hypot(*v2))
            out.append(math.degrees(math.acos(max(-1.0, min(1.0, cos)))))
    return out


def sound(test, res, comps):
    """Quads seulement, même sens, arêtes au plus 2 fois, bord = les contours."""
    edges = {}
    for f in res.faces:
        test.assertEqual(len(f), 4)
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            edges[k] = edges.get(k, 0) + 1
    test.assertLessEqual(max(edges.values()), 2)
    test.assertEqual(res.info["flipped"], 0)
    for c in comps:
        if c["type"] in ("trace", "rect", "circle"):
            for p in c["points"]:
                test.assertTrue(any(math.dist(p, v) < 1e-6 for v in res.vertices), (c["id"], p))
    border = [v for (a, b), n in edges.items() if n == 1 for v in (a, b)]
    polys = [c["points"] for c in comps]
    for i in set(border):
        v = res.vertices[i]
        test.assertTrue(any(fill._seg_dist(v, pts[k], pts[(k + 1) % len(pts)]) < 1e-6
                            for pts in polys for k in range(len(pts))), v)


U = [(-6, -5), (6, -5), (6, 5), (3, 5), (3, -2), (-3, -2), (-3, 5), (-6, 5)]
L = [(-6, -5), (6, -5), (6, 0), (0, 0), (0, 5), (-6, 5)]
RECT = [(-7, -4), (7, -4), (7, 4), (-7, 4)]


class BlockTests(unittest.TestCase):
    def test_rect_and_L_are_grids(self):
        for pts in (RECT, L, [(0, -6), (6, 0), (0, 6), (-6, 0)]):
            comps = [poly("o", pts)]
            res = assembly.fill_regions(comps)
            self.assertTrue(res.info.get("blocks"))
            sound(self, res, comps)
            self.assertTrue(all(abs(a - 90.0) < 1e-6 for a in angles(res)))

    def test_former_refusals_now_fill(self):
        cases = [[poly("o", U), circle("i", (0, -3.5), 0.9, 16)],
                 [poly("o", RECT, "rect"), circle("a", (-3, 0), 1.5, 16), circle("b", (3, 0), 1.5, 16)],
                 [poly("o", RECT, "rect"), circle("a", (-4, 1), 1.0, 12), poly("b", [(1, -2), (4, -2), (4, 1), (1, 1)], "rect")]]
        for k, comps in enumerate(cases):
            res = assembly.fill_regions(comps)
            self.assertTrue(res.info.get("blocks"), comps[0]["id"])
            self.assertEqual(res.info["holes"], len(comps) - 1)
            sound(self, res, comps)
            # Trous décalés en hauteur : une même rangée de cellules pour les deux,
            # le cercle y est en haut de sa cellule (quads en éventail, ~16°).
            self.assertGreater(min(angles(res)), 30.0 if k < 2 else 12.0)

    def test_rect_with_one_circle(self):
        comps = [poly("o", RECT, "rect"), circle("i", (0, 0), 2.0, 24)]
        res = assembly.fill_regions(comps)
        self.assertTrue(res.info.get("blocks"))
        sound(self, res, comps)
        self.assertGreater(min(angles(res)), 40.0)

    def test_rings_setting(self):
        comps = [poly("o", RECT, "rect"), circle("i", (0, 0), 2.0, 24)]
        for r in (1, 3):
            self.assertEqual(assembly.fill_regions(comps, rings=r).rings, r)

    def test_not_for_other_shapes(self):
        star = poly("s", [(math.cos(math.pi * k / 5 - math.pi / 2) * (6.5 if k % 2 == 0 else 3.0),
                           math.sin(math.pi * k / 5 - math.pi / 2) * (6.5 if k % 2 == 0 else 3.0))
                          for k in range(10)])
        self.assertIsNone(blocks.fill_blocks([star]))
        self.assertIsNone(blocks.fill_blocks([circle("c", (0, 0), 3, 24)]))
        bev = {"id": "b", "type": "rect", "closed": True,
               "points": geo.fillet_polygon(RECT, 1.0, 4), "data": {"corners": RECT, "bevel": {"radius": 1.0, "segments": 4}}}
        self.assertIsNone(blocks.fill_blocks([bev]))
        guide = {"id": "g", "type": "segment", "closed": False, "points": [(-7, 0), (0, 0)], "data": {"role": "guide"}}
        self.assertIsNone(blocks.fill_blocks([poly("o", RECT), guide]))
        # trou dans un trou : les parties emboîtées s'en chargent
        nested = [poly("o", [(-6.5, -6.5), (6.5, -6.5), (6.5, 6.5), (-6.5, 6.5)]), circle("m", (0, 0), 4.2, 24),
                  poly("i", [(-1.5, -1.5), (1.5, -1.5), (1.5, 1.5), (-1.5, 1.5)])]
        self.assertIsNone(blocks.fill_blocks(nested))

    def test_single_shape_rings_reported(self):
        star = poly("s", [(math.cos(math.pi * k / 5 - math.pi / 2) * (6.5 if k % 2 == 0 else 3.0),
                           math.sin(math.pi * k / 5 - math.pi / 2) * (6.5 if k % 2 == 0 else 3.0))
                          for k in range(10)])
        for r in (1, 2, 3):
            res = fill.fill_single(star, rings=r)
            self.assertEqual(res.rings, r)


if __name__ == "__main__":
    unittest.main()
