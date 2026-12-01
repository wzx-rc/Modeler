# -*- coding: utf-8 -*-
"""Retopo by reading: the breech (x -33.4 to -0.6) and the slide under it. Closed pieces, all quads, that sit into
each other (not welded): the front block with its hood over the cover, the back block with its sloping top, a
square button and a round one (each a bar through the gun, so one piece gives both sides), four rivets, and the
slide under the block: a base band, a pad, a handle.

Sizes read on the scan's sections in the frame of its own mirror plane (front.FRAME), mean of the two sides."""
import math
import front
from front import _outward, write_obj
from barrel import _mesh, _normals, _placed, sweep, rivet

# ---- the front block ------------------------------------------------------------------------------------------------
# Its section, right side, top to bottom: a top that is nearly flat, a wide chamfer between two rounds, a leaning
# side that is the plate's own (12.95 - 0.05 per mm over y 74.3), the plate's bottom bevel and the slope under it.
BLOCK = [(102.15, 2.0), (101.95, 4.5), (101.5, 7.4), (101.2, 8.35), (98.95, 10.9), (98.3, 11.35), (96.8, 11.7),
         (85.45, 12.39), (83.6, 12.49), (74.3, 12.95), (73.75, 12.72), (73.35, 12.25), (72.8, 10.0)]
HOOD = 6                                     # the rows 0 to HOOD go on forward over the cover, as a hood
BLOCK_X = [-18.3, -18.1, -17.7, -3.45, -3.05, -2.85, -1.5, -0.95, -0.6]

def block():
    """The front block of the breech. Its back edge and its front edge carry a holding bevel; the front one fades
    where the plate goes on flush (under y 83.6). Over y 96.8 the block goes on to x -0.6: a hood round the cover."""
    V, F, quad = _mesh(); half = BLOCK; n = len(half); nrm = _normals(half); xs = BLOCK_X
    def inset(i, j):
        if j <= 2: return (0.7, 0.23, 0.0)[j]
        d = 0.0
        if j in (4, 5) and HOOD <= i <= 7: d = (0.23, 0.7)[j - 4]
        if j >= 5 and i == HOOD: d = 0.7
        if j >= 7 and i <= HOOD: d = max(d, (0.25, 0.8)[j - 7])
        return d
    def P(i, j, side):
        y, z = half[i]; d = inset(i, j); ny, nz = nrm[i]
        return (xs[j], y - d * ny, side * (z - d * nz))
    for j in range(len(xs) - 1):
        last = n - 1 if j < 5 else HOOD
        for side in (1, -1):
            for i in range(last): quad(P(i, j, side), P(i + 1, j, side), P(i + 1, j + 1, side), P(i, j + 1, side))
        quad(P(0, j, 1), P(0, j, -1), P(0, j + 1, -1), P(0, j + 1, 1))
        quad(P(last, j, 1), P(last, j, -1), P(last, j + 1, -1), P(last, j + 1, 1))      # the underside, or the hood's
    for j, rows in ((0, range(n - 1)), (5, range(HOOD, n - 1)), (len(xs) - 1, range(HOOD))):
        for i in rows: quad(P(i, j, 1), P(i + 1, j, 1), P(i + 1, j, -1), P(i, j, -1))
    return _placed(V), _outward(V, F)

# ---- the back block -------------------------------------------------------------------------------------------------
BACK = [(100.25, 2.5), (100.0, 4.8), (99.5, 7.9), (99.1, 8.55), (97.5, 9.4), (96.0, 9.77), (85.0, 10.03),
        (74.3, 10.08), (73.85, 9.8), (73.45, 9.1), (73.1, 8.3)]

def back():
    """The back block: narrower and lower than the front one; behind x -24.4 its top slopes down to the back (48
    degrees): the rows of the top are lowered section by section, the side under them gets shorter. On the slope
    the side leans in later than on the flat top: its two lowest rows come down less."""
    xs = [-33.4, -33.2, -32.9, -24.9, -24.4, -23.9, -17.9]
    down = [1.096 * (-24.4 - x) if x <= -24.9 else 0.2 if x < -24.0 else 0.0 for x in xs]
    part = [1.0, 1.0, 1.0, 0.95, 0.79, 0.75]; flat = [0.75, 0.5]      # (the slope is flat from side to side: the top's crown goes)
    edge = [0.5, 0.17, 0.0, 0.0, 0.0, 0.0, 0.0]
    return sweep(BACK, xs, inset=lambda j, i, y: edge[j],
                 drop=lambda j, i: down[j] * part[i] + (flat[i] if i <= 1 and j <= 3 else 0.0) if i <= 5 else 0.0)

# ---- the buttons ------------------------------------------------------------------------------------------------------
def _cap16(quad, c):
    """A ring of 16 points closed by a grid of 4 x 4 quads (the ring is the grid's border, from its corner 0)."""
    G = [[None] * 5 for _ in range(5)]
    for u in range(5): G[u][0] = c[u]; G[u][4] = c[12 - u]; G[4][u] = c[4 + u]; G[0][u] = c[(16 - u) % 16]
    for u in range(1, 4):
        for v in range(1, 4):
            t, w = u / 4.0, v / 4.0
            G[u][v] = tuple((1 - t) * G[0][v][k] + t * G[4][v][k] + (1 - w) * G[u][0][k] + w * G[u][4][k]
                            - ((1 - t) * (1 - w) * G[0][0][k] + t * (1 - w) * G[4][0][k] + (1 - t) * w * G[0][4][k] + t * w * G[4][4][k]) for k in range(3))
    for u in range(4):
        for v in range(4): quad(G[u][v], G[u + 1][v], G[u + 1][v + 1], G[u][v + 1])

ROUND = (-25.5, 81.0)
ROUND_STEPS = [(5.15, 9.6), (5.15, 10.95), (4.85, 11.28), (3.7, 11.3), (3.62, 12.8), (3.25, 13.4), (2.6, 13.57)]   # (radius, z)

def button_round():
    """The round button of the back block, in two steps with round edges: rings of 16, a grid on top; a bar
    through the gun, so both sides are one piece."""
    V, F, quad = _mesh(); cx, cy = ROUND
    def circ(r, z): return [(cx + r * math.cos(math.radians(225 + 22.5 * k)), cy + r * math.sin(math.radians(225 + 22.5 * k)), z) for k in range(16)]
    for side in (1, -1):
        rings = [circ(r, side * z) for r, z in ROUND_STEPS]
        for A, B in zip(rings[:-1], rings[1:]):
            for k in range(16): quad(A[k], A[(k + 1) % 16], B[(k + 1) % 16], B[k])
        _cap16(quad, rings[-1])
    A, B = circ(ROUND_STEPS[0][0], ROUND_STEPS[0][1]), circ(ROUND_STEPS[0][0], -ROUND_STEPS[0][1])
    for k in range(16): quad(A[k], A[(k + 1) % 16], B[(k + 1) % 16], B[k])
    return _placed(V), _outward(V, F)

def _rounded_bar(half, xs, turn, soft):
    """A bar through the gun whose face is a rectangle with round corners: the section `half` carried along `xs`;
    turn[j] draws the two edges of the face toward each other at section j (the corners' round, seen from the
    side), soft[j] lowers the face there (the round of the ends' edges)."""
    nrm = _normals(half); mid = len(half) // 2
    return sweep(half, xs, inset=lambda j, i, y: soft[j] * abs(nrm[i][1]), drop=lambda j, i: turn[j] if i < mid else -turn[j])

def button_square():
    """The square button of the front block: a boss of 6.45 by 5.8, 2.4 high, corners of radius 1.55, round edges."""
    half = [(81.6, 12.0), (81.6, 14.45), (81.35, 14.92), (80.85, 15.13), (76.55, 15.13), (76.05, 14.92), (75.8, 14.45), (75.8, 12.0)]
    return _rounded_bar(half, [-16.35, -16.14, -15.575, -14.8, -11.45, -10.675, -10.11, -9.9],
                        [1.55, 0.775, 0.21, 0.0, 0.0, 0.21, 0.775, 1.55], [0.7, 0.4, 0.12, 0.0, 0.0, 0.12, 0.4, 0.7])

# ---- the slide under the block ----------------------------------------------------------------------------------------
def slide_base():
    """The band the slide runs on: flat, 10.2 from the middle, from under the block down to the rail."""
    edge = [0.5, 0.17, 0.0, 0.0, 0.17, 0.5]
    return sweep([(73.3, 10.2), (63.3, 10.2), (62.95, 9.95), (62.7, 9.4), (62.6, 8.0)], [-20.1, -19.9, -19.5, -2.75, -2.35, -2.15],
                 inset=lambda j, i, y: edge[j])

def slide_pad():
    """The long pad of the slide: a flat face with round edges; its front end is a round nose (half an ellipse)."""
    half = [(72.45, 10.0), (72.25, 11.6), (72.0, 12.5), (71.5, 13.0), (70.7, 13.27), (66.2, 13.27), (65.75, 13.1), (65.45, 12.6), (65.3, 11.6), (65.15, 10.0)]
    return _rounded_bar(half, [-16.6, -11.5, -6.5, -5.9, -5.3, -4.8, -4.4], [0.0, 0.0, 0.0, 0.13, 0.55, 1.25, 2.05], [0.0, 0.0, 0.0, 0.0, 0.08, 0.3, 0.7])

def slide_handle():
    """The handle of the slide, behind the pad: a bar whose face is rounded from top to bottom, ends with a bevel."""
    half = [(73.4, 10.0), (73.0, 11.75), (72.4, 13.0), (71.4, 14.0), (70.3, 14.55), (69.0, 14.79), (67.6, 14.6), (66.5, 14.08),
            (65.6, 13.25), (65.0, 12.1), (64.6, 10.0)]
    edge = [0.7, 0.23, 0.0, 0.0, 0.23, 0.7]
    return sweep(half, [-21.15, -20.95, -20.55, -16.7, -16.3, -16.1], inset=lambda j, i, y: edge[j])

# ---- rivets: (centre x, y, radius), (z of the foot, of the wall's top, of the dome's ring, of its middle) ------------------
RIVET_BLOCK = ((-15.0, 96.35, 1.45), (11.4, 12.55, 12.85, 12.92))
RIVET_BACK = ((-21.4, 96.0, 1.35), (9.4, 10.5, 10.76, 10.83))

PIECES = (('Retopo_Breech', block), ('Retopo_BreechBack', back), ('Retopo_ButtonSquare', button_square), ('Retopo_ButtonRound', button_round),
          ('Retopo_SlideBase', slide_base), ('Retopo_SlidePad', slide_pad), ('Retopo_SlideHandle', slide_handle),
          ('Retopo_BreechRivetL', lambda: rivet(1, *RIVET_BLOCK)), ('Retopo_BreechRivetR', lambda: rivet(-1, *RIVET_BLOCK)),
          ('Retopo_BackRivetL', lambda: rivet(1, *RIVET_BACK)), ('Retopo_BackRivetR', lambda: rivet(-1, *RIVET_BACK)))

def build():
    """Every piece as one list of points and quads (pieces apart)."""
    V, F = [], []
    for _, piece in PIECES:
        v, f = piece(); o = len(V); V += v; F += [[i + o for i in q] for q in f]
    return V, F

def build_in_maya(scale=0.1):
    return [front.to_maya(name, piece, scale) for name, piece in PIECES]

if __name__ == '__main__':
    import sys
    for name, piece in PIECES:
        V, F = piece(); print('%s: %d points, %d faces, all of 4 sides: %s' % (name, len(V), len(F), all(len(f) == 4 for f in F)))
    if len(sys.argv) > 1: V, F = build(); write_obj(sys.argv[1], V, F)
