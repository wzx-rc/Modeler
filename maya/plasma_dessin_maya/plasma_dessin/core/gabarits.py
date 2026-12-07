"""Gabarits du Fill (v0.40.1) : les découpages que l'IA avait choisis sur le banc
« Algo vs IA » (5 déc 2026), devenus des règles.

Romain, 7 déc 2026 9 h 12 (capture : un rectangle arrondi rempli en anneaux
vers le centre, à côté de la planche « Rectangle bevel 4 seul » de l'IA) :
« c'est pas possible de mettre en algo les réponses IA qu'on avait faites sur
des sample img ? ça ne peut pas s'encoder en règle ? »

Premier gabarit : la boîte arrondie seule. Un contour convexe fait de 4 côtés
droits et de 4 arcs (rectangle à coins arrondis, Pen aux coins arrondis, même
penché ou en losange) :

    coin = 3 patchs autour d'un sommet à 3 arêtes au milieu de l'arc
    côté = une bande entre deux coins
    cœur = une grille

Les points du contour sont gardés (des points peuvent s'ajouter sur ses
segments). Rend None quand le contour n'est pas de cette famille : le Fill
d'avant prend la main.
"""
import math

from .fill import FillResult, _relax, is_guide, quality, signed_area

STRAIGHT_DEG = 2.5          # a vertex turning less is on a straight side
CORNER_MIN, CORNER_MAX = 45.0, 135.0
RELAX = 0                   # the Coons grids are already even


def _dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _seg(a, b, n):
    return [_lerp(a, b, k / float(n)) for k in range(n + 1)]


def _plen(path):
    return sum(_dist(path[i], path[i + 1]) for i in range(len(path) - 1))


def _along(path, n):
    """Open polyline resampled to n equal steps along its length."""
    total = _plen(path)
    if total <= 1e-15:
        return [path[0]] * (n + 1)
    out, acc, i = [tuple(path[0])], 0.0, 0
    for k in range(1, n):
        want = total * k / float(n)
        while i < len(path) - 2 and acc + _dist(path[i], path[i + 1]) < want:
            acc += _dist(path[i], path[i + 1])
            i += 1
        L = _dist(path[i], path[i + 1]) or 1.0
        out.append(_lerp(path[i], path[i + 1], (want - acc) / L))
    out.append(tuple(path[-1]))
    return out


def _refine(path, n):
    """Open polyline -> n segments, every point of it kept: the longest pieces
    get the extra points first."""
    m = len(path) - 1
    if n <= m:
        return [tuple(p) for p in path]
    lengths = [_dist(path[i], path[i + 1]) for i in range(m)]
    counts = [1] * m
    while sum(counts) < n:
        k = max(range(m), key=lambda q: (lengths[q] / counts[q], -q))
        counts[k] += 1
    out = [tuple(path[0])]
    for i in range(m):
        out.extend(_seg(path[i], path[i + 1], counts[i])[1:])
    return out


class _Mesh:
    def __init__(self, tol):
        self.v, self.f, self._grid, self.tol = [], [], {}, tol

    def vid(self, p):
        cell = self.tol * 4
        kx, ky = int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in self._grid.get((kx + dx, ky + dy), ()):
                    if _dist(self.v[i], p) < self.tol:
                        return i
        i = len(self.v)
        self.v.append((float(p[0]), float(p[1])))
        self._grid.setdefault((kx, ky), []).append(i)
        return i

    def quad(self, a, b, c, d):
        ids = [self.vid(p) for p in (a, b, c, d)]
        if len(set(ids)) == 4:
            self.f.append(tuple(ids))


def _patch(mesh, B, R, T, L):
    """Coons grid: B bottom (left to right), T top (left to right), L / R sides
    (bottom to top); |B| == |T|, |L| == |R|."""
    n, m = len(B) - 1, len(L) - 1

    def prm(path):
        acc = [0.0]
        for i in range(1, len(path)):
            acc.append(acc[-1] + _dist(path[i - 1], path[i]))
        tot = acc[-1] or 1.0
        return [a / tot for a in acc]
    uB, uT, vL, vR = prm(B), prm(T), prm(L), prm(R)
    G = []
    for r in range(m + 1):
        row = []
        for j in range(n + 1):
            u, v = j / float(n), r / float(m)
            for _ in range(4):
                u = (1 - v) * uB[j] + v * uT[j]
                v = (1 - u) * vL[r] + u * vR[r]
            if r == 0:
                p = B[j]
            elif r == m:
                p = T[j]
            elif j == 0:
                p = L[r]
            elif j == n:
                p = R[r]
            else:
                p = tuple((1 - v) * B[j][k] + v * T[j][k] + (1 - u) * L[r][k] + u * R[r][k]
                          - ((1 - u) * (1 - v) * B[0][k] + u * (1 - v) * B[n][k]
                             + (1 - u) * v * T[0][k] + u * v * T[n][k]) for k in (0, 1))
            row.append(p)
        G.append(row)
    for r in range(m):
        for j in range(n):
            mesh.quad(G[r][j], G[r][j + 1], G[r + 1][j + 1], G[r + 1][j])


def _round_corner(mesh, Q, arc, q):
    """Convex rounded corner (arc of 2k segments) tied to the inner point Q:
    3 patches (k x k, q x k, k x q), a 3-edge vertex in the middle."""
    k = (len(arc) - 1) // 2
    a0, ak, a2k = arc[0], arc[k], arc[-1]
    t = k / float(k + q)
    m1, m2, c = _lerp(Q, a0, t), _lerp(Q, a2k, t), _lerp(Q, ak, t)
    _patch(mesh, _seg(Q, m1, k), _seg(m1, c, k), _seg(m2, c, k), _seg(Q, m2, k))
    _patch(mesh, _seg(m1, a0, q), list(arc[:k + 1]), _seg(c, ak, q), _seg(m1, c, k))
    _patch(mesh, _seg(m2, a2k, q), list(arc[k:])[::-1], _seg(c, ak, q), _seg(m2, c, k))


def _turns(loop):
    n = len(loop)
    out = []
    for i in range(n):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        out.append(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])))
    return out


def _cross_lines(p, d, q, e):
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-12:
        return None
    t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
    return (p[0] + d[0] * t, p[1] + d[1] * t)


def rounded_box(loop):
    """The 4 arcs (lists of points, CCW) and 4 sides of a rounded box, or None.
    loop: closed, counter-clockwise, no repeated point. The sides are the 4
    longest straight runs; between two of them, an arc turning 45-135 degrees
    made of shorter segments."""
    n = len(loop)
    if n < 8:
        return None
    turns = _turns(loop)
    if min(turns) < -STRAIGHT_DEG:
        return None                        # not convex
    # straight runs: edges (i, i + 1) joined at vertices that do not turn
    starts = [i for i in range(n) if turns[i] > STRAIGHT_DEG]
    if len(starts) < 4:
        return None
    runs = []
    for j, i0 in enumerate(starts):
        i1 = starts[(j + 1) % len(starts)]
        path, i = [loop[i0]], i0
        while i != i1:
            i = (i + 1) % n
            path.append(loop[i])
        runs.append((i0, i1, path))
    best = sorted(range(len(runs)), key=lambda r: -_plen(runs[r][2]))[:4]
    best.sort()
    sides = [runs[r][2] for r in best]
    arcs = []
    for k in range(4):
        r0, r1 = best[k], best[(k + 1) % 4]
        a, i = runs[r0][1], runs[r0][1]
        arc = [loop[a]]
        while i != runs[r1][0]:
            i = (i + 1) % n
            arc.append(loop[i])
        if len(arc) < 2:
            return None                    # a sharp corner: the block grid does it
        total = sum(turns[(a + t) % n] for t in range(len(arc)))
        if not CORNER_MIN <= total <= CORNER_MAX:
            return None
        chord = max(_dist(arc[t], arc[t + 1]) for t in range(len(arc) - 1))
        if chord * 1.5 > min(_plen(sides[k]), _plen(sides[(k + 1) % 4])):
            return None                    # the "sides" are no longer than the arc's pieces
        arcs.append(arc)
    # arcs[k] lies between sides[k] and sides[k + 1]: renumber so that corner c
    # sits between sides[c - 1] and sides[c]
    arcs = arcs[-1:] + arcs[:-1]
    return arcs, sides


def fill_rounded_box(components, rings=0, respect_segments=True, density=None):
    """Gabarit « boîte arrondie seule » (FillResult), or None."""
    comps = [c for c in components if len(c.get("points") or ()) >= 2]
    if len(comps) != 1 or not comps[0].get("closed") or is_guide(comps[0]):
        return None
    loop = []
    for p in comps[0]["points"]:
        p = (float(p[0]), float(p[1]))
        if not loop or _dist(p, loop[-1]) > 1e-9:
            loop.append(p)
    if len(loop) > 1 and _dist(loop[0], loop[-1]) <= 1e-9:
        loop.pop()
    if signed_area(loop) < 0:
        loop.reverse()
    found = rounded_box(loop)
    if found is None:
        return None
    arcs, sides = found
    perim = _plen(loop + loop[:1])
    # Every corner the same even number of segments (the bands between two
    # corners have the same depth on both ends): points added on the arcs.
    s = max(len(a) - 1 for a in arcs)
    s += s % 2
    s = max(s, 2)
    arcs = [_refine(a, s) for a in arcs]
    k = s // 2
    q = max(1, int(rings)) if rings else 1
    # Virtual sharp corners P and the inner points Q (P + the two tangent lengths).
    P, Q = [], []
    for c in range(4):
        before, after = sides[c - 1], sides[c]
        d1 = (before[-1][0] - before[0][0], before[-1][1] - before[0][1])
        d2 = (after[-1][0] - after[0][0], after[-1][1] - after[0][1])
        x = _cross_lines(arcs[c][0], d1, arcs[c][-1], d2)
        if x is None:
            return None
        P.append(x)
        Q.append((arcs[c][0][0] + arcs[c][-1][0] - x[0], arcs[c][0][1] + arcs[c][-1][1] - x[1]))
    if signed_area(Q) <= 0:
        return None
    # Quad size: the arcs' segments, or the wanted density along the outline.
    arc_seg = sum(_plen(a) for a in arcs) / (4.0 * s)
    # Auto: about 40 quads around, never smaller than the arcs' segments (the
    # rows of the corners then run along the sides, like holding loops).
    h = perim / float(density) if density else max(arc_seg, perim / 40.0)
    h = max(h, 1e-9)
    counts = []
    for c in (0, 1):
        L = 0.5 * (_plen(sides[c]) + _plen(sides[c + 2]))
        need = max(len(sides[c]) - 1, len(sides[c + 2]) - 1) if respect_segments else 1
        counts.append(max(1, need, int(round(L / h))))
    nx, ny = counts
    tol = 1e-6 * max(perim, 1e-9)
    mesh = _Mesh(tol)
    for c in range(4):
        _round_corner(mesh, Q[c], arcs[c], q)
    kq = k + q
    for c in range(4):
        n = nx if c % 2 == 0 else ny
        c2 = (c + 1) % 4
        side = _refine(sides[c], n) if respect_segments else _along(sides[c], n)
        if len(side) - 1 != n:
            return None
        _patch(mesh, _seg(Q[c], Q[c2], n), _seg(Q[c2], arcs[c2][0], kq), side, _seg(Q[c], arcs[c][-1], kq))
    _patch(mesh, _seg(Q[0], Q[1], nx), _seg(Q[1], Q[2], ny), _seg(Q[3], Q[2], nx), _seg(Q[0], Q[3], ny))
    verts, faces = mesh.v, mesh.f
    # faces counter-clockwise, edges shared by two faces at most
    faces = [f if signed_area([verts[i] for i in f]) > 0 else f[::-1] for f in faces]
    edges = {}
    for f in faces:
        for j in range(4):
            e = (min(f[j], f[(j + 1) % 4]), max(f[j], f[(j + 1) % 4]))
            edges[e] = edges.get(e, 0) + 1
    if any(v > 2 for v in edges.values()):
        return None
    border = {i for e, v in edges.items() if v == 1 for i in e}
    verts = list(verts) if RELAX <= 0 else _relax(list(verts), faces, border, RELAX)
    res = FillResult(verts, faces, len(loop), q, {})
    info = quality(res)
    if info.get("flipped"):
        return None
    info.update({"template": "rounded box", "regions": 1, "outer": comps[0].get("id"), "inner": [],
                 "respect_segments": respect_segments, "transitions": 0, "blocks": [nx, ny],
                 "corner_segments": s})
    res.info = info
    return res
