"""v0.41.14 (Romain, 7 déc 2026 17 h 36: « sur scène ouverte le fill path
échoue », relevé etat_maya_scan_1736.json) : a Pen whose inner corner is
rounded (no sharp reflex corner) is cut from the middle of that arc; points of
a tiny rounded point (0.003 cm sides) are one point."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from plasma_dessin.core import assembly, autocut  # noqa: E402

DATA = os.path.join(ROOT, "essais_maya", "tete_traits_live", "etat_maya_scan_1736.json")


class RoundedNotch(unittest.TestCase):
    def comp(self):
        c = json.load(open(DATA, encoding="utf-8"))["composants"][0]
        return {"id": c["id"], "type": c["type"], "closed": True, "points": [tuple(p) for p in c["points"]],
                "data": {}}

    def test_arc_is_a_reflex_corner(self):
        self.assertTrue(autocut.reflex_corners(self.comp()["points"]))

    def test_filled(self):
        for keep in (True, False):
            res = assembly.fill_regions([self.comp()], respect_segments=keep)
            self.assertEqual(res.info.get("flipped", 0), 0)
            self.assertGreater(res.info["min_angle"], 25.0)
            self.assertTrue(all(len(f) == 4 for f in res.faces))

    def test_specks_merged(self):
        c = self.comp()
        out = assembly._no_specks(c)
        self.assertLess(len(out["points"]), len(c["points"]))


if __name__ == "__main__":
    unittest.main()
