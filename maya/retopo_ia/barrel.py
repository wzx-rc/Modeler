# -*- coding: utf-8 -*-
"""Retopo by reading: the zone behind the front housing (x -3 to 28.3): the ribbed cover of the barrel, the block
under with its three grooves, the ribbed body and the rail seen in the window left of the stem, the stem's rivets.
(The side plate and its stem are one piece with the breech: breech.body; their sizes are kept here.) Pieces apart,
all quads, that sit against or into each other and into the housing (front.py), as the parts of the real object
would; they are not welded. A piece is open where it is hidden: only what shows is meshed.

Sizes read on the scan's sections in the frame of its own mirror plane (front.FRAME), rounded. Hand rules:
  - a groove that ends on a face ends in a round: its loops turn round the end (a half disc of 2 quads, a strip
    of 4, a ring of 4 that joins the grid), they do not run off the piece;
  - a hard edge gets a holding bevel of two rows; the rows go on through the faces, so no pole is made.
"""
import math
import front
from front import _outward, _mesh, write_obj, sheet, dome, borders

def _placed(V): return front._placed(V)

def _arc(cy, cz, r, a0, a1, n):
    """Points of a round in the section (angle from +z toward +y), ends included."""
    return [(cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / n)), cz + r * math.cos(math.radians(a0 + (a1 - a0) * k / n))) for k in range(n + 1)]

def _normals(half):
    out = []; n = len(half)
    for i in range(n):
        a, b = half[max(i - 1, 0)], half[min(i + 1, n - 1)]; ty, tz = b[0] - a[0], b[1] - a[1]; l = math.hypot(ty, tz) or 1.0
        out.append((tz / l, -ty / l))
    return out

def sweep(half, xs, inset=lambda j, i, y: 0.0, bosses=None, drop=lambda j, i: 0.0, ends=(True, True), across=(True, True)):
    """A piece: the profile `half` (its right side, top to bottom, as (y, z) with z > 0) and its mirror,
    carried along the sections `xs`; inset(j, i, y) draws point i in at section j, drop(j, i) lowers it. The two
    ends are closed by rungs from one side to the other, the top and the bottom by faces across the gun; ends and
    across tell which of them are made (the others stay open: hidden in a neighbour); an end 'side' is a wall on each
    side only, not through the gun (the profile's first and last point are then inside the neighbour).
    bosses: {(i, j): (height, draw-in)} raises that face of each flat side as a boss (four walls and a top)."""
    V, F, quad = _mesh(); n = len(half); nrm = _normals(half)
    def P(i, j, side):
        y, z = half[i]; d = inset(j, i, y); ny, nz = nrm[i]
        return (xs[j], y - d * ny - drop(j, i), side * (z - d * nz))
    for j in range(len(xs) - 1):
        for side in (1, -1):
            for i in range(n - 1):
                c4 = [P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side)]
                if bosses and (i, j) in bosses:
                    h, t = bosses[(i, j)]; m = [sum(p[k] for p in c4) / 4.0 for k in range(3)]
                    up = [(p[0] + (m[0] - p[0]) * t, p[1] + (m[1] - p[1]) * t, p[2] + side * h) for p in c4]
                    for k in range(4): quad(c4[k], c4[(k + 1) % 4], up[(k + 1) % 4], up[k])
                    c4 = up
                quad(*c4)
        if across[0]: quad(P(0, j, 1), P(0, j, -1), P(0, j + 1, -1), P(0, j + 1, 1))
        if across[1]: quad(P(n - 1, j, 1), P(n - 1, j, -1), P(n - 1, j + 1, -1), P(n - 1, j + 1, 1))
    for j, made in zip((0, len(xs) - 1), ends):
        if made == 'side':                                  # a wall on each side only: rungs across the profile (an even count)
            for side in (1, -1):
                for i in range(n // 2 - 1): quad(P(i, j, side), P(i + 1, j, side), P(n - 2 - i, j, side), P(n - 1 - i, j, side))
            continue
        for i in range(n - 1):
            if made: quad(P(i, j, 1), P(i + 1, j, 1), P(i + 1, j, -1), P(i, j, -1))
    return _placed(V), _outward(V, F, parts=2)

def shell(quads, wall=lambda a, b: True):
    """A piece from the quads of its right side (points with z > 0), whatever their layout (grids, strips that
    turn, fans): the same quads on the left side, and a wall through the gun along the patch's outline where
    wall(a, b) says so (elsewhere the outline stays open: hidden in a neighbour). The outline must be one loop: a
    side that only one quad holds anywhere else is a mistake in the patch."""
    V, F, quad = _mesh(); held = {}
    def key(p): return (round(p[0], 4), round(p[1], 4), round(p[2], 4))
    for q in quads:
        for a, b in zip(q, q[1:] + q[:1]): held.setdefault(tuple(sorted((key(a), key(b)))), []).append((a, b))
    rim = [l[0] for l in held.values() if len(l) == 1]; ends = {}
    for a, b in rim:
        for p in (a, b): ends[key(p)] = ends.get(key(p), 0) + 1
    odd = [k for k, c in ends.items() if c != 2]
    if odd or any(len(l) > 2 for l in held.values()): raise ValueError('the patch does not fit together, near %s' % (odd[:4],))
    nxt = {}
    for a, b in rim: nxt.setdefault(key(a), []).append(key(b)); nxt.setdefault(key(b), []).append(key(a))
    start = key(rim[0][0]); seen = {start}; todo = [start]
    while todo:
        for k in nxt[todo.pop()]:
            if k not in seen: seen.add(k); todo.append(k)
    if len(seen) != len(nxt): raise ValueError('the outline is not one loop')
    for q in quads: quad(*q); quad(*[(p[0], p[1], -p[2]) for p in q])
    for a, b in rim:
        if wall(a, b): quad(a, b, (b[0], b[1], -b[2]), (a[0], a[1], -a[2]))
    return _placed(V), _outward(V, F, parts=2)

def ribbed(half, x0, x1, centres, offs, deps, i_d, i_b, depth_at=lambda i: 1.0, caps=(True, True), across=(True, True)):
    """A piece (caps: which of its two ends are closed; across: its top, its bottom) of profile `half` (right side, top to bottom, (y, z)) from x0 to x1, with grooves across it at
    `centres`. A groove's section: depth deps[k] at offs[k] from its centre (offs from its rim down to 0). The
    grooves run over the rows on the i_d side of the profile and end between the rows i_d and i_b (neighbours) in a
    round whose loops turn; past i_b only the columns of the rims and of the centres go on.
    depth_at(i): the depth's factor at row i."""
    V, F, quad = _mesh(); n = len(half); nrm = _normals(half); R = offs[0]
    def P(i, x, d, side):
        y, z = half[i]; ny, nz = nrm[i]; d *= depth_at(i)
        return (x, y - d * ny, side * (z - d * nz))
    fine = [(x0, 0.0)]; coarse = [x0]
    for c in centres:
        fine += [(c - o, d) for o, d in zip(offs, deps)] + [(c + o, d) for o, d in list(zip(offs, deps))[-2::-1]]
        coarse += [c - R, c, c + R]
    fine.append((x1, 0.0)); coarse.append(x1)
    fine = [p for k, p in enumerate(fine) if k == 0 or abs(p[0] - fine[k - 1][0]) > 1e-6]
    coarse = [(x, 0.0) for k, x in enumerate(coarse) if k == 0 or abs(x - coarse[k - 1]) > 1e-6]
    top_fine = i_d < i_b
    rows_f = list(range(0, i_d + 1)) if top_fine else list(range(i_d, n))
    rows_c = list(range(i_b, n)) if top_fine else list(range(0, i_b + 1))
    def grid(cols, rows):
        for (xa, da), (xb, db) in zip(cols[:-1], cols[1:]):
            for side in (1, -1):
                for i in rows[:-1]: quad(P(i, xa, da, side), P(i + 1, xa, da, side), P(i + 1, xb, db, side), P(i, xb, db, side))
            for i, made in zip((0, n - 1), across):
                if i in rows and made: quad(P(i, xa, da, 1), P(i, xa, da, -1), P(i, xb, db, -1), P(i, xb, db, 1))
    grid(fine, rows_f); grid(coarse, rows_c)
    # -- between the two rows: plain faces, and the grooves' round ends
    (yd, zd), (yb, zb) = half[i_d], half[i_b]; ny, nz = nrm[i_d]; sg = 1.0 if yb > yd else -1.0; f = depth_at(i_d)
    def S(x, y, d, side):
        t = (y - yd) / (yb - yd); return (x, y - d * f * ny, side * (zd + (zb - zd) * t - d * f * nz))
    ends = set()
    for c in centres: ends.add((round(c - R, 4), round(c, 4))); ends.add((round(c, 4), round(c + R, 4)))
    for (xa, _), (xb, _) in zip(coarse[:-1], coarse[1:]):
        if (round(xa, 4), round(xb, 4)) in ends: continue
        for side in (1, -1): quad(S(xa, yd, 0, side), S(xa, yb, 0, side), S(xb, yb, 0, side), S(xb, yd, 0, side))
    q = math.sqrt(0.5)
    for c in centres:
        for side in (1, -1):
            def loop(r, d): return [S(c + r * u, yd + sg * r * w, d, side) for u, w in ((-1, 0), (-q, q), (0, 1), (q, q), (1, 0))]
            L1 = loop(offs[2], deps[2]); L2 = loop(offs[1], deps[1]); C0 = S(c, yd, deps[3], side)
            B = [S(c - R, yd, 0, side), S(c - R, yb, 0, side), S(c, yb, 0, side), S(c + R, yb, 0, side), S(c + R, yd, 0, side)]
            quad(L1[0], L1[1], L1[2], C0); quad(C0, L1[2], L1[3], L1[4])
            for k in range(4): quad(L1[k], L1[k + 1], L2[k + 1], L2[k]); quad(L2[k], L2[k + 1], B[k + 1], B[k])
    for x, made in zip((x0, x1), caps):
        for i in range(n - 1):
            if made: quad(P(i, x, 0, 1), P(i + 1, x, 0, 1), P(i + 1, x, 0, -1), P(i, x, 0, -1))
    return _placed(V), _outward(V, F, parts=2)

def loft(P, n, m, ends=(True, True), across=(True, True)):
    """As sweep, from the points themselves: P(i, j, side) is row i (0 .. n - 1, top to bottom) of section j
    (0 .. m - 1) on that side of the gun."""
    V, F, quad = _mesh()
    for j in range(m - 1):
        for side in (1, -1):
            for i in range(n - 1): quad(P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side))
        if across[0]: quad(P(0, j, 1), P(0, j, -1), P(0, j + 1, -1), P(0, j + 1, 1))
        if across[1]: quad(P(n - 1, j, 1), P(n - 1, j, -1), P(n - 1, j + 1, -1), P(n - 1, j + 1, 1))
    for j, made in zip((0, m - 1), ends):
        for i in range(n - 1):
            if made: quad(P(i, j, 1), P(i + 1, j, 1), P(i + 1, j, -1), P(i, j, -1))
    return _placed(V), _outward(V, F, parts=2)

def _offset(poly, dists):
    """The corners of the polygon (seen from the side, any turn) whose side i (corner i to i + 1) is moved in by dists[i]."""
    n = len(poly); area = sum(poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n)); sg = 1.0 if area > 0 else -1.0
    lines = []
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]; l = math.hypot(x1 - x0, y1 - y0); nx, ny = -sg * (y1 - y0) / l, sg * (x1 - x0) / l
        lines.append(((x0 + nx * dists[i], y0 + ny * dists[i]), ((x1 - x0) / l, (y1 - y0) / l)))
    out = []
    for i in range(n):
        (p, t), (q, u) = lines[i - 1], lines[i]; den = t[0] * u[1] - t[1] * u[0]
        if abs(den) < 1e-6: out.append(((p[0] + t[0] * math.hypot(poly[i][0] - poly[i - 1][0], poly[i][1] - poly[i - 1][1]) + q[0]) / 2, (p[1] + t[1] * math.hypot(poly[i][0] - poly[i - 1][0], poly[i][1] - poly[i - 1][1]) + q[1]) / 2))
        else:
            a = ((q[0] - p[0]) * u[1] - (q[1] - p[1]) * u[0]) / den; out.append((p[0] + t[0] * a, p[1] + t[1] * a))
    return out

def panel(corners, edges, mids, fill, bridge=(), z_at=None):
    """A flat piece seen from the side, the same on both sides of the gun: its face, and an edge band that follows
    its outline. corners: the outline's corners (x, y). edges[i]: the band's lines along the side from corner i to
    i + 1, from the crest (on the face) outward, each (how far inside the outline, its half width z: a number or a
    function of x, y); every side has as many lines. mids[i]: how many stations are added along side i. fill: the
    four stations (counted round the outline, mids included) that are the corners of the face's grid; opposite
    sides must hold as many stations. bridge: (from station, to station) where the last line goes across the gun
    to the other side (a face that shows from above or behind); elsewhere the last line is an open border.
    z_at: {(station, line): half width, or a whole point (x, y, z)} to set single points."""
    n = len(corners); L = len(edges[0]); val = lambda z, x, y: z(x, y) if callable(z) else z
    loops = [_offset(corners, [edges[i][l][0] for i in range(n)]) for l in range(L)]
    st = []                                           # stations: [points of the L lines]
    for i in range(n):
        st.append([(loops[l][i][0], loops[l][i][1], (val(edges[i - 1][l][1], *loops[l][i]) + val(edges[i][l][1], *loops[l][i])) / 2.0) for l in range(L)])
        for k in range(mids[i]):
            t = (k + 1.0) / (mids[i] + 1); row = []
            for l in range(L):
                a, b = loops[l][i], loops[l][(i + 1) % n]; x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t; row.append((x, y, val(edges[i][l][1], x, y)))
            st.append(row)
    for (k, l), z in (z_at or {}).items(): st[k][l] = tuple(z) if isinstance(z, (tuple, list)) else (st[k][l][0], st[k][l][1], z)
    N = len(st); Q = []
    for k in range(N):
        for l in range(L - 1): Q.append([st[k][l], st[(k + 1) % N][l], st[(k + 1) % N][l + 1], st[k][l + 1]])
    def run(a, b):
        out = [a]
        while out[-1] != b: out.append((out[-1] + 1) % N)
        return [st[k][0] for k in out]
    s0, s1, s2, s3 = fill
    Q += front._coons(run(s0, s1), run(s2, s3)[::-1], run(s3, s0)[::-1], run(s1, s2))
    V, F, quad = _mesh()
    for q in Q: quad(*q); quad(*[(p[0], p[1], -p[2]) for p in q])
    for a, b in bridge:
        k = a
        while k != b:
            p, q = st[k][L - 1], st[(k + 1) % N][L - 1]; quad(p, q, (q[0], q[1], -q[2]), (p[0], p[1], -p[2])); k = (k + 1) % N
    return _placed(V), _outward(V, F, parts=2)

def grid(nodes, cells, band, sunk=(), bare=lambda a, b: False, bridge=lambda a, b: False, depth=lambda k: 1.0):
    """A face laid out by hand, the same on both sides of the gun. nodes: {(i, j): (x, y, z)}; cells: the (i, j) whose
    corners are (i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1). Its border gets an edge band: band(a, b) gives the
    lines beyond the border side a-b, each (how far out in the side plane, how far under the face); bare(a, b): a
    side left without band (hidden in a neighbour). sunk: [(cells, lines)]: a groove or a pocket made of whole
    cells: its rim goes in and down by the lines (in, under the face), its floor keeps the cells; depth(node)
    scales how deep it is there (a groove that fades). bridge(a, b): the band's last line is joined across the gun."""
    V, F, quad = _mesh(); cells = set(cells); Q = []
    def sides(c):
        i, j = c; k = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]; return [(k[a], k[(a + 1) % 4]) for a in range(4)]
    def away(c, a, b):
        m = [sum(nodes[k][d] for k, _ in sides(c)) / 4.0 for d in (0, 1)]; A, B = nodes[a], nodes[b]
        tx, ty = B[0] - A[0], B[1] - A[1]; l = math.hypot(tx, ty); nx, ny = ty / l, -tx / l
        if ((A[0] + B[0]) / 2 - m[0]) * nx + ((A[1] + B[1]) / 2 - m[1]) * ny < 0: nx, ny = -nx, -ny
        return nx, ny
    def rim(group, sign, lines, use, scale=lambda k: 1.0):
        """The sides of the group that have no cell of the group beyond and their nodes' points on each line."""
        own = set(s for c in group for s in sides(c)); at = {}; kept = []
        for c in group:
            for a, b in sides(c):
                if (b, a) in own or not use(a, b): continue
                n = away(c, a, b); kept.append((a, b))
                for k in (a, b): at.setdefault(k, []).append(((sign * n[0], sign * n[1]), lines(a, b)))
        pts = {}
        for k, hits in at.items():
            n1 = hits[0][0]; n2 = hits[-1][0]; d = max(1.0 + n1[0] * n2[0] + n1[1] * n2[1], 0.35) if len(hits) > 1 else 1.0
            m = ((n1[0] + n2[0]) / d, (n1[1] + n2[1]) / d) if len(hits) > 1 else n1; x, y, z = nodes[k]; L = len(hits[0][1])
            ln = [(sum(h[1][l][0] for h in hits) / len(hits), sum(h[1][l][1] for h in hits) / len(hits)) for l in range(L)]
            pts[k] = [(x, y, z)] + [(x + m[0] * o, y + m[1] * o, z - u * scale(k)) for o, u in ln]
        return kept, pts
    low = set()
    for group, lines in sunk:
        group = set(group); low |= group; all_sides = set(s for c in cells for s in sides(c))
        kept, pts = rim(group, -1.0, lambda a, b: lines, lambda a, b: (b, a) in all_sides, depth)
        for a, b in kept:
            for l in range(len(lines)): Q.append([pts[a][l], pts[b][l], pts[b][l + 1], pts[a][l + 1]])
        for c in group:
            Q.append([pts[k][-1] if k in pts else (nodes[k][0], nodes[k][1], nodes[k][2] - lines[-1][1] * depth(k)) for k, _ in sides(c)])
    for c in cells - low: Q.append([nodes[k] for k, _ in sides(c)])
    kept, pts = rim(cells, 1.0, band, lambda a, b: not bare(a, b))
    for a, b in kept:
        for l in range(len(pts[a]) - 1): Q.append([pts[a][l], pts[b][l], pts[b][l + 1], pts[a][l + 1]])
    for q in Q: quad(*q); quad(*[(p[0], p[1], -p[2]) for p in q])
    for a, b in kept:
        if bridge(a, b): p, q = pts[a][-1], pts[b][-1]; quad(p, q, (q[0], q[1], -q[2]), (p[0], p[1], -p[2]))
    return _placed(V), _outward(V, F, parts=2)

def tube(path, n=12, turn=0.0, caps=(False, False)):
    """A round tube, open at both ends: rings of n points round the path's points ((x, y, z), radius). caps: an end
    closed by a small dome (n must be 8 or 16 then: a grid of quads)."""
    V, F, quad = _mesh(); P = [p for p, _ in path]; m = len(P)
    def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
    def unit(a): l = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2) or 1.0; return (a[0] / l, a[1] / l, a[2] / l)
    def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
    T = [unit(sub(P[min(k + 1, m - 1)], P[max(k - 1, 0)])) for k in range(m)]
    u = unit(cross(T[0], (0.0, 0.0, 1.0) if abs(T[0][2]) < 0.9 else (1.0, 0.0, 0.0))); rings = []
    for k in range(m):
        u = unit(sub(u, tuple(dot(u, T[k]) * c for c in T[k]))); v = cross(T[k], u); r = path[k][1]
        rings.append([tuple(P[k][c] + r * (math.cos(turn + 2 * math.pi * a / n) * u[c] + math.sin(turn + 2 * math.pi * a / n) * v[c]) for c in range(3)) for a in range(n)])
    for A, B in zip(rings[:-1], rings[1:]):
        for a in range(n): quad(A[a], A[(a + 1) % n], B[(a + 1) % n], B[a])
    for end, made in zip((0, m - 1), caps):
        if made:
            c = rings[end]; g = n // 4
            for q4 in front._coons([c[a] for a in range(g + 1)], [c[(3 * g - a) % n] for a in range(g + 1)], [c[(n - a) % n] for a in range(g + 1)], [c[g + a] for a in range(g + 1)]): quad(*q4)
    return _placed(V), _outward(V, F)

def cover():
    """The ribbed cover of the barrel: an upside-down U whose sides lean, 5 round grooves of 6 mm pitch that pass
    over the top and end on each side in a U, above a plain band. An open shell: its two ends are in the breech and
    in the housing, its lower edges go down behind the plate's top edge."""
    half = [(100.55, 2.7)] + _arc(95.1, 4.5, 5.25, 80, 0, 4) + [(92.7, 10.02), (90.3, 10.30), (88.3, 10.53), (86.0, 10.79), (85.45, 10.85), (84.2, 10.95)]
    return ribbed(half, -3.0, 28.0, [0.8, 6.8, 12.8, 18.8, 24.8], [2.0, 1.4, 0.75, 0.0], [0.0, 0.33, 0.95, 1.2], 7, 8, caps=(False, False), across=(True, False))

UNDER_DEPTH = {7: 1.4, 8: 1.55, 9: 1.65, 10: 1.72, 11: 1.8, 12: 1.85, 13: 1.85, 14: 1.8, 15: 1.6, 16: 1.3}   # the grooves' depth by row

def under():
    """The block under the barrel: a collar that slopes in from the plate's edge, a neck, a shoulder, leaning sides,
    a rounded underside; three grooves with a flat floor that go round the underside and end on each side in an arch.
    Open at both ends (in the stem, in the housing) and above (under the plate)."""
    half = [(73.35, 12.25), (72.8, 9.65), (71.35, 9.65), (71.25, 10.55), (70.95, 11.1), (70.4, 11.38), (67.4, 11.64), (65.6, 11.75), (63.6, 11.8),
            (62.0, 11.7), (60.0, 11.2), (58.3, 10.4), (56.9, 9.3), (55.8, 7.9), (55.0, 6.4), (54.45, 4.6), (54.15, 2.2)]
    return ribbed(half, 11.95, 29.2, [13.75, 19.65, 25.55], [1.8, 1.35, 0.75, 0.0], [0.0, 0.3, 1.5, 1.5], 7, 6,
                  lambda i: UNDER_DEPTH.get(i, 1.5) / 1.5, caps=(False, False), across=(False, True))

# ---- the side plate and its stem: sizes (the piece is breech.body) -----------------------------------------------------
PLATE_Y = [54.4, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.5, 73.35, 73.75, 74.3, 76.3, 77.1, 83.6, 84.1, 84.45, 85.0, 85.45]
PLATE_X = [-3.0, 6.15, 6.35, 6.75, 11.75, 12.2, 12.45, None, None, None, None, 28.3]   # (7 to 10: the panel line)
STEM_Z = {54.4: 6.3, 55.0: 7.4, 56.0: 9.0, 57.0: 10.3, 58.0: 11.1, 59.0: 11.75, 60.0: 12.3, 61.0: 12.7}   # its rounded foot
TOP_Z = {83.6: 12.47, 84.1: 12.3, 84.45: 12.0, 85.0: 11.25, 85.45: 10.85}   # the top edge: a round, a slope, a hollow to the cover
JH, JG, JUP = 9, 10, 13          # the rows of the bottom edge, of its bevel's middle, the first row over the line's step
EDGE, HALF_EDGE = 0.7, 0.23      # a holding bevel: the edge's row and the middle row, under the face
LINE_X = (17.4, 18.3); LINE = (-0.9, -0.2, 0.2, 0.9); LINE_DEPTH = 0.75   # the panel line: over and under its step, its section

# ---- inside the window left of the stem ---------------------------------------------------------------------------
CORE_X = [-4.0, -1.7, -1.1, -0.5, 0.3, 1.1, 1.75, 2.4, 3.0, 3.6, 4.5, 5.25, 5.7, 6.0, 6.7]
CORE_RIB = [5.1, 5.1, 5.35, 6.0, 6.25, 6.18, 5.79, 4.95, 5.7, 6.05, 6.17, 6.36, 6.8, 7.9, 9.5]   # two upright ribs, a fillet to the stem
CORE_Y = [63.5, 67.0, 70.4, 71.25, 71.75, 72.05, 72.35, 72.8, 73.25, 73.6]
CORE_TOP = {71.25: 6.28, 71.75: 7.34, 72.05: 7.7, 72.35: 8.2, 72.8: 9.9, 73.25: 11.4, 73.6: 12.4}   # the ribs fade, a lip, the slope under the plate

def core():
    """The body seen through the window: two upright ribs that fade under a lip, then the slope that goes out
    under the plate's edge. Its ends and its foot are hidden in the breech, the stem and the rail."""
    V, F, quad = _mesh(); X, Y = CORE_X, CORE_Y
    def P(i, j, side):
        y = Y[j]; v = CORE_RIB[i] if y not in CORE_TOP else max(CORE_TOP[y], CORE_RIB[i] if i >= 12 else 0.0)
        return (X[i], y, side * v)
    ni, nj = len(X) - 1, len(Y) - 1
    for i in range(ni):
        for j in range(nj):
            for side in (1, -1): quad(P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side))
    return _placed(V), _outward(V, F, parts=2)

def rail():
    """The rail under the window (the top of the frame, to carry on to the back with the frame): flat sides, round
    edges; its underside is the roof of the trigger guard's opening and turns down into the stem at the front."""
    half = [(64.3, 6.9), (64.15, 7.45), (63.7, 7.8), (60.5, 7.88), (60.0, 7.78), (59.6, 7.4), (59.4, 6.8)]
    down = [0.0, 0.0, 0.35, 1.0, 2.2]
    return sweep(half, [-2.6, 4.4, 5.2, 5.75, 6.3], drop=lambda j, i: down[j] if i >= 3 else 0.0, ends=(False, False))

RIVET = ((8.95, 66.0, 12.95), (0.0, 0.0, 1.0), 1.1)       # the stem's rivet: its middle on the face, the face's normal, its radius

def rivet(side=1, spec=RIVET):
    """A rivet on one side of the gun: half a ball set a little into the face (front.dome)."""
    c, n, r = spec
    return dome((c[0], c[1], side * c[2]), (n[0], n[1], side * n[2]), r)

PIECES = (('Retopo_Cover', cover), ('Retopo_Under', under), ('Retopo_Core', core), ('Retopo_Rail', rail),
          ('Retopo_RivetL', lambda: rivet(1)), ('Retopo_RivetR', lambda: rivet(-1)))

import seal
PIECES = tuple((name, seal.finish(piece, name)) for name, piece in PIECES)     # closed solids, held edges (seal.py)

def build():
    """Every piece as one list of points and quads (pieces apart)."""
    V, F = [], []
    for _, piece in PIECES:
        v, f = piece(); o = len(V); V += v; F += [[i + o for i in q] for q in f]
    return V, F

def build_in_maya(scale=0.1):
    return [front.to_maya(name, piece, scale) for name, piece in PIECES]

if __name__ == '__main__':
    import sys
    for name, piece in PIECES:
        V, F = piece(); print('%s: %d points, %d quads, %d open sides' % (name, len(V), len(F), borders(F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
