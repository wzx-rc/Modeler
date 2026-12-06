"""v0.32.0 : Tube Path (Romain, 6 déc 2026 16 h 20 : « Pour les cylindre il faut
un composant aussi [...] un click et détection autant avec des coupe end start
qu'on peut ajuster (comme le bevel composant) », carte : « Clic + détection »).
Un clic sur un tube du scan le suit dans les deux sens ; ses coupes de début /
fin et son rayon se glissent ensuite ; Fill en fait un tube de quads."""
import json
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import tube_path as tpm  # noqa: E402
from plasma_dessin.core.session import CANCEL, UNDO, VALIDATE, TUBE_PATH, Pointer, Session  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, TriangleSurface  # noqa: E402
from plasma_dessin.maya_tool import dessin_vue  # noqa: E402


def tube_surface(path, r, n=24, oval=1.0):
    """Triangles of a tube along path [(centre, tangent)]: radius r (r x oval*r)."""
    verts, tris = [], []
    for c, t in path:
        u, v = tpm._basis(t)
        if abs(u[2]) > abs(v[2]):
            u, v = v, u                      # u in the XY plane, v toward Z
        for k in range(n):
            a = 2 * math.pi * k / n
            verts.append(tpm._add(c, tpm._add(tpm._mul(u, r * math.cos(a)), tpm._mul(v, oval * r * math.sin(a)))))
    m = len(path)
    for i in range(m - 1):
        for k in range(n):
            a, b, c, d = i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k
            tris += [(a, b, c), (a, c, d)]
    return TriangleSurface(verts, tris)


def u_path():
    """A handle: 10 straight along X, a quarter bend of radius 3, 5 down."""
    path = [((i * 0.25, 0.0, 0.0), (1.0, 0.0, 0.0)) for i in range(41)]
    for i in range(1, 21):
        a = math.pi / 2 * i / 20
        path.append(((10 + 3 * math.sin(a), -3 + 3 * math.cos(a), 0.0), (math.cos(a), -math.sin(a), 0.0)))
    for i in range(1, 21):
        path.append(((13.0, -3.0 - i * 0.25, 0.0), (0.0, -1.0, 0.0)))
    return path


_U = None


def u_tube():
    global _U
    if _U is None:
        _U = tube_surface(u_path(), 1.0)
    return _U


S = 20.0


def ev(x, y):
    return Pointer((x * S, -y * S), (x, y), lambda q: (q[0] * S, -q[1] * S),
                   ray=((x, y, 100.0), (0.0, 0.0, -1.0)), project3=lambda q: (q[0] * S, -q[1] * S))


class FakeScene:
    def __init__(self, lifter):
        self.lifter = lifter
        self.created = []
        self.updated = []

    def snap_points(self):
        return []

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)

    def update(self, comp_id, data):
        self.updated.append((comp_id, data))


def session():
    lf = Lifter(u_tube(), offset=0.0, name="tube", frame=Frame("+Z"))
    s = Session(FakeScene(lf))
    s.set_tool(TUBE_PATH)
    return s


class TestTrace(unittest.TestCase):
    def test_follows_the_bent_tube(self):
        surf = u_tube()
        p, n = surf.ray_hit((5.0, 10.0, 0.0), (0.0, -1.0, 0.0))
        tp = tpm.trace(surf, p, (0.0, 1.0, 0.0))
        self.assertIsNotNone(tp, tpm.trace.why)
        self.assertFalse(tp.closed)
        self.assertAlmostEqual(tp.radius(), 1.0, delta=0.05)
        self.assertGreater(tp.length(), 16.0)          # the straight part, the bend and the leg
        ends = tp.centre_line()
        self.assertLess(ends[0][0], 1.0)
        self.assertLess(ends[-1][1], -4.0)             # down the leg after the bend
        for c in tp.cuts:                              # on the axis of the tube
            self.assertLess(abs(c.c[2]), 0.05)

    def test_oval_tube_made_round(self):
        # v0.34.0 (Romain 18 h: « il ne faut pas matcher le scan, il faut juste
        # prendre la moyenne et faire que ça reste un tube parfaitement avec le
        # même rayon tout du long »): an oval scan gives a round tube, its mean radius
        path = [((i * 0.25, 0.0, 0.0), (1.0, 0.0, 0.0)) for i in range(61)]
        surf = tube_surface(path, 1.0, oval=1.5)
        p, n = surf.ray_hit((7.0, 0.0, 50.0), (0.0, 0.0, -1.0))
        if n[2] < 0:
            n = tuple(-x for x in n)                   # toward the eye, as the tool does
        tp = tpm.trace(surf, p, n)
        self.assertIsNotNone(tp, tpm.trace.why)
        r = tp.radius()
        self.assertTrue(1.05 < r < 1.45, r)
        v, f, info = tpm.tube_mesh(tp, around=16)
        for q in v:                                    # all on one circle
            self.assertAlmostEqual(math.hypot(q[1], q[2]), r, delta=0.03)

    def test_flat_is_not_a_tube(self):
        flat = TriangleSurface([(-10, -10, 0), (10, -10, 0), (10, 10, 0), (-10, 10, 0)], [(0, 1, 2), (0, 2, 3)])
        self.assertIsNone(tpm.trace(flat, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)))
        self.assertTrue(tpm.trace.why)

    def test_mesh_and_round_trip(self):
        surf = u_tube()
        p, n = surf.ray_hit((5.0, 10.0, 0.0), (0.0, -1.0, 0.0))
        tp = tpm.trace(surf, p, (0.0, 1.0, 0.0))
        tp.start, tp.end, tp.scale = 2.0, 9.0, 1.2
        back = tpm.TubePath.from_dict(json.loads(json.dumps(tp.to_dict())))
        self.assertEqual((back.start, back.end, back.scale), (2.0, 9.0, 1.2))
        v, f, info = tpm.tube_mesh(back, around=8)
        self.assertEqual(info["length"], 7.0)
        self.assertEqual(len(f), (info["rings"] - 1) * 8)
        x0, x1 = back.at(2.0)[0][0], back.at(9.0)[0][0]
        for q in v:
            self.assertAlmostEqual(math.hypot(q[1], q[2]), 1.2, delta=0.06)
            self.assertTrue(x0 - 0.05 <= q[0] <= x1 + 0.05)


class TestTool(unittest.TestCase):
    def test_click_makes_a_tube_path(self):
        s = session()
        s.on_move(ev(5.0, 0.0))
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        self.assertEqual(len(s.scene.created), 1, s.message)
        data = s.scene.created[0]
        self.assertEqual(data["type"], TUBE_PATH)
        self.assertEqual(len(data["points"]), 2)       # centres of its start / end cuts
        self.assertIn("Tube Path", s.message)
        pr = dessin_vue.prepare(json.dumps(dict(data, surface={"mesh": "tube", "offset": 0.0, "axis": "+Z"})))
        self.assertEqual(len(pr["extra"]), 4 + 2)      # 4 lines along the wall, a ring at each end
        self.assertEqual(len(pr["dots"]), 2)

    def test_drag_keeps_a_stretch(self):
        s = session()
        s.on_press(ev(2.0, 0.0))
        for k in range(1, 7):
            s.on_move(ev(2.0 + k, 0.0))
        s.on_release(ev(8.0, 0.0))
        self.assertEqual(len(s.scene.created), 1, s.message)
        tp = s.scene.created[0]["tube_path"]
        self.assertAlmostEqual(tp["end"] - tp["start"], 6.0, delta=0.6)

    def test_click_beside_says_why(self):
        s = session()
        s.on_press(ev(5.0, 6.0))
        s.on_release(ev(5.0, 6.0))
        self.assertEqual(s.scene.created, [])
        self.assertIn("Tube Path", s.message)

    def test_edit_moves_the_cuts_and_the_radius(self):
        s = session()
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        data = s.scene.created[0]
        self.assertTrue(s.edit("c0", data))
        self.assertEqual(s.tool, TUBE_PATH)
        tp = s.tube_edit["tp"]
        a0 = tp.start
        start = tp.at(tp.start)[0]
        # the start cut, dragged to x = 4 along the tube
        s.on_move(ev(start[0], start[1]))
        s.on_press(ev(start[0], start[1]))
        s.on_move(ev(4.0, 0.3))
        s.on_release(ev(4.0, 0.3))
        self.assertAlmostEqual(tp.at(tp.start)[0][0], 4.0, delta=0.15)
        self.assertGreater(tp.start, a0)
        # the radius handle, dragged out to 1.5 x
        h = dict(s._tube_handle_pos())["radius"]
        c = tp.at(0.5 * sum(tp.span()))[0]
        s.on_press(ev(h[0], h[1]))
        far = (c[0] + (h[0] - c[0]) * 1.5, c[1] + (h[1] - c[1]) * 1.5)
        s.on_move(ev(*far))
        s.on_release(ev(*far))
        self.assertAlmostEqual(tp.scale, 1.5, delta=0.05)
        # Ctrl+Z undoes the radius, not the start
        self.assertTrue(s.on_key(UNDO))
        self.assertAlmostEqual(tp.scale, 1.0)
        self.assertGreater(tp.start, a0)
        ov = s.overlay()
        kinds = [k for _l, k in ov.bevel3d]
        self.assertEqual(kinds.count("ring"), 2)
        self.assertIn("trace", kinds)                  # the part read but not kept
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(len(s.scene.updated), 1)
        saved = s.scene.updated[0][1]["tube_path"]
        self.assertAlmostEqual(saved["start"], tp.start, places=4)
        self.assertIsNone(s.editing)

    def test_edit_unchanged_and_esc(self):
        s = session()
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        data = s.scene.created[0]
        s.edit("c0", data)
        s.on_key(VALIDATE)
        self.assertEqual(s.scene.updated, [])
        self.assertIn("unchanged", s.message)
        s.edit("c0", data)
        self.assertTrue(s.on_key(CANCEL))
        self.assertIsNone(s.tube_edit)

    def test_without_a_scan(self):
        s = Session(FakeScene(Lifter()))
        s.set_tool(TUBE_PATH)
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        self.assertEqual(s.scene.created, [])
        self.assertIn("source mesh", s.message)


class TestFixes0321(unittest.TestCase):
    def test_tube_edit_ctrl_z_is_routed(self):
        # the Maya layer sends Ctrl+Z to the session while a Tube Path has moves to undo
        s = session()
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        s.edit("c0", s.scene.created[0])
        tp = s.tube_edit["tp"]
        h = dict(s._tube_handle_pos())["end"]
        s.on_press(ev(h[0], h[1]))
        s.on_move(ev(h[0], h[1] + 2.0))                 # up the leg of the U
        s.on_release(ev(h[0], h[1] + 2.0))
        self.assertTrue(s.tube_edit["undo"])
        e1 = tp.end
        self.assertTrue(s.on_key(UNDO))
        self.assertGreater(tp.end, e1)

    def test_end_carried_on_past_the_read_part(self):
        # v0.33.0 (Romain, 17 h 14: « continuer la longueur du tube »)
        s = session()
        s.on_press(ev(5.0, 0.0))
        s.on_release(ev(5.0, 0.0))
        s.edit("c0", s.scene.created[0])
        tp = s.tube_edit["tp"]
        L = tp.length()
        h = dict(s._tube_handle_pos())["end"]          # bottom of the leg of the U
        s.on_press(ev(h[0], h[1]))
        s.on_move(ev(h[0], h[1] - 3.0))
        s.on_release(ev(h[0], h[1] - 3.0))
        self.assertAlmostEqual(tp.end, L + 3.0, delta=0.3)
        self.assertIn("carried on straight", s.message)
        c, ax, r = tp.at(tp.end)
        self.assertAlmostEqual(c[0], 13.0, delta=0.1)   # straight on down the leg
        v, f, info = tpm.tube_mesh(tp, around=8)
        self.assertLess(min(q[1] for q in v), h[1] - 2.5)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertGreater(s.scene.updated[0][1]["tube_path"]["end"], L + 2.5)


if __name__ == "__main__":
    unittest.main()
