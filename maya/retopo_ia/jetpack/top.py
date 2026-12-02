# -*- coding: utf-8 -*-
"""Behind the tank dome, between the exhausts, read on sections x = 0.033, 0.066, 0.098, 0.135:
  - the top block: its back face stands at z -0.112 up to y 0.69, then leans forward to the top (y 0.758);
  - the handle: an arch that widens toward its feet (feet at x +-0.108, bar at y 0.842), rounded square section;
  - the four tubes: standing elbows, up from the plate top then forward into the block (x +-0.0285 and +-0.0855,
    r 0.027, back at z -0.213, top at y 0.668)."""
from kit import Mesh, extrude, tube, section_round

# block section (z, y): up the back face, round the top, down the front (in the dome), along the bottom
BOX = [(-0.097, 0.706), (-0.087, 0.722), (-0.080, 0.738), (-0.072, 0.752), (-0.055, 0.758), (-0.020, 0.758),
       (0.005, 0.750), (0.010, 0.720), (0.010, 0.660), (0.010, 0.598), (-0.060, 0.598), (-0.114, 0.598),
       (-0.112, 0.640), (-0.106, 0.685)]
BOX_X = 0.150

def box():
    st = [(-BOX_X - 0.003, 0.006), (-BOX_X - 0.001, 0.0018), (-BOX_X + 0.004, 0.0), (-0.10, 0.0), (-0.05, 0.0),
          (0.0, 0.0), (0.05, 0.0), (0.10, 0.0), (BOX_X - 0.004, 0.0), (BOX_X + 0.001, 0.0018), (BOX_X + 0.003, 0.006)]
    m = extrude(BOX, st, lambda u, v, t: (t, v, u))
    return m.V, m.F

def handle():
    sec = section_round(1.0, 12, 0.021, 0.030, sq=0.35)          # 0.042 in the plane of the arch, 0.060 deep
    z = -0.055
    half = [(0.108, 0.735), (0.101, 0.778), (0.090, 0.814), (0.069, 0.837), (0.030, 0.842)]
    path = [(-x, y, z) for x, y in half] + [(x, y, z) for x, y in half[::-1]]
    m = tube(path, sec, up=(0, 0, 1)); return m.V, m.F

TUBE_X = (-0.0855, -0.0285, 0.0285, 0.0855)
def finger(x):
    def f():
        sec = section_round(0.027, 12)
        path = [(x, 0.585, -0.186), (x, 0.6115, -0.186), (x, 0.6265, -0.182), (x, 0.6375, -0.171), (x, 0.6415, -0.156),
                (x, 0.6415, -0.100)]
        m = tube(path, sec, up=(1, 0, 0)); return m.V, m.F
    return f

PIECES = (('Retopo_TopBox', box), ('Retopo_Handle', handle)) + tuple(('Retopo_Tube%d' % (i + 1), finger(x)) for i, x in enumerate(TUBE_X))
