"""v0.29.0 : Ctrl+Z pendant le dessin (pas à pas), bouton du milieu : déplacer un point
(dessin en cours ou validé, enregistré au relâché), rayon du Bevel au glissé."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_core import SCALE, click, ev, new_session  # noqa: E402
from plasma_dessin.core.session import BEVEL, CURVE, FREEHAND, TRACE, UNDO, VALIDATE, pending_from_data  # noqa: E402


def mdrag(s, x0, y0, x1, y1, steps=5):
    s.on_move(ev(x0, y0, middle=True))
    s.on_press(ev(x0, y0, middle=True))
    for k in range(1, steps + 1):
        s.on_move(ev(x0 + (x1 - x0) * k / steps, y0 + (y1 - y0) * k / steps, middle=True))
    s.on_release(ev(x1, y1, middle=True))


class Undo(unittest.TestCase):
    def test_ctrl_z_removes_points_one_by_one(self):
        s, scene = new_session()
        s.set_tool(TRACE)
        for x, y in ((100, 100), (200, 100), (200, 200)):
            click(s, x, y)
        self.assertEqual(len(s.pending.points), 3)
        self.assertTrue(s.on_key(UNDO))
        self.assertEqual(len(s.pending.points), 2)
        self.assertTrue(s.on_key(UNDO))
        self.assertEqual(len(s.pending.points), 1)
        self.assertTrue(s.on_key(UNDO))
        self.assertIsNone(s.pending)
        self.assertFalse(s.on_key(UNDO))            # nothing drawn: Maya's own undo
        self.assertEqual(scene.created, [])

    def test_ctrl_z_undoes_a_moved_point_and_a_curve_drag(self):
        s, _ = new_session()
        s.settings.grid_snap = False
        s.set_tool(CURVE)
        click(s, 100, 300)
        click(s, 200, 200)
        s.on_move(ev(200, 200)); s.on_press(ev(200, 200))
        for k in range(1, 6):
            s.on_move(ev(200 + 10 * k, 200))
        s.on_release(ev(250, 200))
        self.assertEqual(s.pending.points[1], (250 / SCALE, 200 / SCALE))
        s.on_key(UNDO)
        self.assertEqual(s.pending.points[1], (200 / SCALE, 200 / SCALE))

    def test_stack_cleared_after_validation(self):
        s, scene = new_session()
        s.set_tool(TRACE)
        click(s, 100, 100); click(s, 200, 100)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(s.pose_undo, [])
        self.assertFalse(s.on_key(UNDO))
        self.assertEqual(len(scene.created), 1)

    def test_freehand_continuation_undone(self):
        s, _ = new_session()
        s.set_tool(FREEHAND)
        pts = [(100 + 5 * i, 300 + (i % 7)) for i in range(60)]
        s.on_move(ev(*pts[0])); s.on_press(ev(*pts[0]))
        for q in pts[1:]:
            s.on_move(ev(*q))
        s.on_release(ev(*pts[-1]))
        n = len(s.pending.ctrl)
        end = s.pending.ctrl[-1]
        x, y = end[0] * SCALE, end[1] * SCALE
        more = [(x + 6 * i, y - 4 * i) for i in range(25)]
        s.on_move(ev(*more[0], shift=True)); s.on_press(ev(*more[0], shift=True))
        for q in more[1:]:
            s.on_move(ev(*q, shift=True))
        s.on_release(ev(*more[-1], shift=True))
        self.assertGreater(len(s.pending.ctrl), n)
        s.on_key(UNDO)
        self.assertEqual(len(s.pending.ctrl), n)


class Middle(unittest.TestCase):
    def test_middle_moves_a_point_of_the_drawing_in_progress(self):
        s, _ = new_session()
        s.settings.grid_snap = False
        s.set_tool(TRACE)
        for x, y in ((100, 100), (200, 100), (200, 200)):
            click(s, x, y)
        mdrag(s, 200, 100, 260, 80)
        self.assertEqual(s.pending.points[1], (260 / SCALE, 80 / SCALE))
        self.assertEqual(len(s.pending.points), 3)

    def test_middle_sets_the_bevel_radius(self):
        s, _ = new_session()
        s.settings.grid_snap = False
        s.set_tool(BEVEL)
        s.set_scan_fit(False)
        for x, y in ((100, 300), (300, 300), (300, 100)):
            click(s, x, y)
        p = s.pending
        r0 = p.bevel_radius()
        mdrag(s, 600, 500, 660, 500)                 # far from the points: radius
        self.assertAlmostEqual(p.bevel_radius(), r0 + 60 / SCALE, places=6)
        mdrag(s, 600, 500, 400, 500)
        self.assertEqual(p.bevel_radius(), 0.0)      # clamped at sharp

    def test_middle_on_a_validated_line_moves_and_saves(self):
        s, scene = new_session()
        s.settings.grid_snap = False

        def begin(cid):
            return s.edit(cid, scene.created[int(cid[1:])])
        s.begin_edit = begin
        s.settings.auto_edit = False   # v0.37.0: these test the edit itself
        s.set_tool(TRACE)
        for x, y in ((100, 100), (200, 100), (200, 200)):
            click(s, x, y)
        self.assertTrue(s.on_key(VALIDATE))
        s.set_tool(CURVE)                            # any tool
        mdrag(s, 200, 100, 240, 60)
        self.assertIsNone(s.pending)
        self.assertEqual(s.tool, CURVE)              # the tool is given back
        self.assertEqual(len(scene.created), 1)
        self.assertEqual(scene.created[0]["points"][1], [240 / SCALE, 60 / SCALE])
        self.assertIn("Point moved", s.message)

    def test_middle_click_without_drag_changes_nothing(self):
        s, scene = new_session()

        def begin(cid):
            return s.edit(cid, scene.created[int(cid[1:])])
        s.begin_edit = begin
        s.settings.auto_edit = False   # v0.37.0: these test the edit itself
        s.set_tool(TRACE)
        click(s, 100, 100); click(s, 200, 100)
        s.on_key(VALIDATE)
        before = [list(q) for q in scene.created[0]["points"]]
        mdrag(s, 200, 100, 201, 100, steps=1)
        self.assertIsNone(s.pending)
        self.assertEqual(scene.created[0]["points"], before)


if __name__ == "__main__":
    unittest.main()
