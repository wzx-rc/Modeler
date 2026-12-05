"""Tests de l'assemblage : parties emboîtées soudées, raccords 3D (épaisseur)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
if len(sys.argv) < 2:
    sys.argv.append(os.path.dirname(HERE))  # banc_formes lit la racine dans argv

from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, heightfield  # noqa: E402


def circle(i, r, n, c=(0.0, 0.0)):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, 0.0, n),
            "data": {"center": list(c), "radius": r, "phase": 0.0, "segments": n}}


def gear(i, teeth=12, r_root=5.2, r_tip=6.6):
    from banc_formes import gear_pts
    return {"id": i, "type": "trace", "closed": True, "points": gear_pts(teeth, r_root, r_tip), "data": {}}


def lift(res, y, up=True):
    verts = [(x, y, z) for x, z in res.vertices]
    faces = fill.faces_y_up(res)
    if not up:
        faces = [tuple(reversed(f)) for f in faces]
    return verts, faces


class RegionTests(unittest.TestCase):
    def test_nested_chain_gives_two_parts(self):
        parts = assembly.regions([circle("trou", 2, 24), gear("dents"), circle("moyeu", 3.4, 60)])
        self.assertEqual([(o["id"], i["id"]) for o, i in parts], [("dents", "moyeu"), ("moyeu", "trou")])

    def test_separate_pieces(self):
        comps = [circle("a", 3, 24, (-10, 0)), circle("a_in", 1, 12, (-10, 0)),
                 circle("b", 3, 24, (10, 0)), circle("b_in", 1, 12, (10, 0))]
        self.assertEqual(len(assembly.regions(comps)), 2)

    def test_two_children_refused(self):
        comps = [circle("o", 10, 48), circle("i1", 2, 12, (-4, 0)), circle("i2", 2, 12, (4, 0))]
        with self.assertRaises(fill.FillError):
            assembly.regions(comps)

    def test_single_part_same_as_before(self):
        comps = [circle("o", 5, 24), circle("i", 2, 12)]
        a = assembly.fill_regions(comps)
        b = fill.fill_components(comps)
        self.assertEqual(a.vertices, b.vertices)
        self.assertEqual(a.faces, b.faces)


class WeldedPartsTests(unittest.TestCase):
    def check_welded(self, res):
        rep = assembly.mesh_report([(x, 0.0, z) for x, z in res.vertices], res.faces)
        self.assertEqual(rep["quads"], rep["faces"])
        self.assertEqual(rep["pieces"], 1)
        self.assertEqual(rep["nonmanifold_edges"], 0)
        self.assertEqual(rep["inconsistent_edges"], 0)
        # Seuls bords libres : le contour des dents et le trou (pas de fente au moyeu).
        self.assertEqual(len(assembly.boundary_loops(res.faces)), 2)

    def test_gear_hub_bore_respect(self):
        res = assembly.fill_regions([gear("dents"), circle("moyeu", 3.4, 60), circle("trou", 2.2, 30)])
        self.assertEqual(res.info["regions"], 2)
        self.check_welded(res)

    def test_gear_hub_bore_free(self):
        res = assembly.fill_regions([gear("dents"), circle("moyeu", 3.4, 48), circle("trou", 2.2, 24)],
                                    respect_segments=False)
        self.check_welded(res)

    def test_three_parts(self):
        res = assembly.fill_regions([circle("a", 8, 48), circle("b", 6, 48), circle("c", 4, 48),
                                     circle("d", 2, 24)])
        self.assertEqual(res.info["regions"], 3)
        self.check_welded(res)

    def test_fixed_loop_kept_exactly(self):
        pts = geo.circle_points((0, 0), 4, 0.1, 40)
        outer = {"id": "o", "type": "trace", "closed": True, "points": pts, "data": {"fixed": True}}
        res = fill.fill_components([outer, circle("i", 2, 20)], respect_segments=False)
        got = set((round(x, 9), round(z, 9)) for x, z in res.vertices)
        for p in pts:
            self.assertIn((round(p[0], 9), round(p[1], 9)), got)


class ConnectTests(unittest.TestCase):
    def stacked(self):
        res = assembly.fill_regions([circle("o", 5, 32), circle("i", 2, 16)])
        vt, ft = lift(res, 1.0, up=True)
        vb, fb = lift(res, 0.0, up=False)
        k = len(vt)
        return vt + vb, ft + [tuple(i + k for i in f) for f in fb]

    def test_closed_ring(self):
        v, f = self.stacked()
        v, f, info = assembly.connect_loops(v, f, segments=2)
        rep = assembly.mesh_report(v, f)
        self.assertEqual(len(info["bands"]), 2)
        self.assertTrue(rep["watertight"])
        self.assertEqual(rep["inconsistent_edges"], 0)
        self.assertEqual(rep["euler"], 0)  # anneau fermé (genre 1)
        self.assertEqual(rep["quads"], rep["faces"])

    def test_nothing_to_connect(self):
        res = fill.fill_components([circle("o", 5, 32), circle("i", 2, 16)])
        v, f = lift(res, 0.0)
        with self.assertRaises(fill.FillError):
            assembly.connect_loops(v, f)

    def test_weld(self):
        v, f = assembly.weld([(0, 0, 0), (1, 0, 0), (1.000000001, 0, 0)], [(0, 1, 2)])
        self.assertEqual(len(v), 2)
        self.assertEqual(f, [(0, 1, 1)])


class SampleNearTests(unittest.TestCase):
    def test_edge_point_takes_scan_height(self):
        lf = Lifter(heightfield(lambda x, z: 1.0, -2, 2, -2, 2, 8, 8), offset=0.1, frame=Frame("+Y"))
        self.assertIsNone(lf.sample((2.005, 0.0)))
        hit = lf.sample_near((2.005, 0.0))
        self.assertIsNotNone(hit)
        self.assertAlmostEqual(hit[0][1], 1.0, places=6)
        self.assertAlmostEqual(lf.lift_all([(2.005, 0.0)])[0][1], 1.1, places=6)
        self.assertIsNone(lf.sample_near((3.0, 0.0)))


class GearScanTests(unittest.TestCase):
    def test_thick_gear_closed_and_outside(self):
        import essai_engrenage as E
        r = E.assemble(respect=True)
        rep, cl = r["report"], r["clear"]
        self.assertTrue(rep["watertight"])
        self.assertEqual(rep["pieces"], 1)
        self.assertEqual(rep["euler"], 0)
        self.assertEqual(rep["inconsistent_edges"], 0)
        self.assertEqual(rep["quads"], rep["faces"])
        self.assertEqual(cl["inside_vertices"], 0)
        self.assertEqual(cl["inside_edges"], 0)
        self.assertEqual(r["missing"] + r["band"]["missing"], 0)
        self.assertLess(cl["max"], 2 * E.OFFSET)
        self.assertGreater(rep["min_angle"], 15)


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
