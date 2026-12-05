"""Tests du remplissage en quads (sans Maya)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from plasma_dessin.core import fill  # noqa: E402
from plasma_dessin.core import geometry as geo  # noqa: E402

SQUARE = [(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)]


def comp(i, kind, pts, **data):
    return {"id": i, "type": kind, "closed": True, "points": [list(p) for p in pts], "data": data}


def square_circle(n=20, center=(0.0, 0.0), r=2.5, rings=0):
    circle = geo.circle_points(center, r, 0.3, n)
    return fill.fill_components([comp("sq", "trace", SQUARE), comp("ci", "circle", circle)],
                                rings=rings), circle


class FillTests(unittest.TestCase):
    def test_square_circle_only_quads(self):
        res, circle = square_circle()
        self.assertEqual(res.loop_points, 20)
        self.assertTrue(all(len(f) == 4 for f in res.faces))
        self.assertEqual(len(res.faces), 20 * res.rings)
        self.assertEqual(res.info["flipped"], 0)
        self.assertGreater(res.info["min_angle"], 30)
        self.assertEqual(res.info["outer"], "sq")
        self.assertEqual(res.info["inner"], "ci")

    def test_circle_points_kept_exactly(self):
        res, circle = square_circle()
        inner_ring = res.vertices[-res.loop_points:]
        for p in circle:
            self.assertTrue(any(geo.dist(p, q) < 1e-9 for q in inner_ring))

    def test_square_corners_kept_and_sides_straight(self):
        res, _ = square_circle()
        outer_ring = res.vertices[:res.loop_points]
        for c in SQUARE:
            self.assertTrue(any(geo.dist(c, q) < 1e-9 for q in outer_ring), c)
        for x, z in outer_ring:  # chaque point extérieur est sur le carré
            self.assertAlmostEqual(max(abs(x), abs(z)), 5.0)
        per_side = {}
        for x, z in outer_ring:
            if abs(z + 5) < 1e-9 and abs(x - 5) > 1e-9:
                per_side.setdefault("bas", 0)
                per_side["bas"] += 1
        self.assertEqual(per_side["bas"], 5)  # 20 points / 4 côtés

    def test_watertight_grid(self):
        res, _ = square_circle(rings=3)
        edges = {}
        for f in res.faces:
            for k in range(4):
                e = tuple(sorted((f[k], f[(k + 1) % 4])))
                edges[e] = edges.get(e, 0) + 1
        self.assertTrue(all(v in (1, 2) for v in edges.values()))
        border = sum(1 for v in edges.values() if v == 1)
        self.assertEqual(border, 2 * res.loop_points)  # deux bords : carré et cercle

    def test_rings_auto_and_forced(self):
        res, _ = square_circle(rings=4)
        self.assertEqual(res.rings, 4)
        auto, _ = square_circle(n=32, r=1.5)
        self.assertGreaterEqual(auto.rings, 2)

    def test_off_center_and_rectangle(self):
        res, _ = square_circle(n=24, center=(1.6, -1.2), r=1.8)
        self.assertEqual(res.info["flipped"], 0)
        rect = [(-8.0, -4.0), (8.0, -4.0), (8.0, 4.0), (-8.0, 4.0)]
        res = fill.fill_components([comp("r", "trace", rect),
                                    comp("c", "circle", geo.circle_points((0, 0), 2.4, 0, 32))])
        self.assertEqual(res.info["flipped"], 0)

    def test_orientation_independent(self):
        cw = list(reversed(SQUARE))
        circle = list(reversed(geo.circle_points((0, 0), 2.5, 0.0, 16)))
        res = fill.fill_components([comp("a", "trace", cw), comp("b", "circle", circle)])
        self.assertEqual(res.info["flipped"], 0)

    def test_errors(self):
        # v0.20.5: a closed shape alone fills (core of quads), it is no longer an error.
        alone = fill.fill_components([comp("a", "trace", SQUARE)])
        self.assertTrue(alone.info["single"] and alone.info["flipped"] == 0)
        outside = geo.circle_points((20, 0), 2, 0, 12)
        with self.assertRaises(fill.FillError):
            fill.fill_components([comp("a", "trace", SQUARE), comp("b", "circle", outside)])
        two = [comp("a", "trace", SQUARE), comp("b", "circle", geo.circle_points((-2, 0), 1, 0, 8)),
               comp("c", "circle", geo.circle_points((2, 0), 1, 0, 8))]
        with self.assertRaises(fill.FillError):
            fill.fill_components(two)

    def test_open_components_ignored(self):
        res, _ = square_circle()
        comps = [comp("sq", "trace", SQUARE), comp("ci", "circle", geo.circle_points((0, 0), 2.5, 0, 20)),
                 {"id": "s", "type": "segment", "closed": False, "points": [[0, 0], [1, 1]]}]
        self.assertEqual(len(fill.fill_components(comps).faces), len(res.faces))

    def test_resample_loop_keeps_corners(self):
        pts = fill.resample_loop(SQUARE, 12, fill.find_corners(SQUARE))
        self.assertEqual(len(pts), 12)
        for c in SQUARE:
            self.assertTrue(any(geo.dist(c, q) < 1e-9 for q in pts))
        self.assertTrue(math.isclose(fill.signed_area(pts), 100.0))

    def test_faces_point_up(self):
        res, _ = square_circle()
        for f in fill.faces_y_up(res):
            a, b, c = (res.vertices[i] for i in f[:3])
            ny = (b[1] - a[1]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[1] - a[1])
            self.assertGreater(ny, 0)

    def test_rect_and_circle_drawn_with_the_tool(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import test_core as T
        from plasma_dessin.core.session import CIRCLE, RECT, VALIDATE
        s, scene = T.new_session()
        s.set_tool(RECT)
        T.drag(s, 0, 0, 200, 200)        # carré 10 x 10
        s.on_key(VALIDATE)
        s.set_tool(CIRCLE)
        T.drag(s, 100, 100, 160, 100)    # cercle centré, rayon 3
        s.set_segments(20)
        s.on_key(VALIDATE)
        comps = [dict(d, id=str(i)) for i, d in enumerate(scene.created)]
        res = fill.fill_components(comps)
        self.assertEqual(res.loop_points, 20)
        self.assertEqual(res.info["flipped"], 0)


class FreeModeTests(unittest.TestCase):
    """Option « Respecter les segments » désactivée."""

    def circle(self, i, c, r, n, ph=0.0):
        return comp(i, "circle", geo.circle_points(c, r, ph, n), center=list(c), radius=r, phase=ph, segments=n)

    def test_free_mode_ignores_circle_count_but_stays_on_circle(self):
        comps = [comp("sq", "rect", SQUARE), self.circle("ci", (0, 0), 2.5, 6)]
        res = fill.fill_components(comps, respect_segments=False)
        self.assertNotEqual(res.loop_points, 6)
        self.assertEqual(res.loop_points % 4, 0)  # multiple des coins du carré
        for p in res.vertices[-res.loop_points:]:  # sur le vrai cercle, pas sur l'hexagone
            self.assertAlmostEqual(geo.dist(p, (0, 0)), 2.5, places=6)
        self.assertEqual(res.info["flipped"], 0)

    def test_circle_in_circle_with_transitions(self):
        comps = [self.circle("o", (0, 0), 5, 24), self.circle("i", (0, 0), 2, 12)]
        res = fill.fill_components(comps, respect_segments=True)   # 24 -> 12 : 6 transitions 3 vers 1
        self.assertEqual(res.info["transitions"], 6)
        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
        self.assertTrue(all(len(f) == 4 for f in res.faces))
        for q in comps[0]["points"]:                                # les deux cercles gardent leurs points
            self.assertTrue(any(geo.dist(tuple(q), v) < 1e-9 for v in res.vertices[:24]))
        for q in comps[1]["points"]:
            self.assertTrue(any(geo.dist(tuple(q), v) < 1e-9 for v in res.vertices[-12:]))
        with self.assertRaises(fill.FillError) as ctx:              # écart impair : pas que des quads
            fill.fill_components([self.circle("o", (0, 0), 5, 24), self.circle("i", (0, 0), 2, 13)])
        self.assertIn("even", str(ctx.exception))
        with self.assertRaises(fill.FillError):                     # intérieur plus segmenté : refusé
            fill.fill_components([self.circle("o", (0, 0), 5, 12), self.circle("i", (0, 0), 2, 24)])
        res = fill.fill_components(comps, respect_segments=False)
        self.assertEqual(res.info["flipped"], 0)
        self.assertGreater(res.info["min_angle"], 60)

    def test_respect_mode_keeps_count(self):
        comps = [comp("sq", "rect", SQUARE), self.circle("ci", (0, 0), 2.5, 20)]
        self.assertEqual(fill.fill_components(comps, respect_segments=True).loop_points, 20)

    def test_bench_shapes_are_clean(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        sys.argv = sys.argv[:1] + [os.path.join(os.path.dirname(__file__), "..")]
        import banc_formes as B
        for respect in (True, False):
            for name, r, txt in B.run(respect):
                if r is None:
                    self.assertTrue(respect and ("segments différent" in txt or "impose" in txt),
                                    (name, txt))
                    continue
                self.assertEqual(r.info["flipped"], 0, name)
                self.assertEqual(r.info["outside"], 0, name)
                self.assertGreater(r.info["min_angle"], 10, name)


class BevelTests(unittest.TestCase):
    def test_fillet_corner_geometry(self):
        pts = geo.fillet_corner((0, 10), (0, 0), (10, 0), 2.0, 4)
        self.assertEqual(len(pts), 5)
        self.assertAlmostEqual(pts[0][1], 2.0)   # tangent sur BA à 2 du coin (90° : retrait = rayon)
        self.assertAlmostEqual(pts[-1][0], 2.0)
        for p in pts:                             # sur l'arc de centre (2, 2)
            self.assertAlmostEqual(geo.dist(p, (2, 2)), 2.0)
        self.assertEqual(len(geo.fillet_corner((0, 10), (0, 0), (10, 0), 2.0, 1)), 2)  # chanfrein

    def test_rect_bevel_drawn_with_tool(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import test_core as T
        from plasma_dessin.core.session import CIRCLE, RECT, VALIDATE
        s, scene = T.new_session(grid_snap=False)
        s.set_tool(RECT)
        T.drag(s, 0, 0, 200, 200)                 # carré (0,0)-(10,10)
        p = s.pending
        grip = T.project(p.bevel_grip())          # au coin (10, 0) tant que le rayon est nul
        self.assertEqual(grip, (200.0, 0.0))
        k = (math.sqrt(2) - 1) / math.sqrt(2)     # tirer en diagonale vers l'intérieur
        T.drag(s, 200, 0, 200 - 2 * k * 20, 2 * k * 20)
        self.assertAlmostEqual(p.bevel_radius(), 2.0, places=6)
        s.on_press(T.ev(300, 300, shift=True, middle=True))
        s.on_move(T.ev(324, 300, shift=True, middle=True))     # 4 -> 6 segments
        s.on_release(T.ev(324, 300, shift=True, middle=True))
        self.assertEqual(p.segments, 6)
        line, closed = p.polyline()
        self.assertTrue(closed)
        self.assertEqual(len(line), 4 * 7)
        s.on_key(VALIDATE)
        d = scene.created[0]
        self.assertEqual(d["bevel"], {"radius": p.bevel_radius(), "segments": 6})
        s.set_tool(CIRCLE)
        T.drag(s, 100, 100, 160, 100)
        s.set_segments(32)
        s.on_key(VALIDATE)
        comps = [dict(c, id=str(i), data=c) for i, c in enumerate(scene.created)]
        res = fill.fill_components(comps, respect_segments=True)
        self.assertEqual(res.loop_points, 32)
        outer_ring = res.vertices[:32]
        for q in d["points"]:                     # tous les points du bevel sont gardés
            self.assertTrue(any(geo.dist(tuple(q), v) < 1e-9 for v in outer_ring))
        free = fill.fill_components(comps, respect_segments=False)
        self.assertEqual(free.info["flipped"], 0)

    def test_gear_with_hole(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import banc_formes as B
        gear = B.poly("o", B.gear_pts(12, 5.2, 6.6))
        hole = B.circle("i", (0, 0), 2.2, 60)
        res = fill.fill_components([gear, hole], respect_segments=True)
        self.assertEqual(res.loop_points, 60)
        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
        coarse = fill.fill_components([gear, B.circle("i", (0, 0), 2.2, 48)], respect_segments=True)
        self.assertEqual(coarse.info["transitions"], 6)              # 60 sommets de dents -> trou de 48
        self.assertEqual(coarse.info["flipped"] + coarse.info["outside"], 0)
        free = fill.fill_components([gear, B.circle("i", (0, 0), 2.2, 48)], respect_segments=False)
        self.assertGreaterEqual(free.loop_points, 60)  # au moins tous les sommets des dents
        self.assertEqual(free.info["flipped"] + free.info["outside"], 0)


class TransitionTests(unittest.TestCase):
    def test_bevel_segments_always_kept(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import banc_formes as B
        rect = B.beveled("o", B.rect_pts((0, 0), 6, 4.5), 1.8, 6, "rect")   # 4 x 7 = 28 points
        for n, respect in ((16, True), (12, True), (16, False), (40, True)):
            res = fill.fill_components([rect, B.circle("i", (0, 0), 2.2, n)], respect_segments=respect)
            out = res.vertices[:res.info.get("outer_count", res.loop_points)]
            for q in rect["points"]:                     # chaque point du bevel est un sommet du maillage
                self.assertTrue(any(geo.dist(tuple(q), v) < 1e-9 for v in out), (n, respect))
            self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
            self.assertTrue(all(len(f) == 4 for f in res.faces))
            if respect and n < 28:
                self.assertEqual(res.loop_points, n)      # le cercle garde ses segments
                self.assertEqual(res.info["transitions"], (28 - n) // 2)
            self.assertGreater(res.info["min_angle"], 20)

    def test_transition_mesh_is_watertight(self):
        """Chaque arête intérieure est partagée par exactement deux quads."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import banc_formes as B
        res = fill.fill_components([B.beveled("o", B.rect_pts((0, 0), 5, 5), 1.5, 3, "rect"),
                                    B.circle("i", (0, 0), 2.2, 12)])
        count = {}
        for f in res.faces:
            for k in range(4):
                e = tuple(sorted((f[k], f[(k + 1) % 4])))
                count[e] = count.get(e, 0) + 1
        boundary = [e for e, c in count.items() if c == 1]
        self.assertTrue(all(c in (1, 2) for c in count.values()))
        self.assertEqual(len(boundary), res.info["outer_count"] + res.loop_points)


def _on_path(p, path, closed=False):
    pts = list(path) + ([path[0]] if closed else [])
    return min(fill._seg_dist(p, pts[i], pts[i + 1]) for i in range(len(pts) - 1))


class GuideTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import banc_guides as G
        self.G = G

    def _columns(self, res):
        n = res.loop_points
        rows = len(res.vertices) // n
        return [[res.vertices[r * n + i] for r in range(rows)] for i in range(n)]

    def _assert_column_follows(self, res, path):
        best = min(max(_on_path(v, path) for v in col) for col in self._columns(res))
        self.assertLess(best, 1e-3)

    def test_diagonal_guides_become_edge_columns(self):
        borders, guides = self.G.CASES[0][1], self.G.CASES[0][2]
        res = fill.fill_components(borders + guides, respect_segments=False)
        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
        for g in guides:
            self._assert_column_follows(res, g["points"])
        # Respecter : le cercle garde ses 20 points ; la colonne part du coin et
        # rejoint le sommet du cercle le plus proche du bout de la guide.
        res = fill.fill_components(borders + guides, respect_segments=True)
        self.assertEqual(res.loop_points, 20)
        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
        cols = self._columns(res)
        for g in guides:
            col = min(cols, key=lambda c: geo.dist(c[0], g["points"][0]))
            self.assertLess(geo.dist(col[0], g["points"][0]), 1e-9)
            self.assertLess(geo.dist(col[-1], g["points"][-1]), 0.5)

    def test_closed_guide_becomes_edge_loop(self):
        borders, guides = self.G.CASES[1][1], self.G.CASES[1][2]
        for respect in (True, False):
            res = fill.fill_components(borders + guides, respect_segments=respect)
            n = res.loop_points
            start = res.info["row_starts"][1]
            for v in res.vertices[start:start + n]:  # boucle d'arêtes sur le cercle guide
                self.assertAlmostEqual(geo.dist(v, (0, 0)), 3.4, places=9)
            self.assertEqual(len(res.info["bands"]), 2)
            self.assertEqual(res.info["flipped"] + res.info["outside"], 0)

    def test_curved_guides_followed(self):
        borders, guides = self.G.CASES[4][1], self.G.CASES[4][2]
        res = fill.fill_components(borders + guides, respect_segments=False)
        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
        for g in guides:
            self._assert_column_follows(res, g["points"])

    def test_guide_must_reach_both_shapes(self):
        borders, guides = self.G.CASES[-1][1], self.G.CASES[-1][2]
        with self.assertRaises(fill.FillError):
            fill.fill_components(borders + guides)

    def test_guide_outside_is_ignored(self):
        borders = self.G.CASES[0][1]
        far = self.G.guide("far", [(20, 20), (25, 25)])
        a = fill.fill_components(borders, respect_segments=False)
        b = fill.fill_components(borders + [far], respect_segments=False)
        self.assertEqual(a.vertices, b.vertices)

    def test_crossing_guides_refused(self):
        borders = [comp("o", "rect", SQUARE),
                   comp("i", "circle", geo.circle_points((0, 0), 1.5, 0.0, 16),
                        center=[0, 0], radius=1.5, phase=0.0, segments=16)]
        crossing = [self.G.guide("a", [(5, 0), (3.5, 3.5), (-0.26, 1.48)]),   # bord droit -> 100°
                    self.G.guide("b", [(0, 5), (3, 2), (1.48, 0.26)])]        # bord haut -> 10°
        with self.assertRaises(fill.FillError):
            fill.fill_components(borders + crossing, respect_segments=False)

    def test_respect_mode_counts_between_guides(self):
        outer = comp("o", "circle", geo.circle_points((0, 0), 5, 0.0, 24),
                     center=[0, 0], radius=5, phase=0.0, segments=24)
        inner = comp("i", "circle", geo.circle_points((0, 0), 2, 0.0, 24),
                     center=[0, 0], radius=2, phase=0.0, segments=24)
        guides = [self.G.guide("a", [(5, 0), (2, 0)]), self.G.guide("b", [(-5, 0), (-2, 0)])]
        res = fill.fill_components([outer, inner] + guides, respect_segments=True)
        self.assertEqual(res.loop_points, 24)
        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
        for g in guides:
            self._assert_column_follows(res, g["points"])

    def test_guide_drawn_with_tool(self):
        import test_core as T
        from plasma_dessin.core.session import CIRCLE, GUIDE, RECT, SEGMENT, VALIDATE
        s, scene = T.new_session(grid_snap=False)
        s.set_tool(RECT)
        T.drag(s, 0, 0, 200, 200)                 # carré (0,0)-(10,10)
        s.on_key(VALIDATE)
        s.set_tool(CIRCLE)
        T.drag(s, 100, 100, 150, 100)             # cercle centre (5,5), rayon 2.5
        s.set_segments(16)
        s.on_key(VALIDATE)
        s.on_key(GUIDE)
        self.assertTrue(s.guide)
        self.assertTrue(s.overlay().guide)
        self.assertIn("guide", s.overlay().tool_label)
        s.set_tool(SEGMENT)
        T.click(s, 200, 100)                      # milieu du côté droit
        T.click(s, 150, 100)                      # point du cercle (accroche)
        s.on_key(VALIDATE)
        self.assertEqual(scene.created[-1]["role"], "guide")
        self.assertNotIn("role", scene.created[0])
        s.on_key(GUIDE)
        self.assertFalse(s.guide)
        comps = [dict(c, id=str(i), data=c) for i, c in enumerate(scene.created)]
        res = fill.fill_components(comps, respect_segments=True)
        self.assertEqual(res.loop_points, 16)
        self.assertEqual(res.info["guides"], ["2"])
        self._assert_column_follows(res, scene.created[-1]["points"])

    def test_guide_bench_has_no_bad_quads(self):
        for name, borders, guides in self.G.CASES[:-1]:
            for respect in (True, False):
                res = fill.fill_components(borders + guides, respect_segments=respect)
                self.assertEqual(res.info["flipped"] + res.info["outside"], 0, name)


if __name__ == "__main__":
    unittest.main()
