"""v0.41.7 (Romain, 7 déc 2026 15 h 42): Shift + click on the Pen line adds a
point (a + and its place shown before the click); the radius point of a
rounded point sits on its arc, Shift + drag on it sets its segments; a span
between two Linear points is the straight line (it only rises where the scan
would hide it)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import CURVE, Pending  # noqa: E402
from plasma_dessin.core.surface import Frame  # noqa: E402
from tests.test_core import SCALE  # noqa: E402
from tests.test_v0403_edit_mode import ev, session  # noqa: E402


def pen3(s, pts=((40, 40), (240, 40), (240, 200))):
    s.draw_with(CURVE)
    s.set_curve_mode("pen")
    for x, y in pts:
        s.on_move(ev(s, x, y))
        s.on_press(ev(s, x, y))
        s.on_release(ev(s, x, y))


def shift_click(s, x, y):
    s.on_move(ev(s, x, y, shift=True))
    s.on_press(ev(s, x, y, shift=True))
    s.on_release(ev(s, x, y, shift=True))


class ShiftClickAdds(unittest.TestCase):
    def test_preview_then_point(self):
        s, _ = session()
        pen3(s)
        s.on_move(ev(s, 140, 41, shift=True))
        ov = s._overlay()
        self.assertEqual(ov.cursor_label, "+")
        ins = [q for q, r in ov.handles if r == "insert"]
        self.assertEqual(len(ins), 1)
        self.assertAlmostEqual(ins[0][1], 40 / SCALE, places=6)
        shift_click(s, 140, 41)
        p = s.pending
        self.assertEqual(len(p.points), 4)
        self.assertAlmostEqual(p.points[1][0], 140 / SCALE, places=6)
        self.assertEqual(p.tangents[1], (0.0, 0.0))        # on a straight span: Linear
        # the line keeps its place: still straight from 0 to 2
        for q in p.polyline()[0]:
            if q[0] <= 240 / SCALE - 1e-9:
                self.assertAlmostEqual(q[1], 40 / SCALE, places=6)

    def test_on_a_point_it_rounds(self):
        s, _ = session()
        pen3(s)
        s.on_move(ev(s, 240, 40, shift=True))
        self.assertIsNone(s._insert_hover)

    def test_away_from_the_line_nothing(self):
        s, _ = session()
        pen3(s)
        s.on_move(ev(s, 140, 120, shift=True))
        self.assertIsNone(s._insert_hover)

    def test_curved_span_keeps_its_shape(self):
        p = Pending(CURVE, [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)], segments=6, mode="pen")
        p.tangents = {0: (0.0, 0.0), 1: (3.0, 3.0), 2: (0.0, 0.0)}
        before = p.polyline()[0]
        q = before[3]
        p.curve_insert(1, q, (0.5, 0.0))
        self.assertEqual(len(p.points), 4)
        self.assertEqual(p.tangents[2], (3.0, 3.0))       # the old point 1 kept its handle
        self.assertEqual(p.tangents[1], (0.5, 0.0))

    def test_closed_line_closing_span(self):
        p = Pending(CURVE, [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)], segments=6, mode="pen", closed=True)
        p.straight = {0}
        p.curve_insert(3, (5.0, 5.0))
        self.assertEqual(len(p.points), 4)
        self.assertIn(0, p.straight)
        self.assertIn(3, p.straight)


class RoundedPointGrip(unittest.TestCase):
    def test_on_the_arc(self):
        p = Pending(CURVE, [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)], segments=6, mode="pen")
        p.tangents = {i: (0.0, 0.0) for i in range(3)}
        p.fillets = {1: 0.5}
        gr = p.pen_round_grip(1)[0]
        line = p.polyline()[0]
        self.assertLess(min(math.dist(gr, q) for q in line), 0.05)

    def test_shift_drag_sets_segments(self):
        s, _ = session()
        pen3(s)
        p = s.pending
        p.fillets = {1: 3.0}
        gr = p.pen_round_grip(1)[0]
        x, y = gr[0] * SCALE, gr[1] * SCALE
        n0 = p.pen_round_segments(1)
        s.on_move(ev(s, x, y, shift=True))
        s.on_press(ev(s, x, y, shift=True))
        for k in range(1, 6):
            s.on_move(ev(s, x + 20 * k, y, shift=True))
        s.on_release(ev(s, x + 100, y, shift=True))
        self.assertGreater(p.pen_round_segments(1), n0)
        self.assertAlmostEqual(p.fillets[1], 3.0)


class Flat:
    size = 50.0


class StraightSpan(unittest.TestCase):
    def test_straight_over_a_dip(self):
        # a scan that dips between two points: the straight span does not follow it down
        v, t = [], []
        for i in range(41):
            for j in range(41):
                x, z = -10 + i * 0.5, -10 + j * 0.5
                v.append((x, -2.0 * math.exp(-(x * x) / 8.0), z))
        for i in range(40):
            for j in range(40):
                a = i * 41 + j
                t += [(a, a + 1, a + 41), (a + 1, a + 42, a + 41)]
        surf = surface.TriangleSurface(v, t, cells=32)
        lf = surface.Lifter(surf, offset=0.0, name="dip", frame=Frame("+Y"))
        lf.follow_scan = True
        pts = [(-8.0, 0.0), (8.0, 0.0)]
        for q in pts:
            h = lf.sample(q)
            lf.remember(q, h[0], h[1])
        p = Pending(CURVE, list(pts), segments=6, mode="pen")
        p.tangents = {0: (0.0, 0.0), 1: (0.0, 0.0)}
        line = lf.drape(p.polyline()[0], False)
        y0 = lf.anchor(pts[0])[0][1]
        for q in line:
            self.assertAlmostEqual(q[1], y0, delta=0.15)     # not 2 cm down into the dip


if __name__ == "__main__":
    unittest.main()
