# Essai jetable : topologies tout-quads dessinees a la main (par l'IA) pour 7 contours.
# Pur Python, plan (x, z). Chaque cas rend (sommets [(x, z)], quads [(a, b, c, d)]).
import math


class Mesh:
    def __init__(self):
        self.v = []
        self.key = {}
        self.q = []
        self.fixed = set()

    def vid(self, p, fixed=False):
        k = (round(p[0], 5), round(p[1], 5))
        i = self.key.get(k)
        if i is None:
            i = len(self.v)
            self.v.append((float(p[0]), float(p[1])))
            self.key[k] = i
        if fixed:
            self.fixed.add(i)
        return i

    def quad(self, a, b, c, d):
        ids = [self.vid(p) for p in (a, b, c, d)]
        if len(set(ids)) == 4:
            self.q.append(ids)

    def grid(self, g):
        for i in range(len(g) - 1):
            for j in range(len(g[0]) - 1):
                self.quad(g[i][j], g[i + 1][j], g[i + 1][j + 1], g[i][j + 1])

    def boundary_ids(self):
        cnt = {}
        for q in self.q:
            for k in range(4):
                e = tuple(sorted((q[k], q[(k + 1) % 4])))
                cnt[e] = cnt.get(e, 0) + 1
        out = set()
        for e, n in cnt.items():
            if n == 1:
                out.update(e)
        return out

    def smooth(self, iters=30, w=0.5):
        fixed = self.boundary_ids() | self.fixed
        nb = {}
        for q in self.q:
            for k in range(4):
                a, b = q[k], q[(k + 1) % 4]
                nb.setdefault(a, set()).add(b)
                nb.setdefault(b, set()).add(a)
        for _ in range(iters):
            new = list(self.v)
            for i, ns in nb.items():
                if i in fixed:
                    continue
                x = sum(self.v[n][0] for n in ns) / len(ns)
                z = sum(self.v[n][1] for n in ns) / len(ns)
                new[i] = (self.v[i][0] + w * (x - self.v[i][0]), self.v[i][1] + w * (z - self.v[i][1]))
            self.v = new

    def orient(self):
        for q in self.q:
            a = 0.0
            for k in range(4):
                x0, z0 = self.v[q[k]]
                x1, z1 = self.v[q[(k + 1) % 4]]
                a += x0 * z1 - x1 * z0
            if a > 0:            # sens tel que la normale monte (+Y) dans Maya
                q.reverse()

    def stats(self):
        mn, mx, bad = 180.0, 0.0, 0
        area = 0.0
        for q in self.q:
            p = [self.v[i] for i in q]
            sgn = []
            a2 = 0.0
            for k in range(4):
                a, b, c = p[k - 1], p[k], p[(k + 1) % 4]
                u = (a[0] - b[0], a[1] - b[1]); w = (c[0] - b[0], c[1] - b[1])
                lu = math.hypot(*u); lw = math.hypot(*w)
                if lu < 1e-9 or lw < 1e-9:
                    bad += 1
                    continue
                ang = math.degrees(math.acos(max(-1, min(1, (u[0] * w[0] + u[1] * w[1]) / (lu * lw)))))
                cr = u[0] * w[1] - u[1] * w[0]
                sgn.append(cr > 0)
                mn = min(mn, ang); mx = max(mx, ang)
                a2 += p[k][0] * p[(k + 1) % 4][1] - p[(k + 1) % 4][0] * p[k][1]
            if len(set(sgn)) > 1:
                bad += 1
            area += abs(a2) / 2
        val = {}
        for q in self.q:
            for i in q:
                val[i] = val.get(i, 0) + 1
        b = self.boundary_ids()
        poles = {}
        for i, n in val.items():
            if i not in b and n != 4:
                poles[n] = poles.get(n, 0) + 1
        return {"quads": len(self.q), "sommets": len(self.v), "angle_min": round(mn, 1), "angle_max": round(mx, 1),
                "quads_non_convexes": bad, "aire": round(area, 3), "poles": poles}

    def result(self):
        self.orient()
        return self.v, self.q, self.stats()


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def polyline_len(p):
    return sum(math.hypot(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1]) for i in range(len(p) - 1))


def resample(p, n):
    """n segments de meme longueur le long de la polyligne p (extremites gardees)."""
    L = polyline_len(p)
    out = [p[0]]
    acc = 0.0
    i = 0
    for k in range(1, n):
        target = L * k / n
        while True:
            seg = math.hypot(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1])
            if acc + seg >= target - 1e-12 or i >= len(p) - 2:
                break
            acc += seg
            i += 1
        t = 0.0 if seg < 1e-12 else (target - acc) / seg
        out.append(lerp(p[i], p[i + 1], min(1.0, max(0.0, t))))
    out.append(p[-1])
    return out


def params(p):
    L = polyline_len(p)
    out = [0.0]
    for i in range(len(p) - 1):
        out.append(out[-1] + math.hypot(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1]) / L)
    out[-1] = 1.0
    return out


def at(p, t):
    """Point a la fraction de longueur t d'une polyligne."""
    ps = params(p)
    for i in range(len(p) - 1):
        if t <= ps[i + 1] + 1e-12:
            d = ps[i + 1] - ps[i]
            return lerp(p[i], p[i + 1], 0.0 if d < 1e-12 else (t - ps[i]) / d)
    return p[-1]


def coons(bottom, right, top, left):
    """bottom A->B (n+1), right B->C (m+1), top D->C (n+1), left A->D (m+1). g[i][j], i sur n, j sur m."""
    n, m = len(bottom) - 1, len(left) - 1
    A, B, C, D = bottom[0], bottom[-1], top[-1], top[0]
    su = [(a + b) / 2 for a, b in zip(params(bottom), params(top))]
    sv = [(a + b) / 2 for a, b in zip(params(left), params(right))]
    g = []
    for i in range(n + 1):
        col = []
        u = su[i]
        for j in range(m + 1):
            v = sv[j]
            x = ((1 - v) * bottom[i][0] + v * top[i][0] + (1 - u) * left[j][0] + u * right[j][0]
                 - ((1 - u) * (1 - v) * A[0] + u * (1 - v) * B[0] + u * v * C[0] + (1 - u) * v * D[0]))
            z = ((1 - v) * bottom[i][1] + v * top[i][1] + (1 - u) * left[j][1] + u * right[j][1]
                 - ((1 - u) * (1 - v) * A[1] + u * (1 - v) * B[1] + u * v * C[1] + (1 - u) * v * D[1]))
            col.append((x, z))
        g.append(col)
    for i in range(n + 1):
        g[i][0] = bottom[i]; g[i][m] = top[i]
    for j in range(m + 1):
        g[0][j] = left[j]; g[n][j] = right[j]
    return g


def line(a, b, n):
    return [lerp(a, b, k / n) for k in range(n + 1)]


def line_like(a, b, ref):
    """Segment a->b decoupe aux memes fractions de longueur que la polyligne ref."""
    return [lerp(a, b, t) for t in params(ref)]


# ---------------------------------------------------------------- 1. rectangle, un coin arrondi
def rect_bevel(x0=-14.0, z0=-10.0, x1=14.0, z1=10.0, r=8.45, arc_segments=6, arc=None, pts=None):
    """Grille reguliere : le coin de la grille tombe au milieu de l'arc, 3 segments d'arc par cote."""
    if pts:
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        z0, z1 = min(p[1] for p in pts), max(p[1] for p in pts)
        cs = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
        a = sorted((p for p in pts if min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in cs) > 1e-3), key=lambda p: (p[0], -p[1]))
        if len(a) >= 3:
            arc = a
    if arc is None:
        c = (x0 + r, z0 + r)
        arc = [(c[0] + r * math.cos(math.radians(180 + 90 * k / arc_segments)),
                c[1] + r * math.sin(math.radians(180 + 90 * k / arc_segments))) for k in range(arc_segments + 1)]
    h = len(arc) // 2
    A = arc[h]
    # cote "haut" (z = z0) : A, fin de l'arc, puis droit jusqu'a (x1, z0)
    n_straight = max(1, int(round((x1 - arc[-1][0]) / 3.9)))
    bottom = arc[h:] + line(arc[-1], (x1, z0), n_straight)[1:]
    m_straight = max(1, int(round((z1 - arc[0][1]) / 3.9)))
    left = list(reversed(arc[:h + 1])) + line(arc[0], (x0, z1), m_straight)[1:]
    right = line_like((x1, z0), (x1, z1), left)
    top = line_like((x0, z1), (x1, z1), bottom)
    m = Mesh()
    m.grid(coons(bottom, right, top, left))
    m.smooth(12, 0.4)
    return m.result()


# ---------------------------------------------------------------- 2 / 7. etoile a 5 branches
def star_points(cx=0.0, cz=0.0, r_out=14.0, r_in=6.0):
    pts = []
    for i in range(10):
        a = math.pi / 2 + i * math.pi / 5
        r = r_out if i % 2 == 0 else r_in
        pts.append((cx + r * math.cos(a), cz - r * math.sin(a)))
    return pts


def _star_shell(m, pts, c):
    """Pointes : un quad par pointe (la pointe est un vrai coin). Rend la boucle de 20 sommets sous les pointes."""
    loop = []
    for b in range(5):
        tip = pts[2 * b]
        i0 = pts[(2 * b - 1) % 10]
        i1 = pts[(2 * b + 1) % 10]
        ma = lerp(i0, tip, 0.5)
        mb = lerp(tip, i1, 0.5)
        p = lerp(c, tip, 0.60)
        m.quad(ma, tip, mb, p)
        loop += [i0, ma, p, mb]
    return loop          # I_b, Ma_b, P_b, Mb_b pour b = 0..4 ; I_b = creux AVANT la pointe b


def _ring(m, outer, inner):
    n = len(outer)
    for k in range(n):
        m.quad(outer[k], outer[(k + 1) % n], inner[(k + 1) % n], inner[k])


def _scaled(loop, c, f):
    return [lerp(c, p, f) for p in loop]


def _round_loop(loop, c, radius, blend):
    """Boucle intermediaire : melange entre la boucle mise a l'echelle et un cercle (meme directions)."""
    out = []
    for p in loop:
        d = (p[0] - c[0], p[1] - c[1])
        L = math.hypot(*d) or 1.0
        circ = (c[0] + d[0] / L * radius, c[1] + d[1] / L * radius)
        out.append(lerp(p, circ, blend))
    return out


def _tips_first(pts):
    c = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    d = [math.hypot(p[0] - c[0], p[1] - c[1]) for p in pts]
    if sum(d[1::2]) > sum(d[0::2]):
        pts = pts[1:] + pts[:1]
    return list(pts), c


def star(cx=0.0, cz=0.0, rings=1, pts=None):
    c = (cx, cz)
    pts = pts or star_points(cx, cz)
    pts, c = _tips_first(pts)
    core_r = 0.30 * sum(math.hypot(p[0] - c[0], p[1] - c[1]) for p in pts[0::2]) / 5
    m = Mesh()
    loop = _star_shell(m, pts, c)
    prev = loop
    for k in range(rings):
        f = (k + 1) / rings
        nxt = _round_loop(loop, c, core_r, 0.35 + 0.65 * f)
        _ring(m, prev, nxt)
        prev = nxt
    # centre : 5 pieces 2x2 ; coutures vers les creux (indices 4b), coin exterieur sous la pointe (4b+2)
    for b in range(5):
        s0 = prev[4 * b]; a = prev[4 * b + 1]; corner = prev[4 * b + 2]; d = prev[4 * b + 3]; s1 = prev[(4 * b + 4) % 20]
        q0 = lerp(c, s0, 0.5); q1 = lerp(c, s1, 0.5)
        mid = lerp(c, corner, 0.55)
        m.quad(c, q0, mid, q1)
        m.quad(q0, s0, a, mid)
        m.quad(mid, a, corner, d)
        m.quad(q1, mid, d, s1)
    m.smooth(15, 0.4)
    return m.result()


# ---------------------------------------------------------------- 5. etoile avec un trou rond
def star_hole(cx=0.0, cz=0.0, hole_r=3.0, rings=2, pts=None):
    c = (cx, cz)
    pts = pts or star_points(cx, cz)
    pts, _c = _tips_first(pts)
    m = Mesh()
    loop = _star_shell(m, pts, c)
    # cercle a 20 segments, un sommet en face de chaque sommet de la boucle
    circ = []
    for p in loop:
        d = (p[0] - cx, p[1] - cz)
        L = math.hypot(*d)
        circ.append((cx + d[0] / L * hole_r, cz + d[1] / L * hole_r))
    # directions regulieres sur le cercle (20 secteurs egaux), en gardant l'ordre de la boucle
    a0 = math.atan2(loop[0][1] - cz, loop[0][0] - cx)
    sgn = 1.0 if ((loop[1][0] - cx) * (loop[0][1] - cz) - (loop[1][1] - cz) * (loop[0][0] - cx)) < 0 else -1.0
    circ = [(cx + hole_r * math.cos(a0 + sgn * 2 * math.pi * k / 20), cz + hole_r * math.sin(a0 + sgn * 2 * math.pi * k / 20))
            for k in range(20)]
    for i in (m.vid(p, True) for p in circ):
        pass
    prev = loop
    for k in range(1, rings):
        nxt = [lerp(a, b, k / rings) for a, b in zip(_round_loop(loop, c, 5.0, 0.5), circ)] if rings > 2 else \
            _round_loop(loop, c, 4.6, 0.75)
        _ring(m, prev, nxt)
        prev = nxt
    _ring(m, prev, circ)
    m.smooth(15, 0.4)
    return m.result()


# ---------------------------------------------------------------- 4. forme en L
def ell(x0=340.0, z0=-14.0, cell=4.0, nx_corner=3, nx_arm=4, nz_corner=3, nz_arm=4):
    m = Mesh()
    for i in range(nx_corner + nx_arm):
        for j in range(nz_corner + nz_arm):
            if i < nx_corner or j < nz_corner:
                x, z = x0 + i * cell, z0 + j * cell
                m.quad((x, z), (x + cell, z), (x + cell, z + cell), (x, z + cell))
    return m.result()


# ---------------------------------------------------------------- 6. rectangle, deux trous ronds
def rect_two_holes(x0=516.0, z0=-10.0, x1=556.0, z1=10.0, hole_r=5.0, n=6, segments=16, outline=None, circles=None):
    """Deux cellules cote a cote, chacune : 4 quads de coin, une bande, un anneau jusqu'au cercle (16 segments)."""
    if outline:
        x0, x1 = min(p[0] for p in outline), max(p[0] for p in outline)
        z0, z1 = min(p[1] for p in outline), max(p[1] for p in outline)
    mid = (x0 + x1) / 2
    if circles:
        circles = sorted(circles, key=lambda cp: sum(p[0] for p in cp))
    m = Mesh()
    for s in range(2):
        xa, xb = (x0, mid) if s == 0 else (mid, x1)
        if circles:
            cp = circles[s]
            c = (sum(p[0] for p in cp) / len(cp), sum(p[1] for p in cp) / len(cp))
            r = sum(math.hypot(p[0] - c[0], p[1] - c[1]) for p in cp) / len(cp)
        else:
            c = ((xa + xb) / 2, (z0 + z1) / 2); r = hole_r
            cp = [(c[0] + r * math.cos(2 * math.pi * i / segments), c[1] + r * math.sin(2 * math.pi * i / segments)) for i in range(segments)]
        assert 4 * (n - 2) == len(cp)
        corners = [(xa, z0), (xb, z0), (xb, z1), (xa, z1)]
        sides = [line(corners[e], corners[(e + 1) % 4], n) for e in range(4)]
        half = min(c[0] - xa, xb - c[0], c[1] - z0, z1 - c[1])
        ring_r = r + (half - r) * 0.52

        def inner_of(p):
            d = (p[0] - c[0], p[1] - c[1]); L = math.hypot(*d)
            return lerp(lerp(c, p, 0.74), (c[0] + d[0] / L * ring_r, c[1] + d[1] / L * ring_r), 0.55)

        def inner_pt(e, t):
            e %= 4
            if t == n - 1:
                return lerp(inner_of(sides[e][n - 1]), inner_of(sides[(e + 1) % 4][1]), 0.5)
            if t == 1:
                return inner_pt(e - 1, n - 1)
            return inner_of(sides[e][t])
        loop = []
        for e in range(4):
            pts = sides[e]
            m.quad(pts[0], pts[1], inner_pt(e, 1), sides[(e - 1) % 4][n - 1])
            for t in range(1, n - 1):
                m.quad(pts[t], pts[t + 1], inner_pt(e, t + 1), inner_pt(e, t))
                loop.append(inner_pt(e, t))
        # sommets du cercle dessine, ranges en face de la boucle
        ang = lambda p: math.atan2(p[1] - c[1], p[0] - c[0])
        k = len(cp)
        def dist(a, b):
            d = abs(a - b) % (2 * math.pi)
            return min(d, 2 * math.pi - d)
        best = None
        for i0 in range(k):
            for sg in (1, -1):
                cost = sum(dist(ang(cp[(i0 + sg * j) % k]), ang(loop[j])) for j in range(k))
                if best is None or cost < best[0]:
                    best = (cost, i0, sg)
        circ = [cp[(best[1] + best[2] * j) % k] for j in range(k)]
        for p in circ:
            m.vid(p, True)
        _ring(m, loop, circ)
    m.smooth(20, 0.4)
    return m.result()


# ---------------------------------------------------------------- 3. grand contour tordu
def catmull_closed(ctrl, per_span=24):
    n = len(ctrl)
    out = []
    for i in range(n):
        p0, p1, p2, p3 = ctrl[(i - 1) % n], ctrl[i], ctrl[(i + 1) % n], ctrl[(i + 2) % n]
        for k in range(per_span):
            u = k / per_span
            out.append(tuple(0.5 * (2 * p1[d] + (-p0[d] + p2[d]) * u + (2 * p0[d] - 5 * p1[d] + 4 * p2[d] - p3[d]) * u * u
                                    + (-p0[d] + 3 * p1[d] - 3 * p2[d] + p3[d]) * u ** 3) for d in range(2)))
    return out


def blob(dense, na=14, nb=10):
    """Grille na x nb : 4 coins choisis sur le contour (diagonales), bords re-echantillonnes, puis lissage."""
    n = len(dense)
    keys = [lambda p: p[0] + p[1], lambda p: -(p[0] - p[1]), lambda p: -(p[0] + p[1]), lambda p: p[0] - p[1]]
    idx = [min(range(n), key=lambda i, f=f: f(dense[i])) for f in keys]   # (x+z) min, (x-z) max, (x+z) max, (x-z) min
    # ordonner les coins le long du contour
    order = sorted(idx)
    arcs = []
    for k in range(4):
        a, b = order[k], order[(k + 1) % 4]
        seg = dense[a:b + 1] if b > a else dense[a:] + dense[:b + 1]
        arcs.append(seg)
    L = [polyline_len(s) for s in arcs]
    if L[0] + L[2] >= L[1] + L[3]:
        counts = [na, nb, na, nb]
    else:
        counts = [nb, na, nb, na]
    sides = [resample(s, c) for s, c in zip(arcs, counts)]
    bottom, right, top, left = sides[0], sides[1], list(reversed(sides[2])), list(reversed(sides[3]))
    m = Mesh()
    m.grid(coons(bottom, right, top, left))
    m.smooth(60, 0.5)
    return m.result()


BLOB_CTRL = [(x + 30.0, z) for x, z in
             [(170, -20), (185, -26), (200, -16), (214, -24), (232, -18), (228, -2), (240, 10),
              (226, 22), (210, 14), (198, 26), (184, 18), (176, 28), (164, 14), (174, 0)]]


def all_cases():
    return {
        "1_rect_bevel": rect_bevel(),
        "2_etoile": star(100.0, 0.0, rings=1),
        "3_grand_tordu": blob(catmull_closed(BLOB_CTRL)),
        "4_L_concave": ell(),
        "5_etoile_trou": star_hole(440.0, 0.0),
        "6_rect_2_trous": rect_two_holes(),
        "7_etoile_2_anneaux": star(640.0, 0.0, rings=2),
    }


def blob_search(dense, na=14, nb=10, smooth_iters=60):
    """Comme blob, mais les 4 coins sont cherches : on essaie chaque decalage le long du contour
    (points a longueur egale) et on garde la grille dont le pire angle est le meilleur."""
    n = 2 * (na + nb)
    ring = resample(list(dense) + [dense[0]], n)[:-1]
    best = None
    for o in range(n):
        r = ring[o:] + ring[:o]
        bottom = r[0:na + 1]
        right = r[na:na + nb + 1]
        top = list(reversed(r[na + nb:2 * na + nb + 1]))
        left = list(reversed(r[2 * na + nb:] + r[:1]))
        m = Mesh()
        m.grid(coons(bottom, right, top, left))
        m.smooth(smooth_iters, 0.5)
        v, q, st = m.result()
        score = (st["quads_non_convexes"], -min(st["angle_min"], 180 - st["angle_max"]))
        if best is None or score < best[0]:
            best = (score, (v, q, st), o)
    return best[1]
