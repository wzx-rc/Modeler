"""Remplissage en quads entre les lignes de force (premier cas : une boucle
fermée extérieure et une boucle fermée intérieure, ex. carré + cercle).

Principe (« pont » entre deux boucles) :
  1. les deux boucles sont orientées dans le même sens ;
  2. elles reçoivent le même nombre N de points : on garde la segmentation
     choisie par l'artiste sur le cercle, et on répartit N points sur
     l'extérieur en conservant ses coins (un carré reçoit N/4 points par côté) ;
  3. on aligne les départs pour que chaque point intérieur fasse face à son
     point extérieur (pas de torsion) ;
  4. on crée R anneaux de quads entre les deux, R étant choisi pour que les
     quads soient le plus carrés possible ;
  5. un lissage laplacien des sommets intérieurs (bords fixes) égalise les
     quads.
Résultat : N x R quads, uniquement des quads, tous sur Y = 0. Aucune
dépendance à Maya.
"""
import math
from dataclasses import dataclass, field
from typing import List, Tuple

from . import geometry as geo
from .geometry import dist

Vec2 = Tuple[float, float]


class FillError(Exception):
    pass


@dataclass
class FillResult:
    vertices: List[Vec2]
    faces: List[Tuple[int, int, int, int]]
    loop_points: int
    rings: int
    info: dict = field(default_factory=dict)


# ------------------------------------------------------------ boucles
def signed_area(loop):
    a = 0.0
    for i, p in enumerate(loop):
        q = loop[(i + 1) % len(loop)]
        a += p[0] * q[1] - q[0] * p[1]
    return a * 0.5


def point_in_polygon(p, loop):
    inside = False
    n = len(loop)
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if x > p[0]:
                inside = not inside
    return inside


def _dedupe(loop, eps=1e-9):
    out = []
    for p in loop:
        if not out or dist(p, out[-1]) > eps:
            out.append(tuple(p))
    if len(out) > 1 and dist(out[0], out[-1]) <= eps:
        out.pop()
    return out


def find_corners(loop, angle_deg=30.0):
    """Indices des sommets où la boucle tourne de plus de `angle_deg`."""
    n = len(loop)
    out = []
    for i in range(n):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        v1 = (b[0] - a[0], b[1] - a[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < 1e-12 or l2 < 1e-12:
            continue
        cosang = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
        if math.degrees(math.acos(cosang)) > angle_deg:
            out.append(i)
    return out


def _along(path, count):
    """`count` segments égaux le long d'une polyligne ouverte : count + 1 points."""
    acc = [0.0]
    for i in range(1, len(path)):
        acc.append(acc[-1] + dist(path[i - 1], path[i]))
    total = acc[-1]
    out = []
    j = 1
    for k in range(count + 1):
        target = total * k / count
        while j < len(acc) - 1 and acc[j] < target:
            j += 1
        span = acc[j] - acc[j - 1]
        t = 0.0 if span < 1e-12 else min(1.0, max(0.0, (target - acc[j - 1]) / span))
        a, b = path[j - 1], path[j]
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def resample_loop(loop, n, corners=()):
    """n points sur une boucle fermée, les coins étant conservés exactement.

    Chaque portion entre deux coins reçoit un nombre de segments
    proportionnel à sa longueur (au moins un).
    """
    m = len(loop)
    corners = sorted(set(corners))
    if not corners:
        closed = list(loop) + [loop[0]]
        return _along(closed, n)[:-1]
    if n < len(corners):
        raise FillError("Not enough points (%d) to keep the %d corners" % (n, len(corners)))
    pieces = []
    for ci, c in enumerate(corners):
        nxt = corners[(ci + 1) % len(corners)]
        path = [loop[c]]
        i = c
        while True:
            i = (i + 1) % m
            path.append(loop[i])
            if i == nxt:
                break
        pieces.append(path)
    lengths = [sum(dist(p[i], p[i + 1]) for i in range(len(p) - 1)) for p in pieces]
    total = sum(lengths)
    raw = [n * L / total for L in lengths]
    counts = [max(1, int(math.floor(r))) for r in raw]
    # Plus grands restes d'abord, jusqu'à atteindre n.
    order = sorted(range(len(raw)), key=lambda k: raw[k] - math.floor(raw[k]), reverse=True)
    k = 0
    while sum(counts) < n:
        counts[order[k % len(order)]] += 1
        k += 1
    while sum(counts) > n:
        movable = [q for q in range(len(counts)) if counts[q] > 1]
        big = max(movable, key=lambda q: counts[q] - raw[q])
        counts[big] -= 1
    out = []
    for path, c in zip(pieces, counts):
        out.extend(_along(path, c)[:-1])
    return out


def _best_shift(outer, inner):
    n = len(outer)
    best = None
    for k in range(n):
        cost = sum(dist(outer[i], inner[(i + k) % n]) ** 2 for i in range(n))
        if best is None or cost < best[0]:
            best = (cost, k)
    k = best[1]
    return inner[k:] + inner[:k]


def _arc_positions(loop):
    acc = [0.0]
    for i in range(1, len(loop) + 1):
        acc.append(acc[-1] + dist(loop[i - 1], loop[i % len(loop)]))
    return acc  # acc[len] = périmètre


def _point_at(loop, acc, s):
    total = acc[-1]
    s = s % total
    for i in range(len(loop)):
        if acc[i + 1] >= s:
            span = acc[i + 1] - acc[i]
            t = 0.0 if span < 1e-12 else (s - acc[i]) / span
            a, b = loop[i], loop[(i + 1) % len(loop)]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return loop[0]


def _ray_hit(loop, acc, origin, through):
    """Position (abscisse curviligne) où le rayon origin -> through sort de la boucle."""
    d = (through[0] - origin[0], through[1] - origin[1])
    best = None
    for i in range(len(loop)):
        a, b = loop[i], loop[(i + 1) % len(loop)]
        e = (b[0] - a[0], b[1] - a[1])
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-12:
            continue
        w = (a[0] - origin[0], a[1] - origin[1])
        t = (w[0] * e[1] - w[1] * e[0]) / den
        u = (w[0] * d[1] - w[1] * d[0]) / den
        if t > 0 and -1e-9 <= u <= 1 + 1e-9 and (best is None or t < best[0]):
            best = (t, acc[i] + u * (acc[i + 1] - acc[i]))
    return None if best is None else best[1]


# ------------------------------------------------------------ pont
def _toward(loop_src, corners, centre, targets, current, blend):
    """Rapproche chaque point de `current` (posés sur loop_src) de l'intersection
    entre loop_src et le rayon centre -> target. Coins conservés."""
    if blend <= 0:
        return current
    acc = _arc_positions(loop_src)
    total = acc[-1]
    n = len(current)
    s_cur = [_project_arc(loop_src, acc, p) for p in current]
    for i in range(1, n):
        while s_cur[i] < s_cur[i - 1] - 1e-9:
            s_cur[i] += total
    corner_pos = {round(acc[c] % total, 9) for c in corners}
    s = list(s_cur)
    for i in range(n):
        if round(s_cur[i] % total, 9) in corner_pos:
            continue
        hit = _ray_hit(loop_src, acc, centre, targets[i])
        if hit is None:
            continue
        hit += round((s_cur[i] - hit) / total) * total
        s[i] = s_cur[i] + blend * (hit - s_cur[i])
    for i in range(n):
        nxt = s[(i + 1) % n] + (total if i == n - 1 else 0)
        if nxt <= s[i]:
            return current
    return [_point_at(loop_src, acc, v) for v in s]


def _project_arc(loop, acc, p):
    best = None
    for i in range(len(loop)):
        a, b = loop[i], loop[(i + 1) % len(loop)]
        ab = (b[0] - a[0], b[1] - a[1])
        l2 = ab[0] ** 2 + ab[1] ** 2
        t = 0.0 if l2 < 1e-24 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
        q = (a[0] + ab[0] * t, a[1] + ab[1] * t)
        d = dist(p, q)
        if best is None or d < best[0]:
            best = (d, acc[i] + t * (acc[i + 1] - acc[i]))
    return best[1]


def _centroid(loop):
    a = signed_area(loop)
    if abs(a) < 1e-12:
        return (sum(p[0] for p in loop) / len(loop), sum(p[1] for p in loop) / len(loop))
    cx = cz = 0.0
    for i, p in enumerate(loop):
        q = loop[(i + 1) % len(loop)]
        c = p[0] * q[1] - q[0] * p[1]
        cx += (p[0] + q[0]) * c
        cz += (p[1] + q[1]) * c
    return (cx / (6 * a), cz / (6 * a))


def _grid(outer, inner, rings, smooth_iters):
    n = len(outer)
    grid = []
    for r in range(rings + 1):
        t = r / float(rings)
        grid.append([(outer[i][0] + (inner[i][0] - outer[i][0]) * t,
                      outer[i][1] + (inner[i][1] - outer[i][1]) * t) for i in range(n)])
    for _ in range(smooth_iters if rings > 1 else 0):
        new = [row[:] for row in grid]
        for r in range(1, rings):
            for i in range(n):
                nb = (grid[r - 1][i], grid[r + 1][i], grid[r][i - 1], grid[r][(i + 1) % n])
                ax = sum(p[0] for p in nb) / 4.0
                az = sum(p[1] for p in nb) / 4.0
                p = grid[r][i]
                new[r][i] = (p[0] + 0.5 * (ax - p[0]), p[1] + 0.5 * (az - p[1]))
        grid = new
    verts = [p for row in grid for p in row]
    faces = []
    for r in range(rings):
        for i in range(n):
            j = (i + 1) % n
            faces.append((r * n + i, r * n + j, (r + 1) * n + j, (r + 1) * n + i))
    return verts, faces


def _auto_rings(outer, inner):
    n = len(outer)
    gap = sum(dist(outer[i], inner[i]) for i in range(n)) / n
    edge = (sum(dist(outer[i], outer[(i + 1) % n]) for i in range(n))
            + sum(dist(inner[i], inner[(i + 1) % n]) for i in range(n))) / (2.0 * n)
    return max(1, int(round(gap / max(edge, 1e-12))))


def _round_to_multiple(n, ks):
    """Plus petit multiple commun raisonnable des nombres de coins, proche de n."""
    m = 1
    for k in ks:
        if k >= 2:
            m = m * k // math.gcd(m, k)
    if m > 24:
        m = 1
    return max(m, int(round(n / float(m))) * m)


def _needed(src, corners, h):
    """Points nécessaires pour des arêtes d'environ h entre des points gardés
    (coins, segments des bevels) : chaque portion reçoit round(longueur / h)."""
    if len(corners) < 2:
        return 0
    acc = _arc_positions(src)
    total = acc[-1]
    cs = sorted(corners)
    n = 0
    for k, c in enumerate(cs):
        L = (acc[cs[(k + 1) % len(cs)]] - acc[c]) % total or total
        n += max(1, int(round(L / max(h, 1e-12))))
    return n


def _seg_dist(p, a, b):
    ab = (b[0] - a[0], b[1] - a[1])
    l2 = ab[0] ** 2 + ab[1] ** 2
    t = 0.0 if l2 < 1e-24 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
    return dist(p, (a[0] + ab[0] * t, a[1] + ab[1] * t))


def _deviation(src, n, corners):
    """Écart maximal entre la courbe source et sa version à n points."""
    if n < max(3, len(corners)):
        return float("inf")
    pts = resample_loop(src, n, corners)
    worst = 0.0
    for q in src:
        worst = max(worst, min(_seg_dist(q, pts[i], pts[(i + 1) % n]) for i in range(n)))
    return worst


def _prepare(loop):
    loop = _dedupe(loop)
    if signed_area(loop) < 0:
        loop = loop[::-1]
    return loop


def bridge(outer, inner, rings=0, respect_inner=True, respect_outer=False,
           outer_curve=None, inner_curve=None, density=None,
           outer_keep_all=False, inner_keep_all=False):
    """Quads entre deux boucles fermées (inner à l'intérieur de outer).

    respect_inner / respect_outer : garder exactement les points de la boucle
    (segmentation choisie par l'artiste). Sinon l'algorithme replace les points
    librement sur la courbe (`*_curve` : version fine de la boucle, ex. cercle
    exact), ce qui lui laisse choisir les meilleures correspondances.
    Plusieurs variantes sont essayées ; la meilleure (aucun quad retourné ni
    sorti de la zone, angles les plus droits) est gardée.
    """
    outer, inner = _prepare(outer), _prepare(inner)
    if len(outer) < 3 or len(inner) < 3:
        raise FillError("Both loops need at least 3 points")
    outer_src = _prepare(outer_curve) if outer_curve else outer
    inner_src = _prepare(inner_curve) if inner_curve else inner
    oc = find_corners(outer_src)
    ic = find_corners(inner_src)
    # Points imposés (ex. points des bevels en mode « respecter ») : tous gardés.
    if outer_keep_all:
        outer_src, oc = outer, list(range(len(outer)))
    if inner_keep_all:
        inner_src, ic = inner, list(range(len(inner)))

    if respect_inner and respect_outer and len(inner) != len(outer):
        if len(outer) > len(inner) and (len(outer) - len(inner)) % 2 == 0:
            # Contour plus segmenté que la forme intérieure : transitions 3 vers 1.
            return bridge_transition(outer, inner, rings)
        if len(outer) > len(inner):
            raise FillError("The outline has %d segments and the inner shape %d: the difference must be even "
                            "to get only quads. Add or remove 1 segment on the circle, or turn off "
                            "\"Keep segments\"" % (len(outer), len(inner)))
        raise FillError("The two shapes have different segment counts (%d and %d), and the inner "
                        "shape has the most: match them, or turn off \"Keep "
                        "segments\"" % (len(outer), len(inner)))
    if respect_inner:
        n = len(inner)
    elif respect_outer:
        n = len(outer)
    else:
        # Densité libre : des quads à peu près carrés sur au moins deux anneaux.
        p_mean = (_arc_positions(outer_src)[-1] + _arc_positions(inner_src)[-1]) / 2.0
        band = max(abs(signed_area(outer_src)) - abs(signed_area(inner_src)), 1e-9)
        n_geo = 2.5 * p_mean * p_mean / band
        base = density or max(8, int(round(n_geo)))
        # Les points gardés (bevels) s'ajoutent à la densité des côtés droits.
        n = max(base, _needed(outer_src, oc, _arc_positions(outer_src)[-1] / float(base)),
                _needed(inner_src, ic, _arc_positions(inner_src)[-1] / float(base)))
        n = _round_to_multiple(n, [k for k in (len(oc), len(ic)) if k <= 8])
        if not density:
            # Assez de points pour suivre fidèlement les courbes (dents, bevels...).
            tol = 0.08 * band / p_mean
            step = max(1, n // max(1, base) if base else 1)
            while n < 400 and (_deviation(outer_src, n, oc) > tol or _deviation(inner_src, n, ic) > tol):
                n += step if step > 1 else max(1, n // 8)
    if respect_inner and not respect_outer and n < len(oc) and len(ic) <= n:
        # Le contour impose plus de points (coins, segments des bevels) que le
        # cercle n'en a : on les garde tous, et des transitions 3 vers 1 ramènent
        # le nombre de points à celui du cercle.
        n_out = len(oc) + (len(oc) - n) % 2
        if oc:
            outer_src = outer_src[oc[0]:] + outer_src[:oc[0]]
            oc = [(c - oc[0]) % len(outer_src) for c in oc]
        return bridge_transition(resample_loop(outer_src, n_out, oc), inner, rings)
    if (respect_inner or respect_outer) and n < max(len(oc), len(ic)):
        raise FillError("The circle has %d segments but the outline needs %d points (corners and bevels): "
                        "raise its segments or turn off \"Keep segments\""
                        % (n, max(len(oc), len(ic))))
    n = max(n, len(oc), len(ic), 3)

    # Départs sur un coin pour un résultat lisible.
    if oc:
        outer_src = outer_src[oc[0]:] + outer_src[:oc[0]]
        oc = [(c - oc[0]) % len(outer_src) for c in oc]
    if ic:
        inner_src = inner_src[ic[0]:] + inner_src[:ic[0]]
        ic = [(c - ic[0]) % len(inner_src) for c in ic]
    base_outer = outer if respect_outer else resample_loop(outer_src, n, oc)
    base_inner = inner if respect_inner else resample_loop(inner_src, n, ic)
    base_inner = _best_shift(base_outer, base_inner)
    centre = _centroid(inner_src)

    best = None
    for blend in (0.0, 0.3, 0.6, 0.9):
        o, i_ = base_outer, base_inner
        if not respect_outer:
            o = _toward(outer_src, oc, centre, i_, base_outer, blend)
        if not respect_inner:
            # La forme intérieure s'oriente vers les points extérieurs (rayons droits).
            i_ = _toward(inner_src, ic, centre, o, base_inner, blend)
        r = rings if rings > 0 else _auto_rings(o, i_)
        for smooth in (0, 12, 40, 200):
            if smooth and r < 2:
                continue
            verts, faces = _grid(o, i_, r, smooth)
            res = FillResult(verts, faces, n, r, {"corners": len(oc), "blend": blend, "smooth": smooth})
            q = quality(res, outer_src, inner_src)
            score = (q["flipped"] + q["outside"], -(q["min_angle"] - 0.5 * q["mean_dev"]))
            if best is None or score < best[0]:
                res.info.update(q)
                best = (score, res)
    if respect_inner and not respect_outer and len(oc) > 4 and len(oc) > len(ic):
        # The outline's kept points crowd one place (a rounded corner: 7 points
        # on a short arc) and, one for one, they pull a large part of the circle
        # toward it: quads flip. More points on the outline, spread by length,
        # and 3-to-1 transitions where it is dense bring the count back to the
        # circle's (v0.18.6 refused a rectangle with one rounded corner around a
        # 12-sided circle).
        # Two counts: the fewest points possible, and as many as the outline's
        # length asks for at the circle's spacing.
        n_min = max(n + 2, len(oc) + (len(oc) - n) % 2)
        n_len = int(round(n * _arc_positions(outer_src)[-1] / max(_arc_positions(inner)[-1], 1e-12)))
        n_len = min(max(n_len + (n_len - n) % 2, n_min), 4 * n + (3 * n) % 2)
        for n_out in sorted({n_min, n_len}):
            try:
                res = bridge_transition(resample_loop(outer_src, n_out, oc), inner, rings)
            except FillError:
                continue
            q = quality(res, outer_src, inner_src)
            score = (q["flipped"] + q["outside"], -(q["min_angle"] - 0.5 * q["mean_dev"]))
            if score < best[0]:
                res.info.update(q)
                best = (score, res)
    return best[1]


# ------------------------------------------------------------ transitions 3 vers 1
def _match_columns(outer, inner, max_gap):
    """Associe à chaque sommet j de la forme intérieure un sommet m_j du
    contour, avec des écarts impairs (1 : quad normal, 3 : une transition...)
    et une somme égale au nombre de points du contour. Minimise la distance
    entre sommets associés (rayons les plus courts et les plus droits)."""
    no, ni = len(outer), len(inner)
    extra = no - ni
    gaps = list(range(1, max_gap + 1, 2))
    cands = sorted(range(no), key=lambda i: dist(outer[i], inner[0]))[:6]
    best = None
    for m0 in cands:
        cost = {0: dist(outer[m0], inner[0]) ** 2}
        backs = []
        for j in range(1, ni + 1):
            new, back = {}, {}
            for e, c in cost.items():
                for g in gaps:
                    e2 = e + g - 1
                    if e2 > extra:
                        break
                    if j == ni and e2 != extra:
                        continue
                    cc = c if j == ni else c + dist(outer[(m0 + j + e2) % no], inner[j]) ** 2
                    # Léger coût par transition : on les répartit plutôt que de les empiler.
                    cc += 1e-6 * (g - 1) ** 2
                    if e2 not in new or cc < new[e2]:
                        new[e2], back[e2] = cc, e
            backs.append(back)
            cost = new
        if extra in cost and (best is None or cost[extra] < best[0]):
            es = [extra]
            for back in reversed(backs):
                es.append(back[es[-1]])
            es.reverse()                      # es[j] : points sautés avant le sommet j
            m = [(m0 + j + es[j]) % no for j in range(ni)]
            g = [1 + es[j + 1] - es[j] for j in range(ni)]
            best = (cost[extra], m, g)
    if best is None:
        raise FillError("No match found between the outline and the inner shape")
    return best[1], best[2]


def _transition_mesh(grid, m, gaps):
    """Quads entre les rangées de `grid` (toutes à len(contour) points), où les
    colonnes en trop finissent par des transitions 3 vers 1 près de la forme
    intérieure. Renvoie (sommets, faces, nombre de transitions)."""
    R = len(grid) - 1
    no = len(grid[0])
    keys, pos = {}, []
    order = []

    def vid(key, p):
        if key not in keys:
            keys[key] = len(pos)
            pos.append(p)
            order.append(key)
        return keys[key]

    def g(r, c):
        return vid(("g", r, c), grid[r][c])

    # Contour d'abord, dans l'ordre, pour garder la même mise en page que le pont.
    for c in range(no):
        g(0, c)
    faces, count, marked = [], 0, []
    for j, gap in enumerate(gaps):
        cols = [(m[j] + k) % no for k in range(gap + 1)]
        t = (gap - 1) // 2
        active = list(range(len(cols)))
        for b in range(R):
            if b >= R - t and len(active) >= 4:
                s0 = (len(active) - 4) // 2
                for a, c in zip(active[:s0], active[1:s0 + 1]):
                    faces.append((g(b, cols[a]), g(b, cols[c]), g(b + 1, cols[c]), g(b + 1, cols[a])))
                ca, cb, cc, cd = (cols[active[s0 + k]] for k in range(4))
                A, B, C, D = g(b, ca), g(b, cb), g(b, cc), g(b, cd)
                A2, D2 = g(b + 1, ca), g(b + 1, cd)
                mid = lambda col: tuple((grid[b][col][i] + grid[b + 1][col][i]) / 2.0 for i in (0, 1))  # noqa: E731
                P = vid(("t", b, cb), mid(cb))
                Q = vid(("t", b, cc), mid(cc))
                marked += list(range(len(faces), len(faces) + 4))
                faces += [(A, B, P, A2), (B, C, Q, P), (C, D, D2, Q), (P, Q, D2, A2)]
                count += 1
                rest = active[s0 + 3:]
                for a, c in zip(rest, rest[1:]):
                    faces.append((g(b, cols[a]), g(b, cols[c]), g(b + 1, cols[c]), g(b + 1, cols[a])))
                active = active[:s0 + 1] + active[s0 + 3:]
            else:
                for a, c in zip(active, active[1:]):
                    faces.append((g(b, cols[a]), g(b, cols[c]), g(b + 1, cols[c]), g(b + 1, cols[a])))
    # Forme intérieure à la fin, dans l'ordre de ses sommets.
    inner_keys = [("g", R, m[j]) for j in range(len(m))]
    for k in inner_keys:
        if k not in keys:
            vid(k, grid[R][k[2]])
    remap = {}
    out = []
    inner_set = set(inner_keys)
    for k in order:
        if k not in inner_set:
            remap[keys[k]] = len(out)
            out.append(pos[keys[k]])
    for k in inner_keys:
        remap[keys[k]] = len(out)
        out.append(pos[keys[k]])
    faces = [tuple(remap[i] for i in f) for f in faces]
    return out, faces, count, marked


def bridge_transition(outer, inner, rings=0):
    """Pont entre un contour de N points et une forme intérieure de M < N
    points (N - M pair), sans rien changer à leurs points : les colonnes en
    trop se referment deux par deux par des transitions 3 vers 1 (4 quads,
    2 sommets ajoutés), placées là où le contour est le plus dense (bevels)."""
    outer, inner = _prepare(outer), _prepare(inner)
    no, ni = len(outer), len(inner)
    if (no - ni) % 2 or no < ni:
        raise FillError("No transition possible between %d and %d points" % (no, ni))
    max_gap = 2 * int(math.ceil((no - ni) / float(2 * ni))) + 1 + 2
    m, gaps = _match_columns(outer, inner, max_gap)
    # Forme intérieure suréchantillonnée : chaque arête reçoit autant de colonnes
    # que de points du contour qui lui sont associés.
    inner_up = []
    for j, gap in enumerate(gaps):
        a, b = inner[j], inner[(j + 1) % ni]
        inner_up += [(a[0] + (b[0] - a[0]) * k / gap, a[1] + (b[1] - a[1]) * k / gap) for k in range(gap)]
    shift = m[0]
    outer_r = outer[shift:] + outer[:shift]
    m = [(x - shift) % no for x in m]
    t_max = max((gap - 1) // 2 for gap in gaps)
    if rings > 0:
        base_r = rings
    else:
        # Anneaux selon la taille moyenne des arêtes réelles (pas des colonnes en trop).
        gap = sum(dist(outer_r[m[j]], inner[j]) for j in range(ni)) / ni
        edge = (sum(dist(outer_r[i], outer_r[(i + 1) % no]) for i in range(no)) / no
                + sum(dist(inner[j], inner[(j + 1) % ni]) for j in range(ni)) / ni) / 2.0
        base_r = max(1, int(round(gap / max(edge, 1e-12))))
    best = None
    for R in sorted({max(base_r, t_max + 1), max(base_r, t_max + 1) + 1}):
        for smooth in (0, 12, 40, 200):
            if smooth and R < 2:
                continue
            verts, faces = _grid(outer_r, inner_up, R, smooth)
            grid = [verts[r * no:(r + 1) * no] for r in range(R + 1)]
            vs, fs, count, marked = _transition_mesh(grid, m, gaps)
            res = FillResult(vs, fs, ni, R, {"smooth": smooth, "blend": 0.0, "transitions": count,
                                             "transition_faces": marked,
                                             "outer_count": no, "inner_count": ni})
            q = quality(res, outer, inner)
            score = (q["flipped"] + q["outside"], -(q["min_angle"] - 0.5 * q["mean_dev"]))
            if best is None or score < best[0]:
                res.info.update(q)
                best = (score, res)
    return best[1]


# ------------------------------------------------------------ qualité
def face_area(verts, f):
    return signed_area([verts[i] for i in f])


def quality(result, outer=None, inner=None):
    """Contrôles : quads non retournés, sommets dans la zone, angles."""
    areas = [face_area(result.vertices, f) for f in result.faces]
    sign = 1 if sum(areas) >= 0 else -1
    flipped = sum(1 for a in areas if a * sign <= 0)
    min_angle = 180.0
    dev = 0.0
    count = 0
    for f in result.faces:
        pts = [result.vertices[i] for i in f]
        for k in range(4):
            a, b, c = pts[k - 1], pts[k], pts[(k + 1) % 4]
            v1 = (a[0] - b[0], a[1] - b[1])
            v2 = (c[0] - b[0], c[1] - b[1])
            l1, l2 = math.hypot(*v1), math.hypot(*v2)
            if l1 < 1e-12 or l2 < 1e-12:
                min_angle = 0.0
                continue
            cosang = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
            ang = math.degrees(math.acos(cosang))
            min_angle = min(min_angle, ang)
            dev += abs(90.0 - ang)
            count += 1
    outside = 0
    if outer is not None:
        n = result.loop_points
        n_out = result.info.get("outer_count", n)
        n_in = result.info.get("inner_count", n)
        for v in result.vertices[n_out:len(result.vertices) - n_in]:  # anneaux intérieurs
            if not point_in_polygon(v, outer) or (inner is not None and point_in_polygon(v, inner)):
                outside += 1
    return {"quads": len(result.faces), "flipped": flipped, "outside": outside,
            "min_angle": min_angle, "mean_dev": dev / max(count, 1)}


def faces_y_up(result):
    """Faces orientées pour une normale vers +Y (vue de dessus de Maya).

    Pour des sommets (x, 0, z), la normale vaut -aire signée dans (x, z) :
    une face doit donc avoir une aire signée négative.
    """
    if result.faces and face_area(result.vertices, result.faces[0]) > 0:
        return [tuple(reversed(f)) for f in result.faces]
    return list(result.faces)


# ------------------------------------------------------------ composants
def _curve_of(comp, samples=256):
    """Version fine et exacte d'une boucle (cercle analytique, bevels), sinon ses points."""
    data = comp.get("data") or {}
    bevel = data.get("bevel")
    if bevel and data.get("corners"):
        fine = 1 if bevel["segments"] <= 1 else 32  # un chanfrein reste droit
        poly = [tuple(c) for c in data["corners"]]
        if bevel.get("corners"):
            # Bevel point: each corner its own radius, the others the rectangle's
            # bevel (v0.18.6 used the rectangle's radius, 0 here, for every
            # corner: the fine curve kept a sharp corner where the outline is
            # round, and the fill flipped quads there).
            radii = {i: float(bevel["corners"].get(str(i), bevel["radius"]) or 0.0)
                     for i in range(len(poly))}
            return geo.fillet_polyline(poly, radii, fine, closed=True)
        return geo.fillet_polygon(poly, bevel["radius"], fine, corners=find_corners(poly))
    if comp.get("type") == "circle" and "center" in data and "radius" in data:
        c, r, ph = data["center"], data["radius"], data.get("phase", 0.0)
        return [(c[0] + r * math.cos(ph + 2 * math.pi * k / samples),
                 c[1] + r * math.sin(ph + 2 * math.pi * k / samples)) for k in range(samples)]
    return [tuple(p) for p in comp["points"]]


SEGMENTED = ("circle", "freehand", "segment", "bevel", "arc")
DRAWN_CURVES = ("curve",)   # v0.28.1: Draw Curve, its border follows the drawn line


def is_guide(comp):
    """Ligne guide : interne, elle oriente le remplissage sans en être un bord."""
    return (comp.get("data") or {}).get("role") == "guide" or comp.get("role") == "guide"


def _open_curve(comp):
    data = comp.get("data") or {}
    ctrl = data.get("control_polygon")
    if ctrl and len(ctrl) >= 2:
        from . import spline as sp
        return [tuple(p) for p in sp.polyline([tuple(q) for q in ctrl], 16)]
    return [tuple(p) for p in comp["points"]]


def _project_circle(res, comp, start, n):
    data = comp.get("data") or {}
    c, r = data["center"], data["radius"]
    for k in range(start, start + n):
        v = res.vertices[k]
        d = dist(v, c)
        if d > 1e-12:
            res.vertices[k] = (c[0] + (v[0] - c[0]) * r / d, c[1] + (v[1] - c[1]) * r / d)


def fill_components(components, rings=0, respect_segments=True, density=None):
    """Choisit les boucles et remplit. components : dicts {id, type, closed, points[, data]}.

    respect_segments : les formes segmentées par l'artiste (cercle, bevel...)
    gardent exactement leurs points. Sinon l'algorithme les replace librement
    sur leur courbe pour trouver de meilleures correspondances. Les coins
    (rectangle, tracé) sont toujours gardés.
    Les lignes guides (data.role == "guide") ne sont jamais des bords : fermées,
    elles imposent une boucle d'arêtes ; ouvertes, un rayon d'arêtes.
    """
    guides = [c for c in components if is_guide(c)]
    borders = [c for c in components if not is_guide(c)]
    loops = [c for c in borders if c.get("closed") and len(c["points"]) >= 3]
    if len(loops) == 1:
        return fill_single(loops[0], rings=rings, respect_segments=respect_segments, density=density)
    if len(loops) < 2:
        raise FillError("It takes a closed shape (alone, or an outer outline with a shape "
                        "inside it, e.g. a rectangle and a circle)")
    loops.sort(key=lambda c: abs(signed_area(c["points"])), reverse=True)
    outer = loops[0]
    inside = [c for c in loops[1:]
              if all(point_in_polygon(tuple(p), outer["points"]) for p in c["points"])]
    if not inside:
        raise FillError("No closed loop lies fully inside the outer outline")
    if len(inside) > 1:
        raise FillError("Several inner shapes: this fill handles only one for now")
    inner = inside[0]
    def shared(c):
        # Bord partagé avec une partie voisine déjà remplie : ses sommets sont
        # imposés tels quels, sinon les deux parties ne se souderaient pas.
        return bool((c.get("data") or {}).get("fixed"))

    def keep_all(c):
        # Les sommets d'un tracé ou d'un rectangle sont voulus : toujours gardés,
        # y compris tous les segments de leurs bevels (dans les deux modes).
        return c.get("type") in ("trace", "rect", "path") or bool((c.get("data") or {}).get("bevel")) or shared(c)

    def respected(c):
        return (respect_segments and c.get("type") in SEGMENTED + DRAWN_CURVES) or shared(c)

    # Lignes guides concernées par ce remplissage.
    def in_outer(p):
        return point_in_polygon(tuple(p), outer["points"])
    mids, spokes = [], []
    for g in guides:
        pts = g["points"]
        if g.get("closed") and len(pts) >= 3:
            if not all(in_outer(p) for p in pts):
                if any(in_outer(p) for p in pts):
                    raise FillError("A closed guide line crosses the outer outline")
                continue
            if all(point_in_polygon(tuple(p), pts) for p in inner["points"]):
                mids.append(g)
            elif any(point_in_polygon(tuple(p), pts) for p in inner["points"]):
                raise FillError("A closed guide line crosses the inner shape")
            else:
                raise FillError("A closed guide line must surround the inner shape "
                                "(it becomes an edge loop)")
        elif len(pts) >= 2:
            line = _open_curve(g)
            mids_pts = [((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0) for a, b in zip(line, line[1:])]
            if any(in_outer(p) for p in line + mids_pts):
                spokes.append(g)  # une ligne guide hors du contour est ignorée

    if not mids and not spokes:
        res = bridge([tuple(p) for p in outer["points"]], [tuple(p) for p in inner["points"]],
                     rings=rings,
                     respect_inner=respected(inner),
                     respect_outer=respected(outer),
                     outer_curve=_curve_of(outer), inner_curve=_curve_of(inner), density=density,
                     outer_keep_all=keep_all(outer), inner_keep_all=keep_all(inner))
        n = res.loop_points
        starts = [(outer, 0, res.info.get("outer_count", n)),
                  (inner, len(res.vertices) - n, n)]
    else:
        mids.sort(key=lambda c: abs(signed_area(c["points"])), reverse=True)
        for a, b in zip(mids, mids[1:]):
            if not all(point_in_polygon(tuple(p), a["points"]) for p in b["points"]):
                raise FillError("Two closed guide lines cross")
        chain = [outer] + mids + [inner]
        entries = []
        for c in chain:
            pts = _prepare([tuple(p) for p in c["points"]])
            fixed = (c is outer or c is inner) and respected(c)  # une guide n'impose rien
            if keep_all(c) and not is_guide(c):
                src, corners = pts, list(range(len(pts)))
            elif is_guide(c) and c.get("type") in ("trace", "rect", "path") and not (c.get("data") or {}).get("bevel"):
                src, corners = pts, list(range(len(pts)))
            else:
                src = _prepare(_curve_of(c))
                corners = find_corners(src)
            entries.append({"pts": pts, "src": src, "corners": corners, "fixed": fixed})
        res = bridge_guided(entries, [_open_curve(g) for g in spokes], rings=rings, density=density)
        n = res.loop_points
        starts = [(c, st, n) for c, st in zip(chain, res.info["row_starts"])]
        res.info["guides"] = [g.get("id") for g in mids + spokes]
    # Bords placés librement sur un cercle : projetés sur le cercle exact.
    for comp, start, count in starts:
        data = comp.get("data") or {}
        if comp.get("type") == "circle" and "center" in data and not (
                not is_guide(comp) and respected(comp)):
            _project_circle(res, comp, start, count)
    res.info.update({"outer": outer.get("id"), "inner": inner.get("id"),
                     "respect_segments": respect_segments})
    if res.info["flipped"] or res.info["outside"]:
        raise FillError("No clean fill found (%d flipped quads, %d points outside): "
                        "shape too irregular for this algorithm" % (res.info["flipped"], res.info["outside"]))
    return res


# ------------------------------------------------------------ forme seule (v0.20.5)
# Romain, 5 déc 2026 : une étoile, un rectangle ou un contour Classic seul doit
# se remplir aussi. Un « cœur » rectangulaire de a x b quads est posé au centre
# de la forme, dans ses axes ; le contour est relié à son bord par les anneaux
# du pont habituel (bridge), puis l'intérieur est relâché.

def _frame_of(src, corners):
    """Centre, axes (u, v) et demi-étendues de la forme. L'axe u suit le plus
    long côté droit quand la forme a des coins (un carré tourné reste un carré),
    sinon l'axe principal des points du contour."""
    c = _centroid(src)
    ang = None
    if len(corners) >= 3:
        best = 0.0
        cs = sorted(corners)
        for k, i in enumerate(cs):
            j = cs[(k + 1) % len(cs)]
            a, b = src[i], src[j]
            L = dist(a, b)
            if L > best:
                best, ang = L, math.atan2(b[1] - a[1], b[0] - a[0])
    if ang is None:
        pts = resample_loop(src, 128)
        sxx = sum((p[0] - c[0]) ** 2 for p in pts)
        syy = sum((p[1] - c[1]) ** 2 for p in pts)
        sxy = sum((p[0] - c[0]) * (p[1] - c[1]) for p in pts)
        ang = 0.5 * math.atan2(2.0 * sxy, sxx - syy)
    u = (math.cos(ang), math.sin(ang))
    v = (-u[1], u[0])
    eu = max(abs((p[0] - c[0]) * u[0] + (p[1] - c[1]) * u[1]) for p in src)
    ev = max(abs((p[0] - c[0]) * v[0] + (p[1] - c[1]) * v[1]) for p in src)
    return c, u, v, eu, ev


def _core(c, u, v, hu, hv, a, b):
    """Grille a x b du cœur : points [i][j] et son bord dans le sens trigo."""
    def at(i, j):
        s, t = -hu + 2.0 * hu * i / a, -hv + 2.0 * hv * j / b
        return (c[0] + u[0] * s + v[0] * t, c[1] + u[1] * s + v[1] * t)
    grid = [[at(i, j) for j in range(b + 1)] for i in range(a + 1)]
    ring = ([(i, 0) for i in range(a)] + [(a, j) for j in range(b)]
            + [(i, b) for i in range(a, 0, -1)] + [(0, j) for j in range(b, 0, -1)])
    return grid, ring


def _relax(verts, faces, fixed, iters):
    """Lissage laplacien des sommets libres (le contour reste en place)."""
    nbrs = [set() for _ in verts]
    for f in faces:
        for k in range(4):
            a, b = f[k], f[(k + 1) % 4]
            nbrs[a].add(b)
            nbrs[b].add(a)
    pts = list(verts)
    for _ in range(iters):
        new = list(pts)
        for i, nb in enumerate(nbrs):
            if i in fixed or not nb:
                continue
            ax = sum(pts[j][0] for j in nb) / len(nb)
            az = sum(pts[j][1] for j in nb) / len(nb)
            new[i] = (pts[i][0] + 0.5 * (ax - pts[i][0]), pts[i][1] + 0.5 * (az - pts[i][1]))
        pts = new
    return pts


def fill_single(comp, rings=0, respect_segments=True, density=None):
    """Remplit une forme fermée seule (sans forme intérieure) en quads."""
    data = comp.get("data") or {}
    outer = _prepare([tuple(p) for p in comp["points"]])
    if len(outer) < 3:
        raise FillError("The shape needs at least 3 points")
    keep_all = comp.get("type") in ("trace", "rect", "path") or bool(data.get("bevel"))
    respected = respect_segments and comp.get("type") in SEGMENTED + DRAWN_CURVES   # v0.41.4: a Pen's points too
    src = _prepare(_curve_of(comp))
    corners = find_corners(src)
    if keep_all:
        src, corners = outer, list(range(len(outer)))
    area = abs(signed_area(src))
    perim = _arc_positions(src)[-1]
    if area < 1e-12:
        raise FillError("The shape has no area")
    if respected:
        n = len(outer)
        if n % 2:
            raise FillError("A single shape with %d segments cannot close in quads: give it an even "
                            "count (%d or %d), or turn off \"Keep segments\"" % (n, n - 1, n + 1))
    else:
        base = density or max(8, int(round(perim / (math.sqrt(area) / 4.0))))
        if comp.get("type") in DRAWN_CURVES and not density:
            # v0.28.1: a Draw Curve keeps at least as many border points as its
            # drawn line, so the mesh edge stays on the curve (it cut across before).
            base = max(base, len(outer))
        n = max(base, len(corners))
        n = _round_to_multiple(n, [k for k in (len(corners),) if 2 <= k <= 8])
        if not density:
            tol = 0.02 * math.sqrt(area)
            while n < 400 and _deviation(src, n, corners) > tol:
                n += max(2, n // 8)
        n += n % 2
    c, u, v, eu, ev = _frame_of(src, corners)
    if len(corners) < 3 and abs(eu / max(ev, 1e-12) - 1.0) < 0.1:
        # Round shape (circle): no main axis; the core faces the first point,
        # so its corners fall on outline points and the fill stays symmetric.
        p0 = outer[0]
        ang = math.atan2(p0[1] - c[1], p0[0] - c[0])
        u = (math.cos(ang), math.sin(ang))
        v = (-u[1], u[0])
        eu = ev = max(eu, ev)
    half = n // 2
    if half < 2:
        raise FillError("Not enough points to fill the shape")
    ratio = eu / max(ev, 1e-12)
    a = min(half - 1, max(1, int(round(half * ratio / (1.0 + ratio)))))
    b = half - a
    outer_pts = outer if respected else resample_loop(
        src[corners[0]:] + src[:corners[0]] if corners else src, n,
        [(k - corners[0]) % len(src) for k in corners] if corners else ())
    best = None
    for scale in (0.5, 0.4, 0.3, 0.2, 0.12):
        # Cœur aux proportions des quads du bord : côtés a et b dans le rapport de la forme.
        hu, hv = eu * scale, ev * scale
        grid, ring = _core(c, u, v, hu, hv, a, b)
        inner = [grid[i][j] for i, j in ring]
        if not all(point_in_polygon(p, src) for p in inner):
            continue
        try:
            res = bridge(outer_pts, inner, rings=rings, respect_inner=True, respect_outer=True,
                         inner_keep_all=True, outer_keep_all=True)
        except FillError:
            continue
        verts = list(res.vertices)
        faces = list(res.faces)
        nb = len(verts)
        last = {(round(p[0], 9), round(p[1], 9)): nb - n + k for k, p in enumerate(verts[nb - n:])}
        index = {}
        for (i, j), p in zip(ring, inner):
            index[(i, j)] = last.get((round(p[0], 9), round(p[1], 9)))
        if any(x is None for x in index.values()):
            continue
        for i in range(1, a):
            for j in range(1, b):
                index[(i, j)] = len(verts)
                verts.append(grid[i][j])
        ref = face_area(verts, faces[0]) > 0
        for i in range(a):
            for j in range(b):
                f = (index[(i, j)], index[(i + 1, j)], index[(i + 1, j + 1)], index[(i, j + 1)])
                faces.append(f if (face_area(verts, f) > 0) == ref else tuple(reversed(f)))
        fixed = set(range(len(outer_pts)))
        for iters in (0, 15, 60):
            pts = _relax(verts, faces, fixed, iters) if iters else verts
            # rings = rangées du pont seulement (le réglage Rings) ; le cœur a x b à part.
            cand = FillResult(pts, faces, n, res.rings,
                              {"corners": len(corners), "core": [a, b], "core_scale": scale, "smooth": iters,
                               "single": True})
            q = quality(cand)
            q["outside"] = sum(1 for p in pts[len(outer_pts):] if not point_in_polygon(p, src))
            score = (q["flipped"] + q["outside"], -(q["min_angle"] - 0.5 * q["mean_dev"]))
            if best is None or score < best[0]:
                cand.info.update(q)
                best = (score, cand)
    if best is None or best[1].info["flipped"] or best[1].info["outside"]:
        why = ("%d flipped quads, %d points outside" % (best[1].info["flipped"], best[1].info["outside"])
               if best else "no room for a centre patch")
        raise FillError("No clean fill found for this single shape (%s): shape too irregular for this "
                        "algorithm" % why)
    res = best[1]
    res.info.update({"outer": comp.get("id"), "inner": None, "respect_segments": respect_segments})
    return res


# ------------------------------------------------------------ lignes guides
# Les lignes guides ne sont pas des bords : elles orientent le maillage.
#   * une ligne guide FERMÉE entre le contour et la forme intérieure devient
#     une boucle d'arêtes imposée (le pont est coupé en bandes) ;
#   * une ligne guide OUVERTE qui relie le contour à la forme intérieure
#     devient une colonne d'arêtes imposée (un « rayon » suit la ligne).
# Toutes les boucles reçoivent le même nombre de points, et entre deux lignes
# guides ouvertes chaque boucle reçoit le même nombre de segments : les rayons
# tombent donc exactement sur les guides.

def _path_acc(path):
    acc = [0.0]
    for i in range(1, len(path)):
        acc.append(acc[-1] + dist(path[i - 1], path[i]))
    return acc


def _path_at(path, acc, s):
    if s <= 0:
        return path[0]
    if s >= acc[-1]:
        return path[-1]
    for i in range(1, len(path)):
        if acc[i] >= s:
            span = acc[i] - acc[i - 1]
            t = 0.0 if span < 1e-12 else (s - acc[i - 1]) / span
            a, b = path[i - 1], path[i]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return path[-1]


def _sub_path(path, s0, s1):
    acc = _path_acc(path)
    out = [_path_at(path, acc, s0)]
    out += [path[i] for i in range(len(path)) if s0 + 1e-9 < acc[i] < s1 - 1e-9]
    out.append(_path_at(path, acc, s1))
    return out


def _poly_dist(p, loop):
    return min(_seg_dist(p, loop[i], loop[(i + 1) % len(loop)]) for i in range(len(loop)))


def _project(p, loop):
    best = None
    for i in range(len(loop)):
        a, b = loop[i], loop[(i + 1) % len(loop)]
        ab = (b[0] - a[0], b[1] - a[1])
        l2 = ab[0] ** 2 + ab[1] ** 2
        t = 0.0 if l2 < 1e-24 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
        q = (a[0] + ab[0] * t, a[1] + ab[1] * t)
        d = dist(p, q)
        if best is None or d < best[0]:
            best = (d, q)
    return best[1]


def _crossings(path, loop):
    """Croisements d'une polyligne ouverte avec une boucle : [(abscisse, point)]."""
    out = []
    s0 = 0.0
    for i in range(len(path) - 1):
        a, b = path[i], path[i + 1]
        d = (b[0] - a[0], b[1] - a[1])
        seg = math.hypot(*d)
        for j in range(len(loop)):
            c, c2 = loop[j], loop[(j + 1) % len(loop)]
            e = (c2[0] - c[0], c2[1] - c[1])
            den = d[0] * e[1] - d[1] * e[0]
            if abs(den) < 1e-15:
                continue
            w = (c[0] - a[0], c[1] - a[1])
            t = (w[0] * e[1] - w[1] * e[0]) / den
            u = (w[0] * d[1] - w[1] * d[0]) / den
            if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
                t = max(0.0, min(1.0, t))
                out.append((s0 + t * seg, (a[0] + d[0] * t, a[1] + d[1] * t)))
        s0 += seg
    out.sort()
    merged = []
    for h in out:  # un croisement sur un sommet de la boucle compte une fois
        if not merged or h[0] - merged[-1][0] > 1e-9:
            merged.append(h)
    return merged


def _spoke_anchors(path, loops, tol):
    """Oriente la ligne guide de l'extérieur vers l'intérieur et trouve où elle
    touche chaque boucle. Renvoie (path, abscisses, points)."""
    if _poly_dist(path[0], loops[0]["src"]) > _poly_dist(path[-1], loops[0]["src"]):
        path = path[::-1]
    total = _path_acc(path)[-1]
    params, points = [], []
    prev = None
    last = len(loops) - 1
    for b, L in enumerate(loops):
        src = L["src"]
        hits = [h for h in _crossings(path, src) if prev is None or h[0] > prev + 1e-9]
        if b == last and not hits and _poly_dist(path[-1], src) <= tol:
            hit = (total, _project(path[-1], src))
        elif b == 0 and _poly_dist(path[0], src) <= tol and (not hits or hits[0][0] > tol):
            hit = (0.0, _project(path[0], src))
        elif hits:
            hit = hits[0]
        else:
            what = "the outer outline" if b == 0 else (
                "the inner shape" if b == last else "a closed guide line")
            raise FillError("An open guide line must link the outer outline to the inner "
                            "shape: it does not touch %s" % what)
        prev = hit[0]
        params.append(hit[0])
        points.append(hit[1])
    return path, params, points


def _insert(loop, p, eps):
    """Ajoute p (posé sur la boucle) comme sommet. Renvoie (boucle, point gardé)."""
    for q in loop:
        if dist(p, q) <= eps:
            return loop, q
    best = min(range(len(loop)), key=lambda i: _seg_dist(p, loop[i], loop[(i + 1) % len(loop)]))
    p = tuple(p)
    return loop[:best + 1] + [p] + loop[best + 1:], p


def _split_counts(lengths, n, mins):
    n = max(n, sum(mins))
    total = sum(lengths) or 1.0
    raw = [n * L / total for L in lengths]
    counts = [max(mn, int(math.floor(r))) for r, mn in zip(raw, mins)]
    order = sorted(range(len(raw)), key=lambda k: raw[k] - math.floor(raw[k]), reverse=True)
    k = 0
    while sum(counts) < n:
        counts[order[k % len(order)]] += 1
        k += 1
    while sum(counts) > n:
        movable = [q for q in range(len(counts)) if counts[q] > mins[q]]
        big = max(movable, key=lambda q: counts[q] - raw[q])
        counts[big] -= 1
    return counts


def _resample_open(path, count, corner_pos):
    """count segments sur une polyligne ouverte, coins intérieurs gardés : count + 1 points."""
    cuts = [0] + sorted(corner_pos) + [len(path) - 1]
    subs = [path[cuts[i]:cuts[i + 1] + 1] for i in range(len(cuts) - 1)]
    lengths = [_path_acc(s)[-1] for s in subs]
    counts = _split_counts(lengths, count, [1] * len(subs))
    out = [path[0]]
    for s, c in zip(subs, counts):
        out.extend(_along(s, c)[1:])
    return out


def _walk(loop, a, b):
    """Sommets de a à b en avançant (b == a : tour complet)."""
    m = len(loop)
    out = [loop[a]]
    i = a
    while True:
        i = (i + 1) % m
        out.append(loop[i])
        if i == b:
            return out


def _free_n(srcs, corners, density):
    outer, inner = srcs[0], srcs[-1]
    p_mean = (_arc_positions(outer)[-1] + _arc_positions(inner)[-1]) / 2.0
    band = max(abs(signed_area(outer)) - abs(signed_area(inner)), 1e-9)
    base = density or max(8, int(round(2.5 * p_mean * p_mean / band)))
    n = max([base] + [_needed(s, c, _arc_positions(s)[-1] / float(base)) for s, c in zip(srcs, corners)])
    n = _round_to_multiple(n, [len(c) for c in corners if len(c) <= 8])
    if not density:
        tol = 0.08 * band / p_mean
        most = max(len(c) for c in corners)
        while n < 400 and any(_deviation(s, n, c) > tol for s, c in zip(srcs, corners)):
            # Contour très découpé (dents) : on essaie d'abord un point par coin.
            n = most if n < most else n + max(1, n // 8)
    return max(n, max(len(c) for c in corners), 3)


def _fit_ends(path, a, b):
    """Recale une portion de ligne guide sur ses extrémités réelles (sommet gardé
    d'un cercle respecté, par ex.) en répartissant le décalage tout du long."""
    acc = _path_acc(path)
    total = acc[-1] or 1.0
    d0 = (a[0] - path[0][0], a[1] - path[0][1])
    d1 = (b[0] - path[-1][0], b[1] - path[-1][1])
    out = []
    for p, s in zip(path, acc):
        w = s / total
        out.append((p[0] + (1 - w) * d0[0] + w * d1[0], p[1] + (1 - w) * d0[1] + w * d1[1]))
    out[0], out[-1] = a, b
    return out


def _guided_grid(rows, bands, subs, cols, n, smooth_iters):
    grid = [list(rows[0])]
    fixed_rows = {0}
    m = len(cols)
    ends = cols[1:] + [n]
    for b in range(len(rows) - 1):
        A, B = rows[b], rows[b + 1]
        R = bands[b]
        accs = [_path_acc(s) for s in subs[b]]
        for r in range(1, R + 1):
            if r == R:
                grid.append(list(B))
                fixed_rows.add(len(grid) - 1)
                continue
            t = r / float(R)
            lin = [(A[i][0] + (B[i][0] - A[i][0]) * t, A[i][1] + (B[i][1] - A[i][1]) * t) for i in range(n)]
            if not m:
                grid.append(lin)
                continue
            # Patch de Coons : les colonnes guides suivent leur ligne, les autres
            # reçoivent un mélange des déplacements des deux guides voisins.
            D = []
            for k in range(m):
                S = _path_at(subs[b][k], accs[k], t * accs[k][-1])
                c = lin[cols[k]]
                D.append((S[0] - c[0], S[1] - c[1]))
            row = []
            k = 0
            for i in range(n):
                while k + 1 < m and cols[k + 1] <= i:
                    k += 1
                w = (i - cols[k]) / float(ends[k] - cols[k])
                d0, d1 = D[k], D[(k + 1) % m]
                row.append((lin[i][0] + (1 - w) * d0[0] + w * d1[0],
                            lin[i][1] + (1 - w) * d0[1] + w * d1[1]))
            grid.append(row)
    col_set = set(cols)
    total = len(grid) - 1
    for _ in range(smooth_iters):
        new = [row[:] for row in grid]
        for r in range(1, total):
            if r in fixed_rows:
                continue
            for i in range(n):
                if i in col_set:
                    continue
                nb = (grid[r - 1][i], grid[r + 1][i], grid[r][i - 1], grid[r][(i + 1) % n])
                ax = sum(p[0] for p in nb) / 4.0
                az = sum(p[1] for p in nb) / 4.0
                p = grid[r][i]
                new[r][i] = (p[0] + 0.5 * (ax - p[0]), p[1] + 0.5 * (az - p[1]))
        grid = new
    verts = [p for row in grid for p in row]
    faces = []
    for r in range(total):
        for i in range(n):
            j = (i + 1) % n
            faces.append((r * n + i, r * n + j, (r + 1) * n + j, (r + 1) * n + i))
    return verts, faces


def _band_rings(rows, rings):
    gaps = [sum(dist(rows[b][i], rows[b + 1][i]) for i in range(len(rows[0])))
            for b in range(len(rows) - 1)]
    if rings <= 0:
        return [_auto_rings(rows[b], rows[b + 1]) for b in range(len(rows) - 1)]
    rings = max(rings, len(gaps))
    return _split_counts(gaps, rings, [1] * len(gaps))


def bridge_guided(loops, spokes, rings=0, density=None):
    """Pont entre plusieurs boucles imbriquées, guidé par des lignes ouvertes.

    loops : de l'extérieur vers l'intérieur, dicts {pts, src, corners, fixed} ;
      fixed : points de l'artiste gardés tels quels (mode « respecter ») ;
      src / corners : courbe fine et indices des coins gardés sinon.
    spokes : polylignes ouvertes reliant le contour à la forme intérieure.
    rings : nombre total d'anneaux (0 = automatique), réparti entre les bandes.
    """
    loops = [dict(L) for L in loops]
    outer_src, inner_src = loops[0]["src"], loops[-1]["src"]
    p_mean = (_arc_positions(outer_src)[-1] + _arc_positions(inner_src)[-1]) / 2.0
    band = max(abs(signed_area(outer_src)) - abs(signed_area(inner_src)), 1e-9)
    tol = 0.5 * band / p_mean
    xs = [p[0] for p in outer_src]
    zs = [p[1] for p in outer_src]
    eps = 1e-6 * max(max(xs) - min(xs), max(zs) - min(zs), 1e-9)

    sp_data = []
    for path in spokes:
        path, params, pts = _spoke_anchors([tuple(p) for p in path], loops, tol)
        sp_data.append({"path": path, "params": params, "pts": pts})
    m = len(sp_data)

    # Ancrages : sommet le plus proche sur une boucle imposée, sommet ajouté sinon.
    for b, L in enumerate(loops):
        if L["fixed"]:
            L["work"] = list(L["pts"])
            L["feat"] = list(range(len(L["work"])))
            idx = []
            for s in sp_data:
                k = min(range(len(L["work"])), key=lambda i: dist(L["work"][i], s["pts"][b]))
                s["pts"][b] = L["work"][k]
                idx.append(k)
            L["anchor"] = idx
        else:
            work = [tuple(p) for p in L["src"]]
            corner_pts = [work[c] for c in L["corners"]]
            kept = []
            for s in sp_data:
                work, q = _insert(work, s["pts"][b], eps)
                s["pts"][b] = q
                kept.append(q)
            L["work"] = work
            L["anchor"] = [work.index(q) for q in kept]
            L["corner_idx"] = sorted({work.index(c) for c in corner_pts})
            L["feat"] = sorted(set(L["corner_idx"]) | set(L["anchor"]))

    fixed = [L for L in loops if L["fixed"]]
    if m:
        # Même ordre des lignes guides sur toutes les boucles (sinon elles se croisent).
        acc0 = _arc_positions(loops[0]["work"])
        order = sorted(range(m), key=lambda k: acc0[loops[0]["anchor"][k]])
        sp_data = [sp_data[k] for k in order]
        for L in loops:
            L["anchor"] = [L["anchor"][k] for k in order]
            acc = _arc_positions(L["work"])
            tot = acc[-1]
            pos = [(acc[i] - acc[L["anchor"][0]]) % tot for i in L["anchor"]]
            if any(pos[k + 1] <= pos[k] + 1e-12 for k in range(m - 1)):
                raise FillError("Guide lines cross or touch the same point twice: "
                                "they must keep the same order from one loop to the other")
        # Segments par portion (entre deux lignes guides voisines).
        mins = [1] * m
        for L in loops:
            if L["fixed"]:
                continue
            ln = len(L["work"])
            cset = set(L["corner_idx"]) - set(L["anchor"])
            for k in range(m):
                a = L["anchor"][k]
                inside = len([i for i in _walk(list(range(ln)), a, L["anchor"][(k + 1) % m])[1:-1]
                              if i in cset])
                mins[k] = max(mins[k], inside + 1)
        counts = None
        for L in fixed:
            ln = len(L["work"])
            c = [((L["anchor"][(k + 1) % m] - L["anchor"][k]) % ln) or ln for k in range(m)]
            if counts is not None and c != counts:
                raise FillError("Between the guide lines, the two shapes do not have the same number "
                                "of segments: turn off \"Keep segments\"")
            counts = c
        if counts is not None:
            for k in range(m):
                if counts[k] < mins[k]:
                    raise FillError("Between two guide lines, the segmented shape has only %d segments "
                                    "but the outline needs %d points: raise its segments or "
                                    "turn off \"Keep segments\"" % (counts[k], mins[k]))
        else:
            n = _free_n([L["src"] for L in loops], [L["corners"] for L in loops], density)
            lengths = []
            for k in range(m):
                tot = 0.0
                for L in loops:
                    acc = _arc_positions(L["work"])
                    a, b2 = acc[L["anchor"][k]], acc[L["anchor"][(k + 1) % m]]
                    tot += ((b2 - a) % acc[-1]) or acc[-1]
                lengths.append(tot)
            counts = _split_counts(lengths, n, mins)
        n = sum(counts)
        cols = [sum(counts[:k]) for k in range(m)]
        rows = []
        for L in loops:
            work, idx = L["work"], L["anchor"]
            if L["fixed"]:
                rows.append(work[idx[0]:] + work[:idx[0]])
                continue
            cset = set(L["corner_idx"])
            row = []
            for k in range(m):
                ids = _walk(list(range(len(work))), idx[k], idx[(k + 1) % m])
                path = [work[i] for i in ids]
                cpos = [j for j in range(1, len(ids) - 1) if ids[j] in cset]
                row.extend(_resample_open(path, counts[k], cpos)[:-1])
            rows.append(row)
    else:
        sizes = {len(L["pts"]) for L in fixed}
        if len(sizes) > 1:
            raise FillError("The two shapes have different segment counts (%s): match them, "
                            "or turn off \"Keep segments\"" % " and ".join(str(s) for s in sorted(sizes)))
        need = max([len(L["corners"]) for L in loops if not L["fixed"]] + [0])
        if sizes:
            n = sizes.pop()
            if n < need:
                raise FillError("The circle has %d segments but a loop needs %d points (corners): "
                                "raise its segments or turn off \"Keep segments\"" % (n, need))
        else:
            n = _free_n([L["src"] for L in loops], [L["corners"] for L in loops], density)
        cols = []
        rows = []
        for L in loops:
            if L["fixed"]:
                row = list(L["work"])
            else:
                src, cs = L["work"], L["corner_idx"]
                if cs:
                    src = src[cs[0]:] + src[:cs[0]]
                    cs = [(c - cs[0]) % len(src) for c in cs]
                    L["work"], L["corner_idx"], L["feat"] = src, cs, cs
                row = resample_loop(src, n, cs)
            if rows:
                row = _best_shift(rows[-1], row)
            rows.append(row)

    centre = _centroid(inner_src)
    last = len(loops) - 1
    best = None
    for blend in (0.0, 0.3, 0.6, 0.9):
        cur = [list(r) for r in rows]
        for b in range(last):
            if not loops[b]["fixed"]:
                cur[b] = _toward(loops[b]["work"], loops[b]["feat"], centre, cur[last], cur[b], blend)
        if not loops[last]["fixed"]:
            cur[last] = _toward(loops[last]["work"], loops[last]["feat"], centre, cur[0], cur[last], blend)
        subs = []
        for b in range(last):
            subs.append([_fit_ends(_sub_path(s["path"], s["params"][b], s["params"][b + 1]),
                                   cur[b][cols[k]], cur[b + 1][cols[k]]) for k, s in enumerate(sp_data)])
        bands = _band_rings(cur, rings)
        for smooth in (0, 12, 40, 200):
            if smooth and max(bands) < 2:
                continue
            verts, faces = _guided_grid(cur, bands, subs, cols, n, smooth)
            res = FillResult(verts, faces, n, sum(bands),
                             {"blend": blend, "smooth": smooth, "bands": bands,
                              "guides_open": m, "guides_closed": len(loops) - 2,
                              "row_starts": [sum(bands[:b]) * n for b in range(len(loops))]})
            q = quality(res, outer_src, inner_src)
            score = (q["flipped"] + q["outside"], -(q["min_angle"] - 0.5 * q["mean_dev"]))
            if best is None or score < best[0]:
                res.info.update(q)
                best = (score, res)
    return best[1]
