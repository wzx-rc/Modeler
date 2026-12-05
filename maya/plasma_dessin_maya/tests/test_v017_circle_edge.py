"""v0.17: Circle by hand from its center (center, radius) or from its edge
(a point of the edge, then the opposite one: the diameter)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core.session import CIRCLE, Pointer, Session, VALIDATE  # noqa: E402

SCALE = 20.0


def project(p):
    return (p[0] * SCALE, p[1] * SCALE)


def ev(x, y):
    """Pointer at the world point (x, z) = (x, y)."""
    return Pointer((x * SCALE, y * SCALE), (x, y), project)


class FakeScene:
    def __init__(self):
        self.created = []

    def snap_points(self):
        return []

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)


def session(mode):
    sc = FakeScene()
    s = Session(sc)
    s.settings.grid_snap = False
    s.settings.point_snap = False
    s.set_tool(CIRCLE) if hasattr(s, "set_tool") else setattr(s, "tool", CIRCLE)
    s.set_circle_from(mode)
    return s, sc


def click(s, x, y):
    s.on_move(ev(x, y))
    s.on_press(ev(x, y))
    s.on_release(ev(x, y))


class CircleFromEdge(unittest.TestCase):
    def test_two_clicks_make_the_diameter(self):
        s, sc = session("edge")
        click(s, 2.0, 1.0)
        p = s.pending
        self.assertEqual(p.kind, CIRCLE)
        self.assertEqual(p.points, [(2.0, 1.0)])
        self.assertIn("opposite", s.hint())
        # Ghost: centered between the first point and the cursor, half the distance.
        s.on_move(ev(8.0, 1.0))
        ov = s.overlay()
        (gc, gr) = ov.ghost_circle
        self.assertAlmostEqual(gc[0], 5.0)
        self.assertAlmostEqual(gr, 3.0)
        self.assertIsNone(ov.center)               # the first point is not a center
        self.assertTrue(ov.cursor_label.startswith("diameter"))
        click(s, 8.0, 1.0)
        self.assertEqual(p.points[0], (5.0, 1.0))      # center in the middle
        self.assertEqual(p.points[1], (2.0, 1.0))      # the first point stays on the rim
        self.assertAlmostEqual(p.radius(), 3.0)
        self.assertIsNone(p.edge)                      # from now on, an ordinary circle
        line, closed = p.polyline()
        self.assertTrue(closed)
        self.assertTrue(any(math.hypot(q[0] - 8.0, q[1] - 1.0) < 1e-9 for q in line))   # both clicks on it
        self.assertTrue(s.on_key(VALIDATE))
        data = sc.created[-1]
        self.assertEqual(data["type"], CIRCLE)
        self.assertAlmostEqual(data["radius"], 3.0)

    def test_click_drag_across(self):
        s, sc = session("edge")
        s.on_move(ev(0.0, 0.0))
        s.on_press(ev(0.0, 0.0))
        for k in range(1, 11):
            s.on_move(ev(0.0, 0.4 * k))
        s.on_release(ev(0.0, 4.0))
        p = s.pending
        self.assertEqual(p.points[0], (0.0, 2.0))
        self.assertAlmostEqual(p.radius(), 2.0)
        self.assertIsNone(p.edge)

    def test_center_mode_unchanged(self):
        s, sc = session("center")
        self.assertIn("center", s.message)
        click(s, 2.0, 1.0)
        click(s, 5.0, 1.0)
        p = s.pending
        self.assertEqual(p.points[0], (2.0, 1.0))
        self.assertAlmostEqual(p.radius(), 3.0)

    def test_editing_after_creation_moves_the_rim_around_the_center(self):
        s, sc = session("edge")
        click(s, 2.0, 1.0)
        click(s, 8.0, 1.0)
        p = s.pending
        # Grab the rim point (index 1) and drag it: the center stays where it is.
        s.on_move(ev(2.0, 1.0))
        s.on_press(ev(2.0, 1.0))
        s.on_move(ev(1.0, 1.0))
        s.on_move(ev(1.0, 1.0))
        s.on_release(ev(1.0, 1.0))
        self.assertEqual(p.points[0], (5.0, 1.0))
        self.assertAlmostEqual(p.radius(), 4.0)


if __name__ == "__main__":
    unittest.main()
