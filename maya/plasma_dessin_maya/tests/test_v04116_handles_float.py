"""v0.41.16 (Romain, 7 déc 2026 18 h 23, relevé etat_maya_scan_1823.json: « les
tangents aussi essaie de snap le scan », « elles doivent pas se casser et
rester sur le même axe »): the Pen handle pulled kept the place on the scan read
under the mouse; both handles of a point now float at its depth."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import CURVE, Pending, Session, Settings  # noqa: E402
from tests.test_core import FakeScene  # noqa: E402


class FakeLifter:
    def __init__(self):
        self.frame = surface.Frame("+Y")
        self.scan = object()
        self.plane = None
        self.anchors = {}
        self.floats = {}

    def anchor(self, p):
        return self.anchors.get((round(p[0], 6), round(p[1], 6)))

    def unanchor(self, p):
        self.anchors.pop((round(p[0], 6), round(p[1], 6)), None)

    def float_at(self, p, w):
        self.floats[(round(p[0], 6), round(p[1], 6))] = w


class HandlesFloat(unittest.TestCase):
    def test_pulled_handle_floats_like_its_twin(self):
        scene = FakeScene()
        lf = FakeLifter()
        scene.lifter = lf
        s = Session(scene, Settings(grid_snap=False, point_snap=False))
        p = Pending(CURVE, [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0)], mode="pen")
        p.tangents = {0: (0.0, 0.0), 1: (2.0, 1.0), 2: (0.0, 0.0)}
        # the point on the scan at depth 3, the pulled handle read on the scan at depth 12
        lf.anchors[(5.0, 0.0)] = ((5.0, 3.0, 0.0), (0.0, 1.0, 0.0))
        lf.anchors[(7.0, 1.0)] = ((7.0, 12.0, 1.0), (0.0, 1.0, 0.0))
        s._float_handles(p)
        self.assertIsNone(lf.anchor((7.0, 1.0)))
        w = lf.frame.coord((5.0, 3.0, 0.0))
        self.assertAlmostEqual(lf.floats[(7.0, 1.0)], w)
        self.assertAlmostEqual(lf.floats[(3.0, -1.0)], w)

    def test_lifter_forget(self):
        lf = surface.Lifter()
        lf.remember((1.0, 2.0), (1.0, 5.0, 2.0), (0.0, 1.0, 0.0))
        self.assertIsNotNone(lf._anchors)
        lf.unanchor((1.0, 2.0))
        self.assertNotIn(surface._akey((1.0, 2.0)), lf._anchors)


class OnlyForcePoints(unittest.TestCase):
    """Relevé 1827: a point of the line with a stale place on the scan (read
    behind the edge of a plate) pulled the line 20 cm away."""
    def test_stale_place_of_a_line_point_dropped(self):
        scene = FakeScene()
        lf = FakeLifter()
        lf.follow_scan = True
        lf.place_near = lambda q, near: None
        scene.lifter = lf
        s = Session(scene, Settings(grid_snap=False, point_snap=False))
        p = Pending(CURVE, [(0.0, 0.0), (6.0, 0.0), (6.0, 6.0)], segments=6, mode="pen", closed=True)
        p.tangents = {i: (0.0, 0.0) for i in range(3)}
        for q in p.points:
            lf.anchors[(round(q[0], 6), round(q[1], 6))] = ((q[0], 1.0, q[1]), (0.0, 1.0, 0.0))
        line = p.polyline()[0]
        mid = next(q for q in line if all(abs(q[0] - a[0]) + abs(q[1] - a[1]) > 1e-6 for a in p.points))
        lf.anchors[(round(mid[0], 6), round(mid[1], 6))] = ((mid[0], -20.0, mid[1]), (0.0, 1.0, 0.0))
        s._only_force_anchors(p, lf)
        self.assertIsNone(lf.anchor(mid))
        self.assertTrue(all(lf.anchor(q) is not None for q in p.points))


class FilletMarks(unittest.TestCase):
    def test_only_the_arcs(self):
        p = Pending(CURVE, [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)], segments=4, mode="pen", closed=True)
        p.tangents = {i: (0.0, 0.0) for i in range(4)}
        self.assertEqual(p.fillet_marks(), [])
        p.fillets = {1: 2.0}
        p.fillet_segs = {}
        marks = p.fillet_marks()
        line = p.polyline()[0]
        self.assertTrue(marks)
        self.assertLess(len(marks), len(line))
        for i in marks:                      # every marked point is near the rounded corner
            self.assertLess(abs(line[i][0] - 10.0) + abs(line[i][1]), 4.5)


if __name__ == "__main__":
    unittest.main()
