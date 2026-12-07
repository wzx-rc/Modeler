"""v0.39.0 (Romain, 7 déc 5 h 31, from the mockups): four ways to draw a Draw
Curve: « Lazy / Rounded Polyline / Pen / Tangent Arc »."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core.session import CURVE, VALIDATE, pending_from_data, tangent_arc  # noqa: E402
from tests.test_core import SCALE, click, drag, ev, new_session  # noqa: E402


def curve(mode):
    s, scene = new_session(grid_snap=False)
    s.set_tool(CURVE)
    s.set_curve_mode(mode)
    return s, scene


def w(x, y):
    return (x / SCALE, y / SCALE)


def angle(a, b, c):
    u = (b[0] - a[0], b[1] - a[1])
    v = (c[0] - b[0], c[1] - b[1])
    lu, lv = math.hypot(*u), math.hypot(*v)
    if lu < 1e-12 or lv < 1e-12:
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (u[0] * v[0] + u[1] * v[1]) / (lu * lv)))))


class RoundedPolyline(unittest.TestCase):
    def test_corners_rounded_by_one_radius(self):
        s, scene = curve("rounded")
        for x, y in ((40, 40), (240, 40), (240, 200), (40, 200)):
            click(s, x, y)
        p = s.pending
        self.assertEqual(p.mode, "rounded")
        self.assertGreater(p.bevel_radius(), 0.0)
        line, closed = p.polyline()
        self.assertFalse(closed)
        self.assertGreater(len(line), 4)
        # the corners are not on the line any more, the ends are
        self.assertEqual(tuple(line[0]), w(40, 40))
        self.assertEqual(tuple(line[-1]), w(40, 200))
        self.assertTrue(all(math.dist(q, w(240, 40)) > 1e-6 for q in line))
        # each bend is gentle: no turn over 30 deg between two edges
        self.assertLess(max(angle(line[i - 1], line[i], line[i + 1]) for i in range(1, len(line) - 1)), 30.0)

    def test_grip_sets_the_radius_and_the_next_curve_keeps_it(self):
        s, _ = curve("rounded")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        p = s.pending
        r0 = p.bevel_radius()
        g = p.bevel_grip()
        sx, sy = g[0] * SCALE, g[1] * SCALE
        drag(s, sx, sy, sx - 20, sy + 20, steps=4)
        self.assertGreater(p.bevel_radius(), r0)
        self.assertAlmostEqual(s.settings.round_radius, p.bevel_radius())

    def test_saved_and_read_back(self):
        s, scene = curve("rounded")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        line = s.pending.polyline()[0]
        s.on_key(VALIDATE)
        data = scene.created[-1]
        self.assertEqual(data["curve"]["mode"], "rounded")
        q, _guide = pending_from_data(data)
        self.assertEqual(q.mode, "rounded")
        self.assertEqual([tuple(a) for a in q.polyline()[0]], [tuple(a) for a in line])


class Pen(unittest.TestCase):
    def test_click_is_a_corner_drag_is_smooth(self):
        s, _ = curve("pen")
        click(s, 40, 40)
        click(s, 200, 40)
        drag(s, 200, 160, 260, 160, steps=4)
        p = s.pending
        self.assertEqual(p.tangents[1], (0.0, 0.0))
        self.assertGreater(math.hypot(*p.tangents[2]), 0.5)
        # first span: two corners, a straight line
        line = p.polyline()[0]
        seg = p.segments
        for q in line[:seg + 1]:
            self.assertAlmostEqual(q[1], 2.0, places=9)

    def test_ctrl_drag_breaks_a_handle(self):
        s, _ = curve("pen")
        click(s, 40, 40)
        drag(s, 200, 40, 260, 40, steps=4)      # smooth point, handles along x
        click(s, 300, 160)
        p = s.pending
        t = p.tangents[1]
        hin = (p.points[1][0] - t[0], p.points[1][1] - t[1])
        sx, sy = hin[0] * SCALE, hin[1] * SCALE
        drag(s, sx, sy, sx, sy + 60, steps=4, ctrl=True)
        self.assertIn(1, p.tin)
        self.assertEqual(p.tangents[1], t)       # the other side did not move
        self.assertNotAlmostEqual(p.tin[1][1], -t[1])


class TangentArcs(unittest.TestCase):
    def test_arc_tangent_to_the_piece_before(self):
        s, _ = curve("arcs")
        for x, y in ((40, 40), (200, 40), (300, 140)):
            click(s, x, y)
        p = s.pending
        line = p.polyline()[0]
        self.assertGreater(len(line), 4)
        # at the 2nd point the curve goes on along the first piece (no kink)
        i = next(k for k, q in enumerate(line) if math.dist(q, p.points[1]) < 1e-9)
        self.assertLess(angle(line[i - 1], line[i], line[i + 1]), 30.0)
        # every arc vertex on one circle
        _pts, d = tangent_arc(p.points[1], (1.0, 0.0), p.points[2], 8)
        self.assertGreater(d[1], 0.5)

    def test_shift_click_straight_and_tangent(self):
        s, _ = curve("arcs")
        click(s, 40, 40)
        click(s, 200, 40)
        click(s, 300, 140)
        click(s, 400, 300, shift=True)
        p = s.pending
        d = p.arc_dir_at(2)
        a, b = p.points[2], p.points[3]
        cross = (b[0] - a[0]) * d[1] - (b[1] - a[1]) * d[0]
        self.assertAlmostEqual(cross, 0.0, places=9)
        self.assertIn(3, p.straight)


class Lazy(unittest.TestCase):
    def test_shaky_stroke_gives_a_clean_curve(self):
        s, scene = curve("lazy")
        pts = [(40 + 4 * k, 120 + 50 * math.sin(k / 15.0) + (3 if k % 2 else -3)) for k in range(80)]
        s.on_move(ev(*pts[0]))
        s.on_press(ev(*pts[0]))
        for q in pts[1:]:
            s.on_move(ev(*q))
        s.on_release(ev(*pts[-1]))
        p = s.pending
        self.assertEqual(p.kind, CURVE)
        self.assertEqual(p.mode, "lazy")
        self.assertLess(len(p.points), 10)
        line = p.polyline()[0]
        self.assertLess(max(angle(line[i - 1], line[i], line[i + 1]) for i in range(1, len(line) - 1)), 30.0)
        s.on_key(VALIDATE)
        self.assertEqual(scene.created[-1]["curve"]["mode"], "lazy")

    def test_pen_stays_a_rope_behind(self):
        s, _ = curve("lazy")
        s.on_move(ev(40, 40))
        s.on_press(ev(40, 40))
        s.on_move(ev(50, 40))                    # within the rope: the pen does not move
        self.assertEqual(len(s.gesture["raw"]), 1)
        s.on_move(ev(140, 40))
        g = s.gesture
        self.assertAlmostEqual(math.dist(g["pen_s"], (140, 40)), s.settings.lazy_rope_px, places=6)
        self.assertIsNotNone(s.overlay().control_lines)


class ModeSwitch(unittest.TestCase):
    def test_curve_in_progress_takes_the_mode(self):
        s, _ = curve("points")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        s.set_curve_mode("rounded")
        self.assertEqual(s.pending.mode, "rounded")
        self.assertGreater(s.pending.bevel_radius(), 0.0)


if __name__ == "__main__":
    unittest.main()
