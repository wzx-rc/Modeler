# -*- coding: utf-8 -*-
"""Small bricks for the jetpack retopo. Units and axes are those of the scan OBJ (y up, height 0 to 1, x = 0 is the
mirror plane, +z = tank side, -z = back plate side), so the retopo sits on the imported scan as it is.
Every piece is built for x > 0 and mirrored; the result is straight and symmetric by construction."""
import math

class Mesh:
    def __init__(self): self.V, self.F = [], []
    def v(self, p): self.V.append(tuple(float(c) for c in p)); return len(self.V) - 1
    def q(self, a, b, c, d): self.F.append((a, b, c, d))
    def add(self, other):
        o = len(self.V); self.V += other.V; self.F += [tuple(i + o for i in f) for f in other.F]

def mirror(piece):
    """The same piece on the other side (x -> -x, faces turned back so they still face out)."""
    V, F = piece
    return [(-x, y, z) for x, y, z in V], [tuple(reversed(f)) for f in F]

def disc_grid(n):
    """Quad grid n x n filling a disc: (points (u, v) in the unit disc, quads, boundary indices CCW from angle 0).
    The boundary has 4n points, at the same angles as a ring of 4n points."""
    pts, idx = [], {}
    for j in range(n + 1):
        for i in range(n + 1):
            u, v = -1 + 2 * i / n, -1 + 2 * j / n
            idx[i, j] = len(pts); pts.append((u * math.sqrt(1 - v * v / 2), v * math.sqrt(1 - u * u / 2)))
    quads = [(idx[i, j], idx[i + 1, j], idx[i + 1, j + 1], idx[i, j + 1]) for j in range(n) for i in range(n)]
    walk = [(n, j) for j in range(n // 2, n)] + [(i, n) for i in range(n, 0, -1)] + [(0, j) for j in range(n, 0, -1)] + \
           [(i, 0) for i in range(0, n)] + [(n, j) for j in range(0, n // 2)]
    return pts, quads, [idx[p] for p in walk]

def write_obj(path, pieces):
    with open(path, 'w') as f:
        o = 1
        for name, (V, F) in pieces:
            f.write('o %s\n' % name)
            for p in V: f.write('v %.6f %.6f %.6f\n' % p)
            for q in F: f.write('f %s\n' % ' '.join(str(i + o) for i in q))
            o += len(V)

def _norm(v):
    l = math.sqrt(sum(c * c for c in v)) or 1.0; return tuple(c / l for c in v)
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _sub(a, b): return tuple(x - y for x, y in zip(a, b))
def _add(a, b, s=1.0): return tuple(x + y * s for x, y in zip(a, b))

def fill_pairs(m, ring):
    """Close an even ring of vertex ids (roughly convex, ordered round) by quads pairing i with n-1-i."""
    n = len(ring)
    for i in range(n // 2 - 1):
        m.q(ring[i], ring[i + 1], ring[n - 2 - i], ring[n - 1 - i])

def offset2d(loop, d):
    """Closed 2D loop (CCW) moved inward by d along the mitred normals."""
    n = len(loop); out = []
    area = sum(loop[i - 1][0] * loop[i][1] - loop[i][0] * loop[i - 1][1] for i in range(n))
    if area < 0: d = -d                                              # works for either turning sense
    for i in range(n):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        n1 = _norm((-(b[1] - a[1]), b[0] - a[0], 0)); n2 = _norm((-(c[1] - b[1]), c[0] - b[0], 0))
        s = _norm((n1[0] + n2[0], n1[1] + n2[1], 0)); cosh = max(s[0] * n1[0] + s[1] * n1[1], 0.5)
        out.append((b[0] + s[0] * d / cosh, b[1] + s[1] * d / cosh))
    return out

def extrude(loop, stations, to3d, caps=(True, True)):
    """A closed 2D profile (CCW) carried through stations [(t, inset)]; to3d(u, v, t) -> point.
    Caps close the first / last station by pairing (even profile)."""
    m = Mesh(); n = len(loop)
    R = [[m.v(to3d(u, v, t)) for u, v in offset2d(loop, d)] for t, d in stations]
    for A, B in zip(R, R[1:]):
        for i in range(n): m.q(A[i], A[(i + 1) % n], B[(i + 1) % n], B[i])
    if caps[0]: fill_pairs(m, R[0][::-1])
    if caps[1]: fill_pairs(m, R[-1])
    return m

def tube(path, section, up=(0, 1, 0), ends=('open', 'open'), dome=0.0):
    """A tube along a 3D polyline; section = closed 2D loop (CCW, around 0) in the (side, up) frame of the path.
    ends: 'open' or 'dome' (rings closing in to a small square patch of 4 quads; section of 8 or 12 points)."""
    m = Mesh(); n = len(section); rings = []
    for j, p in enumerate(path):
        a = path[max(j - 1, 0)]; b = path[min(j + 1, len(path) - 1)]; t = _norm(_sub(b, a))
        side = _norm(_cross(t, up)); u2 = _cross(side, t)
        if 0 < j < len(path) - 1:                                    # mitre: scale across the bend
            t1 = _norm(_sub(p, path[j - 1])); t2 = _norm(_sub(path[j + 1], p)); c = max(sum(x * y for x, y in zip(t1, t2)), -0.9)
            k = 1.0 / math.sqrt((1 + c) / 2)
        else: k = 1.0
        bend = _norm(_sub(t2, t1)) if 0 < j < len(path) - 1 and sum(abs(x) for x in _sub(t2, t1)) > 1e-9 else None
        ring = []
        for u, v in section:
            q = _add(_add(p, side, u), u2, v)
            if bend is not None:                                     # stretch the component along the bend direction
                d = sum((qq - pp) * bb for qq, pp, bb in zip(q, p, bend)); q = _add(q, bend, d * (k - 1))
            ring.append(m.v(q))
        rings.append((ring, p, t, side, u2))
    for (A, *_), (B, *_) in zip(rings, rings[1:]):
        for i in range(n): m.q(A[i], A[(i + 1) % n], B[(i + 1) % n], B[i])
    for e, (ring, p, t, side, u2) in ((0, rings[0]), (1, rings[-1])):
        if ends[e] != 'dome': continue
        sgn = 1 if e == 1 else -1; prev = ring
        for f, h in ((0.92, 0.38), (0.7, 0.75), (0.42, 0.95)):
            cur = [m.v(_add(_add(_add(p, side, u * f), u2, v * f), t, sgn * dome * h)) for u, v in section]
            for i in range(n):
                if e == 1: m.q(prev[i], prev[(i + 1) % n], cur[(i + 1) % n], cur[i])
                else: m.q(prev[(i + 1) % n], prev[i], cur[i], cur[(i + 1) % n])
            prev = cur
        fill_pairs(m, prev if e == 1 else prev[::-1])
    m.F = [tuple(reversed(f)) for f in m.F]                       # faces out
    return m

def section_round(r, n=12, sx=1.0, sy=1.0, sq=0.0):
    """Round (or rounded-square with sq > 0) section of n points."""
    out = []
    for i in range(n):
        a = 2 * math.pi * i / n; c, s = math.cos(a), math.sin(a)
        if sq:
            e = 2.0 / (1 + sq * 6); c = math.copysign(abs(c) ** e, c); s = math.copysign(abs(s) ** e, s)
        out.append((r * sx * c, r * sy * s))
    return out

def section_rect(hx, hy, r):
    """Square section with small cut corners: 12 points, CCW from the bottom of the +x side."""
    q = r * 0.2929; out = []
    for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        c = [(sx * hx, sy * (hy - r)), (sx * (hx - q), sy * (hy - q)), (sx * (hx - r), sy * hy)]
        out += c if sx * sy > 0 else c[::-1]
    return out[-1:] + out[:-1]

def revolve(profile, centre, n=32, cap_top=False, cap_bottom=False, a0=0.0):
    """Profile [(r, y)] bottom to top turned round a vertical axis at centre (x, z); n columns (multiple of 4 when
    a cap closes an end with a disc grid). Faces out (profile going up on the outside)."""
    m = Mesh(); cx, cz = centre
    def ring(r, y): return [m.v((cx + r * math.cos(a0 + 2 * math.pi * k / n), y, cz + r * math.sin(a0 + 2 * math.pi * k / n))) for k in range(n)]
    R = [ring(r, y) for r, y in profile]
    for A, B in zip(R, R[1:]):
        for k in range(n): m.q(A[(k + 1) % n], A[k], B[k], B[(k + 1) % n])
    for end, cap in ((0, cap_bottom), (-1, cap_top)):
        if not cap: continue
        r, y = profile[end]; pts, quads, bnd = disc_grid(n // 4); rin = r * 0.8
        start = [a for a in range(len(bnd))]
        D = [m.v((cx + rin * u * math.cos(a0) - rin * v * math.sin(a0), y, cz + rin * u * math.sin(a0) + rin * v * math.cos(a0))) for u, v in pts]
        for k in range(n):
            a, b = R[end][k], R[end][(k + 1) % n]
            if end == 0: m.q(a, b, D[bnd[(k + 1) % n]], D[bnd[k]])
            else: m.q(b, a, D[bnd[k]], D[bnd[(k + 1) % n]])
        for a, b, c, d in quads:
            if end == 0: m.q(D[a], D[b], D[c], D[d])
            else: m.q(D[d], D[c], D[b], D[a])
    return m

def patch(m, ring, y, iters=60):
    """Fill a planar ring (vertex ids, 4n of them, at height y) with an n x n quad grid relaxed inside it."""
    n4 = len(ring); n = n4 // 4; pts, quads, bnd = disc_grid(n)
    P = [list(p) for p in pts]; fixed = {}
    for j, b in enumerate(bnd): fixed[b] = ring[j]
    cx = sum(m.V[r][0] for r in ring) / n4; cz = sum(m.V[r][2] for r in ring) / n4
    sc = max(max(abs(m.V[r][0] - cx), abs(m.V[r][2] - cz)) for r in ring)
    P = [[cx + u * sc * 0.7, cz + v * sc * 0.7] for u, v in pts]
    for b, r in fixed.items(): P[b] = [m.V[r][0], m.V[r][2]]
    nb = {i: set() for i in range(len(P))}
    for a, b, c, d in quads:
        for x, z in ((a, b), (b, c), (c, d), (d, a)): nb[x].add(z); nb[z].add(x)
    for _ in range(iters):
        for i in range(len(P)):
            if i in fixed: continue
            P[i] = [sum(P[j][0] for j in nb[i]) / len(nb[i]), sum(P[j][1] for j in nb[i]) / len(nb[i])]
    ids = [fixed[i] if i in fixed else m.v((P[i][0], y, P[i][1])) for i in range(len(P))]
    for a, b, c, d in quads: m.q(ids[a], ids[b], ids[c], ids[d])

def slab(us, vs, to3d, r=0.006, depth=0.03, keep=None, corner=0.2929, flip=False, wrap=False):
    """A plate with soft edges from a grid: flat top over the kept cells of the grid (us x vs), the outlines found
    by themselves, a quarter round of radius r all round them, then a side going down by depth (open at the bottom,
    hidden). The grid is the flat part: the outline is r outside it. Every convex corner of an outline is cut by
    moving its point toward the inside along both edges (corner = 0.2929: round, 0.5: chamfer), over the length of
    the grid cells at that corner, so the corner radius is the size of the cells set there.
    wrap: the grid closes on itself along u (the last u is the first one again: a band round a cylinder).
    to3d(u, v, w): w = 0 on the top face, -depth at the bottom of the side."""
    m = Mesh(); nu, nv = len(us), len(vs); per = us[-1] - us[0]
    key = (lambda i, j: (i % (nu - 1), j)) if wrap else (lambda i, j: (i, j))
    cells = [(i, j) for j in range(nv - 1) for i in range(nu - 1) if keep is None or keep(i, j)]
    P = {}
    for i, j in cells:
        for a in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)): P.setdefault(key(*a), [us[key(*a)[0]], vs[a[1]]])
    def delta(a, b):
        du = P[b][0] - P[a][0]
        if wrap and abs(du) > per / 2: du -= math.copysign(per, du)
        return (du, P[b][1] - P[a][1])
    edges = set()
    for i, j in cells:
        c = [key(*a) for a in ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))]
        for a, b in zip(c, c[1:] + c[:1]): edges.add((a, b))
    nxt = {a: b for (a, b) in edges if (b, a) not in edges}
    rings = []
    while nxt:
        start = min(nxt); ring = [start]
        while nxt[ring[-1]] != start: ring.append(nxt[ring[-1]])
        for a in ring: del nxt[a]
        rings.append(ring)
    moved = {}
    for ring in rings:                                             # cut the convex corners
        n = len(ring)
        for j, b in enumerate(ring):
            d1 = delta(ring[j - 1], b); d2 = delta(b, ring[(j + 1) % n])
            if d1[0] * d2[1] - d1[1] * d2[0] > 1e-12: moved[b] = (P[b][0] + (d2[0] - d1[0]) * corner, P[b][1] + (d2[1] - d1[1]) * corner)
    for b, p in moved.items(): P[b] = list(p)
    ids = {a: m.v(to3d(p[0], p[1], 0.0)) for a, p in P.items()}
    for i, j in cells: m.q(ids[key(i, j)], ids[key(i + 1, j)], ids[key(i + 1, j + 1)], ids[key(i, j + 1)])
    for ring in rings:
        n = len(ring); pts = [P[a] for a in ring]; N = []
        for j in range(n):
            d1 = delta(ring[j - 1], ring[j]); d2 = delta(ring[j], ring[(j + 1) % n])
            n1 = _norm((d1[1], -d1[0], 0)); n2 = _norm((d2[1], -d2[0], 0))
            s = _norm((n1[0] + n2[0], n1[1] + n2[1], 0)); cosh = max(s[0] * n1[0] + s[1] * n1[1], 0.6)
            N.append((s[0] / cosh, s[1] / cosh))
        prev = [ids[a] for a in ring]
        for off, w in [(r * math.sin(math.radians(a)), -r * (1 - math.cos(math.radians(a)))) for a in (30, 60, 90)] + [(r, -depth)]:
            cur = [m.v(to3d(p[0] + nn[0] * off, p[1] + nn[1] * off, w)) for p, nn in zip(pts, N)]
            for j in range(n): m.q(prev[(j + 1) % n], prev[j], cur[j], cur[(j + 1) % n])
            prev = cur
    if flip: m.F = [tuple(reversed(f)) for f in m.F]
    return m
