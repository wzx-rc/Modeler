# -*- coding: utf-8 -*-
"""Retopo by reading: the front third of the gun (housing with 4 slots a side, two muzzles, sight, bottom plate).

Every size here was read on the scan (sections and close views), then rounded and set on the axes of the scan's
own mirror plane (FRAME below). The meshes are built by hand rules, all quads. Pieces are apart and may be open:
only what shows is meshed, and a piece's hidden border lies inside its neighbour.
  - the housing: one rounded profile (46 points) carried along X, its rows placed where the slots need them; its
    front is a plain face (a grid), its back is open (hidden in the pieces behind);
  - each slot: a ring of 10 quads between the grid and its mouth, 10 for its wall, 6 for its floor;
  - each muzzle: a piece of its own, a tube of rings of 32 set into the front face, its bore closed by a grid;
  - the sight and the bottom plate: pieces of their own, open underneath, set into the housing.
Run alone (python3 front.py out.obj) or in Maya: import front; front.build_in_maya().
"""
import math

# ---- the reading (mm) -------------------------------------------------------------------------------------------
R_LOW, R_TOP = 10.25, 9.6     # the profile's low and high rounds
Z_LOW, Z_TOP = 13.25, 12.3    # half width at the low rounds and under the high ones: the sides lean in
Y_LOW, Y_TOP = 64.75, 93.4    # the centres' heights of the low and high rounds (bottom 54.5, top 103.0)
Y_SIDE = 66.45                # the leaning side starts here
RIM = 1.8                     # the round of the front's rim, in 3 rows
X_RIM = 55.5 - RIM            # where it starts (the front face is at 55.5)
BACK = [(27.0, 1.0), (27.45, 0.74), (27.85, 0.29), (28.2, 0.08)]   # the back edge's round, an S: (x, share of the step)
BACK_LOW = [1.4] * 10 + [0.8] + [0.0] * 12      # under the plate's level the back edge stands further forward: by profile point
STEP, STEP_TOP = 1.55, 2.4    # the step down from the housing to what stands behind it: on the sides, on the top
NB = len(BACK)
XS = [x for x, _ in BACK] + [28.6, 32.5, 33.5, 34.6, 38.5, 42.5, 48.5, X_RIM] + [X_RIM + RIM * math.sin(math.radians(t)) for t in (30, 60, 90)]   # sections along X (33.5: the groove's bottom)
INSET = {NB + 8: RIM * (1 - math.cos(math.radians(30))), NB + 9: RIM * (1 - math.cos(math.radians(60))), NB + 10: RIM}   # the profile drawn in at a section: the rim's round
# The profile is not the same all along: how far each of its points is drawn in (mm along its normal, out if negative),
# from the bottom's middle to the top's middle (8 on the low round, 7 up the side, 8 on the high round)
FLANGE = [-0.75, -0.3, -0.22, -0.12, 0.0, 0.0, 0.0, -0.17] + [-0.2, -0.19, 0.1, 0.0, 0.0, 0.1, 0.2] + [0.28, 0.12, 0.15, 0.2, 0.26, 0.4, 0.5, 0.5]    # the flange behind the groove
BASE = [0.1, 0.12, 0.2, 0.3, 0.5, 0.32, 0.2, 0.08] + [0.0] * 7 + [0.0, 0.08, 0.1, 0.12, 0.15, 0.15, 0.1, -0.1]                                  # the housing itself
GROOVE = [0.4, 0.9, 1.0, 1.05, 0.9, 0.85, 0.9, 0.85] + [0.84, 0.72, 0.8, 0.9, 0.95, 0.9, 0.85] + [1.1, 1.3, 1.4, 1.4, 1.35, 1.5, 1.6, 1.35]         # the groove's depth under the housing
TAPER = [0.5, 0.5, 0.5, 0.48, 0.38, 0.38, 0.42, 0.3] + [0.25, 0.2, 0.18, 0.18, 0.18, 0.2, 0.25] + [0.5, 1.07, 1.12, 1.17, 1.17, 1.2, 0.85, 0.75]      # more at x = 53: the corners close in towards the muzzles
def _taper(x): return (min(max(x - 35.0, 0.0), X_RIM - 35.0) / 18.0) ** 1.7
def _in(k, j):
    """How far the profile's point k (0 .. 22, the same on both sides) is drawn in at the section j."""
    if j <= NB + 1: return FLANGE[k]
    if j == NB + 2: return BASE[k] + GROOVE[k]
    return BASE[k] + TAPER[k] * _taper(XS[j])
POCKET = (29.6, 34.2, 74.55, 79.0, (30.7, 32.0, 32.6, 33.0), (75.0, 78.0), 9.6)     # the pocket behind the groove: its mouth (x, x, y, y), its floor (4 x, 2 y, half width)
SLOT_C = [70.3, 78.0, 85.7, 93.4]; SLOT_H = 1.9; SLOT_IN = 0.5; SLOT_DEPTH = 1.5
MUZZLES = [(67.65, 1.0, 9.1), (88.65, -1.0, 9.3)]               # centre height, which way its ring starts (from the middle row), its radius
MID = 78.0                    # the row between the two muzzles
R_BORE, X_FLOOR = 4.75, 52.9
LIP = [(0.0, 57.6), (-0.2, 58.2), (-0.7, 58.7), (-1.3, 59.08), (-2.05, 59.38)]     # the muzzles' lip, a wide round: (radius less the muzzle's, x)
LIP_IN = [(5.6, 59.38), (5.1, 59.15), (4.75, 58.7)]                               # its round into the bore: (radius, x)
MUZZLE_IN = 51.5              # the muzzles' tubes start here, inside the housing
# the sight: its section across (y, half width) from the top's middle to its foot (the last point is in the housing),
# and, section by section along X, how far the top comes down (a leaning back, a steep front, both end in the housing)
SIGHT = [(108.0, 0.0), (108.0, 1.7), (107.9, 2.4), (107.55, 2.8), (107.0, 2.95), (103.6, 3.05), (101.6, 3.1)]
SIGHT_X = [(40.4, 5.8), (43.2, 0.75), (43.8, 0.15), (44.5, -0.1), (51.8, 0.15), (52.3, 0.4), (52.65, 1.0), (53.9, 5.8)]
# the bottom plate: a rail on a wider base. Section across (half width, level: 0 rail ... 1 base, lower by);
# then (x, the rail's underside, the base's underside); where they pass the housing's underside the piece is hidden
PAD = [(0.0, 0, 0.0), (2.9, 0, 0.0), (3.3, 0, 0.2), (3.65, 0.6, 0.0), (4.0, 1, -0.05), (6.0, 1, 0.0), (6.35, 1, 0.2), (6.7, 1, 0.85), (7.1, 1, 2.2)]
PAD_X = [(33.7, 55.0, 55.3), (34.4, 53.8, 54.6), (35.3, 52.7, 54.1), (36.3, 52.05, 53.55), (46.6, 52.1, 53.6), (47.0, 52.2, 53.95),
         (47.6, 52.45, 55.6), (49.0, 53.5, 55.8), (50.8, 55.0, 56.0)]
ZF = Z_TOP - R_TOP            # half width of the flat top
TOP_ARC = (0, 22.5, 33.75, 45, 56.25, 67.5, 78.75, 90)

# The scan's own mirror plane is not z = 0: it leans by about 1 degree round Y and 1.3 round X (fitted by mirroring
# the scan onto itself). Every piece is built round z = 0, then carried onto the scan by this frame (rows of the
# rotation, then the shift). PLACE = False keeps the pieces in their own frame.
FRAME = ((0.999854, 0.000199, 0.017068), (0.000199, 0.999727, -0.023364), (-0.017068, 0.023364, 0.999581))
SHIFT = (-0.0148, 0.0203, -0.8668)
PLACE = True

def _placed(V):
    if not PLACE: return list(V)
    return [tuple(FRAME[r][0] * p[0] + FRAME[r][1] * p[1] + FRAME[r][2] * p[2] + SHIFT[r] for r in range(3)) for p in V]

def lean(dz, per_x, per_y):
    """The scan is not straight: its grip and its rear end lean to one side of the gun's mirror plane. A frame that
    carries the plane z = 0 onto z = dz + per_x * x + per_y * y (read on the scan as the middle of its two sides)."""
    cx, cy = math.sqrt(1 - per_x ** 2), math.sqrt(1 - per_y ** 2)                  # a small turn round Y, then round X
    return ((cx, 0.0, -per_x), (-per_y * per_x, cy, -per_y * cx), (cy * per_x, per_y, cy * cx)), (0.0, 0.0, dz)

def local(piece, frame):
    """The piece laid by its own frame inside the gun's (its points stay symmetric: in Maya the frame goes on the node)."""
    rows, shift = frame
    def made():
        global PLACE
        keep = PLACE; PLACE = False
        try: V, F = piece()
        finally: PLACE = keep
        return _placed([tuple(rows[r][0] * p[0] + rows[r][1] * p[1] + rows[r][2] * p[2] + shift[r] for r in range(3)) for p in V]), F
    made.plain = piece; made.frame = frame; return made

def _side(y):
    """Half width of the leaning side at height y."""
    return Z_LOW + (Z_TOP - Z_LOW) * (min(max(y, Y_SIDE), Y_TOP) - Y_SIDE) / (Y_TOP - Y_SIDE)

def _profile():
    """The right half of the profile, bottom to top: (y, z, ny, nz)."""
    out = []
    for a in (90, 78.75, 67.5, 56.25, 45, 33.75, 22.5, 0):
        r = math.radians(a); out.append((Y_LOW - R_LOW * math.sin(r), Z_LOW - R_LOW + R_LOW * math.cos(r), -math.sin(r), math.cos(r)))
    for k in range(7): out.append((Y_SIDE + 3.85 * k, _side(Y_SIDE + 3.85 * k), 0.0, 1.0))
    for a in TOP_ARC:
        r = math.radians(a); out.append((Y_TOP + R_TOP * math.sin(r), ZF + R_TOP * math.cos(r), math.sin(r), math.cos(r)))
    return out

def _step(i, NP=46):
    """The step behind the housing at the profile's point i: deeper over the top, where the cover stands lower."""
    k = min(i % NP, NP - 1 - i % NP) - 15
    return STEP + (STEP_TOP - STEP) * math.sin(math.radians(TOP_ARC[k])) if k >= 0 else STEP

def housing():
    """The housing: (points, quads). Open at the back."""
    half = _profile(); NP = 2 * len(half)                       # 46
    prof = half + [(y, -z, ny, -nz) for (y, z, ny, nz) in reversed(half)]
    V = []; idx = {}; F = []
    def vid(p):
        k = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
        if k not in idx: idx[k] = len(V); V.append((float(p[0]), float(p[1]), float(p[2])))
        return idx[k]
    def quad(a, b, c, d): F.append([vid(a), vid(b), vid(c), vid(d)])
    def P(i, x, depth=0.0):
        y, z, ny, nz = prof[i % NP]; return (x, y - depth * ny, z - depth * nz)
    def PX(i, j): return P(i, XS[j] + (BACK_LOW[min(i % NP, NP - 1 - i % NP)] if j <= NB else 0.0), INSET.get(j, 0.0) + _in(min(i % NP, NP - 1 - i % NP), j) + (BACK[j][1] * _step(i) if j < NB else 0.0))
    # -- the housing's grid, less what the slots, the sight and the plate take
    skip = set()
    slot_rows = [(8, 9, 10), (10, 11, 12), (12, 13, 14), (14, 15, 16)]
    for lo, c, hi in slot_rows:
        for j in (NB + 4, NB + 5, NB + 6):
            for i in (lo, c): skip.add((i, j)); skip.add((NP - 2 - i, j))
    for i in (10, 11):
        for j in (NB, NB + 1, NB + 2): skip.add((i, j)); skip.add((NP - 2 - i, j))             # the pocket's place
    for j in range(len(XS) - 1):
        for i in range(NP):
            if (i, j) not in skip: quad(PX(i, j), PX(i + 1, j), PX(i + 1, j + 1), PX(i, j + 1))
    # -- the slots: a place on the side by (x, way along the profile, depth)
    ss = [half[k][0] for k in range(8, 16)] + [Y_TOP + R_TOP * math.radians(22.5)]                       # the way along the profile of its points 8 .. 16
    def drawn(x, s):
        """How far the surface is drawn in at (x, way along the profile): between the sections, between the points."""
        j = max(m for m in range(len(XS) - 1) if XS[m] <= x + 1e-9); t = (x - XS[j]) / (XS[j + 1] - XS[j])
        k = max(m for m in range(8) if ss[m] <= s + 1e-9); u = (s - ss[k]) / (ss[k + 1] - ss[k])
        return sum(w * v * (INSET.get(jj, 0.0) + _in(8 + kk, jj)) for jj, w in ((j, 1 - t), (j + 1, t)) for kk, v in ((k, 1 - u), (k + 1, u)))
    def S(x, s, depth, side):
        depth = depth + drawn(x, s)
        if s <= Y_TOP: y, z = s, _side(s) - depth
        else:
            a = (s - Y_TOP) / R_TOP; y = Y_TOP + (R_TOP - depth) * math.sin(a); z = ZF + (R_TOP - depth) * math.cos(a)
        return (x, y, side * z)
    q = math.sqrt(0.5)
    for side in (1.0, -1.0):
        for k, (lo, c, hi) in enumerate(slot_rows):
            s_lo, s_c = half[lo][0], half[c][0]
            s_hi = half[hi][0] if hi < 16 else Y_TOP + R_TOP * math.radians(22.5)
            x0, xl, xr, x1 = XS[NB + 4], XS[NB + 5], XS[NB + 6], XS[NB + 7]
            outer = [(x0, s_lo), (xl, s_lo), (xr, s_lo), (x1, s_lo), (x1, s_c), (x1, s_hi), (xr, s_hi), (xl, s_hi), (x0, s_hi), (x0, s_c)]
            def loop(h):
                return [(xl - h * q, s_c - h * q), (xl, s_c - h), (xr, s_c - h), (xr + h * q, s_c - h * q), (xr + h, s_c),
                        (xr + h * q, s_c + h * q), (xr, s_c + h), (xl, s_c + h), (xl - h * q, s_c + h * q), (xl - h, s_c)]
            O = [S(x, s, 0.0, side) for x, s in outer]
            M = [S(x, s, 0.0, side) for x, s in loop(SLOT_H)]
            B = [S(x, s, SLOT_DEPTH, side) for x, s in loop(SLOT_H - SLOT_IN)]
            for m in range(10):
                n = (m + 1) % 10
                quad(O[m], O[n], M[n], M[m]); quad(M[m], M[n], B[n], B[m])
            fl, fr = S(xl, s_c, SLOT_DEPTH, side), S(xr, s_c, SLOT_DEPTH, side)
            # floor: B0 low-left, B1 low xl, B2 low xr, B3 low-right, B4 right, B5 up-right, B6 up xr, B7 up xl, B8 up-left, B9 left
            quad(fl, B[9], B[0], B[1]); quad(fl, B[7], B[8], B[9]); quad(fl, B[1], B[2], fr); quad(fl, fr, B[6], B[7])
            quad(fr, B[2], B[3], B[4]); quad(fr, B[4], B[5], B[6])
    # -- the pocket behind the groove, on each side: its mouth is tied to the grid's points round it, leaning walls, a flat floor
    px0, px1, py0, py1, fx, fy, fz = POCKET; ym = (py0 + py1) / 2; fm = (fy[0] + fy[1]) / 2
    for side in (1.0, -1.0):
        ix = lambda i: i if side > 0 else NP - 1 - i
        O = [PX(ix(10), NB), PX(ix(10), NB + 1), PX(ix(10), NB + 2), PX(ix(10), NB + 3), PX(ix(11), NB + 3), PX(ix(12), NB + 3), PX(ix(12), NB + 2), PX(ix(12), NB + 1),
             PX(ix(12), NB), PX(ix(11), NB)]
        M = [S(x, y, 0.0, side) for x, y in ((px0, py0), (XS[NB + 1], py0), (XS[NB + 2], py0), (px1, py0), (px1, ym), (px1, py1), (XS[NB + 2], py1), (XS[NB + 1], py1), (px0, py1), (px0, ym))]
        B = [(x, y, side * fz) for x, y in ((fx[0], fy[0]), (fx[1], fy[0]), (fx[2], fy[0]), (fx[3], fy[0]), (fx[3], fm), (fx[3], fy[1]), (fx[2], fy[1]), (fx[1], fy[1]), (fx[0], fy[1]), (fx[0], fm))]
        for m in range(10):
            n = (m + 1) % 10; quad(O[m], O[n], M[n], M[m]); quad(M[m], M[n], B[n], B[m])
        fl, fr = (fx[1], fm, side * fz), (fx[2], fm, side * fz)
        quad(fl, B[9], B[0], B[1]); quad(fl, B[7], B[8], B[9]); quad(fl, B[1], B[2], fr); quad(fl, fr, B[6], B[7]); quad(fr, B[2], B[3], B[4]); quad(fr, B[4], B[5], B[6])
    # -- the front: a plain face, a grid whose corners are the middles of the profile's four rounds
    jf = len(XS) - 1; bot = [PX(i, jf) for i in [41, 42, 43, 44, 45, 0, 1, 2, 3, 4]]; top = [PX(i, jf) for i in [27, 26, 25, 24, 23, 22, 21, 20, 19, 18]]
    left = [PX(i, jf) for i in range(41, 26, -1)]; right = [PX(i, jf) for i in range(4, 19)]
    for q4 in _coons(bot, top, left, right): quad(*q4)
    return _placed(V), _outward(V, F)

def _mesh():
    V = []; idx = {}; F = []
    def vid(p):
        k = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
        if k not in idx: idx[k] = len(V); V.append((float(p[0]), float(p[1]), float(p[2])))
        return idx[k]
    def quad(a, b, c, d): F.append([vid(a), vid(b), vid(c), vid(d)])
    return V, F, quad

def _coons(bot, top, left, right):
    """The quads of a grid that fills four border lines (bot and top from left to right, left and right from bot
    to top; they share their corners)."""
    nu, nv = len(bot) - 1, len(left) - 1
    G = [[None] * (nv + 1) for _ in range(nu + 1)]
    for u in range(nu + 1): G[u][0] = bot[u]; G[u][nv] = top[u]
    for v in range(nv + 1): G[0][v] = left[v]; G[nu][v] = right[v]
    for u in range(1, nu):
        for v in range(1, nv):
            t, w = u / float(nu), v / float(nv)
            G[u][v] = tuple((1 - t) * G[0][v][k] + t * G[nu][v][k] + (1 - w) * G[u][0][k] + w * G[u][nv][k]
                            - ((1 - t) * (1 - w) * G[0][0][k] + t * (1 - w) * G[nu][0][k] + (1 - t) * w * G[0][nv][k] + t * w * G[nu][nv][k]) for k in range(3))
    return [[G[u][v], G[u + 1][v], G[u + 1][v + 1], G[u][v + 1]] for u in range(nu) for v in range(nv)]

def sheet(P, nu, nv, loop_u=False, inside=None):
    """An open piece: the grid of the points P(u, v), u in 0..nu, v in 0..nv (loop_u: u = nu joins u = 0)."""
    V, F, quad = _mesh()
    for u in range(nu):
        for v in range(nv): quad(P(u, v), P((u + 1) % nu if loop_u else u + 1, v), P((u + 1) % nu if loop_u else u + 1, v + 1), P(u, v + 1))
    return _placed(V), _outward(V, F, inside)

def dome(c, n, r, seg=4):
    """A small rivet is not modelled: half a ball set a little into the face (a quarter of its radius). c: the
    middle of the ring where it leaves the face, n: the face's normal there, r: the ring's radius. All quads:
    a cube's top and the upper half of its sides, blown round; open underneath."""
    V, F, quad = _mesh(); l = math.sqrt(sum(k * k for k in n)); n = [k / l for k in n]
    a = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0); d = sum(a[k] * n[k] for k in range(3))
    e1 = [a[k] - d * n[k] for k in range(3)]; l = math.sqrt(sum(k * k for k in e1)); e1 = [k / l for k in e1]
    e2 = (n[1] * e1[2] - n[2] * e1[1], n[2] * e1[0] - n[0] * e1[2], n[0] * e1[1] - n[1] * e1[0])
    R = r / math.sqrt(1 - 0.0625); o = [c[k] - 0.25 * R * n[k] for k in range(3)]; h = seg // 2
    def P(u, v, w):
        l = math.sqrt(u * u + v * v + w * w)
        return tuple(o[k] + R * (u * e1[k] + v * e2[k] + w * n[k]) / l for k in range(3))
    t = [math.tan(math.pi / 4 * (2.0 * i / seg - 1)) for i in range(seg + 1)]; tw = [math.tan(math.pi / 4 * i / h) for i in range(h + 1)]
    for i in range(seg):
        for j in range(seg): quad(P(t[i], t[j], 1), P(t[i + 1], t[j], 1), P(t[i + 1], t[j + 1], 1), P(t[i], t[j + 1], 1))
        for j in range(h):
            for su, sv in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                g = lambda ti, wj: P(su if su else ti, sv if sv else ti, wj)
                quad(g(t[i], tw[j]), g(t[i + 1], tw[j]), g(t[i + 1], tw[j + 1]), g(t[i], tw[j + 1]))
    return _placed(V), _outward(V, F)

def muzzle(k):
    """A muzzle: a tube set into the housing's front face (open inside it), a round lip, the bore and its floor."""
    V, F, quad = _mesh(); cy, way, R = MUZZLES[k]
    def circle(r, x): return [(x, cy + way * r * math.cos(math.radians(5.625 + 11.25 * m)), r * math.sin(math.radians(5.625 + 11.25 * m))) for m in range(32)]
    rings = [circle(R, MUZZLE_IN)] + [circle(R + dr, x) for dr, x in LIP] + [circle(r, x) for r, x in LIP_IN] + [circle(R_BORE, X_FLOOR)]
    for A, B in zip(rings[:-1], rings[1:]):
        for m in range(32): quad(A[m], A[(m + 1) % 32], B[(m + 1) % 32], B[m])
    C = rings[-1]; c = lambda m: C[(28 + m) % 32]
    for q4 in _coons([c(u) for u in range(9)], [c(24 - u) for u in range(9)], [c(32 - v) for v in range(9)], [c(8 + v) for v in range(9)]): quad(*q4)
    return _placed(V), _outward(V, F)

def sight():
    """The sight: a block set into the housing's top (open underneath), round edges, a leaning back, a steep front."""
    n = len(SIGHT); foot = SIGHT[-1][0]
    def P(u, v):
        x, down = SIGHT_X[u]; y, z = SIGHT[abs(v - (n - 1))]
        return (x, max(y - down, foot) if abs(v - (n - 1)) < n - 1 else foot, z if v >= n - 1 else -z)
    return sheet(P, len(SIGHT_X) - 1, 2 * (n - 1))

def pad():
    """The plate under the housing: a rail on a wider base, leaning ends; open above, where it is in the housing."""
    n = len(PAD)
    def P(u, v):
        x, rail, base = PAD_X[u]; z, level, low = PAD[abs(v - (n - 1))]
        return (x, rail + (base - rail) * level + low, z if v >= n - 1 else -z)
    return sheet(P, len(PAD_X) - 1, 2 * (n - 1))

PIECES = (('Retopo_Front', housing), ('Retopo_MuzzleLow', lambda: muzzle(0)), ('Retopo_MuzzleTop', lambda: muzzle(1)),
          ('Retopo_Sight', sight), ('Retopo_Pad', pad))

import seal
PIECES = tuple((name, seal.finish(piece, name)) for name, piece in PIECES)     # closed solids, held edges (seal.py)

def build():
    """Every piece as one list of points and quads (pieces apart)."""
    V, F = [], []
    for _, piece in PIECES:
        v, f = piece(); o = len(V); V += v; F += [[i + o for i in q] for q in f]
    return V, F

def _outward(V, F, inside=None, parts=1):
    """The faces all turned the same way, outward, and the mesh checked: four sides everywhere, no side held by
    more than two faces (a side held by one face is an open border: allowed where it is hidden), and no more than
    `parts` parts (2 for a piece that is the same open patch on both sides of the gun).
    inside: a point inside the piece (by default the mean of its points)."""
    E = {}
    for fi, f in enumerate(F):
        if len(f) != 4 or len(set(f)) != 4: raise ValueError('a face is not a quad: %s' % ([tuple(round(c, 2) for c in V[i]) for i in f],))
        for a, b in zip(f, f[1:] + f[:1]): E.setdefault((min(a, b), max(a, b)), []).append((fi, a, b))
    bad = [k for k, l in E.items() if len(l) > 2]
    if bad: raise ValueError('%d sides held by more than two faces, first %s' % (len(bad), [tuple(round(c, 2) for c in V[i]) for i in bad[0]]))
    c = inside or tuple(sum(p[k] for p in V) / len(V) for k in range(3))
    F = [list(f) for f in F]; seen = set(); count = 0
    for f0 in range(len(F)):
        if f0 in seen: continue
        count += 1; seen.add(f0); todo = [f0]; part = [f0]
        while todo:
            fi = todo.pop(); f = F[fi]
            for a, b in zip(f, f[1:] + f[:1]):
                for fj, _, _ in E[(min(a, b), max(a, b))]:
                    if fj == fi or fj in seen: continue
                    g = F[fj]
                    if any(g[k] == a and g[(k + 1) % len(g)] == b for k in range(len(g))): g.reverse()
                    seen.add(fj); todo.append(fj); part.append(fj)
        out = 0.0
        for fi in part:
            p = [V[i] for i in F[fi]]; m = [sum(q[k] for q in p) / 4.0 - c[k] for k in range(3)]
            d1 = [p[2][k] - p[0][k] for k in range(3)]; d2 = [p[3][k] - p[1][k] for k in range(3)]
            out += m[0] * (d1[1] * d2[2] - d1[2] * d2[1]) + m[1] * (d1[2] * d2[0] - d1[0] * d2[2]) + m[2] * (d1[0] * d2[1] - d1[1] * d2[0])
        if out < 0:
            for fi in part: F[fi].reverse()
    if count > parts: raise ValueError('the piece is in %d parts' % count)
    return F

def borders(F):
    """How many sides of the mesh are open (held by one face)."""
    E = {}
    for f in F:
        for a, b in zip(f, f[1:] + f[:1]): E[(min(a, b), max(a, b))] = E.get((min(a, b), max(a, b)), 0) + 1
    return sum(1 for c in E.values() if c == 1)

def write_obj(path, V, F):
    with open(path, 'w') as f:
        f.write('# Forme retopo by reading: front third of the gun, mm\n')
        for p in V: f.write('v %.5f %.5f %.5f\n' % p)
        for q in F: f.write('f ' + ' '.join(str(i + 1) for i in q) + '\n')

def to_maya(name, piece, scale=0.1):
    """One piece made in the open Maya scene (Maya works in cm: scale 0.1). Its points stay in the piece's own
    frame, symmetric round z = 0; its node carries the frame that lays it on the scan (zero it for a straight piece)."""
    import maya.api.OpenMaya as om, maya.cmds as cmds
    global PLACE
    keep = PLACE; PLACE = False
    try: V, F = getattr(piece, 'plain', piece)()
    finally: PLACE = keep
    fn = om.MFnMesh(); fn.create(om.MPointArray([om.MPoint(p[0] * scale, p[1] * scale, p[2] * scale) for p in V]), [len(f) for f in F], [i for f in F for i in f])
    tr = cmds.rename(om.MFnDagNode(fn.parent(0)).fullPathName(), name)
    cmds.sets(tr, e=True, forceElement='initialShadingGroup'); cmds.polySoftEdge(tr, angle=30, ch=False)
    R, T = FRAME, SHIFT
    if hasattr(piece, 'frame'):                             # the piece's own frame first, then the gun's
        (r, t) = piece.frame
        R = tuple(tuple(sum(FRAME[i][k] * r[k][j] for k in range(3)) for j in range(3)) for i in range(3))
        T = tuple(sum(FRAME[i][k] * t[k] for k in range(3)) + SHIFT[i] for i in range(3))
    if keep:
        m = [R[c][r] for r in range(3) for c in range(3)]
        cmds.xform(tr, matrix=m[0:3] + [0.0] + m[3:6] + [0.0] + m[6:9] + [0.0] + [T[0] * scale, T[1] * scale, T[2] * scale, 1.0])
    return tr

def build_in_maya(scale=0.1):
    return [to_maya(name, piece, scale) for name, piece in PIECES]

if __name__ == '__main__':
    import sys
    for name, piece in PIECES:
        V, F = piece(); print('%s: %d points, %d quads, %d open sides' % (name, len(V), len(F), borders(F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
