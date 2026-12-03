# -*- coding: utf-8 -*-
"""Retopo by reading: the two ribbed hoses of the rear, the collar where they meet and the feed tube that goes on to
the slide's handle, on each side of the gun. Each is a tube of rings of 12, open at its ends (they are in
the cap, in the collar, in the handle); hose A ends on the rear plate in a round tip.

Centre lines read on the scan (the middle of the hose's band seen from the side, its top less its radius)."""
import math
import front
from front import write_obj, borders
from barrel import tube

PITCH, RIB, R_OUT, R_IN = 2.1, 1.4, 2.6, 2.25        # a rib every 2.1: flat for 1.4, then a V groove
# The scan's two sides are not the same here: the rear bends to one side, more and more towards the hoses (0.7 mm at the
# collar, nothing at the slide's handle). Each side has its own centre line, fitted on the scan (slices across the hose,
# a circle of the hose's radius); side +1 first, then side -1; z is the distance from the gun's middle plane.
HOSE_A = {1: [(-41.8, 84.9, 8.0), (-41.6, 83.5, 8.8), (-41.2, 82.0, 9.55), (-40.9, 80.6, 10.3), (-40.06, 78.31, 11.16), (-38.76, 75.81, 12.19), (-36.97, 73.44, 12.72), (-35.82, 72.42, 12.83), (-33.6, 71.2, 12.85)],
          -1: [(-41.8, 84.9, 7.4), (-41.6, 83.5, 8.15), (-41.1, 82.0, 8.8), (-40.9, 80.6, 9.6), (-39.97, 78.13, 10.19), (-38.63, 75.62, 10.96), (-36.76, 73.39, 11.32), (-35.63, 72.41, 11.43), (-33.6, 71.2, 11.45)]}
HOSE_B = {1: [(-53.92, 78.13, 6.11), (-54.45, 75.05, 5.33), (-53.63, 72.15, 5.01), (-52.21, 69.58, 5.05), (-50.40, 67.39, 5.65), (-48.39, 65.51, 6.62), (-45.83, 64.46, 7.72),
              (-42.98, 64.45, 8.71), (-40.13, 64.82, 9.75), (-37.39, 65.99, 10.45), (-36.24, 66.96, 10.80), (-35.29, 68.21, 11.24), (-34.3, 69.6, 11.9), (-33.6, 70.6, 12.5)],
          -1: [(-54.13, 78.14, 5.38), (-54.57, 75.04, 4.70), (-53.61, 72.14, 4.29), (-52.14, 69.50, 4.28), (-50.29, 67.17, 4.85), (-48.12, 65.39, 5.84), (-45.51, 64.54, 6.90),
               (-42.73, 64.51, 7.74), (-39.93, 65.13, 8.58), (-37.24, 66.42, 9.09), (-36.05, 67.42, 9.38), (-34.99, 68.57, 9.84), (-34.2, 69.6, 10.5), (-33.6, 70.6, 11.1)]}
COLLAR_Z = {1: 12.85, -1: 11.47}
COLLAR = [((-34.49, 71.74), 3.0), ((-34.22, 71.62), 3.55), ((-33.76, 71.42), 3.7), ((-30.82, 70.14), 3.7), ((-30.36, 69.95), 3.55), ((-30.09, 69.83), 3.0)]
FEED = {1: [(-31.0, 70.2, 12.85), (-29.88, 69.76, 12.39), (-28.74, 69.40, 11.82), (-26.20, 68.87, 11.14), (-23.30, 68.63, 10.88), (-20.5, 68.5, 10.9)],
        -1: [(-31.0, 70.2, 11.47), (-30.18, 69.98, 11.37), (-28.96, 69.53, 10.83), (-26.22, 68.90, 10.60), (-23.29, 68.69, 10.98), (-20.5, 68.5, 10.9)]}

def _curve(pts, step=0.25):
    """A smooth line through the points (Catmull-Rom), as points about `step` apart with their length along it."""
    P = [pts[0]] + list(pts) + [pts[-1]]; out = []
    for k in range(1, len(P) - 2):
        a, b, c, d = P[k - 1], P[k], P[k + 1], P[k + 2]; n = max(2, int(math.dist(b, c) / step))
        for i in range(n):
            t = i / float(n)
            out.append(tuple(0.5 * (2 * b[m] + (c[m] - a[m]) * t + (2 * a[m] - 5 * b[m] + 4 * c[m] - d[m]) * t * t + (3 * b[m] - a[m] - 3 * c[m] + d[m]) * t ** 3) for m in range(3)))
    out.append(tuple(pts[-1])); s = [0.0]
    for a, b in zip(out[:-1], out[1:]): s.append(s[-1] + math.dist(a, b))
    return out, s

def _at(line, s, where):
    k = max(i for i in range(len(s)) if s[i] <= where + 1e-9); k = min(k, len(s) - 2); t = (where - s[k]) / ((s[k + 1] - s[k]) or 1.0)
    return tuple(line[k][m] + (line[k + 1][m] - line[k][m]) * t for m in range(3))

def _ribbed(pts, side, first, last, r_out=R_OUT, r_in=R_IN, tip=False, n=12):
    """A hose along the points: plain from its start to `first` and from `last` to its end (hidden lengths), ribs
    between. tip: the start is closed in a round tip."""
    line, s = _curve(pts); L = s[-1]; path = []
    if tip: path += [(_at(line, s, 0.0), 0.9), (_at(line, s, 0.3), 1.8), (_at(line, s, 0.8), 2.45), (_at(line, s, 1.6), 2.85), (_at(line, s, 5.6), 2.9), (_at(line, s, 6.0), r_in)]      # a plain sleeve, a round end
    else: path += [(_at(line, s, 0.0), r_in)]
    count = max(1, int(round((L - last - first) / PITCH))); pitch = (L - last - first) / count
    for k in range(count):
        a = first + k * pitch
        path += [(_at(line, s, a), r_in), (_at(line, s, a + (pitch - RIB) / 2), r_out), (_at(line, s, a + (pitch + RIB) / 2), r_out)]
    path += [(_at(line, s, L - last), r_in), (_at(line, s, L), r_in)]
    path = [((p[0], p[1], side * p[2]), r) for p, r in path]
    return tube(path, n=n, caps=(False, False))

def hose_a(side): return _ribbed(HOSE_A[side], side, 6.3, 1.6, tip=True)
def hose_b(side): return _ribbed(HOSE_B[side], side, 3.2, 1.6)
def feed(side): return _ribbed(FEED[side], side, 2.6, 1.2, r_out=2.3, r_in=2.0)
def collar(side): return tube([((p[0], p[1], side * COLLAR_Z[side]), r) for p, r in COLLAR], n=16)

PIECES = tuple(('Retopo_%s%s' % (name, 'L' if side > 0 else 'R'), (lambda f=f, side=side: f(side)))
               for name, f in (('HoseA', hose_a), ('HoseB', hose_b), ('HoseCollar', collar), ('HoseFeed', feed)) for side in (1, -1))

import seal
# closed solids (seal.py). The ribbed hoses get no holding rows: their ribs are small rounds, 0.3 high; the collars do.
PIECES = tuple((name, seal.finish(piece, name, held='Collar' in name)) for name, piece in PIECES)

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
