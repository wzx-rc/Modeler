"""v0.40.3 (Romain, 7 déc 2026 9 h 43): WZX Retopo, a drawing done (shape
closed, circle, rectangle, W, its tool clicked again) goes into edit mode, no
tool lit; a tool must be clicked to draw a new one. On the ground, the points
can be moved on every axis (up too)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import hauteurs  # noqa: E402
from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import (  # noqa: E402
    CIRCLE, CURVE, RECT, VALIDATE, Pointer, Session, Settings, pending_from_data)
from tests.test_core import SCALE, FakeScene  # noqa: E402


class GroundScene(FakeScene):
    def __init__(self):
        super().__init__()
        self.lifter = surface.Lifter()


def proj3(q):
    # oblique view: up (+Y) goes up the screen
    return (q[0] * SCALE, (q[2] - q[1]) * SCALE)


def session(**kw):
    scene = GroundScene()
    s = Session(scene, Settings(grid_snap=False, point_snap=False, edit_after_draw=True, **kw))

    def begin(cid):
        return s.edit(cid, scene.created[int(cid[1:])])
    s.begin_edit = begin
    return s, scene


def ev(s, x, y, **kw):
    lf = s.scene.lifter

    def project(p):
        return proj3(lf.to3d(p))
    o = (x / SCALE, 10.0, y / SCALE + 10.0)
    return Pointer((x, y), (x / SCALE, y / SCALE), project, project3=proj3,
                   ray=(o, (0.0, -1.0, -1.0)), **kw)


def click(s, x, y, **kw):
    s.on_move(ev(s, x, y, **kw))
    s.on_press(ev(s, x, y, **kw))
    s.on_release(ev(s, x, y, **kw))


def drag(s, x0, y0, x1, y1, steps=5):
    s.on_move(ev(s, x0, y0))
    s.on_press(ev(s, x0, y0))
    for i in range(1, steps + 1):
        s.on_move(ev(s, x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps))
    s.on_release(ev(s, x1, y1))


def pen(s, pts, close=False):
    s.draw_with(CURVE)
    s.set_curve_mode("pen")
    for x, y in pts:
        click(s, x, y)
    if close:
        click(s, *pts[0])


class EditMode(unittest.TestCase):
    def test_closed_pen_goes_to_edit(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40), (240, 200)), close=True)
        self.assertEqual(len(scene.created), 1)
        self.assertEqual(s.editing, "c0")
        self.assertFalse(s.drawing)

    def test_circle_and_rectangle_done_at_once(self):
        s, scene = session()
        s.draw_with(CIRCLE)
        drag(s, 100, 100, 160, 100)
        self.assertEqual(len(scene.created), 1)
        self.assertFalse(s.drawing)
        s.draw_with(RECT)
        self.assertIsNone(s.editing)
        self.assertTrue(s.drawing)
        click(s, 300, 300)
        click(s, 400, 380)
        self.assertEqual(len(scene.created), 2)
        self.assertEqual(s.editing, "c1")

    def test_w_goes_to_edit_and_a_click_draws_nothing(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40)))
        s.on_key(VALIDATE)
        self.assertEqual(s.editing, "c0")
        s.on_key(VALIDATE)                       # the edit applied: still edit mode
        self.assertIsNone(s.editing)
        self.assertFalse(s.drawing)
        click(s, 500, 500)
        self.assertIsNone(s.pending)
        self.assertEqual(len(scene.created), 1)

    def test_open_pen_in_edit_is_not_continued(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40), (240, 200)))
        s.on_key(VALIDATE)
        self.assertEqual(s.editing, "c0")
        s.on_move(ev(s, 255, 212))
        self.assertEqual(s._overlay().ghost_lines, [])
        click(s, 255, 212)                         # near the end, not on a point
        self.assertEqual(len(s.pending.points), 3)
        self.assertEqual(s.editing, "c0")

    def test_lit_tool_clicked_again(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40), (240, 200)))
        s.draw_off()
        self.assertEqual(len(scene.created), 1)
        self.assertEqual(s.editing, "c0")
        self.assertFalse(s.drawing)
        s.draw_with(CURVE)                         # a new one: the edit is saved, no edit left
        self.assertIsNone(s.editing)
        self.assertIsNone(s.pending)
        self.assertTrue(s.drawing)

    def test_plasma_palette_unchanged(self):
        s, scene = session()
        s.settings.edit_after_draw = False
        s.set_tool(CIRCLE)
        drag(s, 100, 100, 160, 100)
        self.assertEqual(len(scene.created), 0)
        self.assertIsNotNone(s.pending)


class PenRoundSmoothPoint(unittest.TestCase):
    def test_bezier_point_reset_then_rounded(self):
        s, _ = session()
        s.draw_with(CURVE)
        s.set_curve_mode("pen")
        click(s, 40, 40)
        drag(s, 240, 40, 300, 40)                 # a smooth point (its handles)
        click(s, 240, 200)
        self.assertIn(1, s.pending.tangents)
        self.assertGreater(abs(s.pending.tangents[1][0]), 0)
        s.on_move(ev(s, 240, 40, shift=True))
        s.on_press(ev(s, 240, 40, shift=True))
        for k in range(1, 5):
            s.on_move(ev(s, 240 - 10 * k, 40 + 10 * k, shift=True))
        s.on_release(ev(s, 200, 80, shift=True))
        self.assertEqual(s.pending.tangents[1], (0.0, 0.0))
        self.assertGreater(s.pending.fillets.get(1, 0.0), 0.0)


class DotsOfRaisedLines(unittest.TestCase):
    def test_dots_on_the_raised_line(self):
        from plasma_dessin.maya_tool import dessin_vue
        import json
        data = {"type": "curve", "points": [[0, 0], [1, 0]], "closed": False, "heights": {"1": 2.0},
                "draw3d": [[0, 0, 0], [1, 2, 0]]}
        prep = dessin_vue._prepare(json.dumps(data))
        dots = prep[0] if isinstance(prep, tuple) else prep["dots"]
        self.assertEqual([list(q) for q in dots][1], [1, 2, 0])


class GroundHeights(unittest.TestCase):
    def test_up_arrow_raises_the_point(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40), (240, 200)))
        click(s, 240, 40)
        self.assertEqual(s.point_sel, 1)
        gz = s._gizmo_axes(ev(s, 0, 0).project, proj3)
        self.assertEqual(sorted(a for a, _, _ in gz[1]), [0, 1, 2])
        drag(s, 240, 40 - 40, 240, 40 - 80, steps=4)      # on the up arrow, 40 px up
        self.assertAlmostEqual(s.pending.heights[1], 40 / SCALE, places=6)
        q = s.scene.lifter.to3d(s.pending.points[1])
        self.assertAlmostEqual(q[1], 40 / SCALE, places=6)
        self.assertAlmostEqual(s.scene.lifter.to3d(s.pending.points[0])[1], 0.0, places=9)
        data = s.export(s.pending)
        self.assertEqual(list(data["heights"]), ["1"])
        self.assertAlmostEqual(data["heights"]["1"], 40 / SCALE, places=6)
        p, _ = pending_from_data(data)
        self.assertAlmostEqual(p.heights[1], 40 / SCALE, places=6)
        self.assertTrue(s._overlay().gizmo["up"])

    def test_raised_point_dragged_stays_at_its_height(self):
        s, _ = session()
        pen(s, ((40, 40), (240, 40), (240, 200)))
        click(s, 240, 40)
        drag(s, 240, 0, 240, -40, steps=4)
        h = s.pending.heights[1]
        drag(s, 240, 40 - 40, 280, 40 - 40, steps=4)       # the point itself on screen, moved 40 px right
        self.assertAlmostEqual(s.pending.heights[1], h, places=9)
        self.assertAlmostEqual(s.pending.points[1][0], 280 / SCALE, places=6)

    def test_circle_rises_whole(self):
        r = hauteurs.rise_for("circle", [(0, 0), (1, 0), (1, 1), (0, 1)], [(0.5, 0.5), (1, 0.5)], {0: 2.0, 1: 2.0},
                              True)
        self.assertAlmostEqual(r((0.5, 0.5)), 2.0)
        self.assertAlmostEqual(r((1, 0.3)), 2.0)
        self.assertLess(r((20, 20)), 0.1)

    def test_line_heights_between_points(self):
        hs = hauteurs.line_heights([(0, 0), (1, 0), (2, 0), (3, 0), (4, 0)], [(0, 0), (4, 0)], {1: 4.0}, False)
        self.assertEqual([round(h, 6) for h in hs], [0, 1, 2, 3, 4])

    def test_no_up_arrow_on_a_scan(self):
        s, _ = session()
        s.scene.lifter.scan = object()
        self.assertFalse(s.heights_on())


if __name__ == "__main__":
    unittest.main()
