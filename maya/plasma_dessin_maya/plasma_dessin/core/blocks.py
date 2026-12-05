"""Fill par blocs en grille (v0.20.6).

Romain, 5 déc 2026 : comparaison Algo contre IA sur 31 formes ; le découpage
« IA » fait mieux là où l'algorithme en anneaux échoue (L, U, plusieurs trous,
formes à angles droits). Ce module porte ce découpage en règle :

* un contour à angles droits (chaque côté parallèle à l'un des deux axes de
  la forme) est coupé en grille par des droites passant par ses sommets ;
* chaque trou reçoit sa propre cellule (droites au ras de sa boîte, plus une
  marge), remplie en 4 secteurs du trou vers les coins de la cellule ;
* les autres cellules sont des grilles de quads réguliers.

Le nombre de segments d'une colonne (ou d'une rangée) est le même dans toutes
ses cellules : les blocs se soudent sans sommet en T. Un trou aux points
imposés (cercle, « Respect segments ») fixe les segments de sa colonne et de sa
rangée. Toute forme qui ne s'y prête pas renvoie None : le Fill habituel prend
le relais.
"""
import math

from .fill import (FillResult, _along, _curve_of, find_corners, is_guide, point_in_polygon, quality,
                   signed_area, SEGMENTED)

ANGLE_TOL = math.radians(1.0)


def _dedupe(loop, eps=1e-9):
    out = []
    for p in loop:
        p = (float(p[0]), float(p[1]))
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > eps:
            out.append(p)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def _frame(loop):
    """Axes de la forme : le plus long côté. None si un côté n'est pas dans ces axes."""
    n = len(loop)
    edges = [(loop[i], loop[(i + 1) % n]) for i in range(n)]
    a, b = max(edges, key=lambda e: math.hypot(e[1][0] - e[0][0], e[1][1] - e[0][1]))
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    for p, q in edges:
        t = (math.atan2(q[1] - p[1], q[0] - p[0]) - ang) % (math.pi / 2)
        if min(t, math.pi / 2 - t) > ANGLE_TOL:
            return None
    return ang


class _Frame:
    def __init__(self, ang, origin):
        self.c, self.s, self.o = math.cos(ang), math.sin(ang), origin

    def to(self, p):
        x, y = p[0] - self.o[0], p[1] - self.o[1]
        return (x * self.c + y * self.s, -x * self.s + y * self.c)

    def back(self, p):
        return (self.o[0] + p[0] * self.c - p[1] * self.s, self.o[1] + p[0] * self.s + p[1] * self.c)


# ------------------------------------------------------------ maillage
class _Mesh:
    def __init__(self):
        self.v, self.f, self._grid = [], [], {}

    def vid(self, p):
        kx, ky = int(round(p[0] * 1e5)), int(round(p[1] * 1e5))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in self._grid.get((kx + dx, ky + dy), ()):
                    q = self.v[i]
                    if abs(q[0] - p[0]) < 2e-6 and abs(q[1] - p[1]) < 2e-6:
                        return i
        self.v.append((p[0], p[1]))
        self._grid.setdefault((kx, ky), []).append(len(self.v) - 1)
        return len(self.v) - 1

    def quad(self, pts, flip=False):
        ids = [self.vid(p) for p in pts]
        if len(set(ids)) == 4:
            self.f.append(tuple(ids[::-1] if flip else ids))


def _seg(a, b, n):
    return [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n + 1)]


def _coons(mesh, B, R, T, L):
    """Patch à 4 côtés (B, T : gauche -> droite ; L, R : bas -> haut), même nombre de segments en face."""
    n, m = len(B) - 1, len(L) - 1

    def prm(path):
        acc = [0.0]
        for i in range(1, len(path)):
            acc.append(acc[-1] + math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]))
        return [x / (acc[-1] or 1.0) for x in acc]
    uB, uT, vL, vR = prm(B), prm(T), prm(L), prm(R)
    G = []
    for r in range(m + 1):
        row = []
        for j in range(n + 1):
            if r == 0:
                row.append(B[j])
                continue
            if r == m:
                row.append(T[j])
                continue
            if j == 0:
                row.append(L[r])
                continue
            if j == n:
                row.append(R[r])
                continue
            u, v = j / float(n), r / float(m)
            for _ in range(4):
                u = (1 - v) * uB[j] + v * uT[j]
                v = (1 - u) * vL[r] + u * vR[r]
            row.append(tuple((1 - v) * B[j][k] + v * T[j][k] + (1 - u) * L[r][k] + u * R[r][k]
                             - ((1 - u) * (1 - v) * B[0][k] + u * (1 - v) * B[n][k]
                                + (1 - u) * v * T[0][k] + u * v * T[n][k]) for k in (0, 1)))
        G.append(row)
    # Sens du patch d'après son bord : un quad replié reste visible (aire négative).
    flip = signed_area(B + R[1:] + T[::-1][1:] + L[::-1][1:-1]) < 0
    for r in range(m):
        for j in range(n):
            mesh.quad((G[r][j], G[r][j + 1], G[r + 1][j + 1], G[r + 1][j]), flip)


# ------------------------------------------------------------ trous
class _Hole:
    def __init__(self, comp, frame, respect):
        self.comp = comp
        pts = [frame.to(p) for p in _dedupe(comp["points"])]
        if signed_area(pts) < 0:
            pts.reverse()
        t = comp.get("type")
        data = comp.get("data") or {}
        if (respect and t in SEGMENTED) or data.get("fixed"):
            self.mode = "exact"
        elif t in ("trace", "rect", "path") or data.get("bevel"):
            self.mode = "keep"
        else:
            self.mode = "free"
            fine = [frame.to(p) for p in _dedupe(_curve_of(comp))]
            pts = fine if signed_area(fine) > 0 else fine[::-1]
        self.pts = pts
        self.hard = set(range(len(pts))) if self.mode != "free" else set(find_corners(pts))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.box = (min(xs), min(ys), max(xs), max(ys))
        a = 0.0
        cx = cy = 0.0
        for i, p in enumerate(pts):
            q = pts[(i + 1) % len(pts)]
            w = p[0] * q[1] - q[0] * p[1]
            a += w
            cx += (p[0] + q[0]) * w
            cy += (p[1] + q[1]) * w
        self.c = (cx / (3 * a), cy / (3 * a)) if abs(a) > 1e-12 else ((xs[0] + xs[-1]) / 2, (ys[0] + ys[-1]) / 2)

    def angle_ids(self, corners):
        """Sommets du trou dans la direction des 4 coins de la cellule (CCW, distincts)."""
        n = len(self.pts)

        def ang(p):
            return math.atan2(p[1] - self.c[1], p[0] - self.c[0]) % (2 * math.pi)
        a = [ang(p) for p in self.pts]
        ids = []
        for q in corners:
            t = ang(q)
            ids.append(min(range(n), key=lambda i: min(abs(a[i] - t), 2 * math.pi - abs(a[i] - t))))
        for k in range(1, 4):
            while (ids[k] - ids[0]) % n <= (ids[k - 1] - ids[0]) % n:
                ids[k] = (ids[k] + 1) % n
        return ids

    def piece(self, i, j):
        n = len(self.pts)
        out, k = [i], i
        while k != j:
            k = (k + 1) % n
            out.append(k)
        return out

    def native(self, i, j):
        ids = self.piece(i, j)
        if self.mode == "free":
            return sum(1 for k in ids[1:-1] if k in self.hard) + 1
        return len(ids) - 1

    def take(self, i, j, n):
        ids = self.piece(i, j)
        pts = [self.pts[k] for k in ids]
        if self.mode == "exact":
            return pts
        fixed = [k for k, i0 in enumerate(ids) if i0 in self.hard or k in (0, len(ids) - 1)]
        pieces = [pts[a:b + 1] for a, b in zip(fixed, fixed[1:])]
        lens = [sum(math.hypot(p[k + 1][0] - p[k][0], p[k + 1][1] - p[k][1]) for k in range(len(p) - 1))
                for p in pieces]
        counts = [1] * len(pieces)
        while sum(counts) < n:
            k = max(range(len(pieces)), key=lambda q: (lens[q] / counts[q], -q))
            counts[k] += 1
        out = [pts[0]]
        for p, c in zip(pieces, counts):
            out.extend(_along(p, c)[1:])
        return out


def _min_angle(v, faces):
    best = 180.0
    for f in faces:
        for k in range(4):
            a, b, c = v[f[k - 1]], v[f[k]], v[f[(k + 1) % 4]]
            v1, v2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
            l1, l2 = math.hypot(*v1), math.hypot(*v2)
            if l1 < 1e-12 or l2 < 1e-12:
                return 0.0
            cross = v2[0] * v1[1] - v2[1] * v1[0]
            ang = math.degrees(math.atan2(abs(cross), v1[0] * v2[0] + v1[1] * v2[1]))
            if cross < 0:   # coin rentrant : quad replié
                return -1.0
            best = min(best, ang)
    return best


def _relax_holed(mesh, boxes, _unused, snap):
    """Lisse les sommets intérieurs des cellules percées (les bords des cellules,
    donc les droites de la grille, ne bougent pas) si l'angle minimum y gagne."""
    free = set()
    for i, p in enumerate(mesh.v):
        for x0, y0, x1, y1 in boxes:
            if x0 + snap < p[0] < x1 - snap and y0 + snap < p[1] < y1 - snap:
                free.add(i)
    border = set()
    edges = {}
    for f in mesh.f:
        for k in range(4):
            e = (min(f[k], f[(k + 1) % 4]), max(f[k], f[(k + 1) % 4]))
            edges[e] = edges.get(e, 0) + 1
    for (a, b), c in edges.items():
        if c == 1:
            border.update((a, b))
    free -= border   # le bord des trous reste
    if not free:
        return
    nb = {i: set() for i in free}
    for (a, b) in edges:
        if a in nb:
            nb[a].add(b)
        if b in nb:
            nb[b].add(a)
    base = list(mesh.v)
    best = (_min_angle(base, mesh.f), base)
    v = list(base)
    for it in range(1, 41):
        w = list(v)
        for i in free:
            sx = sum(v[j][0] for j in nb[i]) / len(nb[i])
            sy = sum(v[j][1] for j in nb[i]) / len(nb[i])
            w[i] = (v[i][0] + 0.6 * (sx - v[i][0]), v[i][1] + 0.6 * (sy - v[i][1]))
        v = w
        if it in (5, 15, 40):
            a = _min_angle(v, mesh.f)
            if a > best[0] + 2.0:
                best = (a, list(v))
    mesh.v = best[1]


# ------------------------------------------------------------ remplissage
def fill_blocks(components, rings=0, respect_segments=True, density=None):
    """Grille de blocs pour un contour à angles droits et ses trous, ou None."""
    if any(is_guide(c) for c in components):
        return None
    loops = [c for c in components if c.get("closed") and len(c.get("points") or ()) >= 3]
    if not loops:
        return None
    loops.sort(key=lambda c: abs(signed_area(c["points"])), reverse=True)
    outer = loops[0]
    data = outer.get("data") or {}
    if outer.get("type") not in ("trace", "rect", "path") or data.get("bevel"):
        return None
    oloop = _dedupe(outer["points"])
    if len(oloop) < 4:
        return None
    ang = _frame(oloop)
    if ang is None:
        return None
    holes_c = loops[1:]
    for h in holes_c:
        if not all(point_in_polygon(tuple(p), outer["points"]) for p in h["points"]):
            return None   # forme à côté du contour : pas ce cas-là
    for i, a in enumerate(holes_c):
        for b in holes_c[i + 1:]:
            if any(point_in_polygon(tuple(p), b["points"]) for p in a["points"]) or \
                    any(point_in_polygon(tuple(p), a["points"]) for p in b["points"]):
                return None   # trou dans un trou : les parties emboîtées gèrent
    fr = _Frame(ang, oloop[0])
    O = [fr.to(p) for p in oloop]
    if signed_area(O) < 0:
        O.reverse()
    holes = [_Hole(h, fr, respect_segments) for h in holes_c]
    xs0, ys0 = [p[0] for p in O], [p[1] for p in O]
    area = abs(signed_area(O))
    perim = sum(math.hypot(O[i][0] - O[i - 1][0], O[i][1] - O[i - 1][1]) for i in range(len(O)))
    h_size = perim / float(density) if density else math.sqrt(area) / 10.0
    snap = 1e-6 * max(max(xs0) - min(xs0), max(ys0) - min(ys0))

    # Droites de la grille : sommets du contour, puis boîte de chaque trou + marge.
    X = sorted(set(round(x, 9) for x in xs0))
    Y = sorted(set(round(y, 9) for y in ys0))
    own = {"x": set(X), "y": set(Y)}
    hx, hy = [], []
    # Trous côte à côte : leurs bandes qui se chevauchent sont fusionnées (une
    # même rangée de cellules pour deux trous à des hauteurs voisines).
    for axis, lines, store in ((0, X, hx), (1, Y, hy)):
        spans = []
        for H in holes:
            lo, hi = H.box[axis], H.box[axis + 2]
            m = 0.4 * max(H.box[2] - H.box[0], H.box[3] - H.box[1]) / 2.0
            spans.append([lo - m, hi + m, lo, hi])
        spans.sort()
        bands = []
        for sp in spans:
            if bands and sp[0] < bands[-1][1]:
                bd = bands[-1]
                bd[0], bd[1], bd[2], bd[3] = min(bd[0], sp[0]), max(bd[1], sp[1]), min(bd[2], sp[2]), max(bd[3], sp[3])
            else:
                bands.append(list(sp))
        for a0, b0, lo, hi in bands:
            below = [t for t in lines if t <= lo + snap]
            above = [t for t in lines if t >= hi - snap]
            if not below or not above:
                return None
            a, b = a0, b0
            if a - below[-1] < 0.3 * h_size:
                a = below[-1]   # droite du contour toute proche : la cellule s'y arrête
            if above[0] - b < 0.3 * h_size:
                b = above[0]
            store.extend((round(a, 9), round(b, 9)))

    def merge(lines, mine):
        lines = sorted(set(lines))
        out = [lines[0]]
        for t in lines[1:]:
            if t - out[-1] < 0.3 * h_size and not (out[-1] in mine and t in mine):
                if out[-1] in mine:
                    continue
                if t in mine:
                    out[-1] = t
                else:
                    out[-1] = (out[-1] + t) / 2.0
                continue
            out.append(t)
        return out
    X = merge(X + hx, own["x"])
    Y = merge(Y + hy, own["y"])
    # Aucune droite ne traverse un trou.
    for H in holes:
        x0, y0, x1, y1 = H.box
        if any(x0 - snap < x < x1 + snap for x in X) or any(y0 - snap < y < y1 + snap for y in Y):
            return None
    nx, ny = len(X) - 1, len(Y) - 1
    if nx * ny > 400:
        return None
    # Cellules dans le contour, cellule de chaque trou.
    cells = {}
    for i in range(nx):
        for j in range(ny):
            c = ((X[i] + X[i + 1]) / 2.0, (Y[j] + Y[j + 1]) / 2.0)
            if point_in_polygon(c, O):
                cells[(i, j)] = None
    for H in holes:
        x0, y0, x1, y1 = H.box
        key = (max(i for i in range(nx) if X[i] <= x0), max(j for j in range(ny) if Y[j] <= y0))
        if key not in cells or cells[key] is not None or not (X[key[0] + 1] >= x1 and Y[key[1] + 1] >= y1):
            return None
        cells[key] = H
    # Le contour suit les bords des cellules (pas de cellule à moitié dehors).
    inside_area = sum((X[i + 1] - X[i]) * (Y[j + 1] - Y[j]) for i, j in cells)
    if abs(inside_area - area) > 1e-6 * area:
        return None

    # Segments par colonne / rangée : à la taille voulue, imposés par les trous exacts.
    cols = [max(1, int(round((X[i + 1] - X[i]) / h_size))) for i in range(nx)]
    rows = [max(1, int(round((Y[j + 1] - Y[j]) / h_size))) for j in range(ny)]
    fixed_c, fixed_r = {}, {}
    cuts = {}
    for (i, j), H in cells.items():
        if H is None:
            continue
        corners = [(X[i], Y[j]), (X[i + 1], Y[j]), (X[i + 1], Y[j + 1]), (X[i], Y[j + 1])]
        ids = H.angle_ids(corners)
        n = len(H.pts)
        if H.mode == "exact":
            if n % 2:
                return None
            cnt = [(ids[(k + 1) % 4] - ids[k]) % n for k in range(4)]
            a = max(1, int(round((cnt[0] + cnt[2]) / 2.0)))
            b = n // 2 - a
            if b < 1:
                return None
            ids = [ids[0], (ids[0] + a) % n, (ids[0] + a + b) % n, (ids[0] + 2 * a + b) % n]
            for store, k, val in ((fixed_c, i, a), (fixed_r, j, b)):
                if store.get(k, val) != val:
                    return None
                store[k] = val
        else:
            cols[i] = max(cols[i], H.native(ids[0], ids[1]), H.native(ids[2], ids[3]))
            rows[j] = max(rows[j], H.native(ids[1], ids[2]), H.native(ids[3], ids[0]))
        cuts[(i, j)] = ids
    for (i, j), H in cells.items():
        if H is not None and H.mode != "exact":
            if fixed_c.get(i, cols[i]) < max(H.native(cuts[(i, j)][0], cuts[(i, j)][1]),
                                             H.native(cuts[(i, j)][2], cuts[(i, j)][3])):
                return None
            if fixed_r.get(j, rows[j]) < max(H.native(cuts[(i, j)][1], cuts[(i, j)][2]),
                                             H.native(cuts[(i, j)][3], cuts[(i, j)][0])):
                return None
    cols = [fixed_c.get(i, c) for i, c in enumerate(cols)]
    rows = [fixed_r.get(j, r) for j, r in enumerate(rows)]

    # Les points du contour sont tous sur les nœuds de la grille (droites par ses sommets).
    mesh = _Mesh()
    ring_rows = []
    for (i, j), H in cells.items():
        P = [(X[i], Y[j]), (X[i + 1], Y[j]), (X[i + 1], Y[j + 1]), (X[i], Y[j + 1])]
        a, b = cols[i], rows[j]
        sides = [_seg(P[0], P[1], a), _seg(P[1], P[2], b), _seg(P[3], P[2], a), _seg(P[0], P[3], b)]
        if H is None:
            _coons(mesh, *sides)
            continue
        ids = cuts[(i, j)]
        gap = min(H.box[0] - X[i], X[i + 1] - H.box[2], H.box[1] - Y[j], Y[j + 1] - H.box[3])
        r = rings if rings > 0 else max(1, min(4, int(round(2 * gap / h_size + 1))))
        ring_rows.append(r)
        lines = [_seg(H.pts[ids[k]], P[k], r) for k in range(4)]
        hp = [H.take(ids[k], ids[(k + 1) % 4], (a, b, a, b)[k]) for k in range(4)]
        _coons(mesh, hp[0], lines[1], sides[0], lines[0])
        _coons(mesh, hp[1], lines[2], sides[1], lines[1])
        _coons(mesh, hp[2], lines[3], sides[2][::-1], lines[2])
        _coons(mesh, hp[3], lines[0], sides[3][::-1], lines[3])
    _relax_holed(mesh, [(X[i], Y[j], X[i + 1], Y[j + 1]) for (i, j), H in cells.items() if H is not None],
                 None, snap)
    verts = [fr.back(p) for p in mesh.v]
    faces = list(mesh.f)
    # Contrôle : tous les quads dans le même sens, arêtes partagées au plus par 2 faces.
    edges = {}
    for f in faces:
        for k in range(4):
            e = (min(f[k], f[(k + 1) % 4]), max(f[k], f[(k + 1) % 4]))
            edges[e] = edges.get(e, 0) + 1
    if any(c > 2 for c in edges.values()):
        return None
    res = FillResult(verts, faces, len(O), max(ring_rows) if ring_rows else 0, {})
    q = quality(res)
    if q["flipped"]:
        return None
    q.update({"blocks": [nx, ny], "cells": len(cells), "holes": len(holes), "regions": 1,
              "outer": outer.get("id"), "inner": [h.get("id") for h in holes_c],
              "respect_segments": respect_segments, "transitions": 0})
    res.info = q
    return res
