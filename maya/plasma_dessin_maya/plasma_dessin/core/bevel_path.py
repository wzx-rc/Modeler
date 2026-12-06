"""Bevel Path (v0.26.0) : un clic, ou un glissé, sur un arrondi du scan, et
l'outil lit où cet arrondi commence et où il finit, tout le long.

Romain, 6 déc 2026 13 h 23 : « il faut des "Bevel Path", que l'utilisateur
peut cliquer ou glisser directement pour identifier comme ça les courbures ».
Son dessin : deux traits qui longent le gros arrondi du bidon (début et fin de
la courbure) et de petits traits en travers là où l'arrondi tourne un coin.

Lecture :
  1. au point cliqué, la direction en travers de l'arrondi est celle où la
     surface tourne le plus (coupes courtes dans 12 directions) ;
  2. une coupe en travers (marche par rayons courts, comme `section`) donne
     l'angle tourné le long d'elle ; `section.features` y trouve l'arrondi qui
     contient le clic : son début et sa fin sont les deux rails ;
  3. on avance le long de l'arrondi (perpendiculaire à la coupe), on refait la
     coupe, jusqu'à ce que l'arrondi disparaisse ou que la boucle se ferme ;
  4. les coins que le chemin prend (sa propre rotation, lue par `features`)
     donnent les traits en travers : une colonne du maillage tombe dessus.

`strip` fait le maillage de l'arrondi : `rounding` segments pour 90 degrés en
travers, des quads presque carrés le long, une colonne à chaque trait en
travers. Seuls des rayons courts sont lancés (`ray_near`) : même code hors
Maya et dans Maya.
"""
import math

from .surface import ray_near
from . import section as sec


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


def _lerp(a, b, f):
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f)


def _perp(v):
    """Any unit vector perpendicular to v."""
    k = min(range(3), key=lambda i: abs(v[i]))
    e = [0.0, 0.0, 0.0]
    e[k] = 1.0
    return _unit(_cross(v, tuple(e)))


# ------------------------------------------------------------ marche sur le scan
def _march(surface, p, d, m, sign, step, length):
    """Marche sur le scan depuis p, dans le plan de normale m, en partant vers d.
    sign : +1 quand cross(m, d) est le dessus du scan en p, -1 sinon.
    Rend les points (p compris)."""
    pts = [p]
    walked = 0.0
    while walked < length:
        u = _mul(_cross(m, d), sign)
        nxt = None
        e = 0.75 * step
        hit = ray_near(surface, _add(_add(p, _mul(d, step)), _mul(u, e)), _mul(u, -1.0), 2.0 * e)
        if hit is not None:
            nxt = hit[0]
        else:
            prev = None
            for ang in sec.SWEEP:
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
        mv = _sub(mv, _mul(m, _dot(mv, m)))
        ln = _len(mv)
        if ln < 1e-9:
            break
        d = _mul(mv, 1.0 / ln)
        p = _add(p, mv)
        walked += ln
        pts.append(p)
    return pts


def foot(surface, p, n, reach):
    """The scan under p along n (both ways): (point, normal) or None."""
    best = None
    for way in (-1.0, 1.0):
        hit = ray_near(surface, p, _mul(n, way), reach)
        if hit is not None and (best is None or _len(_sub(hit[0], p)) < _len(_sub(best[0], p))):
            best = hit
    if best is None:
        hit = ray_near(surface, _add(p, _mul(n, reach)), _mul(n, -1.0), 2.0 * reach)
        best = hit
    if best is None:
        return None
    q, nrm = best
    if _dot(nrm, n) < 0:
        nrm = _mul(nrm, -1.0)
    return q, nrm


class Profile:
    """Coupe du scan en travers d'un point : de `half` d'un côté à `half` de
    l'autre, dans le plan qui contient la normale et la direction `across`.
    turn : angle tourné (degrés, positif quand la surface se referme) à des
    abscisses régulières ; center : abscisse du point de départ."""

    def __init__(self, surface, p, n, across, step, half, window=0.0, widest=0.0):
        self.window = window
        self.widest = widest or 3.0 * half
        across = _unit(_sub(across, _mul(n, _dot(across, n))))
        self.m = m = _unit(_cross(across, n))            # cross(m, across) == n
        fwd = _march(surface, p, across, m, 1.0, step, half)
        back = _march(surface, p, _mul(across, -1.0), m, -1.0, step, half)
        pts = list(reversed(back)) + fwd[1:]
        self.pts = pts
        self.s = [0.0]
        for i in range(1, len(pts)):
            self.s.append(self.s[-1] + _len(_sub(pts[i], pts[i - 1])))
        self.length = self.s[-1]
        self.center = self.s[len(back) - 1]
        self.reached = (_len(_sub(back[-1], p)) > 0.8 * half, _len(_sub(fwd[-1], p)) > 0.8 * half)
        dirs = [_unit(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
        seg = [0.0]
        for i in range(1, len(dirs)):
            a = math.atan2(_dot(_cross(dirs[i - 1], dirs[i]), m), _dot(dirs[i - 1], dirs[i]))
            seg.append(seg[-1] - math.degrees(a))
        if dirs:
            self.vturn = [seg[0]] + [0.5 * (seg[i - 1] + seg[i]) for i in range(1, len(dirs))] + [seg[-1]]
        else:
            self.vturn = [0.0]
        self.dirs = dirs

    def at(self, s):
        """(point, up) at the abscissa s."""
        s = max(0.0, min(self.length, s))
        i = 0
        lo, hi = 0, len(self.s) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.s[mid] <= s:
                lo = mid
            else:
                hi = mid
        i = lo
        span = self.s[hi] - self.s[lo]
        f = 0.0 if span < 1e-12 else (s - self.s[lo]) / span
        p = _lerp(self.pts[lo], self.pts[hi], f)
        d = self.dirs[min(i, len(self.dirs) - 1)] if self.dirs else (1.0, 0.0, 0.0)
        return p, _unit(_cross(self.m, d))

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
        return self.vturn[lo] * (1 - f) + self.vturn[hi] * f

    def resampled(self, count=sec.SAMPLES):
        return [self.turn_at(self.length * k / float(count)) for k in range(count + 1)]

    def rounding(self, near=None, window=None):
        """L'arrondi (convexe ou creux) le plus proche de l'abscisse `near`
        (défaut : le point de départ) : (s début, s fin, angle) ou None."""
        if self.length < 1e-9 or len(self.pts) < 4:
            return None
        near = self.center if near is None else near
        window = window or max(0.02 * self.length, 3.0 * self.length / sec.SAMPLES, self.window)
        # slowest turn still read: a rounding of radius `widest` / 2
        floor = max(8.0 / window, 0.5 * math.degrees(2.0 / self.widest))
        feats = sec.features(self.resampled(), self.length, window, floor)
        # a flat facet in the middle of a rounding (light scan) splits it in two
        # runs of the same sign: they are one rounding
        runs = []
        for u0, u1, t, kind in feats:
            s0, s1 = u0 * self.length, u1 * self.length
            if runs:
                p0, p1, pt, pk = runs[-1]
                gap = s0 - p1
                if (pt > 0) == (t > 0) and gap < max(2.0 * window, 0.5 * min(p1 - p0, s1 - s0)):
                    runs[-1] = (p0, s1, pt + t, "round")
                    continue
            runs.append((s0, s1, t, kind))
        best = None
        for s0, s1, t, kind in runs:
            if kind != "round":
                continue
            gap = 0.0 if s0 <= near <= s1 else min(abs(near - s0), abs(near - s1))
            if best is None or gap < best[0]:
                best = (gap, s0, s1, t)
        if best is None:
            return None
        gap, s0, s1, t = best
        if gap > max(0.5 * (s1 - s0), 2.0 * window):
            return None
        s0, s1 = self._ends(s0, s1, t, window)
        return s0, s1, t

    def _ends(self, s0, s1, total, window):
        """The rounding's ends read on the raw turn: the last point still at the
        level of the flat side before it, the first one at the level after it.
        (The smoothed rate puts them a little inside the rounding.)"""
        s, v = self.s, self.vturn
        mid = 0.5 * (s0 + s1)
        tol = max(2.0, 0.04 * abs(total))

        def level(lo, hi, default):
            vals = [v[i] for i in range(len(s)) if lo <= s[i] <= hi]
            return sorted(vals)[len(vals) // 2] if vals else default
        t0 = level(s0 - 3.0 * window, s0 - 1.5 * window, v[0])
        t1 = level(s1 + 1.5 * window, s1 + 3.0 * window, v[-1])
        start, end = s0, s1
        for i in range(len(s) - 1, -1, -1):
            if s[i] > mid or s[i] < s0 - 2.0 * window:
                continue
            if abs(v[i] - t0) <= tol:
                start = s[i]
                break
        for i in range(len(s)):
            if s[i] < mid or s[i] > s1 + 2.0 * window:
                continue
            if abs(v[i] - t1) <= tol:
                end = s[i]
                break
        return (start, end) if end - start > 1e-9 else (s0, s1)


# ------------------------------------------------------------ le chemin
class Station:
    """Une coupe du chemin : centre de l'arrondi, ses deux bords (a, b) et
    leurs normales, l'angle de l'arrondi, la direction du chemin."""

    def __init__(self, c, nc, a, na, b, nb, turn, tangent, across, width):
        self.c, self.nc = c, nc
        self.a, self.na = a, na
        self.b, self.nb = b, nb
        self.turn, self.t, self.across, self.width = turn, tangent, across, width
        self.bridged = False


class BevelPath:
    """Les deux rails d'un arrondi lu sur le scan, et ses traits en travers."""

    def __init__(self, stations, closed, ticks=(), message=""):
        self.stations = stations
        self.closed = closed
        self.ticks = sorted(set(ticks))
        self.message = message

    @property
    def rail_a(self):
        return [s.a for s in self.stations]

    @property
    def rail_b(self):
        return [s.b for s in self.stations]

    @property
    def center(self):
        return [s.c for s in self.stations]

    def length(self):
        pts = self.center
        if self.closed and pts:
            pts = pts + [pts[0]]
        return sum(_len(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1))

    def mean_turn(self):
        t = sorted(abs(s.turn) for s in self.stations)
        return t[len(t) // 2] if t else 0.0

    def mean_width(self):
        w = sorted(s.width for s in self.stations)
        return w[len(w) // 2] if w else 0.0

    def tick_segments(self):
        """Traits en travers : [(point du rail a, point du rail b)]."""
        return [(self.stations[i].a, self.stations[i].b) for i in self.ticks]

    def to_dict(self):
        r = lambda v: [round(float(x), 5) for x in v]   # noqa: E731
        return {"closed": self.closed, "ticks": list(self.ticks),
                "stations": [{"c": r(s.c), "nc": r(s.nc), "a": r(s.a), "na": r(s.na), "b": r(s.b),
                              "nb": r(s.nb), "turn": round(s.turn, 3), "t": r(s.t), "x": r(s.across),
                              "w": round(s.width, 5)} for s in self.stations]}

    @classmethod
    def from_dict(cls, d):
        st = []
        for s in d.get("stations") or []:
            st.append(Station(tuple(s["c"]), tuple(s["nc"]), tuple(s["a"]), tuple(s["na"]), tuple(s["b"]),
                              tuple(s["nb"]), float(s["turn"]), tuple(s["t"]), tuple(s["x"]), float(s["w"])))
        return cls(st, bool(d.get("closed")), d.get("ticks") or [])


def scales(surface):
    """(pas de marche, demi-coupe de départ, demi-coupe maxi, fenêtre de lecture)
    d'après la taille du scan. La fenêtre efface les facettes d'un scan léger."""
    size = getattr(surface, "size", None)
    if not size:
        lo, hi = getattr(surface, "lo", None), getattr(surface, "hi", None)
        size = max(hi[i] - lo[i] for i in range(3)) if lo and hi else 10.0
    return size / 1200.0, size / 30.0, size / 6.0, size / 150.0


def _station(surface, p, n, across, step, half, half_max, window, near=None):
    """Coupe en p : Station, ou None quand aucun arrondi n'y est."""
    while True:
        prof = Profile(surface, p, n, across, step, half, window, half_max)
        rd = prof.rounding(near=None if near is None else prof.center + near)
        if rd is None:
            return None
        s0, s1, t = rd
        margin = 1.5 * max(0.02 * prof.length, step, window)
        touching = (s0 < margin and prof.reached[0]) or (s1 > prof.length - margin and prof.reached[1])
        if touching and half < half_max:
            half = min(half_max, 2.0 * half)
            continue
        if abs(t) < sec.MIN_TURN:
            return None
        a, na = prof.at(s0)
        b, nb = prof.at(s1)
        # centre: where half of the turn is done
        mid_turn = 0.5 * (prof.turn_at(s0) + prof.turn_at(s1))
        lo, hi = s0, s1
        for _ in range(30):
            mid = 0.5 * (lo + hi)
            if (prof.turn_at(mid) - mid_turn) * (1 if t > 0 else -1) < 0:
                lo = mid
            else:
                hi = mid
        c, nc = prof.at(0.5 * (lo + hi))
        x = _unit(_sub(b, a))
        tangent = _unit(_cross(x, nc))
        return Station(c, nc, a, na, b, nb, t, tangent, x, s1 - s0), half


def best_across(surface, p, n, step, half, window):
    """La direction en travers de l'arrondi en p : celle où la surface tourne le plus."""
    e1 = _perp(n)
    e2 = _cross(n, e1)
    best = None
    for k in range(12):
        ang = math.pi * k / 12.0
        d = _add(_mul(e1, math.cos(ang)), _mul(e2, math.sin(ang)))
        prof = Profile(surface, p, n, d, step, half, window, 3.0 * half)
        rd = prof.rounding()
        score = abs(rd[2]) if rd else 0.0
        if best is None or score > best[0]:
            best = (score, d)
    return best[1] if best and best[0] > 0 else None


def trace(surface, p, n, pace=None, max_stations=3000, scale=None, view=None):
    """Lit l'arrondi sous le point p (normale n) dans les deux sens.
    view : direction du regard (rayon de la souris) ; la normale est tournée
    vers l'œil, le côté vu est le dehors. Rend un BevelPath, ou None avec la
    raison dans `trace.why`."""
    step, half, half_max, window = scale or scales(surface)
    if view is not None and _dot(n, view) > 0:
        n = _mul(n, -1.0)
    hit = foot(surface, p, n, 20.0 * step)
    if hit is not None:
        p, n = hit
    across = best_across(surface, p, n, step, half, window)
    if across is None:
        trace.why = "no rounding under the cursor"
        return None
    got = _station(surface, p, n, across, step, half, half_max, window)
    if got is None:
        trace.why = "no rounding under the cursor"
        return None
    first, half = got
    if pace is None:
        # square quads for 4 segments on 90 degrees
        pace = max(4.0 * step, first.width * 90.0 / max(abs(first.turn), 30.0) / 4.0)
    out = {1.0: [], -1.0: []}
    closed = False
    def step_to(cur, h, t_dir, jump=1.0):
        """The next station from cur, going toward t_dir, or None."""
        q = _add(cur.c, _mul(t_dir, pace * jump))
        f = foot(surface, q, cur.nc, 6.0 * pace)
        if f is None:
            return None
        # the cut stands across the way the path goes
        x = _unit(_cross(t_dir, f[1]))
        if _len(x) < 0.5:
            return None
        if _dot(x, cur.across) < 0:
            x = _mul(x, -1.0)
        got = _station(surface, f[0], f[1], x, step, h, half_max, window, near=0.0)
        if got is None:
            return None
        st, h2 = got
        if _dot(st.across, cur.across) < 0:
            st.a, st.b, st.na, st.nb = st.b, st.a, st.nb, st.na
            st.across = _mul(st.across, -1.0)
            st.t = _unit(_cross(st.across, st.nc))
        # same rounding: its angle and width keep close to the last ones
        # (it may change slowly: the rounding of a jerrycan is 88 degrees on the
        # sides and 45 under the spout, the same edge all along)
        if abs(abs(st.turn) - abs(cur.turn)) > 0.35 * abs(cur.turn) + 10.0:
            return None
        if st.width > 2.0 * cur.width + 4.0 * step or st.width < 0.5 * cur.width - 4.0 * step:
            return None
        if _len(_sub(st.c, cur.c)) < 0.3 * pace * jump:
            return None
        t_new = _unit(_sub(st.c, cur.c))
        if _dot(t_new, t_dir) < 0.5:
            return None
        return st, h2, t_new

    def rotate(v, axis, ang):
        c, s_ = math.cos(ang), math.sin(ang)
        return _add(_add(_mul(v, c), _mul(_cross(axis, v), s_)), _mul(axis, _dot(axis, v) * (1 - c)))

    # sharp corner of the path (a re-entrant corner of the face): the way on
    # is looked for on both sides, the smallest turn first
    TURNS = [math.radians(a) for a in (20, -20, 40, -40, 60, -60, 80, -80, 100, -100)]
    JUMPS = (2.0, 3.0, 4.0, 6.0, 8.0, 12.0, 16.0)
    for way in (1.0, -1.0):
        cur, h = first, half
        t_prev = _mul(first.t, way)
        for _ in range(max_stations):
            got = step_to(cur, h, t_prev)
            if got is None:
                for ang in TURNS:
                    got = step_to(cur, h, _unit(rotate(t_prev, cur.nc, ang)))
                    if got is not None:
                        break
            bridged = 0
            if got is None:
                # something sits on the rounding (a spout, a handle's foot):
                # the rounding is looked for further on, straight ahead
                for jump in JUMPS:
                    got = step_to(cur, h, t_prev, jump)
                    if got is not None:
                        bridged = int(round(jump)) - 1
                        break
            if got is None:
                break
            st, h, t_new = got
            for k in range(1, bridged + 1):
                f = k / float(bridged + 1)
                mid = Station(_lerp(cur.c, st.c, f), _unit(_lerp(cur.nc, st.nc, f)), _lerp(cur.a, st.a, f),
                              _unit(_lerp(cur.na, st.na, f)), _lerp(cur.b, st.b, f), _unit(_lerp(cur.nb, st.nb, f)),
                              cur.turn + (st.turn - cur.turn) * f, _unit(_lerp(cur.t, st.t, f)),
                              _unit(_lerp(cur.across, st.across, f)), cur.width + (st.width - cur.width) * f)
                mid.bridged = True
                out[way].append(mid)
            t_prev = _unit(_add(t_new, _mul(st.t, 1.0 if _dot(st.t, t_new) > 0 else -1.0)))
            out[way].append(st)
            cur = st
            # back where it started: a loop (it crosses the cut of the click,
            # close to it; a jump may step over the click itself)
            if len(out[way]) > 8:
                tw = _mul(first.t, way)
                before = _dot(_sub(out[way][-2].c, first.c), tw)
                after = _dot(_sub(st.c, first.c), tw)
                if before < 0 <= after and _len(_sub(st.c, first.c)) < 3.0 * pace * max(1, bridged + 1):
                    closed = True
                    break
        if closed:
            out[way].pop()
            out[-way] = []
            break
    stations = list(reversed(out[-1.0])) + [first] + out[1.0]
    if len(stations) < 2:
        trace.why = "the rounding is too short to follow"
        return None
    if not closed and len(stations) > 8:
        # both ways went round and met (something stopped each one on the far side)
        gap = _len(_sub(stations[0].c, stations[-1].c))
        if gap < 3.0 * pace and _dot(_sub(stations[1].c, stations[0].c), _sub(stations[-1].c, stations[-2].c)) > 0:
            closed = True
    bp = BevelPath(stations, closed)
    _smooth(surface, bp, step, pace)
    bp.ticks = corner_ticks(bp)
    trace.why = ""
    return bp


trace.why = ""


def _filter(values, closed, passes, median=2):
    """Moyenne glissante (1-2-1 répété, une gaussienne) après une médiane qui
    retire les coupes isolées. Les bouts d'un chemin ouvert restent."""
    n = len(values)
    out = list(values)
    rng = range(n) if closed else range(1, n - 1)
    for _ in range(median):
        cur = list(out)
        for i in rng:
            win = [out[(i + k) % n] if closed else out[max(0, min(n - 1, i + k))] for k in (-2, -1, 0, 1, 2)]
            cur[i] = sorted(win)[2]
        out = cur
    for _ in range(passes):
        cur = list(out)
        for i in rng:
            cur[i] = 0.25 * out[(i - 1) % n] + 0.5 * out[i] + 0.25 * out[(i + 1) % n]
        out = cur
    return out


def _smooth(surface, bp, step, pace):
    """Rails sans le bruit du scan (un scan léger a des facettes : le bord lu
    saute d'une facette à l'autre). Le centre est lissé, puis chaque bord est
    lu dans le repère de sa coupe (en travers, vers le haut) et lissé sur
    environ deux largeurs d'arrondi, puis recollé au scan."""
    st = bp.stations
    n = len(st)
    if n < 5:
        return
    width = sorted(s.width for s in st)[n // 2]
    sigma = max(1.0, 1.2 * width / max(pace, 1e-9))         # in stations
    passes = int(min(200, round(2.0 * sigma * sigma)))
    cs = [_filter([s.c[k] for s in st], bp.closed, max(2, passes // 4), median=1) for k in range(3)]
    for i, s in enumerate(st):
        c = (cs[0][i], cs[1][i], cs[2][i])
        f = foot(surface, c, s.nc, 20.0 * step)
        s.c = f[0] if f is not None else c
    # a frame per station: along, across (in the plane of the cut), up
    frames = []
    for i, s in enumerate(st):
        prev, nxt = st[(i - 1) % n] if (bp.closed or i > 0) else s, st[(i + 1) % n] if (bp.closed or i < n - 1) else s
        t = _unit(_sub(nxt.c, prev.c))
        if _len(t) < 0.5:
            t = s.t
        up = _unit(_sub(s.nc, _mul(t, _dot(s.nc, t))))
        x = _cross(up, t)
        if _dot(x, _sub(s.b, s.a)) < 0:
            x = _mul(x, -1.0)
        frames.append((x, up))
    for side in ("a", "b"):
        u = [_dot(_sub(getattr(s, side), s.c), fr[0]) for s, fr in zip(st, frames)]
        v = [_dot(_sub(getattr(s, side), s.c), fr[1]) for s, fr in zip(st, frames)]
        u, v = _filter(u, bp.closed, passes), _filter(v, bp.closed, passes)
        for i, s in enumerate(st):
            x, up = frames[i]
            q = _add(s.c, _add(_mul(x, u[i]), _mul(up, v[i])))
            nrm = getattr(s, "n" + side)
            f = foot(surface, q, nrm, 20.0 * step)
            if f is not None:
                setattr(s, side, f[0])
                setattr(s, "n" + side, f[1])
            else:
                setattr(s, side, q)
    for s in st:
        s.width = _len(_sub(s.b, s.a))


def corner_ticks(bp):
    """Stations où le chemin commence et finit de tourner un coin."""
    st = bp.stations
    n = len(st)
    if n < 5:
        return [0, n - 1] if not bp.closed else []
    pts = [s.c for s in st]
    if bp.closed:
        pts = pts + [pts[0], pts[1]]
    dirs = [_unit(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1)]
    s = [0.0]
    for i in range(1, len(pts)):
        s.append(s[-1] + _len(_sub(pts[i], pts[i - 1])))
    turn = [0.0]
    for i in range(1, len(dirs)):
        ax = st[i % n].nc
        a = math.atan2(_dot(_cross(dirs[i - 1], dirs[i]), ax), _dot(dirs[i - 1], dirs[i]))
        turn.append(turn[-1] + math.degrees(a))
    # vertex i sits between dirs[i-1] and dirs[i]
    vs = s[:len(turn)]
    length = vs[-1]
    if length < 1e-9:
        return []
    count = sec.SAMPLES * 2
    res = []
    j = 0
    for k in range(count + 1):
        x = length * k / float(count)
        while j < len(vs) - 2 and vs[j + 1] < x:
            j += 1
        span = vs[j + 1] - vs[j]
        f = 0.0 if span < 1e-12 else (x - vs[j]) / span
        res.append(turn[j] * (1 - f) + turn[j + 1] * f)
    window = max(0.01 * length, 2.0 * length / count)
    # corners up to a radius of 30 times the rounding's width are read
    floor = 0.5 * math.degrees(1.0 / max(30.0 * bp.mean_width(), 1e-9))
    feats = sec.features(res, length, window, max(floor, 2.0 / window))
    ticks = [] if bp.closed else [0, n - 1]
    for u0, u1, t, kind in feats:
        if abs(t) < 20.0:
            continue
        for u in ((u0,) if kind == "edge" else (u0, u1)):
            x = u * length
            i = min(range(len(vs)), key=lambda k: abs(vs[k] - x))
            ticks.append(i % n)
    return sorted(set(ticks))


def trim(bp, first, last, middle=None):
    """Le morceau du chemin entre les stations les plus proches de `first` et de
    `last` (un glissé). Sur une boucle, le morceau qui passe par `middle`."""
    st = bp.stations
    n = len(st)

    def nearest(p):
        return min(range(n), key=lambda i: _len(_sub(st[i].c, p)))
    i, j = nearest(first), nearest(last)
    if i == j:
        return None
    if not bp.closed:
        lo, hi = min(i, j), max(i, j)
        idx = list(range(lo, hi + 1))
    else:
        fwd = [(i + k) % n for k in range(((j - i) % n) + 1)]
        bwd = [(j + k) % n for k in range(((i - j) % n) + 1)]
        if middle is not None:
            m = nearest(middle)
            idx = fwd if m in fwd else bwd
        else:
            idx = fwd if len(fwd) <= len(bwd) else bwd
    keep = [st[k] for k in idx]
    ticks = [0, len(keep) - 1] + [idx.index(t) for t in bp.ticks if t in idx]
    return BevelPath(keep, False, ticks)


# ------------------------------------------------------------ maillage de l'arrondi
def arc_row(a, na, b, nb, count, dense=48):
    """Les count + 1 points d'un arrondi régulier de a à b, comme le ferait un
    bevel : arc de conique tangent aux deux faces (Bézier rationnelle de
    poids cos(angle / 2), un arc de cercle quand l'arrondi est symétrique),
    partagé à longueurs égales. [(point, normale)] ou None."""
    ch = _sub(b, a)
    ta = _unit(_sub(ch, _mul(na, _dot(ch, na))))
    tb = _unit(_add(_mul(ch, -1.0), _mul(nb, _dot(ch, nb))))
    if _len(ta) < 0.5 or _len(tb) < 0.5:
        return None
    # closest points of the two tangent lines a + s ta, b + r tb
    w0 = _sub(a, b)
    A, B, C = _dot(ta, ta), _dot(ta, tb), _dot(tb, tb)
    D, E = _dot(ta, w0), _dot(tb, w0)
    den = A * C - B * B
    if den < 1e-6:
        return None
    sa = (B * E - C * D) / den
    rb = (A * E - B * D) / den
    span = _len(ch)
    if sa <= 0.05 * span or rb <= 0.05 * span or sa > 2.0 * span or rb > 2.0 * span:
        return None
    k = _mul(_add(_add(a, _mul(ta, sa)), _add(b, _mul(tb, rb))), 0.5)
    ang = math.acos(max(-1.0, min(1.0, _dot(na, nb))))
    w = math.cos(0.5 * ang)
    pts = []
    for i in range(dense + 1):
        u = i / float(dense)
        b0, b1, b2 = (1 - u) ** 2, 2 * u * (1 - u) * w, u * u
        den2 = b0 + b1 + b2
        pts.append(_mul(_add(_add(_mul(a, b0), _mul(k, b1)), _mul(b, b2)), 1.0 / den2))
    s = [0.0]
    for i in range(1, len(pts)):
        s.append(s[-1] + _len(_sub(pts[i], pts[i - 1])))
    total = s[-1]
    out = []
    j = 0
    for i in range(count + 1):
        x = total * i / float(count)
        while j < dense - 1 and s[j + 1] < x:
            j += 1
        f = 0.0 if s[j + 1] - s[j] < 1e-12 else (x - s[j]) / (s[j + 1] - s[j])
        p = _lerp(pts[j], pts[j + 1], f)
        g = x / total if total > 1e-12 else 0.0
        out.append((p, _unit(_lerp(na, nb, g))))
    return out


def strip(surface, bp, rounding=4, size=0.0, offset=0.0, step=None):
    """Quads de l'arrondi : (sommets, faces, info). rounding : segments pour
    90 degrés en travers ; size : longueur des quads le long (0 = carrés)."""
    st = bp.stations
    n = len(st)
    if n < 2:
        return [], [], {"columns": 0, "segments": 0}
    step = step or scales(surface)[0]
    turn = bp.mean_turn()
    across = max(1, int(round(max(1, rounding) * turn / 90.0)))
    width = bp.mean_width()
    arc = width * math.radians(turn) / (2.0 * math.sin(0.5 * math.radians(turn))) if turn > 1 else width
    if size <= 0:
        size = arc / across
    # abscissa of each station along the centre line
    pts = [s.c for s in st] + ([st[0].c] if bp.closed else [])
    s = [0.0]
    for i in range(1, len(pts)):
        s.append(s[-1] + _len(_sub(pts[i], pts[i - 1])))
    total = s[-1]
    # columns: the ticks, and between them pieces of about `size`
    marks = sorted(set(bp.ticks) | ({0, n - 1} if not bp.closed else set()))
    if not marks:
        marks = [0]
    cols = []
    loop = marks + ([marks[0] + n] if bp.closed else [])
    for k in range(len(loop) - 1):
        i0, i1 = loop[k], loop[k + 1]
        x0 = s[i0] if i0 < len(s) else total + s[i0 - n]
        x1 = s[i1] if i1 < len(s) else total + s[i1 - n]
        parts = max(1, int(round((x1 - x0) / size)))
        for j in range(parts):
            cols.append(x0 + (x1 - x0) * j / float(parts))
    if not bp.closed:
        cols.append(total)

    def station_at(x):
        x = x % total if bp.closed else max(0.0, min(total, x))
        lo, hi = 0, len(s) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if s[mid] <= x:
                lo = mid
            else:
                hi = mid
        f = 0.0 if s[hi] - s[lo] < 1e-12 else (x - s[lo]) / (s[hi] - s[lo])
        A, B = st[lo % n], st[hi % n]
        return (_lerp(A.a, B.a, f), _unit(_lerp(A.na, B.na, f)), _lerp(A.b, B.b, f), _unit(_lerp(A.nb, B.nb, f)),
                _unit(_lerp(A.t, B.t, f)), _unit(_lerp(A.nc, B.nc, f)))
    verts, missed, read = [], 0, 0
    for x in cols:
        a, na, b, nb, t, nc = station_at(x)
        row = arc_row(a, na, b, nb, across)
        if row is None:
            # no clean arc between the two edges: the cut of the scan itself
            read += 1
            path = sec.section(surface, a, b, t, nc, step, na, nb, reach=max(8.0 * step, 3.0 * offset))
            row = []
            for j in range(across + 1):
                if path is not None:
                    row.append(path.at(path.length * j / float(across)))
                else:
                    f = j / float(across)
                    row.append((_lerp(a, b, f), _unit(_lerp(na, nb, f))))
            if path is None:
                missed += 1
        for p, up in row:
            verts.append(_add(p, _mul(up, offset)) if offset else p)
    rows = across + 1
    faces = []
    count = len(cols)
    last = count if bp.closed else count - 1
    for i in range(last):
        i2 = (i + 1) % count
        for j in range(across):
            faces.append((i * rows + j, i2 * rows + j, i2 * rows + j + 1, i * rows + j + 1))
    # quads facing out of the scan, like the scan's own normals
    if faces:
        f = faces[0]
        p0, p1, p2, p3 = (verts[i] for i in f)
        nrm = _cross(_sub(p2, p0), _sub(p3, p1))
        if _dot(nrm, st[0].nc) < 0:
            faces = [tuple(reversed(q)) for q in faces]
    info = {"columns": count, "segments": across, "turn": round(turn, 1), "width": round(width, 4),
            "closed": bp.closed, "ticks": len(bp.ticks), "unread": missed, "scan_cut": read}
    return verts, faces, info
