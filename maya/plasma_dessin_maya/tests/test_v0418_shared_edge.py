"""v0.41.8 (Romain, 7 déc 2026 15 h 45): with a tool lit, a click on a point of
a kept drawing starts the new drawing there (it does not open the other one);
an open line whose two ends sit on a closed shape draws its neighbour: both
are filled as one welded mesh, the shared edge with the same vertices."""
import math
import os
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import air, assembly, mitoyen  # noqa: E402
from plasma_dessin.core.session import CURVE, VALIDATE, Pending, Session, Settings  # noqa: E402
from tests.test_v0403_edit_mode import GroundScene, click, pen  # noqa: E402
from tests.test_v0408_even_scan_fill import C, OFF, R, sphere_hit  # noqa: E402


def line(points, closed, seg=6):
    p = Pending(CURVE, list(points), segments=seg, mode="pen", closed=closed)
    p.tangents = {i: (0.0, 0.0) for i in range(len(points))}
    if closed:
        p.straight = {0}
    return p.polyline()[0]


SQ = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]


def square():
    return {"id": "a", "type": "curve", "closed": True, "points": line(SQ, True)}


def opened(cid, pts, seg=6):
    return {"id": cid, "type": "curve", "closed": False, "points": line(pts, False, seg)}


def report(res):
    V, F = res.vertices, res.faces
    ec = Counter(tuple(sorted((f[k], f[(k + 1) % len(f)]))) for f in F for k in range(len(f)))
    tj = 0
    for (a, b), n in ec.items():
        if n != 1:
            continue
        ax, ay = V[a]
        bx, by = V[b]
        ll = (bx - ax) ** 2 + (by - ay) ** 2
        for i, v in enumerate(V):
            if i in (a, b):
                continue
            t = ((v[0] - ax) * (bx - ax) + (v[1] - ay) * (by - ay)) / ll
            if 0.01 < t < 0.99 and abs((v[0] - ax) * (by - ay) - (v[1] - ay) * (bx - ax)) / math.sqrt(ll) < 1e-6:
                tj += 1
    return {"quads": all(len(f) == 4 for f in F), "t": tj, "over": sum(1 for n in ec.values() if n > 2),
            "edges": ec}


def session():
    scene = GroundScene()
    s = Session(scene, Settings(grid_snap=False, point_snap=True, edit_after_draw=True))
    s.begin_edit = lambda cid: s.edit(cid, scene.created[int(cid[1:])])
    return s, scene


class ChainFromAKeptDrawing(unittest.TestCase):
    def test_click_on_its_point_starts_the_new_one(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40), (240, 200), (40, 200)), close=True)
        self.assertEqual(s.editing, "c0")
        s.draw_with(CURVE)
        s.set_curve_mode("pen")
        self.assertIsNone(s.editing)
        self.assertTrue(s.drawing)
        click(s, 241, 41)                          # on a point of the first drawing
        self.assertIsNone(s.editing)               # not opened for editing
        self.assertEqual(len(s.pending.points), 1)
        self.assertEqual(s.pending.refs[0][0], "c0")
        self.assertEqual(tuple(s.pending.points[0]), (12.0, 2.0))
        click(s, 330, 120)
        click(s, 239, 201)
        self.assertEqual(s.pending.refs[2][0], "c0")
        s.on_key(VALIDATE)
        self.assertEqual(len(scene.created), 2)
        self.assertFalse(scene.created[1].get("closed"))
        comps = [dict(c, id="c%d" % i) for i, c in enumerate(scene.created)]
        res = assembly.fill_regions(comps)
        self.assertEqual(res.info.get("shared"), 1)
        self.assertEqual(report(res)["t"], 0)

    def test_a_lit_tool_never_opens_the_drawing_under_the_click(self):
        s, scene = session()
        pen(s, ((40, 40), (240, 40), (240, 200), (40, 200)), close=True)
        s._pick_saved = lambda ev: "c0"            # in Maya the click is on its line
        s.draw_with(CURVE)
        s.set_curve_mode("pen")
        click(s, 140, 41)
        self.assertIsNone(s.editing)
        self.assertEqual(len(s.pending.points), 1)
        s.on_key(VALIDATE)                         # one point: nothing kept
        s.draw_off()
        click(s, 140, 41)                          # no tool lit: it is edited
        self.assertEqual(s.editing, "c0")


class SharedEdge(unittest.TestCase):
    def check(self, comps, shared=1, **kw):
        res = assembly.fill_regions(comps, **kw)
        r = report(res)
        self.assertEqual(res.info.get("shared"), shared)
        self.assertTrue(r["quads"])
        self.assertEqual(r["t"], 0)
        self.assertEqual(r["over"], 0)
        self.assertEqual(res.info["flipped"], 0)
        return res, r

    def test_triangle_under_a_square(self):
        res, r = self.check([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)])])
        V = res.vertices
        on = [e for e, n in r["edges"].items() if abs(V[e[0]][1]) < 1e-9 and abs(V[e[1]][1]) < 1e-9]
        self.assertEqual(len(on), 6)                               # the square's 6 segments, no more
        self.assertTrue(all(r["edges"][e] == 2 for e in on))       # each welded: a quad on either side
        self.assertTrue(any(v[1] < -3.0 for v in V))
        xs = sorted(round(v[0], 6) for v in V if abs(v[1]) < 1e-9)
        self.assertEqual(xs, sorted(round(10.0 * k / 6, 6) for k in range(7)))

    def test_without_keep_segments_too(self):
        self.check([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)])], respect_segments=False)

    def test_relaxed(self):
        res, _r = self.check([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)])], relax=True)
        self.assertTrue(res.info.get("relaxed"))

    def test_ends_between_two_points(self):
        res, _r = self.check([square(), opened("b", [(2.3, 0.0), (5.0, -6.0), (7.4, 0.0)])])
        keys = {(round(v[0], 6), round(v[1], 6)) for v in res.vertices}
        self.assertIn((2.3, 0.0), keys)
        self.assertIn((7.4, 0.0), keys)

    def test_ends_near_the_shape_are_put_on_it(self):
        self.check([square(), opened("b", [(0.1, -0.1), (5.0, -6.0), (9.9, 0.1)])])

    def test_odd_count(self):
        self.check([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)], seg=5)])

    def test_round_a_corner(self):
        self.check([square(), opened("b", [(10.0, 5.0), (17.0, 5.0), (17.0, 17.0), (5.0, 17.0), (5.0, 10.0)])])

    def test_two_neighbours(self):
        self.check([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)]),
                    opened("d", [(10.0, 0.0), (16.0, 5.0), (10.0, 10.0)])], shared=2)

    def test_neighbour_of_a_neighbour(self):
        self.check([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)]),
                    opened("c", [(5.0, -6.0), (14.0, -6.0), (10.0, 0.0)])], shared=2)

    def test_on_a_circle(self):
        circ = [(5 + 5 * math.cos(2 * math.pi * k / 24), 5 + 5 * math.sin(2 * math.pi * k / 24)) for k in range(24)]
        self.check([{"id": "o", "type": "circle", "closed": True, "points": circ},
                    opened("b", [circ[0], (16.0, 5.0), (14.0, 12.0), circ[4]])])

    def test_line_inside_stays_a_force_line(self):
        comps = [square(), opened("b", [(0.0, 5.0), (10.0, 5.0)])]
        self.assertEqual(mitoyen.chain(comps), [])
        res = assembly.fill_regions(comps)
        self.assertIsNone(res.info.get("shared"))

    def test_open_lines_alone_unchanged(self):
        comps = [opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)]), opened("c", [(0.0, 0.0), (10.0, 0.0)])]
        self.assertEqual(mitoyen.chain(comps), [])


class NeighbourNotSelected(unittest.TestCase):
    """Only the open line is selected: the shape it closes on comes as context,
    the line's side alone is filled, with the shape's points on the shared edge."""

    def test_only_the_new_side(self):
        host = square()
        ghost = dict(host, data={"context": True})
        ln = opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)])
        res = assembly.fill_regions([ln, ghost])
        self.assertEqual(res.info.get("shared"), 1)
        self.assertTrue(all(v[1] <= 1e-9 for v in res.vertices))          # nothing of the square
        xs = sorted(round(v[0], 6) for v in res.vertices if abs(v[1]) < 1e-9)
        self.assertEqual(xs, sorted(round(10.0 * k / 6, 6) for k in range(7)))
        self.assertEqual(len({i for f in res.faces for i in f}), len(res.vertices))

    def test_ends_between_two_points_go_to_its_points(self):
        # the square already meshed on its own points: the line's ends that land
        # between two of them move to the nearest, no vertex added on its edge
        ghost = dict(square(), data={"context": True})
        ln = opened("b", [(2.3, 0.0), (5.0, -6.0), (7.4, 0.0)])
        res = assembly.fill_regions([ln, ghost])
        xs = sorted(round(v[0], 6) for v in res.vertices if abs(v[1]) < 1e-9)
        self.assertEqual(xs, [round(10.0 * k / 6, 6) for k in (1, 2, 3, 4)])
        self.assertEqual(report(res)["t"], 0)

    def test_context_far_away_is_ignored(self):
        far = dict(square(), id="far", data={"context": True})
        far["points"] = [(p[0] + 50.0, p[1]) for p in far["points"]]
        res = assembly.fill_regions([square(), far])
        self.assertTrue(all(v[0] <= 10.0 + 1e-9 for v in res.vertices))

    def test_neighbour_of_a_neighbour_alone(self):
        # the square and its triangle filled before: the third line alone takes
        # both as context, only its own faces come out, on the triangle's points
        sq = dict(square(), data={"context": True})
        b = dict(opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)]), data={"context": True})
        c = opened("c", [(5.0, -6.0), (14.0, -6.0), (10.0, 0.0)])
        self.assertEqual([h["id"] for h in mitoyen.hosts_of([c], [square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)])])],
                         ["b", "a"])
        res = assembly.fill_regions([c, sq, b])
        self.assertEqual(res.info.get("shared"), 1)
        both = assembly.fill_regions([square(), opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)]), c])
        keys = {(round(v[0], 6), round(v[1], 6)) for v in both.vertices}
        mine = {(round(v[0], 6), round(v[1], 6)) for v in res.vertices}
        self.assertTrue(mine <= keys)                          # same vertices as the whole
        self.assertTrue(all(v[1] <= 1e-9 for v in res.vertices))
        self.assertLess(len(res.faces), len(both.faces) - 150)

    def test_hosts_found_in_3d(self):
        host = dict(square(), points3=[(p[0], 1.0, p[1]) for p in square()["points"]])
        other = dict(host, id="z", points3=[(p[0] + 40.0, 1.0, p[1]) for p in square()["points"]])
        ln = opened("b", [(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)])
        ln["points3"] = [(p[0], 1.05, p[1]) for p in ln["points"]]
        self.assertEqual([h["id"] for h in mitoyen.hosts_of([ln], [other, host])], ["a"])


class SnapKeepsItsPlace(unittest.TestCase):
    def test_point_of_a_drawing_seen_from_another_frame(self):
        from plasma_dessin.core import surface
        from tests.test_v0408_even_scan_fill import sphere_hit as _h  # noqa: F401
        lf = surface.Lifter()
        lf.scan = object()          # on a scan, any
        lf.plane = None
        data = {"surface": {"offset": 0.3, "points3d": [(0.0, 1.3, 0.0), (1.0, 1.3, 0.0), (2.0, 1.3, 0.0)],
                            "anchors3d": [[0.0, 1.0, 0.0, 0.0, 1.0, 0.0], None, [2.0, 1.0, 0.0, 0.0, 1.0, 0.0]]}}
        pts = [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)]
        out = lf.anchored(data, pts)
        self.assertEqual(out[0].p3, (0.0, 1.0, 0.0))
        self.assertEqual(out[2].n, (0.0, 1.0, 0.0))
        self.assertAlmostEqual(out[1].p3[1], 1.0)          # line point brought down by the offset
        self.assertEqual(tuple(out[1]), (1.0, 0.0))


class SharedEdgeOnTheScan(unittest.TestCase):
    def test_welded_and_on_the_lines(self):
        def on_sphere(u, v):
            d = (u, v, 1.0)
            n = math.sqrt(sum(x * x for x in d))
            return tuple(C[i] + (R + OFF) * d[i] / n for i in range(3))
        k = 0.03
        host = [on_sphere(k * p[0] - 0.15, k * p[1] - 0.15) for p in line(SQ, True)]
        nb = [on_sphere(k * p[0] - 0.15, k * p[1] - 0.15) for p in line([(0.0, 0.0), (5.0, -6.0), (10.0, 0.0)], False)]
        c3 = [{"id": "a", "type": "curve", "closed": True, "points3": host, "data": {}},
              {"id": "b", "type": "curve", "closed": False, "points3": nb, "data": {}}]
        v3, faces, info, res = air.fill_on_scan(c3, sphere_hit, OFF)
        self.assertEqual(info.get("shared"), 1)
        ec = Counter(tuple(sorted((f[i], f[(i + 1) % 4]))) for f in faces for i in range(4))
        self.assertEqual(max(ec.values()), 2)
        # the points of the shared edge are vertices of the mesh, where the line is
        for p in host[:7]:
            self.assertLess(min(math.dist(p, v) for v in v3), 1e-6)
        for v in v3:
            self.assertAlmostEqual(math.dist(v, C), R + OFF, delta=0.02)


if __name__ == "__main__":
    unittest.main()
