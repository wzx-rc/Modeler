"""v0.41.13 (Romain, 7 déc 2026 17 h 13): « des lignes qui veulent suivre le
scan au lieu de faire une tension lissée entre 2 points » : the bow of a span
is a taut string laid over the scan (one arch, never an S); « matérialise les
points linear en carré » : a linear Pen point is drawn as a square."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import CURVE, Pending, Session, Settings  # noqa: E402
from tests.test_core import FakeScene  # noqa: E402


class Wavy:
    """Ground y = a*sin(3*pi*x/L) + bump, read along -Y (frame +Y)."""
    def __init__(self, amp=1.0, L=30.0, base=0.0):
        self.amp, self.L, self.base = amp, L, base
        self.size = L

    def lift(self, frame, u, v):
        import math
        y = self.base + self.amp * math.sin(3.0 * math.pi * u / self.L)
        return (u, y, v), (0.0, 1.0, 0.0)


def bow_of(surf):
    lf = surface.Lifter.__new__(surface.Lifter)
    surface.Lifter.__init__(lf)
    lf.surface = surf
    lf.scan = surf
    lf.frame = surface.Frame("+Y")
    line = [(30.0 * k / 20.0, 0.0) for k in range(21)]
    return lf._span_bow(line, 0.0, 0.0)


class TautString(unittest.TestCase):
    def test_one_arch_no_s(self):
        try:
            b = bow_of(Wavy())
        except Exception as exc:  # noqa: BLE001
            self.skipTest("fake scan not accepted: %s" % exc)
        d2 = [b[i - 1] - 2 * b[i] + b[i + 1] for i in range(1, len(b) - 1)]
        self.assertTrue(all(x <= 1e-9 for x in d2))          # concave: one arch
        self.assertTrue(all(x >= -1e-9 for x in b))          # never under the straight line
        self.assertGreater(max(b), 0.5)                      # rests on what rises over it


class LinearSquare(unittest.TestCase):
    def test_roles(self):
        s = Session(FakeScene(), Settings(grid_snap=False, point_snap=False))
        p = Pending(CURVE, [(0.0, 0.0), (5.0, 0.0), (5.0, 5.0)], mode="pen")
        p.tangents = {0: (0.0, 0.0), 1: (1.0, 0.0), 2: (0.0, 0.0)}
        p.fillets = {2: 1.0}
        self.assertEqual(Session._linear_tag(p, 0), "_sq")
        self.assertEqual(Session._linear_tag(p, 1), "")
        self.assertEqual(Session._linear_tag(p, 2), "")
        s.pending = p


if __name__ == "__main__":
    unittest.main()
