# -*- coding: utf-8 -*-
"""Retopo by reading: the two ribbed hoses of the rear, the collar where they meet and the feed tube that goes on to
the slide's handle; the same on both sides of the gun. Each is a tube of rings of 12, open at its ends (they are in
the cap, in the collar, in the handle); hose A ends on the rear plate in a round tip.

Centre lines read on the scan (the middle of the hose's band seen from the side, its top less its radius)."""
import math
import front
from front import write_obj, borders
from barrel import tube

PITCH, RIB, R_OUT, R_IN = 2.1, 1.4, 2.6, 2.25        # a rib every 2.1: flat for 1.4, then a V groove
HOSE_A = [(-42.3, 85.9, 7.2), (-42.0, 83.7, 8.4), (-41.2, 80.45, 10.3), (-39.8, 77.35, 10.9), (-37.8, 74.2, 11.7), (-35.25, 71.9, 12.1), (-33.3, 70.8, 12.2)]
HOSE_B = [(-54.3, 78.0, 4.6), (-54.2, 75.3, 4.6), (-54.1, 72.85, 4.7), (-53.1, 70.6, 4.6), (-51.6, 68.2, 5.0), (-50.0, 66.5, 5.6), (-47.9, 65.15, 6.7),
          (-45.0, 64.35, 7.9), (-42.0, 64.5, 8.7), (-39.4, 65.25, 9.4), (-37.1, 66.7, 10.0), (-35.4, 68.6, 10.8), (-33.6, 70.4, 12.0)]
COLLAR = [((-35.6, 71.8, 12.2), 3.0), ((-35.2, 71.6, 12.2), 3.55), ((-34.6, 71.3, 12.2), 3.7), ((-31.3, 69.9, 12.2), 3.7), ((-30.7, 69.65, 12.2), 3.55), ((-30.3, 69.5, 12.2), 3.0)]
FEED = [(-31.5, 69.9, 12.2), (-29.6, 69.0, 11.3), (-28.0, 68.6, 10.9), (-25.0, 68.5, 10.9), (-20.5, 68.5, 10.9)]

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
    if tip: path += [(_at(line, s, 0.0), 1.0), (_at(line, s, 0.4), 2.1), (_at(line, s, 1.2), 2.85), (_at(line, s, 3.5), 2.85), (_at(line, s, 3.9), r_in)]
    else: path += [(_at(line, s, 0.0), r_in)]
    count = max(1, int(round((L - last - first) / PITCH))); pitch = (L - last - first) / count
    for k in range(count):
        a = first + k * pitch
        path += [(_at(line, s, a), r_in), (_at(line, s, a + (pitch - RIB) / 2), r_out), (_at(line, s, a + (pitch + RIB) / 2), r_out)]
    path += [(_at(line, s, L - last), r_in), (_at(line, s, L), r_in)]
    path = [((p[0], p[1], side * p[2]), r) for p, r in path]
    return tube(path, n=n, caps=(False, False))

def hose_a(side): return _ribbed(HOSE_A, side, 4.2, 1.6, tip=True)
def hose_b(side): return _ribbed(HOSE_B, side, 3.2, 1.6)
def feed(side): return _ribbed(FEED, side, 2.6, 1.2, r_out=2.3, r_in=2.0)
def collar(side): return tube([((p[0], p[1], side * p[2]), r) for p, r in COLLAR], n=16)

PIECES = tuple(('Retopo_%s%s' % (name, 'L' if side > 0 else 'R'), (lambda f=f, side=side: f(side)))
               for name, f in (('HoseA', hose_a), ('HoseB', hose_b), ('HoseCollar', collar), ('HoseFeed', feed)) for side in (1, -1))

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
