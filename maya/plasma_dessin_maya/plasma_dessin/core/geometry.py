"""Géométrie pure du dessin au sol (plan XZ, Y = 0).

Aucune dépendance à Maya : tout ce module se teste avec Python seul.
Un point du sol est un tuple (x, z).
"""
import math

EPS = 1e-9
# En dessous de cet angle entre le rayon et le sol, l'intersection devient
# instable (le point saute très loin pour un pixel de mouvement) : on refuse.
MIN_GRAZING_SIN = math.sin(math.radians(0.5))


def dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _clean(v):
    # Arrondi d'affichage pour éviter 0.30000000000000004 et -0.0.
    v = round(v, 10)
    return 0.0 if v == 0 else v


def snap_to_grid(p, step):
    """Accroche un point à la grille de pas `step` (unités de scène)."""
    if step <= 0:
        return (p[0], p[1])
    return (
        _clean(math.floor(p[0] / step + 0.5) * step),
        _clean(math.floor(p[1] / step + 0.5) * step),
    )


def ray_plane_y0(origin, direction, max_distance=None, allow_behind=False):
    """Intersection d'un rayon 3D avec le plan monde Y = 0.

    Renvoie (x, z), ou None si le rayon est parallèle (ou rasant), s'il
    s'éloigne du sol, ou si le point est au-delà de `max_distance`.
    """
    dx, dy, dz = direction
    length = math.sqrt(dx * dx + dy * dy + dz * dz)
    if length < EPS:
        return None
    if abs(dy) / length < MIN_GRAZING_SIN:
        return None
    t = -origin[1] / dy
    if t < 0 and not allow_behind:
        return None
    if max_distance is not None and abs(t) * length > max_distance:
        return None
    return (origin[0] + t * dx, origin[2] + t * dz)


def dist_point_segment(p, a, b):
    """Distance from p to the segment ab (2D)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll <= 1e-30 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    return math.hypot(a[0] + dx * t - p[0], a[1] + dy * t - p[1])


def circle_points(center, radius, phase, segments):
    """N points distincts d'un cercle, le premier à l'angle `phase`.

    La fermeture est implicite (du dernier point vers le premier) : aucun
    sommet n'est dupliqué.
    """
    cx, cz = center
    pts = []
    for i in range(segments):
        a = phase + 2.0 * math.pi * i / segments
        pts.append((cx + radius * math.cos(a), cz + radius * math.sin(a)))
    return pts


def phase_of(center, rim):
    return math.atan2(rim[1] - center[1], rim[0] - center[0])


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def segments_from_drag(n0, dx_px, px_per_segment, lo, hi):
    """Nombre de segments pour un geste Maj + bouton milieu.

    Calculé depuis le début du geste (pas de cumul de deltas flottants) :
    un segment par `px_per_segment` pixels horizontaux, tronqué vers zéro.
    """
    steps = int(dx_px / px_per_segment)
    return clamp(n0 + steps, lo, hi)


def fillet_corner(a, b, c, radius, segments, max_retrait=None):
    """Bevel d'un coin B entre les portions A-B et B-C (raccord de ligne au sol).

    Renvoie segments + 1 points de T1 (sur BA) à T2 (sur BC), ou [b] si le
    coin est plat, dégénéré ou le rayon nul. À segments = 1 : chanfrein droit.
    Le retrait depuis B vaut rayon / tan(θ/2), θ étant l'angle intérieur, et
    il est limité par `max_retrait` (en général la moitié des côtés voisins).
    """
    if radius <= 0 or segments < 1:
        return [b]
    u1 = (a[0] - b[0], a[1] - b[1])
    u2 = (c[0] - b[0], c[1] - b[1])
    l1, l2 = math.hypot(*u1), math.hypot(*u2)
    if l1 < EPS or l2 < EPS:
        return [b]
    u1 = (u1[0] / l1, u1[1] / l1)
    u2 = (u2[0] / l2, u2[1] / l2)
    cos_t = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
    theta = math.acos(cos_t)
    if theta < 1e-3 or abs(theta - math.pi) < 1e-3:
        return [b]
    retrait = radius / math.tan(theta / 2.0)
    limit = min(l1, l2) / 2.0 if max_retrait is None else max_retrait
    if retrait > limit:
        retrait = limit
        radius = retrait * math.tan(theta / 2.0)
    t1 = (b[0] + u1[0] * retrait, b[1] + u1[1] * retrait)
    t2 = (b[0] + u2[0] * retrait, b[1] + u2[1] * retrait)
    bis = (u1[0] + u2[0], u1[1] + u2[1])
    lb = math.hypot(*bis)
    bis = (bis[0] / lb, bis[1] / lb)
    h = radius / math.sin(theta / 2.0)
    center = (b[0] + bis[0] * h, b[1] + bis[1] * h)
    a1 = math.atan2(t1[1] - center[1], t1[0] - center[0])
    a2 = math.atan2(t2[1] - center[1], t2[0] - center[0])
    delta = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
    pts = [t1]
    for k in range(1, segments):
        ang = a1 + delta * k / segments
        pts.append((center[0] + radius * math.cos(ang), center[1] + radius * math.sin(ang)))
    pts.append(t2)
    return pts


def fillet_polygon(points, radius, segments, corners=None):
    """Bevel des coins d'un contour fermé. Renvoie la nouvelle boucle.

    corners : indices des coins à arrondir (tous par défaut).
    """
    n = len(points)
    which = set(range(n)) if corners is None else set(corners)
    out = []
    for i in range(n):
        a, b, c = points[i - 1], points[i], points[(i + 1) % n]
        arc = fillet_corner(a, b, c, radius, segments) if i in which else [b]
        for p in arc:
            if not out or dist(p, out[-1]) > 1e-9:
                out.append(p)
    if len(out) > 1 and dist(out[0], out[-1]) <= 1e-9:
        out.pop()
    return out


def arc_points(a, m, b, segments):
    """Arc de cercle de A à B qui passe par M : segments + 1 points, A et B
    exacts. Points alignés (ou confondus) : la droite A-B, découpée pareil."""
    n = max(1, int(segments))
    ax, az = a
    bx, bz = b
    mx, mz = m
    d = 2.0 * (ax * (mz - bz) + mx * (bz - az) + bx * (az - mz))
    chord = dist(a, b)
    if chord < EPS or abs(d) < 1e-9 * max(1.0, chord * chord):
        return [lerp(a, b, k / float(n)) for k in range(n + 1)]
    a2, m2, b2 = ax * ax + az * az, mx * mx + mz * mz, bx * bx + bz * bz
    cx = (a2 * (mz - bz) + m2 * (bz - az) + b2 * (az - mz)) / d
    cz = (a2 * (bx - mx) + m2 * (ax - bx) + b2 * (mx - ax)) / d
    r = math.hypot(ax - cx, az - cz)
    t0 = math.atan2(az - cz, ax - cx)
    tm = math.atan2(mz - cz, mx - cx)
    t1 = math.atan2(bz - cz, bx - cx)
    two_pi = 2.0 * math.pi
    sweep = (t1 - t0) % two_pi          # sens direct
    if (tm - t0) % two_pi > sweep:      # M n'est pas sur ce côté : sens inverse
        sweep -= two_pi
    pts = [a]
    for k in range(1, n):
        ang = t0 + sweep * k / n
        pts.append((cx + r * math.cos(ang), cz + r * math.sin(ang)))
    pts.append(b)
    return pts


def corner_angle(a, b, c):
    """Angle intérieur du coin B (radians), ou None si un côté est nul."""
    u1 = (a[0] - b[0], a[1] - b[1])
    u2 = (c[0] - b[0], c[1] - b[1])
    l1, l2 = math.hypot(*u1), math.hypot(*u2)
    if l1 < EPS or l2 < EPS:
        return None
    cos_t = max(-1.0, min(1.0, (u1[0] * u2[0] + u1[1] * u2[1]) / (l1 * l2)))
    return math.acos(cos_t)


def fillet_polyline(points, radii, segments, closed=False):
    """Bevel de certains coins d'une ligne (fillet de sommet, comme dans 3ds Max).

    radii : {indice du coin: rayon}. Les bouts d'une ligne ouverte ne sont pas
    des coins. Le retrait de chaque coin est limité à la moitié de ses côtés,
    pour que deux bevels voisins ne se chevauchent jamais."""
    n = len(points)
    out = []
    for i in range(n):
        b = points[i]
        r = float(radii.get(i, 0.0) or 0.0)
        is_corner = n >= 3 and (closed or 0 < i < n - 1)
        if r > 0 and is_corner:
            arc = fillet_corner(points[i - 1], b, points[(i + 1) % n], r, segments)
        else:
            arc = [b]
        for p in arc:
            if not out or dist(p, out[-1]) > 1e-9:
                out.append(p)
    if closed and len(out) > 1 and dist(out[0], out[-1]) <= 1e-9:
        out.pop()
    return out
