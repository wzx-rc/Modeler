# -*- coding: utf-8 -*-
"""On each outer side, three plates one on the other, read on the scan (x > 0.40):
  A, z -0.130 to 0.009, y 0.265 to 0.548, up to x 0.444, corners cut;
  B, z -0.120 to 0.006, y 0.300 to 0.530, up to x 0.452, corners round;
  C, the raised L, z -0.116 to -0.009, y 0.322 to 0.483 with the top back corner taken out (z < -0.084 above
  y 0.424), up to x 0.476.
The hose runs up the side under the plates: above them it ends in a pointed tip against the exhaust, under them it
turns in under the nacelle, into the skirt.
Under the body: the cross pipe (a rounded square, 0.132 across, between x -0.186 and 0.186) and on each side the elbow (r 0.043) that
comes down out of the skirt and turns into it; two rivets on the front of the cross pipe."""
import math
from kit import Mesh, tube, section_round, mirror, slab, revolve

def _side(x_top, zs, ys, r, depth, keep=None, corner=0.2929):
    m = slab(zs, ys, lambda u, v, w: (x_top + w, v, u), r, depth, keep, corner, flip=True); return m.V, m.F

def plate_a():
    r = 0.006; c = 0.016
    zs = [-0.130 + r, -0.130 + r + c, -0.085, -0.040, 0.009 - r - c, 0.009 - r]
    ys = [0.265 + r, 0.265 + r + c, 0.340, 0.4065, 0.473, 0.548 - r - c, 0.548 - r]
    return _side(0.444, zs, ys, r, 0.050, corner=0.5)

def plate_b():
    r = 0.0035; c = 0.010
    zs = [-0.120 + r, -0.120 + r + c, -0.080, -0.035, 0.006 - r - c, 0.006 - r]
    ys = [0.300 + r, 0.300 + r + c, 0.360, 0.415, 0.470, 0.530 - r - c, 0.530 - r]
    return _side(0.452, zs, ys, r, 0.012)

def plate_c():
    r = 0.006; c = 0.009
    zs = [-0.116 + r, -0.116 + r + c, -0.084 + r - c, -0.084 + r, -0.084 + r + c, -0.045, -0.009 - r - c, -0.009 - r]
    ys = [0.322 + r, 0.322 + r + c, 0.370, 0.424 - r - c, 0.424 - r, 0.424 - r + c, 0.483 - r - c, 0.483 - r]
    keep = lambda i, j: not (i < 3 and j >= 4)
    return _side(0.476, zs, ys, r, 0.028, keep)

def hose_top():
    sec = section_round(1.0, 12, 0.0225, 0.022)
    path = [(0.412, 0.500, -0.052), (0.412, 0.560, -0.052), (0.412, 0.615, -0.052), (0.409, 0.645, -0.053),
            (0.403, 0.668, -0.054)]
    m = tube(path, sec, up=(1, 0, 0), ends=('open', 'dome'), dome=0.045); return m.V, m.F

def hose_bottom():
    sec = section_round(0.0275, 12)
    path = [(0.414, 0.320, -0.057), (0.414, 0.262, -0.057), (0.414, 0.232, -0.058), (0.409, 0.208, -0.061),
            (0.396, 0.188, -0.066), (0.376, 0.174, -0.071), (0.350, 0.168, -0.074)]
    m = tube(path, sec, up=(1, 0, 0)); return m.V, m.F

PZ, PY, RP, RX = -0.010, 0.065, 0.066, 0.043
SQ = 0.6                                              # the cross pipe is a rounded square (read: flat front, y 0 to 0.13)
def _sq(c): return math.copysign(abs(c) ** SQ, c)
def cross_pipe():
    """The wide cross pipe under the tank, its ends closing in round the elbows."""
    prof = [(RX - 0.004, 0.186), (RP - 0.014, 0.184), (RP - 0.004, 0.178), (RP, 0.166), (RP, 0.110), (RP, 0.055), (RP, 0.0)]
    m = Mesh(); n = 24; rings = []
    full = [(r, -x) for r, x in prof] + [(r, x) for r, x in prof[::-1][1:]]
    for r, x in full:
        rings.append([m.v((x, PY + r * _sq(math.cos(2 * math.pi * k / n)), PZ + r * _sq(math.sin(2 * math.pi * k / n)))) for k in range(n)])
    for A, B in zip(rings, rings[1:]):
        for k in range(n): m.q(A[k], A[(k + 1) % n], B[(k + 1) % n], B[k])
    return m.V, m.F

def elbow():
    sec = section_round(RX, 16)
    cx, cy = 0.205, 0.117
    arc = [(cx + RX * math.cos(math.radians(a)), cy + RX * math.sin(math.radians(a)), 0.0 + PZ * (-a / 90.0)) for a in (0, -22.5, -45, -67.5, -90)]
    arc = [(x, y - (0.117 - 0.043 - PY) * (-a / 90.0), z) for (x, y, z), a in zip(arc, (0, -22.5, -45, -67.5, -90))]
    path = [(cx + RX, 0.200, 0.0), (cx + RX, 0.150, 0.0)] + arc + [(0.150, PY, PZ)]
    m = tube(path, sec, up=(0, 0, 1)); return m.V, m.F

def pipe_rivet(x):
    def f():
        prof = [(0.0180, 0.0), (0.0168, 0.0057), (0.0132, 0.0106), (0.0072, 0.0135)]
        m = revolve(prof, (0.0, 0.0), 16, cap_top=True)
        V = [(x + u, 0.048 + w, 0.0527 + h) for u, h, w in m.V]        # on the flat front, local height -> world z
        return V, [tuple(reversed(q)) for q in m.F]
    return f

PIECES = (('Retopo_SidePlateAL', plate_a), ('Retopo_SidePlateAR', lambda: mirror(plate_a())),
          ('Retopo_SidePlateBL', plate_b), ('Retopo_SidePlateBR', lambda: mirror(plate_b())),
          ('Retopo_SidePlateCL', plate_c), ('Retopo_SidePlateCR', lambda: mirror(plate_c())),
          ('Retopo_HoseTopL', hose_top), ('Retopo_HoseTopR', lambda: mirror(hose_top())),
          ('Retopo_HoseBottomL', hose_bottom), ('Retopo_HoseBottomR', lambda: mirror(hose_bottom())),
          ('Retopo_ElbowL', elbow), ('Retopo_ElbowR', lambda: mirror(elbow())),
          ('Retopo_CrossPipe', cross_pipe), ('Retopo_PipeRivetL', pipe_rivet(0.105)), ('Retopo_PipeRivetR', pipe_rivet(-0.105)))
