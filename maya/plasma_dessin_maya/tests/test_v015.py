"""Tests de la v0.15 sans Maya : composants Arc et Bevel, outil Bevel point
(fillet de sommet), aperçu allégé sur le scan, rectangle du plan net."""
import math
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from plasma_dessin.core import geometry as geo  # noqa: E402
from plasma_dessin.core import surface as surf  # noqa: E402
from plasma_dessin.core.session import (  # noqa: E402
    ARC, BACK, BEVEL, FILLET, RECT, TRACE, VALIDATE, Pending, Pointer, Session, SnapPoint, pending_from_data,
)

SCALE = 20.0


def project(p):
    return (p[0] * SCALE, p[1] * SCALE)


class FakeScene:
    """Scène en mémoire : les dessins validés, et l'édition d'un clic (begin_edit)."""

    def __init__(self):
        self.created = []
        self.updates = 0

    def snap_points(self):
        return [SnapPoint("c%d" % ci, pi, tuple(p)) for ci, comp in enumerate(self.created)
                for pi, p in enumerate(comp["points"])]

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)

    def update(self, comp_id, data):
        self.created[int(comp_id[1:])] = data
        self.updates += 1
        return comp_id


def session():
    sc = FakeScene()
    s = Session(sc)
    s.settings.grid_snap = False
    s.begin_edit = lambda cid: s.edit(cid, sc.created[int(cid[1:])])
    s.settings.auto_edit = False   # v0.37.0: these test the edit itself
    return s, sc


def ev(x, y, shift=False, middle=False):
    return Pointer((x, y), (x / SCALE, y / SCALE), project, shift=shift, middle=middle)


def click(s, x, y):
    s.on_move(ev(x, y))
    s.on_press(ev(x, y))
    s.on_release(ev(x, y))


def drag(s, x0, y0, x1, y1, steps=6):
    s.on_move(ev(x0, y0))
    s.on_press(ev(x0, y0))
    for i in range(1, steps + 1):
        s.on_move(ev(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps))
    s.on_release(ev(x1, y1))


class ArcGeometry(unittest.TestCase):
    def test_arc_passes_through_three_points(self):
        a, m, b = (0.0, 0.0), (1.0, 1.0), (2.0, 0.0)
        pts = geo.arc_points(a, m, b, 8)
        self.assertEqual(len(pts), 9)
        self.assertEqual(pts[0], a)
        self.assertEqual(pts[-1], b)
        for p in pts:   # tous sur le cercle de centre (1, 0), rayon 1
            self.assertAlmostEqual(geo.dist(p, (1.0, 0.0)), 1.0, places=9)
        self.assertAlmostEqual(geo.dist(pts[4], m), 0.0, places=9)

    def test_arc_side_follows_through_point(self):
        up = geo.arc_points((0, 0), (1, 0.4), (2, 0), 6)
        down = geo.arc_points((0, 0), (1, -0.4), (2, 0), 6)
        self.assertTrue(all(p[1] > 0 for p in up[1:-1]))
        self.assertTrue(all(p[1] < 0 for p in down[1:-1]))

    def test_major_arc(self):
        # Point de passage loin derrière la corde : l'arc fait plus d'un demi-tour.
        pts = geo.arc_points((-1, 0), (0, 3), (1, 0), 12)
        self.assertGreater(max(p[1] for p in pts), 2.9)
        self.assertGreater(max(abs(p[0]) for p in pts), 1.2)

    def test_aligned_points_give_a_straight_line(self):
        pts = geo.arc_points((0, 0), (1, 0), (4, 0), 4)
        self.assertEqual(pts, [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0), (4.0, 0.0)])

    def test_fillet_polyline_open_and_closed(self):
        line = geo.fillet_polyline([(0, 0), (4, 0), (4, 4)], {1: 1.0}, 4)
        self.assertEqual(line[0], (0, 0))
        self.assertEqual(line[-1], (4, 4))
        self.assertEqual(len(line), 2 + 5)
        self.assertAlmostEqual(geo.dist(line[1], (3.0, 0.0)), 0.0, places=9)
        # bouts d'une ligne ouverte : jamais arrondis
        self.assertEqual(geo.fillet_polyline([(0, 0), (4, 0), (4, 4)], {0: 1.0, 2: 1.0}, 4),
                         [(0, 0), (4, 0), (4, 4)])
        sq = [(0, 0), (4, 0), (4, 4), (0, 4)]
        loop = geo.fillet_polyline(sq, {0: 1.0, 2: 0.5}, 3, closed=True)
        self.assertEqual(len(loop), 2 + 2 * 4)
        # deux bevels voisins ne se chevauchent pas : retrait limité à la moitié du côté
        big = geo.fillet_polyline(sq, {0: 9.0, 1: 9.0}, 2, closed=True)
        xs = [p for p in big if abs(p[1]) < 1e-9]
        self.assertTrue(any(abs(p[0] - 2.0) < 1e-9 for p in xs))


class ArcTool(unittest.TestCase):
    def test_three_clicks_then_validate(self):
        s, sc = session()
        s.set_tool(ARC)
        click(s, 0, 0)
        click(s, 80, 0)
        self.assertTrue(s.pending.needs_more())
        s.on_move(ev(40, 30))                      # fantôme : l'arc passe par le curseur
        ov = s.overlay()
        self.assertEqual(len(ov.ghost_strips), 1)
        self.assertFalse(ov.ghost_lines)
        self.assertFalse(s.on_key(VALIDATE))       # pas encore de point de passage
        click(s, 40, 40)
        self.assertFalse(s.pending.needs_more())
        self.assertTrue(s.on_key(VALIDATE))
        d = sc.created[0]
        self.assertEqual(d["type"], "arc")
        self.assertFalse(d["closed"])
        self.assertEqual(len(d["points"]), s.settings.arc_segments + 1)
        self.assertEqual(d["points"][0], [0.0, 0.0])
        self.assertEqual(d["points"][-1], [4.0, 0.0])
        self.assertEqual(d["arc"]["through"], [2.0, 2.0])

    def test_segments_and_edit_roundtrip(self):
        s, sc = session()
        s.set_tool(ARC)
        for x, y in ((0, 0), (80, 0), (40, 40)):
            click(s, x, y)
        s.on_press(ev(100, 100, shift=True, middle=True))
        s.on_move(ev(100 + 4 * 12, 100, shift=True, middle=True))
        s.on_release(ev(100 + 4 * 12, 100, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 12)
        s.on_key(VALIDATE)
        p, guide = pending_from_data(sc.created[0])
        self.assertEqual((p.kind, p.segments, len(p.points)), (ARC, 12, 3))
        self.assertEqual(p.polyline()[0], [tuple(q) for q in sc.created[0]["points"]])
        # édition : tirer le point de passage change l'arc, les bouts restent
        self.assertTrue(s.edit("c0", sc.created[0]))
        drag(s, 40, 40, 40, 20)
        s.on_key(VALIDATE)
        d = sc.created[0]
        self.assertEqual(d["arc"]["through"], [2.0, 1.0])
        self.assertEqual((d["points"][0], d["points"][-1]), ([0.0, 0.0], [4.0, 0.0]))

    def test_back_removes_points(self):
        s, _ = session()
        s.set_tool(ARC)
        for x, y in ((0, 0), (80, 0), (40, 40)):
            click(s, x, y)
        s.on_key(BACK)
        self.assertEqual(len(s.pending.points), 2)
        self.assertTrue(s.pending.needs_more())


class BevelTool(unittest.TestCase):
    def make(self):
        s, sc = session()
        s.set_tool(BEVEL)
        for x, y in ((0, 0), (80, 0), (80, 80)):
            click(s, x, y)
        return s, sc

    def test_default_radius_and_shape(self):
        s, sc = self.make()
        p = s.pending
        self.assertGreater(p.bevel, 0)                         # poignée visible hors du coin
        self.assertGreater(geo.dist(p.bevel_grip(), p.points[1]), 0.1)
        line, closed = p.polyline()
        self.assertFalse(closed)
        self.assertEqual((line[0], line[-1]), ((0.0, 0.0), (4.0, 4.0)))
        self.assertEqual(len(line), 2 + p.segments + 1)
        self.assertNotIn((4.0, 0.0), line)                     # le coin vif a disparu
        self.assertTrue(s.on_key(VALIDATE))
        d = sc.created[0]
        self.assertEqual(d["type"], "bevel")
        self.assertEqual(d["corner"]["points"], [[0.0, 0.0], [4.0, 0.0], [4.0, 4.0]])

    def test_grip_sets_radius_and_edit_roundtrip(self):
        s, sc = self.make()
        p = s.pending
        gx, gy = project(p.bevel_grip())
        r0 = p.bevel_radius()
        drag(s, gx, gy, gx - 12, gy + 12)                      # vers l'intérieur : plus grand
        self.assertGreater(p.bevel_radius(), r0)
        # l'arc passe sous la poignée
        line, _ = p.polyline()
        self.assertLess(min(geo.dist(q, p.bevel_grip()) for q in line), 0.05)
        s.on_key(VALIDATE)
        q, _ = pending_from_data(sc.created[0])
        self.assertEqual(q.kind, BEVEL)
        self.assertAlmostEqual(q.bevel_radius(), p.bevel_radius(), places=9)
        self.assertEqual(q.polyline()[0], [tuple(v) for v in sc.created[0]["points"]])

    def test_one_segment_is_a_chamfer(self):
        s, _ = self.make()
        s.set_segments(1)
        line, _ = s.pending.polyline()
        self.assertEqual(len(line), 4)

    def test_flat_bevel_is_refused(self):
        s, _ = session()
        s.set_tool(BEVEL)
        for x, y in ((0, 0), (40, 0), (80, 0)):
            click(s, x, y)
        self.assertFalse(s.on_key(VALIDATE))
        self.assertIn("aligned", s.message)


def closed_trace(sc):
    sc.created.append({"type": "trace", "closed": True, "refs": {},
                       "points": [[0, 0], [8, 0], [8, 6], [0, 6]]})


class BevelPoint(unittest.TestCase):
    def test_drag_on_corner_fillets_and_saves(self):
        s, sc = session()
        closed_trace(sc)
        s.set_tool(FILLET)
        s.set_segments(4)
        drag(s, 160, 0, 160 - 20, 0)            # coin (8, 0), retrait 1
        self.assertIsNone(s.pending)            # enregistré au relâchement
        self.assertIsNone(s.editing)
        self.assertEqual(s.tool, FILLET)        # on reste dans l'outil
        self.assertEqual(sc.updates, 1)
        d = sc.created[0]
        self.assertEqual(d["type"], "trace")
        self.assertEqual(d["base_points"], [[0, 0], [8, 0], [8, 6], [0, 6]])
        self.assertAlmostEqual(d["fillets"]["1"], 1.0, places=9)   # coin droit : rayon = retrait
        self.assertEqual(len(d["points"]), 3 + 5)
        self.assertIn([7.0, 0.0], [[round(v, 9) for v in q] for q in d["points"]])
        self.assertIn("Corner rounded", s.message)

    def test_second_corner_and_change_radius(self):
        s, sc = session()
        closed_trace(sc)
        s.set_tool(FILLET)
        drag(s, 160, 0, 140, 0)
        drag(s, 0, 120, 0, 100)                 # coin (0, 6)
        d = sc.created[0]
        self.assertEqual(sorted(d["fillets"]), ["1", "3"])
        # reprendre le premier coin par un point de son bevel : le rayon change
        px, py = project(d["points"][2])
        drag(s, px, py, 160, 40)                # retrait 2 depuis le coin (8, 0)
        d = sc.created[0]
        self.assertAlmostEqual(d["fillets"]["1"], 2.0, places=6)
        # revenir sur le coin : coin vif
        px, py = project((8.0 - 2.0, 0.0))
        drag(s, px, py, 160, 0.5)
        self.assertNotIn("1", sc.created[0]["fillets"])

    def test_radius_is_limited_to_half_the_sides(self):
        s, sc = session()
        closed_trace(sc)
        s.set_tool(FILLET)
        drag(s, 160, 0, 0, 0)                   # très loin
        self.assertAlmostEqual(sc.created[0]["fillets"]["1"], 3.0, places=9)   # moitié du côté de 6

    def test_click_without_drag_changes_nothing(self):
        s, sc = session()
        closed_trace(sc)
        s.set_tool(FILLET)
        click(s, 160, 0)
        self.assertEqual(sc.updates, 0)
        self.assertIsNone(s.pending)
        self.assertNotIn("fillets", sc.created[0])

    def test_end_of_open_line_and_circle_are_refused(self):
        s, sc = session()
        sc.created.append({"type": "trace", "closed": False, "refs": {}, "points": [[0, 0], [4, 0], [4, 4]]})
        sc.created.append({"type": "circle", "closed": True, "refs": {}, "center": [20, 20], "radius": 1.0,
                           "phase": 0.0, "segments": 4, "points": [[21, 20], [20, 21], [19, 20], [20, 19]]})
        s.set_tool(FILLET)
        drag(s, 0, 0, 20, 20)
        self.assertIn("end of a line", s.message)
        self.assertEqual((sc.updates, s.pending, s.editing, s.tool), (0, None, None, FILLET))
        drag(s, 420, 400, 440, 420)
        self.assertIn("only on a corner", s.message)
        self.assertEqual(sc.updates, 0)
        drag(s, 80, 0, 80, 20)                  # le coin (4, 0) de la ligne ouverte : accepté
        self.assertEqual(sc.updates, 1)

    def test_rectangle_bevel(self):
        s, sc = session()
        sc.created.append({"type": "rect", "closed": True, "refs": {},
                           "corners": [[0, 0], [8, 0], [8, 6], [0, 6]],
                           "points": [[0, 0], [8, 0], [8, 6], [0, 6]]})
        s.set_tool(FILLET)
        s.set_segments(3)
        drag(s, 160, 0, 140, 0)
        d = sc.created[0]
        self.assertEqual(d["type"], "rect")
        # v0.16: only the pressed corner (8, 0) is rounded, the 3 others stay sharp.
        self.assertEqual(d["bevel"]["radius"], 0.0)
        self.assertEqual(list(d["bevel"]["corners"]), ["1"])
        self.assertAlmostEqual(d["bevel"]["corners"]["1"], 1.0, places=9)
        self.assertEqual(d["bevel"]["segments"], 3)
        self.assertEqual(len(d["points"]), 3 + 4)
        # A second corner, its own radius: both kept.
        drag(s, 160, 120, 160, 80)
        d = sc.created[0]
        self.assertEqual(sorted(d["bevel"]["corners"]), ["1", "2"])
        self.assertAlmostEqual(d["bevel"]["corners"]["2"], 2.0, places=9)
        self.assertAlmostEqual(d["bevel"]["corners"]["1"], 1.0, places=9)

    def test_filleted_trace_stays_editable(self):
        s, sc = session()
        closed_trace(sc)
        s.set_tool(FILLET)
        drag(s, 160, 0, 140, 0)
        p, _ = pending_from_data(sc.created[0])
        self.assertEqual((p.kind, len(p.points), p.closed), (TRACE, 4, True))
        self.assertEqual(p.polyline()[0], [tuple(q) for q in sc.created[0]["points"]])
        # déplacer un coin d'origine : le bevel suit
        s.set_tool(TRACE)
        self.assertTrue(s.edit("c0", sc.created[0]))
        drag(s, 160, 120, 200, 120)
        s.on_key(VALIDATE)
        d = sc.created[0]
        self.assertEqual(d["base_points"][2], [10.0, 6.0])
        self.assertIn("1", d["fillets"])


class PreviewOnScan(unittest.TestCase):
    def scan(self):
        return surf.heightfield(lambda x, z: 0.3 * math.sin(x) + 0.2 * math.cos(1.7 * z), 0, 20, 0, 20, 60, 60)

    def test_preview_is_cached_and_matches_exact_line(self):
        lf = surf.Lifter(self.scan(), offset=0.05, name="scan")
        pts = [(2.0, 2.0), (9.0, 3.0), (15.0, 12.0)]
        exact = lf.drape(pts, False)
        a = lf.drape_preview(pts, False)
        self.assertEqual(a, exact)                       # au repos : la ligne exacte
        self.assertIs(lf.drape_preview(list(pts), False), a)   # redemandée : rendue telle quelle
        lf.set_offset(0.2)
        self.assertIsNot(lf.drape_preview(pts, False), a)      # le support change : recalculée

    def test_moving_preview_is_lighter_but_close(self):
        lf = surf.Lifter(self.scan(), offset=0.05, name="scan")
        pts = [(2.0, 2.0), (9.0, 3.0), (15.0, 12.0)]
        exact = lf.drape(pts, False)
        light = lf.drape_preview(pts, False, moving=True)
        self.assertLess(len(light), len(exact) / 2.0)
        self.assertEqual(light[0], exact[0])
        k = lf.frame.k
        for q in light:                                   # même relief, à peu de chose près
            near = min(exact, key=lambda e: (e[0] - q[0]) ** 2 + (e[2] - q[2]) ** 2)
            self.assertLess(abs(near[k] - q[k]), 0.15)

    def test_moving_preview_costs_fewer_rays(self):
        scan = self.scan()
        calls = [0]
        lift = scan.lift

        def counted(frame, u, v):
            calls[0] += 1
            return lift(frame, u, v)
        scan.lift = counted
        lf = surf.Lifter(scan, offset=0.05, name="scan")
        pts = [(1.0, 1.0), (19.0, 19.0)]
        lf.drape_preview(pts, False, moving=True)
        moving = calls[0]
        calls[0] = 0
        lf._cache.clear()
        lf.drape(pts, False)
        self.assertLess(moving * 2.5, calls[0])

    def test_line_on_plane_is_not_subdivided(self):
        lf = surf.Lifter(self.scan(), offset=0.0, name="scan")
        lf.set_plane(surf.PlaneSurface((10, 1, 10), (0.05, 1.0, 0.02), 20.0))
        out = lf.drape([(2.0, 2.0), (18.0, 15.0)], False)
        self.assertEqual(len(out), 2)
        for q in out:
            self.assertAlmostEqual(sum(a * b for a, b in zip(q, lf.plane.n)) - lf.plane.d, 0.0, places=9)


class PlaneQuad(unittest.TestCase):
    def test_quad_lies_in_plane_and_follows_view_axis(self):
        pl = surf.PlaneSurface((1.0, 2.0, 3.0), (0.1, 1.0, 0.05), 10.0)
        q = pl.quad(half=2.0, along=(1.0, 0.0, 0.0), lift=0.25)
        self.assertEqual(len(q), 4)
        for c in q:
            self.assertAlmostEqual(sum(a * b for a, b in zip(c, pl.n)) - pl.d, 0.25, places=9)
        side = tuple(q[1][i] - q[0][i] for i in range(3))
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in side)), 4.0, places=9)
        self.assertLess(abs(side[2]), 0.05)                # côté dans la direction X de la vue
        self.assertGreater(side[0], 3.9)

    def test_quad_when_axis_is_the_normal(self):
        pl = surf.PlaneSurface((0, 0, 0), (1.0, 0.0, 0.0), 10.0)
        q = pl.quad(half=1.0, along=(1.0, 0.0, 0.0))
        self.assertTrue(all(abs(c[0]) < 1e-9 for c in q))


if __name__ == "__main__":
    unittest.main()
