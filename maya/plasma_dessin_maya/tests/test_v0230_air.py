"""v0.23.0 : Fill entre des traits posés sur plusieurs plans, sans scan (Romain,
6 déc 2026, carte « Traits dans l'air, sans scan »)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plasma_dessin.core import air, assembly, fill, move  # noqa: E402
from plasma_dessin.core.fermeture import close_open  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, PlaneSurface  # noqa: E402

PLANES = [(0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)]


def line(i, f, n=16, closed=False, kind="trace"):
    return {"id": i, "type": kind, "closed": closed,
            "points3": [f(k / float(n)) for k in range(n + (0 if closed else 1))], "data": {}}


def bump(t):
    return math.sin(math.pi * t)


RECT = {"id": "r", "type": "rect", "closed": True,
        "points3": [(0, 0, 0), (6, 0, 0), (6, 0, 4), (0, 0, 4)], "data": {}}
FRONT = line("f", lambda t: (6 * t, 2 * bump(t), 2.0))
SIDE = line("s", lambda t: (3.0, 2 * bump(t), 4 * t))


def normals_up(v, f, w):
    return all(air._dot(air._cross(air._sub(v[q[1]], v[q[0]]), air._sub(v[q[2]], v[q[0]])), w) > 0 for q in f)


def near(v, p):
    return min(v, key=lambda q: sum((q[i] - p[i]) ** 2 for i in range(3)))


class TestAirFill(unittest.TestCase):
    def assertVec(self, got, want, places=6):
        self.assertEqual(len(got), len(want))
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=places)

    def test_outline_and_two_profiles(self):
        v, f, info, _res = air.fill_3d([RECT, FRONT, SIDE], normals=PLANES)
        self.assertVec(info["air"]["normal"], [0.0, 1.0, 0.0])
        self.assertTrue(all(len(q) == 4 for q in f))
        self.assertTrue(normals_up(v, f, (0.0, 1.0, 0.0)))
        # The top of the profiles is reached, the outline stays on the ground.
        self.assertAlmostEqual(near(v, (3, 2, 2))[1], 2.0, delta=0.05)
        for q in v:
            if q[0] in (0.0, 6.0) or q[2] in (0.0, 4.0):
                self.assertAlmostEqual(q[1], 0.0, places=6)
        self.assertGreater(min(q[1] for q in v), -0.05)

    def test_four_boundary_lines(self):
        comps = [line("a", lambda t: (6 * t, 1.5 * bump(t), 0.0)), line("b", lambda t: (6 * t, 1.5 * bump(t), 4.0)),
                 line("c", lambda t: (0.0, 0.0, 4 * t), 4, kind="segment"),
                 line("d", lambda t: (6.0, 0.0, 4 * t), 4, kind="segment")]
        v, f, info, _res = air.fill_3d(comps, normals=PLANES)
        self.assertAlmostEqual(near(v, (3, 1.5, 2))[1], 1.5, delta=0.05)
        self.assertTrue(normals_up(v, f, tuple(info["air"]["normal"])))
        # The two arches are borders: their vertices are exactly on them.
        for q in v:
            if abs(q[2]) < 1e-9:
                self.assertAlmostEqual(q[1], 1.5 * math.sin(math.pi * q[0] / 6.0), delta=0.02)

    def test_two_crossing_profiles_get_an_outline(self):
        v, f, info, _res = air.fill_3d([FRONT, SIDE], normals=PLANES)
        self.assertVec(info["air"]["normal"], [0.0, 1.0, 0.0])
        self.assertGreater(len(f), 40)
        self.assertAlmostEqual(max(q[1] for q in v), 2.0, delta=0.08)
        self.assertTrue(normals_up(v, f, (0.0, 1.0, 0.0)))

    def test_flat_lines_stay_flat(self):
        v, f, info, res = air.fill_3d([RECT], normals=PLANES)
        self.assertTrue(info["air"]["flat"])
        self.assertTrue(all(abs(q[1]) < 1e-12 for q in v))
        two_d = assembly.fill_regions([{"id": "r", "type": "rect", "closed": True,
                                        "points": [(0, 0), (6, 0), (6, 4), (0, 4)], "data": {}}])
        self.assertEqual(len(f), len(two_d.faces))

    def test_front_plane_lines(self):
        # Lines all on the plane Front Z = 2: the base is that plane, flat.
        comps = [{"id": "q", "type": "rect", "closed": True,
                  "points3": [(0, 0, 2), (4, 0, 2), (4, 3, 2), (0, 3, 2)], "data": {}}]
        v, f, info, _res = air.fill_3d(comps, normals=[(0.0, 0.0, 1.0)])
        self.assertVec(info["air"]["normal"], [0.0, 0.0, 1.0])
        self.assertTrue(all(abs(q[2] - 2.0) < 1e-9 for q in v))
        self.assertTrue(normals_up(v, f, (0.0, 0.0, 1.0)))

    def test_is_flat(self):
        self.assertTrue(air.is_flat([RECT]))
        self.assertFalse(air.is_flat([RECT, FRONT]))

    def test_single_profile_refused(self):
        with self.assertRaises(fill.FillError):
            air.fill_3d([line("s", lambda t: (6 * t, 0.0, 0.0), 4, kind="segment")], normals=PLANES)


class TestLineAcrossAShape(unittest.TestCase):
    def test_line_from_edge_to_edge_is_not_a_border(self):
        rect = {"id": "r", "type": "rect", "closed": True, "points": [(0, 0), (6, 0), (6, 4), (0, 4)], "data": {}}
        across = {"id": "m", "type": "segment", "closed": False, "points": [(0, 2), (6, 2)], "data": {}}
        out, info = close_open([rect, across])
        self.assertIsNone(info)
        res = assembly.fill_regions([rect, across])
        area = sum(abs(fill.signed_area([res.vertices[i] for i in q])) for q in res.faces)
        self.assertAlmostEqual(area, 24.0, places=6)


class TestPlanesInTheAir(unittest.TestCase):
    def test_no_offset_without_scan(self):
        lf = Lifter()
        lf.set_offset(0.3)
        lf.set_frame("+Z")
        lf.set_plane(PlaneSurface((0, 0, 2.0), (0, 0, 1.0)))
        self.assertTrue(lf.air and lf.active)
        self.assertEqual(lf.lift_offset, 0.0)
        self.assertEqual(lf.to3d((1.0, 0.5)), (1.0, 0.5, 2.0))
        self.assertEqual(lf.lift_all([(3.0, 1.0)]), [(3.0, 1.0, 2.0)])

    def test_air_line_moves_with_its_plane(self):
        lf = Lifter()
        lf.set_frame("+Z")
        lf.set_plane(PlaneSurface((0, 0, 2.0), (0, 0, 1.0)))
        data = {"type": "segment", "points": [[0, 1], [6, 1]],
                "surface": {"air": True, "axis": "+Z", "mesh": "", "offset": 0.0,
                            "plane": {"point": [0, 0, 2.0], "normal": [0, 0, 1.0], "size": 10.0},
                            "points3d": [[0, 1, 2], [6, 1, 2]]},
                "draw3d": [[0, 1, 2], [6, 1, 2]]}
        self.assertFalse(move.same_support(data, lf))
        new = move.shift_data(data, (0.0, 0.5, 0.5), rigid=True)
        self.assertEqual(new["surface"]["plane"]["point"], [0.0, 0.5, 2.5])
        self.assertEqual(new["surface"]["plane"]["normal"], [0, 0, 1.0])
        self.assertEqual(new["surface"]["points3d"][0], [0.0, 1.5, 2.5])
        self.assertEqual(new["points"][0], [0.0, 1.5])
        self.assertEqual(Frame("+Z").to2d((0.0, 1.5, 2.5)), (0.0, 1.5))

    def test_flat_plane_on_another_plane_is_not_the_same_support(self):
        lf = Lifter(surface=object(), name="scan")
        lf.set_plane(PlaneSurface((0, 1.0, 0), (0, 1.0, 0)))
        data = {"surface": {"mesh": "scan", "axis": "+Y",
                            "plane": {"point": [0, 2.0, 0], "normal": [0, 1.0, 0], "size": 10.0}}}
        self.assertFalse(move.same_support(data, lf))
        data["surface"]["plane"]["point"] = [0, 1.0, 0]
        self.assertTrue(move.same_support(data, lf))


if __name__ == "__main__":
    unittest.main()


def _height_at(v, f, x, z):
    """Height of the mesh at (x, z), seen from above."""
    for q in f:
        for tri in ((q[0], q[1], q[2]), (q[0], q[2], q[3])):
            a, b, c = (v[i] for i in tri)
            d = (b[2] - c[2]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[2] - c[2])
            if abs(d) < 1e-15:
                continue
            l1 = ((b[2] - c[2]) * (x - c[0]) + (c[0] - b[0]) * (z - c[2])) / d
            l2 = ((c[2] - a[2]) * (x - c[0]) + (a[0] - c[0]) * (z - c[2])) / d
            if min(l1, l2, 1 - l1 - l2) >= -1e-9:
                return l1 * a[1] + l2 * b[1] + (1 - l1 - l2) * c[1]
    return None


class TestLinesThatDisagree(unittest.TestCase):
    """v0.23.1, essai du 6 déc : profil de face monté de 0.5 après le Fill."""

    def raised(self, edited):
        up = line("f", lambda t: (6 * t, 2 * bump(t) + 0.5, 2.0), 24)
        up["data"] = {"edited": edited}
        side = dict(SIDE, data={"edited": 1.0})
        return air.fill_3d([RECT, up, side], normals=PLANES)

    def test_newest_line_wins_without_a_dip(self):
        v, f, info, _ = self.raised(2.0)
        self.assertAlmostEqual(max(p[1] for p in v), 2.5, places=3)
        along = [_height_at(v, f, x / 8.0, 2.0) for x in range(0, 25)]   # x from 0 to 3
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(along, along[1:])), along)
        side = [_height_at(v, f, 3.0, z / 8.0) for z in range(0, 17)]   # z from 0 to 2
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(side, side[1:])), side)
        a = info["air"]
        self.assertAlmostEqual(a["max_gap"], 0.5, places=4)
        self.assertEqual(a["border_lines"], ["r"])
        self.assertIn(["f", "s"], [c["ids"] for c in a["conflicts"]])

    def test_older_line_gives_way(self):
        v, f, info, _ = self.raised(0.5)
        self.assertAlmostEqual(max(p[1] for p in v), 2.0, places=2)
        self.assertIn(["s", "f"], [c["ids"] for c in info["air"]["conflicts"]])

    def test_outline_always_wins(self):
        v, f, _info, _ = self.raised(2.0)
        for p in v:
            if p[0] in (0.0, 6.0) or p[2] in (0.0, 4.0):
                self.assertAlmostEqual(p[1], 0.0, places=9)

    def test_lines_that_agree_are_unchanged(self):
        v, f, info, _ = air.fill_3d([RECT, FRONT, SIDE], normals=PLANES)
        self.assertEqual(info["air"]["conflicts"], [])
        self.assertAlmostEqual(max(p[1] for p in v), 2.0, places=3)

    def test_ranking(self):
        base = air.choose_base([RECT, FRONT, SIDE], PLANES)
        comps = [RECT, dict(FRONT, data={"edited": 1.0}), dict(SIDE, data={"edited": 5.0})]
        v, f, _info, res = air.fill_3d(comps, normals=PLANES)
        rank, border = air.ranking(comps, base, res.vertices, [list(q) for q in res.faces], 7.2)
        self.assertEqual(border, [0])
        self.assertEqual(sorted(rank, key=rank.get), [0, 2, 1])
