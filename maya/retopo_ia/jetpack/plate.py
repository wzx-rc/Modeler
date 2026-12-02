# -*- coding: utf-8 -*-
"""The back plate: one mesh for the back face and the T block under it (the face goes on from one to the other).
A thick slab with soft edges, as on the photo: back face z -0.229, outline x +-0.357, y 0.213 to 0.606 (read on the
scan), outline corners rounded (r 0.027), edge rounded all round (r 0.014). The blurred zones of the scan are a
retouch: flat. Four slots at each end, at the heights of the nacelle slots: rectangles with small round corners
(x 0.250 to 0.332, 0.036 high at the lip, 0.026 deep), closed at the plate edge as on the photo.
Its sides go forward into the nacelles (z -0.165); along the top they run on as the deck the four tubes stand on
(z -0.115, into the top box); round the T block they go forward to z -0.07, under the body."""
import math
from kit import Mesh
from jwall import grid_sheet

ZB, ZF, ZTOP, ZSTEM = -0.229, -0.165, -0.115, -0.070
RE, RC = 0.014, 0.013                         # edge round; corner radius of the flat part (outline corner = RE + RC)
XE, YB, YT, XS, YS = 0.357, 0.213, 0.606, 0.127, 0.077
SLOT_Y = [0.3145 + 0.0645 * k for k in range(4)]
HALF_H = 0.018
RECT = (0.007, [(0.0, 0.0), (0.0025, 0.0012), (0.005, 0.005), (0.0065, 0.021), (0.0085, 0.026)])
xe, xs = XE - RE, XS - RE
half = [0.0, 0.05, xs - 0.012, xs, 0.16, 0.20, 0.238, 0.262, 0.285, 0.308, xe - RC, xe]
COLS = [-x for x in half[:0:-1]] + half
STEM_ROWS = [YS + RE, YS + RE + 0.012, 0.14, 0.185]
MAIN_ROWS = [YB + RE, YB + RE + RC]
PATCH = []
for c in SLOT_Y:
    PATCH.append(len(STEM_ROWS) + len(MAIN_ROWS)); MAIN_ROWS += [c - 0.0322, c - 0.011, c + 0.011]
MAIN_ROWS += [SLOT_Y[-1] + 0.0322, YT - RE - RC, YT - RE]
ROWS = STEM_ROWS + MAIN_ROWS
NS = len(STEM_ROWS)

def plate():
    nk = len(COLS); kst = [k for k, x in enumerate(COLS) if abs(x) <= xs + 1e-9]
    k_lo, k_hi = min(kst), max(kst); top = len(ROWS) - 1
    keep = lambda i, k: i >= NS or (k_lo <= k < k_hi)
    # the corners of the outline are rounded: the corner point of the grid is pulled in along the diagonal
    pull = {(top, nk - 1): (-1, -1, RC), (top, 0): (1, -1, RC), (NS, nk - 1): (-1, 1, RC), (NS, 0): (1, 1, RC),
            (0, k_hi): (-1, 1, 0.012), (0, k_lo): (1, 1, 0.012)}
    index = {}
    def P(x, y, d):
        return (x, y, ZB + d)
    kr0, kr1 = COLS.index(0.238), nk - 1; kl0, kl1 = 0, COLS.index(-0.238)
    slots = []
    for i0, c in zip(PATCH, SLOT_Y):
        slots.append((kr0, kr1, i0, 0.250, 0.332, c)); slots.append((kl0, kl1, i0, -0.332, -0.250, c))
    m, G = grid_sheet(P, COLS, [(y, 0.0) for y in ROWS], slots, HALF_H, 0.026, keep=keep, rect=RECT)
    for (i, k), (sx, sy, r) in pull.items():
        x, y, z = m.V[G[i][k]]; m.V[G[i][k]] = (x + sx * r * 0.2929, y + sy * r * 0.2929, z)
    # outline of the kept cells, walked CCW seen from the back (-z): list of (i, k)
    ring = []
    ring += [(NS, k) for k in range(0, k_lo)]                       # bottom of the main part, left
    ring += [(i, k_lo) for i in range(NS, 0, -1)]                   # down the stem, left side
    ring += [(0, k) for k in range(k_lo, k_hi)]                     # stem bottom
    ring += [(i, k_hi) for i in range(0, NS)]                       # up the stem, right side
    ring += [(NS, k) for k in range(k_hi, nk - 1)]                  # bottom of the main part, right
    ring += [(i, nk - 1) for i in range(NS, top)]                   # right side up
    ring += [(top, k) for k in range(nk - 1, 0, -1)]                # top, right to left
    ring += [(i, 0) for i in range(top, NS, -1)]                    # left side down
    pts = [m.V[G[i][k]][:2] for i, k in ring]; n = len(pts)
    def normal(j):
        a, b, c = pts[j - 1], pts[j], pts[(j + 1) % n]
        n1 = (b[1] - a[1], -(b[0] - a[0])); n2 = (c[1] - b[1], -(c[0] - b[0]))
        l1 = math.hypot(*n1) or 1; l2 = math.hypot(*n2) or 1; n1 = (n1[0] / l1, n1[1] / l1); n2 = (n2[0] / l2, n2[1] / l2)
        sx, sy = n1[0] + n2[0], n1[1] + n2[1]; l = math.hypot(sx, sy) or 1; sx, sy = sx / l, sy / l
        cosh = sx * n1[0] + sy * n1[1]; return sx / max(cosh, 0.6), sy / max(cosh, 0.6)
    N = [normal(j) for j in range(n)]
    def front(i, k):                                  # how far forward the side goes at this point of the outline
        if i < NS or (i == NS and k_lo <= k <= k_hi): return ZSTEM
        return ZTOP if i == top and 0 < k < nk - 1 else ZF
    # rows of the border: a quarter round (outward offset, forward) then the side
    border = [(RE * math.sin(math.radians(a)), RE * (1 - math.cos(math.radians(a)))) for a in (30, 60, 90)] + [(RE, None)]
    prev = [G[i][k] for i, k in ring]
    for off, dz in border:
        cur = [m.v((p[0] + nn[0] * off, p[1] + nn[1] * off, ZB + dz if dz is not None else front(i, k)))
               for p, nn, (i, k) in zip(pts, N, ring)]
        for j in range(n): m.q(prev[(j + 1) % n], prev[j], cur[j], cur[(j + 1) % n])
        prev = cur
    return m.V, [tuple(reversed(f)) for f in m.F]        # the back face looks toward -z

PIECES = (('Retopo_BackPlate', plate),)
