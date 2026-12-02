# -*- coding: utf-8 -*-
"""The two exhausts: three round tiers with round shoulders, one mesh each (the ledges carry the surface from one
tier to the next),
holes read on the scan and set on their logical grid (Analyse IA, 2 Dec 2026):
  - bottom tier, tank side: 3-2-3 quincunx; the third hole of the bottom row (inner side) is missing on both
    exhausts of the scan: added;
  - middle tier: six holes at +-45, +-90, +-135 deg; the +90 one is crushed on the scan: made round like the others;
  - back side: as on the cleaner exhaust (the other one is damaged by a shard stuck to it).
Angles are taken from the outer side (0) toward the tank side (+90); the bottom of the tier is open in the nacelle.
Columns every 11.25 deg; a hole takes the 2 x 2 cells round a grid point: a quad ring to its rim, a holding ring,
a wall, a bottom ring and a bottom of 3 quads."""
import math
from kit import Mesh, mirror, disc_grid

AXIS = (0.265, -0.0625)
NC = 32
# profile (r, y) bottom to top; 'h' rows are hole rows
LOW = [(0.1247, 0.580), (0.1240, 0.6275), (0.1228, 0.650), (0.1222, 0.6725), (0.1215, 0.695), (0.1210, 0.7175),
       (0.1207, 0.740), (0.1206, 0.7625), (0.1205, 0.7735)]
LEDGE1 = [(0.1192, 0.7800), (0.1160, 0.7855), (0.1110, 0.7885), (0.1050, 0.7895), (0.0985, 0.7900)]
MID = [(0.0965, 0.7950), (0.0948, 0.8075), (0.0927, 0.8225), (0.0898, 0.845), (0.0874, 0.8675), (0.0866, 0.8800),
       (0.0862, 0.8880)]
LEDGE2 = [(0.0850, 0.8945), (0.0822, 0.8995), (0.0778, 0.9020), (0.0700, 0.9028), (0.0640, 0.9032)]
TOP = [(0.0620, 0.9075), (0.0617, 0.9200), (0.0610, 0.9450), (0.0603, 0.9650), (0.0598, 0.9770), (0.0588, 0.9860),
       (0.0560, 0.9935), (0.0510, 0.9980), (0.0440, 0.9996)]
PROFILE = LOW + LEDGE1 + MID + LEDGE2 + TOP
ROW = {round(y, 4): i for i, (r, y) in enumerate(PROFILE)}
HOLES_LOW = [(0.740, a) for a in (45, 90, 135, -45, -90)] + [(0.695, a) for a in (67.5, 112.5, -67.5, -112.5)] + \
            [(0.650, a) for a in (45, 90, 135, -45, -90)]
HOLES_MID = [(0.845, a) for a in (45, 90, 135, -45, -90, -135)]
RIM_LOW, RIM_MID, DEPTH = 0.0175, 0.0165, 0.0140       # the photo: about 0.0175; the scan closes them a little

def _surf(i, a):
    """Point of row i (may be fractional) at angle a (deg) and the inward radial direction."""
    i0 = min(int(math.floor(i)), len(PROFILE) - 2); t = i - i0
    r = PROFILE[i0][0] * (1 - t) + PROFILE[i0 + 1][0] * t; y = PROFILE[i0][1] * (1 - t) + PROFILE[i0 + 1][1] * t
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return (AXIS[0] + r * c, y, AXIS[1] + r * s), (-c, 0.0, -s), r

def exhaust():
    m = Mesh(); nr = len(PROFILE)
    G = [[m.v(_surf(i, k * 360.0 / NC)[0]) for k in range(NC)] for i in range(nr)]
    skip = set(); holes = []
    for y, a in HOLES_LOW + HOLES_MID:
        i = ROW[round(y, 4)]; k = int(round(a / (360.0 / NC))) % NC
        holes.append((i, k, RIM_LOW if y < 0.79 else RIM_MID))
        for di in (-1, 0): 
            for dk in (-1, 0): skip.add((i + di, (k + dk) % NC))
    for i in range(nr - 1):
        for k in range(NC):
            if (i, k) not in skip: m.q(G[i][k], G[i][(k + 1) % NC], G[i + 1][(k + 1) % NC], G[i + 1][k])
    for i, k, rim in holes:
        ring = [G[i][(k + 1) % NC], G[i + 1][(k + 1) % NC], G[i + 1][k], G[i + 1][(k - 1) % NC], G[i][(k - 1) % NC],
                G[i - 1][(k - 1) % NC], G[i - 1][k], G[i - 1][(k + 1) % NC]]          # CCW seen from outside, from angle 0
        a0 = k * 360.0 / NC; p0, inw, r = _surf(i, a0)
        loops = []
        for frac, dep in ((1.0, 0.0), (0.93, 0.0022), (0.86, DEPTH * 0.75), (0.55, DEPTH)):
            L = []
            for j in range(8):
                ang = math.radians(j * 45.0); du, dv = rim * frac * math.cos(ang), rim * frac * math.sin(ang)
                fi = i + dv / (PROFILE[i + 1][1] - PROFILE[i][1] if dv > 0 else PROFILE[i][1] - PROFILE[i - 1][1])
                p, n, rr = _surf(fi, a0 + math.degrees(du / r))
                L.append(m.v((p[0] + n[0] * dep, p[1], p[2] + n[2] * dep)))
            loops.append(L)
        for j in range(8):
            m.q(ring[j], ring[(j + 1) % 8], loops[0][(j + 1) % 8], loops[0][j])
        for A, B in zip(loops, loops[1:]):
            for j in range(8): m.q(A[j], A[(j + 1) % 8], B[(j + 1) % 8], B[j])
        b = loops[-1]; m.q(b[0], b[1], b[2], b[3]); m.q(b[4], b[5], b[6], b[7]); m.q(b[0], b[3], b[4], b[7])
    # flat cap: ring of the last row -> disc grid
    n = NC // 4; pts, quads, bnd = disc_grid(n); rt, yt = PROFILE[-1]; rin = rt * 0.82
    D = [m.v((AXIS[0] + rin * u, yt + 0.0002, AXIS[1] + rin * v)) for u, v in pts]
    for k in range(NC): m.q(G[nr - 1][k], G[nr - 1][(k + 1) % NC], D[bnd[(k + 1) % NC]], D[bnd[k]])
    for a, b, c, d in quads: m.q(D[a], D[b], D[c], D[d])
    return m.V, [tuple(reversed(f)) for f in m.F]          # built clockwise seen from outside

PIECES = (('Retopo_ExhaustL', exhaust), ('Retopo_ExhaustR', lambda: mirror(exhaust())))
