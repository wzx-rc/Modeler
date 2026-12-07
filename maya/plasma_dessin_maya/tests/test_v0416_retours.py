"""v0.41.6 (Romain, 7 déc 2026 15 h 33, après la 0.2.5 : « Ça fonctionne ! »):
WZX Retopo hides the sky-blue offset arrow, draws the Pen handles violet, shows
the segmentation points only while Segments change, and its Offset slider moves
the selection live."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core.session import CURVE  # noqa: E402
from tests.test_v0403_edit_mode import click, ev, proj3  # noqa: E402
from tests.test_v0406_offset_direct import ScanOffsetArrow  # noqa: E402


def wzx():
    s, lf = ScanOffsetArrow().scan_session()
    s.settings.offset_arrow = False
    s.settings.seg_dots_on_change = True
    s.draw_with(CURVE)
    s.set_curve_mode("pen")
    for x, y in ((40, 40), (240, 40), (240, 200)):
        s.on_press(ev(s, x, y))
        s.on_release(ev(s, x, y))
    return s, lf


class NoOffsetArrow(unittest.TestCase):
    def test_hidden(self):
        s, lf = wzx()
        click(s, 240, 40)
        self.assertEqual(s.point_sel, 1)
        self.assertIsNone(s._gizmo_axes(ev(s, 0, 0).project, proj3))
        self.assertIsNone(s._overlay().gizmo)

    def test_plasma_keeps_it(self):
        s, lf = wzx()
        s.settings.offset_arrow = True
        click(s, 240, 40)
        self.assertIsNotNone(s._overlay().gizmo)


class SegmentationPoints(unittest.TestCase):
    def test_only_while_segments_change(self):
        s, lf = wzx()
        s._seg_flash = 0.0
        ov = s._overlay()
        self.assertFalse(ov.seg_dots)
        self.assertFalse(ov.seg_marks)
        self.assertFalse([h for h in ov.handles if h[1] == "mobile"])
        s.set_draw_segments(9)
        ov = s._overlay()
        self.assertTrue(ov.seg_dots and ov.seg_marks)
        s._seg_flash = time.time() - 2 * s.SEG_FLASH
        self.assertFalse(s._overlay().seg_marks)

    def test_plasma_unchanged(self):
        s, lf = wzx()
        s.settings.seg_dots_on_change = False
        ov = s._overlay()
        self.assertTrue(ov.seg_dots)
        self.assertFalse(ov.seg_marks)


class LiveOffset(unittest.TestCase):
    def test_selected_point(self):
        s, lf = wzx()
        click(s, 240, 40)
        self.assertEqual(s.offset_target(), ("point", 1))
        self.assertTrue(s.set_selection_offset(0.8))
        self.assertAlmostEqual(s.selection_offset(), 0.8)
        self.assertAlmostEqual(lf.to3d(s.pending.points[1])[1], 0.8, places=6)
        self.assertAlmostEqual(lf.to3d(s.pending.points[0])[1], 0.0, places=6)

    def test_whole_drawing(self):
        s, lf = wzx()
        s.point_sel = None
        self.assertEqual(s.offset_target(), ("drawing",))
        s.set_selection_offset(0.5)
        for q in s.pending.points:
            self.assertAlmostEqual(lf.to3d(q)[1], 0.5, places=6)
        self.assertAlmostEqual(s.selection_offset(), 0.5)

    def test_nothing_selected(self):
        s, lf = ScanOffsetArrow().scan_session()
        self.assertIsNone(s.offset_target())
        self.assertFalse(s.set_selection_offset(0.5))


if __name__ == "__main__":
    unittest.main()
