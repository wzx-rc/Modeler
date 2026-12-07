"""v0.40.6 (Romain, 7 déc 2026 10 h 58, sphere): on the scan one sky-blue
arrow sets a force point's own offset; a global Offset (0.3 by default); a
press on a saved drawing's point grabs it at once."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import CURVE, VALIDATE  # noqa: E402
from tests.test_core import SCALE  # noqa: E402
from tests.test_v0403_edit_mode import click, drag, ev, pen, proj3, session  # noqa: E402,F401


class Flat:
    size = 50.0


class ScanOffsetArrow(unittest.TestCase):
    def scan_session(self):
        s, scene = session()
        lf = surface.Lifter(Flat(), offset=0.0, name="scan", frame=surface.Frame("+Y"))
        lf.drape_step = lambda: 0.5
        scene.lifter = lf
        s.access.lifter = lf
        for x, y in ((40, 40), (240, 40), (240, 200)):
            lf.remember((x / SCALE, y / SCALE), (x / SCALE, 0.0, y / SCALE), (0.0, 1.0, 0.0))
        return s, lf

    def test_one_arrow_on_the_scan(self):
        s, lf = self.scan_session()
        s.draw_with(CURVE)
        s.set_curve_mode("pen")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            s.on_press(ev(s, x, y))
            s.on_release(ev(s, x, y))
        click(s, 240, 40)
        self.assertEqual(s.point_sel, 1)
        gz = s._gizmo_axes(ev(s, 0, 0).project, proj3)
        self.assertEqual([a for a, _, _ in gz[1]], [2])
        ov = s._overlay()
        self.assertTrue(ov.gizmo["offset"])
        self.assertEqual(ov.gizmo["axes"], [])
        s.set_point_height(1, 0.5)
        s._sync_rise()
        self.assertAlmostEqual(lf.to3d(s.pending.points[1])[1], 0.5, places=6)
        self.assertAlmostEqual(lf.to3d(s.pending.points[0])[1], 0.0, places=6)


class DirectEdit(unittest.TestCase):
    def test_press_on_a_saved_point_grabs_it(self):
        s, scene = session()

        def pick_lines():
            return [("c%d" % i, [(q[0], 0.0, q[1]) for q in d["points"]],
                     [(q[0], 0.0, q[1]) for q in d["curve"]["points"]]) for i, d in enumerate(scene.created)]
        scene.pick_lines = pick_lines
        pen(s, ((40, 40), (240, 40), (240, 200)))
        s.on_key(VALIDATE)
        s.on_key(VALIDATE)
        self.assertIsNone(s.editing)
        drag(s, 240, 40, 300, 60)
        self.assertEqual(s.editing, "c0")
        self.assertAlmostEqual(s.pending.points[1][0], 300 / SCALE, places=6)


if __name__ == "__main__":
    unittest.main()


class V0407(unittest.TestCase):
    def test_middle_button_grabs_the_arrow(self):
        t = ScanOffsetArrow()
        s, lf = t.scan_session()
        s.draw_with(CURVE)
        s.set_curve_mode("pen")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            s.on_press(ev(s, x, y))
            s.on_release(ev(s, x, y))
        click(s, 240, 40)
        s._overlay()
        s.on_press(ev(s, 240, 40 - 30, middle=True))
        self.assertEqual(s.gesture["mode"], "axis")

    def test_closing_span_straight(self):
        s, _ = session()
        pen(s, ((40, 40), (240, 40), (240, 200)), close=True)
        self.assertIn(0, s.pending.straight)
