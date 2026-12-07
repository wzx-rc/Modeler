"""v0.40.0 (Romain, 7 déc 2026 8 h 48): WZX Retopo, a simple palette. Its one
setting, Segments (6 by default), is taken by the next Pen / Circle /
Rectangle and changes the active line."""
import math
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


class PenRoundHandle(unittest.TestCase):
    """v0.40.1 (Romain, 7 déc 9 h 10): a handle on a rounded Pen point, for its
    radius (drag) and its segments (Ctrl + drag)."""

    def rounded(self):
        from tests.test_core import SCALE
        s, _ = new_session(grid_snap=False)
        s.set_tool(CURVE)
        s.set_curve_mode("pen")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        drag(s, 240, 40, 260, 40, steps=4, shift=True)
        return s, SCALE

    def screen(self, q, scale):
        return q[0] * scale, q[1] * scale

    def test_handle_on_the_arc(self):
        s, scale = self.rounded()
        p = s.pending
        grips = dict(p.grab_points())
        self.assertIn(("prad", 1), grips)
        line, _ = p.polyline()
        h = grips[("prad", 1)]
        # on the bisector, toward the arc (inside the corner), at least the arc's middle
        c = p.points[1]
        v = (h[0] - c[0], h[1] - c[1])
        self.assertLess(v[0], 0)
        self.assertGreater(v[1], 0)
        self.assertAlmostEqual(abs(v[0]), abs(v[1]), places=6)
        self.assertGreaterEqual(math.hypot(*v), p.fillets[1] * (2 ** 0.5 - 1) - 1e-9)

    def test_drag_sets_the_radius(self):
        s, scale = self.rounded()
        p = s.pending
        r0 = p.fillets[1]
        hx, hy = self.screen(dict(p.grab_points())[("prad", 1)], scale)
        drag(s, hx, hy, hx - 10, hy + 10, steps=4)     # away from the corner
        self.assertGreater(p.fillets[1], r0)
        self.assertEqual(p.points[1], (240 / scale, 40 / scale))
        hx, hy = self.screen(dict(p.grab_points())[("prad", 1)], scale)
        drag(s, hx, hy, 240, 40, steps=4)               # onto the point: sharp again
        self.assertNotIn(1, p.fillets)

    def test_ctrl_drag_sets_its_segments(self):
        s, scale = self.rounded()
        p = s.pending
        n0 = p.pen_round_segments(1)
        before = len(p.polyline()[0])
        hx, hy = self.screen(dict(p.grab_points())[("prad", 1)], scale)
        drag(s, hx, hy, hx + 48, hy, steps=4, ctrl=True)
        self.assertEqual(p.pen_round_segments(1), n0 + 4)
        self.assertEqual(len(p.polyline()[0]), before + 4)
        self.assertEqual(p.segments, s.settings.arc_segments)   # the line's own segments untouched
        from plasma_dessin.core.session import pending_from_data
        q, _ = pending_from_data(s.export(p))
        self.assertEqual(q.pen_round_segments(1), n0 + 4)
        self.assertEqual(q.polyline()[0], p.polyline()[0])


class RoundedBoxTemplate(unittest.TestCase):
    """v0.40.1 (Romain, 7 déc 9 h 12): the AI's layout of a rounded rectangle
    (3 patches per corner, bands, a grid) as a rule of the Fill."""

    @staticmethod
    def box(w, h, r, s, rot=0.0):
        from plasma_dessin.core import geometry as geo
        P = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
        c, sn = math.cos(rot), math.sin(rot)
        return [(x * c - y * sn, x * sn + y * c) for x, y in geo.fillet_polygon(P, r, s)]

    def fill(self, pts, **kw):
        from plasma_dessin.core import assembly
        return assembly.fill_regions([{"id": "o", "type": "curve", "closed": True, "points": pts, "data": {}}], **kw)

    def test_rounded_rectangle_is_a_grid(self):
        for args in ((14, 9, 1.6, 4, 0.0), (12, 10, 1.2, 5, -0.35), (10, 10, 3, 6, 0.9), (8, 5, 0.5, 1, 0.0)):
            pts = self.box(*args)
            res = self.fill(pts)
            self.assertEqual(res.info.get("template"), "rounded box", args)
            self.assertEqual(res.info["flipped"], 0)
            self.assertGreater(res.info["min_angle"], 44.0, args)
            # every point of the outline is a vertex of the mesh
            for p in pts:
                self.assertLess(min(math.hypot(p[0] - v[0], p[1] - v[1]) for v in res.vertices), 1e-6)

    def test_only_four_irregular_vertices(self):
        res = self.fill(self.box(14, 9, 1.6, 4))
        deg = {}
        for f in res.faces:
            for i in f:
                deg[i] = deg.get(i, 0) + 1
        edges = {}
        for f in res.faces:
            for j in range(4):
                e = (min(f[j], f[(j + 1) % 4]), max(f[j], f[(j + 1) % 4]))
                edges[e] = edges.get(e, 0) + 1
        border = {i for e, c in edges.items() if c == 1 for i in e}
        inner_irregular = [i for i, d in deg.items() if i not in border and d != 4]
        self.assertEqual(len(inner_irregular), 4)

    def test_other_shapes_untouched(self):
        from plasma_dessin.core import gabarits
        # stadium (no straight short sides), a plain rectangle, a circle
        self.assertIsNone(gabarits.rounded_box(self.box(14, 9, 4.5, 8)))
        self.assertIsNone(gabarits.rounded_box([(0, 0), (4, 0), (4, 3), (0, 3)]))
        circle = [(math.cos(t * math.pi / 12), math.sin(t * math.pi / 12)) for t in range(24)]
        self.assertIsNone(gabarits.rounded_box(circle))


class PointManipulator(unittest.TestCase):
    """v0.40.2 (Romain, 7 déc 9 h 17): a small manipulator with axes on the
    selected point of a Curve, to move it."""

    def pen(self):
        s, _ = new_session(grid_snap=False, point_snap=False)
        s.set_tool(CURVE)
        s.set_curve_mode("pen")
        for x, y in ((40, 40), (240, 40), (240, 200)):
            click(s, x, y)
        return s

    def test_click_on_a_point_shows_it(self):
        s = self.pen()
        click(s, 240, 40)
        self.assertEqual(s.point_sel, 1)
        ov = s._overlay()
        self.assertIsNotNone(ov.gizmo)
        self.assertEqual(ov.gizmo["at"], s.pending.points[1])

    def test_arrow_moves_along_its_axis_only(self):
        from tests.test_core import SCALE
        s = self.pen()
        click(s, 240, 40)
        before = s.pending.points[1]
        drag(s, 240 + 40, 40, 240 + 80, 40 + 15, steps=4)      # on the U arrow, hand a bit off
        after = s.pending.points[1]
        self.assertAlmostEqual(after[0] - before[0], 40 / SCALE, places=6)
        self.assertAlmostEqual(after[1], before[1], places=9)
        drag(s, 280, 40 + 40, 280 - 10, 40 + 70, steps=4)      # the V arrow
        self.assertAlmostEqual(s.pending.points[1][1] - before[1], 30 / SCALE, places=6)
        self.assertAlmostEqual(s.pending.points[1][0], after[0], places=9)

    def test_gone_with_its_drawing(self):
        s = self.pen()
        click(s, 240, 40)
        s.on_key(VALIDATE)
        self.assertIsNone(s.point_sel)
        self.assertIsNone(s._overlay().gizmo)
