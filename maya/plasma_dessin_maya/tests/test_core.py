"""Tests du noyau sans Maya :  python -m unittest discover -s tests  (depuis plasma_dessin_maya)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from plasma_dessin.core import spline  # noqa: E402
from plasma_dessin.core import geometry as geo  # noqa: E402
from plasma_dessin.core.session import (  # noqa: E402
    BACK, CANCEL, CIRCLE, FREEHAND, RECT, SEGMENT, TRACE, VALIDATE, Pointer, Session, Settings, SnapPoint,
    pending_from_data,
)

SCALE = 20.0  # 1 unité de sol = 20 pixels dans la vue factice


def project(p):
    return (p[0] * SCALE, p[1] * SCALE)


class FakeScene:
    def __init__(self):
        self.created = []

    def snap_points(self):
        pts = []
        for ci, comp in enumerate(self.created):
            for pi, p in enumerate(comp["points"]):
                pts.append(SnapPoint("c%d" % ci, pi, tuple(p)))
        return pts

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)

    def update(self, comp_id, data):
        self.created[int(comp_id[1:])] = data
        return comp_id


def ev(sx, sy, shift=False, ctrl=False, world=True, middle=False):
    w = (sx / SCALE, sy / SCALE) if world else None
    return Pointer((sx, sy), w, project, shift=shift, ctrl=ctrl, middle=middle)


def click(s, x, y, **kw):
    s.on_move(ev(x, y, **kw))
    s.on_press(ev(x, y, **kw))
    s.on_release(ev(x, y, **kw))


def drag(s, x0, y0, x1, y1, steps=5, **kw):
    s.on_move(ev(x0, y0, **kw))
    s.on_press(ev(x0, y0, **kw))
    for i in range(1, steps + 1):
        s.on_move(ev(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, **kw))
    s.on_release(ev(x1, y1, **kw))


def new_session(**settings):
    scene = FakeScene()
    return Session(scene, Settings(**settings)), scene


class GeometryTests(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(geo.snap_to_grid((0.26, -0.74), 0.5), (0.5, -0.5))
        self.assertEqual(geo.snap_to_grid((0.25, 0.75), 0.5), (0.5, 1.0))
        self.assertEqual(geo.snap_to_grid((-0.1, 0.1), 1), (0.0, 0.0))

    def test_ray(self):
        self.assertEqual(geo.ray_plane_y0((1, 10, 2), (0, -1, 0)), (1, 2))
        self.assertIsNone(geo.ray_plane_y0((0, 10, 0), (1, 0, 0)))       # parallèle
        self.assertIsNone(geo.ray_plane_y0((0, 10, 0), (1, 0.001, 0)))   # rasant
        self.assertIsNone(geo.ray_plane_y0((0, 10, 0), (0, 1, 0)))       # s'éloigne
        self.assertIsNone(geo.ray_plane_y0((0, 10, 0), (1, -1, 0), max_distance=5))
        hit = geo.ray_plane_y0((0, 10, 0), (1, -1, 0))
        self.assertAlmostEqual(hit[0], 10)

    def test_circle(self):
        pts = geo.circle_points((1, 2), 3, 0.4, 20)
        self.assertEqual(len(pts), 20)
        for p in pts:
            self.assertAlmostEqual(geo.dist(p, (1, 2)), 3)
        self.assertAlmostEqual(geo.phase_of((1, 2), pts[0]), 0.4)
        self.assertEqual(len({(round(x, 9), round(z, 9)) for x, z in pts}), 20)

    def test_segments_from_drag(self):
        self.assertEqual(geo.segments_from_drag(16, 0, 12, 3, 64), 16)
        self.assertEqual(geo.segments_from_drag(16, 11.9, 12, 3, 64), 16)
        self.assertEqual(geo.segments_from_drag(16, 48, 12, 3, 64), 20)
        self.assertEqual(geo.segments_from_drag(16, -48, 12, 3, 64), 12)
        self.assertEqual(geo.segments_from_drag(16, -9999, 12, 3, 64), 3)
        self.assertEqual(geo.segments_from_drag(16, 9999, 12, 3, 64), 64)


class SegmentTests(unittest.TestCase):
    def test_two_clicks_then_w(self):
        s, scene = new_session()
        click(s, 20, 20)
        self.assertEqual(len(s.pending.points), 1)
        click(s, 100, 60)
        self.assertEqual(s.pending.points, [(1.0, 1.0), (5.0, 3.0)])
        self.assertEqual(scene.created, [])  # rien de créé avant W
        self.assertTrue(s.on_key(VALIDATE))
        self.assertIsNone(s.pending)
        self.assertEqual(scene.created[0]["points"], [[1.0, 1.0], [5.0, 3.0]])
        self.assertFalse(scene.created[0]["closed"])

    def test_click_drag(self):
        s, scene = new_session()
        drag(s, 20, 20, 100, 60)
        self.assertEqual(s.pending.points, [(1.0, 1.0), (5.0, 3.0)])
        self.assertFalse(s.pending.needs_more())

    def test_small_jitter_is_a_click(self):
        s, _ = new_session()
        drag(s, 20, 20, 22, 21)  # 2 px : en dessous du seuil de glisser
        self.assertEqual(len(s.pending.points), 1)

    def test_same_point_refused(self):
        s, _ = new_session()
        click(s, 20, 20)
        click(s, 21, 21)  # même case de grille
        self.assertEqual(len(s.pending.points), 1)
        self.assertIn("on top of", s.message)

    def test_ghost_and_length_label(self):
        s, _ = new_session()
        click(s, 0, 0)
        s.on_move(ev(60, 80))
        ov = s.overlay()
        self.assertEqual(ov.ghost_lines, [((0.0, 0.0), (3.0, 4.0))])
        self.assertEqual(ov.cursor_label, "5.00 cm")

    def test_edit_point_before_w(self):
        s, scene = new_session()
        drag(s, 20, 20, 100, 60)
        drag(s, 100, 60, 140, 60)  # saisir l'arrivée et la déplacer
        self.assertEqual(s.pending.points[1], (7.0, 3.0))
        s.on_key(VALIDATE)
        self.assertEqual(scene.created[0]["points"][1], [7.0, 3.0])

    def test_press_when_complete_does_not_add(self):
        s, _ = new_session()
        drag(s, 20, 20, 100, 60)
        click(s, 200, 200)
        self.assertEqual(len(s.pending.points), 2)
        self.assertIn("W", s.message)

    def test_escape_and_backspace(self):
        s, scene = new_session()
        drag(s, 20, 20, 100, 60)
        s.on_key(BACK)
        self.assertEqual(len(s.pending.points), 1)
        s.on_key(CANCEL)
        self.assertIsNone(s.pending)
        self.assertEqual(scene.created, [])

    def test_off_ground(self):
        s, _ = new_session()
        s.on_press(ev(10, 10, world=False))
        self.assertIsNone(s.pending)
        self.assertIn("surface", s.message)

    def test_tool_switch_validates_or_drops(self):
        # v0.19: another tool validates the drawing in progress (as W), an
        # unfinished one is dropped (before: the switch was refused).
        s, scene = new_session()
        click(s, 20, 20)
        self.assertTrue(s.set_tool(CIRCLE))
        self.assertEqual(s.tool, CIRCLE)
        self.assertIsNone(s.pending)
        self.assertEqual(scene.created, [])
        self.assertIn("dropped", s.message)
        s.set_tool(SEGMENT)
        click(s, 20, 20)
        click(s, 80, 20)
        self.assertTrue(s.set_tool(RECT))
        self.assertEqual(len(scene.created), 1)
        self.assertEqual(scene.created[0]["type"], "segment")
        self.assertIsNone(s.pending)
        self.assertIn("validated", s.message)


class SnapTests(unittest.TestCase):
    def test_grid_and_ctrl(self):
        s, _ = new_session(grid_step=1.0)
        click(s, 27, 33)
        self.assertEqual(s.pending.points[0], (1.0, 2.0))
        s.on_key(CANCEL)
        click(s, 27, 33, ctrl=True)
        self.assertEqual(s.pending.points[0], (27 / SCALE, 33 / SCALE))

    def test_start_from_existing_point(self):
        s, scene = new_session(grid_snap=False)
        drag(s, 20, 20, 100, 20)
        s.on_key(VALIDATE)
        # Second segment qui part à 8 px de l'extrémité du premier.
        click(s, 106, 25)
        self.assertEqual(s.pending.points[0], (5.0, 1.0))
        self.assertEqual(s.hover.kind, "point")
        click(s, 100, 100)
        s.on_key(VALIDATE)
        self.assertEqual(scene.created[1]["refs"]["0"], {"component": "c0", "point": 1})
        self.assertEqual(len(scene.created), 2)  # composants distincts

    def test_far_point_not_snapped(self):
        s, _ = new_session(grid_snap=False)
        drag(s, 20, 20, 100, 20)
        s.on_key(VALIDATE)
        click(s, 120, 20)  # 20 px > seuil de 12 px
        self.assertEqual(s.pending.refs, {})


class TraceTests(unittest.TestCase):
    def test_open_trace(self):
        s, scene = new_session()
        s.set_tool(TRACE)
        for x, y in [(0, 0), (40, 0), (40, 40), (100, 40)]:
            click(s, x, y)
        self.assertTrue(s.pending.needs_more())
        s.on_key(VALIDATE)
        self.assertEqual(len(scene.created[0]["points"]), 4)
        self.assertFalse(scene.created[0]["closed"])

    def test_close_on_first_point_and_reopen(self):
        s, scene = new_session()
        s.set_tool(TRACE)
        for x, y in [(0, 0), (40, 0), (40, 40)]:
            click(s, x, y)
        click(s, 3, 2)  # sur le premier point
        self.assertTrue(s.pending.closed)
        self.assertEqual(len(s.pending.points), 3)
        s.on_key(BACK)
        self.assertFalse(s.pending.closed)
        click(s, 2, 1)
        s.on_key(VALIDATE)
        self.assertTrue(scene.created[0]["closed"])

    def test_single_point_cannot_validate(self):
        s, scene = new_session()
        s.set_tool(TRACE)
        click(s, 0, 0)
        self.assertFalse(s.on_key(VALIDATE))
        self.assertEqual(scene.created, [])

    def test_backspace_removes_points_then_pending(self):
        s, _ = new_session()
        s.set_tool(TRACE)
        click(s, 0, 0)
        click(s, 40, 0)
        s.on_key(BACK)
        s.on_key(BACK)
        self.assertIsNone(s.pending)


class CircleTests(unittest.TestCase):
    def make(self, **kw):
        s, scene = new_session(**kw)
        s.set_tool(CIRCLE)
        drag(s, 100, 100, 160, 100)  # centre (5,5), rayon 3
        return s, scene

    def test_circle_points(self):
        s, scene = self.make(circle_segments=20)
        ov = s.overlay()
        self.assertEqual(len(ov.pending_line), 20)
        self.assertTrue(ov.pending_closed)
        self.assertEqual(ov.pending_line[0], (8.0, 5.0))
        s.on_key(VALIDATE)
        d = scene.created[0]
        self.assertEqual(d["segments"], 20)
        self.assertEqual(len(d["points"]), 20)
        self.assertTrue(d["closed"])
        self.assertAlmostEqual(d["radius"], 3)

    def test_shift_drag_segments(self):
        s, _ = self.make(circle_segments=16)
        rim = s.pending.points[1]
        s.on_press(ev(300, 300, shift=True, middle=True))
        for x in range(300, 349, 4):
            s.on_move(ev(x, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 20)  # 48 px / 12
        self.assertEqual(s.overlay().cursor_label, "20 segments")
        s.on_move(ev(276, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 14)
        s.on_release(ev(276, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 14)  # relâcher conserve
        self.assertIsNotNone(s.pending)           # sans valider
        self.assertEqual(s.pending.points[1], rim)  # phase et rayon fixes
        self.assertEqual(s.pending.points[0], (5.0, 5.0))
        line, _ = s.pending.polyline()
        self.assertEqual(len(line), 14)
        for p in line:
            self.assertAlmostEqual(geo.dist(p, (5.0, 5.0)), 3)

    def test_shift_release_ends_gesture(self):
        s, _ = self.make(circle_segments=16)
        s.on_press(ev(300, 300, shift=True, middle=True))
        s.on_move(ev(336, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 19)
        s.on_move(ev(400, 300, shift=False))  # Maj relâchée
        self.assertEqual(s.pending.segments, 19)
        self.assertIsNone(s.gesture)

    def test_bounds_and_quick_return(self):
        s, _ = self.make(circle_segments=60)
        s.on_press(ev(300, 300, shift=True, middle=True))
        s.on_move(ev(900, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 64)
        s.on_move(ev(888, 300, shift=True, middle=True))  # 12 px de retour suffisent
        self.assertEqual(s.pending.segments, 63)
        s.on_move(ev(-2000, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 3)

    def test_segments_need_shift_and_middle_button(self):
        # Maj + clic gauche ne règle plus les segments, et le bouton du milieu
        # sans Maj ne fait rien : seul Maj + bouton milieu règle les segments.
        s, _ = self.make(circle_segments=16)
        s.on_press(ev(300, 300, shift=True))
        self.assertTrue(s.gesture is None or s.gesture["mode"] != "segments")
        s.on_release(ev(300, 300, shift=True))
        self.assertEqual(s.pending.segments, 16)
        s.on_press(ev(300, 300, middle=True))
        self.assertIsNone(s.gesture)
        s.on_move(ev(360, 300, middle=True))
        s.on_release(ev(360, 300, middle=True))
        self.assertEqual(s.pending.segments, 16)
        # Hors du sol, Maj + milieu marche quand même (seul le déplacement horizontal compte).
        s.on_press(ev(300, 300, shift=True, middle=True, world=False))
        s.on_move(ev(324, 300, shift=True, middle=True, world=False))
        s.on_release(ev(324, 300, shift=True, middle=True, world=False))
        self.assertEqual(s.pending.segments, 18)

    def test_drag_without_shift_does_not_change_segments(self):
        s, _ = self.make(circle_segments=16)
        drag(s, 300, 300, 400, 300)
        self.assertEqual(s.pending.segments, 16)
        self.assertEqual(len(s.pending.points), 2)

    def test_shift_before_radius_refused(self):
        s, _ = new_session()
        s.set_tool(CIRCLE)
        click(s, 100, 100)
        s.on_press(ev(150, 100, shift=True, middle=True))
        self.assertIsNone(s.gesture)
        self.assertIn("second point", s.message)

    def test_move_center_keeps_radius_and_phase(self):
        s, _ = self.make()
        drag(s, 100, 100, 140, 140)  # saisir le centre
        self.assertEqual(s.pending.points, [(7.0, 7.0), (10.0, 7.0)])

    def test_new_circle_uses_last_segments(self):
        s, _ = self.make(circle_segments=16)
        s.set_circle_segments(24)
        s.on_key(VALIDATE)
        drag(s, 400, 400, 460, 400)
        self.assertEqual(s.pending.segments, 24)

    def test_ghost_circle(self):
        s, _ = new_session()
        s.set_tool(CIRCLE)
        click(s, 100, 100)
        s.on_move(ev(160, 100))
        ov = s.overlay()
        self.assertEqual(ov.ghost_circle, ((5.0, 5.0), 3.0))
        self.assertEqual(ov.cursor_label, "radius 3.00 cm")


if __name__ == "__main__":
    unittest.main()


class CurveEditTests(unittest.TestCase):
    """Mode édition commun à Segment et Main levée (polygone de contrôle)."""

    def segment(self):
        s, scene = new_session(grid_snap=False)
        drag(s, 20, 100, 220, 100)  # (1,5) -> (11,5)
        return s, scene

    def test_segment_shift_drag_subdivides_evenly(self):
        s, scene = self.segment()
        self.assertEqual(s.pending.segments, 1)
        s.on_press(ev(300, 300, shift=True, middle=True))
        s.on_move(ev(372, 300, shift=True, middle=True))  # +6
        s.on_release(ev(372, 300, shift=True, middle=True))
        self.assertEqual(s.pending.segments, 7)
        line, closed = s.pending.polyline()
        self.assertEqual(len(line), 8)
        self.assertFalse(closed)
        for i, p in enumerate(line):
            self.assertAlmostEqual(p[0], 1 + 10 * i / 7)
            self.assertAlmostEqual(p[1], 5)
        self.assertEqual(s.overlay().badges[0][1], "7")

    def test_straight_segment_shows_no_control(self):
        s, _ = self.segment()
        ov = s.overlay()
        self.assertEqual(ov.control_lines, [])
        s.on_move(ev(80, 101))  # survol de la ligne
        self.assertEqual(s.hover.ref[0], "curve")
        self.assertIn("grip", [r for _, r in s.overlay().handles])

    def test_grab_curve_anywhere_bends_through_cursor(self):
        s, scene = self.segment()
        # Saisir la ligne au quart (x = 3.5) et la tirer de 3 unités.
        drag(s, 70, 100, 70, 160)
        p = s.pending
        self.assertTrue(p.bent)
        self.assertEqual(p.points, [(1.0, 5.0), (11.0, 5.0)])  # extrémités fixes
        self.assertEqual(len(p.ctrl), 3)                       # un seul point de contrôle
        hit = s.gesture  # geste terminé
        self.assertIsNone(hit)
        # Le point saisi (t = 0.25) est sous le curseur relâché.
        q = spline.point(p.ctrl, 0, 0.25)
        self.assertAlmostEqual(q[0], 3.5, places=6)
        self.assertAlmostEqual(q[1], 8.0, places=6)
        ov = s.overlay()
        self.assertEqual(len(ov.control_lines), 2)  # départ -> Q -> arrivée en pointillés
        s.set_segments(6)
        s.on_key(VALIDATE)
        d = scene.created[0]
        self.assertEqual(len(d["points"]), 7)
        self.assertEqual(d["segments"], 6)
        self.assertEqual(len(d["control_polygon"]), 3)

    def test_drag_control_point(self):
        s, _ = self.segment()
        drag(s, 120, 100, 120, 160)
        q = s.pending.ctrl[1]
        sq = project(q)
        drag(s, sq[0], sq[1], sq[0] + 40, sq[1])
        self.assertAlmostEqual(s.pending.ctrl[1][0], q[0] + 2)
        self.assertEqual(s.pending.points, [(1.0, 5.0), (11.0, 5.0)])

    def test_even_spacing_on_bent_curve(self):
        s, _ = self.segment()
        drag(s, 120, 100, 120, 180)
        s.set_segments(6)
        line, _ = s.pending.polyline()
        gaps = [geo.dist(line[i], line[i + 1]) for i in range(6)]
        self.assertLess(max(gaps) - min(gaps), 0.02 * max(gaps))

    def test_backspace_straightens_then_removes(self):
        s, _ = self.segment()
        drag(s, 120, 100, 120, 160)
        s.on_key(BACK)
        self.assertFalse(s.pending.bent)
        self.assertEqual(len(s.pending.points), 2)
        s.on_key(BACK)
        self.assertEqual(len(s.pending.points), 1)

    def test_bent_endpoint_keeps_control(self):
        s, _ = self.segment()
        drag(s, 120, 100, 120, 160)
        q = s.pending.ctrl[1]
        drag(s, 220, 100, 240, 100)  # extrémité (11,5) -> (12,5)
        self.assertEqual(s.pending.points[1], (12.0, 5.0))
        self.assertEqual(s.pending.ctrl[1], q)
        self.assertTrue(s.pending.bent)


class FreehandTests(unittest.TestCase):
    def draw_arc(self, s, n=80, radius=200.0, cx=300.0, cy=300.0, wobble=0.0):
        pts = []
        for i in range(n + 1):
            a = math.pi * i / n
            r = radius + (wobble if i % 2 else -wobble)
            pts.append((cx + r * math.cos(a), cy - r * math.sin(a)))
        s.on_move(ev(*pts[0]))
        s.on_press(ev(*pts[0]))
        for p in pts[1:]:
            s.on_move(ev(*p))
        s.on_release(ev(*pts[-1]))
        return pts

    def test_stroke_is_vectorized_clean(self):
        s, scene = new_session()
        s.set_freehand_auto(True)        # v0.28: Auto Path is an option
        s.set_tool(FREEHAND)
        pts = self.draw_arc(s, wobble=1.5)  # tremblement de la main
        p = s.pending
        self.assertIsNotNone(p.ctrl)
        self.assertLessEqual(len(p.ctrl) - 2, 4)  # peu de points de contrôle
        curve = spline.polyline(p.ctrl, 64)
        for q in pts[::5]:
            w = (q[0] / SCALE, q[1] / SCALE)
            self.assertLess(min(geo.dist(w, c) for c in curve), 0.25 + 0.1)
        # Proche de l'arc voulu, malgré le tremblement.
        self.assertLess(max(abs(geo.dist(c, (15.0, 15.0)) - 10.0) for c in curve), 0.25)
        self.assertEqual(p.ctrl[0], (pts[0][0] / SCALE, pts[0][1] / SCALE))
        self.assertIn("vectorized", s.message)
        self.assertEqual(s.overlay().badges[0][1], str(p.segments))

    def test_wavy_stroke_gets_more_controls(self):
        s, _ = new_session()
        s.set_tool(FREEHAND)
        pts = [(100 + 6 * i, 300 + 60 * math.sin(i / 8.0)) for i in range(100)]
        s.on_press(ev(*pts[0]))
        for q in pts[1:]:
            s.on_move(ev(*q))
        s.on_release(ev(*pts[-1]))
        p = s.pending
        self.assertGreaterEqual(len(p.ctrl) - 2, 3)
        curve = spline.polyline(p.ctrl, 64)
        for q in pts[::4]:
            w = (q[0] / SCALE, q[1] / SCALE)
            self.assertLess(min(geo.dist(w, c) for c in curve), 0.3)

    def test_freehand_edit_and_validate(self):
        s, scene = new_session()
        s.set_tool(FREEHAND)
        self.draw_arc(s)
        p = s.pending
        n0 = p.segments
        s.on_press(ev(50, 50, shift=True, middle=True))
        s.on_move(ev(74, 50, shift=True, middle=True))
        s.on_release(ev(74, 50, shift=True, middle=True))
        self.assertEqual(p.segments, n0 + 2)
        q = p.ctrl[1]
        sq = project(q)
        drag(s, sq[0], sq[1], sq[0] + 30, sq[1] + 10)
        self.assertAlmostEqual(p.ctrl[1][0], q[0] + 1.5)
        s.on_key(VALIDATE)
        d = scene.created[0]
        self.assertEqual(d["type"], "freehand")
        self.assertEqual(len(d["points"]), n0 + 3)
        self.assertFalse(d["closed"])

    def test_short_stroke_refused(self):
        s, _ = new_session()
        s.set_tool(FREEHAND)
        drag(s, 100, 100, 104, 100)
        self.assertIsNone(s.pending)
        self.assertIn("too short", s.message)

    def test_stroke_starts_on_existing_point(self):
        s, scene = new_session(grid_snap=False)
        drag(s, 20, 20, 100, 20)
        s.on_key(VALIDATE)
        s.set_tool(FREEHAND)
        s.on_press(ev(104, 24))
        for x in range(104, 300, 6):
            s.on_move(ev(x, 24 + (x - 104) * 0.5))
        s.on_release(ev(300, 122))
        self.assertEqual(s.pending.ctrl[0], (5.0, 1.0))
        self.assertEqual(s.pending.refs["start"], ("c0", 1))

    def test_backspace_redraws(self):
        s, _ = new_session()
        s.set_tool(FREEHAND)
        self.draw_arc(s)
        s.on_key(BACK)
        self.assertIsNone(s.pending)


class EditTests(unittest.TestCase):
    """Un dessin validé reste dynamique : il se recharge tel quel et s'édite."""

    def roundtrip(self, s, scene):
        data = scene.created[-1]
        p, guide = pending_from_data(data)
        again = s.export(p)
        for key in ("type", "points", "closed", "center", "radius", "phase", "segments",
                    "control_polygon", "corners", "bevel"):
            self.assertEqual(again.get(key), data.get(key), key)
        return p

    def test_every_kind_reloads_exactly(self):
        s, scene = new_session()
        s.set_tool(CIRCLE)
        drag(s, 100, 100, 160, 120)
        s.set_segments(20)
        s.on_key(VALIDATE)
        self.roundtrip(s, scene)
        s.set_tool(RECT)
        drag(s, 300, 300, 400, 380)
        s.pending.bevel = 1.0
        s.set_segments(3)
        s.on_key(VALIDATE)
        self.roundtrip(s, scene)
        s.set_tool(SEGMENT)
        drag(s, 50, 400, 250, 400)
        drag(s, 150, 400, 150, 340)        # cintré
        s.on_key(VALIDATE)
        p = self.roundtrip(s, scene)
        self.assertTrue(p.bent)
        s.set_tool(TRACE)
        for x, y in ((500, 100), (600, 100), (600, 200), (500, 100)):
            click(s, x, y)
        s.on_key(VALIDATE)
        self.roundtrip(s, scene)
        s.set_tool(FREEHAND)
        pts = [(100 + 4 * i, 500 + 30 * math.sin(i / 6.0)) for i in range(60)]
        s.on_move(ev(*pts[0])); s.on_press(ev(*pts[0]))
        for q in pts[1:]:
            s.on_move(ev(*q))
        s.on_release(ev(*pts[-1]))
        s.on_key(VALIDATE)
        self.roundtrip(s, scene)

    def test_edit_then_save_rewrites_the_same_drawing(self):
        s, scene = new_session()
        s.set_tool(CIRCLE)
        drag(s, 100, 100, 160, 100)
        s.on_key(VALIDATE)
        s.set_tool(SEGMENT)                       # l'outil courant est remis après l'édition
        self.assertTrue(s.edit("c0", scene.created[0]))
        self.assertEqual(s.tool, CIRCLE)
        self.assertIn("Editing", s.hint())
        s.set_segments(24)
        s.on_key(VALIDATE)
        self.assertEqual(len(scene.created), 1)   # réécrit, pas recréé
        self.assertEqual(scene.created[0]["segments"], 24)
        self.assertEqual(len(scene.created[0]["points"]), 24)
        self.assertIsNone(s.editing)
        self.assertEqual(s.tool, SEGMENT)
        self.assertIn("modified", s.message)

    def test_escape_leaves_drawing_untouched(self):
        s, scene = new_session()
        s.set_guide(True)
        s.set_tool(TRACE)
        for x, y in ((100, 100), (200, 100), (200, 200)):
            click(s, x, y)
        s.on_key(VALIDATE)
        before = dict(scene.created[0])
        s.set_guide(False)
        s.edit("c0", before)
        self.assertTrue(s.guide)                  # le rôle du dessin est repris
        drag(s, 200, 200, 260, 260)               # un point déplacé...
        s.on_key(CANCEL)                          # ...puis Échap
        self.assertEqual(scene.created[0], before)
        self.assertIsNone(s.editing)
        self.assertFalse(s.guide)
        self.assertIn("as it was", s.message)

    def test_edited_drawing_does_not_snap_to_itself(self):
        s, scene = new_session()
        s.set_tool(SEGMENT)
        drag(s, 100, 100, 200, 100)
        s.on_key(VALIDATE)
        drag(s, 300, 300, 400, 300)
        s.on_key(VALIDATE)
        s.edit("c0", scene.created[0])
        ids = {q.comp_id for q in s._snaps()}
        self.assertEqual(ids, {"c1"})

    def test_edit_refused_while_drawing(self):
        s, scene = new_session()
        s.set_tool(SEGMENT)
        drag(s, 100, 100, 200, 100)
        s.on_key(VALIDATE)
        s.set_tool(CIRCLE)
        click(s, 300, 300)
        self.assertFalse(s.edit("c0", scene.created[0]))
        self.assertIn("W to validate", s.message)

    def test_path_is_edited_as_trace_and_stays_a_path(self):
        s, scene = new_session()
        data = {"type": "path", "points": [[0, 0], [5, 0], [5, 5], [0, 5]], "closed": True, "refs": {}}
        scene.created.append(data)
        s.edit("c0", data)
        self.assertEqual(s.pending.kind, TRACE)
        self.assertTrue(s.pending.closed)
        s.on_key(VALIDATE)
        self.assertEqual(scene.created[0]["type"], "path")
        self.assertEqual(scene.created[0]["points"], [[0, 0], [5, 0], [5, 5], [0, 5]])
