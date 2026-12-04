# -*- coding: utf-8 -*-
"""Ork head (HEAD_GPT_Origin.obj): retopo by reading of the green jaw and its two screws. 4 Dec 2026.

python3 jaw.py out.obj : the jaw and its two screws, in the scan OBJ's own units and axes (they sit on it).

Reading (scan units; local frame below):
- The scan is turned by 2.2 degrees round y and shifted by 0.81 in x. Local frame: X across (the jaw is built
  symmetric round X = 0), Y = the scan's y, Z forward (to the face). The pieces are built straight and symmetric,
  then laid on the scan by that frame.
- The jaw is a bucket of plate, open at the top and at the back: a front that leans out going up (by 0.265 per
  unit of height in the middle), two flat side plates (half width 24.7 at Z = 0, 21.2 at Z = 20: they close in by
  10 degrees towards the front, with 1 degree of draft), a floor under the chin (flat at Y 70.5 at the front,
  rising to 73-75 in the middle and to 84-86 along the side plates: a bowl). Plate 2.5 thick.
- Footprint seen from above (outer face at Y 86): FOOT, by sigma = the length along it from the middle of the
  front. The wall stands off it by d(sigma, Y) = A + B (Y - 86) (lean of the front, draft of the sides).
- Crown of teeth on the front: a V in the middle (Y 87.5), teeth at sigma +-4.5 (Y 94) and +-12 (Y 98.5), V at
  +-8.2 (Y 90) and +-21.5 (Y 90.3); then the side plate's top rises at 53 degrees to its front corner (sigma 32.5,
  Y 104.8) and runs flat (Y 105.3) to the back. The scan's crown is not symmetric (the teeth stand about one unit
  to the right of the middle, one side's slope is 3 units further back): the mean of both sides is used.
- Side plate's back edge leans: sigma 47 at the bottom (Y 85.8), 49.5 at the top. Its bottom edge (where it turns
  under into the floor) rises from Y 72.6 at the chin's corner to 85.8 at the back.
- Screws: one on each side plate, centre at sigma +-40.2, Y 96.6; head radius 4.9, 2.2 proud of the plate, flat
  top to radius 3.6 then a round edge; slot 1.0 wide, 1.3 deep, at 56 degrees (rising towards the back).
- Not modelled: the paint's chips and dents, the cracks of the scan, the ork's own teeth and lips behind the jaw.
"""
import math, os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

# ------------------------------------------------------------------ frame
O = np.array([0.81, 0.0, 0.0])
_ez = np.array([-0.039, 0.0, 1.0]); _ez /= np.linalg.norm(_ez)
R = np.stack([np.array([_ez[2], 0.0, -_ez[0]]), np.array([0.0, 1.0, 0.0]), _ez])
def to_scan(P): return np.asarray(P) @ R + O

T = 2.5            # plate thickness
# ------------------------------------------------------------------ footprint (right half; the left is its mirror)
FOOT = [(0.0, 0.000, 34.342), (1.0, 0.989, 34.209), (2.0, 1.986, 34.259), (3.0, 2.979, 34.150), (4.0, 3.953, 33.924),
        (5.0, 4.936, 33.746), (6.0, 5.894, 33.460), (7.0, 6.858, 33.194), (8.0, 7.789, 32.830), (9.0, 8.692, 32.400),
        (10.0, 9.592, 31.966), (11.0, 10.471, 31.489), (12.0, 11.299, 30.930), (13.0, 12.084, 30.310),
        (14.0, 12.865, 29.685), (15.0, 13.628, 29.039), (16.0, 14.351, 28.349), (17.0, 15.039, 27.623),
        (18.0, 15.716, 26.887), (19.0, 16.366, 26.128), (20.0, 16.998, 25.353), (21.0, 17.639, 24.585),
        (22.0, 18.214, 23.769), (23.0, 18.705, 22.897), (24.0, 19.159, 22.007), (25.0, 19.564, 21.093),
        (26.0, 19.999, 20.193), (27.0, 20.648, 19.435), (28.0, 21.314, 18.691), (29.0, 21.604, 17.742),
        (30.0, 21.776, 16.756), (35.0, 22.636, 11.831), (40.0, 23.495, 6.905), (45.0, 24.355, 1.980),
        (51.0, 25.386, -3.931)]
_FS, _FX, _FZ = (np.array(c) for c in zip(*FOOT))
# the 0.06 dent at sigma 1-3 is the scan's: the front is drawn smooth through it
_FZ[1:4] = [34.32, 34.27, 34.17]
LEAN_A = [(0, 0.6), (10, 0.5), (20, 0.3), (28, -0.1), (34, 0.2), (44, 0.1), (52, 0.0)]
LEAN_B = [(0, 0.265), (8, 0.24), (14, 0.18), (20, 0.11), (26, 0.055), (30, 0.0), (36, -0.02), (52, -0.02)]
def _tab(t, s): a, b = zip(*t); return float(np.interp(s, a, b))

def foot(sig):
    """Footprint point (X, Z) and its outward normal at sigma (negative: the left side)."""
    s = abs(sig); e = 0.05
    x, z = np.interp(s, _FS, _FX), np.interp(s, _FS, _FZ)
    x1, z1 = np.interp(s + e, _FS, _FX), np.interp(s + e, _FS, _FZ)
    x0, z0 = np.interp(max(s - e, 0), _FS, _FX), np.interp(max(s - e, 0), _FS, _FZ)
    tx, tz = x1 - x0, z1 - z0; l = math.hypot(tx, tz); nx, nz = tz / l, -tx / l
    if nz * 1 + nx * 0 < 0 and s < 1: nx, nz = -nx, -nz
    if s >= 1 and nx < 0: nx, nz = -nx, -nz
    if s < 1: nx, nz = 0.0, 1.0
    sg = -1.0 if sig < 0 else 1.0
    return np.array([sg * x, z]), np.array([sg * nx, nz])

def wall(sig, y):
    p, n = foot(sig); d = _tab(LEAN_A, abs(sig)) + _tab(LEAN_B, abs(sig)) * (y - 86.0)
    return np.array([p[0] + n[0] * d, y, p[1] + n[1] * d])

# ------------------------------------------------------------------ columns of the wall (right half, middle first)
# sigma at the bottom, sigma at the top, bottom Y, top Y
COLS = [(0.0, 87.5), (2.25, 90.75), (4.5, 94.0), (6.35, 92.0), (8.2, 90.0), (10.1, 94.25), (12.0, 98.5), (14.4, 96.2),
        (16.8, 94.4), (19.15, 92.4), (21.5, 90.3), (24.25, 93.9), (27.0, 97.5), (29.75, 101.2), (32.5, 104.4)]
BOTTOM = [72.0] * 9 + [72.2, 72.6, 74.9, 77.8, 79.7, 80.8, 81.6, 82.6, 83.6, 84.6, 85.4, 85.8]
TOP_BACK = [105.2, 105.3, 105.3, 105.3, 105.1, 104.4]
HOLDW = 0.3        # holding rows: this far from a hard edge
FADE = 1.6           # the floor takes the wall foot's height within this distance of it
def columns():
    """Right half, middle first: (sigma bottom, sigma top, Y bottom, Y top). A holding column beside the chin's
    corner (it holds the chin's bottom edge on the floor) and one before the back edge."""
    out = [(s, s, BOTTOM[i], y) for i, (s, y) in enumerate(COLS)]
    sb = np.linspace(35.0, 47.0, 6); st = np.linspace(35.0, 49.5, 6)
    for k in range(6): out.append((sb[k], st[k], BOTTOM[15 + k], TOP_BACK[k]))
    def between(a, b, f):
        return tuple(a[m] + (b[m] - a[m]) * f for m in range(4))
    a, b = out[NFRONT], out[NFRONT + 1]
    out.insert(NFRONT + 1, between(a, b, HOLDW / (b[0] - a[0])))
    a, b = out[-2], out[-1]
    out.insert(len(out) - 1, between(b, a, HOLDW / (b[0] - a[0])))
    return out
NR = 8             # rows of the wall (plus a holding row at the bottom and at the top)
NFRONT = 10        # the floor's corners are the columns +-NFRONT (the chin's corners)
def rows(yb, yt):
    e = HOLDW / (yt - yb)
    return [0.0, e] + [r / float(NR) for r in range(1, NR)] + [1.0 - e, 1.0]

# ------------------------------------------------------------------ floor heights (bottom face, Y by X >= 0, Z)
FLOOR_X = list(range(0, 27, 2)); FLOOR_Z = list(range(2, 31, 2))
FLOOR = [[73.4, 73.4, 73.5, 73.8, 75.1, 77.1, 79.1, 80.5, 81.2, 82.4, 83.7, 84.9, 86.7, 88.2],
         [73.2, 73.3, 73.5, 74.1, 75.7, 77.4, 78.7, 79.7, 80.5, 81.7, 83.1, 84.2, 85.4, 86.9],
         [73.4, 73.6, 73.9, 74.7, 76.4, 77.4, 78.2, 79.1, 79.9, 81.2, 82.6, 83.6, 84.9, 86.4],
         [74.4, 74.6, 75.1, 75.5, 76.3, 77.0, 77.8, 78.5, 79.5, 80.8, 82.1, 82.9, 85.4, 86.9],
         [74.8, 74.8, 75.0, 75.3, 75.9, 76.6, 77.2, 78.0, 79.2, 80.5, 81.6, 82.3, 85.0, 86.5],
         [74.4, 74.4, 74.6, 74.9, 75.5, 76.0, 76.6, 77.7, 79.0, 80.2, 81.0, 81.9, 84.8, 86.3],
         [73.9, 74.0, 74.1, 74.4, 74.8, 75.2, 76.2, 77.4, 78.6, 79.7, 80.4, 81.4, 82.9, 84.4],
         [73.3, 73.4, 73.5, 73.7, 73.9, 74.6, 75.6, 76.8, 77.9, 78.9, 79.5, 82.0, 83.5, 85.0],
         [72.6, 72.6, 72.7, 72.8, 73.0, 73.7, 74.8, 75.9, 76.8, 77.4, 78.5, 79.7, 80.9, 82.1],
         [71.9, 71.8, 71.9, 72.0, 72.1, 72.7, 73.4, 74.1, 74.6, 75.7, 76.9, 78.1, 79.3, 80.5],
         [71.1, 71.1, 71.0, 71.0, 71.0, 71.1, 71.4, 71.7, 72.1, 73.3, 74.5, 75.7, 76.9, 78.1],
         [70.6, 70.6, 70.6, 70.5, 70.3, 70.1, 70.1, 70.3, 71.1, 72.3, 73.5, 74.7, 75.9, 77.1],
         [70.6, 70.6, 70.5, 70.4, 70.3, 70.1, 70.0, 70.4, 71.6, 72.8, 74.0, 75.2, 76.4, 77.6],
         [70.7, 70.6, 70.5, 70.4, 70.4, 70.2, 71.5, 72.7, 73.9, 75.1, 76.3, 77.5, 78.7, 79.9],
         [70.8, 70.7, 70.7, 70.9, 71.3, 71.4, 72.6, 73.8, 75.0, 76.2, 77.4, 78.6, 79.8, 81.0]]
_FL = np.array(FLOOR)
def floor_y(x, z):
    x = min(abs(x), 25.99); z = min(max(z, 2.0), 29.99)
    i = (z - 2.0) / 2.0; j = x / 2.0; i0, j0 = int(i), int(j); fi, fj = i - i0, j - j0
    i1, j1 = min(i0 + 1, len(FLOOR_Z) - 1), min(j0 + 1, len(FLOOR_X) - 1)
    return float((_FL[i0, j0] * (1 - fj) + _FL[i0, j1] * fj) * (1 - fi) + (_FL[i1, j0] * (1 - fj) + _FL[i1, j1] * fj) * fi)

# ------------------------------------------------------------------ the jaw
def jaw_outer():
    """The outer face: wall grid (columns left back -> front -> right back, rows bottom -> top) and the floor
    (a patch held by the wall's bottom row on three sides and the back edge). Points, quads, the open border."""
    half = columns(); cols = [(-a, -b, yb, yt) for a, b, yb, yt in half[:0:-1]] + half
    nc = len(cols); V = []; F = []; nr = NR + 2
    W = np.zeros((nc, nr + 1), int)
    for c, (sb, st, yb, yt) in enumerate(cols):
        for r, t in enumerate(rows(yb, yt)):
            W[c, r] = len(V); V.append(wall(sb + (st - sb) * t, yb + (yt - yb) * t))
    for c in range(nc - 1):
        for r in range(nr):
            F.append([W[c, r], W[c + 1, r], W[c + 1, r + 1], W[c, r + 1]])
    mid = nc // 2; nf = NFRONT; ns = mid - nf          # floor: 2 nf across, ns from the front to the back
    G = np.full((2 * nf + 1, ns + 1), -1, int)
    for i in range(2 * nf + 1): G[i, 0] = W[mid - nf + i, 0]
    for j in range(ns + 1): G[0, j] = W[mid - nf - j, 0]; G[2 * nf, j] = W[mid + nf + j, 0]
    P = np.array(V)
    a, b = P[G[0, ns]], P[G[2 * nf, ns]]
    fx = np.array([P[G[i, 0]][0] for i in range(2 * nf + 1)]); fx = (fx - fx[0]) / (fx[-1] - fx[0])
    back = [a + (b - a) * fx[i] for i in range(2 * nf + 1)]
    for i in range(1, 2 * nf):
        q = back[i].copy(); q[1] = floor_y(q[0], q[2]); G[i, ns] = len(V); V.append(q)
    P = np.array(V)
    # Coons patch in X, Z (parameters by the borders' lengths); Y = the read floor, plus the border's own
    # difference to it faded out within FADE of the wall
    res = lambda k: P[k][1] - floor_y(P[k][0], P[k][2])
    def along(ids):
        L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P[ids][:, [0, 2]], axis=0), axis=1))]; return L / L[-1]
    EB = P[np.r_[G[:, 0], G[0, :], G[2 * nf, :]]][:, [0, 2]]
    uf, ub = along(G[:, 0]), along(G[:, ns]); vl, vr = along(G[0, :]), along(G[2 * nf, :])
    for i in range(1, 2 * nf):
        for j in range(1, ns):
            v = vl[j] * (1 - i / (2.0 * nf)) + vr[j] * i / (2.0 * nf); u = uf[i] * (1 - v) + ub[i] * v
            def blend(f):
                return ((1 - v) * f(G[i, 0]) + v * f(G[i, ns]) + (1 - u) * f(G[0, j]) + u * f(G[2 * nf, j])
                        - ((1 - u) * (1 - v) * f(G[0, 0]) + u * (1 - v) * f(G[2 * nf, 0]) + (1 - u) * v * f(G[0, ns]) + u * v * f(G[2 * nf, ns])))
            x = blend(lambda k: P[k][0]); z = blend(lambda k: P[k][2])
            dist = np.min(np.hypot(EB[:, 0] - x, EB[:, 1] - z)); fade = max(0.0, 1.0 - dist / FADE)
            y = floor_y(x, z) + blend(res) * fade      # the border's offset only close to it (the chin's round)
            G[i, j] = len(V); V.append(np.array([x, y, z]))
    for i in range(2 * nf):
        for j in range(ns):
            F.append([G[i, j], G[i, j + 1], G[i + 1, j + 1], G[i + 1, j]])
    # the open border, in order: left back edge up, the top, right back edge down, the floor's back edge
    border = [W[0, r] for r in range(nr + 1)] + [W[c, nr] for c in range(1, nc)] + [W[nc - 1, r] for r in range(nr - 1, -1, -1)] \
        + [G[i, ns] for i in range(2 * nf - 1, 0, -1)]
    return np.array(V), F, border

def _normals(V, F):
    N = np.zeros_like(V)
    for f in F:
        p = V[f]; n = np.cross(p[2] - p[0], p[3] - p[1]); N[f] += n
    return N / np.maximum(np.linalg.norm(N, axis=1), 1e-12)[:, None]

def _smooth_normals(V, F, sigma=1.2):
    """Vertex normals averaged over a few units (area and Gaussian weighted), so the inner face offset along
    them rounds the plate's inside corners instead of folding over itself where rows are closer than T."""
    A = np.zeros(len(V)); Nf = np.zeros_like(V)
    for f in F:
        p = V[f]; n = np.cross(p[2] - p[0], p[3] - p[1]) * 0.5; a = np.linalg.norm(n)
        A[f] += a / 4.0; Nf[f] += n
    Nv = Nf / np.maximum(np.linalg.norm(Nf, axis=1), 1e-12)[:, None]
    D2 = ((V[:, None, :] - V[None, :, :]) ** 2).sum(-1)
    W = np.exp(-D2 / (2 * sigma * sigma)) * A[None, :]; W[D2 > (3 * sigma) ** 2] = 0.0
    N = W @ Nv
    return N / np.maximum(np.linalg.norm(N, axis=1), 1e-12)[:, None]

def jaw():
    """The jaw as a closed plate: outer face, inner face T in, the rim round the open border."""
    V, F, border = jaw_outer()
    # faces outward: the front's middle quad must face +Z
    k = [i for i, f in enumerate(F) if abs(V[f].mean(0)[0]) < 2 and V[f].mean(0)[2] > 25 and V[f].mean(0)[1] > 78]
    p = V[F[k[0]]]
    if np.cross(p[2] - p[0], p[3] - p[1])[2] < 0: F = [f[::-1] for f in F]
    N = _smooth_normals(V, F)
    n = len(V); Vin = V - N * T
    Fall = [list(map(int, f)) for f in F] + [[int(i) + n for i in f[::-1]] for f in F]
    # the rim: a strip across the plate's edge, in three (a holding row beside each of its two hard edges)
    b = [int(i) for i in border]; nb = len(b); k = HOLDW / T
    V2 = [V, Vin, np.array([V[i] + (Vin[i] - V[i]) * k for i in b]), np.array([V[i] + (Vin[i] - V[i]) * (1 - k) for i in b])]
    r1 = lambda i: 2 * n + i; r2 = lambda i: 2 * n + nb + i
    for i in range(nb):
        j = (i + 1) % nb
        Fall.append([b[i], b[j], r1(j), r1(i)])
        Fall.append([r1(i), r1(j), r2(j), r2(i)])
        Fall.append([r2(i), r2(j), b[j] + n, b[i] + n])
    return np.vstack(V2), Fall

# ------------------------------------------------------------------ the screws
SCREW_SIG, SCREW_Y, SCREW_R, SCREW_H, SCREW_FLAT, SCREW_IN = 40.2, 96.6, 4.9, 2.2, 3.6, 0.8
SLOT_W, SLOT_D, SLOT_ANGLE = 1.0, 1.3, 56.0
def _head(r):
    if r <= SCREW_FLAT: return SCREW_H - 0.08 * (r / SCREW_FLAT) ** 2
    t = min((r - SCREW_FLAT) / (SCREW_R - SCREW_FLAT), 1.0)
    return 0.35 + (SCREW_H - 0.08 - 0.35) * math.sqrt(max(1 - t * t, 0.0))
def screw(side=1):
    """A slotted cheese head: a section across the slot swept along it, its ends closed. side 1: right (+X)."""
    c = wall(side * SCREW_SIG, SCREW_Y); p, n2 = foot(side * SCREW_SIG)
    nrm = np.array([n2[0], 0.0, n2[1]])                          # out of the plate
    tng = np.cross([0.0, 1.0, 0.0], nrm); tng /= np.linalg.norm(tng)
    if side * tng[2] > 0: tng = -tng                             # (sigma growing: towards the back)
    up = np.array([0.0, 1.0, 0.0]); a = math.radians(SLOT_ANGLE)
    eu = math.cos(a) * tng + math.sin(a) * up                    # along the slot
    ev = np.cross(nrm, eu)                                       # across it
    w0, w1 = SLOT_W / 2.0, SLOT_W / 2.0 * 0.85; e = 0.2
    us = SCREW_R * np.sin(np.linspace(-1.0, 1.0, 11) * math.radians(78))
    V = []; rings = []
    for u in us:
        vm = math.sqrt(max(SCREW_R ** 2 - u * u, 1.3 ** 2))
        hl = _head(math.hypot(u, w0))                          # the slot's lip
        half = [(vm, 0.35), (0.88 * vm, None), (0.62 * vm, None), (w0 + e, None), (w0, hl),
                (w0 - (w0 - w1) * e / SLOT_D, hl - e), (w1 + (w0 - w1) * e / SLOT_D, hl - SLOT_D + e), (w1, hl - SLOT_D), (w1 - e, hl - SLOT_D)]
        prof = [(-v, h) for v, h in half] + [(v, h) for v, h in half[::-1]]
        prof = [(v, _head(math.hypot(u, v)) if h is None else h) for v, h in prof]
        ring = [c + eu * u + ev * v + nrm * h for v, h in prof] + [c + eu * u + ev * v - nrm * SCREW_IN for v, h in prof[::-1]]
        rings.append(list(range(len(V), len(V) + len(ring)))); V += ring
    F = []; m = len(rings[0])
    for i in range(len(rings) - 1):
        for k in range(m):
            F.append([rings[i][k], rings[i][(k + 1) % m], rings[i + 1][(k + 1) % m], rings[i + 1][k]])
    for r, flip in ((rings[0], True), (rings[-1], False)):          # ends: a ladder from the top to the bottom
        h = m // 2
        for k in range(h - 1):
            q = [r[k], r[k + 1], r[m - 2 - k], r[m - 1 - k]]
            F.append(q[::-1] if flip else q)
    V = np.array(V)
    # faces out: test one top face against nrm
    f = F[len(rings[0]) * 5 + 2]; p = V[f]
    if np.dot(np.cross(p[2] - p[0], p[3] - p[1]), nrm) < 0: F = [f[::-1] for f in F]
    return V, F

# ------------------------------------------------------------------ scan placement
def pieces(local=False):
    out = []
    V, F = jaw()
    out.append(('Ork_Jaw', V, F))
    for side, name in ((1, 'Ork_Jaw_Screw_L'), (-1, 'Ork_Jaw_Screw_R')):   # +X is the ork's left
        V, F = screw(side)
        out.append((name, V, F))
    if not local: out = [(n, to_scan(V), F) for n, V, F in out]
    return out

def write_obj(path, P):
    with open(path, 'w') as f:
        f.write('# Forme retopo by reading: ork jaw and its two screws, in the scan OBJ units and axes\n')
        o = 1
        for name, V, F in P:
            f.write('o %s\ng %s\n' % (name, name))   # g: Maya's OBJ import splits on groups only
            for p in V: f.write('v %.5f %.5f %.5f\n' % tuple(p))
            for q in F: f.write('f %s\n' % ' '.join(str(i + o) for i in q))
            o += len(V)

if __name__ == '__main__':
    P = pieces(local='--local' in sys.argv)
    for n, V, F in P: print(n, len(V), 'points', len(F), 'quads')
    if len(sys.argv) > 1 and not sys.argv[1].startswith('--'): write_obj(sys.argv[1], P)
