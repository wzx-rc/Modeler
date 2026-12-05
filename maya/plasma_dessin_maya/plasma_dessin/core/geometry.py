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
