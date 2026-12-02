# -*- coding: utf-8 -*-
"""Behind the tank dome, between the exhausts, read on sections x = 0.033, 0.066, 0.098, 0.135:
  - the top block: its back face stands at z -0.112 up to y 0.69, then leans forward to the top (y 0.758);
  - the handle: straight bar and straight legs that open toward the feet, square section;
  - the four tubes: standing elbows, up from the plate top then forward into the block (x +-0.0285 and +-0.0855,
    r 0.027, back at z -0.213, top at y 0.668)."""
from kit import Mesh, extrude, tube, section_round, section_rect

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
    """Three straight runs, two sharp corners, square section (read: bar y 0.810 to 0.856, z -0.085 to -0.026, flat
    faces; legs at 33 deg from the vertical, outer corners at x +-0.084, feet toward the exhausts)."""
    sec = section_rect(0.022, 0.0295, 0.006)                     # 0.044 in the plane of the handle, 0.059 deep
    z = -0.0555
    half = [(0.139, 0.734), (0.117, 0.767), (0.0953, 0.800), (0.0735, 0.833), (0.025, 0.833)]   # collinear but for the corner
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
