# -*- coding: utf-8 -*-
"""Retopo by reading: the rear of the gun (x -60.5 to -27): the rear plate, the block under the cap, the tilted cap with its pad, the upper
piece with the rear sight and its tongue on the back block's slope, the neck between them. Pieces apart, all quads,
open where they are hidden (they go into each other); the same on both sides of the gun.

Sizes read on the scan in the frame of its own mirror plane (front.FRAME), mean of the two sides."""
import math
import front
from front import _outward, _mesh, write_obj, borders, sheet, dome
from barrel import _placed, panel, loft, tube

# ---- the rear plate: a flat face (it leans a little), an edge that falls in an S to its foot --------------------------
PLATE = [(-34.05, 87.3), (-42.4, 87.3), (-52.3, 76.7), (-50.3, 74.0), (-49.0, 70.2), (-47.4, 67.0), (-40.7, 67.0), (-34.05, 72.9)]
def _plate_z(x, y): return 7.9 + 0.017 * (x + 42.0)

def core():
    """What shows in the grooves between the plate, the cap and the back block: a flat face under them, its edge turned in
    (it shows from above, under the upper piece)."""
    return panel(PLATE, [[(d, 6.3), (d, 3.4)] for d in (-0.3, -1.3, -1.3, -1.3, -1.3, -1.0, -1.0, -1.3)], [1, 0, 0, 0, 0, 0, 0, 3], (0, 2, 6, 8))

def plate():
    f = _plate_z; band = [(0.95, f), (0.45, lambda x, y: f(x, y) - 0.45), (0.0, lambda x, y: f(x, y) - 1.45), (0.0, lambda x, y: f(x, y) - 2.4)]
    return panel(PLATE, [band] * 8, [1, 0, 0, 0, 0, 0, 0, 3], (0, 2, 6, 8))

# ---- the tilted cap: flat sides, wide facets toward its top-back face and its rear face, a face across the gun there -----
CAP = [(-53.35, 75.8), (-43.3, 86.76), (-49.5, 92.6), (-57.75, 85.45), (-59.5, 82.6), (-59.95, 79.0), (-59.6, 75.8)]
CAP_GROOVE = [(0.7, 7.5), (0.45, 7.4), (0.2, 7.0), (0.0, 6.3), (0.0, 5.3)]         # toward the plate
CAP_SOFT = [(1.4, 7.5), (0.9, 7.35), (0.4, 7.0), (0.0, 6.5), (0.0, 2.2)]          # its upper front edge
CAP_TOP = [(3.8, 7.15), (2.6, 6.45), (0.9, 5.3), (0.05, 4.4), (0.0, 2.2)]         # the facet to the top-back face
CAP_REAR = [(3.8, 7.5), (2.6, 7.2), (1.0, 6.0), (0.0, 4.7), (0.0, 2.2)]           # the facet to the rear face (as wide: the crest turns evenly)
CAP_LOW = [(0.9, 7.5), (0.55, 7.4), (0.25, 7.1), (0.0, 6.6), (0.0, 5.6)]          # its underside

def cap():
    return panel(CAP, [CAP_GROOVE, CAP_SOFT, CAP_TOP, CAP_REAR, CAP_REAR, CAP_REAR, CAP_LOW], [1, 2, 0, 0, 0, 0, 0], (0, 2, 5, 7), bridge=[(2, 0)])       # (its underside closed too: it shows behind the block)

# the pad on the top-back face: along u (from the face's back end toward its front), h out of the face
PAD_O, PAD_U, PAD_H = (-58.6, 84.9), (0.781, 0.625), (-0.625, 0.781)
PAD_US = [(-0.45, 2.7), (-0.3, 0.6), (0.25, 0.0), (10.05, 0.0), (10.55, 0.6), (10.7, 2.7)]      # (u, how far under the top)
PAD_ZS = [(3.2, 2.7), (3.1, 0.6), (2.6, 0.0)]                                                   # (half width, how far under the top)

def cap_pad():
    nz = len(PAD_ZS)
    def P(a, b):
        u, du = PAD_US[a]; k = b if b < nz else 2 * nz - 1 - b; z, dz = PAD_ZS[k]; h = 1.85 + 0.06 * u - max(du, dz)
        return (PAD_O[0] + u * PAD_U[0] + h * PAD_H[0], PAD_O[1] + u * PAD_U[1] + h * PAD_H[1], z if b >= nz else -z)
    return sheet(P, len(PAD_US) - 1, 2 * nz - 1)

# ---- the upper piece: a block of half width 5, its top a shoulder with the rear sight's blade in the middle; the blade
# and the shoulder go down toward the front, where the piece ends as a tongue on the back block's slope ---------------------
UP_ROWS = [(0.03, 0.8), (0.11, 1.5), (0.45, 3.0), (0.8, 4.0), (1.3, 4.5), (2.0, 4.75), (3.5, 4.88)]      # its crowned top and the round to its flank: (under the top's middle, half width)
UP_LOW = [5.0, 5.0, 4.3, 3.9, 3.7]                                               # the flank's foot: half widths at 91.0, above the foot, at the foot, under it, the web behind the plate
# sections: x, the top's middle, how far the section is drawn in (the rear end's round)
UP_X = [(-41.9, 95.0, 0.9), (-41.6, 95.9, 0.35), (-41.0, 96.9, 0.0), (-40.2, 97.6, 0.0), (-39.0, 97.95, 0.0), (-35.0, 97.95, 0.0), (-33.0, 97.78, 0.0),
        (-31.0, 97.4, 0.0), (-29.0, 96.97, 0.0), (-28.0, 96.75, 0.0), (-27.0, 96.3, 0.0)]

def upper():
    n = len(UP_ROWS)
    def P(i, j, side):
        x, top, d = UP_X[j]; foot = 88.45 - 0.135 * (x + 41.9)
        if i < n: return (x, top - UP_ROWS[i][0], side * max(UP_ROWS[i][1] - d * (0.3 if i < 3 else 1.0), 0.0))
        return (x, min((91.0, foot + 0.7, foot, foot - 0.9, foot - 2.6)[i - n], top - UP_ROWS[-1][0] - 0.3 * (i - n)), side * (UP_LOW[i - n] - d))
    return loft(P, n + len(UP_LOW), len(UP_X), ends=(True, False), across=(True, False))

# the blade on it (the rear sight): on the scan it stands 1.15 mm off the gun's middle, so it is a piece of its own, the same
# on both of its sides, laid by its own frame. Sections: x, its top; across: (under its top, half width); its foot is in the upper piece
BLADE_X = [(-40.4, 97.0), (-40.3, 99.5), (-39.9, 101.6), (-39.4, 102.5), (-38.6, 102.9), (-37.6, 102.9), (-36.8, 102.7), (-36.0, 102.05), (-35.0, 100.85),
           (-33.0, 99.15), (-31.0, 97.95), (-29.5, 97.0), (-28.5, 96.5)]
BLADE_ROWS = [(0.0, 0.0), (0.0, 1.2), (0.08, 2.2), (0.5, 2.9), (1.1, 3.35), (2.0, 3.5)]
BLADE_FOOT = (95.5, 3.3)

def blade():
    n = len(BLADE_ROWS)
    def P(i, j, side):
        x, top = BLADE_X[j]
        if i == n: return (x, BLADE_FOOT[0], side * BLADE_FOOT[1])
        return (x, max(top - BLADE_ROWS[i][0], BLADE_FOOT[0] + 0.3 * (n - i)), side * BLADE_ROWS[i][1])
    return loft(P, n + 1, len(BLADE_X), ends=(False, False), across=(False, False))

# ---- the block under the cap, between the two hoses: a back face that leans, a flat underside, a round to under the cap ------
BLOCK = [(-50.0, 63.0), (-52.0, 63.5), (-53.2, 63.75), (-53.6, 64.05), (-54.3, 65.0), (-55.63, 67.0), (-56.8, 69.0), (-57.7, 71.0), (-58.15, 72.3),
         (-58.22, 73.0), (-58.1, 73.7), (-57.6, 74.3), (-57.2, 74.9), (-57.0, 76.5)]          # its outline seen from the side: under it, its back, up to under the cap
BLOCK_Z = [(0.0, 0.0), (1.8, 0.0), (3.0, 0.0), (3.45, 0.12), (3.7, 0.45), (3.7, 2.6)]         # across: (half width, how far in from the outline): a small round, the flank
BLOCK_IN = (-52.0, 71.0)

def block():
    """Open in front (in the core), above (in the cap) and where its flanks are behind the hoses."""
    def P(i, j, side):                              # (drawn in toward one point inside, so that the flank does not fold where the outline turns)
        (x, y), (z, d) = BLOCK[j], BLOCK_Z[i]; l = math.hypot(BLOCK_IN[0] - x, BLOCK_IN[1] - y)
        return (x + d * (BLOCK_IN[0] - x) / l, y + d * (BLOCK_IN[1] - y) / l, side * z)
    return loft(P, len(BLOCK_Z), len(BLOCK), ends=(False, False), across=(False, False))

# ---- the neck from the cap to the upper piece: a round bar, a collar at the upper piece ------------------------------------
def neck():
    return tube([((-49.5, 89.9, 0.0), 2.45), ((-43.8, 91.0, 0.0), 2.45), ((-43.7, 91.05, 0.0), 3.3), ((-43.4, 91.1, 0.0), 3.6), ((-41.7, 91.2, 0.0), 3.6)], n=16)

# ---- rivets: the middle on the face, the face's normal, the radius -------------------------------------------------------
RIVETS = {'Plate': ((-44.1, 68.55, 7.86), (0.0, 0.0, 1.0), 0.85), 'CapA': ((-46.9, 86.55, 7.45), (0.0, 0.0, 1.0), 1.15),
          'CapB': ((-54.6, 78.65, 7.5), (0.0, 0.0, 1.0), 1.25), 'Upper': ((-37.85, 89.95, 5.0), (0.0, 0.0, 1.0), 0.9)}

def _rivet(name, side):
    c, n, r = RIVETS[name]
    return lambda: dome((c[0], c[1], side * c[2]), (n[0], n[1], side * n[2]), r)

# the scan's rear end leans a little to one side (the middle of its two sides: 0.4 mm at the plate's foot, 0.15 at the
# rear sight): the pieces are laid on it
REAR_LEAN = front.lean(1.158, 0.0, -0.011)
BLADE_LEAN = front.lean(-1.15, 0.0, 0.0)
PIECES = (('Retopo_UpperBlade', front.local(blade, BLADE_LEAN)),) + tuple((name, front.local(piece, REAR_LEAN)) for name, piece in (
    (('Retopo_RearPlate', plate), ('Retopo_RearCore', core), ('Retopo_RearBlock', block), ('Retopo_Cap', cap), ('Retopo_CapPad', cap_pad), ('Retopo_Upper', upper), ('Retopo_Neck', neck)) +
    tuple(('Retopo_Rivet%s%s' % (k, 'L' if s > 0 else 'R'), _rivet(k, s)) for k in ('Plate', 'CapA', 'CapB', 'Upper') for s in (1, -1))))

import seal
PIECES = tuple((name, seal.finish(piece, name)) for name, piece in PIECES)     # closed solids, held edges (seal.py)

def build():
    V, F = [], []
    for _, piece in PIECES:
        v, f = piece(); o = len(V); V += v; F += [[i + o for i in q] for q in f]
    return V, F

def build_in_maya(scale=0.1):
    return [front.to_maya(name, piece, scale) for name, piece in PIECES]

if __name__ == '__main__':
    import sys
    for name, piece in PIECES:
        V, F = piece(); print('%s: %d points, %d quads, %d open sides' % (name, len(V), len(F), borders(F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
