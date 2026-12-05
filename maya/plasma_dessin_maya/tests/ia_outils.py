"""Outils du Fill « drivé par l'IA » (Romain, 5 déc 2026 21 h 24 : « Essaie de
faire tous les mêmes motifs test mais drivés par toi »).

Ici l'IA (Claude) choisit pour chaque forme le DÉCOUPAGE en patchs : où couper,
combien de segments par côté, où mettre les transitions 3 -> 1. Le remplissage
de chaque patch est mécanique : grille de Coons (interpolation transfinie) ou
bande avec transitions. Les contours sont respectés comme le bouton Fill :
cercle = ses points exacts, tracé / rectangle / bevel = tous ses points gardés
(on peut en ajouter sur les segments), Classic = libre sur sa courbe.
"""
import math

from plasma_dessin.core import fill


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def seg(a, b, n):
    return [lerp(a, b, k / float(n)) for k in range(n + 1)]


def plen(path):
    return sum(dist(path[i], path[i + 1]) for i in range(len(path) - 1))


def centroid(loop):
    a = fill.signed_area(loop)
    if abs(a) < 1e-12:
        return (sum(p[0] for p in loop) / len(loop), sum(p[1] for p in loop) / len(loop))
    cx = cy = 0.0
    for i, p in enumerate(loop):
        q = loop[(i + 1) % len(loop)]
        w = p[0] * q[1] - q[0] * p[1]
        cx += (p[0] + q[0]) * w
        cy += (p[1] + q[1]) * w
    return (cx / (6 * a), cy / (6 * a))


def ang(c, p):
    return math.atan2(p[1] - c[1], p[0] - c[0]) % (2 * math.pi)


def refine(path, n, fixed=None):
    """Polyligne ouverte -> n segments. Les points `fixed` (indices, tous par
    défaut) sont gardés ; chaque morceau entre deux points gardés reçoit des
    segments, le plus long d'abord, puis est découpé régulièrement."""
    m = len(path) - 1
    fixed = sorted(set(range(m + 1) if fixed is None else fixed) | {0, m})
    pieces = [path[a:b + 1] for a, b in zip(fixed, fixed[1:])]
    if n < len(pieces):
        raise ValueError("refine: %d segments < %d morceaux" % (n, len(pieces)))
    lengths = [plen(p) for p in pieces]
    counts = [1] * len(pieces)
    while sum(counts) < n:
        k = max(range(len(pieces)), key=lambda q: (lengths[q] / counts[q], -q))
        counts[k] += 1
    out = [tuple(path[0])]
    for p, c in zip(pieces, counts):
        out.extend(fill._along(p, c)[1:])
    return out


# ------------------------------------------------------------ contour
class Outline:
    """Boucle fermée CCW. mode : exact (points imposés), keep (points gardés,
    ajouts permis), free (libre sur la courbe, coins vifs gardés)."""

    def __init__(self, pts, mode="keep"):
        pts = [tuple(p) for p in pts]
        if fill.signed_area(pts) < 0:
            pts = pts[::-1]
        self.pts = pts
        self.mode = mode
        hard = set(range(len(pts))) if mode != "free" else set(fill.find_corners(pts))
        self.hard = [i in hard for i in range(len(pts))]
        self.scale = max(plen(pts + pts[:1]), 1e-9)

    @classmethod
    def of(cls, comp, respect=True):
        t = comp.get("type")
        data = comp.get("data") or {}
        if t == "classic":
            return cls(comp["points"], "free")
        if t == "circle" and respect:
            return cls(comp["points"], "exact")
        if t in ("trace", "rect", "path") or data.get("bevel"):
            return cls(comp["points"], "keep")
        return cls(comp["points"], "exact" if respect else "free")

    def nearest_vertex(self, p):
        return min(range(len(self.pts)), key=lambda i: dist(self.pts[i], p))

    def project(self, p):
        """(indice de l'arête, point projeté) le plus proche de p."""
        best = None
        n = len(self.pts)
        for i in range(n):
            a, b = self.pts[i], self.pts[(i + 1) % n]
            d = (b[0] - a[0], b[1] - a[1])
            l2 = d[0] * d[0] + d[1] * d[1]
            t = 0.0 if l2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / l2))
            q = (a[0] + d[0] * t, a[1] + d[1] * t)
            dd = dist(p, q)
            if best is None or dd < best[0]:
                best = (dd, i, q)
        return best[1], best[2]

    def idx(self, p, snap=1e-7):
        """Indice du point p du contour ; le crée sur l'arête la plus proche au besoin."""
        i = self.nearest_vertex(p)
        if dist(self.pts[i], p) <= snap * self.scale:
            return i
        if self.mode == "exact":
            raise ValueError("point imposé absent d'un contour exact : %r" % (p,))
        e, q = self.project(p)
        if dist(self.pts[e], q) <= snap * self.scale:
            return e
        if dist(self.pts[(e + 1) % len(self.pts)], q) <= snap * self.scale:
            return (e + 1) % len(self.pts)
        self.pts.insert(e + 1, q)
        self.hard.insert(e + 1, True)
        return e + 1

    def mark(self, pts):
        for p in pts:
            self.idx(p)

    def ray(self, origin, angle):
        """Premier point du contour sur la demi-droite depuis origin."""
        d = (math.cos(angle), math.sin(angle))
        best = None
        n = len(self.pts)
        for i in range(n):
            a, b = self.pts[i], self.pts[(i + 1) % n]
            e = (b[0] - a[0], b[1] - a[1])
            den = d[0] * e[1] - d[1] * e[0]
            if abs(den) < 1e-15:
                continue
            w = (a[0] - origin[0], a[1] - origin[1])
            t = (w[0] * e[1] - w[1] * e[0]) / den
            s = (w[0] * d[1] - w[1] * d[0]) / den
            if t > 1e-9 and -1e-9 <= s <= 1 + 1e-9 and (best is None or t < best):
                best = t
        return (origin[0] + d[0] * best, origin[1] + d[1] * best)

    def by_angle(self, c, a):
        """Sommet dont la direction depuis c est la plus proche de l'angle a."""
        def gap(i):
            g = abs(ang(c, self.pts[i]) - a) % (2 * math.pi)
            return min(g, 2 * math.pi - g)
        return self.pts[min(range(len(self.pts)), key=gap)]

    def path(self, p, q):
        """Points du contour de p à q en tournant CCW (p == q : tour complet)."""
        self.idx(p)
        self.idx(q)
        i, j = self.nearest_vertex(p), self.nearest_vertex(q)
        n = len(self.pts)
        out, k = [i], i
        while True:
            k = (k + 1) % n
            out.append(k)
            if k == j:
                break
        return out

    def native(self, p, q):
        ids = self.path(p, q)
        if self.mode == "free":
            return max(1, sum(1 for k in ids[1:-1] if self.hard[k]) + 1)
        return len(ids) - 1

    def take(self, p, q, n=None):
        ids = self.path(p, q)
        pts = [self.pts[k] for k in ids]
        if self.mode == "exact":
            if n is not None and n != len(pts) - 1:
                raise ValueError("contour exact : %d segments imposés, %d demandés" % (len(pts) - 1, n))
            return pts
        if n is None:
            n = self.native(p, q)
        if self.mode == "keep":
            if n < len(pts) - 1:
                raise ValueError("contour gardé : %d segments au moins, %d demandés" % (len(pts) - 1, n))
            return refine(pts, n)
        fixed = [k for k, i in enumerate(ids) if self.hard[i]]
        return refine(pts, n, fixed)


# ------------------------------------------------------------ maillage
class Mesh:
    def __init__(self):
        self.v = []
        self.f = []
        self._grid = {}
        self.bad = 0

    def vid(self, p):
        kx, ky = int(round(p[0] * 1e4)), int(round(p[1] * 1e4))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in self._grid.get((kx + dx, ky + dy), ()):
                    if dist(self.v[i], p) < 2e-5:
                        return i
        i = len(self.v)
        self.v.append((float(p[0]), float(p[1])))
        self._grid.setdefault((kx, ky), []).append(i)
        return i

    def quad(self, a, b, c, d):
        ids = [self.vid(p) for p in (a, b, c, d)]
        if len(set(ids)) < 4:
            self.bad += 1
            return
        self.f.append(ids)


def coons(B, R, T, L):
    """Grille de Coons (paramètres en longueur d'arc). G[r][j], r = 0 sur B."""
    n, m = len(B) - 1, len(L) - 1

    def prm(path):
        acc = [0.0]
        for i in range(1, len(path)):
            acc.append(acc[-1] + dist(path[i - 1], path[i]))
        tot = acc[-1] or 1.0
        return [a / tot for a in acc]
    uB, uT, vL, vR = prm(B), prm(T), prm(L), prm(R)
    G = []
    for r in range(m + 1):
        row = []
        for j in range(n + 1):
            u, v = j / float(n), r / float(m)
            for _ in range(4):
                u = (1 - v) * uB[j] + v * uT[j]
                v = (1 - u) * vL[r] + u * vR[r]
            if r == 0:
                p = B[j]
            elif r == m:
                p = T[j]
            elif j == 0:
                p = L[r]
            elif j == n:
                p = R[r]
            else:
                p = tuple((1 - v) * B[j][k] + v * T[j][k] + (1 - u) * L[r][k] + u * R[r][k]
                          - ((1 - u) * (1 - v) * B[0][k] + u * (1 - v) * B[n][k]
                             + (1 - u) * v * T[0][k] + u * v * T[n][k]) for k in (0, 1))
            row.append(p)
        G.append(row)
    return G


def _close(a, b):
    return dist(a, b) < 1e-6


def patch(mesh, B, R, T, L, trans=None, trans_at=None):
    """Patch à 4 côtés. B : bas (gauche -> droite), T : haut (gauche -> droite),
    L / R : côtés (bas -> haut). |B| == |T| : grille de Coons ; sinon le côté
    fin reçoit (|fin| - |gros|) / 2 transitions 3 -> 1 dans la rangée qui le touche."""
    B, R, T, L = [list(map(tuple, x)) for x in (B, R, T, L)]
    assert _close(B[0], L[0]) and _close(B[-1], R[0]) and _close(T[0], L[-1]) and _close(T[-1], R[-1]), \
        "patch : coins qui ne se touchent pas"
    assert len(L) == len(R), "patch : côtés %d / %d" % (len(L) - 1, len(R) - 1)
    loop = B + R[1:] + T[::-1][1:] + L[::-1][1:-1]
    flip = False
    if fill.signed_area(loop) < 0:
        B, R, T, L = B[::-1], L, T[::-1], R
        flip = not flip
    if len(B) > len(T):
        B, R, T, L = T[::-1], L[::-1], B[::-1], R[::-1]
        flip = not flip
    nb, nt, rows = len(B) - 1, len(T) - 1, len(L) - 1
    if nb == nt:
        G = coons(B, R, T, L)
        for r in range(rows):
            for j in range(nb):
                mesh.quad(G[r][j], G[r][j + 1], G[r + 1][j + 1], G[r + 1][j])
        return
    d = nt - nb
    assert d % 2 == 0, "patch : %d contre %d segments (écart impair)" % (nb, nt)
    k = d // 2
    assert k <= nb, "patch : %d transitions pour %d segments" % (k, nb)
    if trans_at:
        # trans_at : pour chaque transition, les 2 points du côté fin qu'elle
        # relie au milieu (indépendant du sens du patch).
        starts = sorted(min(i for i, p in enumerate(T) if min(dist(p, q) for q in pair) < 1e-7) - 1
                        for pair in trans_at)
        trans = [(f - 2 * n + 0.5) / nb for n, f in enumerate(starts)]
        flip = False
    # trans : positions (0..1) des transitions le long du côté gros.
    fr = list(trans) if trans is not None else [(t + 0.5) / k for t in range(k)]
    if flip:
        fr = [1.0 - x for x in fr]
    J = set()
    for x in sorted(fr):
        j = min(nb - 1, max(0, int(x * nb)))
        while j in J and j < nb - 1:
            j += 1
        while j in J:
            j -= 1
        J.add(j)
    assert len(J) == k
    f = [0]
    for j in range(nb):
        f.append(f[-1] + (3 if j in J else 1))
    G = coons(B, R, [T[x] for x in f], L)
    for r in range(rows - 1):
        for j in range(nb):
            mesh.quad(G[r][j], G[r][j + 1], G[r + 1][j + 1], G[r + 1][j])
    r = rows - 1
    for j in range(nb):
        a, b, t0 = G[r][j], G[r][j + 1], T[f[j]]
        if j not in J:
            mesh.quad(a, b, T[f[j] + 1], t0)
            continue
        t1, t2, t3 = T[f[j] + 1], T[f[j] + 2], T[f[j] + 3]
        i0 = lerp(lerp(a, b, 1 / 3.0), t1, 0.5)
        i1 = lerp(lerp(a, b, 2 / 3.0), t2, 0.5)
        mesh.quad(a, i0, t1, t0)
        mesh.quad(i0, i1, t2, t1)
        mesh.quad(i1, b, t3, t2)
        mesh.quad(a, b, i1, i0)


def grid4(mesh, P00, P10, P11, P01, nx, ny):
    """Quadrilatère à côtés droits, nx x ny quads."""
    patch(mesh, seg(P00, P10, nx), seg(P10, P11, ny), seg(P01, P11, nx), seg(P00, P01, ny))


def match_counts(O, po, qo, I, pi, qi, h=None):
    """Nombre de segments des deux côtés d'un secteur (extérieur, intérieur)."""
    def want(L, p, q):
        nat = L.native(p, q)
        if L.mode == "exact":
            return nat
        if h:
            pts = [L.pts[k] for k in L.path(p, q)]
            nat = max(nat, int(round(plen(pts) / h)))
        return nat
    no, ni = want(O, po, qo), want(I, pi, qi)
    if O.mode == "exact" and I.mode == "exact":
        return no, ni
    if I.mode == "exact":
        if no <= ni:
            no = ni
        elif (no - ni) % 2:
            no += 1
        return no, ni
    if O.mode == "exact":
        if ni <= no:
            ni = no
        elif (ni - no) % 2:
            ni += 1
        return no, ni
    n = max(no, ni)
    return n, n


def ring(mesh, O, I, pairs, rings, counts=None, h=None, cuts=None, trans=None):
    """Anneau entre O (extérieur) et I (trou) découpé en secteurs.

    pairs : [(point de O, point de I)] dans l'ordre CCW, coupes droites (ou
    `cuts[k]` : polyligne de I vers O). counts[k] = (n_ext, n_int) ou None (auto).
    """
    for po, pi in pairs:
        O.idx(po)
        I.idx(pi)
    pairs = [(O.pts[O.nearest_vertex(po)], I.pts[I.nearest_vertex(pi)]) for po, pi in pairs]
    K = len(pairs)
    lines = []
    for k, (po, pi) in enumerate(pairs):
        if cuts and cuts[k] is not None:
            lines.append(refine([pi] + list(cuts[k]) + [po], rings, fixed=[0, len(cuts[k]) + 1]))
        else:
            lines.append(seg(pi, po, rings))
    out = []
    for k in range(K):
        po, pi = pairs[k]
        qo, qi = pairs[(k + 1) % K]
        if counts and counts[k] is not None:
            no, ni = counts[k]
        else:
            no, ni = match_counts(O, po, qo, I, pi, qi, h)
        Tt = O.take(po, qo, no)
        Bb = I.take(pi, qi, ni)
        patch(mesh, Bb, lines[(k + 1) % K], Tt, lines[k], trans=(trans or {}).get(k))
        out.append((no, ni))
    return out


def disk(mesh, O, cut_pts, frac=0.5, rings=2, counts=None, h=None, center=None):
    """Forme sans trou : cœur a x b au centre + anneau de 4 secteurs.
    cut_pts : 4 points de O (CCW) ; counts : (a, b) ou None (auto)."""
    for p in cut_pts:
        O.idx(p)
    cut_pts = [O.pts[O.nearest_vertex(p)] for p in cut_pts]
    nat = [O.native(cut_pts[k], cut_pts[(k + 1) % 4]) for k in range(4)]
    if h:
        lens = [plen([O.pts[i] for i in O.path(cut_pts[k], cut_pts[(k + 1) % 4])]) for k in range(4)]
        nat = [max(n, int(round(L / h))) for n, L in zip(nat, lens)]
    if counts is None:
        if O.mode == "exact":
            a, b = nat[0], nat[1]
            assert nat[0] == nat[2] and nat[1] == nat[3], "disk : côtés opposés %r" % nat
        else:
            a, b = max(nat[0], nat[2]), max(nat[1], nat[3])
    else:
        a, b = counts
    c = center or centroid(O.pts)
    core = [lerp(c, p, frac) for p in cut_pts]
    sides = [a, b, a, b]
    core_loop = []
    for k in range(4):
        core_loop.extend(seg(core[k], core[(k + 1) % 4], sides[k])[:-1])
    C = Outline(core_loop, "keep")
    ring(mesh, O, C, list(zip(cut_pts, core)), rings,
         counts=[(max(sides[k], nat[k]) + ((max(sides[k], nat[k]) - sides[k]) % 2), sides[k]) for k in range(4)])
    grid_pts(mesh, core, a, b)
    return a, b


def grid_pts(mesh, core, a, b):
    patch(mesh, seg(core[0], core[1], a), seg(core[1], core[2], b),
          seg(core[3], core[2], a), seg(core[0], core[3], b))


def round_corner(mesh, Q, arc, q):
    """Coin arrondi convexe (arc de 2k segments) relié au point Q intérieur :
    3 patchs (k x k, q x k, k x q), un sommet à 3 arêtes au milieu de l'arc.
    Coupes Q -> arc[0] et Q -> arc[-1] de k + q segments."""
    n = len(arc) - 1
    assert n % 2 == 0, "round_corner : arc de %d segments (pair voulu)" % n
    k = n // 2
    a0, ak, a2k = arc[0], arc[k], arc[-1]
    t = k / float(k + q)
    m1, m2, c = lerp(Q, a0, t), lerp(Q, a2k, t), lerp(Q, ak, t)
    patch(mesh, seg(Q, m1, k), seg(m1, c, k), seg(m2, c, k), seg(Q, m2, k))
    patch(mesh, seg(m1, a0, q), arc[:k + 1], seg(c, ak, q), seg(m1, c, k))
    patch(mesh, seg(m2, a2k, q), arc[k:][::-1], seg(c, ak, q), seg(m2, c, k))
    return seg(Q, a0, k + q), seg(Q, a2k, k + q)


def mid_insert(pts):
    """Arc de nombre impair de segments : ajoute le milieu de la corde du milieu."""
    n = len(pts) - 1
    if n % 2 == 0:
        return list(pts)
    k = n // 2
    return list(pts[:k + 1]) + [lerp(pts[k], pts[k + 1], 0.5)] + list(pts[k + 1:])


# ------------------------------------------------------------ finition / mesures
def relax_best(mesh, choices=(0, 4, 12, 30, 80), fixed=(), gain=2.0):
    """Lissage laplacien des sommets intérieurs (sauf `fixed`) ; garde le meilleur
    résultat, un lissage plus long ne passant que s'il gagne `gain` degrés."""
    base = list(mesh.v)
    nb = [set() for _ in mesh.v]
    edges = {}
    for f in mesh.f:
        for a, b in zip(f, f[1:] + f[:1]):
            nb[a].add(b)
            nb[b].add(a)
            e = (min(a, b), max(a, b))
            edges[e] = edges.get(e, 0) + 1
    border = set(fixed)
    for (a, b), c in edges.items():
        if c == 1:
            border.update((a, b))
    best = None
    for iters in choices:
        v = list(base)
        for _ in range(iters):
            w = list(v)
            for i in range(len(v)):
                if i in border or not nb[i]:
                    continue
                sx = sum(v[j][0] for j in nb[i]) / len(nb[i])
                sy = sum(v[j][1] for j in nb[i]) / len(nb[i])
                w[i] = lerp(v[i], (sx, sy), 0.6)
            v = w
        mesh.v = v
        st = stats(mesh.v, mesh.f)
        key = (st["nonconvex"], -st["min_angle"])
        if best is None or key[0] < best[0][0] or (key[0] == best[0][0] and key[1] < best[0][1] - gain):
            best = (key, v, iters)
    mesh.v = best[1]
    return best[2]


def stats(verts, faces):
    mn, mx, nonconvex = 180.0, 0.0, 0
    val = [0] * len(verts)
    edges = {}
    for f in faces:
        for a, b in zip(f, f[1:] + f[:1]):
            e = (min(a, b), max(a, b))
            edges[e] = edges.get(e, 0) + 1
        bad = False
        area = fill.signed_area([verts[i] for i in f])
        s = 1.0 if area >= 0 else -1.0
        for k in range(len(f)):
            p, nx, pv = verts[f[k]], verts[f[(k + 1) % len(f)]], verts[f[k - 1]]
            e1 = (nx[0] - p[0], nx[1] - p[1])
            e2 = (pv[0] - p[0], pv[1] - p[1])
            cr = s * (e1[0] * e2[1] - e1[1] * e2[0])
            dt = e1[0] * e2[0] + e1[1] * e2[1]
            a = math.degrees(math.atan2(cr, dt))
            if a <= 0:
                bad = True
                a += 360.0
            mn, mx = min(mn, a), max(mx, a)
        nonconvex += bad
    border = set()
    for (a, b), c in edges.items():
        val[a] += 1
        val[b] += 1
        if c == 1:
            border.update((a, b))
    irregular = sum(1 for i in range(len(verts)) if i not in border and val[i] and val[i] != 4)
    over = sum(1 for c in edges.values() if c > 2)
    return {"quads": sum(1 for f in faces if len(f) == 4), "other": sum(1 for f in faces if len(f) != 4),
            "min_angle": mn, "max_angle": mx, "nonconvex": nonconvex, "irregular": irregular,
            "over": over, "border": border}


def on_outlines(mesh, comps, tol=1e-6):
    """Sommets posés sur un contour (bord ou boucle intérieure) : jamais lissés."""
    out = set()
    for c in comps:
        pts = [tuple(p) for p in c["points"]]
        n = len(pts)
        for i, v in enumerate(mesh.v):
            if any(fill._seg_dist(v, pts[k], pts[(k + 1) % n]) < tol for k in range(n)):
                out.add(i)
    return out


def check_border(mesh, comps):
    """Le bord du maillage suit les contours : tous les points gardés y sont,
    aucun point de bord hors d'un contour."""
    st = stats(mesh.v, mesh.f)
    miss, off = 0, 0
    polys = []
    for c in comps:
        pts = [tuple(p) for p in c["points"]]
        polys.append(pts)
        if c.get("type") == "classic":
            continue
        for p in pts:
            if min(dist(p, v) for v in mesh.v) > 1e-4:
                miss += 1

    def on_poly(p):
        for pts in polys:
            n = len(pts)
            for i in range(n):
                if fill._seg_dist(p, pts[i], pts[(i + 1) % n]) < 1e-4:
                    return True
        return False
    for i in st["border"]:
        if not on_poly(mesh.v[i]):
            off += 1
    return miss, off
