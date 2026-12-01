# -*- coding: utf-8 -*-
"""Retopo by reading: the zone behind the front housing (x -0.4 to 28): the ribbed cover of the barrel, the side
plate with its stem, the block under with its three grooves. Three closed pieces, all quads, that sit against
each other and against the housing (front.py), as the parts of the real object would.

Sizes read on the scan's sections, rounded, on the world's axes and the mirror plane z = 0.
"""
import math
from front import _outward, _placed, write_obj

def _mesh():
    V = []; idx = {}; F = []
    def vid(p):
        k = (round(p[0], 4), round(p[1], 4), round(p[2], 4))
        if k not in idx: idx[k] = len(V); V.append((float(p[0]), float(p[1]), float(p[2])))
        return idx[k]
    def quad(a, b, c, d): F.append([vid(a), vid(b), vid(c), vid(d)])
    return V, F, quad

def _arc(cy, cz, r, a0, a1, n):
    """Points of a round in the section (angle from +z toward +y), ends included."""
    return [(cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / n)), cz + r * math.cos(math.radians(a0 + (a1 - a0) * k / n))) for k in range(n + 1)]

def sweep(half, xs, inset):
    """A closed piece: the profile `half` (its right side, top to bottom, as (y, z) with z > 0) and its mirror,
    carried along the sections `xs`; inset(j, i, y) draws point i in at section j (ribs, grooves). The two ends
    are closed by rungs from one side to the other."""
    V, F, quad = _mesh(); n = len(half)
    nrm = []
    for i in range(n):
        a, b = half[max(i - 1, 0)], half[min(i + 1, n - 1)]; ty, tz = b[0] - a[0], b[1] - a[1]; l = math.hypot(ty, tz) or 1.0
        nrm.append((tz / l, -ty / l))
    def P(i, j, side):
        y, z = half[i]; d = inset(j, i, y); ny, nz = nrm[i]
        return (xs[j], y - d * ny, side * (z - d * nz))
    for j in range(len(xs) - 1):
        for side in (1, -1):
            for i in range(n - 1): quad(P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side))
        quad(P(0, j, 1), P(0, j, -1), P(0, j + 1, -1), P(0, j + 1, 1))
        quad(P(n - 1, j, 1), P(n - 1, j, -1), P(n - 1, j + 1, -1), P(n - 1, j + 1, 1))
    for j in (0, len(xs) - 1):
        for i in range(n - 1): quad(P(i, j, 1), P(i + 1, j, 1), P(i + 1, j, -1), P(i, j, -1))
    return _placed(V), _outward(V, F)

def cover():
    """The ribbed cover of the barrel: an upside-down U, 5 valleys and 4 ribs of 6 mm pitch."""
    half = [(100.3, 4.3)] + _arc(94.3, 4.3, 6.0, 90, 0, 4)[1:] + [(92.0, 10.3), (89.5, 10.3), (88.0, 11.1), (84.7, 11.1)]
    xs = [-0.4, 1.3]; deep = [1, 1]
    for c in (3.8, 9.8, 15.8, 21.8):
        xs += [c - 1.6, c - 0.8, c + 0.8, c + 1.6, c + 2.5, c + 3.5]; deep += [0.3, 0, 0, 0.3, 1, 1]
    xs += [26.2, 27.0, 28.0]; deep += [0.3, 0, 0]
    return sweep(half, xs, lambda j, i, y: 1.1 * deep[j] if y > 89.0 else 0.0)

def under():
    """The block under the barrel: rounded underside, three grooves that go round it."""
    half = [(72.5, 10.7), (71.5, 11.7), (67.5, 11.7), (65.0, 11.7), (62.2, 11.7)] + _arc(62.2, 3.7, 8.0, 0, -90, 6)[1:]
    xs = [12.8, 13.5, 14.5, 15.5, 18.5, 19.5, 20.5, 21.5, 24.5, 25.5, 26.5, 27.5, 28.0]
    deep = [0.4, 1, 1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0]
    return sweep(half, xs, lambda j, i, y: 1.4 * deep[j] if y < 66.0 else 0.0)

def plate():
    """The side plate and its stem: a T of 25.9 mm through, a panel line at x 17.75."""
    V, F, quad = _mesh()
    xs = [-0.4, 6.5, 12.8, 17.4, 17.75, 18.1, 28.0]; ys = [57.0, 73.5, 84.0, 84.7]
    cells = set((i, j) for i in range(6) for j in (1, 2)) | {(1, 0)}
    def P(i, j, side):
        z = 12.95 - (0.35 if i == 4 else 0.0) - (0.7 if j == 3 else 0.0)     # (the top edge leans in: a chamfer of form)
        return (xs[i], ys[j], side * z)
    for (i, j) in cells:
        for side in (1, -1): quad(P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side))
        for (di, dj, a, b) in ((-1, 0, (i, j), (i, j + 1)), (1, 0, (i + 1, j), (i + 1, j + 1)), (0, -1, (i, j), (i + 1, j)), (0, 1, (i, j + 1), (i + 1, j + 1))):
            if (i + di, j + dj) not in cells: quad(P(a[0], a[1], 1), P(b[0], b[1], 1), P(b[0], b[1], -1), P(a[0], a[1], -1))
    return _placed(V), _outward(V, F)

def build():
    """The three pieces as one list of points and quads (pieces apart)."""
    V, F = [], []
    for piece in (cover, plate, under):
        v, f = piece(); o = len(V); V += v; F += [[i + o for i in q] for q in f]
    return V, F

def build_in_maya(scale=0.1):
    import maya.api.OpenMaya as om, maya.cmds as cmds
    out = []
    for name, piece in (('Retopo_Cover', cover), ('Retopo_Plate', plate), ('Retopo_Under', under)):
        V, F = piece()
        fn = om.MFnMesh(); fn.create(om.MPointArray([om.MPoint(p[0] * scale, p[1] * scale, p[2] * scale) for p in V]), [len(f) for f in F], [i for f in F for i in f])
        tr = cmds.rename(om.MFnDagNode(fn.parent(0)).fullPathName(), name)
        cmds.sets(tr, e=True, forceElement='initialShadingGroup'); cmds.polySoftEdge(tr, angle=30, ch=False); out.append(tr)
    return out

if __name__ == '__main__':
    import sys
    for name, piece in (('cover', cover), ('plate', plate), ('under', under)):
        V, F = piece(); print('%s: %d points, %d faces, all of 4 sides: %s' % (name, len(V), len(F), all(len(f) == 4 for f in F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
