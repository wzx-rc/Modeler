"""v0.34.0 (Romain, 6 déc 2026 18 h : « il faut surtout que l'utilisateur puisse
prendre les anneaux de départ et de fin et les faire tirer [...] ça puisse
s'adapter au scan, tout en maintenant une forme cylindrique [...] il ne faut pas
matcher le scan, il faut juste prendre la moyenne et faire que ça reste un tube
parfaitement avec le même rayon tout du long »)."""
import math
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import tube_path as tpm  # noqa: E402
from test_v0320_tube import ev, session, u_tube  # noqa: E402


def short_tube(s, upto_x):
    """The U tube read only up to x = upto_x (as if the reading had stopped there),
    put in edit."""
    surf = u_tube()
    p, n = surf.ray_hit((5.0, 10.0, 0.0), (0.0, -1.0, 0.0))
    tp = tpm.trace(surf, p, (0.0, 1.0, 0.0))
    cuts = [c for c in tp.cuts if c.c[0] <= upto_x and c.c[1] > -0.5]
    short = tpm.TubePath(cuts)
    data = s.export_tube(short)
    s.edit("c0", data)
    return s.tube_edit["tp"]


def drag(s, ref, to_xy, steps=8):
    h = dict(s._tube_handle_pos())[ref]
    s.on_press(ev(h[0], h[1]))
    for k in range(1, steps + 1):
        f = k / float(steps)
        s.on_move(ev(h[0] + (to_xy[0] - h[0]) * f, h[1] + (to_xy[1] - h[1]) * f))
    s.on_release(ev(to_xy[0], to_xy[1]))


class TestRound(unittest.TestCase):
    def test_one_radius_all_along(self):
        s = session()
        tp = short_tube(s, 8.0)
        v, f, info = tpm.tube_mesh(tp, around=8)
        r = tp.radius()
        for x in (tp.start, 0.5 * (tp.start + tp.end), tp.end):
            c, ax, rr = tp.at(x)
            self.assertAlmostEqual(rr, r)
            for q in tp.ring(x, 8):
                self.assertAlmostEqual(tpm._len(tpm._sub(q, c)), r, delta=1e-6)


class TestPullRing(unittest.TestCase):
    def test_end_ring_follows_the_bend_and_the_leg(self):
        s = session()
        tp = short_tube(s, 8.0)
        L0 = tp.length()
        drag(s, "end", (13.0, -6.0), steps=12)          # round the bend, down the leg
        self.assertGreater(tp.length(), L0 + 4.0)        # the scan read further
        c, ax, r = tp.at(tp.end)
        self.assertAlmostEqual(c[0], 13.0, delta=0.4)    # on the leg, not straight on along X
        self.assertLess(c[1], -3.5)
        self.assertNotIn("carried on straight", s.message)
        v, f, info = tpm.tube_mesh(tp, around=8)
        from plasma_dessin.core import assembly
        rep = assembly.mesh_report(v, f)
        self.assertGreater(rep["min_angle"], 75.0)

    def test_start_ring_past_a_free_end_goes_straight(self):
        s = session()
        tp = short_tube(s, 8.0)
        x0 = tp.at(tp.start)[0][0]
        drag(s, "start", (x0 - 2.0, 0.0))
        c, ax, r = tp.at(tp.start)
        self.assertAlmostEqual(c[0], x0 - 2.0, delta=0.3)
        self.assertAlmostEqual(c[1], 0.0, delta=0.1)
        self.assertIn("carried on straight", s.message)

    def test_start_ring_read_further_keeps_the_end(self):
        s = session()
        surf = u_tube()
        p, n = surf.ray_hit((5.0, 10.0, 0.0), (0.0, -1.0, 0.0))
        tp = tpm.trace(surf, p, (0.0, 1.0, 0.0))
        cuts = [c for c in tp.cuts if 4.0 <= c.c[0] <= 8.0 and c.c[1] > -0.5]
        s.edit("c0", s.export_tube(tpm.TubePath(cuts)))
        tp = s.tube_edit["tp"]
        end_pt = tp.at(tp.end)[0]
        drag(s, "start", (1.0, 0.0))
        self.assertAlmostEqual(tp.at(tp.start)[0][0], 1.0, delta=0.3)
        self.assertLess(tpm._len(tpm._sub(tp.at(tp.end)[0], end_pt)), 1e-3)   # the other end stays

    def test_a_move_is_quick(self):
        s = session()
        short_tube(s, 6.0)
        h = dict(s._tube_handle_pos())["end"]
        s.on_press(ev(h[0], h[1]))
        worst = 0.0
        for k in range(1, 16):
            t0 = time.time()
            s.on_move(ev(h[0] + 0.5 * k, h[1]))
            worst = max(worst, time.time() - t0)
        s.on_release(ev(h[0] + 7.5, h[1]))
        self.assertLess(worst, 0.5)


class TestTurnOff(unittest.TestCase):
    """v0.34.1 (PC test of 0.34.0: the end ring stuck where the read part went on
    toward the back of the view; pulled in the void, it did not go straight)."""

    def full_u(self):
        s = session()
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        s.edit("c0", s.scene.created[0])
        return s, s.tube_edit["tp"]

    def test_end_ring_leaves_the_read_part_toward_the_cursor(self):
        s, tp = self.full_u()
        drag(s, "end", (16.0, -9.0), steps=10)            # past the leg, off to the right
        c, ax, r = tp.at(tp.end)
        self.assertLess(math.hypot(c[0] - 16.0, c[1] + 9.0), 1.5)   # by the cursor
        self.assertGreater(c[0], 14.5)                      # off the leg (x 13)
        self.assertIn("carried on straight", s.message)
        from plasma_dessin.core import assembly
        v, f, info = tpm.tube_mesh(tp, around=8)
        self.assertGreater(assembly.mesh_report(v, f)["min_angle"], 70.0)

    def test_start_ring_past_a_straight_bar_stays_straight(self):
        # nothing in the read part aims at the cursor: straight on, projected
        s, tp = self.full_u()
        end0 = tp.at(tp.end)[0]
        drag(s, "start", (-2.0, 1.5), steps=10)
        c, ax, r = tp.at(tp.start)
        self.assertAlmostEqual(c[0], -2.0, delta=0.6)
        self.assertAlmostEqual(c[1], 0.0, delta=0.2)
        self.assertLess(tpm._len(tpm._sub(tp.at(tp.end)[0], end0)), 1e-3)   # the other end stays


if __name__ == "__main__":
    unittest.main()
