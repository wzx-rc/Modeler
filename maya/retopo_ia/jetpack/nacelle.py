# -*- coding: utf-8 -*-
"""The two nacelles (the bodies under the exhausts). Read on the scan: the front is a cylinder (r 0.172 round the
exhaust axis), the outer side is flat (x 0.400), the back is a flat face behind the back plate. The top is not
level: it goes up toward the tank (0.585 at the outer side, 0.640 at the tank), with a round edge. The back
face is hidden under the bevel of the back plate. Four slots in
the front, rounded rectangles (centres y 0.3145 + k * 0.0645, 0.038 high at the lip, 0.028 deep, x 0.185 to 0.363):
cut in the cylinder, they show as notches from the side. The inner side (against the tank) stays open: hidden.
Under each nacelle: the skirt (r 0.123, y 0.150 to 0.220); the elbow of the bottom pipe comes out of it."""
import math
from kit import Mesh, mirror, revolve
from jwall import Loop, wall

AX = (0.265, -0.0625); RN = 0.172
SECTION = [(0.138, 0.056)] + [(AX[0] + RN * math.cos(math.radians(a)), AX[1] + RN * math.sin(math.radians(a)))
                               for a in range(132, 47, -6)] + \
          [(0.390, 0.050), (0.397, 0.036), (0.400, 0.020), (0.400, -0.020), (0.400, -0.065), (0.400, -0.110),
           (0.400, -0.148), (0.398, -0.158), (0.390, -0.164), (0.372, -0.168), (0.352, -0.171), (0.330, -0.174)]
SLOT_Y = [0.3145 + 0.0645 * k for k in range(4)]
HALF_H = 0.019
RECT = (0.011, [(0.0, 0.0), (0.003, 0.0015), (0.006, 0.006), (0.0075, 0.023), (0.0095, 0.028)])
Y0, Y1, RB, RT = 0.216, 0.585, 0.016, 0.018
TOP_FROM = SLOT_Y[-1] + 0.0322

def top_rise(loop):
    """The top edge goes up toward the tank (read on both nacelles: 0.585 at the outer side, level to x 0.367, then
    +0.24 per unit of x: 0.612 at x 0.254, 0.630 at x 0.179)."""
    return lambda s: 0.24 * max(0.0, 0.367 - loop.at(s)[0])

def _cols(loop):
    sa = loop.s_of_x(0.185); sb = loop.s_of_x(0.363, sa + 0.05)
    n_in = 8
    inner = [sa - 0.011 - 0.02 * t for t in range(2)][::-1]               # k0-1, k0
    head = [inner[0] * j / 2 for j in range(2)]                           # from the start
    mid = [sa + 0.019 + (sb - sa - 0.038) * j / n_in for j in range(n_in + 1)]
    tail0 = sb + 0.011; rest = loop.L - tail0
    tail = [tail0 + rest * j / 9 for j in range(10)]
    cols = head + inner + mid + tail
    k0 = len(head) + 1; k1 = k0 + n_in + 2
    return cols, k0, k1, sa, sb

def _round(y, r, up):
    """Rows of a quarter round edge of radius r ending at y (up = the top edge)."""
    out = [(y - (r - r * math.sin(math.radians(a))) * (1 if up else -1), r * (1 - math.cos(math.radians(a)))) for a in (0, 30, 60, 90)]
    return out if up else out[::-1]

def _rows():
    rows = _round(Y0, RB, False) + [(0.252, 0.0)]
    patch = []
    for c in SLOT_Y:
        patch.append(len(rows))
        rows += [(c - 0.0322, 0.0), (c - 0.011, 0.0), (c + 0.011, 0.0)]
    rows += [(TOP_FROM, 0.0), (0.5535, 0.0)] + _round(Y1, RT, True)
    return rows, patch

def nacelle():
    loop = Loop(SECTION); cols, k0, k1, sa, sb = _cols(loop); rows, patch = _rows()
    slots = [(k0, k1, i0, sa, sb, c) for i0, c in zip(patch, SLOT_Y)]
    rise = top_rise(loop)
    m, G = wall(loop, cols, rows, slots, side=-1, rim=HALF_H, depth=0.028, rect=RECT, top=(rise, TOP_FROM))
    n = len(cols)
    def ring(y, r, lift=0.0):
        out = []
        for k, s in enumerate(cols):
            x, z = loop.at(s); a = math.atan2(z - AX[1], x - AX[0])
            rr = min(r, math.hypot(x - AX[0], z - AX[1]) - 0.022)
            out.append(m.v((AX[0] + rr * math.cos(a), y + lift * rise(s), AX[1] + rr * math.sin(a))))
        return out
    # top: a band from the edge up to a ring hidden in the exhaust (open); bottom: a band to a ring hidden in the skirt
    mid = ring(Y1 + 0.010, 0.140, 0.8); top = ring(Y1 + 0.022, 0.108, 0.6)
    for A, B in ((G[-1], mid), (mid, top)):
        for k in range(n - 1): m.q(A[k], A[k + 1], B[k + 1], B[k])
    bot = ring(Y0, 0.108)
    for k in range(n - 1): m.q(G[0][k + 1], G[0][k], bot[k], bot[k + 1])
    return m.V, m.F

def skirt():
    prof = [(0.100, 0.150), (0.112, 0.150), (0.119, 0.152), (0.123, 0.158), (0.123, 0.190), (0.123, 0.222)]
    m = revolve(prof, AX, 24, cap_bottom=True); return m.V, m.F

PIECES = (('Retopo_NacelleL', nacelle), ('Retopo_NacelleR', lambda: mirror(nacelle())),
          ('Retopo_SkirtL', skirt), ('Retopo_SkirtR', lambda: mirror(skirt())))
