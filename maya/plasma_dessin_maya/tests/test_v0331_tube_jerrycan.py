"""v0.33.1 (Romain, 17 h 14 : « Essaie de continuer la longueur du tube » ; essai
Maya de la 0.33.0 : montant manqué selon le clic, angles 36-140° au bout droit,
marche au prolongement). La poignée du jerrycan suivie depuis plusieurs clics."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import assembly  # noqa: E402
from plasma_dessin.core import tube_path as tpm  # noqa: E402

_argv, sys.argv = sys.argv, sys.argv[:1]
try:
    import banc_jerrycan as bj  # noqa: E402
    import banc_tube_path as bt  # noqa: E402
    SURF = bj.load_scan()
except Exception:            # scan or reader missing: skipped
    SURF = None
sys.argv = _argv


@unittest.skipIf(SURF is None, "jerrycan scan not found")
class TestHandle(unittest.TestCase):
    def read(self, x):
        p, n = bt.hit_front(SURF, x, 44.2)
        tp = tpm.trace(SURF, p, n)
        self.assertIsNotNone(tp, tpm.trace.why)
        return tp

    def test_elbow_and_leg_from_any_click(self):
        for x in (5.0, -4.0):
            tp = self.read(x)
            ends = tp.centre_line()
            self.assertLess(ends[0][1], 41.0, x)             # down the left leg
            self.assertLess(ends[-1][0], 9.5, x)             # stops before the junction
            v, f, info = tpm.tube_mesh(tp, around=16)
            rep = assembly.mesh_report(v, f)
            self.assertGreater(rep["min_angle"], 75.0, x)
            self.assertLess(rep["max_angle"], 105.0, x)

    def test_no_swell_at_the_end(self):
        tp = self.read(5.0)
        self.assertLess(tp.cuts[-1].r, 1.2 * tp.radius())
        tp.end = tp.length() + 3.0
        v, f, info = tpm.tube_mesh(tp, around=16)
        rep = assembly.mesh_report(v, f)
        self.assertGreater(rep["min_angle"], 75.0)


if __name__ == "__main__":
    unittest.main()
