# -*- coding: utf-8 -*-
"""Retopo by reading: the breech (x -33.2 to -0.4). Two closed pieces, all quads: the front block (flush with the
side plate, rounded top, a square button on each side) and the back block (narrower, its top leaning to the back,
a round button in two steps on each side, set in the grid by a ring of 16 quads).
Work in progress: read before the scan's own frame was measured (front.FRAME), to refit on the scan in that frame."""
import math
from front import _outward, _placed, write_obj
from barrel import _mesh, _arc, sweep

def block():
    half = [(102.3, 8.45)] + _arc(97.8, 8.45, 4.5, 90, 0, 3)[1:] + [(81.1, 12.95), (75.6, 12.95), (73.5, 12.95)]
    return sweep(half, [-18.2, -16.0, -10.0, -0.4], bosses={(4, 1): (2.7, 0.15)})

def back():
    V, F, quad = _mesh()
    xs = [-33.2, -30.6, -28.1, -25.6, -23.1, -20.6, -18.2]; ys = [74.5, 76.0, 78.5, 81.0, 83.5, 86.0]; H = 10.6
    def top(x): return 100.3 if x >= -23.1 else 100.3 - 1.05 * (-23.1 - x)
    def P(i, j, side): return (xs[i], top(xs[i]) if j == 6 else ys[j], side * H)
    for side in (1, -1):
        for i in range(6):
            for j in range(6):
                if not (1 <= i <= 4 and 1 <= j <= 4): quad(P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side))
        border = [(i, 1) for i in range(1, 5)] + [(5, j) for j in range(1, 5)] + [(i, 5) for i in range(5, 1, -1)] + [(1, j) for j in range(5, 1, -1)]
        def circ(r, z): return [(-25.6 + r * math.cos(math.radians(225 + 22.5 * k)), 81.0 + r * math.sin(math.radians(225 + 22.5 * k)), side * z) for k in range(16)]
        rings = [[P(i, j, side) for i, j in border], circ(4.6, H), circ(4.6, H + 1.2), circ(3.6, H + 1.2), circ(3.4, H + 3.5)]
        for A, B in zip(rings[:-1], rings[1:]):
            for k in range(16): quad(A[k], A[(k + 1) % 16], B[(k + 1) % 16], B[k])
        c = rings[-1]; G = [[None] * 5 for _ in range(5)]
        for u in range(5): G[u][0] = c[u]; G[u][4] = c[12 - u]; G[4][u] = c[4 + u]; G[0][u] = c[(16 - u) % 16]
        for u in range(1, 4):
            for v in range(1, 4):
                t, w = u / 4.0, v / 4.0
                G[u][v] = tuple((1 - t) * G[0][v][k] + t * G[4][v][k] + (1 - w) * G[u][0][k] + w * G[u][4][k]
                                - ((1 - t) * (1 - w) * G[0][0][k] + t * (1 - w) * G[4][0][k] + (1 - t) * w * G[0][4][k] + t * w * G[4][4][k]) for k in range(3))
        for u in range(4):
            for v in range(4): quad(G[u][v], G[u + 1][v], G[u + 1][v + 1], G[u][v + 1])
    edge = [((i, 0), (i + 1, 0)) for i in range(6)] + [((6, j), (6, j + 1)) for j in range(6)] + [((i, 6), (i + 1, 6)) for i in range(6)] + [((0, j), (0, j + 1)) for j in range(6)]
    for a, b in edge: quad(P(a[0], a[1], 1), P(b[0], b[1], 1), P(b[0], b[1], -1), P(a[0], a[1], -1))
    return _placed(V), _outward(V, F)

def build():
    V, F = [], []
    for piece in (block, back):
        v, f = piece(); o = len(V); V += v; F += [[i + o for i in q] for q in f]
    return V, F

def build_in_maya(scale=0.1):
    import maya.api.OpenMaya as om, maya.cmds as cmds
    out = []
    for name, piece in (('Retopo_Breech', block), ('Retopo_BreechBack', back)):
        V, F = piece()
        fn = om.MFnMesh(); fn.create(om.MPointArray([om.MPoint(p[0] * scale, p[1] * scale, p[2] * scale) for p in V]), [len(f) for f in F], [i for f in F for i in f])
        tr = cmds.rename(om.MFnDagNode(fn.parent(0)).fullPathName(), name)
        cmds.sets(tr, e=True, forceElement='initialShadingGroup'); cmds.polySoftEdge(tr, angle=30, ch=False); out.append(tr)
    return out

if __name__ == '__main__':
    import sys
    for name, piece in (('block', block), ('back', back)):
        V, F = piece(); print('%s: %d points, %d faces, all of 4 sides: %s' % (name, len(V), len(F), all(len(f) == 4 for f in F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
