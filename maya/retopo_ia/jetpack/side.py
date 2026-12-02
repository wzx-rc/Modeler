# -*- coding: utf-8 -*-
"""On each outer side: the module (plate A x 0.40 to 0.445, z -0.125 to 0, y 0.215 to 0.555; plate B on it,
x 0.445 to 0.477, z -0.115 to -0.010, y 0.300 to 0.490) and the hose that runs up past it to the exhaust (round
tip against the exhaust, passes behind plate A, goes down into the U pipe). Under each nacelle a round boss; under the body the U pipe, one tube
from the bottom of one nacelle, down, across under the tank and the T block, up into the other nacelle.
Read on sections y 0.05 to 0.65, z -0.10 to 0.05 and x 0.45 to 0.47."""
import math
from kit import Mesh, extrude, tube, section_round, mirror

def _rbox(z0, z1, y0, y1, x0, x1, r=0.008):
    """Rounded box: section (z, y) rounded rectangle carried along x from x0 (open, hidden) to x1 (closed face)."""
    c = r * 0.29
    loop = [(z0 + r, y0), (z1 - r, y0), (z1 - c, y0 + c), (z1, y0 + r), (z1, y1 - r), (z1 - c, y1 - c), (z1 - r, y1),
            (z0 + r, y1), (z0 + c, y1 - c), (z0, y1 - r), (z0, y0 + r), (z0 + c, y0 + c)]
    st = [(x0, 0.0), (x1 - 0.006, 0.0), (x1 - 0.0018, 0.0018), (x1, 0.006)]
    m = extrude(loop, st, lambda u, v, t: (t, v, u), caps=(False, True))
    return m.V, [tuple(reversed(q)) for q in m.F]                  # (z, y, x) frame is left-handed

def plate_a(): return _rbox(-0.125, 0.0, 0.215, 0.555, 0.395, 0.445)
def plate_b(): return _rbox(-0.115, -0.010, 0.300, 0.490, 0.440, 0.477, r=0.007)

def hose():
    sec = section_round(0.018, 12)
    path = [(0.400, 0.715, -0.062), (0.408, 0.680, -0.062), (0.413, 0.620, -0.062), (0.414, 0.555, -0.062),
            (0.414, 0.400, -0.062), (0.414, 0.215, -0.062), (0.414, 0.170, -0.060), (0.400, 0.128, -0.045),
            (0.360, 0.108, -0.032), (0.300, 0.100, -0.026)]
    m = tube(path, sec, up=(1, 0, 0), ends=('dome', 'open'), dome=0.022); return m.V, m.F

def u_pipe():
    sec = section_round(0.040, 16)
    half = [(0.250, 0.175, -0.045), (0.250, 0.135, -0.040), (0.244, 0.100, -0.030), (0.226, 0.068, -0.018),
            (0.192, 0.047, -0.010), (0.145, 0.038, -0.006), (0.070, 0.038, -0.006)]
    path = half + [(0.0, 0.038, -0.006)] + [(-x, y, z) for x, y, z in half[::-1]]
    m = tube(path, sec, up=(0, 0, 1)); return m.V, m.F

def boss():
    """The round boss under each nacelle the U pipe comes out of (r 0.075, y 0.14 up into the nacelle)."""
    from kit import revolve
    prof = [(0.066, 0.140), (0.0715, 0.1415), (0.075, 0.146), (0.075, 0.175), (0.075, 0.225)]
    m = revolve(prof, (0.250, -0.045), 24, cap_bottom=True); return m.V, m.F

PIECES = (('Retopo_BossL', boss), ('Retopo_BossR', lambda: mirror(boss())),
          ('Retopo_SidePlateAL', plate_a), ('Retopo_SidePlateAR', lambda: mirror(plate_a())),
          ('Retopo_SidePlateBL', plate_b), ('Retopo_SidePlateBR', lambda: mirror(plate_b())),
          ('Retopo_HoseL', hose), ('Retopo_HoseR', lambda: mirror(hose())), ('Retopo_UPipe', u_pipe))
