# -*- coding: utf-8 -*-
"""Retopo by reading: the front third of the gun (housing, two muzzles, 4 slots a side, sight, bottom plate).

Every size here was read on the scan (sections and close views), then rounded and set on the axes of the scan's
own mirror plane (FRAME below). The mesh is built by hand rules, all quads:
  - the housing: one rounded profile (46 points) carried along X, its rows placed where the slots need them;
  - each slot: a ring of 10 quads between the grid and its mouth, 10 for its wall, 6 for its floor;
  - the front face: two rings of 32 quads that turn round the muzzles and end on the profile;
  - each muzzle: rings of 32, its bore closed by a grid of 8 x 8.
Run alone (python3 front.py out.obj) or in Maya: import front; front.build_in_maya().
"""
import math

# ---- the reading (mm) -------------------------------------------------------------------------------------------
R_LOW, R_TOP = 10.25, 9.6     # the profile's low and high rounds
Z_LOW, Z_TOP = 13.25, 12.3    # half width at the low rounds and under the high ones: the sides lean in
Y_LOW, Y_TOP = 64.75, 93.4    # the centres' heights of the low and high rounds (bottom 54.5, top 103.0)
Y_SIDE = 66.45                # the leaning side starts here
RIM = 2.5                     # the round of the front's rim, in 3 rows
BACK = [(27.0, 1.0), (27.45, 0.74), (27.85, 0.29), (28.2, 0.08)]   # the back edge's round, an S: (x, share of the step)
STEP, STEP_TOP = 1.55, 2.4    # the step down from the housing to what stands behind it: on the sides, on the top
NB = len(BACK)
XS = [x for x, _ in BACK] + [28.6, 33.0, 33.5, 34.0, 38.5, 42.5, 48.5, 53.0] + [53.0 + RIM * math.sin(math.radians(t)) for t in (30, 60, 90)]   # sections along X (33.5: the groove's bottom)
INSET = {NB + 2: 0.4, NB + 8: RIM * (1 - math.cos(math.radians(30))), NB + 9: RIM * (1 - math.cos(math.radians(60))), NB + 10: RIM}   # the profile drawn in at a section
SLOT_C = [70.3, 78.0, 85.7, 93.4]; SLOT_H = 1.9; SLOT_IN = 0.5; SLOT_DEPTH = 1.5
MUZZLES = [(67.5, 1.0), (88.5, -1.0)]                           # centre height, which way its ring starts (from the middle row)
MID = 78.0                    # the row between the two muzzles
R_OUT, R_BORE, X_TIP, X_FLOOR = 9.5, 4.5, 59.5, 53.0
LIP = 1.5                     # the round of the muzzles' lip, in 2 rows
SIGHT_TOP, SIGHT_BACK = 108.0, 44.5
PLATE_Y = 52.0; PLATE_X = (35.5, 47.0)   # its underside, shorter than its foot (leaning ends)
R_BACK = 7.0                  # the back's two discs (a hidden cap)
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

def build():
    """The mesh: (points, quads)."""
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
    def PX(i, j): return P(i, XS[j], INSET.get(j, 0.0) + (BACK[j][1] * _step(i) if j < NB else 0.0))
    # -- the housing's grid, less what the slots, the sight and the plate take
    skip = set()
    slot_rows = [(8, 9, 10), (10, 11, 12), (12, 13, 14), (14, 15, 16)]
    for lo, c, hi in slot_rows:
        for j in (NB + 4, NB + 5, NB + 6):
            for i in (lo, c): skip.add((i, j)); skip.add((NP - 2 - i, j))
    for j in (NB + 5, NB + 6): skip.add((22, j))
    plate_i = [43, 44, 45, 0, 1]
    for j in (NB + 3, NB + 4, NB + 5):
        for i in plate_i: skip.add((i, j))
    for j in range(len(XS) - 1):
        for i in range(NP):
            if (i, j) not in skip: quad(PX(i, j), PX(i + 1, j), PX(i + 1, j + 1), PX(i, j + 1))
    # -- the slots: a place on the side by (x, way along the profile, depth)
    def S(x, s, depth, side):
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
    # -- the sight: the top's two faces raised, its back leaning
    xb, xm, xf = XS[NB + 5], XS[NB + 6], XS[NB + 7]; yt = Y_TOP + R_TOP
    for z in (ZF, -ZF):
        quad((xb, yt, z), (xm, yt, z), (xm, SIGHT_TOP, z), (SIGHT_BACK, SIGHT_TOP, z))
        quad((xm, yt, z), (xf, yt, z), (xf, SIGHT_TOP, z), (xm, SIGHT_TOP, z))
    quad((xb, yt, ZF), (xb, yt, -ZF), (SIGHT_BACK, SIGHT_TOP, -ZF), (SIGHT_BACK, SIGHT_TOP, ZF))
    quad((xf, yt, ZF), (xf, yt, -ZF), (xf, SIGHT_TOP, -ZF), (xf, SIGHT_TOP, ZF))
    quad((SIGHT_BACK, SIGHT_TOP, ZF), (SIGHT_BACK, SIGHT_TOP, -ZF), (xm, SIGHT_TOP, -ZF), (xm, SIGHT_TOP, ZF))
    quad((xm, SIGHT_TOP, ZF), (xm, SIGHT_TOP, -ZF), (xf, SIGHT_TOP, -ZF), (xf, SIGHT_TOP, ZF))
    # -- the plate under: the bottom's faces lowered
    pi = [43, 44, 45, 46, 47, 48]                               # (46 = 0, 47 = 1, 48 = 2: the profile's points across the plate)
    def low(i, j): p = PX(i, j); return (PLATE_X[0] if j == NB + 3 else PLATE_X[1] if j == NB + 6 else p[0], PLATE_Y, p[2])
    for j in (NB + 3, NB + 4, NB + 5):
        for a, b in zip(pi[:-1], pi[1:]): quad(low(a, j), low(b, j), low(b, j + 1), low(a, j + 1))
        for i in (pi[0], pi[-1]): quad(PX(i, j), PX(i, j + 1), low(i, j + 1), low(i, j))
    for j in (NB + 3, NB + 6):
        for a, b in zip(pi[:-1], pi[1:]): quad(PX(a, j), PX(b, j), low(b, j), low(a, j))
    # -- the front and the back: two rings of 32 round the muzzles, from the profile and the middle row
    mids = [10.5 * math.tan(math.radians(5.625 + 11.25 * k)) for k in range(4)]
    def ring_border(j, upper):
        row = list(range(11, 23)) if upper else list(range(11, -1, -1)); x = XS[j]
        b = [(x, MID, z) for z in mids] + [PX(i, j) for i in row] + [PX(NP - 1 - i, j) for i in reversed(row)] + [(x, MID, -z) for z in reversed(mids)]
        return b
    def circle(cy, way, r, x):
        return [(x, cy + way * r * math.cos(math.radians(5.625 + 11.25 * m)), r * math.sin(math.radians(5.625 + 11.25 * m))) for m in range(32)]
    def band(A, B):
        for m in range(32):
            n = (m + 1) % 32; quad(A[m], A[n], B[n], B[m])
    def disc(C):
        """A circle of 32 points closed by a grid of 8 x 8 (its sides the circle's four quarters)."""
        m0 = 28
        def Bp(m): return C[(m0 + m) % 32]
        G = [[None] * 9 for _ in range(9)]
        for u in range(9): G[u][0] = Bp(u); G[u][8] = Bp(24 - u)
        for v in range(9): G[8][v] = Bp(8 + v); G[0][v] = Bp(32 - v)
        for u in range(1, 8):
            for v in range(1, 8):
                t, w = u / 8.0, v / 8.0
                G[u][v] = tuple((1 - t) * G[0][v][k] + t * G[8][v][k] + (1 - w) * G[u][0][k] + w * G[u][8][k]
                                - ((1 - t) * (1 - w) * G[0][0][k] + t * (1 - w) * G[8][0][k] + (1 - t) * w * G[0][8][k] + t * w * G[8][8][k]) for k in range(3))
        for u in range(8):
            for v in range(8): quad(G[u][v], G[u + 1][v], G[u + 1][v + 1], G[u][v + 1])
    xf = XS[-1]; xk = XS[0]
    for cy, way in MUZZLES:
        upper = way < 0
        rings = [ring_border(len(XS) - 1, upper), circle(cy, way, R_OUT, xf), circle(cy, way, R_OUT, X_TIP - LIP),
                 circle(cy, way, R_OUT - LIP * (1 - q), X_TIP - LIP * (1 - q)), circle(cy, way, R_OUT - LIP, X_TIP),
                 circle(cy, way, R_BORE + 0.5, X_TIP), circle(cy, way, R_BORE, X_TIP - 0.5), circle(cy, way, R_BORE, X_FLOOR)]
        for a, b in zip(rings[:-1], rings[1:]): band(a, b)
        disc(rings[-1])
        k0 = circle(cy, way, R_BACK, xk); band(ring_border(0, upper), k0); disc(k0)
    return _placed(V), _outward(V, F)

def _outward(V, F):
    """The faces all turned the same way, outward (and the mesh checked: closed, every side held by two faces)."""
    E = {}
    for fi, f in enumerate(F):
        for a, b in zip(f, f[1:] + f[:1]): E.setdefault((min(a, b), max(a, b)), []).append((fi, a, b))
    bad = [k for k, l in E.items() if len(l) != 2]
    if bad: raise ValueError('%d sides not held by two faces, first %s' % (len(bad), [tuple(round(c, 2) for c in V[i]) for i in bad[0]]))
    seen = {0}; todo = [0]; F = [list(f) for f in F]
    while todo:
        fi = todo.pop(); f = F[fi]
        for a, b in zip(f, f[1:] + f[:1]):
            for fj, _, _ in E[(min(a, b), max(a, b))]:
                if fj == fi or fj in seen: continue
                g = F[fj]
                if any(g[k] == a and g[(k + 1) % len(g)] == b for k in range(len(g))): g.reverse()
                seen.add(fj); todo.append(fj)
    if len(seen) != len(F): raise ValueError('%d pieces apart' % 2)
    vol = 0.0
    for f in F:
        p0 = V[f[0]]
        for k in range(1, len(f) - 1):
            a, b = V[f[k]], V[f[k + 1]]
            vol += (p0[0] * (a[1] * b[2] - a[2] * b[1]) - p0[1] * (a[0] * b[2] - a[2] * b[0]) + p0[2] * (a[0] * b[1] - a[1] * b[0])) / 6.0
    if vol < 0: F = [f[::-1] for f in F]
    return F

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
    try: V, F = piece()
    finally: PLACE = keep
    fn = om.MFnMesh(); fn.create(om.MPointArray([om.MPoint(p[0] * scale, p[1] * scale, p[2] * scale) for p in V]), [len(f) for f in F], [i for f in F for i in f])
    tr = cmds.rename(om.MFnDagNode(fn.parent(0)).fullPathName(), name)
    cmds.sets(tr, e=True, forceElement='initialShadingGroup'); cmds.polySoftEdge(tr, angle=30, ch=False)
    if keep:
        m = [FRAME[c][r] for r in range(3) for c in range(3)]
        cmds.xform(tr, matrix=m[0:3] + [0.0] + m[3:6] + [0.0] + m[6:9] + [0.0] + [SHIFT[0] * scale, SHIFT[1] * scale, SHIFT[2] * scale, 1.0])
    return tr

def build_in_maya(name='Retopo_Front', scale=0.1):
    return to_maya(name, build, scale)

if __name__ == '__main__':
    import sys
    V, F = build()
    print('%d points, %d faces, all of 4 sides: %s' % (len(V), len(F), all(len(f) == 4 for f in F)))
    if len(sys.argv) > 1: write_obj(sys.argv[1], V, F)
