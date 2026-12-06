"""v0.28.0 : Freehand sans Auto Path (trait gardé tel quel), Ctrl+clic supprime un
point, Maj + glisser depuis un point continue le tracé."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_core import SCALE, ev, new_session  # noqa: E402
from plasma_dessin.core import geometry as geo, spline  # noqa: E402
from plasma_dessin.core.session import FREEHAND, VALIDATE  # noqa: E402


def stroke(s, pts, **kw):
    s.on_move(ev(*pts[0], **kw))
    s.on_press(ev(*pts[0], **kw))
    for p in pts[1:]:
        s.on_move(ev(*p, **kw))
    s.on_release(ev(*pts[-1], **kw))


def wave(n=120, x0=100.0, length=600.0, amp=60.0):
    return [(x0 + length * i / n, 300.0 + amp * math.sin(4 * math.pi * i / n)) for i in range(n + 1)]


class Manual(unittest.TestCase):
    def test_default_keeps_the_stroke(self):
        s, _ = new_session()
        self.assertFalse(s.settings.freehand_auto)
        s.set_tool(FREEHAND)
        pts = wave()
        stroke(s, pts)
        p = s.pending
        self.assertIsNotNone(p.ctrl)
        self.assertGreater(len(p.ctrl), 20)                 # a point every ~16 px, not 4
        self.assertIn("kept as drawn", s.message)
        line, _ = p.polyline()
        for q in pts[::6]:
            w = (q[0] / SCALE, q[1] / SCALE)
            self.assertLess(min(geo.dist(w, c) for c in spline.polyline(p.ctrl, 16)), 0.25)
        self.assertGreaterEqual(p.segments, len(p.ctrl) - 1 if len(p.ctrl) - 1 <= s.settings.curve_max
                                else s.settings.curve_max)

    def test_auto_path_has_few_points(self):
        s, _ = new_session()
        s.set_freehand_auto(True)
        s.set_tool(FREEHAND)
        stroke(s, wave())
        self.assertLessEqual(len(s.pending.ctrl), 12)
        self.assertIn("vectorized", s.message)


class Modifiers(unittest.TestCase):
    def setUp(self):
        self.s, self.scene = new_session()
        self.s.set_tool(FREEHAND)
        stroke(self.s, wave())
        self.p = self.s.pending

    def screen(self, q):
        return (q[0] * SCALE, q[1] * SCALE)

    def test_ctrl_click_removes_a_point(self):
        s, p = self.s, self.p
        n = len(p.ctrl)
        q = p.ctrl[5]
        x, y = self.screen(q)
        s.on_move(ev(x, y, ctrl=True)); s.on_press(ev(x, y, ctrl=True)); s.on_release(ev(x, y, ctrl=True))
        self.assertEqual(len(p.ctrl), n - 1)
        self.assertNotIn(q, p.ctrl)
        self.assertIsNotNone(s.pending)
        # an end too: the next point becomes the end
        end = p.ctrl[-1]
        x, y = self.screen(end)
        s.on_move(ev(x, y, ctrl=True)); s.on_press(ev(x, y, ctrl=True)); s.on_release(ev(x, y, ctrl=True))
        self.assertEqual(len(p.ctrl), n - 2)
        self.assertNotEqual(p.ctrl[-1], end)

    def test_shift_continues_from_the_end(self):
        s, p = self.s, self.p
        before = list(p.ctrl)
        x, y = self.screen(p.ctrl[-1])
        more = [(x + 8.0 * i, y + 4.0 * i) for i in range(0, 30)]
        stroke(s, more, shift=True)
        self.assertEqual(p.ctrl[:len(before) - 1], before[:-1])     # the drawn part is kept
        self.assertGreater(len(p.ctrl), len(before))
        self.assertLess(geo.dist(p.ctrl[-1], (more[-1][0] / SCALE, more[-1][1] / SCALE)), 0.05)
        self.assertIn("continued", s.message)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(len(self.scene.created), 1)

    def test_shift_from_a_middle_point_redraws_the_rest(self):
        s, p = self.s, self.p
        k = len(p.ctrl) // 2
        x, y = self.screen(p.ctrl[k])
        more = [(x + 6.0 * i, y - 5.0 * i) for i in range(0, 25)]
        before = list(p.ctrl)
        stroke(s, more, shift=True)
        self.assertEqual(p.ctrl[:k], before[:k])
        self.assertLess(p.ctrl[-1][1], before[k][1])           # goes up now, the old tail is gone

    def test_shift_from_the_start_turns_the_stroke(self):
        s, p = self.s, self.p
        first, last = p.ctrl[0], p.ctrl[-1]
        x, y = self.screen(first)
        more = [(x - 6.0 * i, y) for i in range(0, 25)]
        stroke(s, more, shift=True)
        self.assertEqual(p.ctrl[0], last)                       # the old end is now the start
        self.assertLess(p.ctrl[-1][0], first[0])

    def test_too_short_shift_keeps_the_stroke(self):
        s, p = self.s, self.p
        before = list(p.ctrl)
        x, y = self.screen(p.ctrl[-1])
        stroke(s, [(x, y), (x + 1, y)], shift=True)
        self.assertEqual(p.ctrl, before)
        self.assertIsNotNone(s.pending)


if __name__ == "__main__":
    unittest.main()
