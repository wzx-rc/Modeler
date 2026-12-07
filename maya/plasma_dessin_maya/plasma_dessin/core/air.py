"""Fill entre des traits posés sur plusieurs plans, sans scan (v0.23.0).

Romain, 6 déc 2026 : « Il faut maintenant travailler sur du non planar », puis
sur la carte « Traits dans l'air, sans scan » : des traits sur plusieurs plans
(un profil de face, un profil de côté, un contour au sol...) ; le Fill tend une
surface 3D entre eux.

Méthode, sans Maya :
1. un plan de base est choisi : celui où les traits projetés entourent la plus
   grande aire (plan moyen des points, ou un des plans où ils ont été dessinés) ;
2. les traits y sont projetés et remplis comme d'habitude (Fill 2D : formes
   fermées, traits ouverts fermés par le calcul, blocs, anneaux...) ;
3. chaque sommet reçoit une hauteur au-dessus du plan de base : une surface
   lisse (plaque mince, « thin plate spline ») qui passe par tous les traits,
   ceux du bord comme ceux qui traversent l'intérieur (les profils) ; les
   sommets du bord prennent la hauteur exacte de leur trait.

Limite : la surface est une hauteur au-dessus du plan de base ; une paroi qui
se replie sur elle-même (plus de 90 degrés) n'est pas faite.
"""
import math

from .fill import FillError, is_guide, signed_area
from .surface import _smallest_axis

KEEP_DATA = ("segments", "role", "context")


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    n = math.sqrt(_dot(v, v))
    return (v[0] / n, v[1] / n, v[2] / n) if n > 1e-30 else (0.0, 1.0, 0.0)


def _upward(w):
    """The normal with its largest component positive (+Y for the ground)."""
    k = max(range(3), key=lambda i: abs(w[i]))
    return w if w[k] >= 0 else (-w[0], -w[1], -w[2])


class Base:
    """Plane of the fill: origin, (e1, e2) in the plane, w its normal.
    e1 x e2 = -w, as (x, z) on the ground: the 2D fill's faces then point to +w."""

    def __init__(self, origin, w):
        self.o = tuple(origin)
        self.w = _unit(_upward(w))
        a = (1.0, 0.0, 0.0) if abs(self.w[0]) < 0.9 else (0.0, 0.0, 1.0)
        if abs(self.w[1]) > 0.9:
            a = (1.0, 0.0, 0.0)      # ground: u = x, v = z, as the 2D drawings
        k = _dot(a, self.w)
        self.e1 = _unit((a[0] - self.w[0] * k, a[1] - self.w[1] * k, a[2] - self.w[2] * k))
        self.e2 = _cross(self.e1, self.w)

    def to2d(self, p):
        d = _sub(p, self.o)
        return (_dot(d, self.e1), _dot(d, self.e2))

    def height(self, p):
        return _dot(_sub(p, self.o), self.w)

    def to3d(self, u, v, h):
        return tuple(self.o[i] + self.e1[i] * u + self.e2[i] * v + self.w[i] * h for i in range(3))


def _size(points):
    lo = [min(p[i] for p in points) for i in range(3)]
    hi = [max(p[i] for p in points) for i in range(3)]
    return max(math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))), 1e-9)


def is_flat(comps3, eps=1e-4):
    """True when every point of the lines lies on one plane (within eps x size)."""
    pts = [tuple(p) for c in comps3 for p in c["points3"]]
    if len(pts) < 4:
        return True
    c, w = _smallest_axis(pts)
    size = _size(pts)
    return max(abs(_dot(_sub(p, c), w)) for p in pts) <= eps * size


def _project(comps3, base):
    out = []
    for c in comps3:
        data = {k: v for k, v in (c.get("data") or {}).items() if k in KEEP_DATA}
        if (c.get("data") or {}).get("bevel"):
            data["bevel"] = True
        if c.get("role"):
            data["role"] = c["role"]
        out.append({"id": c.get("id"), "type": c.get("type") or "trace", "closed": bool(c.get("closed")),
                    "points": [base.to2d(p) for p in c["points3"]], "data": data,
                    **({"role": c["role"]} if c.get("role") else {})})
    return out


def _hull(points):
    """Convex hull (counter-clockwise), monotone chain."""
    pts = sorted(set((round(p[0], 12), round(p[1], 12)) for p in points))
    if len(pts) < 3:
        return pts

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and turn(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and turn(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def domain(comps2):
    """(lines of the 2D fill, area they enclose). The lines enclose an area
    (closed outline, open lines closed by the fill): as they are. Open lines
    that only cross each other (a front profile over a side profile): the
    outline around them (convex hull), the lines then only give heights."""
    from .fermeture import close_open
    try:
        out, _info = close_open(comps2)
    except Exception:  # noqa: BLE001 - degenerate projection
        out = []
    area = 0.0
    for c in out:
        if c.get("closed") and not is_guide(c) and len(c["points"]) >= 3:
            area = max(area, abs(signed_area(c["points"])))
    if any(c.get("closed") and not is_guide(c) for c in comps2):
        return comps2, area
    hull = _hull([p for c in comps2 if not is_guide(c) for p in c["points"]])
    hull_area = abs(signed_area(hull)) if len(hull) >= 3 else 0.0
    if hull_area > 0 and area < 0.6 * hull_area:
        # The outline gets points as close as the lines' own (its sides are new).
        steps = [math.hypot(b[0] - a[0], b[1] - a[1]) for c in comps2 if not is_guide(c)
                 for a, b in zip(c["points"], c["points"][1:])]
        step = sorted(steps)[len(steps) // 2] if steps else 0.0
        ring_pts = []
        for i, a in enumerate(hull):
            b = hull[(i + 1) % len(hull)]
            n = max(1, int(round(math.hypot(b[0] - a[0], b[1] - a[1]) / step))) if step > 1e-12 else 1
            ring_pts += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n)]
        ring = {"id": "outline", "type": "trace", "closed": True, "points": ring_pts, "data": {"fictive": True}}
        return [c for c in comps2 if is_guide(c)] + [ring], hull_area
    return comps2, area


def choose_base(comps3, normals=()):
    """Base plane where the projected lines enclose the largest area: the mean
    plane of every point, or one of the planes the lines were drawn on."""
    pts = [tuple(p) for c in comps3 for p in c["points3"]]
    centre, w = _smallest_axis(pts)
    cands = [w] + [tuple(n) for n in normals]
    seen, best = [], None
    for n in cands:
        n = _unit(_upward(n))
        if any(abs(_dot(n, m)) > 0.999 for m in seen):
            continue
        seen.append(n)
        base = Base(centre, n)
        area = domain(_project(comps3, base))[1]
        if best is None or area > best[0] * (1 + 1e-6):
            best = (area, base)
    return best[1] if best else Base(centre, w)


# ------------------------------------------------------------ plaque mince
def _phi(r2):
    return 0.0 if r2 <= 1e-300 else 0.5 * r2 * math.log(r2)   # r^2 log r


def _solve(a, b):
    """Gaussian elimination with partial pivoting (small systems, no numpy)."""
    n = len(a)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for k in range(n):
        piv = max(range(k, n), key=lambda i: abs(m[i][k]))
        if abs(m[piv][k]) < 1e-300:
            raise ZeroDivisionError("singular")
        m[k], m[piv] = m[piv], m[k]
        inv = 1.0 / m[k][k]
        for i in range(k + 1, n):
            f = m[i][k] * inv
            if f:
                row_i, row_k = m[i], m[k]
                for j in range(k, n + 1):
                    row_i[j] -= f * row_k[j]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = m[i][n] - sum(m[i][j] * x[j] for j in range(i + 1, n))
        x[i] = s / m[i][i]
    return x


class ThinPlate:
    """Smooth height h(u, v) through samples (u, v, h): thin plate spline."""

    def __init__(self, samples, size, smooth=1e-7):
        self.s = samples
        n = len(samples)
        lam = smooth * size * size
        try:
            import numpy as np   # in Maya 2027; the pure Python path keeps fewer samples
            xy = np.array([(s[0], s[1]) for s in samples], dtype=float)
            d2 = ((xy[:, None, :] - xy[None, :, :]) ** 2).sum(-1)
            with np.errstate(divide="ignore", invalid="ignore"):
                k = np.where(d2 > 0, 0.5 * d2 * np.log(np.where(d2 > 0, d2, 1.0)), 0.0)
            k += lam * np.eye(n)
            p = np.hstack([np.ones((n, 1)), xy])
            a = np.zeros((n + 3, n + 3))
            a[:n, :n], a[:n, n:], a[n:, :n] = k, p, p.T
            rhs = np.zeros(n + 3)
            rhs[:n] = [s[2] for s in samples]
            x = np.linalg.lstsq(a, rhs, rcond=None)[0]
            self.coef = [float(v) for v in x]
        except ImportError:
            a = [[0.0] * (n + 3) for _ in range(n + 3)]
            for i, si in enumerate(samples):
                for j in range(i, n):
                    sj = samples[j]
                    v = _phi((si[0] - sj[0]) ** 2 + (si[1] - sj[1]) ** 2)
                    a[i][j] = a[j][i] = v
                a[i][i] += lam
                a[i][n], a[i][n + 1], a[i][n + 2] = 1.0, si[0], si[1]
                a[n][i], a[n + 1][i], a[n + 2][i] = 1.0, si[0], si[1]
            self.coef = _solve(a, [s[2] for s in samples] + [0.0, 0.0, 0.0])

    def __call__(self, u, v):
        n = len(self.s)
        c = self.coef
        h = c[n] + c[n + 1] * u + c[n + 2] * v
        for i, s in enumerate(self.s):
            h += c[i] * _phi((u - s[0]) ** 2 + (v - s[1]) ** 2)
        return h


def _samples(comps3, base, step, limit, extra=(), drop=None):
    """(u, v, h) along every line, every `step` at most, plus `extra` (u, v, h);
    same (u, v) merged. drop: {line index: [(u, v, radius)]}, places where that
    line gives way to another one (no sample of it there)."""
    raw = []
    for ci, c in enumerate(comps3):
        pts = [tuple(p) for p in c["points3"]]
        seq = pts + ([pts[0]] if c.get("closed") and len(pts) > 2 else [])
        line = []
        for a, b in zip(seq, seq[1:]):
            d = math.sqrt(_dot(_sub(b, a), _sub(b, a)))
            n = max(1, int(math.ceil(d / step)))
            for k in range(n):
                t = k / float(n)
                line.append(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))
        if not c.get("closed"):
            line.append(seq[-1])
        holes = (drop or {}).get(ci)
        for p in line:
            uv = base.to2d(p)
            if holes and any((uv[0] - u) ** 2 + (uv[1] - v) ** 2 < r * r for u, v, r in holes):
                continue
            raw.append(uv + (base.height(p),))
    cell = step * 0.5
    merged = {}
    pts = raw + [tuple(e) for e in extra]
    for u, v, hh in pts:
        key = (int(math.floor(u / cell)), int(math.floor(v / cell)))
        acc = merged.setdefault(key, [0.0, 0.0, 0.0, 0])
        acc[0] += u
        acc[1] += v
        acc[2] += hh
        acc[3] += 1
    out = [(a[0] / a[3], a[1] / a[3], a[2] / a[3]) for a in merged.values()]
    if len(out) > limit:
        stride = len(out) / float(limit)
        out = [out[int(i * stride)] for i in range(limit)]
    return out


def _exact_heights(verts2, comps3, base, tol, rank=None):
    """{vertex: height} for the vertices lying on a projected line (exact).
    rank: {line index: rank}, 0 = strongest; a vertex on two lines that do not
    agree takes the height of the stronger one."""
    segs = []
    for ci, c in enumerate(comps3):
        pts = [tuple(p) for p in c["points3"]]
        seq = pts + ([pts[0]] if c.get("closed") and len(pts) > 2 else [])
        r = (rank or {}).get(ci, ci)
        for a, b in zip(seq, seq[1:]):
            segs.append((r, base.to2d(a), base.to2d(b), base.height(a), base.height(b)))
    out = {}
    for i, p in enumerate(verts2):
        best = None
        for r, a, b, ha, hb in segs:
            ab = (b[0] - a[0], b[1] - a[1])
            l2 = ab[0] * ab[0] + ab[1] * ab[1]
            t = 0.0 if l2 < 1e-30 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
            q = (a[0] + ab[0] * t, a[1] + ab[1] * t)
            d = math.hypot(p[0] - q[0], p[1] - q[1])
            if d <= tol and (best is None or (r, d) < best[:2]):
                best = (r, d, ha + (hb - ha) * t)
        if best is not None:
            out[i] = best[2]
    return out


# ------------------------------------------------ lines that no longer agree
# v0.23.1 (essai du 6 déc dans un Maya de test) : un profil monté de 0.5 ne
# rejoint plus le contour ni l'autre profil qu'il croise. La plaque passait par
# les deux hauteurs à la fois et se creusait au croisement. Maintenant, là où
# deux traits ne s'accordent pas, le plus fort l'emporte et l'autre lui laisse
# la place autour du point de rencontre : le bord d'abord (contour, trous),
# puis le trait modifié en dernier.

def _line2(c, base):
    """Projected polyline [(u, v, h)] of a line (closed: back to its start)."""
    pts = [tuple(p) for p in c["points3"]]
    seq = pts + ([pts[0]] if c.get("closed") and len(pts) > 2 else [])
    return [base.to2d(p) + (base.height(p),) for p in seq]


def _seg_point(p, a, b):
    """(distance, t) from p to the segment ab, in (u, v)."""
    ab = (b[0] - a[0], b[1] - a[1])
    l2 = ab[0] * ab[0] + ab[1] * ab[1]
    t = 0.0 if l2 < 1e-30 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
    return math.hypot(p[0] - a[0] - ab[0] * t, p[1] - a[1] - ab[1] * t), t


def _box(line, pad):
    return (min(p[0] for p in line) - pad, min(p[1] for p in line) - pad,
            max(p[0] for p in line) + pad, max(p[1] for p in line) + pad)


def _meetings(la, lb, tol):
    """Points where two projected lines meet: crossings, and an end of one
    lying on the other. [(u, v, height on a, height on b)]."""
    out = []
    ba, bb = _box(la, tol), _box(lb, tol)
    if ba[0] > bb[2] or bb[0] > ba[2] or ba[1] > bb[3] or bb[1] > ba[3]:
        return out
    for a0, a1 in zip(la, la[1:]):
        for b0, b1 in zip(lb, lb[1:]):
            r = (a1[0] - a0[0], a1[1] - a0[1])
            q = (b1[0] - b0[0], b1[1] - b0[1])
            den = r[0] * q[1] - r[1] * q[0]
            if abs(den) < 1e-30:
                continue
            w = (b0[0] - a0[0], b0[1] - a0[1])
            t = (w[0] * q[1] - w[1] * q[0]) / den
            s = (w[0] * r[1] - w[1] * r[0]) / den
            if 0.0 <= t <= 1.0 and 0.0 <= s <= 1.0:
                out.append((a0[0] + r[0] * t, a0[1] + r[1] * t,
                            a0[2] + (a1[2] - a0[2]) * t, b0[2] + (b1[2] - b0[2]) * s))
    for end, other, mine_first in ((la[0], lb, True), (la[-1], lb, True), (lb[0], la, False), (lb[-1], la, False)):
        best = None
        for o0, o1 in zip(other, other[1:]):
            d, t = _seg_point(end, o0, o1)
            if d <= tol and (best is None or d < best[0]):
                best = (d, o0[2] + (o1[2] - o0[2]) * t)
        if best is not None:
            ha, hb = (end[2], best[1]) if mine_first else (best[1], end[2])
            out.append((end[0], end[1], ha, hb))
    kept = []
    for m in out:
        if all((m[0] - k[0]) ** 2 + (m[1] - k[1]) ** 2 > tol * tol for k in kept):
            kept.append(m)
    return kept


def _on_border(line, bedges, cell, grid, tol, share=0.6):
    """True when most of a projected line lies on the border of the fill."""
    if not line:
        return False
    near = 0
    for p in line:
        key = (int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)))
        hit = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for e in grid.get((key[0] + dx, key[1] + dy), ()):
                    if _seg_point(p, bedges[e][0], bedges[e][1])[0] <= tol:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                break
        near += hit
    return near >= share * len(line)


def ranking(comps3, base, verts2, faces, size):
    """Order of strength of the lines, strongest first: the lines that make
    the border of the fill (outline, holes), then the last modified (drawing
    data "edited", time of its last change), then the line order. Returns
    ({line index: rank}, [line index on the border])."""
    count = {}
    for f in faces:
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            count[k] = count.get(k, 0) + 1
    bedges = [(verts2[a], verts2[b]) for (a, b), n in count.items() if n == 1]
    cell = max(size / 20.0, 1e-9)
    grid = {}
    for e, (a, b) in enumerate(bedges):
        for i in range(int(math.floor(min(a[0], b[0]) / cell)), int(math.floor(max(a[0], b[0]) / cell)) + 1):
            for j in range(int(math.floor(min(a[1], b[1]) / cell)), int(math.floor(max(a[1], b[1]) / cell)) + 1):
                grid.setdefault((i, j), []).append(e)
    tol = 2e-3 * size
    border = [ci for ci, c in enumerate(comps3)
              if _on_border(_line2(c, base), bedges, cell, grid, tol)]

    def key(ci):
        data = comps3[ci].get("data") or {}
        try:
            edited = float(data.get("edited") or 0.0)
        except (TypeError, ValueError):
            edited = 0.0
        return (ci not in border, -edited, ci)

    order = sorted(range(len(comps3)), key=key)
    return {ci: r for r, ci in enumerate(order)}, border


def disagreements(comps3, base, rank, size):
    """Where two lines meet without the same height: the weaker line gives
    way around that point (its samples there are left out).
    Returns ({weak line index: [(u, v, radius)]}, [report])."""
    lines = [_line2(c, base) for c in comps3]
    order = sorted(rank, key=rank.get)
    meet_tol, gap_tol = 1e-2 * size, 1e-3 * size
    drop, report = {}, []
    for k, hi in enumerate(order):
        for lo in order[k + 1:]:
            for u, v, h_hi, h_lo in _meetings(lines[hi], lines[lo], meet_tol):
                gap = h_hi - h_lo
                if abs(gap) <= gap_tol:
                    continue
                radius = min(max(3.0 * abs(gap), size / 30.0), size / 4.0)
                drop.setdefault(lo, []).append((u, v, radius))
                report.append({"ids": [comps3[hi].get("id"), comps3[lo].get("id")], "gap": abs(gap),
                               "at": [u, v]})
    return drop, report


def _along_border(verts2, faces, exact, border):
    """Border vertices off every line (a gap closed by the fill, a corner made
    by carrying two lines on): height interpolated along the border between
    the nearest vertices that lie on a line. Written into `exact`."""
    from .assembly import boundary_loops
    for loop in boundary_loops(faces):
        known = [k for k, i in enumerate(loop) if i in exact]
        if not known or len(known) == len(loop):
            continue
        n = len(loop)
        acc = [0.0]
        for k in range(1, n + 1):
            a, b = verts2[loop[k - 1]], verts2[loop[k % n]]
            acc.append(acc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        total = acc[-1]
        for k, i in enumerate(loop):
            if i in exact:
                continue
            prev = max((j for j in known if j < k), default=known[-1])
            nxt = min((j for j in known if j > k), default=known[0])
            sp = (acc[k] - acc[prev]) % total if total else 0.0
            sn = (acc[nxt] - acc[k]) % total if total else 0.0
            hp, hn = exact[loop[prev]], exact[loop[nxt]]
            exact[i] = hp if sp + sn <= 1e-30 else hp + (hn - hp) * sp / (sp + sn)


def _border(faces):
    count = {}
    for f in faces:
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            count[k] = count.get(k, 0) + 1
    return {v for (a, b), n in count.items() if n == 1 for v in (a, b)}


def _neighbours(faces, n):
    nb = [set() for _ in range(n)]
    for f in faces:
        for a, b in zip(f, f[1:] + f[:1]):
            nb[a].add(b)
            nb[b].add(a)
    return [list(s) for s in nb]


def heights(verts2, faces, comps3, base, size):
    """Height of each vertex above the base plane: the thin plate through the
    lines, then the border vertices put exactly on their line (the difference
    spread inside, harmonic)."""
    try:
        import numpy  # noqa: F401
        limit = 500
    except ImportError:
        limit = 90
    rank, on_border = ranking(comps3, base, verts2, faces, size)
    drop, report = disagreements(comps3, base, rank, size)
    exact = _exact_heights(verts2, comps3, base, 1e-6 * size, rank)
    border = _border(faces)
    _along_border(verts2, faces, exact, border)
    # The border (with its closed gaps) is a line of the plate too: the plate
    # then needs almost no correction there.
    edge = [(verts2[i][0], verts2[i][1], exact[i]) for i in sorted(border) if i in exact]
    samples = _samples(comps3, base, size / 60.0, max(limit - len(edge) // 2, limit // 2), extra=edge, drop=drop)
    gaps = {"conflicts": report[:20], "max_gap": max((r["gap"] for r in report), default=0.0),
            "border_lines": [comps3[i].get("id") for i in on_border]}
    if max((abs(s[2]) for s in samples), default=0.0) <= 1e-9 * size:
        return [0.0] * len(verts2), dict(gaps, samples=len(samples), flat=True)
    tps = ThinPlate(samples, size)
    h = [tps(p[0], p[1]) for p in verts2]
    fixed = {i: exact[i] - h[i] for i in border if i in exact}
    if fixed:
        nb = _neighbours(faces, len(verts2))
        r = [fixed.get(i, 0.0) for i in range(len(verts2))]
        free = [i for i in range(len(verts2)) if i not in fixed and nb[i]]
        for _ in range(200):
            for i in free:
                r[i] = sum(r[j] for j in nb[i]) / len(nb[i])
        h = [h[i] + r[i] for i in range(len(h))]
        for i, v in exact.items():
            if i in border:
                h[i] = v
    return h, dict(gaps, samples=len(samples), flat=False, border_exact=len(fixed))


def fill_3d(comps3, rings=0, respect_segments=True, density=None, normals=(), relax=False):
    """Fill between lines drawn on several planes (no scan).

    comps3: [{"id", "type", "closed", "points3": [(x, y, z)...], "data", "role"}].
    normals: planes the lines were drawn on (their normals), candidates for the base.
    Returns (vertices 3D, faces, info); faces point to the base normal."""
    from .assembly import fill_regions
    from .fill import faces_y_up
    comps3 = [c for c in comps3 if len(c.get("points3") or ()) >= 2]
    if not comps3:
        raise FillError("Nothing to fill: select lines")
    pts = [tuple(p) for c in comps3 for p in c["points3"]]
    size = _size(pts)
    base = choose_base(comps3, normals)
    comps2, _area = domain(_project(comps3, base))
    res = fill_regions(comps2, rings=rings, respect_segments=respect_segments, density=density, relax=relax)
    faces = faces_y_up(res)
    hs, hinfo = heights(res.vertices, faces, comps3, base, size)
    verts3 = [base.to3d(p[0], p[1], h) for p, h in zip(res.vertices, hs)]
    info = dict(res.info)
    info["air"] = dict(hinfo, normal=list(base.w), rise=(max(hs) - min(hs)) if hs else 0.0)
    return verts3, faces, info, res


# ------------------------------------------------------------ sur un scan
def side_on(comps2, comps3, keep=0.6):
    """v0.40.8 (Romain, 7 déc 12 h 22 : « il ne veut pas prendre le path alors
    que c'est une forme assez simple ») : True when the lines, as seen in the
    axis of their drawing (comps2, 2D of the frame), enclose much less than
    on their own mean plane (comps3) — a shape drawn round a scan and seen
    from the side folds over itself, the 2D fill then finds no room."""
    comps3 = [c for c in comps3 if len(c.get("points3") or ()) >= 2 and not is_guide(c)]
    if not comps3 or not any(c.get("closed") for c in comps3):
        return False
    try:
        seen = domain([c for c in comps2 if not is_guide(c)])[1]
        own = domain(_project(comps3, choose_base(comps3)))[1]
    except Exception:  # noqa: BLE001 - nothing to compare: the usual fill
        return False
    return own > 0 and seen < keep * own


def fill_on_scan(comps3, hit, offset, rings=0, respect_segments=True, density=None, relax=False):
    """v0.40.8: fill of lines drawn on a scan, made on their own mean plane
    (not the axis of the drawing), then each vertex inside pressed onto the
    scan, at the offset; the vertices of the lines stay where the lines are.

    hit(origin, unit direction, reach) -> (point, normal) of the scan, or None.
    Returns (vertices 3D, faces, info, res); faces point out of the scan."""
    from .assembly import fill_regions
    from .fill import faces_y_up
    comps3 = [c for c in comps3 if len(c.get("points3") or ()) >= 2]
    if not comps3:
        raise FillError("Nothing to fill: select lines")
    pts = [tuple(p) for c in comps3 for p in c["points3"]]
    size = _size(pts)
    base = choose_base(comps3)
    comps2, _area = domain(_project(comps3, base))
    res = fill_regions(comps2, rings=rings, respect_segments=respect_segments, density=density, relax=relax)
    faces = faces_y_up(res)
    hs, _hinfo = heights(res.vertices, faces, comps3, base, size)
    guess = [base.to3d(p[0], p[1], h) for p, h in zip(res.vertices, hs)]
    reach = 0.25 * size
    w = base.w
    # Which side of the base is out of the scan: the normals under the lines.
    vote = 0.0
    step = max(1, len(pts) // 24)
    for p in pts[::step]:
        r = hit(tuple(p[i] + w[i] * reach for i in range(3)), tuple(-x for x in w), 2.0 * reach)
        if r is not None:
            vote += _dot(_unit(r[1]), w)
    out = w if vote >= 0 else tuple(-x for x in w)
    # The vertices on the border: on the lines, between their 3D points.
    tol = 1e-6 * size
    segs = []
    for c in comps3:
        p3 = [tuple(p) for p in c["points3"]]
        q2 = [base.to2d(p) for p in p3]
        n = len(p3)
        for i in range(n if c.get("closed") else n - 1):
            j = (i + 1) % n
            segs.append((q2[i], q2[j], p3[i], p3[j]))

    def on_line(v):
        best = None
        for a, b, pa, pb in segs:
            dx, dy = b[0] - a[0], b[1] - a[1]
            ll = dx * dx + dy * dy
            t = 0.0 if ll <= 1e-30 else max(0.0, min(1.0, ((v[0] - a[0]) * dx + (v[1] - a[1]) * dy) / ll))
            d = math.hypot(a[0] + dx * t - v[0], a[1] + dy * t - v[1])
            if d <= tol and (best is None or d < best[0]):
                best = (d, tuple(pa[k] + (pb[k] - pa[k]) * t for k in range(3)))
        return best[1] if best else None
    border = _border(faces)
    shared = bool(res.info.get("shared"))
    verts3, pressed, kept = [], 0, 0
    back = tuple(-x for x in out)
    for i, (v2, g) in enumerate(zip(res.vertices, guess)):
        # v0.41.8: a shared edge runs inside the welded mesh, its vertices stay on the line too
        p = on_line(v2) if (i in border or shared) else None
        if p is not None:
            verts3.append(p)
            kept += 1
            continue
        r = hit(tuple(g[i] + out[i] * reach for i in range(3)), back, 2.0 * reach)
        if r is None:
            verts3.append(g)
            continue
        q, n = r
        n = _unit(n)
        if _dot(n, out) < 0:
            n = (-n[0], -n[1], -n[2])
        verts3.append(tuple(q[i] + n[i] * offset for i in range(3)))
        pressed += 1
    if _dot(out, w) < 0:
        faces = [tuple(reversed(f)) for f in faces]
    info = dict(res.info)
    info["scan"] = {"normal": list(out), "pressed": pressed, "on_lines": kept,
                    "missed": len(verts3) - pressed - kept}
    return verts3, faces, info, res
