# -*- coding: utf-8 -*-
"""Behind the tank dome, between the exhausts: the top box (its back face slopes from the back plate up to the
handle), the handle (two posts and a bar, rounded square section) and the four tubes lying on the plate top
on the plate top in front of the box face (round ends at the back, the other end in the box). Read on sections x = 0, 0.06, 0.10, 0.14 and
y = 0.63 to 0.80."""
from kit import Mesh, extrude, tube, section_round

# top box section (z, y): starts on the slope, goes round the top, down the front (in the dome), along the bottom
BOX = [(-0.108, 0.715), (-0.100, 0.733), (-0.090, 0.747), (-0.075, 0.754), (-0.050, 0.757), (-0.020, 0.757),
       (0.005, 0.750), (0.010, 0.720), (0.010, 0.660), (0.010, 0.598), (-0.060, 0.598), (-0.126, 0.598),
       (-0.123, 0.635), (-0.117, 0.675)]
BOX_X = 0.150

def box():
    st = [(-BOX_X - 0.003, 0.006), (-BOX_X - 0.001, 0.0018), (-BOX_X + 0.004, 0.0), (-0.10, 0.0), (-0.05, 0.0),
          (0.0, 0.0), (0.05, 0.0), (0.10, 0.0), (BOX_X - 0.004, 0.0), (BOX_X + 0.001, 0.0018), (BOX_X + 0.003, 0.006)]
    m = extrude(BOX, st, lambda u, v, t: (t, v, u))
    return m.V, m.F

def handle():
    """Posts at x +-0.10, bar at y 0.838, z -0.055 (read: bar 0.053 deep, 0.036 high)."""
    sec = section_round(0.0265, 12, 0.70, 1.0, sq=0.35)
    z = -0.055
    path = [(-0.100, 0.735, z), (-0.100, 0.795, z), (-0.094, 0.822, z), (-0.075, 0.836, z), (-0.035, 0.839, z),
            (0.035, 0.839, z), (0.075, 0.836, z), (0.094, 0.822, z), (0.100, 0.795, z), (0.100, 0.735, z)]
    m = tube(path, sec, up=(0, 0, 1)); return m.V, m.F

TUBE_X = (-0.098, -0.033, 0.033, 0.098)
def finger(x):
    def f():
        sec = section_round(0.029, 12, 1.0, 1.2)            # lying on the plate top: bottom at y 0.6, top 0.67
        path = [(x, 0.635, -0.105), (x, 0.635, -0.150), (x, 0.635, -0.186)]
        m = tube(path, sec, up=(0, 1, 0), ends=('open', 'dome'), dome=0.029); return m.V, m.F
    return f

PIECES = (('Retopo_TopBox', box), ('Retopo_Handle', handle)) + tuple(('Retopo_Tube%d' % (i + 1), finger(x)) for i, x in enumerate(TUBE_X))
