# -*- coding: utf-8 -*-
"""The tank (tank side, +z), read on the scan: body and dome in one mesh (axis x 0, z 0.05, r 0.144; dome from
y 0.68 to a flat top at y 0.750). Two collars (r 0.171): each is one mesh with its tab, a trapezoid that goes
on from the collar face (down from the top collar, up from the bottom one), soft edges all round. A rivet on the
bottom collar. Two wide straps over the dome (|x| 0.025 to 0.066, 0.015 proud). Under the bottom collar: the crown
with its notches (r 0.136), the round plug (r 0.092) and the core seen through the notches."""
import math
from kit import Mesh, revolve, tube, section_round, slab

AX = (0.0, 0.05)
N = 32
RC = 0.171

def body():
    prof = [(0.134, 0.120), (0.144, 0.140), (0.144, 0.200), (0.144, 0.300), (0.144, 0.400), (0.144, 0.500),
            (0.144, 0.600), (0.144, 0.672), (0.143, 0.690), (0.139, 0.708), (0.130, 0.724), (0.116, 0.737),
            (0.096, 0.746), (0.070, 0.750)]
    m = revolve(prof, AX, N, cap_top=True); return m.V, m.F

def _band(r, vs, keep, edge, depth, n, corner=0.35, shift=0.0):
    """A band round the tank axis: u = arc length from the front (+z) toward +x, v = height.
    shift = 0.5 puts a cell (not a grid line) on the mirror plane, so that every other cell stays symmetric."""
    us = [2 * math.pi * r * ((k - shift) / n - 0.5) for k in range(n + 1)]
    to3d = lambda u, v, w: (AX[0] + (r + w) * math.sin(u / r), v, AX[1] + (r + w) * math.cos(u / r))
    m = slab(us, vs, to3d, edge, depth, keep, corner, wrap=True); return m.V, m.F

NCOL = 40                                             # 9 deg a column: the tab is 4 columns wide at the collar
TAB = lambda i: NCOL // 2 - 2 <= i < NCOL // 2 + 2
def collar_top():
    """Read: the tab is 0.050 wide (half) at the collar and narrows to its end at y 0.540: its sides slope all the
    way (one row of cells, the corner cut from the collar edge to the next column)."""
    e = 0.006; vs = [0.538 + e, 0.595 + e, 0.6335, 0.672 - e]
    return _band(RC, vs, lambda i, j: j >= 1 or TAB(i), e, 0.034, NCOL, corner=0.5)

def collar_bottom():
    e = 0.006; vs = [0.137 + e, 0.195, 0.252 - e, 0.290 - e]
    return _band(RC, vs, lambda i, j: j < 2 or TAB(i), e, 0.034, NCOL, corner=0.5)

def rivet():
    """Half sphere on the bottom collar front (read: r 0.017, 0.013 proud; Romain: bigger), axis along z."""
    prof = [(0.0195, 0.0), (0.0182, 0.0062), (0.0143, 0.0115), (0.0078, 0.0146)]
    m = revolve(prof, (0.0, 0.0), 16, cap_top=True)
    V = [(x, 0.207 + z, AX[1] + RC - 0.002 + y) for x, y, z in m.V]          # local y (height) -> world z
    return V, [tuple(reversed(q)) for q in m.F]

def strap(x):
    def f():
        sec = section_round(1.0, 12, 0.014, 0.0205, sq=0.35)       # (side, up) = (thickness, width along x)
        path = [(x, 0.655, 0.178), (x, 0.690, 0.178), (x, 0.716, 0.176), (x, 0.740, 0.161), (x, 0.753, 0.130),
                (x, 0.755, 0.085), (x, 0.755, 0.030), (x, 0.752, -0.030)]
        m = tube(path, sec, up=(1, 0, 0)); return m.V, m.F
    return f

def crown():
    """The ring under the bottom collar: 12 notches cut up from its bottom edge."""
    n = 24; e = 0.004; vs = [0.068 + e, 0.094, 0.130 - e]
    return _band(0.136, vs, lambda i, j: j >= 1 or i % 2 == 0, e, 0.026, n, corner=0.15, shift=0.5)

def core():
    prof = [(0.116, 0.050), (0.116, 0.090), (0.116, 0.132)]
    m = revolve(prof, AX, 24); return m.V, m.F

def plug():
    prof = [(0.060, 0.019), (0.078, 0.023), (0.088, 0.032), (0.092, 0.045), (0.092, 0.075)]
    m = revolve(prof, AX, 24, cap_bottom=True); return m.V, m.F

PIECES = (('Retopo_Tank', body), ('Retopo_CollarTop', collar_top), ('Retopo_CollarBottom', collar_bottom),
          ('Retopo_Rivet', rivet), ('Retopo_StrapL', strap(0.0455)), ('Retopo_StrapR', strap(-0.0455)),
          ('Retopo_Crown', crown), ('Retopo_TankCore', core), ('Retopo_Plug', plug))
