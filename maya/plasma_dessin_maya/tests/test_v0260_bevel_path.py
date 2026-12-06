"""v0.26.0 : Bevel Path (Romain, 6 déc 2026 13 h 23 : « il faut des "Bevel Path",
que l'utilisateur peut cliquer ou glisser directement pour identifier comme ça
les courbures »). Un clic sur un arrondi lit ses deux bords tout du long, des
traits en travers aux coins ; Fill en fait les quads, comme un bevel."""
import json
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import assembly, bevel_path as bpm  # noqa: E402
from plasma_dessin.core.session import BEVEL_PATH, CANCEL, Pointer, Session  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter  # noqa: E402
from plasma_dessin.maya_tool import dessin_vue  # noqa: E402
from test_v0250_arrondi import rounded_slab  # noqa: E402

# the slab: face border = 30 x 40 rectangle with corners of radius 4, rounding of
# radius 1.5 from z = 8 (face) to 1.5 out of the border at z = 6.5 (flank)
R = 1.5
_SLAB = None


def slab():
    global _SLAB
    if _SLAB is None:
        _SLAB = rounded_slab(radius=R, facets=8)[0]
    return _SLAB


def front_hit(surf, x, y):
    return surf.ray_hit((x, y, 100.0), (0.0, 0.0, -1.0))


_TRACE = None


def traced():
    global _TRACE
    if _TRACE is None:
        surf = slab()
        p, n = front_hit(surf, 15.0 + 0.9, 0.0)      # on the rounding of the right side
        _TRACE = bpm.trace(surf, p, n, view=(0.0, 0.0, -1.0))
    return _TRACE


def on_rounding(q):
    """Distance from q to the true rounding (a torus at the corners, a cylinder
    along the sides) minus its radius: 0 on it."""
    x, y, z = q
    w, h, rc = 15.0, 20.0, 4.0
    cx, cy = max(-w + rc, min(w - rc, x)), max(-h + rc, min(h - rc, y))
    d = math.hypot(x - cx, y - cy) - rc            # distance out of the face border
    return math.hypot(d, z - 6.5) - R


class TestRead(unittest.TestCase):
    def test_a_click_goes_all_round(self):
        bp = traced()
        self.assertIsNotNone(bp, bpm.trace.why)
        self.assertTrue(bp.closed)
        self.assertAlmostEqual(bp.mean_turn(), 90.0, delta=6.0)
        # the chord of a quarter circle of radius 1.5
        self.assertAlmostEqual(bp.mean_width(), R * math.sqrt(2.0), delta=0.25)
        # the loop goes round the face: about the perimeter of the middle of the rounding
        self.assertGreater(bp.length(), 120.0)

    def test_edges_where_the_curvature_starts_and_ends(self):
        bp = traced()
        for s in bp.stations:
            for q in (s.a, s.b):
                self.assertLess(abs(on_rounding(q)), 0.08)
        # one edge on the face (z = 8), the other on the flank (z = 6.5)
        za = sorted(s.a[2] for s in bp.stations)
        zb = sorted(s.b[2] for s in bp.stations)
        face, flank = (za, zb) if za[len(za) // 2] > zb[len(zb) // 2] else (zb, za)
        self.assertAlmostEqual(face[len(face) // 2], 8.0, delta=0.12)
        self.assertAlmostEqual(flank[len(flank) // 2], 6.5, delta=0.25)

    def test_a_mark_across_where_each_corner_starts_and_ends(self):
        bp = traced()
        self.assertEqual(len(bp.ticks), 8, bp.ticks)
        for a, b in bp.tick_segments():
            # a corner of the face border starts at |x| = 11 or |y| = 16
            near = min(min(abs(abs(q[0]) - 11.0), abs(abs(q[1]) - 16.0)) for q in (a, b))
            self.assertLess(near, 1.5, (a, b))

    def test_nothing_on_a_flat_face(self):
        surf = slab()
        p, n = front_hit(surf, 0.0, 0.0)
        self.assertIsNone(bpm.trace(surf, p, n, view=(0.0, 0.0, -1.0)))
        self.assertTrue(bpm.trace.why)

    def test_a_drag_keeps_its_stretch(self):
        bp = traced()
        surf = slab()
        a = front_hit(surf, 15.9, -8.0)[0]
        b = front_hit(surf, 15.9, 8.0)[0]
        m = front_hit(surf, 15.9, 0.0)[0]
        part = bpm.trim(bp, a, b, m)
        self.assertFalse(part.closed)
        self.assertAlmostEqual(part.length(), 16.0, delta=1.0)
        self.assertIn(0, part.ticks)
        self.assertIn(len(part.stations) - 1, part.ticks)

    def test_round_trip(self):
        bp = traced()
        back = bpm.BevelPath.from_dict(json.loads(json.dumps(bp.to_dict())))
        self.assertEqual(len(back.stations), len(bp.stations))
        self.assertEqual(back.ticks, bp.ticks)
        self.assertEqual(back.closed, bp.closed)


class TestStrip(unittest.TestCase):
    def test_quads_of_the_rounding_like_a_bevel(self):
        bp = traced()
        verts, faces, info = bpm.strip(slab(), bp, rounding=4)
        self.assertEqual(info["segments"], 4)
        self.assertEqual(info["scan_cut"], 0)
        self.assertEqual(len(faces), info["columns"] * 4)        # closed loop
        rep = assembly.mesh_report(verts, faces)
        self.assertEqual(rep["quads"], len(faces))
        self.assertGreater(rep["min_angle"], 45.0)
        worst = max(abs(on_rounding(q)) for q in verts)
        self.assertLess(worst, 0.08)
        # about square along the straight sides
        rows = 5
        i = next(k for k in range(info["columns"]) if abs(verts[k * rows][1]) < 3.0 and verts[k * rows][0] > 14)
        along = math.dist(verts[i * rows + 2], verts[(i + 1) * rows + 2])
        across = math.dist(verts[i * rows + 2], verts[i * rows + 3])
        self.assertAlmostEqual(along / across, 1.0, delta=0.3)

    def test_a_column_on_every_corner_mark(self):
        bp = traced()
        verts, _faces, info = bpm.strip(slab(), bp, rounding=4)
        rows = info["segments"] + 1
        firsts = [verts[k * rows] for k in range(info["columns"])]
        for a, b in bp.tick_segments():
            best = min(min(math.dist(q, a), math.dist(q, b)) for q in firsts)
            self.assertLess(best, 1e-6)

    def test_faces_turn_out(self):
        bp = traced()
        verts, faces, _info = bpm.strip(slab(), bp, rounding=4)
        out = 0
        for f in faces:
            p = [verts[i] for i in f]
            c = [sum(q[k] for q in p) / 4.0 for k in range(3)]
            n = bpm._cross(bpm._sub(p[2], p[0]), bpm._sub(p[3], p[1]))
            e = 1e-3
            grad = [(on_rounding([c[j] + (e if j == k else 0.0) for j in range(3)]) - on_rounding(c)) / e
                    for k in range(3)]
            out += 1 if sum(n[k] * grad[k] for k in range(3)) > 0 else 0
        self.assertEqual(out, len(faces))


# ------------------------------------------------------------ the tool
S = 20.0


def ev(x, y):
    return Pointer((x * S, -y * S), (x, y), lambda q: (q[0] * S, -q[1] * S),
                   ray=((x, y, 100.0), (0.0, 0.0, -1.0)), project3=lambda q: (q[0] * S, -q[1] * S))


class FakeScene:
    def __init__(self, lifter):
        self.lifter = lifter
        self.created = []

    def snap_points(self):
        return []

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)


def session():
    lf = Lifter(slab(), offset=0.1, name="slab", frame=Frame("+Z"))
    s = Session(FakeScene(lf))
    s.set_tool(BEVEL_PATH)
    return s


class TestTool(unittest.TestCase):
    def test_click_makes_a_bevel_path(self):
        s = session()
        s.on_move(ev(15.9, 0.0))
        s.on_press(ev(15.9, 0.0))
        s.on_release(ev(15.9, 0.0))
        self.assertEqual(len(s.scene.created), 1, s.message)
        data = s.scene.created[0]
        self.assertEqual(data["type"], BEVEL_PATH)
        self.assertTrue(data["bevel_path"]["closed"])
        self.assertEqual(len(data["points"]), 4)          # v0.30.0: its force points, the 4 corners
        self.assertIn("closed loop", s.message)
        # drawn as two edges and the marks across
        surf = {"mesh": "slab", "offset": 0.1, "axis": "+Z"}
        pr = dessin_vue.prepare(json.dumps(dict(data, surface=surf)))
        self.assertTrue(pr["closed"])
        self.assertEqual(len(pr["line"]), len(data["bevel_path"]["stations"]))
        # edge b, a mark at each start / end of a turn, then 4 runs + 4 turns on both edges
        self.assertEqual(len(pr["extra"]), 1 + 8 + 16)
        self.assertEqual(pr["dots"], [])                # v0.30.2: corners only while selected
        self.assertEqual(len(pr["handles"]), 4)

    def test_drag_keeps_a_stretch(self):
        s = session()
        s.on_press(ev(15.9, -8.0))
        for k in range(1, 9):
            s.on_move(ev(15.9, -8.0 + 2.0 * k))
        s.on_release(ev(15.9, 8.0))
        self.assertEqual(len(s.scene.created), 1, s.message)
        bp = s.scene.created[0]["bevel_path"]
        self.assertFalse(bp["closed"])

    def test_drag_with_a_still_screen_point(self):
        # a scripted gesture: the ray moves, the screen point given stays at (0, 0)
        s = session()

        def still(x, y):
            return Pointer((0.0, 0.0), (x, y), lambda q: (0.0, 0.0), ray=((x, y, 100.0), (0.0, 0.0, -1.0)))
        s.on_press(still(15.9, -8.0))
        for k in range(1, 9):
            s.on_move(still(15.9, -8.0 + 2.0 * k))
        s.on_release(still(15.9, 8.0))
        self.assertEqual(len(s.scene.created), 1, s.message)
        self.assertFalse(s.scene.created[0]["bevel_path"]["closed"])

    def test_click_on_flat_says_why(self):
        s = session()
        s.on_press(ev(0.0, 0.0))
        s.on_release(ev(0.0, 0.0))
        self.assertEqual(s.scene.created, [])
        self.assertIn("Bevel Path", s.message)

    def test_esc_drops_the_drag(self):
        s = session()
        s.on_press(ev(15.9, -8.0))
        s.on_move(ev(15.9, -4.0))
        self.assertTrue(s.on_key(CANCEL))
        s.on_release(ev(15.9, 0.0))
        self.assertEqual(s.scene.created, [])

    def test_without_a_scan(self):
        s = Session(FakeScene(Lifter()))
        s.set_tool(BEVEL_PATH)
        s.on_press(ev(15.9, 0.0))
        s.on_release(ev(15.9, 0.0))
        self.assertEqual(s.scene.created, [])
        self.assertIn("source mesh", s.message)


if __name__ == "__main__":
    unittest.main()
