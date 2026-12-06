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
        self.force = None       # v0.30.0: force points (rectify), None = as read on the scan
        self.pieces = None      # [(first, last, "line" | "turn")] of a rebuilt path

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
        out = {"closed": self.closed, "ticks": list(self.ticks),
               "stations": [{"c": r(s.c), "nc": r(s.nc), "a": r(s.a), "na": r(s.na), "b": r(s.b),
                              "nb": r(s.nb), "turn": round(s.turn, 3), "t": r(s.t), "x": r(s.across),
                              "w": round(s.width, 5)} for s in self.stations]}
        if self.force is not None:
            # v0.30.0: the force points it is rebuilt from, and its straight / turn pieces
            out["force"] = self.force
            out["pieces"] = [list(p) for p in self.pieces or ()]
        return out

    @classmethod
    def from_dict(cls, d):
        st = []
        for s in d.get("stations") or []:
            st.append(Station(tuple(s["c"]), tuple(s["nc"]), tuple(s["a"]), tuple(s["na"]), tuple(s["b"]),
                              tuple(s["nb"]), float(s["turn"]), tuple(s["t"]), tuple(s["x"]), float(s["w"])))
        bp = cls(st, bool(d.get("closed")), d.get("ticks") or [])
        bp.force = d.get("force")
        bp.pieces = [tuple(p) for p in d.get("pieces") or ()] or None
        return bp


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


def strip(surface, bp, rounding=4, size=0.0, offset=0.0, step=None, lay=True):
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
    all_rows, missed, read = [], 0, 0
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
        all_rows.append((row, 0.6 * _len(_sub(b, a))))
    lifted = 0
    if lay and all_rows:
        # v0.32.2 (PC tests of 0.32.0 / 0.32.1: flat lines moved in, a third of the
        # strip under the scan, 0.76 cm at worst): a regular arc wider than the
        # scan's own rounding cuts into it. Each inner point is pushed out along
        # its normal by how deep it is under the scan, that depth smoothed over
        # the neighbouring columns (no dents from the scan's facets).
        count = len(all_rows)
        depth = []
        for row, reach in all_rows:
            d = [0.0] * len(row)
            for j in range(len(row)):            # both edges too (the read edge can sit under a bump)
                p, up = row[j]
                f = foot(surface, p, up, reach)
                if f is not None:
                    d[j] = max(0.0, -_dot(_sub(p, f[0]), up))
            depth.append(d)
        reach_cols = 3
        for i, (row, _r) in enumerate(all_rows):
            out = []
            for j, (p, up) in enumerate(row):
                acc, wsum = 0.0, 0.0
                for k in range(-reach_cols, reach_cols + 1):
                    ii = (i + k) % count if bp.closed else i + k
                    if 0 <= ii < count and j < len(depth[ii]):
                        w = 1.0 / (1 + abs(k))
                        acc += depth[ii][j] * w
                        wsum += w
                dj = acc / wsum if wsum else 0.0
                if dj > 2e-3:          # under 0.02 mm: left as it is
                    lifted += 1
                    p = _add(p, _mul(up, dj))
                out.append((p, up))
            all_rows[i] = (out, _r)
    verts = []
    for row, _r in all_rows:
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
            "closed": bp.closed, "ticks": len(bp.ticks), "unread": missed, "scan_cut": read, "lifted": lifted}
    return verts, faces, info


# ------------------------------------------------------------ lignes droites et virages (v0.30.0)
# Romain, 6 déc 2026 15 h 09 : « L'outil fillet est bien mais il doit être editable
# et surtout respecter l'objectif du script : ne pas retopo les vague de scan mais
# faire des ligne droite etc... Identifier ligne droite et virage (rouge et jaune).
# Et aussi que les curve soit editable via des points de force (pas 400 points) ».
# The read rounding becomes a few force points: corners where its straight runs
# meet, a radius per corner, and the cut of the rounding along each straight run.
# The path is then rebuilt from them: exactly straight runs, clean arcs in the
# turns, whatever the waves of the scan.

def _douglas(pts, i0, i1, tol, out):
    a, b = pts[i0], pts[i1]
    ab = _sub(b, a)
    L = _len(ab)
    best, bi = -1.0, None
    for i in range(i0 + 1, i1):
        ap = _sub(pts[i], a)
        if L < 1e-12:
            d = _len(ap)
        else:
            d = _len(_cross(ap, ab)) / L
        if d > best:
            best, bi = d, i
    if bi is not None and best > tol:
        _douglas(pts, i0, bi, tol, out)
        out.append(bi)
        _douglas(pts, bi, i1, tol, out)


def _fit_line(pts):
    """(point, unit direction) of the 3D line closest to pts (largest axis)."""
    n = float(len(pts))
    c = tuple(sum(p[k] for p in pts) / n for k in range(3))
    d = _unit(_sub(pts[-1], pts[0]))
    if _len(d) < 0.5:
        d = (1.0, 0.0, 0.0)
    for _ in range(20):   # power iteration on the covariance
        acc = [0.0, 0.0, 0.0]
        for p in pts:
            q = _sub(p, c)
            k = _dot(q, d)
            for j in range(3):
                acc[j] += q[j] * k
        nd = _unit(tuple(acc))
        if _len(nd) < 0.5:
            break
        if _dot(nd, d) < 0:
            nd = _mul(nd, -1.0)
        d = nd
    return c, d


def _closest(p1, d1, p2, d2):
    """Midpoint of the closest points of two lines (None when parallel)."""
    w0 = _sub(p1, p2)
    b = _dot(d1, d2)
    den = 1.0 - b * b
    if den < 1e-6:
        return None
    dd, e = _dot(d1, w0), _dot(d2, w0)
    s = (b * e - dd) / den
    t = (e - b * dd) / den
    return _mul(_add(_add(p1, _mul(d1, s)), _add(p2, _mul(d2, t))), 0.5)


def _median(values):
    v = sorted(values)
    return v[len(v) // 2] if v else 0.0


def _section(stations, p, d):
    """The cut of the rounding along a straight run: offsets of both edges from
    the line in its frame (across, up) and their normals in (across, up, along)."""
    up = _unit(_sub(_unit(tuple(sum(s.nc[k] for s in stations) for k in range(3))),
                    _mul(d, _dot(_unit(tuple(sum(s.nc[k] for s in stations) for k in range(3))), d))))
    x = _cross(up, d)
    if _dot(x, _sub(stations[len(stations) // 2].b, stations[len(stations) // 2].a)) < 0:
        x = _mul(x, -1.0)
    sec_ = {}
    for side in ("a", "b"):
        us, vs, ns = [], [], []
        for s in stations:
            q = getattr(s, side)
            foot_ = _add(p, _mul(d, _dot(_sub(q, p), d)))
            rel = _sub(q, foot_)
            us.append(_dot(rel, x))
            vs.append(_dot(rel, up))
            nv = getattr(s, "n" + side)
            ns.append((_dot(nv, x), _dot(nv, up), _dot(nv, d)))
        nloc = _unit((_median([n[0] for n in ns]), _median([n[1] for n in ns]), 0.0))
        sec_[side] = [_median(us), _median(vs)]
        sec_["n" + side] = list(nloc)
    sec_["turn"] = _median([s.turn for s in stations])
    sec_["up"] = list(up)
    return sec_, x, up


def curvature(bp, window=None):
    """Turn of the centre line at each station, in radians per unit of length,
    over +-window (about a width of the rounding)."""
    st = bp.stations
    n = len(st)
    pts = [s.c for s in st]
    ring = pts + [pts[0]] if bp.closed else pts
    acc = [0.0]
    for i in range(1, len(ring)):
        acc.append(acc[-1] + _len(_sub(ring[i], ring[i - 1])))
    total = acc[-1]
    window = window or max(1.0 * bp.mean_width(), 0.01 * total)

    def at(x):
        if bp.closed:
            x = x % total
        else:
            x = max(0.0, min(total, x))
        lo, hi = 0, len(acc) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if acc[mid] <= x:
                lo = mid
            else:
                hi = mid
        f = 0.0 if acc[hi] - acc[lo] < 1e-12 else (x - acc[lo]) / (acc[hi] - acc[lo])
        return _lerp(ring[lo], ring[hi], f)
    out = []
    for i in range(n):
        x = acc[i]
        back, fwd = at(x - window), at(x + window)
        d1, d2 = _sub(pts[i], back), _sub(fwd, pts[i])
        if _len(d1) < 1e-9 or _len(d2) < 1e-9:
            out.append(0.0)
            continue
        ang = math.acos(max(-1.0, min(1.0, _dot(_unit(d1), _unit(d2)))))
        out.append(ang / window)
    return out, acc, window


def straight_runs(bp, radius=None):
    """[i0, i1] station runs where the path goes straight (bends less than a
    circle of `radius`, about 8 widths of the rounding), long enough to be a
    side (i1 may pass n on a loop)."""
    st = bp.stations
    n = len(st)
    width = max(bp.mean_width(), 1e-6)
    kap, acc, window = curvature(bp)
    total = acc[-1]
    radius = radius or max(8.0 * width, 0.06 * total)
    flat = [k < 1.0 / radius for k in kap]
    lmin = max(3.0 * width, 0.03 * total, 2.5 * window)
    runs = []
    if bp.closed and all(flat):
        return [[0, n]]
    start = 0
    if bp.closed:
        # start the scan on a bend so a run never wraps unseen
        start = next(i for i in range(n) if not flat[i])
    i = 0
    cur = None
    for k in range(n + 1):
        i = (start + k) % n if bp.closed else k
        on = k < n and flat[i] if bp.closed else (k < n and flat[k])
        idx = start + k
        if on and cur is None:
            cur = idx
        elif not on and cur is not None:
            i0, i1 = cur, idx - 1
            a0 = acc[i0 % n] + (total if (bp.closed and i0 >= n) else 0.0)
            a1 = acc[i1 % n] + (total if (bp.closed and i1 >= n) else 0.0)
            if a1 - a0 >= lmin:
                runs.append([i0, i1])
            cur = None
    if bp.closed:
        runs = [[r[0] % n, r[0] % n + (r[1] - r[0])] for r in runs]
        runs.sort()
    return runs


def rectify(bp, tol=None):
    """Force points of a read rounding: {"corners": [3D], "radii": [r], "sections":
    [cut per straight run], "closed"} (corners of an open path: its two ends
    first and last, radius 0). None when the path has no straight run (a
    rounding that turns all along: kept as read)."""
    st = bp.stations
    n = len(st)
    if n < 6:
        return None
    width = max(bp.mean_width(), 1e-6)
    length = bp.length()
    pts = [s.c for s in st]
    runs = straight_runs(bp)
    ring = pts + [pts[0]] if bp.closed else pts
    if not runs or (bp.closed and len(runs) < 2):
        return None
    lines = []
    for i0, i1 in runs:
        span = i1 - i0
        cut = max(1, int(0.12 * span))
        ids = [(i % n) for i in range(i0 + cut, i1 - cut + 1)] or [i0 % n, i1 % n]
        sub = [st[i] for i in ids]
        p, d = _fit_line([s.c for s in sub])
        if _dot(d, _sub(ring[i1 % len(ring)] if not bp.closed else pts[i1 % n],
                        ring[i0] if not bp.closed else pts[i0 % n])) < 0:
            d = _mul(d, -1.0)
        sec_, _x, _up = _section(sub, p, d)
        lines.append({"p": p, "d": d, "ids": ids, "i0": i0, "i1": i1, "section": sec_})
    corners, radii = [], []
    m = len(lines)
    pairs = range(m) if bp.closed else range(m - 1)
    joints = []
    for k in pairs:
        L1, L2 = lines[k], lines[(k + 1) % m]
        K = _closest(L1["p"], L1["d"], L2["p"], L2["d"])
        phi = math.acos(max(-1.0, min(1.0, _dot(L1["d"], L2["d"]))))
        if K is None or phi < math.radians(1.0):
            K = _mul(_add(pts[L1["i1"] % n], pts[L2["i0"] % n]), 0.5)
            joints.append((K, 0.0))
            continue
        # the turn between them: its station nearest the corner gives the radius
        a, b = L1["i1"], L2["i0"] + (n if (bp.closed and L2["i0"] < L1["i1"]) else 0)
        between = [pts[i % n] for i in range(a, b + 1)] or [pts[a % n]]
        e = min(_len(_sub(q, K)) for q in between)
        r = e / max(1.0 / math.cos(0.5 * phi) - 1.0, 1e-9)
        joints.append((K, r))
    if bp.closed:
        corners = [j[0] for j in joints]
        radii = [j[1] for j in joints]
        # joint k joins run k and run k + 1; corner j (= joint j - 1) starts run j
        sections = [lines[k]["section"] for k in range(m)]
        corners = corners[-1:] + corners[:-1]
        radii = radii[-1:] + radii[:-1]
    else:
        L0, Ln = lines[0], lines[-1]
        start = _add(L0["p"], _mul(L0["d"], _dot(_sub(pts[0], L0["p"]), L0["d"])))
        end = _add(Ln["p"], _mul(Ln["d"], _dot(_sub(pts[-1], Ln["p"]), Ln["d"])))
        corners = [start] + [j[0] for j in joints] + [end]
        radii = [0.0] + [j[1] for j in joints] + [0.0]
        sections = [ln["section"] for ln in lines]
    pace = length / max(1, n - (0 if bp.closed else 1))
    return {"corners": [list(map(float, c)) for c in corners], "radii": [float(r) for r in radii],
            "sections": sections, "closed": bool(bp.closed), "pace": float(pace)}


def _clamp_radii(corners, radii, closed):
    """Radii that fit: on each run, the two turns at its ends share its length.
    v0.32.0 (PC test of 0.31.0: moving a corner changed its radius, 3.42 -> 3.15):
    a turn may use more than half a run when the other end uses less; only when
    both do not fit are both reduced, in proportion."""
    m = len(corners)
    out = list(radii) + [0.0] * max(0, m - len(radii))
    out = out[:m]
    tans = [0.0] * m
    for j in range(m):
        if not closed and (j == 0 or j == m - 1):
            out[j] = 0.0
            continue
        P, A, B = corners[j], corners[(j - 1) % m], corners[(j + 1) % m]
        d1, d2 = _unit(_sub(P, A)), _unit(_sub(B, P))
        phi = math.acos(max(-1.0, min(1.0, _dot(d1, d2))))
        if phi < 1e-3 or out[j] <= 0.0:
            out[j] = 0.0
            continue
        tans[j] = math.tan(0.5 * phi)
    factor = [1.0] * m
    for k in range(m if closed else m - 1):
        j0, j1 = k, (k + 1) % m
        L = 0.98 * _len(_sub(corners[j1], corners[j0]))
        need = out[j0] * tans[j0] + out[j1] * tans[j1]
        if need > L and need > 1e-12:
            f = L / need
            factor[j0] = min(factor[j0], f)
            factor[j1] = min(factor[j1], f)
    return [max(0.0, out[j] * factor[j]) for j in range(m)]


def _sec_lerp(s1, s2, f):
    out = {}
    for k in ("a", "b"):
        out[k] = [s1[k][i] + (s2[k][i] - s1[k][i]) * f for i in range(2)]
        out["n" + k] = list(_unit(_lerp(tuple(s1["n" + k]), tuple(s2["n" + k]), f)))
    out["turn"] = s1["turn"] + (s2["turn"] - s1["turn"]) * f
    out["up"] = list(_unit(_lerp(tuple(s1["up"]), tuple(s2["up"]), f)))
    return out


def rebuild(force, ups=None):
    """BevelPath from its force points: straight runs and circle arcs in the
    turns, both edges set by the cut of each run (blended through the turns).
    Also sets bp.pieces = [(first station, last station, "line" | "turn")]."""
    corners = [tuple(c) for c in force["corners"]]
    closed = bool(force["closed"])
    m = len(corners)
    if m < (3 if closed else 2):
        return None
    radii = _clamp_radii(corners, force.get("radii") or [0.0] * m, closed)
    sections = force["sections"]
    runs = m if closed else m - 1
    if len(sections) != runs:
        return None
    pace = max(float(force.get("pace") or 0.0), 1e-6)
    ref = None
    pieces = []          # (kind, sample function, length, run_from, run_to)
    tangent_pts = []
    for j in range(m):
        if not closed and (j == 0 or j == m - 1):
            tangent_pts.append((corners[j], corners[j], None))
            continue
        P, A, B = corners[j], corners[(j - 1) % m], corners[(j + 1) % m]
        d1, d2 = _unit(_sub(P, A)), _unit(_sub(B, P))
        phi = math.acos(max(-1.0, min(1.0, _dot(d1, d2))))
        r = radii[j]
        if r <= 1e-9 or phi < 1e-3:
            tangent_pts.append((P, P, None))
            continue
        # v0.32.0 (PC test of 0.31.0: a face edge moved 1 cm in on every run, the
        # quads of the turns went to 62-130 deg): an edge on the inner side of a
        # turn cannot come nearer its centre than 25 % of the radius, the turn
        # grows instead (then fits its runs again).
        inner = 0.0
        bis0 = _unit(_sub(d2, d1))
        for k_ in ((j - 1) % runs, j % runs):
            if not closed and not (0 <= k_ < runs):
                continue
            sec_ = sections[k_]
            up_ = _unit(tuple(sec_["up"]))
            x_ = _cross(up_, d1 if k_ == (j - 1) % runs else d2)
            sgn = 1.0 if _dot(x_, bis0) > 0 else -1.0
            for side in ("a", "b"):
                inner = max(inner, sgn * float(sec_[side][0]))
        if inner > 0.75 * r:
            r = inner / 0.75
            T_max = 0.98 * min(_len(_sub(P, A)), _len(_sub(B, P)))
            r = min(r, T_max / math.tan(0.5 * phi))
            radii[j] = r
        T = r * math.tan(0.5 * phi)
        ta, tb = _sub(P, _mul(d1, T)), _add(P, _mul(d2, T))
        bis = _unit(_sub(d2, d1))
        O = _add(P, _mul(bis, r / math.cos(0.5 * phi)))
        tangent_pts.append((ta, tb, (O, r, phi)))
    for k in range(runs):
        j0, j1 = k, (k + 1) % m
        a = tangent_pts[j0][1]
        b = tangent_pts[j1][0]
        pieces.append(("line", a, b, k))
        if tangent_pts[j1][2] is not None and (closed or j1 < m - 1):
            pieces.append(("turn", j1, None, k))
    stations, spans = [], []
    first_t = None
    for kind, a, b, k in pieces:
        if kind == "line":
            d = _unit(_sub(b, a))
            if _len(d) < 0.5:
                d = _unit(_sub(corners[(k + 1) % m], corners[k]))
            L = _len(_sub(b, a))
            count = max(1, int(round(L / pace)))
            samples = [(_lerp(a, b, i / float(count)), d, sections[k]) for i in range(count + 1)]
        else:
            j = a
            ta, tb, (O, r, phi) = tangent_pts[j]
            va, vb = _sub(ta, O), _sub(tb, O)
            P = corners[j]
            d1 = _unit(_sub(P, corners[(j - 1) % m]))
            d2 = _unit(_sub(corners[(j + 1) % m], P))
            L = r * phi
            count = max(2, int(round(L / pace)))
            ax = _unit(_cross(va, vb))
            samples = []
            for i in range(count + 1):
                f = i / float(count)
                ang = phi * f
                # rotate va about ax by ang (Rodrigues)
                c_, s_ = math.cos(ang), math.sin(ang)
                v = _add(_add(_mul(va, c_), _mul(_cross(ax, va), s_)), _mul(ax, _dot(ax, va) * (1 - c_)))
                t = _unit(_cross(ax, v))
                if _dot(t, d1) + _dot(t, d2) < 0:
                    t = _mul(t, -1.0)
                nxt = (k + 1) % runs
                sec_ = _sec_lerp(sections[k], sections[nxt], f)
                # v0.32.1 (PC test of 0.32.0: inner edge of the turns under the face,
                # 0.6 cm, once the flat lines were moved in): the cut's "up" turns
                # with the path (each run's up carried round the corner, then
                # blended), a plain blend shrinks its lean in the middle of a turn.
                def _rot(w, a_):
                    c2, s2 = math.cos(a_), math.sin(a_)
                    return _add(_add(_mul(w, c2), _mul(_cross(ax, w), s2)), _mul(ax, _dot(ax, w) * (1 - c2)))
                u1 = _rot(_unit(tuple(sections[k]["up"])), ang)
                u2 = _rot(_unit(tuple(sections[nxt]["up"])), ang - phi)
                sec_["up"] = list(_unit(_lerp(u1, u2, f)))
                samples.append((_add(O, v), t, sec_))
        i_start = len(stations)
        for i, (c, t, sec_) in enumerate(samples):
            if stations and i == 0:
                continue        # shared with the end of the previous piece
            stations.append(_make_station(c, t, sec_, ref))
        spans.append((max(0, i_start - 1) if i_start else 0, len(stations) - 1, kind))
    if closed and len(stations) > 2 and _len(_sub(stations[0].c, stations[-1].c)) < 1e-6:
        stations.pop()
        spans[-1] = (spans[-1][0], len(stations), spans[-1][2])     # ends on station 0
    ticks = set()
    for s0, s1, kind in spans:
        if kind == "turn":
            ticks.add(s0 % len(stations))
            ticks.add(s1 % len(stations))
    if not closed:
        ticks |= {0, len(stations) - 1}
    bp = BevelPath(stations, closed, sorted(ticks))
    bp.pieces = spans
    bp.force = dict(force, radii=radii)
    return bp


def _make_station(c, t, sec_, ref=None):
    """A station of the rebuilt path: the cut sec_ set at c, across the path t."""
    up0 = tuple(sec_["up"])
    up = _unit(_sub(up0, _mul(t, _dot(up0, t))))
    if _len(up) < 0.5:
        up = (0.0, 1.0, 0.0) if abs(t[1]) < 0.9 else (1.0, 0.0, 0.0)
        up = _unit(_sub(up, _mul(t, _dot(up, t))))
    x = _cross(up, t)
    na_l, nb_l = sec_["na"], sec_["nb"]
    a = _add(c, _add(_mul(x, sec_["a"][0]), _mul(up, sec_["a"][1])))
    b = _add(c, _add(_mul(x, sec_["b"][0]), _mul(up, sec_["b"][1])))
    na = _unit(_add(_mul(x, na_l[0]), _mul(up, na_l[1])))
    nb = _unit(_add(_mul(x, nb_l[0]), _mul(up, nb_l[1])))
    return Station(c, up, a, na, b, nb, sec_["turn"], t, x, _len(_sub(b, a)))


def straighten(bp):
    """The read path rebuilt from its force points (straight runs + turns), or
    the path as read when it has no straight run."""
    try:
        force = rectify(bp)
        nb = rebuild(force) if force is not None else None
    except (ValueError, ZeroDivisionError, IndexError, KeyError):
        nb = None
    return nb if nb is not None and len(nb.stations) >= 2 else bp


def counts(bp):
    """(straight runs, turns) of a rebuilt path."""
    pieces = bp.pieces or ()
    return sum(1 for p in pieces if p[2] == "line"), sum(1 for p in pieces if p[2] == "turn")
