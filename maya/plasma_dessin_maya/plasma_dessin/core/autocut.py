"""Coupes automatiques d'une forme seule concave (v0.39.4).

Romain, 7 déc 2026 6 h 39 : « Les Fill ne fonctionnent jamais » (plaque de
mâchoire de la tête, Draw Curve fermée en Pen : « No clean fill found for this
single shape »). Le Fill d'une forme seule pose un cœur rectangulaire et le
relie au contour : une forme en V, en L, à encoche n'a pas de place pour lui.

Ici, comme on le ferait à la main : depuis chaque coin rentrant, un trait
droit coupe la forme jusqu'au bord d'en face (dans le prolongement d'un des
deux côtés du coin, ou sur sa bissectrice), posé sur un coin du bord quand il
en passe près. Les traits deviennent des lignes de force (lignes.fill_lines) :
chaque morceau est rempli en patch, le tout soudé. Plusieurs choix par coin :
le meilleur maillage gagne (pas de quad retourné, angles les plus droits).
"""
import itertools
import math
import time

from .fill import find_corners, point_in_polygon, signed_area

MAX_REFLEX = 5          # coins rentrants traités (au-delà : trop de combinaisons)
CORNER_SNAP = 0.18      # bout posé sur un coin du bord à moins de 18 % de la longueur
REFLEX_TURN = 25.0      # degrés : un coin rentrant tourne au moins de autant


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-12 else (0.0, 0.0)


def _clean(loop):
    out = []
    for p in loop:
        p = (float(p[0]), float(p[1]))
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > 1e-9:
            out.append(p)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= 1e-9:
        out.pop()
    return out


def _ray_hit(loop, o, d, skip):
    """Premier point du contour touché par le rayon o + t d (t > 0), hors des
    côtés `skip` ; (t, point, côté) ou None."""
    best = None
    n = len(loop)
    for i in range(n):
        if i in skip:
            continue
        a, b = loop[i], loop[(i + 1) % n]
        e = _sub(b, a)
        den = _cross(d, e)
        if abs(den) < 1e-12:
            continue
        w = _sub(a, o)
        t = _cross(w, e) / den
        s = _cross(w, d) / den
        if t > 1e-9 and -1e-9 <= s <= 1.0 + 1e-9 and (best is None or t < best[0]):
            best = (t, (o[0] + d[0] * t, o[1] + d[1] * t), i)
    return best


def reflex_corners(loop):
    """Indices des coins rentrants (le contour y tourne vers l'extérieur)."""
    ccw = signed_area(loop) > 0
    out = []
    n = len(loop)
    for i in find_corners(loop, REFLEX_TURN):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        turn = _cross(_sub(b, a), _sub(c, b))
        if (turn < 0) == ccw:
            out.append(i)
    # v0.41.13 (Romain, 7 déc 17 h 36, Pen avec un point arrondi rentrant : « le
    # fill path échoue ») : a rounded inner corner turns little at each point;
    # the run of points turning outwards counts as one corner, at its middle
    turns = []
    for i in range(n):
        a, b, c = loop[i - 1], loop[i], loop[(i + 1) % n]
        u, v = _sub(b, a), _sub(c, b)
        ang = math.degrees(math.atan2(_cross(u, v), u[0] * v[0] + u[1] * v[1]))
        turns.append(-ang if ccw else ang)          # > 0: turns outwards (reflex)
    if any(t <= 1.0 for t in turns):
        start = next(i for i in range(n) if turns[i] <= 1.0)
        run, total = [], 0.0
        for k in range(1, n + 1):
            i = (start + k) % n
            if turns[i] > 1.0:
                run.append(i)
                total += turns[i]
                continue
            if run and total >= REFLEX_TURN and not any(j in out for j in run):
                out.append(run[len(run) // 2])
            run, total = [], 0.0
    return out


def chords(loop, i):
    """Coupes possibles depuis le coin rentrant i : [(a, b)]."""
    n = len(loop)
    p = loop[i]
    a, c = loop[i - 1], loop[(i + 1) % n]
    d_in = _unit(_sub(p, a))          # prolonge le côté qui arrive
    d_out = _unit(_sub(p, c))         # prolonge le côté qui part (à rebours)
    bis = _unit((d_in[0] + d_out[0], d_in[1] + d_out[1]))
    corners = [loop[k] for k in find_corners(loop, 30.0)]
    out = []
    for d in (d_in, d_out, bis):
        if d == (0.0, 0.0):
            continue
        hit = _ray_hit(loop, p, d, skip={(i - 1) % n, i})
        if hit is None:
            continue
        t, q, _side = hit
        # sur un coin du bord quand il en passe près
        near = [k for k in corners if k != p and math.hypot(k[0] - q[0], k[1] - q[1]) < CORNER_SNAP * t]
        if near:
            k = min(near, key=lambda k: math.hypot(k[0] - q[0], k[1] - q[1]))
            mid = ((p[0] + k[0]) * 0.5, (p[1] + k[1]) * 0.5)
            if point_in_polygon(mid, loop):
                q = k
        if t > 1e-9:
            out.append((p, q))
    # mêmes coupes en double (bissectrice posée sur le même coin)
    uniq = []
    for ch in out:
        if not any(math.hypot(ch[1][0] - u[1][0], ch[1][1] - u[1][1]) < 1e-9 for u in uniq):
            uniq.append(ch)
    return uniq


def _crosses(c1, c2):
    (a, b), (p, q) = c1, c2
    d1, d2 = _sub(b, a), _sub(q, p)
    den = _cross(d1, d2)
    if abs(den) < 1e-12:
        return False
    w = _sub(p, a)
    t = _cross(w, d2) / den
    s = _cross(w, d1) / den
    return 1e-6 < t < 1 - 1e-6 and 1e-6 < s < 1 - 1e-6


def candidate_sets(loop, limit=400):
    """Jeux de coupes à essayer, les plus courts d'abord."""
    loop = _clean(loop)
    rx = reflex_corners(loop)[:MAX_REFLEX]
    if not rx:
        return []
    # a shallow corner may need no cut: "no cut" is a choice too
    per = [chords(loop, i) + [None] for i in rx]
    sets = []
    for combo in itertools.product(*per):
        combo = [c for c in combo if c is not None]
        if not combo or any(_crosses(x, y) for x, y in itertools.combinations(combo, 2)):
            continue
        sets.append(combo)
    sets.sort(key=lambda s: (len(s), sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in s)))
    return sets[:limit]


def fill_cut(comp, fill_lines, rings=0, respect_segments=True, density=None, support=0.0, budget=2.5):
    """Forme seule remplie après coupes depuis ses coins rentrants, ou None.
    budget: secondes au plus (les jeux les plus simples sont essayés d'abord)."""
    loop = [tuple(p) for p in comp["points"]]
    best = None
    t0 = time.time()
    for cuts in candidate_sets(loop):
        if best is not None and time.time() - t0 > budget:
            break
        lines = [{"id": None, "type": "line", "closed": False, "points": [list(a), list(b)], "data": {}}
                 for a, b in cuts]
        try:
            res, _why = fill_lines([comp] + lines, rings=rings, respect_segments=respect_segments,
                                   density=density, support=support)
        except Exception:  # noqa: BLE001 - un jeu de coupes qui ne se remplit pas : le suivant
            continue
        if res is None:
            continue
        info = res.info
        bad = int(info.get("flipped", 0) or 0) + int(info.get("outside", 0) or 0)
        score = (bad, -(float(info.get("min_angle", 0.0)) - 0.5 * float(info.get("mean_dev", 0.0))))
        if best is None or score < best[0]:
            best = (score, res, cuts)
    if best is None or best[0][0] > 0:
        return None
    res = best[1]
    res.info["auto_cuts"] = [[list(a), list(b)] for a, b in best[2]]
    return res
