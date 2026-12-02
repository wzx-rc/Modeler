# -*- coding: utf-8 -*-
"""The tank (tank side, +z): body and dome in one mesh (axis x 0, z 0.05, r 0.14; dome r 0.125 from y 0.68 to a
flat top at y 0.755), two collars (r 0.163) with a tab each at the front, a rivet on the bottom collar, two ribs
over the dome, the bottom cap. Read on sections x = 0, 0.06, 0.10 and the front views."""
import math
from kit import Mesh, revolve, extrude, tube, section_round

AX = (0.0, 0.05)
N = 32

def body():
    prof = [(0.130, 0.120), (0.140, 0.140), (0.140, 0.200), (0.140, 0.300), (0.140, 0.400), (0.140, 0.500),
            (0.140, 0.600), (0.128, 0.660), (0.125, 0.690), (0.123, 0.712), (0.117, 0.730), (0.106, 0.744),
            (0.088, 0.752), (0.065, 0.756)]
    m = revolve(prof, AX, N, cap_top=True); return m.V, m.F

def collar(y0, y1, r=0.163, rin=0.138):
    def f():
        e = 0.006
        prof = [(rin, y0), (r - e, y0), (r - 0.0018, y0 + 0.0018), (r, y0 + e), (r, (y0 + y1) / 2), (r, y1 - e),
                (r - 0.0018, y1 - 0.0018), (r - e, y1), (rin, y1)]
        m = revolve(prof, AX, N); return m.V, m.F
    return f

def tab(y0, y1, w=0.045):
    """A tab on the tank front, flush with the collar face (z of the collar at x 0), its other end in the collar."""
    def f():
        z0, z1 = AX[1] + 0.128, AX[1] + 0.161
        loop = [(-w, y0), (w, y0), (w, y1), (-w, y1)]
        loop = [(-w, y0 + 0.006), (-w + 0.006, y0), (w - 0.006, y0), (w, y0 + 0.006), (w, y1 - 0.006), (w - 0.006, y1),
                (-w + 0.006, y1), (-w, y1 - 0.006)]
        st = [(z0, 0.0), (z1 - 0.004, 0.0), (z1 - 0.0012, 0.0015), (z1, 0.005)]
        m = extrude(loop, st, lambda u, v, t: (u, v, t), caps=(False, True)); return m.V, m.F
    return f

def rivet():
    prof = [(0.013, 0.0), (0.012, 0.004), (0.009, 0.008), (0.0045, 0.0105), (0.001, 0.011)]
    # a half dome on the bottom collar front, axis along z
    m = revolve([(r, h) for r, h in prof[:-1]], (0.0, 0.0), 16, cap_top=True)
    V = [(x, 0.198 + z, AX[1] + 0.160 + y) for x, y, z in m.V]          # local y (height) -> world z
    return V, [tuple(reversed(q)) for q in m.F]

def rib(x):
    def f():
        sec = section_round(0.016, 8, 1.25, 0.9, sq=0.3)
        zf = AX[1] + math.sqrt(0.123 ** 2 - x * x)
        path = [(x, 0.690, zf + 0.004), (x, 0.722, zf - 0.002), (x, 0.748, zf - 0.030), (x, 0.760, zf - 0.075),
                (x, 0.762, -0.020), (x, 0.762, -0.075)]
        m = tube(path, sec, up=(1, 0, 0), ends=('dome', 'open'), dome=0.008); return m.V, m.F
    return f

def bottom():
    prof = [(0.140, 0.140), (0.130, 0.130), (0.128, 0.100), (0.124, 0.080), (0.115, 0.066), (0.100, 0.055),
            (0.080, 0.048)]
    m = revolve(prof[::-1], AX, N, cap_bottom=True)
    return m.V, m.F

PIECES = (('Retopo_Tank', body), ('Retopo_CollarTop', collar(0.583, 0.680)), ('Retopo_CollarBottom', collar(0.140, 0.250)),
          ('Retopo_TabTop', tab(0.530, 0.600, 0.058)), ('Retopo_TabBottom', tab(0.232, 0.292, 0.058)), ('Retopo_Rivet', rivet),
          ('Retopo_RibL', rib(0.065)), ('Retopo_RibR', rib(-0.065)), ('Retopo_TankBottom', bottom))
