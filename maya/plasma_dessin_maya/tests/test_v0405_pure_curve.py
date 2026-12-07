"""v0.40.5 (Romain, 7 déc 2026 10 h 35): on the scan, the force points (placed,
editable) sit on the mesh; the segmentation points between two of them are
interpolated (a pure line bent by the scan's curvature), never pressed onto
the scan one by one."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import pose3d  # noqa: E402
from plasma_dessin.core import surface as S  # noqa: E402


class Bumpy:
    """A scan whose surface wobbles: pressing each sample on it would zigzag."""
    size = 50.0


class PureCurve(unittest.TestCase):
    def setUp(self):
        self._height = pose3d.height
        self.calls = []

        def height(surface, x, n, reach, front=False):
            self.calls.append(x)
            return -0.2 + 0.15 * math.sin(40.0 * x[0])      # under the line: never hides it
        pose3d.height = height

    def tearDown(self):
        pose3d.height = self._height

    def lifter(self):
        lf = S.Lifter(Bumpy(), offset=0.0, name="scan", frame=S.Frame("+Y"))
        lf.drape_step = lambda: 0.1
        return lf

    def test_between_two_force_points_the_line_is_not_pressed(self):
        lf = self.lifter()
        pts = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0)]
        lf.remember(pts[0], (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        lf.remember(pts[-1], (3.0, 0.0, 0.0), (0.0, 1.0, 0.0))
        line = lf.drape(pts, closed=False)
        self.assertEqual(tuple(line[0]), (0.0, 0.0, 0.0))
        self.assertEqual(tuple(line[-1]), (3.0, 0.0, 0.0))
        # flat normals at both ends, nothing hides it: a straight line, whatever the wobble under it
        self.assertLess(max(abs(q[1]) for q in line), 1e-9)
        self.assertEqual([line[i] for i in line.at], [line[0], line[line.at[1]], line[line.at[2]], line[-1]])

    def test_bent_by_the_normals_at_its_ends(self):
        lf = self.lifter()
        pts = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)]
        a = math.radians(30)
        lf.remember(pts[0], (0.0, 0.0, 0.0), (-math.sin(a), math.cos(a), 0.0))
        lf.remember(pts[-1], (2.0, 0.0, 0.0), (math.sin(a), math.cos(a), 0.0))
        line = lf.drape(pts, closed=False)
        mid = line[len(line) // 2]
        self.assertGreater(mid[1], 0.05)            # it bulges like the scan between them
        turns = []
        for p, q, r in zip(line, line[1:], line[2:]):
            u = [q[k] - p[k] for k in range(3)]
            w = [r[k] - q[k] for k in range(3)]
            c = sum(x * y for x, y in zip(u, w)) / (math.dist(p, q) * math.dist(q, r))
            turns.append(math.degrees(math.acos(max(-1.0, min(1.0, c)))))
        self.assertLess(max(turns), 8.0)             # smooth, no kink


if __name__ == "__main__":
    unittest.main()
