"""v0.37.0 (Romain, 6 déc 2026 21 h 32) : Auto Path sur Draw Curve (« comme il
réagissait avant »), sélection au clic et édition des dessins."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_core import SCALE, ev, new_session  # noqa: E402
from test_v0280_freehand import stroke, wave  # noqa: E402
from plasma_dessin.core.session import CURVE, VALIDATE  # noqa: E402


def _seg(p, a, b):
    ux, uy = b[0] - a[0], b[1] - a[1]
    L2 = ux * ux + uy * uy
    t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) / L2))
    return math.hypot(p[0] - a[0] - t * ux, p[1] - a[1] - t * uy)


class CurveAutoPath(unittest.TestCase):
    def test_stroke_becomes_a_draw_curve_with_few_points(self):
        s, scene = new_session()
        s.set_tool(CURVE)
        s.set_curve_auto(True)
        pts = wave()
        stroke(s, pts)
        p = s.pending
        self.assertEqual(p.kind, CURVE)
        self.assertTrue(4 <= len(p.points) <= 16, len(p.points))
        line, _ = p.polyline()
        # the curve follows the stroke (world units = pixels / SCALE)
        for q in pts[::10]:
            w = (q[0] / SCALE, q[1] / SCALE)
            # v0.39.2: distance to the line (its edges), the vertices follow the span lengths
            d = min(_seg(w, line[i], line[i + 1]) for i in range(len(line) - 1))
            self.assertLess(d * SCALE, 12.0)            # within a few pixels of the stroke
        self.assertIn("Auto Path", s.message)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(scene.created[-1]["type"], CURVE)

    def test_click_still_places_a_point(self):
        s, _ = new_session()
        s.set_tool(CURVE)
        s.set_curve_auto(True)
        stroke(s, [(100.0, 100.0)])
        self.assertEqual(s.pending.kind, CURVE)
        self.assertEqual(len(s.pending.points), 1)
        s.on_move(ev(300.0, 100.0)); s.on_press(ev(300.0, 100.0)); s.on_release(ev(300.0, 100.0))
        self.assertEqual(len(s.pending.points), 2)


if __name__ == "__main__":
    unittest.main()


from test_core import click  # noqa: E402
from plasma_dessin.core.session import TRACE, TUBE_PATH  # noqa: E402


def with_edit(s, scene):
    s.begin_edit = lambda cid: s.edit(cid, scene.created[int(cid[1:])])


class AutoEdit(unittest.TestCase):
    """« Aussi auto edit mode après creation » ; un clic à côté enregistre et
    commence le dessin suivant."""

    def test_w_validates_and_is_ready_for_the_next(self):
        """v0.39.2 (Romain, 7 déc 6 h 03: « W, Q, Enter pour toutes les curves :
        les valide et en sort, prêt pour une nouvelle »): no edit after W."""
        s, scene = new_session()
        with_edit(s, scene)
        s.set_tool(TRACE)
        for x, y in ((100, 100), (300, 100), (300, 300)):
            click(s, x, y)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(len(scene.created), 1)
        self.assertIsNone(s.editing)
        self.assertIsNone(s.pending)
        self.assertIn("ready for the next one", s.message)
        click(s, 700, 600)
        self.assertEqual(len(s.pending.points), 1)
        self.assertEqual(s.pending.points[0], (700 / SCALE, 600 / SCALE))

    def test_unchanged_click_away_writes_nothing(self):
        s, scene = new_session()
        with_edit(s, scene)
        updates = []
        scene.update = lambda cid, data: updates.append(cid)
        s.set_tool(TRACE)
        for x, y in ((100, 100), (300, 100)):
            click(s, x, y)
        s.on_key(VALIDATE)
        click(s, 700, 600)
        self.assertEqual(updates, [])
        self.assertIsNone(s.editing)

    def test_off(self):
        s, scene = new_session()
        with_edit(s, scene)
        s.settings.auto_edit = False
        s.set_tool(TRACE)
        for x, y in ((100, 100), (300, 100)):
            click(s, x, y)
        s.on_key(VALIDATE)
        self.assertIsNone(s.editing)
        self.assertIsNone(s.pending)


class PickToEdit(unittest.TestCase):
    """« Les draw doivent être selectionnable en click dessus »."""

    def test_click_on_a_saved_tube_edits_it_and_a_click_away_leaves(self):
        from test_v0320_tube import ev as tev, session as tube_session
        s = tube_session()
        scene = s.scene
        with_edit(s, scene)
        s.on_move(tev(5.0, 0.0)); s.on_press(tev(5.0, 0.0)); s.on_release(tev(5.0, 0.0))
        self.assertEqual(len(scene.created), 1, s.message)
        self.assertIsNotNone(s.tube_edit)                 # auto edit
        s.on_press(tev(30.0, 30.0)); s.on_release(tev(30.0, 30.0))
        self.assertIsNone(s.tube_edit)
        line = [tuple(q) for q in scene.created[0]["curve3d"]]
        scene.pick_lines = lambda: [("c0", line, [line[0], line[-1]])]
        self.assertEqual(s.tool, TUBE_PATH)
        s.on_move(tev(5.0, 0.1)); s.on_press(tev(5.0, 0.1)); s.on_release(tev(5.0, 0.1))
        self.assertIsNotNone(s.tube_edit)
        self.assertEqual(len(scene.created), 1)           # edited, not traced again

    def test_click_on_a_line_point_still_snaps(self):
        s, scene = new_session()
        with_edit(s, scene)
        s.settings.auto_edit = False
        s.set_tool(TRACE)
        for x, y in ((100, 100), (300, 100)):
            click(s, x, y)
        s.on_key(VALIDATE)
        line = [(q[0], q[1], 0.0) for q in scene.created[0]["points"]]

        def p3(q):
            return (q[0] * SCALE, q[1] * SCALE)
        scene.pick_lines = lambda: [("c0", line, line)]
        from plasma_dessin.core.session import Pointer

        def pev(x, y):
            return Pointer((x, y), (x / SCALE, y / SCALE), p3, project3=p3)
        # on its middle: edit
        s.on_move(pev(200, 102)); s.on_press(pev(200, 102)); s.on_release(pev(200, 102))
        self.assertEqual(s.editing, "c0")
        s.on_key(VALIDATE)
        # on its end point: a new line from there
        s.on_move(pev(300, 100)); s.on_press(pev(300, 100)); s.on_release(pev(300, 100))
        self.assertIsNone(s.editing)
        self.assertIsNotNone(s.pending)
