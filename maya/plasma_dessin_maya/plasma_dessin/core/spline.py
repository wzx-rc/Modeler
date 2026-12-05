"""Courbe d'édition commune à Segment et Main levée : spline quadratique
définie par un polygone de contrôle [départ, Q1 ... Qn, arrivée].

  * n = 1 : une seule parabole départ -> Q1 -> arrivée (le segment cintré) ;
  * n > 1 : n portions quadratiques raccordées au milieu de deux points de
    contrôle voisins. La courbe est donc lisse par construction : aucun
    réglage de tangente ne peut créer d'angle.

C'est une B-spline quadratique : la courbe suit son polygone de contrôle,
qu'on affiche en pointillés et dont on saisit les sommets. Aucune dépendance
à Maya.
"""
import math

from .geometry import dist


def _span(ctrl, j):
    """Extrémités et point de contrôle de la portion j."""
    n = len(ctrl) - 2
    q = ctrl[j + 1]
    a = ctrl[0] if j == 0 else _mid(ctrl[j], ctrl[j + 1])
    b = ctrl[-1] if j == n - 1 else _mid(ctrl[j + 1], ctrl[j + 2])
    return a, q, b


def _mid(p, q):
    return ((p[0] + q[0]) * 0.5, (p[1] + q[1]) * 0.5)


def spans(ctrl):
    return len(ctrl) - 2


def point(ctrl, j, t):
    a, q, b = _span(ctrl, j)
    mt = 1.0 - t
    return (mt * mt * a[0] + 2 * mt * t * q[0] + t * t * b[0],
            mt * mt * a[1] + 2 * mt * t * q[1] + t * t * b[1])


def weights(n, j, t):
    """Poids de chaque point de contrôle (indices 0..n+1) en (j, t)."""
    w = {}
    mt = 1.0 - t
    wa, wq, wb = mt * mt, 2 * mt * t, t * t
    if j == 0:
        w[0] = w.get(0, 0) + wa
    else:
        w[j] = w.get(j, 0) + 0.5 * wa
        w[j + 1] = w.get(j + 1, 0) + 0.5 * wa
    w[j + 1] = w.get(j + 1, 0) + wq
    if j == n - 1:
        w[n + 1] = w.get(n + 1, 0) + wb
    else:
        w[j + 1] = w.get(j + 1, 0) + 0.5 * wb
        w[j + 2] = w.get(j + 2, 0) + 0.5 * wb
    return w


def sample(ctrl, steps=24):
    """Échantillons denses [(point, j, t)], extrémités incluses."""
    out = [(ctrl[0], 0, 0.0)]
    for j in range(spans(ctrl)):
        for k in range(1, steps + 1):
            t = k / float(steps)
            out.append((point(ctrl, j, t), j, t))
    out[-1] = (ctrl[-1], spans(ctrl) - 1, 1.0)
    return out


def polyline(ctrl, steps=24):
    return [s[0] for s in sample(ctrl, steps)]


def resample(ctrl, segments, steps=48):
    """N + 1 points également espacés le long de la courbe, extrémités exactes."""
    pts = polyline(ctrl, steps)
    acc = [0.0]
    for i in range(1, len(pts)):
        acc.append(acc[-1] + dist(pts[i - 1], pts[i]))
    total = acc[-1]
    out = [ctrl[0]]
    j = 1
    for k in range(1, segments):
        target = total * k / segments
        while j < len(acc) - 1 and acc[j] < target:
            j += 1
        span = acc[j] - acc[j - 1]
        t = 0.0 if span < 1e-12 else (target - acc[j - 1]) / span
        a, b = pts[j - 1], pts[j]
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    out.append(ctrl[-1])
    return out


def straight(a, b):
    return [a, _mid(a, b), b]


def drag_curve(origin, j, t, target):
    """Nouveau polygone pour que le point (j, t) de la courbe passe par `target`.

    On ne déplace que le point de contrôle de la portion saisie : la
    modification reste locale et la courbe reste lisse.
    """
    n = spans(origin)
    t = min(max(t, 0.05), 0.95)
    c = weights(n, j, t)[j + 1]
    p = point(origin, j, t)
    q = origin[j + 1]
    d = ((target[0] - p[0]) / c, (target[1] - p[1]) / c)
    ctrl = list(origin)
    ctrl[j + 1] = (q[0] + d[0], q[1] + d[1])
    return ctrl


def length(ctrl):
    pts = polyline(ctrl)
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


# ------------------------------------------------------------ vectorisation
def clean_stroke(points, min_step):
    """Retire les échantillons trop proches (souris immobile, doublons)."""
    out = [points[0]]
    for p in points[1:-1]:
        if dist(p, out[-1]) >= min_step:
            out.append(p)
    if len(points) > 1:
        if len(out) > 1 and dist(points[-1], out[-1]) < min_step:
            out[-1] = points[-1]
        else:
            out.append(points[-1])
    return out


def smooth_stroke(points, passes=2):
    """Moyenne glissante légère qui garde les extrémités : enlève le tremblement."""
    pts = list(points)
    for _ in range(passes):
        if len(pts) < 3:
            break
        pts = [pts[0]] + [
            ((pts[i - 1][0] + 2 * pts[i][0] + pts[i + 1][0]) / 4.0,
             (pts[i - 1][1] + 2 * pts[i][1] + pts[i + 1][1]) / 4.0)
            for i in range(1, len(pts) - 1)] + [pts[-1]]
    return pts


def _solve(m, rhs):
    """Élimination de Gauss avec pivot partiel (petits systèmes)."""
    n = len(m)
    a = [row[:] + [rhs[i]] for i, row in enumerate(m)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[piv][col]) < 1e-14:
            return None
        a[col], a[piv] = a[piv], a[col]
        for r in range(n):
            if r != col:
                f = a[r][col] / a[col][col]
                if f:
                    for k in range(col, n + 1):
                        a[r][k] -= f * a[col][k]
    return [a[i][n] / a[i][i] for i in range(n)]


def _params(points, n):
    acc = [0.0]
    for i in range(1, len(points)):
        acc.append(acc[-1] + dist(points[i - 1], points[i]))
    total = acc[-1] or 1.0
    out = []
    for s in acc:
        u = s / total * n
        j = min(int(u), n - 1)
        out.append((j, u - j))
    return out


def _fit_n(points, n, params, smooth):
    start, end = points[0], points[-1]
    size = n  # inconnues Q1..Qn (indices 1..n)
    mtx = [[0.0] * size for _ in range(size)]
    rx = [0.0] * size
    rz = [0.0] * size
    for p, (j, t) in zip(points, params):
        w = weights(n, j, t)
        fx = p[0] - w.get(0, 0) * start[0] - w.get(n + 1, 0) * end[0]
        fz = p[1] - w.get(0, 0) * start[1] - w.get(n + 1, 0) * end[1]
        free = [(k - 1, v) for k, v in w.items() if 1 <= k <= n]
        for a, va in free:
            rx[a] += va * fx
            rz[a] += va * fz
            for b, vb in free:
                mtx[a][b] += va * vb
    # Lissage léger : pénalise les différences secondes du polygone de contrôle.
    full = [start] + [None] * n + [end]
    for k in range(1, n + 1):
        for (a, b, c) in ((k - 1, k, k + 1),):
            # (Pa - 2Pb + Pc) : on ne garde que les termes inconnus.
            coeffs = {a: 1.0, b: -2.0, c: 1.0}
            known_x = sum(v * full[i][0] for i, v in coeffs.items() if full[i] is not None)
            known_z = sum(v * full[i][1] for i, v in coeffs.items() if full[i] is not None)
            free = [(i - 1, v) for i, v in coeffs.items() if full[i] is None]
            for i1, v1 in free:
                rx[i1] -= smooth * v1 * known_x
                rz[i1] -= smooth * v1 * known_z
                for i2, v2 in free:
                    mtx[i1][i2] += smooth * v1 * v2
    xs = _solve(mtx, rx)
    zs = _solve(mtx, rz)
    if xs is None or zs is None:
        return None
    return [start] + list(zip(xs, zs)) + [end]


def _np():
    try:
        import numpy
        return numpy
    except ImportError:          # Maya without numpy: the plain loops below
        return None


def _distances(points, dense_pts):
    """Rows of distances from each point to every dense sample (lists of
    floats), computed at once with numpy; None without numpy."""
    np = _np()
    if np is None:
        return None
    p = np.asarray(points, float)
    q = np.asarray(dense_pts, float)
    return np.hypot(p[:, None, 0] - q[None, :, 0], p[:, None, 1] - q[None, :, 1])


def _reparam(ctrl, points, steps=32):
    """Parameter (j, t) of each stroke point: the nearest dense sample, searched
    forward from the previous one (the stroke runs along the curve).

    The distances come from one numpy operation; the forward search is the
    same walk as before, over plain floats (v0.18.2: 1.4 M distance calls for
    a 241-point stroke, most of the 1.4 s of the release of a freehand)."""
    dense = sample(ctrl, steps)
    rows = _distances(points, [d[0] for d in dense])
    out = []
    last = 0
    m = len(dense)
    for r, p in enumerate(points):
        row = rows[r].tolist() if rows is not None else None
        best, bi = None, last
        lo = max(0, last - steps)
        for i in range(lo, m):
            d = row[i] if row is not None else dist(dense[i][0], p)
            if best is None or d < best:
                best, bi = d, i
            elif i > bi + 2 * steps:
                break
        last = bi
        out.append((dense[bi][1], dense[bi][2]))
    return out


def max_error(ctrl, points, steps=32):
    dense = polyline(ctrl, steps)
    rows = _distances(points, dense)
    if rows is not None:
        return float(rows.min(axis=1).max()) if len(points) else 0.0
    worst = 0.0
    for p in points:
        worst = max(worst, min(dist(p, q) for q in dense))
    return worst


def fit_stroke(points, tolerance, max_controls=40):
    """Trait brut -> polygone de contrôle avec le moins de points possible."""
    d = clean_stroke(points, tolerance * 0.25)
    if len(d) < 2 or sum(dist(d[i], d[i + 1]) for i in range(len(d) - 1)) < 1e-9:
        return None
    d = smooth_stroke(d)
    lo = [min(p[i] for p in d) for i in (0, 1)]
    hi = [max(p[i] for p in d) for i in (0, 1)]
    span = math.hypot(hi[0] - lo[0], hi[1] - lo[1])
    # A control point far outside the stroke: a fit that ran wild (a stroke
    # that folds back on itself, seen from another axis than the one drawn in).
    reach = 0.25 * span + tolerance

    def tame(ctrl):
        return all(lo[i] - reach <= c[i] <= hi[i] + reach for c in ctrl for i in (0, 1))

    best, best_err = None, None
    wild, wild_err = None, None
    for n in range(1, max_controls + 1):
        if n * 2 > len(d) + 2:
            break
        params = _params(d, n)
        ctrl = None
        for _ in range(3):
            ctrl = _fit_n(d, n, params, smooth=1e-3 * len(d) / n)
            if ctrl is None:
                break
            params = _reparam(ctrl, d)
        if ctrl is None:
            continue
        err = max_error(ctrl, d)
        if not tame(ctrl):
            if wild_err is None or err < wild_err:
                wild, wild_err = ctrl, err
            continue
        if err <= tolerance or span < tolerance:
            return ctrl
        # Tolerance never met: the closest curve tried, not the last one.
        if best_err is None or err < best_err:
            best, best_err = ctrl, err
    return best if best is not None else wild
