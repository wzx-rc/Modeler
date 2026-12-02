# -*- coding: utf-8 -*-
"""The two nacelles (the bodies under the exhausts): a wall swept from y 0.212 to 0.607 along the section read
at the height of a bar between slots, round top and bottom edges, four slots in the front that run on round the
outer corner (read: slot centres y 0.3145 + k * 0.0645, height 0.033, depth 0.025, from x 0.195 to x 0.363).
The inner side (against the tank and the body) and the back (in the back plate) stay open: hidden.
Top: a band from the edge to a ring hidden under the exhaust. Bottom: a quad patch relaxed in the outline."""
import math
from kit import Mesh, mirror, disc_grid, patch as fill_patch
from jwall import Loop, wall

SECTION = [(0.150, 0.070), (0.158, 0.088), (0.172, 0.097), (0.195, 0.103), (0.225, 0.106), (0.255, 0.107),
           (0.285, 0.105), (0.310, 0.100), (0.330, 0.092), (0.348, 0.080), (0.362, 0.066), (0.374, 0.050),
           (0.384, 0.033), (0.391, 0.016), (0.395, 0.000), (0.396, -0.030), (0.396, -0.070), (0.396, -0.110),
           (0.396, -0.150), (0.390, -0.170), (0.370, -0.183), (0.350, -0.190), (0.330, -0.200)]
SLOT_Y = [0.3145 + 0.0645 * k for k in range(4)]
RIM = 0.019
Y0, Y1, R = 0.212, 0.607, 0.010

def _cols(loop):
    sa = loop.s_of_x(0.195); sb = loop.s_of_x(0.363, sa + 0.05)
    sl, sr = sa + RIM, sb - RIM
    n_in = 8
    inner = [sl - 0.03 * (1 + t) for t in range(2)][::-1]                  # k0-1, k0
    head = [inner[0] * j / 2 for j in range(2)]                            # from the start
    mid = [sl + (sr - sl) * j / n_in for j in range(n_in + 1)]
    tail0 = sr + 0.03; rest = loop.L - tail0
    tail = [tail0 + rest * j / 8 for j in range(9)]
    cols = head + inner + mid + tail
    k0 = len(head) + 1; k1 = k0 + n_in + 2
    return cols, k0, k1, sl, sr

def _rows():
    rows = [(Y0, R), (Y0 + 0.003, 0.0029), (Y0 + R, 0.0), (0.252, 0.0)]
    patch = []
    for c in SLOT_Y:
        patch.append(len(rows))
        rows += [(c - 0.0322, 0.0), (c - 0.011, 0.0), (c + 0.011, 0.0)]
    rows += [(SLOT_Y[-1] + 0.0322, 0.0), (0.5745, 0.0), (Y1 - R, 0.0), (Y1 - 0.003, 0.0029), (Y1, R)]
    return rows, patch

def nacelle():
    loop = Loop(SECTION); cols, k0, k1, sl, sr = _cols(loop); rows, patch = _rows()
    slots = [(k0, k1, i0, sl, sr, c) for i0, c in zip(patch, SLOT_Y)]
    m, G = wall(loop, cols, rows, slots, side=-1, rim=RIM, depth=0.028)
    n = len(cols); cx, cz = 0.265, -0.0625
    # top: band to a ring under the exhaust (open, hidden inside it)
    def ring(y, r, inset):
        out = []
        for k, s in enumerate(cols):
            x, z = loop.at(s); nx, nz = loop.inward(s, -1); x += nx * inset; z += nz * inset
            a = math.atan2(z - cz, x - cx); out.append(m.v((cx + r * math.cos(a), y, cz + r * math.sin(a))))
        return out
    top = ring(Y1, 0.105, R)
    for k in range(n - 1): m.q(G[-1][k], G[-1][k + 1], top[k + 1], top[k])
    m.q(G[-1][n - 1], G[-1][0], top[0], top[n - 1])
    # bottom: a quad patch relaxed inside the outline (24 points = a 6 x 6 grid)
    fill_patch(m, list(G[0])[::-1], Y0)
    return m.V, m.F, None, n

def piece():
    V, F, bot, n = nacelle(); return V, F

PIECES = (('Retopo_NacelleL', piece), ('Retopo_NacelleR', lambda: mirror(piece())))
