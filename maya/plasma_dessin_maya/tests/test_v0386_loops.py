"""v0.38.6 (PC tests of 0.38.4 / 0.38.5 on the head):

- the first point of a Draw Curve was drawn 15 px off its click (offset along
  the normal, not along the line of sight): the click to close it missed;
- a Freehand stroke back on its start stayed open;
- the saved Freehand line (64 segments) strayed 0.4 cm from the stroke seen.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from plasma_dessin.core import spline as sp  # noqa: E402
from plasma_dessin.core.session import CURVE, FREEHAND, VALIDATE  # noqa: E402
from plasma_dessin.core.surface import Lifter  # noqa: E402
from tests.test_core import ev, new_session  # noqa: E402
from test_v0380_pose3d import EYE, Field  # noqa: E402


def loop(s, cx=200.0, cy=200.0, r=80.0, n=60, end=1.0):
    pts = [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n))
           for k in range(int(n * end) + 1)]
    s.on_move(ev(*pts[0]))
    s.on_press(ev(*pts[0]))
    for q in pts[1:]:
        s.on_move(ev(*q))
    s.on_release(ev(*pts[-1]))


class HandleOnItsClick(unittest.TestCase):
    def test_anchor_offset_along_the_line_of_sight(self):
        """A point taken on a slanted scan is drawn on the ray of its click."""
        lf = Lifter(offset=0.3)
        lf.set_surface(Field(lambda x, y: 0.8 * x), "field")
        lf.set_frame("+Z")
        lf.view = (EYE, (0.0, 0.0, -1.0), False)
        p3, n = Field(lambda x, y: 0.8 * x).ray_hit(EYE, _unit((4.0, 2.0, 3.2 - 60.0)))
        lf.remember((p3[0], p3[1]), p3, n)
        q = lf.to3d((p3[0], p3[1]))
        # q is on the ray eye -> p3, in front of the scan
        a, b = _unit(_sub(p3, EYE)), _unit(_sub(q, EYE))
        self.assertGreater(sum(x * y for x, y in zip(a, b)), 1.0 - 1e-12)
        self.assertLess(math.dist(q, EYE), math.dist(p3, EYE))
        # 0.3 off the scan measured along the normal
        self.assertAlmostEqual(sum((q[k] - p3[k]) * n[k] for k in range(3)), 0.3, places=6)

    def test_without_view_along_the_normal(self):
        lf = Lifter(offset=0.3)
        lf.set_surface(Field(lambda x, y: 0.0), "field")
        lf.set_frame("+Z")
        lf.view = None
        lf.remember((1.0, 1.0), (1.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        self.assertEqual(lf.to3d((1.0, 1.0)), (1.0, 1.0, 0.3))


class FreehandLoop(unittest.TestCase):
    def test_stroke_back_on_its_start_closes(self):
        s, scene = new_session(grid_snap=False)
        s.set_tool(FREEHAND)
        loop(s)
        p = s.pending
        self.assertTrue(p.closed)
        self.assertEqual(tuple(p.ctrl[0]), tuple(p.ctrl[-1]))
        line, closed = p.polyline()
        self.assertTrue(closed)
        self.assertGreater(math.dist(line[0], line[-1]), 1e-6)   # no doubled point
        self.assertIn("closed", s.message)
        s.on_key(VALIDATE)
        self.assertTrue(scene.created[-1]["closed"])

    def test_open_stroke_stays_open(self):
        s, _ = new_session(grid_snap=False)
        s.set_tool(FREEHAND)
        loop(s, end=0.75)
        self.assertFalse(s.pending.closed)
        self.assertFalse(s.pending.polyline()[1])

    def test_saved_line_is_the_stroke_seen(self):
        s, _ = new_session(grid_snap=False)
        s.set_tool(FREEHAND)
        loop(s)
        p = s.pending
        line, _ = p.polyline()
        dense = sp.polyline(p.ctrl, 24)
        worst = max(min(_seg_dist(q, line[i], line[(i + 1) % len(line)]) for i in range(len(line)))
                    for q in dense)
        r = 80.0 / 20.0       # the loop's radius in world units (SCALE 20)
        self.assertLess(worst, 0.01 * r)

    def test_moving_an_end_moves_both(self):
        s, _ = new_session(grid_snap=False)
        s.set_tool(FREEHAND)
        loop(s)
        p = s.pending
        p.move_curve(("e", 0), (5.0, 5.0), list(p.ctrl))
        self.assertEqual(tuple(p.ctrl[0]), (5.0, 5.0))
        self.assertEqual(tuple(p.ctrl[-1]), (5.0, 5.0))


class AutoPathLoop(unittest.TestCase):
    def test_auto_path_back_on_its_start_is_a_closed_curve(self):
        s, scene = new_session(grid_snap=False)
        s.set_tool(CURVE)
        s.settings.curve_auto = True
        loop(s)
        p = s.pending
        self.assertEqual(p.kind, CURVE)
        self.assertTrue(p.closed)
        self.assertGreater(math.dist(p.points[0], p.points[-1]), 1e-6)
        s.on_key(VALIDATE)
        self.assertTrue(scene.created[-1]["closed"])


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _unit(a):
    L = math.sqrt(sum(x * x for x in a))
    return tuple(x / L for x in a)


def _seg_dist(p, a, b):
    ux, uy = b[0] - a[0], b[1] - a[1]
    L2 = ux * ux + uy * uy
    t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) / L2))
    return math.hypot(p[0] - a[0] - t * ux, p[1] - a[1] - t * uy)


if __name__ == "__main__":
    unittest.main()


class FreehandAnchors(unittest.TestCase):
    def test_every_saved_point_has_its_place(self):
        """v0.38.7 (PC test of 0.38.6: the saved Freehand line had one anchor,
        and was laid again from it): each point of the line saved is anchored
        from the stroke, also after a new Segments value."""
        from plasma_dessin.core.surface import UV
        from tests.test_core import Pointer, SCALE, project
        s, scene = new_session(grid_snap=False)
        lf = Lifter()
        lf.set_surface(Field(lambda x, y: 0.0), "field")
        lf.set_frame("+Z")
        scene.lifter = lf
        s.set_tool(FREEHAND)

        def e(x, y):
            w = (x / SCALE, y / SCALE)
            return Pointer((x, y), UV(w, (w[0], w[1], 0.0), (0.0, 0.0, 1.0)), project)
        pts = [(100 + 3 * k, 100 + 40 * math.sin(k / 8.0)) for k in range(60)]
        s.on_move(e(*pts[0]))
        s.on_press(e(*pts[0]))
        for q in pts[1:]:
            s.on_move(e(*q))
        s.on_release(e(*pts[-1]))
        p = s.pending
        line, _ = p.polyline()
        # v0.38.8: one point in 4 and the ends
        self.assertTrue(all(lf.anchor(q) is not None for q in line[::4] + [line[-1]]))
        self.assertTrue(any(lf.anchor(q) is None for q in line))
        p.raw = None            # reopened after W: no stroke left, the anchors of its line
        s.set_segments(p.segments - 3)
        line, _ = s.pending.polyline()
        self.assertTrue(all(lf.anchor(q) is not None for q in line[::4] + [line[-1]]))
