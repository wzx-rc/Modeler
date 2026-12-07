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

    def test_each_corner_its_radius_handles_inverted(self):
        """v0.39.2 (Romain, 6 h 03): each point its own radius; the handle on the
        curve moves the corner, the far one (the corner) sets its radius."""
        s, _ = curve("rounded")
        for x, y in ((40, 40), (240, 40), (240, 200), (40, 200)):
            click(s, x, y)
        p = s.pending
        refs = dict(p.grab_points())
        self.assertIn(("rad", 1), refs)
        self.assertIn(("mid", 1), refs)
        # the radius handle away from the curve, the other on it
        self.assertGreater(math.dist(refs[("rad", 1)], refs[("mid", 1)]), 1.0)
        r1, r2 = p.corner_radius(1), p.corner_radius(2)
        # the radius handle pulled toward the curve: rounder, that corner only
        q = refs[("rad", 1)]
        sx, sy = q[0] * SCALE, q[1] * SCALE
        drag(s, sx, sy, sx - 15, sy + 15, steps=4)
        self.assertGreater(p.corner_radius(1), r1)
        self.assertAlmostEqual(p.corner_radius(2), r2)
        self.assertAlmostEqual(s.settings.round_radius, p.corner_radius(1))
        # the handle on the curve moves the corner, its radius kept
        r1b = p.fillets[1]
        m = p.round_mid(1)
        old = p.points[1]
        drag(s, m[0] * SCALE, m[1] * SCALE, m[0] * SCALE + 20, m[1] * SCALE, steps=4)
        self.assertAlmostEqual(p.points[1][0], old[0] + 1.0, places=6)
        self.assertAlmostEqual(p.points[1][1], old[1], places=6)
        self.assertEqual(p.fillets[1], r1b)         # its own radius kept (the corner may cap it)

    def test_radius_never_over_the_corner(self):
        s, _ = curve("rounded")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        p = s.pending
        q = dict(p.grab_points())[("rad", 1)]
        sx, sy = q[0] * SCALE, q[1] * SCALE
        drag(s, sx, sy, sx - 400, sy + 400, steps=4)
        self.assertLessEqual(p.corner_radius(1), p._round_frame(1)[3] + 1e-12)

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


class Fixes0391(unittest.TestCase):
    """v0.39.1, PC test of 0.39.0 on the head."""

    def test_lazy_rope_setting(self):
        s, _ = curve("lazy")
        s.set_lazy_rope(0.0)
        s.on_move(ev(40, 40))
        s.on_press(ev(40, 40))
        s.on_move(ev(140, 40))
        self.assertAlmostEqual(math.dist(s.gesture["pen_s"], (140, 40)), 0.0, places=6)

    def test_round_points_anchored_on_a_scan(self):
        from plasma_dessin.core.surface import Lifter, UV
        from tests.test_core import Pointer, project
        from test_v0380_pose3d import EYE, Field
        s, scene = curve("rounded")
        lf = Lifter(offset=0.1)
        lf.set_surface(Field(lambda x, y: 0.05 * x), "field")
        lf.set_frame("+Z")
        lf.view = (EYE, (0.0, 0.0, -1.0), False)
        scene.lifter = lf

        def e(x, y):
            u = (x / SCALE, y / SCALE)
            return Pointer((x, y), UV(u, (u[0], u[1], 0.05 * u[0]), (0.0, 0.0, 1.0)), project)
        for x, y in ((40, 40), (240, 40), (240, 200), (40, 200)):
            s.on_move(e(x, y))
            s.on_press(e(x, y))
            s.on_release(e(x, y))
        s.overlay()
        line, _ = s.pending.polyline()
        self.assertTrue(all(lf.anchor(q) is not None for q in line))
        for q in line:
            a = lf.anchor(q)[0]
            self.assertAlmostEqual(a[2], 0.05 * a[0], places=3)

    def test_lazy_says_lazy(self):
        s, _ = curve("lazy")
        pts = [(40 + 4 * k, 120 + 50 * math.sin(k / 15.0)) for k in range(80)]
        s.on_move(ev(*pts[0]))
        s.on_press(ev(*pts[0]))
        for q in pts[1:]:
            s.on_move(ev(*q))
        s.on_release(ev(*pts[-1]))
        self.assertIn("Lazy", s.message)

    def test_freehand_loop_smooth_at_its_join(self):
        from plasma_dessin.core.session import FREEHAND
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_v0386_loops import loop
        s, _ = new_session(grid_snap=False)
        s.set_tool(FREEHAND)
        loop(s)
        line, closed = s.pending.polyline()
        self.assertTrue(closed)
        n = len(line)
        worst = max(angle(line[i - 1], line[i], line[(i + 1) % n]) for i in range(n))
        self.assertLess(worst, 25.0)


class Fixes0393(unittest.TestCase):
    def test_flat_corner_handles_apart(self):
        s, _ = curve("rounded")
        for x, y in ((40, 40), (240, 40), (440, 50)):      # nearly flat corner
            click(s, x, y)
        p = s.pending
        refs = dict(p.grab_points())
        self.assertGreaterEqual(math.dist(refs[("rad", 1)], refs[("mid", 1)]), 0.2 * 10.0 - 1e-9)

    def test_radius_one_for_one(self):
        s, _ = curve("rounded")
        for x, y in ((40, 40), (240, 40), (240, 240)):
            click(s, x, y)
        p = s.pending
        p.fillets[1] = 1.0
        q = dict(p.grab_points())[("rad", 1)]
        u = p._round_frame(1)[1]
        sx, sy = q[0] * SCALE, q[1] * SCALE
        drag(s, sx, sy, sx + u[0] * 20, sy + u[1] * 20, steps=4)     # 1 world unit along the bisector
        self.assertAlmostEqual(p.corner_radius(1), 2.0, places=6)
        self.assertIn("radius", s.message)

    def test_lazy_intensity_smooths(self):
        counts = []
        for rope in (0.0, 60.0):
            s, _ = curve("lazy")
            s.set_lazy_rope(rope)
            pts = [(40 + 4 * k, 120 + 50 * math.sin(k / 15.0) + (5 if k % 2 else -5)) for k in range(90)]
            s.on_move(ev(*pts[0]))
            s.on_press(ev(*pts[0]))
            for q in pts[1:]:
                s.on_move(ev(*q))
            s.on_release(ev(*pts[-1]))
            counts.append(len(s.pending.points))
        self.assertLess(counts[1], counts[0])

    def test_arcs_no_zero_edge(self):
        s, _ = curve("arcs")
        for x, y in ((40, 220), (120, 220), (190, 150), (260, 220)):
            click(s, x, y)
        click(s, 40, 220)
        line = s.pending.polyline()[0]
        n = len(line)
        self.assertGreater(min(math.dist(line[i], line[(i + 1) % n]) for i in range(n)), 1e-9)


class PenShortcuts0396(unittest.TestCase):
    """v0.39.6 (Romain, 7 déc 8 h 42): Pen, Shift + drag on a point rounds it;
    Ctrl + drag sets the segments."""

    def pen_l(self):
        s, scene = curve("pen")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        return s, scene

    def test_shift_drag_rounds_the_point(self):
        s, _ = self.pen_l()
        p = s.pending
        drag(s, 240, 40, 260, 40, steps=4, shift=True)
        self.assertIn(1, p.fillets)
        self.assertAlmostEqual(p.fillets[1], 20 / SCALE, places=6)
        self.assertEqual(p.points[1], w(240, 40))          # the point did not move
        line, _ = p.polyline()
        # the corner itself is cut away; the arc is tangent to both sides
        self.assertNotIn(w(240, 40), line)
        turns = [angle(line[i - 1], line[i], line[i + 1]) for i in range(1, len(line) - 1)]
        self.assertLess(max(turns), 46.0)
        self.assertGreaterEqual(len(line), 3 + p.fillet_segments)

    def test_rounded_pen_saved_and_restored(self):
        s, _ = self.pen_l()
        drag(s, 240, 40, 260, 40, steps=4, shift=True)
        data = s.export(s.pending)
        self.assertIn("1", data["curve"]["corners"])
        q, _guide = pending_from_data(data)
        self.assertAlmostEqual(q.fillets[1], s.pending.fillets[1], places=9)
        self.assertEqual(q.polyline()[0], s.pending.polyline()[0])

    def test_end_cannot_be_rounded(self):
        s, _ = self.pen_l()
        drag(s, 40, 40, 60, 40, steps=4, shift=True)
        self.assertNotIn(0, s.pending.fillets)

    def test_ctrl_drag_sets_the_segments(self):
        s, _ = curve("pen")
        click(s, 40, 40)
        drag(s, 240, 40, 240, 140, steps=4)            # a curved span (handles pulled)
        p = s.pending
        n0 = p.segments
        drag(s, 400, 300, 400 + 12 * 5, 300, steps=5, ctrl=True)
        self.assertEqual(p.segments, n0 + 5)
        self.assertEqual(len(p.points), 2)            # no point placed

    def test_ctrl_click_still_places_a_point(self):
        s, _ = curve("pen")
        click(s, 40, 40)
        click(s, 240, 40)
        click(s, 240, 200, ctrl=True)
        self.assertEqual(len(s.pending.points), 3)
