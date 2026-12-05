"""v0.20: Classic tool, drawn like SplitIt V2 (core.classic + Session)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from plasma_dessin.core import classic as cl  # noqa: E402
from plasma_dessin.core.session import (  # noqa: E402
    CANCEL, CLASSIC, DELETE, ENTER, REDO, SEGMENT, TRACE, UNDO, VALIDATE, Pointer, Session)
from plasma_dessin.core.surface import Lifter, heightfield  # noqa: E402

S = 20.0   # pixels per scene unit, camera looking down -Y


def bump(x, z):
    return 1.5 * math.exp(-((x - 5.0) ** 2 + (z - 5.0) ** 2) / 6.0)


def proj3(p):
    return (p[0] * S, p[2] * S)


def ev(sx, sy, shift=False, ctrl=False):
    x, z = sx / S, sy / S
    return Pointer((sx, sy), (x, z), lambda q: (q[0] * S, q[1] * S), shift=shift, ctrl=ctrl,
                   ray=((x, 100.0, z), (0.0, -1.0, 0.0)), project3=proj3)


class FakeScene:
    def __init__(self, lifter=None):
        self.lifter = lifter
        self.created = []

    def snap_points(self):
        return []

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)

    def update(self, comp_id, data):
        self.created[int(comp_id[1:])] = data
        return comp_id


def session(scan=False, offset=0.0):
    lf = None
    if scan:
        lf = Lifter(heightfield(bump, 0.0, 10.0, 0.0, 10.0, 40, 40), offset=offset, name="bump")
    s = Session(FakeScene(lf))
    s.set_tool(CLASSIC)
    return s


def click(s, x, y, **kw):
    s.on_move(ev(x, y, **kw))
    s.on_press(ev(x, y, **kw))
    s.on_release(ev(x, y, **kw))


def drag(s, x0, y0, x1, y1, steps=6, **kw):
    s.on_move(ev(x0, y0, **kw))
    s.on_press(ev(x0, y0, **kw))
    for i in range(1, steps + 1):
        s.on_move(ev(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, **kw))
    s.on_release(ev(x1, y1, **kw))


class Curve(unittest.TestCase):
    def test_through_the_points(self):
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 2.0), (3.0, 0.0, 2.0), (4.0, 0.0, 0.0)]
        for i, j in cl.spans(4, False):
            c = cl.span_controls(pts, i, j, False, set())
            line = cl.sample_span(c, cl.SMOOTH, 1e-3)
            self.assertEqual(line[0], pts[i])
            self.assertEqual(line[-1], pts[j])
            self.assertLessEqual(len(line), cl.MAX_SAMPLES + 1)
        # the middle span bulges (it is not the straight chord)
        mid = cl.sample_span(cl.span_controls(pts, 1, 2, False, set()), cl.SMOOTH, 1e-3)
        self.assertGreater(max(q[2] for q in mid), 2.05)

    def test_sharp_corner_breaks_the_tangent(self):
        pts = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 0.0, 2.0)]
        smooth = cl.sample_span(cl.span_controls(pts, 0, 1, False, set()), cl.SMOOTH, 1e-4)
        sharp = cl.sample_span(cl.span_controls(pts, 0, 1, False, {1}), cl.SMOOTH, 1e-4)
        self.assertGreater(max(abs(q[2]) for q in smooth), 0.05)    # rounds toward the next point
        self.assertLess(max(abs(q[2]) for q in sharp), 1e-9)        # straight into the corner

    def test_linear_spacing(self):
        c = cl.span_controls([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], 0, 1, False, set())
        self.assertEqual(len(cl.sample_span(c, cl.LINEAR, 1e-3)), 2)
        self.assertEqual(len(cl.sample_span(c, cl.LINEAR, 1e-3, spacing=0.1)), 11)


class Gestures(unittest.TestCase):
    def test_click_puts_the_point_under_the_cursor(self):
        s = session()
        click(s, 20, 20)
        click(s, 100, 40)
        self.assertEqual(s.classic.c.points, [(1.0, 0.0, 1.0), (5.0, 0.0, 2.0)])
        self.assertIsNone(s.pending)

    def test_drag_a_point_insert_sharp_remove(self):
        s = session()
        for x, y in ((20, 20), (100, 20), (180, 20)):
            click(s, x, y)
        drag(s, 100, 20, 100, 80)                       # the middle point slides
        self.assertEqual(s.classic.c.points[1], (5.0, 0.0, 4.0))
        click(s, 60, 50, ctrl=True)                     # insert in the nearest span
        self.assertEqual(len(s.classic.c.points), 4)
        self.assertEqual(s.classic.c.points[1], (3.0, 0.0, 2.5))
        click(s, 180, 20, shift=True)                   # sharp corner on the last point
        self.assertEqual(s.classic.c.sharp, {3})
        click(s, 180, 20, shift=True)                   # and back
        self.assertEqual(s.classic.c.sharp, set())
        click(s, 60, 50)                                # select the inserted point
        s.on_key(DELETE)
        self.assertEqual(len(s.classic.c.points), 3)
        self.assertEqual(s.classic.c.points[1], (5.0, 0.0, 4.0))

    def test_first_point_closes_unless_dragged(self):
        s = session()
        for x, y in ((20, 20), (100, 20), (100, 100)):
            click(s, x, y)
        drag(s, 20, 20, 23, 22)                         # moved less than 5 px: closes
        self.assertTrue(s.classic.c.closed)
        self.assertEqual(s.classic.c.points[0], (1.0, 0.0, 1.0))
        s2 = session()
        for x, y in ((20, 20), (100, 20), (100, 100)):
            click(s2, x, y)
        drag(s2, 20, 20, 40, 20)                        # further: it moves the point
        self.assertFalse(s2.classic.c.closed)
        self.assertEqual(s2.classic.c.points[0], (2.0, 0.0, 1.0))

    def test_undo_redo_one_step_per_gesture(self):
        s = session()
        click(s, 20, 20)
        click(s, 100, 20)
        drag(s, 100, 20, 100, 60)
        self.assertTrue(s.on_key(UNDO))                 # the move
        self.assertEqual(s.classic.c.points[1], (5.0, 0.0, 1.0))
        self.assertTrue(s.on_key(UNDO))                 # the second point
        self.assertEqual(len(s.classic.c.points), 1)
        self.assertTrue(s.on_key(REDO))
        self.assertTrue(s.on_key(REDO))
        self.assertEqual(s.classic.c.points[1], (5.0, 0.0, 3.0))
        self.assertFalse(s.on_key(REDO))

    def test_esc_clears_and_ctrl_z_brings_it_back(self):
        s = session()
        click(s, 20, 20)
        click(s, 100, 20)
        s.on_key(CANCEL)
        self.assertTrue(s.classic.empty())
        s.on_key(UNDO)
        self.assertEqual(len(s.classic.c.points), 2)

    def test_enter_closes_then_validates(self):
        s = session()
        for x, y in ((20, 20), (100, 20), (100, 100)):
            click(s, x, y)
        s.on_key(ENTER)
        self.assertTrue(s.classic.c.closed)
        self.assertEqual(s.scene.created, [])
        s.on_key(ENTER)
        self.assertEqual(len(s.scene.created), 1)
        self.assertTrue(s.classic.empty())

    def test_click_after_a_closed_loop_starts_the_next_curve(self):
        s = session()
        for x, y in ((20, 20), (100, 20), (100, 100)):
            click(s, x, y)
        click(s, 20, 20)                                 # closes
        click(s, 160, 160)                               # beside it
        self.assertEqual(len(s.scene.created), 1)
        self.assertTrue(s.scene.created[0]["closed"])
        self.assertEqual(s.classic.c.points, [(8.0, 0.0, 8.0)])


class OnTheScan(unittest.TestCase):
    def test_points_and_curve_lie_on_the_scan(self):
        s = session(scan=True, offset=0.0)
        for x, y in ((40, 40), (100, 60), (160, 100), (120, 160)):
            click(s, x, y)
        for p in s.classic.c.points:
            self.assertAlmostEqual(p[1], bump(p[0], p[2]), delta=0.02)   # on the mesh (40 x 40 grid)
        line = s.classic.polyline(s.access)
        self.assertGreater(len(line), 10)
        worst = max(abs(q[1] - bump(q[0], q[2])) for q in line)
        self.assertLess(worst, 0.03)

    def test_offset_lifts_along_the_normal(self):
        s = session(scan=True, offset=0.05)
        click(s, 100, 100)        # top of the bump: the normal is +Y
        click(s, 140, 100)
        line = s.classic.polyline(s.access)
        self.assertAlmostEqual(line[0][1], bump(5.0, 5.0) + 0.05, delta=0.02)

    def test_click_beside_the_scan_does_nothing(self):
        s = session(scan=True)
        click(s, 400, 400)
        self.assertTrue(s.classic.empty())
        self.assertIn("scan", s.message)

    def test_validated_data(self):
        s = session(scan=True, offset=0.01)
        for x, y in ((40, 40), (160, 40), (160, 160), (40, 160)):
            click(s, x, y)
        click(s, 160, 40, shift=True)
        click(s, 40, 40)                                   # close
        s.on_key(VALIDATE)
        d = s.scene.created[0]
        self.assertEqual(d["type"], CLASSIC)
        self.assertTrue(d["closed"])
        self.assertEqual(d["classic"]["sharp"], [1])
        self.assertEqual(len(d["classic"]["points"]), 4)
        self.assertEqual(len(d["points"]), 4 * cl.SPAN_POINTS)    # 8 per span in Curve mode
        self.assertEqual(len(d["points"]), len(d["points3d"]))
        self.assertGreater(len(d["curve3d"]), len(d["points"]))
        for (u, v), q in zip(d["points"], d["points3d"]):
            self.assertAlmostEqual(u, q[0])
            self.assertAlmostEqual(v, q[2])

    def test_linear_keeps_the_clicked_points(self):
        s = session(scan=True)
        s.set_classic_mode(cl.LINEAR)
        for x, y in ((40, 40), (160, 40), (160, 160)):
            click(s, x, y)
        s.on_key(VALIDATE)
        d = s.scene.created[0]
        self.assertEqual(d["classic"]["mode"], cl.LINEAR)
        self.assertEqual(len(d["points"]), 3)
        # but the shown line follows the bump between them
        self.assertGreater(len(d["curve3d"]), 3)


class WithTheOtherTools(unittest.TestCase):
    def test_another_tool_validates_the_contour(self):
        s = session()
        click(s, 20, 20)
        click(s, 100, 20)
        s.set_tool(SEGMENT)
        self.assertEqual(len(s.scene.created), 1)
        self.assertIn("validated", s.message)

    def test_an_unfinished_contour_is_dropped(self):
        s = session()
        click(s, 20, 20)
        s.set_tool(TRACE)
        self.assertEqual(s.scene.created, [])
        self.assertTrue(s.classic.empty())

    def test_edit_again(self):
        s = session()
        for x, y in ((20, 20), (100, 20), (100, 100)):
            click(s, x, y)
        s.on_key(VALIDATE)
        data = s.scene.created[0]
        s.set_tool(SEGMENT)
        self.assertTrue(s.edit("c0", data))
        self.assertEqual(s.tool, CLASSIC)
        self.assertEqual(len(s.classic.c.points), 3)
        drag(s, 100, 100, 140, 100)
        s.on_key(VALIDATE)
        self.assertEqual(s.scene.created[0]["classic"]["points"][2], [7.0, 0.0, 5.0])
        self.assertEqual(s.tool, SEGMENT)                  # back to the tool before

    def test_overlay(self):
        s = session()
        click(s, 20, 20)
        click(s, 100, 20)
        s.on_move(ev(101, 21))
        ov = s.overlay()
        self.assertEqual(len(ov.classic["handles"]), 2)
        self.assertTrue(ov.classic["handles"][1]["hot"])
        self.assertTrue(ov.classic["handles"][0]["first"])
        self.assertGreaterEqual(len(ov.classic["curve"]), 2)
        self.assertIn("Classic", s.hint())


if __name__ == "__main__":
    unittest.main()
