"""v0.40.0 (Romain, 7 déc 2026 8 h 48): WZX Retopo, a simple palette. Its one
setting, Segments (6 by default), is taken by the next Pen / Circle /
Rectangle and changes the active line."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core.session import CIRCLE, CURVE, RECT, VALIDATE  # noqa: E402
from tests.test_core import click, drag, new_session  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class DrawSegments(unittest.TestCase):
    def test_set_before_the_pen(self):
        s, _ = new_session(grid_snap=False)
        s.set_draw_segments(36)
        s.set_tool(CURVE)
        s.set_curve_mode("pen")
        click(s, 40, 40)
        self.assertEqual(s.pending.segments, 36)
        self.assertEqual(s.draw_segments(), 36)

    def test_set_before_the_circle_and_the_rectangle(self):
        s, _ = new_session(grid_snap=False)
        s.set_draw_segments(6)
        s.set_tool(CIRCLE)
        drag(s, 100, 100, 160, 100)
        self.assertEqual(s.pending.segments, 6)
        self.assertEqual(len(s.pending.polyline()[0]), 6)
        s.on_key(VALIDATE)
        s.set_tool(RECT)
        click(s, 40, 40)
        self.assertEqual(s.pending.segments, 6)

    def test_changes_the_active_line(self):
        s, _ = new_session(grid_snap=False)
        s.set_draw_segments(6)
        s.set_tool(CURVE)
        s.set_curve_mode("pen")
        for x, y in ((40, 40), (140, 90), (240, 40)):
            click(s, x, y)
        s.set_draw_segments(12)
        self.assertEqual(s.pending.segments, 12)
        # stays for the next line
        self.assertEqual(s.settings.arc_segments, 12)

    def test_kept_in_range(self):
        s, _ = new_session(grid_snap=False)
        s.set_draw_segments(1)
        self.assertEqual(s.settings.circle_segments, s.settings.circle_min)
        s.set_draw_segments(500)
        self.assertEqual(s.settings.arc_segments, s.settings.curve_max)
        self.assertEqual(s.settings.rect_segments, 24)


class Install(unittest.TestCase):
    def test_green_shelf_icon_and_button(self):
        for suffix in ("", "_150", "_200", "_256"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "plasma_dessin", "icons", "wzx_retopo%s.png" % suffix)))
        src = open(os.path.join(ROOT, "INSTALLER_glisser_dans_maya.py"), encoding="utf-8").read()
        self.assertIn("plasma_dessin.retopo()", src)
        self.assertIn("wzx_retopo.png", src)
        # the green button is added right after the PLASMA one
        self.assertLess(src.index('label="PLASMA"'), src.index('label="WZX Retopo"'))

    def test_title_has_the_version(self):
        import plasma_dessin
        self.assertTrue(plasma_dessin.RETOPO_VERSION)
        src = open(os.path.join(ROOT, "plasma_dessin", "maya_tool", "retopo_ui.py"), encoding="utf-8").read()
        self.assertIn('TITLE = "WZX_Retopo_%s" % VERSION', src)


if __name__ == "__main__":
    unittest.main()
