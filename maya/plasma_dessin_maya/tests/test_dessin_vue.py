"""Aspect des nœuds de dessin PLASMA : géométrie lue depuis plasmaData (sans Maya)."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.maya_tool import dessin_vue as V  # noqa: E402


class Prepare(unittest.TestCase):
    def test_ground_drawing(self):
        pr = V.prepare(json.dumps({"type": "circle", "points": [[1, 0], [0, 1], [-1, 0]], "closed": True}))
        self.assertEqual(pr["dots"], [(1, 0.0, 0), (0, 0.0, 1), (-1, 0.0, 0)])
        self.assertEqual(pr["line"], pr["dots"])
        self.assertTrue(pr["closed"])
        self.assertFalse(pr["guide"])

    def test_scan_drawing_uses_draped_line(self):
        d = {"type": "segment", "points": [[0, 0], [2, 0]], "closed": False, "role": "guide",
             "surface": {"points3d": [[0, 1, 0], [2, 1.5, 0]]},
             "draw3d": [[0, 1, 0], [1, 1.4, 0], [2, 1.5, 0]]}
        pr = V.prepare(json.dumps(d))
        self.assertEqual(len(pr["line"]), 3)          # la ligne épouse le scan
        self.assertEqual(pr["dots"], [(0, 1, 0), (2, 1.5, 0)])  # sommets du futur maillage
        self.assertTrue(pr["guide"])
        self.assertTrue(V.style(pr, "dormant")["dashed"])

    def test_bad_data(self):
        self.assertIsNone(V.prepare("pas du json"))
        self.assertIsNone(V.prepare("[1, 2]"))
        self.assertEqual(V.bounds(""), ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)))

    def test_bounds_and_selection_style(self):
        text = json.dumps({"type": "trace", "points": [[0, 0], [10, 5]], "closed": False})
        lo, hi = V.bounds(text)
        self.assertLess(lo[0], 0)
        self.assertGreater(hi[2], 5)
        pr = V.prepare(text)
        lead, dormant = V.style(pr, "lead"), V.style(pr, "dormant")
        self.assertGreater(lead["width"], dormant["width"])
        self.assertNotEqual(lead["color"], dormant["color"])
        self.assertEqual(dormant["color"], V.BORD)


if __name__ == "__main__":
    unittest.main()
