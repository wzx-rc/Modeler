"""v0.27.0 : côté du scan choisi par la surface sous le curseur, Segment retiré de la palette."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from plasma_dessin.core import surface  # noqa: E402


class SideFacing(unittest.TestCase):
    def test_axis_closest_to_normal(self):
        self.assertEqual(surface.side_facing((0.0, 0.1, 0.99)), "+Z")
        self.assertEqual(surface.side_facing((0.0, 0.98, 0.2)), "+Y")
        self.assertEqual(surface.side_facing((-0.9, 0.3, 0.1)), "-X")
        self.assertEqual(surface.side_facing((0.1, -0.2, -0.97)), "-Z")

    def test_every_side_is_a_frame(self):
        for n in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            self.assertEqual(surface.Frame(surface.side_facing(n)).name, surface.side_facing(n))


if __name__ == "__main__":
    unittest.main()
