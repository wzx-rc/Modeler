"""v0.41.0 (Romain, 7 déc 2026 12 h 44, carte « dessin tout en 3D, sans aucun
axe ») : WZX Retopo, a drawing on the scan is no longer kept seen from an axis
of the world: a free frame (the view of the first click), then its own plane
when a Pen is saved, so a line can go round a shape."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import CURVE, Pending  # noqa: E402
from plasma_dessin.core.surface import UV, Frame  # noqa: E402
from tests.test_v0403_edit_mode import session  # noqa: E402

R = 10.0


def sphere(n=24, m=48):
    v, t = [], []
    for i in range(n + 1):
        th = math.pi * i / n
        for j in range(m):
            ph = 2 * math.pi * j / m
            v.append((R * math.sin(th) * math.cos(ph), R * math.cos(th), R * math.sin(th) * math.sin(ph)))
    for i in range(n):
        for j in range(m):
            a, b = i * m + j, i * m + (j + 1) % m
            c, d = a + m, b + m
            t += [(a, c, b), (b, c, d)]
    return surface.TriangleSurface(v, t, cells=48)


class FreeFrame(unittest.TestCase):
    def test_axis_frames_unchanged(self):
        f = Frame("-X")
        self.assertEqual(f.to3d(1, 2, 3), (3, 2, 1))
        self.assertEqual(f.to2d((1, 2, 3)), (3, 2))
        self.assertEqual(f.coord((1, 2, 3)), 1)
        self.assertEqual(f.depth((1, 2, 3)), -1)

    def test_free_frame_round_trip(self):
        f = Frame(Frame.free_name((0.3, 0.4, 0.85)))
        p = (1.5, -2.0, 7.0)
        u, v = f.to2d(p)
        q = f.to3d(u, v, f.coord(p))
        for a, b in zip(p, q):
            self.assertAlmostEqual(a, b, places=9)
        self.assertEqual(Frame(f.name).name, f.name)
        self.assertAlmostEqual(f.depth(p), sum(a * b for a, b in zip(p, f.w())), places=9)

    def test_scan_seen_from_any_direction(self):
        surf = sphere()
        w = (0.5, 0.3, 0.81)
        f = Frame(Frame.free_name(w))
        hit = surf.lift(f, 0.0, 0.0)          # the centre of the view: the front of the sphere
        self.assertIsNotNone(hit)
        p, n = hit
        wu = f.w()
        self.assertGreater(sum(p[i] * wu[i] for i in range(3)), 0.95 * R)
        self.assertGreater(sum(n[i] * wu[i] for i in range(3)), 0.9)

    def test_lifter_on_a_free_frame(self):
        lf = surface.Lifter(sphere(), offset=0.3, name="s", frame=Frame(Frame.free_name((0.0, 0.6, 0.8))))
        p3 = lf.to3d((2.0, 1.0))
        self.assertAlmostEqual(math.dist(p3, (0, 0, 0)), R + 0.3, delta=0.2)


class OwnPlane(unittest.TestCase):
    def ring_session(self):
        s, scene = session(own_plane=True)
        view = Frame(Frame.free_name((0.0, 0.0, 1.0)))       # seen from the front
        lf = surface.Lifter(sphere(), offset=0.3, name="s", frame=view)
        lf.drape_step = lambda: 0.5
        scene.lifter = lf
        s.access.lifter = lf
        # a ring round the sphere (its equator, tilted 20 deg): seen from the front, a flat line
        pts, tan = [], {}
        tilt = math.radians(20)
        for k in range(8):
            a = 2 * math.pi * k / 8
            x, z = math.cos(a), math.sin(a)
            y = z * math.sin(tilt)
            z = z * math.cos(tilt)
            p3 = (R * x, R * y, R * z)
            pts.append(UV(view.to2d(p3), p3, (x, y, z)))
        p = Pending(CURVE, pts, closed=True, mode="pen", segments=6)
        p.tangents = {0: (0.0, 1.0)}
        return s, lf, p

    def test_ring_goes_into_its_own_plane(self):
        s, lf, p = self.ring_session()
        old_e = lf.frame.e1, lf.frame.e2
        t3 = tuple(old_e[0][i] * 0.0 + old_e[1][i] * 1.0 for i in range(3))
        self.assertTrue(s._refit_frame(p))
        w = lf.frame.w()
        self.assertGreater(abs(w[1]), 0.9)          # the plane of the ring, not the view
        # seen in its own plane, the ring is round: every point at R from the centre
        for q in p.points:
            self.assertAlmostEqual(math.hypot(q[0], q[1]), R, delta=0.5)
        # the points keep their anchors on the scan
        for q in p.points:
            self.assertIsNotNone(lf.anchor(q))
        # the handle turned with the frame: same 3D vector, seen in the new plane
        t = p.tangents[0]
        nt = tuple(lf.frame.e1[i] * t[0] + lf.frame.e2[i] * t[1] for i in range(3))
        dot_w = sum(t3[i] * w[i] for i in range(3))
        proj = tuple(t3[i] - dot_w * w[i] for i in range(3))
        for a, b in zip(nt, proj):
            self.assertAlmostEqual(a, b, places=6)

    def test_flat_in_view_is_kept(self):
        s, scene = session(own_plane=True)
        view = Frame(Frame.free_name((0.0, 0.0, 1.0)))
        lf = surface.Lifter(sphere(), offset=0.3, name="s", frame=view)
        scene.lifter = lf
        s.access.lifter = lf
        pts = []
        for k in range(6):
            a = 2 * math.pi * k / 6
            x, y = 0.3 * math.cos(a), 0.3 * math.sin(a)
            z = math.sqrt(1 - x * x - y * y)
            p3 = (R * x, R * y, R * z)
            pts.append(UV(view.to2d(p3), p3, (x, y, z)))
        p = Pending(CURVE, pts, closed=True, mode="pen")
        name = lf.frame.name
        self.assertFalse(s._refit_frame(p))
        self.assertEqual(lf.frame.name, name)

    def test_saved_in_its_own_plane(self):
        from plasma_dessin.core.session import VALIDATE
        s, lf, p = self.ring_session()
        s.set_tool(CURVE)
        s.drawing = True
        s.pending = p
        self.assertTrue(s.on_key(VALIDATE))
        self.assertGreater(abs(lf.frame.w()[1]), 0.9)
        data = s.scene.created[-1]
        self.assertEqual(len(data["points"]) > 8, True)

if __name__ == "__main__":
    unittest.main()


class FarSide(unittest.TestCase):
    def test_offset_never_into_the_scan(self):
        from plasma_dessin.core.pose3d import offset_vector
        n = (0.0, 0.0, -1.0)                       # far side of the sphere
        v = offset_vector((0.0, 0.0, 1.0), n, 0.3)
        self.assertAlmostEqual(v[2], -0.3, places=9)
        v = offset_vector((0.0, 0.0, 1.0), (0.0, 0.0, 1.0), 0.3)   # facing the eye: along the sight
        self.assertAlmostEqual(v[2], 0.3, places=9)

    def test_ring_laid_round_the_sphere(self):
        t = OwnPlane()
        s, lf, p = t.ring_session()
        lf.view = ((0.0, 0.0, 60.0), (0.0, 0.0, -1.0), False)
        s._refit_frame(p)
        line = lf.drape(p.points, True) if hasattr(lf, "drape") else None
        self.assertIsNotNone(line)
        for q in line:
            self.assertGreater(math.dist(q, (0, 0, 0)), R - 0.05)    # never inside
            self.assertLess(math.dist(q, (0, 0, 0)), R + 3.0)


class RoundedPointOnTheScan(unittest.TestCase):
    """v0.41.1 (Romain, 7 déc 13 h 50, sphère lue) : the line of a Pen went
    10.6 cm off the sphere on both sides of a rounded point (its arc had no
    place on the scan). Replayed from the reading of his scene."""
    PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "essais_maya", "tete_traits_live", "etat_maya_sphere_1350.json")

    def test_line_stays_on_the_sphere(self):
        import json
        from plasma_dessin.core.session import Session, Settings, pending_from_data
        from tests.test_core import FakeScene
        if not os.path.exists(self.PATH):
            self.skipTest("reading not in the repository")
        d = json.load(open(self.PATH, encoding="utf-8"))
        data = list(d["donnees"].values())[0]
        c, r = d["sphere"]["centre"], d["sphere"]["rayon"]
        global R
        old_r, R = R, r
        try:
            surf = sphere(64, 128)
        finally:
            R = old_r
        surf.v = [tuple(p[i] + c[i] for i in range(3)) for p in surf.v]
        surf.lo = [min(p[i] for p in surf.v) for i in range(3)]
        surf.hi = [max(p[i] for p in surf.v) for i in range(3)]
        lf = surface.Lifter(surf, offset=0.3, name="s", frame=Frame(data["surface"]["axis"]))
        cam = d["camera"]
        lf.view = (tuple(cam["eye"]), tuple(cam["viewDirection"]), False)
        lf.remember_data(data)
        scene = FakeScene()
        scene.lifter = lf
        s = Session(scene, Settings(grid_snap=False, point_snap=False, edit_after_draw=True, own_plane=True))
        s.access.lifter = lf
        p = pending_from_data(data)[0]
        self.assertTrue(p.fillets)
        s._anchor_derived(p)
        line = lf.drape(p.polyline()[0], True)
        h = [math.dist(q, c) - r for q in line]
        self.assertLess(max(h), 1.5)
        self.assertGreater(min(h), 0.0)


class FollowScan(unittest.TestCase):
    """v0.41.3 (Romain, 7 déc 14 h 07-14 h 10: « Un Bevel point détruit le reste
    de la courbe », « Le path ne suit pas du tout »): WZX Retopo lays the line
    where the Fill puts its border. Replayed from the readings of his scene."""
    DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "essais_maya", "tete_traits_live")

    def replay(self, name, which):
        import json
        from plasma_dessin.core.session import Session, Settings, pending_from_data
        from tests.test_core import FakeScene
        path = os.path.join(self.DIR, name)
        if not os.path.exists(path):
            self.skipTest("reading not in the repository")
        d = json.load(open(path, encoding="utf-8"))
        data = list(d["dessins"].values())[which]
        c, r = d["sphere"]["centre"], d["sphere"]["rayon"]
        global R
        old_r, R = R, r
        try:
            surf = sphere(64, 128)
        finally:
            R = old_r
        surf.v = [tuple(p[i] + c[i] for i in range(3)) for p in surf.v]
        surf.lo = [min(p[i] for p in surf.v) for i in range(3)]
        surf.hi = [max(p[i] for p in surf.v) for i in range(3)]
        lf = surface.Lifter(surf, offset=0.3, name="s", frame=Frame(data["surface"]["axis"]))
        lf.follow_scan = True
        force = [tuple(q) for q in data["curve"]["points"]]
        for q, a in zip(data["points"], data["surface"]["anchors3d"]):
            if a and any(abs(q[0] - f[0]) < 1e-6 and abs(q[1] - f[1]) < 1e-6 for f in force):
                lf.remember(tuple(q), a[:3], a[3:6])
        scene = FakeScene()
        scene.lifter = lf
        s = Session(scene, Settings(grid_snap=False, point_snap=False, edit_after_draw=True, own_plane=True))
        s.access.lifter = lf
        p = pending_from_data(data)[0]
        s._anchor_derived(p)
        pol = p.polyline()[0]
        line = lf.drape(pol, True)
        return [math.dist(q, c) - r for q in line], line, pol

    def test_rounded_point_keeps_the_rest(self):
        h, line, pol = self.replay("etat_maya_sphere_1408.json", 0)
        self.assertGreater(min(h), 0.0)
        # v0.41.13: a taut string, it spans the dip the rounded corner's path
        # makes over the sphere (it was pressed into it)
        self.assertLess(max(h), 1.5)

    def test_straight_spans_follow(self):
        h, line, pol = self.replay("etat_maya_sphere_1416.json", 1)
        self.assertGreater(min(h), 0.0)
        self.assertLess(max(h), 1.0)
