# -*- coding: utf-8 -*-
"""The back plate: one mesh for the flat back face and the T block under it (the face goes on from one to the
other). Back face z -0.229 (read -0.225 to -0.233; the blurred zones of the scan are a retouch: flat), outline
x +-0.348, y 0.215 to 0.600, stem x +-0.127 down to y 0.077. Four slots at each end, at the heights of the
nacelle slots, rounded at both ends (x 0.255 to 0.330), as on the photo. A rounded border goes round the outline
to the front edge (z -0.19), hidden in the nacelles and the body; along the top it runs on to z -0.115 as the deck
the four tubes lie on (into the top box and the nacelles)."""
import math
from kit import Mesh
from jwall import grid_sheet

ZB, ZF, ZTOP = -0.229, -0.190, -0.115
SLOT_Y = [0.3145 + 0.0645 * k for k in range(4)]
RIM = 0.019
half = [0.0, 0.04, 0.085, 0.121, 0.16, 0.20, 0.23, 0.251, 0.274, 0.2925, 0.311, 0.342]
COLS = [-x for x in half[:0:-1]] + half
STEM_ROWS = [0.083, 0.115, 0.15, 0.185]
MAIN_ROWS = [0.221, 0.252]
PATCH = []
for c in SLOT_Y:
    PATCH.append(len(STEM_ROWS) + len(MAIN_ROWS)); MAIN_ROWS += [c - 0.0322, c - 0.011, c + 0.011]
MAIN_ROWS += [SLOT_Y[-1] + 0.0322, 0.5745, 0.594]
ROWS = STEM_ROWS + MAIN_ROWS
NS = len(STEM_ROWS)

def plate():
    nk = len(COLS); kst = [k for k, x in enumerate(COLS) if abs(x) <= 0.1215]
    k_lo, k_hi = min(kst), max(kst)
    keep = lambda i, k: i >= NS or (k_lo <= k < k_hi)
    P = lambda x, y, d: (x, y, ZB + d)
    kr0, kr1 = COLS.index(0.251), COLS.index(0.342); kl0, kl1 = COLS.index(-0.342), COLS.index(-0.251)
    slots = []
    for i0, c in zip(PATCH, SLOT_Y):
        slots.append((kr0, kr1, i0, 0.274, 0.311, c)); slots.append((kl0, kl1, i0, -0.311, -0.274, c))
    m, G = grid_sheet(P, COLS, [(y, 0.0) for y in ROWS], slots, RIM, 0.025, keep=keep)
    # outline of the kept cells, walked CCW seen from the back (-z): list of (i, k)
    ring = []
    ring += [(NS, k) for k in range(0, k_lo)]                       # bottom of the main part, left
    ring += [(i, k_lo) for i in range(NS, 0, -1)]                   # down the stem, left side
    ring += [(0, k) for k in range(k_lo, k_hi)]                     # stem bottom
    ring += [(i, k_hi) for i in range(0, NS)]                       # up the stem, right side
    ring += [(NS, k) for k in range(k_hi, nk - 1)]                  # bottom of the main part, right
    ring += [(i, nk - 1) for i in range(NS, len(ROWS) - 1)]         # right side up
    ring += [(len(ROWS) - 1, k) for k in range(nk - 1, 0, -1)]      # top, right to left
    ring += [(i, 0) for i in range(len(ROWS) - 1, NS, -1)]          # left side down
    pts = [(COLS[k], ROWS[i]) for i, k in ring]; n = len(pts)
    def normal(j):
        a, b, c = pts[j - 1], pts[j], pts[(j + 1) % n]
        n1 = (b[1] - a[1], -(b[0] - a[0])); n2 = (c[1] - b[1], -(c[0] - b[0]))
        l1 = math.hypot(*n1) or 1; l2 = math.hypot(*n2) or 1; n1 = (n1[0] / l1, n1[1] / l1); n2 = (n2[0] / l2, n2[1] / l2)
        sx, sy = n1[0] + n2[0], n1[1] + n2[1]; l = math.hypot(sx, sy) or 1; sx, sy = sx / l, sy / l
        cosh = sx * n1[0] + sy * n1[1]; return sx / max(cosh, 0.5), sy / max(cosh, 0.5)
    N = [normal(j) for j in range(n)]
    # rows of the border: (outward offset, z)
    border = [(0.0045, ZB + 0.0008), (0.0062, ZB + 0.004), (0.006, ZF)]
    prev = [G[i][k] for i, k in ring]
    topi = len(ROWS) - 1
    for off, z in border:
        # along the top edge the last row runs forward as the plate top, under the fingers, into the top box
        zz = [ZTOP if (z == ZF and i == topi) else z for i, k in ring]
        cur = [m.v((p[0] + nn[0] * off, p[1] + nn[1] * off, q)) for p, nn, q in zip(pts, N, zz)]
        for j in range(n): m.q(prev[(j + 1) % n], prev[j], cur[j], cur[(j + 1) % n])
        prev = cur
    return m.V, [tuple(reversed(f)) for f in m.F]        # the back face looks toward -z

PIECES = (('Retopo_BackPlate', plate),)
