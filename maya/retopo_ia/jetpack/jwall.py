# -*- coding: utf-8 -*-
"""A wall swept along y (a horizontal section loop carried up), with stadium slots set in its grid.
Section: polyline in (x, z), parametrised by arc length s. Rows: (y, inset) pairs (inset pulls the row in along the
wall's inward normal, for rounded top and bottom edges). A slot takes 3 rows of cells and m columns: a quad ring
to its rim, a holding ring, a wall, a bottom; its ends are half rounds whose loops turn round the end."""
import math
from kit import Mesh

class Loop:
    def __init__(self, pts):
        self.P = pts; self.S = [0.0]
        for a, b in zip(pts, pts[1:]): self.S.append(self.S[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self.L = self.S[-1]
    def at(self, s):
        s = min(max(s, 0.0), self.L); i = 0
        while i < len(self.S) - 2 and self.S[i + 1] < s: i += 1
        t = (s - self.S[i]) / ((self.S[i + 1] - self.S[i]) or 1); a, b = self.P[i], self.P[i + 1]
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    def inward(self, s, side=1):
        """Unit normal pointing inside (left of the walk when side = 1)."""
        h = 0.006; a, b = self.at(s - h), self.at(s + h); tx, tz = b[0] - a[0], b[1] - a[1]; l = math.hypot(tx, tz) or 1
        return (-tz / l * side, tx / l * side)
    def s_of_x(self, x, s0=0.0, s1=None):
        """First arc length (from s0) where the loop crosses x."""
        s1 = self.L if s1 is None else s1; n = 400; prev = None
        for k in range(n + 1):
            s = s0 + (s1 - s0) * k / n; px = self.at(s)[0]
            if prev is not None and (prev[1] - x) * (px - x) <= 0:
                return prev[0] + (s - prev[0]) * (x - prev[1]) / ((px - prev[1]) or 1e-9)
            prev = (s, px)
        return None

def wall(loop, cols, rows, slots=(), side=1, rim=0.0165, depth=0.025, closed=False, rect=None, top=None):
    """cols: arc lengths; rows: (y, inset); slots: (k0, k1, i0, s_left, s_right, y_centre).
    top = (fn(s), y_from): a height added to the rows above y_from, growing to fn(s) at the last row (a wall whose
    top edge is not level). Returns mesh and grid G[i][k] (vertex ids)."""
    y0, y1 = rows[0][0], rows[-1][0]
    def P(s, y, d):
        x, z = loop.at(s); nx, nz = loop.inward(s, side)
        if top is not None and y > top[1]: y += top[0](s) * (y - top[1]) / (y1 - top[1])
        return (x + nx * d, y, z + nz * d)
    return grid_sheet(P, cols, rows, slots, rim, depth, closed, rect=rect)

def grid_sheet(P, cols, rows, slots=(), rim=0.0165, depth=0.025, closed=False, keep=None, rect=None):
    """Same on any surface P(s, y, depth); keep(i, k) tells which cells exist (all by default).
    rect = (corner radius, [(inset, depth), ...]): the slots are rounded rectangles (s_left to s_right, half height
    rim) with a soft lip, each loop pulled in by its inset and pushed down by its depth; else stadiums."""
    m = Mesh()
    G = [[m.v(P(s, y, d)) for s in cols] for y, d in rows]
    skip = set()
    for k0, k1, i0, sl, sr, yc in slots:
        for i in range(i0, i0 + 3):
            for k in range(k0, k1): skip.add((i, k))
    nk = len(cols) if closed else len(cols) - 1
    for i in range(len(rows) - 1):
        for k in range(nk):
            if (i, k) not in skip and (keep is None or keep(i, k)):
                k2 = (k + 1) % len(cols); m.q(G[i][k], G[i][k2], G[i + 1][k2], G[i + 1][k])
    for k0, k1, i0, sl, sr, yc in slots:
        ring = [G[i0][k] for k in range(k0, k1 + 1)] + [G[i0 + 1][k1], G[i0 + 2][k1]] + \
               [G[i0 + 3][k] for k in range(k1, k0 - 1, -1)] + [G[i0 + 2][k0], G[i0 + 1][k0]]
        def rimpts(R, d):
            pts = []
            end = lambda sc, a: P(sc + R * math.cos(math.radians(a)), yc + R * math.sin(math.radians(a)), d)
            pts.append(end(sl, 240))
            pts += [P(cols[k], yc - R, d) for k in range(k0 + 1, k1)]
            pts += [end(sr, 300), end(sr, 340), end(sr, 20), end(sr, 60)]
            pts += [P(cols[k], yc + R, d) for k in range(k1 - 1, k0, -1)]
            pts += [end(sl, 120), end(sl, 160), end(sl, 200)]
            return [m.v(p) for p in pts]
        def rectpts(ins, d):
            a, b = min(sl, sr) + ins, max(sl, sr) - ins; h = rim - ins; c = max(rect[0] - ins * 0.6, rect[0] * 0.3); q = c * 0.2929
            cl = lambda s: min(max(s, a + c), b - c)
            pts = [P(a + q, yc - h + q, d)] + [P(cl(cols[k]), yc - h, d) for k in range(k0 + 1, k1)]
            pts += [P(b - q, yc - h + q, d), P(b, yc - h / 3, d), P(b, yc + h / 3, d), P(b - q, yc + h - q, d)]
            pts += [P(cl(cols[k]), yc + h, d) for k in range(k1 - 1, k0, -1)]
            pts += [P(a + q, yc + h - q, d), P(a, yc + h / 3, d), P(a, yc - h / 3, d)]
            return [m.v(p) for p in pts]
        if rect is not None: loops = [rectpts(i, d) for i, d in rect[1]]
        else: loops = [rimpts(rim, 0.0), rimpts(rim * 0.93, 0.0025), rimpts(rim * 0.88, depth * 0.85), rimpts(rim * 0.8, depth)]
        n = len(ring)
        for j in range(n): m.q(ring[j], ring[(j + 1) % n], loops[0][(j + 1) % n], loops[0][j])
        for A, B in zip(loops, loops[1:]):
            for j in range(n): m.q(A[j], A[(j + 1) % n], B[(j + 1) % n], B[j])
        b = loops[-1]; mm = k1 - k0                    # bottom: index 0 = left-bottom end, 1..mm-1 bottom run
        bot = list(range(1, mm)); top = [n - 4 - j for j in range(0, mm - 1)][::-1]   # top run, same columns order
        top = [mm + 4 + (mm - 2 - j) for j in range(mm - 1)]
        for j in range(mm - 2): m.q(b[bot[j]], b[bot[j + 1]], b[top[j + 1]], b[top[j]])
        # right end: bot[-1], mm(300), mm+1(340), mm+2(20), mm+3(60), top[-1]
        m.q(b[bot[-1]], b[mm], b[mm + 1], b[mm + 2]); m.q(b[bot[-1]], b[mm + 2], b[mm + 3], b[top[-1]])
        # left end: top[0], n-3(120), n-2(160), n-1(200), 0(240), bot[0]
        m.q(b[top[0]], b[n - 3], b[n - 2], b[n - 1]); m.q(b[top[0]], b[n - 1], b[0], b[bot[0]])
    return m, G
