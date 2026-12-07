"""v0.28.0 : outil Draw Curve (clics = courbe lisse par les points, cliquer-glisser =
poignées, Maj = droite, poignées sable à corriger, Ctrl+clic supprime, fermeture)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_core import SCALE, click, ev, new_session  # noqa: E402
from plasma_dessin.core import geometry as geo, lignes  # noqa: E402
from plasma_dessin.core.session import CURVE, VALIDATE, BACK, pending_from_data  # noqa: E402


def w(x, y):
    return (x / SCALE, y / SCALE)


def near_line(line, q, tol=1e-6):
    return min(geo.dist(q, c) for c in line) < tol


class DrawCurve(unittest.TestCase):
    def setUp(self):
        self.s, self.scene = new_session()
        self.s.settings.grid_snap = False
        self.s.set_tool(CURVE)

    def test_clicks_make_a_smooth_curve_through_the_points(self):
        s = self.s
        for x, y in ((100, 300), (200, 200), (300, 300), (400, 200)):
            click(s, x, y)
        p = s.pending
        self.assertEqual(p.kind, CURVE)
        self.assertEqual(len(p.points), 4)
        line, closed = p.polyline()
        self.assertFalse(closed)
        for q in p.points:
            self.assertTrue(near_line(line, q))
        self.assertEqual(len(line), 3 * p.segments + 1)
        # smooth: no kink at a middle point
        i = line.index(p.points[1])
        a, b, c = line[i - 1], line[i], line[i + 1]
        ang = geo.corner_angle(a, b, c)
        self.assertGreater(ang, 2.4)          # 148 deg between 8-segment samples: no kink
        self.assertTrue(s.on_key(VALIDATE))
        data = self.scene.created[-1]
        self.assertEqual(data["type"], "curve")
        self.assertEqual(len(data["curve"]["points"]), 4)

    def test_shift_click_is_straight(self):
        s = self.s
        click(s, 100, 300)
        click(s, 200, 200)
        click(s, 300, 300, shift=True)
        p = s.pending
        line, _ = p.polyline()
        self.assertIn(2, p.straight)
        self.assertEqual(line[-2], p.points[1])        # one straight segment to the last point
        self.assertEqual(len(line), p.segments + 2)

    def test_drag_pulls_handles(self):
        s = self.s
        click(s, 100, 300)
        s.on_move(ev(300, 300)); s.on_press(ev(300, 300))
        for x in range(300, 380, 10):
            s.on_move(ev(x, 220))
        s.on_release(ev(370, 220))
        p = s.pending
        self.assertEqual(len(p.points), 2)              # the drag did not add a point
        self.assertIn(1, p.tangents)
        t = p.tangents[1]
        self.assertAlmostEqual(t[0], 70 / SCALE, places=6)
        self.assertAlmostEqual(t[1], -80 / SCALE, places=6)

    def test_sand_handle_corrects_and_ctrl_click_resets(self):
        s = self.s
        for x, y in ((100, 300), (200, 200), (300, 300)):
            click(s, x, y)
        p = s.pending
        (ref, pos), = [h for h in p.curve_handles() if h[0] == ("t", 1, 1)]
        before = p.polyline()[0]
        sx, sy = pos[0] * SCALE, pos[1] * SCALE
        s.on_move(ev(sx, sy)); s.on_press(ev(sx, sy))
        for k in range(1, 6):
            s.on_move(ev(sx + 10 * k, sy - 10 * k))
        s.on_release(ev(sx + 50, sy - 50))
        self.assertIn(1, p.tangents)
        self.assertNotEqual(p.polyline()[0], before)
        self.assertEqual(len(p.points), 3)
        hx, hy = p.points[1][0] + p.tangents[1][0], p.points[1][1] + p.tangents[1][1]
        click(s, hx * SCALE, hy * SCALE, ctrl=True)
        self.assertNotIn(1, p.tangents)
        self.assertEqual(p.polyline()[0], before)

    def test_ctrl_click_removes_a_point_and_close(self):
        s = self.s
        for x, y in ((100, 300), (200, 200), (300, 300), (250, 400)):
            click(s, x, y)
        p = s.pending
        click(s, 250, 400, ctrl=True)
        self.assertEqual(len(p.points), 3)
        click(s, 100, 300)                               # first point: closes
        self.assertTrue(p.closed)
        line, closed = p.polyline()
        self.assertTrue(closed)
        self.assertEqual(len(line), 3 * p.segments)
        self.assertTrue(s.on_key(VALIDATE))

    def test_edit_round_trip_and_kept_points(self):
        s = self.s
        click(s, 100, 300)
        click(s, 200, 200, shift=True)
        s.on_move(ev(300, 300)); s.on_press(ev(300, 300))
        for x in range(300, 360, 10):
            s.on_move(ev(x, 260))
        s.on_release(ev(350, 260))
        self.assertTrue(s.on_key(VALIDATE))
        data = self.scene.created[-1]
        p, _guide = pending_from_data(data)
        self.assertEqual(p.kind, CURVE)
        self.assertEqual(p.straight, {1})
        self.assertEqual(set(p.tangents), {2})
        self.assertEqual(p.polyline()[0], [tuple(q) for q in data["points"]])
        comp = {"type": "curve", "points": data["points"], "data": data}
        self.assertEqual(lignes.kept_points(comp, respect_segments=False), [tuple(q) for q in data["curve"]["points"]])

    def test_backspace_drops_the_last_point(self):
        s = self.s
        click(s, 100, 300)
        click(s, 200, 200)
        s.on_move(ev(300, 300)); s.on_press(ev(300, 300))
        for x in range(300, 360, 10):
            s.on_move(ev(x, 260))
        s.on_release(ev(350, 260))
        self.assertTrue(s.on_key(BACK))
        p = s.pending
        self.assertEqual(len(p.points), 2)
        self.assertNotIn(2, p.tangents)


if __name__ == "__main__":
    unittest.main()


class Fixes0281(unittest.TestCase):
    def test_pulled_handle_next_to_straight_has_no_hook(self):
        from plasma_dessin.core.session import Pending
        p = Pending(CURVE, [(0.0, 0.0), (4.0, 0.0), (8.0, 4.0)], segments=8)
        p.straight = {2}
        p.tangents = {1: (0.0, -2.0)}              # pulled across the straight line
        t = p.tangent(1)
        d = (4.0 / 32 ** 0.5, 4.0 / 32 ** 0.5)
        self.assertAlmostEqual(t[0], 2.0 * d[0])
        self.assertAlmostEqual(t[1], 2.0 * d[1])

    def test_fill_keeps_the_drawn_curve(self):
        from plasma_dessin.core import assembly, fill
        cv = {"points": [[-8.0, 5.0], [-9.0, -3.0], [-3.0, -7.0], [4.0, -6.0], [8.0, -1.0], [5.0, 6.0]],
              "tangents": {"0": [-1.6, -0.97], "4": [0.94, -0.63]}, "straight": [5], "segments": 8}
        data = {"type": "curve", "closed": True, "curve": cv, "points": [], "refs": {}}
        p, _ = pending_from_data(data)
        pts, _closed = p.polyline()
        data["points"] = [list(q) for q in pts]
        res = assembly.fill_regions([{"id": "c", "type": "curve", "closed": True, "points": data["points"],
                                      "data": data}], respect_segments=False)
        q = fill.quality(res)
        self.assertGreater(q["min_angle"], 45.0)
        # v0.41.4 (Romain, 7 déc 14 h 35): Keep curve segments = every point of the line on the border
        res = assembly.fill_regions([{"id": "c", "type": "curve", "closed": True, "points": data["points"],
                                      "data": data}])
        border = {tuple(res.vertices[i]) for f in res.faces for i in f}
        for p in data["points"]:
            self.assertTrue(any(abs(p[0] - b[0]) < 1e-9 and abs(p[1] - b[1]) < 1e-9 for b in border))
        self.assertGreater(fill.quality(res)["min_angle"], 30.0)
