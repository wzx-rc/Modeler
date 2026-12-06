"""v0.25.0 : points des bevels gardés par le Fill, rangées du raccord posées
d'après la coupe du scan (Romain, 6 déc 2026 12 h 50 : « des bevel vertex dans
les angles pour épouser les arrondis », « comment on retopo le gros bevel ? »)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from plasma_dessin.core import assembly, geometry as geo, lignes, section  # noqa: E402
from plasma_dessin.core.surface import TriangleSurface  # noqa: E402


def comp(i, pts, closed=False, guide=False, kind="trace", data=None):
    d = dict(data or {})
    if guide:
        d["role"] = "guide"
    return {"id": i, "type": kind, "closed": closed, "points": [tuple(map(float, p)) for p in pts], "data": d}


def rounded_slab(width=30.0, height=40.0, depth=16.0, radius=1.5, facets=6, bump=None):
    """A slab seen from +Z: flat front and back faces, a rounding of `radius`
    all around each, a flat flank. Triangles; the section across the flank is
    known: flat, 90 degrees over radius * pi / 2, flat, 90 degrees, flat."""
    # profile (distance out from the face border, z), from the front face to the back one
    prof = [(-3.0, depth / 2)]
    for k in range(facets + 1):
        a = 0.5 * math.pi * k / facets
        prof.append((radius * math.sin(a), depth / 2 - radius + radius * math.cos(a)))
    if bump:
        prof += [(radius, bump), (radius - bump, 0.0), (radius, -bump)]
    for k in range(facets + 1):
        a = 0.5 * math.pi * (facets - k) / facets
        prof.append((radius * math.sin(a), -(depth / 2 - radius + radius * math.cos(a))))
    prof.append((-3.0, -depth / 2))
    # the border of the flat face: a rectangle with rounded corners (so the flank turns smoothly)
    w, h, rc = width / 2, height / 2, 4.0
    ring = geo.fillet_polygon([(-w, -h), (w, -h), (w, h), (-w, h)], rc, 8)
    n = len(ring)
    normals = []
    for i in range(n):
        a, b = ring[i - 1], ring[(i + 1) % n]
        t = (b[0] - a[0], b[1] - a[1])
        ln = math.hypot(*t)
        normals.append((t[1] / ln, -t[0] / ln))
    V, T = [], []
    for d, z in prof:
        for (x, y), (nx, ny) in zip(ring, normals):
            V.append((x + nx * d, y + ny * d, z))
    for r in range(len(prof) - 1):
        for i in range(n):
            j = (i + 1) % n
            a, b, c, e = r * n + i, r * n + j, (r + 1) * n + j, (r + 1) * n + i
            T += [(a, b, c), (a, c, e)]
    # caps
    for r, z in ((0, depth / 2), (len(prof) - 1, -depth / 2)):
        centre = len(V)
        V.append((0.0, 0.0, z))
        for i in range(n):
            T.append((centre, r * n + i, r * n + (i + 1) % n))
    return TriangleSurface(V, T, cells=48), ring


class TestBevelVerticesKept(unittest.TestCase):
    """Les points d'un bevel de coin restent des sommets du maillage."""

    def setUp(self):
        sharp = [(0, 0), (30, 0), (30, 40), (0, 40)]
        self.outline = geo.fillet_polyline(sharp, {0: 4.0, 1: 4.0, 2: 4.0, 3: 4.0}, 4, closed=True)
        self.frame = [(10, 15), (20, 15), (20, 25), (10, 25)]

    def arms(self):
        mids = [self.outline[k] for k in (2, 7, 12, 17)]        # middle of each corner arc
        return [comp("a%d" % k, [self.frame[k], mids[k]]) for k in range(4)]

    def test_every_bevel_point_is_a_vertex(self):
        comps = [comp("o", self.outline, True), comp("f", self.frame, True, guide=True, kind="rect")] + self.arms()
        res, why = lignes.fill_lines(comps)
        self.assertIsNotNone(res, why)
        for p in self.outline:
            self.assertTrue(any(math.hypot(v[0] - p[0], v[1] - p[1]) < 1e-6 for v in res.vertices), p)
        self.assertEqual(res.info["lines"]["patches"], 5)
        self.assertGreater(res.info["min_angle"], 30.0)

    def test_the_border_follows_the_arc(self):
        comps = [comp("o", self.outline, True), comp("f", self.frame, True, guide=True, kind="rect")] + self.arms()
        res, _why = lignes.fill_lines(comps)
        loops = assembly.boundary_loops([tuple(f) for f in res.faces])
        self.assertEqual(len(loops), 1)
        # no border edge cuts a corner: every border vertex is on the drawn outline
        o = self.outline
        for i in loops[0]:
            v = res.vertices[i]
            d = min(lignes._proj(v, o[k - 1], o[k])[0] for k in range(len(o)))
            self.assertLess(d, 1e-6)

    def test_a_freehand_stroke_keeps_no_point(self):
        pts = [(x * 0.1, 0.0) for x in range(50)]
        self.assertEqual(lignes.kept_points(comp("s", pts, kind="freehand")), [])
        self.assertEqual(len(lignes.kept_points(comp("s", pts, kind="trace"))), 50)
        self.assertEqual(lignes.kept_points(comp("c", pts, kind="circle"), respect_segments=False), [])

    def test_a_bend_of_a_line_is_not_held_by_support(self):
        # an arm drawn with a bend: the bend is a vertex, not a place for holding loops
        arms = self.arms()
        f, m = arms[0]["points"]
        arms[0]["points"] = [f, ((f[0] + m[0]) / 2 + 0.6, (f[1] + m[1]) / 2 - 0.6), m]
        comps = [comp("o", self.outline, True), comp("f", self.frame, True, guide=True, kind="rect")] + arms
        res, why = lignes.fill_lines(comps, support=0.5)
        self.assertIsNotNone(res, why)
        bend = arms[0]["points"][1]
        self.assertTrue(any(math.hypot(v[0] - bend[0], v[1] - bend[1]) < 1e-6 for v in res.vertices))


class TestSection(unittest.TestCase):
    """La coupe du scan entre deux bords, et ce qu'on y lit."""

    @classmethod
    def setUpClass(cls):
        cls.surf, cls.ring = rounded_slab()

    def path(self, i=3, offset=0.1):
        x, y = self.ring[i]
        a, b = (x, y, 8.0 + offset), (x, y, -8.0 - offset)
        nxt, prv = self.ring[(i + 1) % len(self.ring)], self.ring[i - 1]
        tan = section._unit((nxt[0] - prv[0], nxt[1] - prv[1], 0.0))
        out = section._unit((x, y, 0.0))
        return section.section(self.surf, a, b, tan, out, 0.2, (0, 0, 1), (0, 0, -1))

    def test_the_section_goes_round_to_the_other_face(self):
        p = self.path()
        self.assertIsNotNone(p)
        # two quarter circles of radius 1.5 and a flank of 16 - 3
        self.assertAlmostEqual(p.length, math.pi * 1.5 + 13.0, delta=0.25)
        self.assertAlmostEqual(p.turn[0], 0.0)
        self.assertAlmostEqual(p.turn[-1], 180.0, delta=3.0)
        mid = p.turn_at(p.length / 2)
        self.assertAlmostEqual(mid, 90.0, delta=3.0)

    def test_the_plan_finds_the_two_roundings(self):
        paths = [self.path(i) for i in range(0, len(self.ring), 2)]
        plan = section.plan_rows(paths, 2.0, rounding=4)
        self.assertIsNotNone(plan)
        rounds = [f for f in plan.feats if f[3] == "round"]
        self.assertEqual(len(rounds), 2)
        for u0, u1, turn, _k in rounds:
            self.assertAlmostEqual(turn, 90.0, delta=8.0)
        # the roundings begin on the borders themselves: no extra row there
        self.assertEqual(rounds[0][0], 0.0)
        self.assertEqual(rounds[1][1], 1.0)
        self.assertEqual(plan.parts[1], 4)
        self.assertEqual(plan.parts[-2], 4)

    def test_a_groove_in_the_flank_gets_its_rows(self):
        surf, ring = rounded_slab(bump=1.2)
        paths = []
        for i in range(0, len(ring), 2):
            x, y = ring[i]
            nxt, prv = ring[(i + 1) % len(ring)], ring[i - 1]
            tan = section._unit((nxt[0] - prv[0], nxt[1] - prv[1], 0.0))
            paths.append(section.section(surf, (x, y, 8.1), (x, y, -8.1), tan, section._unit((x, y, 0.0)), 0.2,
                                         (0, 0, 1), (0, 0, -1)))
        plan = section.plan_rows(paths, 2.0, rounding=4)
        signs = [f[2] > 0 for f in plan.feats]
        self.assertEqual(signs, [True, True, False, True, True])      # rounding, groove (in, bottom, out), rounding
        us = section.place_rows(plan, paths[0])
        self.assertEqual(len(us), plan.rows)
        self.assertEqual(us, sorted(us))
        # a row right at the bottom of the groove (z = 0)
        zs = [paths[0].at(u * paths[0].length)[0][2] for u in us]
        self.assertLess(min(abs(z) for z in zs), 0.25)


class TestJoinFollowsTheScan(unittest.TestCase):
    """Thickness sur un scan : les rangées de la bande suivent l'arrondi."""

    @classmethod
    def setUpClass(cls):
        cls.surf, cls.ring = rounded_slab()

    def faces(self, offset=0.1):
        ring = self.ring
        n = len(ring)
        V = [(x, y, 8.0 + offset) for x, y in ring] + [(0.0, 0.0, 8.0 + offset)]
        F = []
        # fans of quads need an even ring: pair the border edges
        for i in range(0, n, 2):
            F.append((n, i, (i + 1) % n, (i + 2) % n))
        k = len(V)
        V += [(x, y, -8.0 - offset) for x, y in ring] + [(0.0, 0.0, -8.0 - offset)]
        for i in range(0, n, 2):
            F.append((k + n, k + (i + 2) % n, k + (i + 1) % n, k + i))
        return V, F

    def test_rows_start_and_end_the_rounding(self):
        V, F = self.faces()
        verts, faces, info = assembly.connect_loops(V, F, surface=self.surf, offset=0.1, rounding=4)
        band = info["bands"][0]
        self.assertIsNotNone(band["shape"])
        self.assertEqual(band["shape"]["failed"], 0)
        rep = assembly.mesh_report(verts, faces)
        self.assertTrue(rep["watertight"])
        self.assertEqual(rep["inconsistent_edges"], 0)
        # new vertices: on the rounding they sit at the offset from the true surface
        worst = 0.0
        for x, y, z in verts[len(V):]:
            if abs(z) > 8.0 - 1.5 + 1e-6:
                # distance out from the border of the flat face
                d = min(lignes._proj((x, y), self.ring[k - 1], self.ring[k])[0] for k in range(len(self.ring)))
                rad = math.hypot(d, abs(z) - 6.5)
                worst = max(worst, abs(rad - 1.6))
        self.assertLess(worst, 0.08)
        # a row where the rounding ends (z = 6.5) and none in the middle of nowhere before it
        zs = sorted(set(round(v[2], 1) for v in verts[len(V):] if v[2] > 0), reverse=True)
        self.assertTrue(any(abs(z - 6.5) < 0.25 for z in zs), zs)

    def test_off_keeps_the_even_rows(self):
        V, F = self.faces()
        verts, faces, info = assembly.connect_loops(V, F, surface=self.surf, offset=0.1, segments=6)
        self.assertIsNone(info["bands"][0]["shape"])
        self.assertEqual(info["bands"][0]["segments"], 6)

    def test_segments_sets_the_total_height(self):
        V, F = self.faces()
        _v, _f, info = assembly.connect_loops(V, F, surface=self.surf, offset=0.1, rounding=3, segments=12)
        self.assertEqual(info["bands"][0]["segments"], 12)

    def test_without_a_scan_nothing_changes(self):
        V, F = self.faces()
        _v, _f, info = assembly.connect_loops(V, F, segments=4, rounding=4)
        self.assertIsNone(info["bands"][0]["shape"])
        self.assertEqual(info["bands"][0]["segments"], 4)


if __name__ == "__main__":
    unittest.main()
