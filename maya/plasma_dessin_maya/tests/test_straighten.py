"""Tests du redressement hard surface et du plan de dessin."""
import math
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
if len(sys.argv) < 2:
    sys.argv.append(os.path.dirname(HERE))

from plasma_dessin.core import assembly, straighten as st  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, PlaneSurface, fit_plane, heightfield  # noqa: E402


def flatness(points):
    """Écart maximal au plan qui passe au mieux par les points (normale par
    produits vectoriels autour du centre, exacte pour des points coplanaires)."""
    c = tuple(sum(p[i] for p in points) / len(points) for i in range(3))
    best = (0.0, 0.0, 0.0)
    for a in points:
        for b in points:
            n = st._cross(st._sub(a, c), st._sub(b, c))
            if st._dot(n, best) < 0:
                n = st._mul(n, -1.0)
            best = st._add(best, n)
    n = st._unit(best)
    return max(abs(st._dot(st._sub(p, c), n)) for p in points)


def collinearity(points):
    c, u = st._principal(points)
    return max(st._len(st._sub(st._sub(p, c), st._mul(u, st._dot(st._sub(p, c), u)))) for p in points)


def box(n=3, size=2.0, noise=0.02, seed=1):
    """Cube de quads (n x n par face), sommets bruités : un « scan » de boîte."""
    rnd = random.Random(seed)
    verts, index, faces = [], {}, []

    def vid(p):
        key = tuple(round(c, 9) for c in p)
        if key not in index:
            index[key] = len(verts)
            verts.append(p)
        return index[key]
    h = size / 2.0
    for axis in range(3):
        for sign in (-1, 1):
            u, v = [a for a in range(3) if a != axis]
            for i in range(n):
                for j in range(n):
                    quad = []
                    for di, dj in ((0, 0), (1, 0), (1, 1), (0, 1)):
                        p = [0.0, 0.0, 0.0]
                        p[axis] = sign * h
                        p[u] = -h + size * (i + di) / n
                        p[v] = -h + size * (j + dj) / n
                        quad.append(vid(tuple(p)))
                    if sign < 0:
                        quad.reverse()
                    faces.append(tuple(quad))
    verts = [tuple(c + rnd.uniform(-noise, noise) for c in p) for p in verts]
    return verts, faces


class BoxTests(unittest.TestCase):
    def test_noisy_box_becomes_sharp(self):
        verts, faces = box()
        out, info = st.straighten(verts, faces, 0.05)
        self.assertEqual(info["planes"], 6)
        self.assertEqual(info["corners"], 8)
        self.assertLess(info["planarity_after"], 1e-6)
        # Chaque face de la boîte : tous ses sommets sur un même plan.
        for axis in range(3):
            for sign in (-1, 1):
                pts = [out[i] for f in faces for i in f if all(verts[j][axis] * sign > 0.9 for j in f)]
                self.assertLess(flatness(pts), 1e-6)
        rep = assembly.mesh_report(out, faces)
        self.assertTrue(rep["watertight"])
        self.assertGreater(rep["min_angle"], 85)

    def test_moves_stay_small(self):
        verts, faces = box(noise=0.01)
        out, info = st.straighten(verts, faces, 0.05)
        self.assertLess(info["max_move"], 0.05)

    def test_real_crease_kept(self):
        """Un toit à 20° : deux pans, pas un seul plan moyen."""
        verts, faces = [], []
        for i in range(5):
            for j in range(3):
                x, z = i - 2.0, float(j)
                verts.append((x, 1.0 - abs(x) * math.tan(math.radians(20)), z))
        for i in range(4):
            for j in range(2):
                a = i * 3 + j
                faces.append((a, a + 1, a + 4, a + 3))
        out, info = st.straighten(verts, faces, 0.05)
        self.assertEqual(info["planes"], 2)
        self.assertLess(max(math.dist(a, b) for a, b in zip(out, verts)), 1e-6)


class CylinderTests(unittest.TestCase):
    def test_columns_flat_not_merged(self):
        rnd = random.Random(3)
        seg, rows, r = 24, 4, 2.0
        verts = [(r * math.cos(2 * math.pi * k / seg) + rnd.uniform(-0.01, 0.01), 0.5 * j,
                  r * math.sin(2 * math.pi * k / seg) + rnd.uniform(-0.01, 0.01))
                 for j in range(rows + 1) for k in range(seg)]
        faces = [(j * seg + k, j * seg + (k + 1) % seg, (j + 1) * seg + (k + 1) % seg, (j + 1) * seg + k)
                 for j in range(rows) for k in range(seg)]
        out, info = st.straighten(verts, faces, 0.05)
        self.assertEqual(info["planes"], seg)  # une colonne plate par facette
        radii = [math.hypot(p[0], p[2]) for p in out]
        self.assertLess(max(radii) - min(radii), 0.05)
        # Arêtes verticales droites, et chaque colonne plate.
        for k in range(seg):
            col = [out[j * seg + k] for j in range(rows + 1)]
            self.assertLess(collinearity(col), 1e-6)
            nxt = [out[j * seg + (k + 1) % seg] for j in range(rows + 1)]
            self.assertLess(flatness(col + nxt[::-1]), 1e-6)


class DrawnGroupTests(unittest.TestCase):
    def test_exact_group_flattened(self):
        rnd = random.Random(5)
        verts = [(x * 0.5, rnd.uniform(-0.2, 0.2), z * 0.5) for z in range(5) for x in range(5)]
        faces = [(z * 5 + x, z * 5 + x + 1, (z + 1) * 5 + x + 1, (z + 1) * 5 + x) for z in range(4) for x in range(4)]
        out, info = st.straighten(verts, faces, 0.05, groups=[(range(25), True)])
        self.assertEqual(info["drawn_planes"], 1)
        self.assertLess(flatness(out), 1e-6)


class PlaneSurfaceTests(unittest.TestCase):
    def test_fit_tilted_plane_ignores_bump(self):
        tilt = math.radians(3.0)

        def h(x, z):
            bump = 0.5 if (x - 0.3) ** 2 + z ** 2 < 0.04 else 0.0
            return 1.0 + math.tan(tilt) * x + 0.005 * math.sin(7 * x) * math.cos(5 * z) + bump
        surf = heightfield(h, -2, 2, -2, 2, 60, 60)
        plane, info = fit_plane(surf, Frame("+Y"), (0.0, 0.0), 1.0)
        self.assertIsNotNone(plane)
        self.assertLess(info["kept"], info["samples"])  # la bosse est écartée
        angle = math.degrees(math.acos(plane.n[1]))
        self.assertAlmostEqual(angle, 3.0, delta=0.3)
        self.assertAlmostEqual(plane.lift(Frame("+Y"), 0.0, 0.0)[0][1], 1.0, delta=0.02)

    def test_lifter_draws_on_plane(self):
        surf = heightfield(lambda x, z: 0.1 * math.sin(3 * x), -2, 2, -2, 2, 30, 30)
        lf = Lifter(surf, offset=0.05)
        lf.set_plane(PlaneSurface((0, 1.0, 0), (0, 1, 0), 4.0))
        p = lf.to3d((0.7, -0.3))
        self.assertAlmostEqual(p[1], 1.05, places=9)
        hit = lf.surface.ray((0.5, 5.0, 0.5), (0, -1, 0))
        self.assertAlmostEqual(hit[1], 1.0, places=9)
        lf.set_plane(None)
        self.assertIs(lf.surface, surf)
        lf.set_plane(PlaneSurface((0, 1.0, 0), (0, 1, 0), 4.0))
        lf.set_surface(None)
        self.assertIsNone(lf.plane)
        self.assertFalse(lf.active)

    def test_grid_on_plane(self):
        pl = PlaneSurface((1, 2, 3), (0, 0, 1), 4.0)
        for a, b in pl.grid(lines=4):
            self.assertAlmostEqual(a[2], 3.0)
            self.assertAlmostEqual(b[2], 3.0)


class GearTests(unittest.TestCase):
    def test_gear_sharp_and_outside(self):
        import essai_redressement as R
        for r in R.run()[1:]:
            m = r["m"]
            self.assertTrue(m["report"]["watertight"], r["title"])
            self.assertEqual(m["clear"]["inside_vertices"], 0, r["title"])
            self.assertEqual(m["clear"]["inside_edges"], 0, r["title"])
            self.assertLess(m["fold"]["flanc"], 0.5, r["title"])
            self.assertLess(m["fold"]["alesage"], 0.5, r["title"])
            self.assertLess(m["edge"]["flanc"], 0.01, r["title"])
            self.assertLess(m["top"], 0.05, r["title"])
            self.assertLess(m["bottom"], 0.05, r["title"])


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
