"""Mesh source (scan) : relevé sur le mesh et décalage (sans Maya)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from plasma_dessin.core import fill  # noqa: E402
from plasma_dessin.core import geometry as geo  # noqa: E402
from plasma_dessin.core.surface import (  # noqa: E402
    TOP, Frame, Lifter, TriangleSurface, clearance, heightfield, mesh_edges, mouse_ground)


def plane(x, z):
    return 0.3 * x + 0.1 * z + 2.0


PLANE_N = (lambda n: tuple(c / math.sqrt(sum(k * k for k in n)) for c in n))((-0.3, 1.0, -0.1))


def plane_dist(p):
    """Distance signée d'un point 3D au plan incliné (positive au-dessus)."""
    return (p[1] - plane(p[0], p[2])) / math.sqrt(1 + 0.09 + 0.01)


def bumps(x, z):
    return 0.8 * math.sin(x / 2.5) * math.cos(z / 3.0) + 0.05 * x


class SurfaceTests(unittest.TestCase):
    def test_lift_on_tilted_plane(self):
        s = heightfield(plane, -10, 10, -10, 10, 8, 8)
        q, n = s.lift(TOP, 1.3, -2.7)
        self.assertAlmostEqual(q[1], plane(1.3, -2.7), places=9)
        for a, b in zip(n, PLANE_N):
            self.assertAlmostEqual(a, b, places=9)
        self.assertIsNone(s.lift(TOP, 50, 0))

    def test_offset_along_normal(self):
        s = heightfield(plane, -10, 10, -10, 10, 8, 8)
        lf = Lifter(s, offset=0.25)
        p = lf.to3d((2.0, 3.0))
        self.assertAlmostEqual(plane_dist(p), 0.25, places=9)
        lf.set_offset(0.0)
        self.assertAlmostEqual(plane_dist(lf.to3d((2.0, 3.0))), 0.0, places=9)

    def test_no_surface_is_ground(self):
        lf = Lifter()
        self.assertEqual(lf.to3d((1.5, -2.0)), (1.5, 0.0, -2.0))
        self.assertEqual(lf.missing([(0, 0), (99, 99)]), 0)

    def test_mouse_ray_hits_scan(self):
        s = heightfield(bumps, -10, 10, -10, 10, 40, 40)
        lf = Lifter(s, offset=0.1)
        origin = (-20.0, 25.0, -18.0)
        target = (3.0, bumps(3.0, 2.0), 2.0)
        d = tuple(t - o for t, o in zip(target, origin))
        hit = mouse_ground(lf, origin, d, lambda o, dd: None)
        self.assertLess(geo.dist(hit, (3.0, 2.0)), 0.05)
        # Rayon qui rate le scan : pas de point (pas de chute sur le sol).
        self.assertIsNone(mouse_ground(lf, origin, (-1.0, 0.0, 0.0), lambda o, dd: (0.0, 0.0)))
        # Sans scan : le sol Y = 0 habituel.
        self.assertEqual(mouse_ground(Lifter(), origin, d, lambda o, dd: (7.0, 7.0)), (7.0, 7.0))

    def test_points_outside_keep_neighbour_height(self):
        s = heightfield(plane, -5, 5, -5, 5, 4, 4)
        lf = Lifter(s, offset=0.0)
        pts = lf.lift_all([(4.0, 0.0), (6.0, 0.0)])
        self.assertAlmostEqual(pts[1][1], pts[0][1], places=9)
        self.assertEqual(lf.missing([(4.0, 0.0), (6.0, 0.0)]), 1)

    def test_fill_lifted_above_scan(self):
        s = heightfield(plane, -10, 10, -10, 10, 8, 8)
        lf = Lifter(s, offset=0.2)
        sq = [(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)]
        circle = geo.circle_points((0.0, 0.0), 2.5, 0.0, 20)
        res = fill.fill_components([
            {"id": "a", "type": "rect", "closed": True, "points": sq},
            {"id": "b", "type": "circle", "closed": True, "points": circle,
             "data": {"center": [0, 0], "radius": 2.5, "phase": 0.0, "segments": 20}}])
        verts = lf.lift_all(res.vertices)
        for v in verts:
            self.assertAlmostEqual(plane_dist(v), 0.2, places=9)

    def test_cache_cleared_on_offset_change(self):
        s = heightfield(plane, -10, 10, -10, 10, 8, 8)
        lf = Lifter(s, offset=0.1)
        a = lf.to3d((0.0, 0.0))
        lf.set_offset(0.5)
        b = lf.to3d((0.0, 0.0))
        self.assertAlmostEqual(plane_dist(b) - plane_dist(a), 0.4, places=9)


    def test_drape_follows_scan(self):
        s = heightfield(bumps, -10, 10, -10, 10, 40, 40)
        lf = Lifter(s, offset=0.1)
        line = lf.drape([(-4.0, 0.0), (4.0, 1.0)])
        self.assertGreater(len(line), 50)          # pas de 1/200 de la taille du scan
        self.assertEqual(line[0], lf.to3d((-4.0, 0.0)))
        self.assertEqual(line[-1], lf.to3d((4.0, 1.0)))
        loop = lf.drape([(0, 0), (2, 0), (2, 2)], closed=True)
        self.assertNotEqual(loop[-1], loop[0])     # fermée : pas de doublon du départ
        self.assertEqual(Lifter().drape([(0, 0), (1, 0)]), [(0, 0.0, 0), (1, 0.0, 0)])

    def test_clearance_detects_scan_poking_through(self):
        dome = heightfield(lambda x, z: 2.0 - 0.08 * (x * x + z * z), -10, 10, -10, 10, 40, 40)
        sq = [(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)]
        circle = geo.circle_points((0.0, 0.0), 2.5, 0.0, 12)
        res = fill.fill_components([
            {"id": "a", "type": "rect", "closed": True, "points": sq},
            {"id": "b", "type": "circle", "closed": True, "points": circle,
             "data": {"center": [0, 0], "radius": 2.5, "phase": 0.0, "segments": 12}}])
        edges = mesh_edges(res.faces)
        thin = Lifter(dome, offset=0.01)
        gap, crossed = clearance(thin, res.vertices, thin.lift_all(res.vertices), edges)
        self.assertLess(gap, 0)                 # dôme : les arêtes droites passent sous le scan
        self.assertGreater(crossed, 0)
        thick = Lifter(dome, offset=0.6)
        gap, crossed = clearance(thick, res.vertices, thick.lift_all(res.vertices), edges)
        self.assertGreater(gap, 0)
        self.assertEqual(crossed, 0)



def box(lo, hi):
    """Pavé fermé (12 triangles)."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
         (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 4, 7, 3)]
    tris = [t for a, b, c, d in quads for t in ((a, b, c), (a, c, d))]
    return TriangleSurface(v, tris)


class FrameTests(unittest.TestCase):
    def test_frames_round_trip(self):
        for name in ("+Y", "-Y", "+X", "-X", "+Z", "-Z"):
            f = Frame(name)
            p = f.to3d(1.0, 2.0, 3.0)
            self.assertEqual(f.to2d(p), (1.0, 2.0))
            self.assertEqual(f.depth(p), 3.0 * f.sign)
            self.assertIn(f.uv_cross_w(), (-1.0, 1.0))
        self.assertEqual(Frame("+Y").uv_cross_w(), -1.0)   # (x, z) vu de dessus : faces à aire négative

    def test_lift_each_axis_hits_facing_side(self):
        s = box((-1, -2, -3), (1, 2, 3))
        for name, face in (("+Y", 2), ("-Y", -2), ("+X", 1), ("-X", -1), ("+Z", 3), ("-Z", -3)):
            f = Frame(name)
            q, n = s.lift(f, 0.2, 0.3)
            self.assertAlmostEqual(q[f.k], face, places=9)      # face tournée vers l'observateur
            self.assertAlmostEqual(n[f.k], f.sign, places=9)
            lf = Lifter(s, offset=0.1, frame=f)
            self.assertAlmostEqual(f.depth(lf.to3d((0.2, 0.3))), abs(face) + 0.1, places=9)

    def test_mouse_in_side_frame(self):
        s = box((-1, -2, -3), (1, 2, 3))
        lf = Lifter(s, offset=0.0, frame=Frame("+Z"))
        hit = mouse_ground(lf, (0.5, 0.7, 20.0), (0.0, 0.0, -1.0), lambda o, d: None)
        self.assertEqual(hit, (0.5, 0.7))                       # (u, v) = (x, y) vu de face

    def test_quad_faces_toward_viewer(self):
        from plasma_dessin.core.surface import quad_stats
        s = box((-6, -6, -1), (6, 6, 1))
        sq = [(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)]
        circle = geo.circle_points((0.0, 0.0), 2.5, 0.0, 16)
        res = fill.fill_components([{"id": "a", "type": "rect", "closed": True, "points": sq},
                                    {"id": "b", "type": "circle", "closed": True, "points": circle}])
        f = Frame("+Z")
        lf = Lifter(s, offset=0.1, frame=f)
        v3 = lf.lift_all(res.vertices)
        faces = fill.faces_y_up(res)
        if f.uv_cross_w() > 0:
            faces = [tuple(reversed(fc)) for fc in faces]
        a, b, c = (v3[i] for i in faces[0][:3])
        n = (lambda u, w: (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]))(
            tuple(b[i] - a[i] for i in range(3)), tuple(c[i] - a[i] for i in range(3)))
        self.assertGreater(n[2], 0)                             # normale vers +Z (l'observateur)
        self.assertGreater(quad_stats(v3, res.faces)["min_angle_3d"], 30)



class DrillScanTests(unittest.TestCase):
    """Scan de test type perceuse : dessin dans plusieurs axes, quads au-dessus du scan."""

    def test_drill_cases(self):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import essai_perceuse as E
        for case in E.CASES + E.EXTRA:
            r = E.run_case(*case)
            i = r["info"]
            self.assertEqual(r["res"].info["flipped"], 0, case[0])
            self.assertEqual(i["missing"], 0, case[0])
            self.assertGreater(i["min3d"], 15, case[0])
            # Chaque sommet est devant le scan, à la distance du décalage (le long de la normale).
            fr = r["lifter"].frame
            for p2, p3 in zip(r["res"].vertices, r["v3"]):
                hit = E.SCAN.lift(fr, *p2)
                self.assertGreater(fr.depth(p3) - fr.depth(hit[0]), 0)
        # Le dessus du carter, très courbe, avec peu de quads : le scan passe au-dessus
        # de quelques arêtes et l'outil le signale ; en densité libre, plus aucune.
        self.assertGreater(E.run_case(*E.CASES[3])["info"]["crossed"], 0)
        self.assertEqual(E.run_case(*E.EXTRA[0])["info"]["crossed"], 0)

    def test_obj_round_trip(self):
        import tempfile
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import charger_obj
        import scan_perceuse as SP
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "scan.obj")
            nv, nt = SP.write_obj(path)
            s = charger_obj.load_obj(path)
            self.assertEqual((len(s.v), len(s.t)), (nv, nt))
            self.assertIsNotNone(s.lift(Frame("+Z"), -2.0, 0.0))


if __name__ == "__main__":
    unittest.main()
