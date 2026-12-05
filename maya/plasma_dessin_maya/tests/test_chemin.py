"""Chemin : courbes ouvertes jointes bout à bout."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import chemin  # noqa: E402


def piece(i, *pts, closed=False):
    return {"id": i, "points": list(pts), "closed": closed}


class Join(unittest.TestCase):
    def test_four_segments_make_a_closed_square(self):
        # Ordre et sens mélangés, comme dessinés à la main avec l'accroche aux points.
        pieces = [piece("b", (4, 0), (4, 3)), piece("a", (0, 0), (2, 0), (4, 0)),
                  piece("d", (0, 0), (0, 3)), piece("c", (0, 3), (4, 3))]
        paths, info = chemin.join(pieces)
        self.assertEqual(len(paths), 1)
        p = paths[0]
        self.assertTrue(p["closed"])
        self.assertEqual(sorted(p["ids"]), ["a", "b", "c", "d"])
        self.assertEqual(len(p["points"]), 5)          # coins + point du milieu de « a », sans doublon
        self.assertEqual(len(set(p["points"])), 5)
        self.assertEqual(info["gaps"], [])
        for q in [(0, 0), (2, 0), (4, 0), (4, 3), (0, 3)]:
            self.assertIn(q, p["points"])
        # Chemin continu : chaque pas suit un bord du carré.
        pts = p["points"] + [p["points"][0]]
        for a, b in zip(pts, pts[1:]):
            self.assertTrue(a[0] == b[0] or a[1] == b[1], (a, b))

    def test_open_chain_reports_gap_and_can_be_forced_closed(self):
        pieces = [piece(1, (0, 0), (5, 0)), piece(2, (5, 0), (5, 5)), piece(3, (5, 5), (0.5, 5))]
        paths, info = chemin.join(pieces)
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0]["closed"])
        self.assertAlmostEqual(info["gaps"][0], ((0.5 ** 2) + 25) ** 0.5)
        self.assertIn("Fermer", chemin.describe(paths, info))
        paths, info = chemin.join(pieces, close=True)
        self.assertTrue(paths[0]["closed"])
        self.assertEqual(info["forced"], 1)

    def test_near_endpoints_join_within_tolerance(self):
        # Courbes Maya presque jointives (0,1 % de la taille) : jointes.
        pieces = [piece(1, (0, 0), (10, 0)), piece(2, (10.01, 0.0), (10, 10)),
                  piece(3, (10, 10), (0, 10)), piece(4, (0, 10), (0.005, 0.01))]
        paths, _ = chemin.join(pieces)
        self.assertEqual(len(paths), 1)
        self.assertTrue(paths[0]["closed"])
        self.assertEqual(len(paths[0]["points"]), 4)

    def test_far_pieces_make_separate_paths(self):
        pieces = [piece(1, (0, 0), (1, 0)), piece(2, (5, 5), (6, 5))]
        paths, info = chemin.join(pieces)
        self.assertEqual(len(paths), 2)
        self.assertEqual(len(info["gaps"]), 2)

    def test_closed_shapes_are_left_alone(self):
        pieces = [piece("c", (0, 0), (1, 0), (1, 1), closed=True), piece("s", (3, 0), (4, 0))]
        paths, info = chemin.join(pieces)
        self.assertEqual(info["kept_closed"], ["c"])
        self.assertEqual([p["ids"] for p in paths], [["s"]])
        self.assertIn("déjà fermée", chemin.describe(paths, info))

    def test_single_open_loop_closes_itself(self):
        # Un trait main levée qui revient sur son départ devient un contour.
        pts = [(0, 0), (3, 0), (3, 3), (0, 3), (0, 0)]
        paths, _ = chemin.join([piece(1, *pts)])
        self.assertTrue(paths[0]["closed"])
        self.assertEqual(len(paths[0]["points"]), 4)

    def test_nothing_to_join(self):
        paths, info = chemin.join([piece(1, (0, 0), (1, 1), (2, 0), closed=True)])
        self.assertEqual(paths, [])
        self.assertIn("Aucune courbe ouverte", chemin.describe(paths, info))


if __name__ == "__main__":
    unittest.main()
