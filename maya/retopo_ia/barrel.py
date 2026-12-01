# -*- coding: utf-8 -*-
"""Retopo by reading: the zone behind the front housing (x -3 to 28.3): the ribbed cover of the barrel, the block
under with its three grooves, the ribbed body and the rail seen in the window left of the stem, the stem's rivets.
(The side plate and its stem are one piece with the breech: breech.body; their sizes are kept here.) Closed pieces,
all quads, that sit against or into each other and into the housing (front.py), as the parts of the real object
would; they are not welded.

Sizes read on the scan's sections in the frame of its own mirror plane (front.FRAME), rounded. Hand rules:
  - a groove that ends on a face ends in a round: its loops turn round the end (a half disc of 2 quads, a strip
    of 4, a ring of 4 that joins the grid), they do not run off the piece;
  - a hard edge gets a holding bevel of two rows; the rows go on through the faces, so no pole is made.
"""
import math
import front
from front import _outward, write_obj

def _placed(V): return front._placed(V)

def _mesh():
    V = []; idx = {}; F = []
    def vid(p):
        k = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
        if k not in idx: idx[k] = len(V); V.append((float(p[0]), float(p[1]), float(p[2])))
        return idx[k]
    def quad(a, b, c, d): F.append([vid(a), vid(b), vid(c), vid(d)])
    return V, F, quad

def _arc(cy, cz, r, a0, a1, n):
    """Points of a round in the section (angle from +z toward +y), ends included."""
    return [(cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / n)), cz + r * math.cos(math.radians(a0 + (a1 - a0) * k / n))) for k in range(n + 1)]

def _normals(half):
    out = []; n = len(half)
    for i in range(n):
        a, b = half[max(i - 1, 0)], half[min(i + 1, n - 1)]; ty, tz = b[0] - a[0], b[1] - a[1]; l = math.hypot(ty, tz) or 1.0
        out.append((tz / l, -ty / l))
    return out

def sweep(half, xs, inset=lambda j, i, y: 0.0, bosses=None, drop=lambda j, i: 0.0):
    """A closed piece: the profile `half` (its right side, top to bottom, as (y, z) with z > 0) and its mirror,
    carried along the sections `xs`; inset(j, i, y) draws point i in at section j, drop(j, i) lowers it. The two
    ends are closed by rungs from one side to the other. bosses: {(i, j): (height, draw-in)} raises that face of
    each flat side as a boss (four walls and a top)."""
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
        quad(P(0, j, 1), P(0, j, -1), P(0, j + 1, -1), P(0, j + 1, 1))
        quad(P(n - 1, j, 1), P(n - 1, j, -1), P(n - 1, j + 1, -1), P(n - 1, j + 1, 1))
    for j in (0, len(xs) - 1):
        for i in range(n - 1): quad(P(i, j, 1), P(i + 1, j, 1), P(i + 1, j, -1), P(i, j, -1))
    return _placed(V), _outward(V, F)

def shell(quads):
    """A closed piece from the quads of its right side (points with z > 0), whatever their layout (grids, strips
    that turn, fans): the same quads on the left side, and a wall through the gun along the patch's outline. The
    outline must be one loop: a side that only one quad holds anywhere else is a mistake in the patch."""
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
    for a, b in rim: quad(a, b, (b[0], b[1], -b[2]), (a[0], a[1], -a[2]))
    return _placed(V), _outward(V, F)

def ribbed(half, x0, x1, centres, offs, deps, i_d, i_b, depth_at=lambda i: 1.0):
    """A closed piece of profile `half` (right side, top to bottom, (y, z)) from x0 to x1, with grooves across it at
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
            for i in (0, n - 1):
                if i in rows: quad(P(i, xa, da, 1), P(i, xa, da, -1), P(i, xb, db, -1), P(i, xb, db, 1))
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
    for x in (x0, x1):
        for i in range(n - 1): quad(P(i, x, 0, 1), P(i + 1, x, 0, 1), P(i + 1, x, 0, -1), P(i, x, 0, -1))
    return _placed(V), _outward(V, F)

def cover():
    """The ribbed cover of the barrel: an upside-down U whose sides lean, 5 round grooves of 6 mm pitch that pass
    over the top and end on each side in a U, above a plain band."""
    half = [(100.55, 2.7)] + _arc(95.1, 4.5, 5.25, 80, 0, 4) + [(92.7, 10.02), (90.3, 10.30), (88.3, 10.53), (86.0, 10.79), (85.45, 10.85)]
    return ribbed(half, -3.0, 28.0, [0.8, 6.8, 12.8, 18.8, 24.8], [2.0, 1.4, 0.75, 0.0], [0.0, 0.33, 0.95, 1.2], 7, 8)

UNDER_DEPTH = {7: 1.4, 8: 1.55, 9: 1.65, 10: 1.72, 11: 1.8, 12: 1.85, 13: 1.85, 14: 1.8, 15: 1.6, 16: 1.3}   # the grooves' depth by row

def under():
    """The block under the barrel: a collar that slopes in from the plate's edge, a neck, a shoulder, leaning sides,
    a rounded underside; three grooves with a flat floor that go round the underside and end on each side in an arch."""
    half = [(73.35, 12.25), (72.8, 9.65), (71.35, 9.65), (71.25, 10.55), (70.95, 11.1), (70.4, 11.38), (67.4, 11.64), (65.6, 11.75), (63.6, 11.8),
            (62.0, 11.7), (60.0, 11.2), (58.3, 10.4), (56.9, 9.3), (55.8, 7.9), (55.0, 6.4), (54.45, 4.6), (54.15, 2.2)]
    return ribbed(half, 11.95, 28.3, [13.75, 19.65, 25.55], [1.8, 1.35, 0.75, 0.0], [0.0, 0.3, 1.5, 1.5], 7, 6,
                  lambda i: UNDER_DEPTH.get(i, 1.5) / 1.5)

# ---- the side plate and its stem: sizes (the piece is breech.body) -----------------------------------------------------
PLATE_Y = [54.4, 55.0, 56.0, 57.0, 58.0, 59.0, 60.0, 61.0, 62.5, 73.35, 73.75, 74.3, 76.3, 77.1, 83.6, 84.1, 84.45, 85.0, 85.45]
PLATE_X = [-3.0, 6.15, 6.35, 6.75, 11.75, 12.2, 12.45, None, None, None, None, 28.3]   # (7 to 10: the panel line)
STEM_Z = {54.4: 6.3, 55.0: 7.4, 56.0: 9.0, 57.0: 10.3, 58.0: 11.1, 59.0: 11.75, 60.0: 12.3, 61.0: 12.7}   # its rounded foot
TOP_Z = {83.6: 12.47, 84.1: 12.3, 84.45: 12.0, 85.0: 11.25, 85.45: 10.85}   # the top edge: a round, a slope, a hollow to the cover
JH, JG, JUP = 9, 10, 13          # the rows of the bottom edge, of its bevel's middle, the first row over the line's step
EDGE, HALF_EDGE = 0.7, 0.23      # a holding bevel: the edge's row and the middle row, under the face
LINE_X = (17.4, 18.3); LINE = (-0.9, -0.2, 0.2, 0.9); LINE_DEPTH = 0.75   # the panel line: over and under its step, its section

# ---- inside the window left of the stem ---------------------------------------------------------------------------
CORE_X = [-4.0, -1.7, -1.1, -0.5, 0.3, 1.1, 1.75, 2.4, 3.0, 3.6, 4.5, 5.25, 5.7, 6.0, 6.3]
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
        for j in (0, nj): quad(P(i, j, 1), P(i + 1, j, 1), P(i + 1, j, -1), P(i, j, -1))
    for j in range(nj):
        for i in (0, ni): quad(P(i, j, 1), P(i, j + 1, 1), P(i, j + 1, -1), P(i, j, -1))
    return _placed(V), _outward(V, F)

def rail():
    """The rail under the window (the top of the frame, to carry on to the back with the frame): flat sides, round
    edges; its underside is the roof of the trigger guard's opening and turns down into the stem at the front."""
    half = [(64.3, 6.9), (64.15, 7.45), (63.7, 7.8), (60.5, 7.88), (60.0, 7.78), (59.6, 7.4), (59.4, 6.8)]
    down = [0.0, 0.0, 0.35, 1.0, 2.2]
    return sweep(half, [-3.0, 4.4, 5.2, 5.75, 6.3], drop=lambda j, i: down[j] if i >= 3 else 0.0)

RIVET = (8.95, 66.0, 1.1)       # the stem's rivet: centre, radius

def rivet(side=1, spec=RIVET, zs=(12.7, 13.2, 13.48, 13.55)):
    """A rivet (the stem's by default): a small dome of 8 sides, a piece of its own set in the face.
    zs: the foot (in the face), the wall's top, the dome's ring, its middle."""
    V, F, quad = _mesh(); cx, cy, r = spec
    def ring(rr, zz): return [(cx + rr * math.cos(math.radians(45 * k)), cy + rr * math.sin(math.radians(45 * k)), side * zz) for k in range(8)]
    rings = [ring(r, zs[0]), ring(r, zs[1]), ring(0.72 * r, zs[2])]
    for A, B in zip(rings[:-1], rings[1:]):
        for k in range(8): quad(A[k], A[(k + 1) % 8], B[(k + 1) % 8], B[k])
    for C, zz in ((rings[0], zs[0]), (rings[-1], zs[3])):
        m = (cx, cy, side * zz)
        for k in range(0, 8, 2): quad(m, C[k], C[k + 1], C[(k + 2) % 8])
    return _placed(V), _outward(V, F)

PIECES = (('Retopo_Cover', cover), ('Retopo_Under', under), ('Retopo_Core', core), ('Retopo_Rail', rail),
          ('Retopo_RivetL', lambda: rivet(1)), ('Retopo_RivetR', lambda: rivet(-1)))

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
        V, F = piece(); print('%s: %d points, %d faces, all of 4 sides: %s' % (name, len(V), len(F), all(len(f) == 4 for f in F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
