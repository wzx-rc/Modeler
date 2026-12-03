# -*- coding: utf-8 -*-
"""Retopo by reading: every piece finished as a closed solid, as it would be modelled for print, and still a piece
of its own (nothing is welded: the pieces go into each other).

close(V, F): the open borders of a piece are closed, all quads, no new point on the shell:
  - a border that is its own mirror image (the piece is the same on both sides of the gun, z = 0 is its mirror
    plane): rungs across the gun from each border point to its mirror image, a wall through the gun along the
    border. Where the border crosses the mirror plane at a point, the rungs are cut in two by a middle line, so the
    wall is the same on both sides;
  - two borders that are each other's mirror image: joined across the gun (a bar through it);
  - any other border (a rivet, a hose's end): a flat lid of rungs across its narrow way.
hold(V, F, keep): a holding bevel on the hard edges that have none (see hold's own text).
finish(piece): the piece closed, then held when HOLD is on. HOLD = False gives the state before the bevels.
"""
import math

HOLD = True
CLOSE = True

def _key(p): return (round(p[0], 4) + 0.0, round(p[1], 4) + 0.0, round(p[2], 4) + 0.0)

def border_loops(F):
    """The open borders, each as a loop of point numbers (it runs against its faces: the way a lid's face turns)."""
    E = {}
    for f in F:
        for a, b in zip(f, f[1:] + f[:1]): E.setdefault((min(a, b), max(a, b)), []).append((a, b))
    nxt = {}
    for l in E.values():
        if len(l) == 1: a, b = l[0]; nxt.setdefault(b, []).append(a)
    out = []; used = set()
    for s in sorted(nxt):
        for t in nxt[s]:
            if (s, t) in used: continue
            L = [s]; cur = t; used.add((s, t))
            while cur != s:
                L.append(cur); n = [x for x in nxt[cur] if (cur, x) not in used][0]; used.add((cur, n)); cur = n
            out.append(L)
    return out

def _d2(a, b): return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2

def _sound(V, q):
    """A quad that is neither folded nor flat on a line: its four corners turn the same way."""
    p = [V[i] for i in q]; n = []; big = 0.0
    for k in range(4):
        a, b, c = p[k - 1], p[k], p[(k + 1) % 4]; u = [a[m] - b[m] for m in range(3)]; w = [c[m] - b[m] for m in range(3)]
        n.append((w[1] * u[2] - w[2] * u[1], w[2] * u[0] - w[0] * u[2], w[0] * u[1] - w[1] * u[0]))
        big = max(big, math.sqrt(_d2(a, b) * _d2(c, b)))
    m = [sum(x[k] for x in n) for k in range(3)]; l = math.sqrt(sum(k * k for k in m)) or 1.0
    return all(sum(x[k] * m[k] for k in range(3)) / l > 0.02 * big for x in n)

def _grid(V, L, k, s, point, ruled=False):
    """The loop filled by a grid: its corners are the loop's points k, k + s, k + N / 2, k + N / 2 + s. A Coons patch
    (for a flat loop), or ruled: straight rungs from one long side to the other, cut as the two ends are (a patch
    would sag under a loop that is not flat)."""
    N = len(L); r = N // 2 - s; at = lambda j: V[L[(k + j) % N]]; idx = lambda j: L[(k + j) % N]
    G = [[None] * (r + 1) for _ in range(s + 1)]
    for u in range(s + 1): G[u][0] = idx(u); G[u][r] = idx(2 * s + r - u)
    for v in range(r + 1): G[s][v] = idx(s + v); G[0][v] = idx(N - v)
    c00, c10, c11, c01 = at(0), at(s), at(s + r), at(2 * s + r)
    def share(row, u):                                    # where the end's point u stands between the end's two corners
        a, b, p = V[row[0]], V[row[-1]], V[row[u]]; d = _d2(a, b)
        return sum((p[m] - a[m]) * (b[m] - a[m]) for m in range(3)) / d if d > 1e-12 else u / float(s)
    bot = [G[u][0] for u in range(s + 1)]; top = [G[u][r] for u in range(s + 1)]
    for u in range(1, s):
        for v in range(1, r):
            t, w = u / float(s), v / float(r); a, b, c, d = at(N - v), at(s + v), at(u), at(2 * s + r - u)
            if ruled: t = (1 - w) * share(bot, u) + w * share(top, u); G[u][v] = point(tuple((1 - t) * a[m] + t * b[m] for m in range(3)))
            else: G[u][v] = point(tuple((1 - t) * a[m] + t * b[m] + (1 - w) * c[m] + w * d[m]
                                        - ((1 - t) * (1 - w) * c00[m] + t * (1 - w) * c10[m] + (1 - t) * w * c01[m] + t * w * c11[m]) for m in range(3)))
    return [[G[u][v], G[u + 1][v], G[u + 1][v + 1], G[u][v + 1]] for u in range(s) for v in range(r)]

MARGIN = 0.6          # a lid stands this far under the deepest point of its shell

def close(V, F):
    """The piece closed: (points, quads, lid) where lid is the set of the new faces' numbers."""
    V = [tuple(p) for p in V]; F = [list(f) for f in F]; n0 = len(F)
    at = {}
    for i, p in enumerate(V): at.setdefault(_key(p), i)
    mir = [at.get(_key((p[0], p[1], -p[2]))) for p in V]
    loops = border_loops(F); done = set()
    link = {}
    for f in F:
        for a, b in zip(f, f[1:] + f[:1]): link.setdefault(a, set()).add(b); link.setdefault(b, set()).add(a)
    def part(i):                                          # the points of the shell that holds point i
        seen = {i}; todo = [i]
        while todo:
            for j in link[todo.pop()]:
                if j not in seen: seen.add(j); todo.append(j)
        return seen
    def lid(L, starts, ruled=False):
        """The grid of fewest quads whose quads are all sound, among the starts (k, s) given."""
        N = len(L); best = None
        for k, s in starts:
            if s < 1 or N // 2 - s < 1: continue
            nv = len(V); new = []
            def point(p): new.append(p); return nv + len(new) - 1
            Q = _grid(V, L, k, s, point, ruled); W = V + new
            if len(set(_key(p) for p in new)) < len(new): continue
            bad = sum(1 for q in Q if len(set(q)) < 4 or not _sound(W, q))
            cost = (bad, len(Q), s if ruled else 0, sum(_d2(W[q[0]], W[q[1]]) for q in Q))
            if best is None or cost < best[0]: best = (cost, Q, new)
        if best is None: raise ValueError('a border of %d sides has no lid' % N)
        V.extend(best[2]); mir.extend([None] * len(best[2])); F.extend(best[1])
        return best[0][0]
    flaws = 0
    for li, L in enumerate(loops):
        if li in done: continue
        N = len(L); S = set(L); starts = [(k, s) for k in range(N) for s in range(1, N // 4 + 1)]
        if N % 2: raise ValueError('a border of %d sides cannot be closed with quads' % N)
        c = [sum(V[i][m] for i in L) / N for m in range(3)]; A = [0.0, 0.0, 0.0]
        for i, j in zip(L, L[1:] + L[:1]):
            p, q = [V[i][m] - c[m] for m in range(3)], [V[j][m] - c[m] for m in range(3)]
            A[0] += p[1] * q[2] - p[2] * q[1]; A[1] += p[2] * q[0] - p[0] * q[2]; A[2] += p[0] * q[1] - p[1] * q[0]
        l = math.sqrt(sum(x * x for x in A)); A = [x / l for x in A]          # (out of the shell: toward the inside of the gun)
        h = lambda i: sum((V[i][m] - c[m]) * A[m] for m in range(3))
        low = max(h(i) for i in L); flat = max(abs(h(i)) for i in L)
        twin = [lj for lj, M in enumerate(loops) if lj != li and lj not in done and len(M) == N and set(M) == set(mir[i] for i in L)]
        if all(mir[i] in S for i in L):
            on = [k for k in range(N) if mir[L[k]] == L[k]]
            over = [k for k in range(N) if mir[L[k]] == L[(k + 1) % N]]
            if len(on) + len(over) == 2:                              # the same on both sides: its lid too
                starts = [(over[0] - a, 2 * a + 1) for a in range(N // 4 + 1)] if over else [(on[0] - a, 2 * a) for a in range(1, N // 4 + 1)]
                flaws += lid(L, starts, True); continue                # rungs across the gun (a patch would sag under a border that is not flat)
        elif twin:                                                    # a bar through the gun
            done.add(twin[0])
            for a, b in zip(L, L[1:] + L[:1]): F.append([a, b, mir[b], mir[a]])
            continue
        # -- a flat lid, under the shell: the border goes down to a plane first when it is not flat, or when the shell
        #    dips under it or lies in it (a lid in the shell's own plane would leave a leaf without thickness)
        e1 = [V[L[1]][m] - V[L[0]][m] for m in range(3)]; k = sum(e1[m] * A[m] for m in range(3)); e1 = [e1[m] - k * A[m] for m in range(3)]
        k = math.sqrt(sum(x * x for x in e1)); e1 = [x / k for x in e1]; e2 = (A[1] * e1[2] - A[2] * e1[1], A[2] * e1[0] - A[0] * e1[2], A[0] * e1[1] - A[1] * e1[0])
        flatten = lambda i: (sum((V[i][m] - c[m]) * e1[m] for m in range(3)), sum((V[i][m] - c[m]) * e2[m] for m in range(3)))
        poly = [flatten(i) for i in L]
        def over_lid(i):                                  # is the point over the lid (inside the border seen along A)?
            x, y = flatten(i); inside = False
            for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
                if (y0 > y) != (y1 > y) and x < x0 + (x1 - x0) * (y - y0) / (y1 - y0): inside = not inside
                dx, dy = x1 - x0, y1 - y0; t = min(max(((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy or 1.0), 0.0), 1.0)
                if (x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2 < 0.09: return False      # (a wall that hangs from the border is not over the lid)
            return inside
        rest = [h(i) for i in part(L[0]) if i not in S and h(i) > -0.05 and over_lid(i)]
        d = max(max(rest), low) + MARGIN if rest else low + MARGIN / 2 if flat > 0.02 else None
        if d is not None:
            Lq = []
            for i in L: V.append(tuple(V[i][m] + A[m] * (d - h(i)) for m in range(3))); mir.append(None); Lq.append(len(V) - 1)
            for a in range(N): F.append([L[a], L[(a + 1) % N], Lq[(a + 1) % N], Lq[a]])
            L = Lq
        flaws += lid(L, starts)
    F = outward(V, F)
    return V, F, set(range(n0, len(F)))

def outward(V, F):
    """Every part's faces turned the same way, outward (by the part's volume when it is closed)."""
    E = {}
    for fi, f in enumerate(F):
        for a, b in zip(f, f[1:] + f[:1]): E.setdefault((min(a, b), max(a, b)), []).append(fi)
    F = [list(f) for f in F]; seen = set()
    for f0 in range(len(F)):
        if f0 in seen: continue
        seen.add(f0); todo = [f0]; part = [f0]
        while todo:
            fi = todo.pop(); f = F[fi]
            for a, b in zip(f, f[1:] + f[:1]):
                for fj in E[(min(a, b), max(a, b))]:
                    if fj == fi or fj in seen: continue
                    g = F[fj]
                    if any(g[k] == a and g[(k + 1) % 4] == b for k in range(4)): g.reverse()
                    seen.add(fj); todo.append(fj); part.append(fj)
        c = [sum(V[i][k] for fi in part for i in F[fi]) / (4.0 * len(part)) for k in range(3)]; vol = 0.0
        for fi in part:
            p = [[V[i][k] - c[k] for k in range(3)] for i in F[fi]]
            for a, b, d in ((p[0], p[1], p[2]), (p[0], p[2], p[3])):
                vol += a[0] * (b[1] * d[2] - b[2] * d[1]) + a[1] * (b[2] * d[0] - b[0] * d[2]) + a[2] * (b[0] * d[1] - b[1] * d[0])
        if vol < 0:
            for fi in part: F[fi].reverse()
    return F

_made = {}

def finish(piece, name=None):
    """The piece closed (and held): a piece that carries its own frame keeps it."""
    import front
    if hasattr(piece, 'plain'): return front.local(finish(piece.plain, name), piece.frame)
    def made():
        k = (id(piece), CLOSE, HOLD)
        if k not in _made:
            keep = front.PLACE; front.PLACE = False
            try: V, F = piece()
            finally: front.PLACE = keep
            if CLOSE:
                V, F, lid = close(V, F)
                if HOLD: V, F = hold(V, F, lid)
            _made[k] = (V, F)
        V, F = _made[k]
        return front._placed(V), [list(f) for f in F]
    made.raw = piece; return made

def hold(V, F, lid=()):
    return V, F
