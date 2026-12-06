"""v0.30.0 (Romain, 6 déc 2026 15 h 09) : cercle à la main quand rien de rond sous
le clic (scan / Flat plane), plan affiché à l'échelle du scan, plus de points dans
le vide sur un plan penché ; défauts de l'essai 0.29.0 (MMB sans déplacement réel,
message à la fermeture d'une Draw Curve)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_core import SCALE, click, ev, new_session  # noqa: E402
from test_v016_fit import press_ray, prism, session_on  # noqa: E402
from test_v0290 import mdrag  # noqa: E402
from plasma_dessin.core.session import CIRCLE, CURVE, TRACE, VALIDATE  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, PlaneSurface, fit_plane  # noqa: E402


class CircleByHand(unittest.TestCase):
    def test_circle_on_a_flat_plane_is_drawn_by_hand(self):
        box = prism([(0, 0), (8, 0), (8, 8), (0, 8)])
        s, sc = session_on(box)
        s.fitter.lifter.set_plane(PlaneSurface((4.0, 0.0, 4.0), (0.0, 1.0, 0.0), 8.0))
        s.set_tool(CIRCLE)
        press_ray(s, (4.0, 10.0, 4.0), (0.0, -1.0, 0.0))     # flat top: nothing round
        self.assertIsNotNone(s.pending, s.message)
        self.assertIn("Circle by hand", s.message)
        press_ray(s, (6.0, 10.0, 4.0), (0.0, -1.0, 0.0))
        self.assertAlmostEqual(s.pending.radius(), 2.0, delta=1e-6)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(len(sc.created), 1)


class PlaneOnScan(unittest.TestCase):
    def box(self):
        return prism([(0, 0), (20, 0), (20, 30), (0, 30)])     # x 0..20, y 0..h, z 0..30

    def test_plane_covers_the_scan(self):
        scan = self.box()
        plane = PlaneSurface((10.0, 5.0, 15.0), (0.0, 1.0, 0.0), 2.0)
        q = plane.quad_cover(scan.v, along=(1.0, 0.0, 0.0))
        xs, zs = [p[0] for p in q], [p[2] for p in q]
        self.assertLess(min(xs), 0.0)
        self.assertGreater(max(xs), 20.0)
        self.assertLess(min(zs), 0.0)
        self.assertGreater(max(zs), 30.0)
        for p in q:
            self.assertAlmostEqual(p[1], 5.0, places=9)

    def test_tilted_plane_does_not_send_points_into_the_void(self):
        scan = self.box()
        lf = Lifter(scan)
        lf.set_frame("+Y")
        # A plane tilted 60 deg from the axis: a click far along X lands far below.
        n = (math.sin(math.radians(60)), math.cos(math.radians(60)), 0.0)
        lf.set_plane(PlaneSurface((10.0, 2.0, 15.0), n, 10.0))
        self.assertIsNotNone(lf.sample((11.0, 15.0)))
        # Above the scan (x = 19), the plane is 15 below the top, 9 past the box: off.
        self.assertIsNone(lf.sample((19.0, 15.0)))
        lo, hi = lf.plane.clip
        for p in lf.lift_all([(10.0, 15.0), (19.0, 15.0), (19.5, 15.0)]):
            self.assertGreaterEqual(p[1], lo[1])               # the neighbour's depth, not the void

    def test_plane_in_the_air_has_no_end(self):
        lf = Lifter(None)
        lf.set_plane(PlaneSurface((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 10.0))
        self.assertIsNone(lf.plane.clip)


class Fixes0290(unittest.TestCase):
    def test_middle_drag_back_to_the_same_cell_saves_nothing(self):
        s, scene = new_session()
        saved = []

        def begin(cid):
            return s.edit(cid, scene.created[int(cid[1:])])
        s.begin_edit = begin
        s.set_tool(TRACE)
        click(s, 100, 100); click(s, 200, 100)
        self.assertTrue(s.on_key(VALIDATE))
        update = scene.update
        scene.update = lambda cid, data: saved.append(cid) or update(cid, data)
        mdrag(s, 200, 100, 200 + 0.4 * SCALE, 100)           # 0.4 cm: grid sends it back
        self.assertIsNone(s.pending)
        self.assertEqual(saved, [])
        self.assertIn("not moved", s.message)
        mdrag(s, 200, 100, 200 + 2 * SCALE, 100)
        self.assertEqual(len(saved), 1)
        self.assertIn("Point moved", s.message)

    def test_closing_a_curve_says_so(self):
        s, _ = new_session()
        s.set_tool(CURVE)
        for x, y in ((100, 100), (200, 100), (200, 200), (100, 100)):
            click(s, x, y)
        self.assertTrue(s.pending.closed)
        self.assertIn("closed", s.message)


if __name__ == "__main__":
    unittest.main()
