"""Coupe du scan entre deux points, et rangées d'une bande posées d'après elle (v0.25.0).

Romain, 6 déc 2026 12 h 50 : « Se posera ensuite le souci de comment on retopo
le gros bevel ? Il va falloir développer un outil pour ça ». Le raccord entre
deux contours (Thickness) posait ses rangées à intervalle égal : aucune arête
au début ni à la fin de l'arrondi.

Ici, chaque colonne de la bande (d'un sommet du bord a au sommet du bord b) lit
la coupe du scan dans le plan qui passe par ces deux points : une ligne posée
sur le scan, et l'angle dont elle a tourné depuis le départ. Les endroits où
cet angle change d'allure (plat -> arrondi -> plat) deviennent des rangées,
l'arrondi reçoit ses segments, les parties plates sont partagées à la taille
des quads du bord.

Seuls des rayons courts sont lancés sur le scan (`ray_near`) : même code hors
Maya (TriangleSurface) et dans Maya (MayaMeshSurface).
"""
import math

from .surface import ray_near


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _len(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _len(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


def _in_plane(v, m):
    """v without its part along the plane's normal m, as a unit vector."""
    return _unit(_sub(v, _mul(m, _dot(v, m))))


SWEEP = [math.radians(a) for a in range(150, -151, -25)]


class Path:
    """Coupe du scan d'un point a à un point b : points, « haut » (normale de
    la coupe, vers l'extérieur), abscisse et angle tourné depuis le départ
    (degrés, positif quand la surface se referme : arrondi convexe)."""

    def __init__(self, pts, ups, turn):
        self.pts, self.ups = pts, ups
        self.s = [0.0]
        for i in range(1, len(pts)):
            self.s.append(self.s[-1] + _len(_sub(pts[i], pts[i - 1])))
        self.length = self.s[-1]
        self.turn = turn

    def at(self, s):
        """(point, up) at the abscissa s."""
        s = max(0.0, min(self.length, s))
        lo, hi = 0, len(self.s) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.s[mid] <= s:
                lo = mid
            else:
                hi = mid
        span = self.s[hi] - self.s[lo]
        f = 0.0 if span < 1e-12 else (s - self.s[lo]) / span
        p = _add(_mul(self.pts[lo], 1 - f), _mul(self.pts[hi], f))
        u = _unit(_add(_mul(self.ups[lo], 1 - f), _mul(self.ups[hi], f)))
        return p, u

    def turn_at(self, s):
        s = max(0.0, min(self.length, s))
        lo, hi = 0, len(self.s) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.s[mid] <= s:
                lo = mid
            else:
                hi = mid
        span = self.s[hi] - self.s[lo]
        f = 0.0 if span < 1e-12 else (s - self.s[lo]) / span
        return self.turn[lo] * (1 - f) + self.turn[hi] * f


def section(surface, a, b, tangent, outward, step, normal_a=None, normal_b=None, reach=None):
    """Coupe du scan de a à b dans le plan qui contient a, b et qui est
    perpendiculaire à `tangent` (le sens du bord). `outward` : vers où la
    matière n'est pas (départ de la marche quand a et b se font face).
    Rend un Path, ou None quand la coupe ne rejoint pas b."""
    chord = _sub(b, a)
    span = _len(chord)
    if span < 1e-9 or step <= 0:
        return None
    c = _mul(chord, 1.0 / span)
    m = _in_plane(tangent, c)                 # normal of the cutting plane
    if _len(m) < 0.5:
        m = _unit(_cross(c, outward))
        if _len(m) < 0.5:
            return None
    o = _unit(_cross(m, c))
    if _dot(o, outward) < 0:
        o = _mul(o, -1.0)
    reach = reach if reach is not None else 4.0 * step

    def foot(p, nrm):
        """The scan under p (p floats above it by the offset): looked for along
        its normal kept in the plane, on the side where the scan is nearest."""
        for up in (_in_plane(nrm, m) if nrm is not None else None, o):
            if up is None or _len(up) < 0.5:
                continue
            below = ray_near(surface, p, _mul(up, -1.0), reach)
            above = ray_near(surface, p, up, reach)
            if below is not None and (above is None or _len(_sub(below[0], p)) <= _len(_sub(above[0], p))):
                return below[0], up
            if above is not None:
                return above[0], _mul(up, -1.0)
            hit = ray_near(surface, _add(p, _mul(up, reach)), _mul(up, -1.0), 2.0 * reach)
            if hit is not None:
                return hit[0], up
        return None, None

    p, up0 = foot(a, normal_a)
    end, up1 = foot(b, normal_b)
    if p is None or end is None:
        return None
    # way of travel: across the normal, toward b; straight out when b is right behind a
    d = _in_plane(_sub(c, _mul(up0, _dot(c, up0))), m)
    if _len(d) < 0.5 or abs(_dot(d, c)) < 0.2:
        d = _in_plane(_sub(o, _mul(up0, _dot(o, up0))), m)
        if _len(d) < 0.5:
            return None
    elif _dot(d, c) < 0:
        d = _mul(d, -1.0)
    sign = 1.0 if _dot(_cross(m, d), up0) > 0 else -1.0
    d0 = d

    def up_of(direction):
        return _mul(_cross(m, direction), sign)

    pts, dirs = [p], []
    walked, limit = 0.0, 4.0 * span + 60.0 * step
    best = (_len(_sub(p, end)), 0)
    while walked < limit:
        u = up_of(d)
        nxt = None
        # the scan straight ahead, then all around when it turns sharply
        e = 0.75 * step
        hit = ray_near(surface, _add(_add(p, _mul(d, step)), _mul(u, e)), _mul(u, -1.0), 2.0 * e)
        if hit is not None:
            nxt = hit[0]
        else:
            prev = None
            for ang in SWEEP:
                q = _add(p, _add(_mul(d, step * math.cos(ang)), _mul(u, step * math.sin(ang))))
                if prev is not None:
                    seg = _sub(q, prev)
                    ln = _len(seg)
                    hit = ray_near(surface, prev, _mul(seg, 1.0 / ln), ln)
                    if hit is not None:
                        nxt = hit[0]
                        break
                prev = q
        if nxt is None:
            break
        mv = _sub(nxt, p)
        mv = _sub(mv, _mul(m, _dot(mv, m)))       # stays in the plane
        ln = _len(mv)
        if ln < 1e-9:
            break
        d = _mul(mv, 1.0 / ln)
        p = _add(p, mv)
        walked += ln
        pts.append(p)
        dirs.append(d)
        gap = _len(_sub(p, end))
        if gap < best[0]:
            best = (gap, len(pts) - 1)
        if gap < 1.2 * step:
            break
    if best[0] > 4.0 * step or best[1] < 1:
        return None
    pts = pts[:best[1] + 1]
    dirs = dirs[:best[1]]
    if _len(_sub(pts[-1], end)) > 1e-9:
        mv = _sub(end, pts[-1])
        pts.append(end)
        dirs.append(_unit(mv) if _len(mv) > 0.3 * step else dirs[-1])
    # angle turned at every point: the mean of the segments on each side.
    # It starts at 0 on the way across the normal at a (the first step may
    # already be on the rounding) and ends on the way across the normal at b.
    seg_turn = [-math.degrees(math.atan2(_dot(dirs[0], up_of(d0)), _dot(dirs[0], d0)))]
    for i in range(1, len(dirs)):
        u = up_of(dirs[i - 1])
        seg_turn.append(seg_turn[-1] - math.degrees(math.atan2(_dot(dirs[i], u), _dot(dirs[i], dirs[i - 1]))))
    last = seg_turn[-1]
    if up1 is not None and _len(up1) > 0.5:
        d1 = _mul(_cross(m, up1), -sign)          # across the normal at b, the way we travel
        last = seg_turn[-1] - math.degrees(math.atan2(_dot(d1, up_of(dirs[-1])), _dot(d1, dirs[-1])))
    turn = [0.0] + [0.5 * (seg_turn[i - 1] + seg_turn[i]) for i in range(1, len(dirs))] + [last]
    ups = [up_of(dirs[0])] + [_unit(_add(up_of(dirs[i - 1]), up_of(dirs[i]))) for i in range(1, len(dirs))] + \
          [up_of(dirs[-1])]
    return Path(pts, ups, turn)


# ------------------------------------------------------------ rangées communes
SAMPLES = 240
MIN_TURN = 12.0         # degrees: less than that is not a feature of the section
ODD_TURN = 30.0         # degrees: a turn the other sections do not have, this section is on something else


def _resample(path, count=SAMPLES):
    """Turn of a path at `count` + 1 evenly spaced abscissas."""
    return [path.turn_at(path.length * k / float(count)) for k in range(count + 1)]


def _median(values):
    v = sorted(values)
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


def _box(values, half):
    if half < 1:
        return list(values)
    n = len(values)
    out = []
    for i in range(n):
        lo, hi = max(0, i - half), min(n - 1, i + half)
        out.append(sum(values[lo:hi + 1]) / (hi - lo + 1))
    return out


def features(turn, length, window, floor=None):
    """Où la coupe tourne : [(u début, u fin, angle, "edge" | "round")], u de 0 à 1.
    turn : angle tourné à des abscisses régulières. Une rotation faite sur
    moins de ~2 fenêtres est une arête vive, sinon un arrondi."""
    n = len(turn) - 1
    ds = length / n
    half = max(1, int(round(0.5 * window / ds)))
    sm = _box(_box(turn, half), half)
    rate = [(sm[i + 1] - sm[i]) / ds for i in range(n)]          # degrees per unit, per interval
    if floor is None:
        floor = max(8.0 / max(window, 1e-9), 90.0 / (0.3 * length))
    runs, start = [], None
    for i in range(n + 1):
        on = i < n and abs(rate[i]) > floor
        same = on and start is not None and (rate[i] > 0) == (rate[start] > 0)
        if start is not None and not same:
            runs.append((start, i))
            start = None
        if on and start is None:
            start = i
    out = []
    spread = 2 * half * ds       # the two box passes widen every turn by about this much
    for a, b in runs:
        total = sm[b] - sm[a]
        if abs(total) < MIN_TURN:
            continue
        width = (b - a) * ds
        if width <= spread + 1.2 * window:
            # sharp edge: where half of the turn is done
            mid, k = sm[a] + 0.5 * total, a
            while k < b and (sm[k + 1] - mid) * (1 if total > 0 else -1) < 0:
                k += 1
            f = 0.0 if abs(sm[k + 1] - sm[k]) < 1e-12 else (mid - sm[k]) / (sm[k + 1] - sm[k])
            u = (k + f) / n
            out.append((u, u, total, "edge"))
        else:
            trim = 0.5 * spread
            u0, u1 = (a * ds + trim) / length, (b * ds - trim) / length
            out.append((max(0.0, u0), min(1.0, u1), total, "round"))
    # the whole turn of each one, read on the profile itself up to its neighbours
    done = []
    for k, (u0, u1, total, kind) in enumerate(out):
        lo = 0 if k == 0 else int(round(0.5 * (out[k - 1][1] + u0) * n))
        hi = n if k == len(out) - 1 else int(round(0.5 * (u1 + out[k + 1][0]) * n))
        pad = int(round(1.5 * window / ds))
        lo, hi = max(lo, int(u0 * n) - pad, 0), min(hi, int(math.ceil(u1 * n)) + pad, n)
        full = turn[hi] - turn[lo]
        done.append((u0, u1, full if (full > 0) == (total > 0) and abs(full) > abs(total) else total, kind))
    return done


class Plan:
    """Rangées communes d'une bande : les repères lus sur la coupe médiane
    (arêtes vives, début et fin de chaque arrondi) et le partage entre eux."""

    def __init__(self, feats, length, window, parts, kinds):
        self.feats, self.length, self.window = feats, length, window
        self.parts = parts          # segments between consecutive anchors
        self.kinds = kinds          # kind of each part: "round" or "flat"
        self.rows = sum(parts) - 1  # inner rows

    def anchors(self, feats=None, length=None):
        """Abscisses relatives (0..1) des repères, bouts compris."""
        feats = self.feats if feats is None else feats
        out = [0.0]
        for u0, u1, _t, kind in feats:
            if kind == "edge":
                out.append(u0)
            else:
                out += [u0, u1]
        out.append(1.0)
        return out


def plan_rows(paths, edge, rounding=4, segments=0):
    """Plan des rangées d'après la coupe médiane de toutes les colonnes, ou
    None quand trop peu de coupes ont abouti.

    rounding : segments d'un arrondi de 90 degrés (au moins 1 par arrondi).
    segments : quads voulus en tout dans la hauteur (0 = parties plates à la
    taille `edge`, celle des quads du bord)."""
    good = [p for p in paths if p is not None and p.length > 1e-9]
    if len(good) < max(3, len(paths) // 2):
        return None
    length = _median([p.length for p in good])
    turns = [_resample(p) for p in good]
    turn = [_median([t[k] for t in turns]) for k in range(SAMPLES + 1)]
    window = max(0.02 * length, 3.0 * length / SAMPLES)
    feats = features(turn, length, window)
    # a rounding that begins (ends) on the border itself: no row of its own there
    near = 1.5 * window / length
    clean = []
    for u0, u1, t, kind in feats:
        if kind == "round":
            u0 = 0.0 if u0 < near else u0
            u1 = 1.0 if u1 > 1.0 - near else u1
        elif u0 < near or u0 > 1.0 - near:
            continue
        clean.append((u0, u1, t, kind))
    feats = clean
    plan = Plan(feats, length, window, [], [])
    anchors = plan.anchors()
    kinds = []
    for _u0, _u1, _t, kind in feats:
        kinds += ["flat"] if kind == "edge" else ["flat", "round"]
    kinds.append("flat")
    spans = [(anchors[i + 1] - anchors[i]) * length for i in range(len(anchors) - 1)]
    # every rounding gets segments of the same length: `rounding` of them for
    # 90 degrees of the widest one, so a tighter rounding gets fewer.
    arcs = [((u1 - u0) * length, abs(t)) for u0, u1, t, kind in feats if kind == "round"]
    piece = None
    if arcs and rounding > 0:
        radius = max(w / math.radians(max(t, 1.0)) for w, t in arcs)
        piece = 0.5 * math.pi * radius / float(rounding)
    parts = []
    for kind, span in zip(kinds, spans):
        if kind == "round":
            parts.append(max(1, int(round(span / piece))) if piece else 1)
        else:
            parts.append(None if span > 1e-9 * length else 0)
    fixed = sum(n for n in parts if n)
    flat_len = sum(sp for sp, n in zip(spans, parts) if n is None)
    if segments > 0:
        target = flat_len / max(1.0, float(segments - fixed))
    else:
        target = edge if edge > 0 else length / 8.0
    parts = [max(1, int(round(sp / max(target, 1e-9)))) if n is None else n for sp, n in zip(spans, parts)]
    plan.parts, plan.kinds = parts, kinds
    plan.rows = sum(parts) - 1
    return plan


def place_rows(plan, path):
    """Abscisses des rangées intérieures sur une coupe : ses propres arêtes et
    arrondis quand ils répondent à ceux du plan, sinon la même proportion.

    Rend (abscisses, régulière). Une coupe n'est pas régulière quand un repère
    du plan n'y a pas de réponse, ou quand elle tourne nettement à un endroit
    où le plan ne prévoit rien : elle passe sur autre chose (le pied d'une
    poignée, un bec posé sur la pièce)."""
    base = plan.anchors()
    mine = list(base)
    regular = path is not None
    if path is not None:
        own = features(_resample(path), path.length, plan.window * path.length / plan.length)
        used = set()
        k = 1
        for u0, u1, t, kind in plan.feats:
            width = max(u1 - u0, 2.5 * plan.window / plan.length)
            best = None
            for j, (v0, v1, t2, _kind2) in enumerate(own):
                if j in used or (t2 > 0) != (t > 0) or abs(t2 - t) > 0.5 * abs(t) + 10.0:
                    continue
                gap = abs(0.5 * (v0 + v1) - 0.5 * (u0 + u1))
                if gap <= width and (best is None or gap < best[0]):
                    best = (gap, v0, v1, j)
            if best is None:
                regular = False
            else:
                used.add(best[3])
            if kind == "edge":
                if best is not None:
                    mine[k] = 0.5 * (best[1] + best[2])
                k += 1
            else:
                if best is not None:
                    if base[k] > 0.0:
                        mine[k] = best[1]
                    if base[k + 1] < 1.0:
                        mine[k + 1] = best[2]
                k += 2
        if any(abs(t2) > ODD_TURN for j, (_v0, _v1, t2, _k) in enumerate(own) if j not in used):
            regular = False
        # still in order
        for i in range(1, len(mine)):
            if mine[i] < mine[i - 1]:
                mine = list(base)
                regular = False
                break
    out = []
    for i, n in enumerate(plan.parts):
        a, b = mine[i], mine[i + 1]
        for j in range(1, n + 1):
            out.append(a + (b - a) * j / float(n))
    return out[:-1], regular         # the last one is the far border
