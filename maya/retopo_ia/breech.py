# -*- coding: utf-8 -*-
"""Retopo by reading: the breech (x -33.4 to -0.6), the side plate that goes on from it under the barrel's cover
(to x 28.3) and the slide under it. Closed pieces, all quads, that sit into each other (not welded): the body (the
front block with its hood over the cover, the side plate and its stem: one piece, as one face goes on from the
block into the plate), the back block with its sloping top, a square button and a round one (each a bar through
the gun, so one piece gives both sides), four rivets, and the slide under the block: a base band, a pad, a handle.

Sizes read on the scan's sections in the frame of its own mirror plane (front.FRAME), mean of the two sides."""
import math
import front
from front import _outward, write_obj
from barrel import _mesh, _normals, _placed, sweep, shell, rivet
from barrel import PLATE_X, PLATE_Y, STEM_Z, TOP_Z, JH, JG, JUP, EDGE, HALF_EDGE, LINE_X, LINE, LINE_DEPTH

# ---- the body: the breech block, its hood, the side plate and its stem, one piece -----------------------------------
# The block's section, right side, top to bottom: a top that is nearly flat, a wide chamfer between two rounds, then
# the leaning side, which is the plate's too, the bottom bevel and the slope under it.
TOP = [(102.15, 2.0), (101.95, 4.5), (101.5, 7.4), (101.2, 8.35), (98.95, 10.9)]
SIDE = [(97.95, 11.42), (95.5, 11.79), (86.05, 12.30), (83.6, 12.47), (77.1, 12.81), (76.3, 12.85), (74.3, 12.95),
        (73.75, 12.72), (73.35, 12.25), (72.8, 10.0)]
BACK_X = [-18.3, -18.1, -17.7]; BACK_IN = [0.7, 0.23, 0.0]        # the back edge and its holding bevel
# The edge round that follows the outline over the cover: under the hood, down the block's front, along the plate's
# top. Five lines, from the crest (on the flat side) to the foot (on the cover), as distances from the foot line.
EDGE_OFF = [1.85, 1.35, 1.0, 0.45, 0.0]
CORNER_R = 0.6                                  # the foot line turns the two inner corners with this radius
X_FOOT, Y_PLATE, Y_HOOD = -2.1, 85.45, 96.1    # the foot line: the block's front, the plate's top, the hood's underside
DROP_HOOD = [0.0, 0.16, 0.45, 1.7, 1.9]         # how far each line lies under the flat side: under the hood,
DROP_TURN = [0.0, 0.24, 0.87, 1.54, 1.8]        # in the turn under the hood,
DROP_PLATE = [0.0, 0.13, 0.4, 1.1, 1.48]        # over the plate and in the turn there
HOOD_X = [-1.5, -1.0, -0.7]                     # the hood's front edge, a round: drawn in by row of TOP, then by line
HOOD_FRONT = [(0.03, 0.05, 0.35), (0.05, 0.30, 0.75), (0.10, 0.55, 1.20), (0.10, 0.63, 1.38), (0.15, 0.85, 1.70)]
HOOD_EDGE = [(0.37, 0.98, 2.07), (0.64, 1.14, 1.95), (0.85, 1.27, 1.92), (1.45, 1.79, 2.23), (1.87, 2.23, 2.6)]

PLATE_COLS = [X_FOOT - EDGE_OFF[0], X_FOOT + CORNER_R] + PLATE_X[1:]      # the crest's column, the fan's rung, then the plate's
LINE_COL = 10                                    # the column of the panel line's floor where the body ends

def _plate(i, j):
    """A point of the plate's side: column i of PLATE_COLS, row j of PLATE_Y (the columns' rules are told by o, the
    column counted from the fan's rung)."""
    o = i - 1; y = PLATE_Y[j]; v = TOP_Z.get(y, STEM_Z.get(y, 12.95 - 0.05 * max(y - 74.3, 0.0)))
    if j < JH: v -= {1: EDGE, 2: HALF_EDGE, 5: HALF_EDGE, 6: EDGE}.get(o, 0.0)
    elif j == JH: v -= HALF_EDGE if o in (2, 5) else 0.0 if o in (3, 4) else EDGE
    elif j == JG: v -= 0.0 if o in (3, 4) else HALF_EDGE
    if o in (8, 9) and j >= JH: v -= {16: 0.5, 17: 0.25, 18: 0.0}.get(j, LINE_DEPTH)
    x = PLATE_COLS[i] if PLATE_COLS[i] is not None else LINE_X[0 if j >= JUP else 1] + LINE[o - 7]
    return (x, y, v)

def body():
    """The breech block, its hood over the cover, the side plate under the ribs as far as the panel line and the
    stem: one piece (the outline drawn on the scan). The flat side goes on from the block into the plate; the edge
    round toward the cover follows
    the outline and turns the two inner corners: its lines turn (two steps), the rungs fan out from the corner, and
    the crest's corner is closed by one kite (a point of three sides on the flat). The back edge, the bottom edge
    and the stem's edges carry a holding bevel whose rows go on through the faces. The piece ends in the floor of the
    panel line (an S, with a step), where the plate's front part begins."""
    Q = []; quad = lambda *p: Q.append(list(p))
    prof = TOP + SIDE; nrm = _normals(prof); nt = len(TOP); xc = X_FOOT - EDGE_OFF[0]; cols = BACK_X + [xc]
    def side(y):                                   # the flat side's half width at a height
        for (ya, za), (yb, zb) in zip(SIDE[:-1], SIDE[1:]):
            if yb <= y <= ya: return za + (zb - za) * (ya - y) / (ya - yb)
    def G(c, r):                                   # the block's grid: column (back edge ... crest), row of the section
        (y, z), (ny, nz) = prof[r], nrm[r]; d = BACK_IN[c] if c < 3 else 0.0
        return (cols[c], y - d * ny, z - d * nz)
    def H(c, r):                                   # the hood's columns over the side (rows of TOP, then the crest's row)
        (y, z), (ny, nz) = prof[r], nrm[r]
        if r < nt: d = HOOD_FRONT[r][c]; return (HOOD_X[c], y - d * ny, z - d * nz)
        return S(HOOD_X[c], y, HOOD_EDGE[0][c])
    def S(x, y, drop): return (x, y, side(y) - drop)
    # -- the block: its back, its top, its side down to the slope under the bottom bevel
    for c in range(3):
        for r in range(len(prof) - 1): quad(G(c, r), G(c + 1, r), G(c + 1, r + 1), G(c, r + 1))
    # -- the hood, over the crest's row
    for r in range(nt):
        quad(G(3, r), H(0, r), H(0, r + 1), G(3, r + 1))
        for c in range(2): quad(H(c, r), H(c + 1, r), H(c + 1, r + 1), H(c, r + 1))
    # -- the edge round: under the hood, round the corner, down the front, round the corner, to the plate's top
    R = [CORNER_R + o for o in EDGE_OFF]; q = math.sqrt(0.5); xs = [X_FOOT - o for o in EDGE_OFF]
    cx = X_FOOT + CORNER_R; cy2 = Y_HOOD - CORNER_R; cy1 = Y_PLATE + CORNER_R
    ys2 = [Y_HOOD + o for o in EDGE_OFF]
    for c in range(2):
        for k in range(4): quad(S(HOOD_X[c], ys2[k], HOOD_EDGE[k][c]), S(HOOD_X[c + 1], ys2[k], HOOD_EDGE[k][c + 1]),
                                S(HOOD_X[c + 1], ys2[k + 1], HOOD_EDGE[k + 1][c + 1]), S(HOOD_X[c], ys2[k + 1], HOOD_EDGE[k + 1][c]))
    B2 = [S(cx, ys2[k], HOOD_EDGE[k][0]) for k in range(5)]; M2 = [S(cx - R[k] * q, cy2 + R[k] * q, DROP_TURN[k]) for k in range(5)]
    A2 = [S(xs[k], cy2, DROP_HOOD[k]) for k in range(5)]; A1 = [S(xs[k], cy1, DROP_PLATE[k]) for k in range(5)]
    M1 = [S(cx - R[k] * q, cy1 - R[k] * q, DROP_PLATE[k]) for k in range(5)]
    # -- the plate and its stem (the fan's last rung is its first column over the crest's row)
    X, Y, P = PLATE_COLS, PLATE_Y, _plate; JC = len(Y) - len(EDGE_OFF)       # (its last five rows are the edge round's lines)
    B1 = [P(1, JC + k) for k in range(5)]
    for k in range(4):
        quad(B2[k], B2[k + 1], M2[k + 1], M2[k]); quad(M2[k], M2[k + 1], A2[k + 1], A2[k])       # the turn under the hood
        quad(A2[k], A2[k + 1], A1[k + 1], A1[k])                                                 # down the block's front
        quad(A1[k], A1[k + 1], M1[k + 1], M1[k]); quad(M1[k], M1[k + 1], B1[k + 1], B1[k])       # the turn to the plate
    quad(G(3, nt), B2[0], M2[0], A2[0]); quad(A1[0], M1[0], B1[0], P(0, JC))                     # the two kites
    cells = set((i, j) for i in range(LINE_COL) for j in range(JH, len(Y) - 1) if i > 0 or j < JC) | set((i, j) for i in range(2, 7) for j in range(JH))
    for (i, j) in cells: quad(P(i, j), P(i + 1, j), P(i + 1, j + 1), P(i, j + 1))
    return shell(Q)

def plate_front():
    """The plate's front part, from the panel line to the housing: a piece of its own, which begins in the line's
    floor, on the body's end wall."""
    n = len(PLATE_COLS) - 1
    return shell([[_plate(i, j), _plate(i + 1, j), _plate(i + 1, j + 1), _plate(i, j + 1)] for i in range(LINE_COL, n) for j in range(JH, len(PLATE_Y) - 1)])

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

ROUND = (-25.55, 80.88)
ROUND_STEPS = [(5.25, 9.6), (5.25, 10.95), (4.95, 11.28), (3.75, 11.3), (3.65, 12.8), (3.28, 13.4), (2.6, 13.57)]   # (radius, z)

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

PIECES = (('Retopo_Body', body), ('Retopo_PlateFront', plate_front), ('Retopo_BreechBack', back), ('Retopo_ButtonSquare', button_square), ('Retopo_ButtonRound', button_round),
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
