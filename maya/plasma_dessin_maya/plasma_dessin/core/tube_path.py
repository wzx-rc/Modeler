"""Tube Path (v0.32.0) : un tube du scan lu en un clic (poignée, durite, barreau).

Romain, 6 déc 2026 16 h 20 : « Pour les cylindre il faut un composant aussi [...]
un click et détection autant avec des coupe end start qu'on peut ajuster (comme
le bevel composant) ». Carte : « Clic + détection » choisi.

Au clic : l'axe et le rayon du tube sous le curseur (normales d'un petit morceau
du scan autour du clic, puis une coupe en travers). Ensuite on avance le long de
l'axe, une coupe ronde à chaque pas : des rayons partent du centre vers la paroi,
un cercle est ajusté sur les points touchés. On s'arrête où le tube n'est plus
un tube (il rejoint le corps, il s'élargit, la coupe n'est plus ronde) : ce sont
les coupes de début et de fin, que l'on peut ensuite glisser le long du tube.
"""
import copy
import math

from .surface import ray_near

RAYS = 24            # rays around a cut
MIN_HITS = 0.7       # share of rays that must find the wall
RADIUS_DRIFT = 0.3   # a cut whose radius differs more than this from the median: not the tube
OVAL = 2.2           # longest / shortest distance to the wall of a cut, at most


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


def _basis(axis):
    h = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(h, axis))
    return u, _cross(axis, u)


class Cut:
    """A cut of the tube: centre, axis (along the tube), mean radius, and its
    shape: the distance to the wall at RAYS angles from u (a round, oval or
    rounded-box section; a jerrycan handle is an oval)."""

    def __init__(self, c, axis, r, rms=0.0, hits=1.0, u=None, profile=None):
        self.c, self.axis, self.r, self.rms, self.hits = c, axis, r, rms, hits
        self.u = u if u is not None else _basis(axis)[0]
        self.profile = profile or [r] * RAYS

    def angle_of(self, d):
        """Angle around the axis of direction d, from u."""
        v = _cross(self.axis, self.u)
        return math.atan2(_dot(d, v), _dot(d, self.u))

    def wall_toward(self, q):
        """Distance from the centre to the wall in the direction of point q."""
        return self.radius_at(self.angle_of(_sub(q, self.c)))

    def radius_at(self, ang):
        """Distance to the wall at angle ang (radians) from u, around the axis."""
        k = (ang % (2.0 * math.pi)) / (2.0 * math.pi) * len(self.profile)
        i = int(k) % len(self.profile)
        f = k - int(k)
        return self.profile[i] * (1 - f) + self.profile[(i + 1) % len(self.profile)] * f



class _CutsSnap(list):
    """Cuts kept for undo: equal when the centres and radii are (copies of the
    same cuts compare equal, so an untouched tube makes no undo step)."""

    def _sig(self):
        return [(tuple(round(v, 9) for v in q.c), round(q.r, 9)) for q in self]

    def __eq__(self, other):
        if not isinstance(other, list):
            return NotImplemented
        return len(self) == len(other) and self._sig() == _CutsSnap(other)._sig()

    def __ne__(self, other):
        eq = self.__eq__(other)
        return eq if eq is NotImplemented else not eq

    __hash__ = None

def _rays(surface, c, u, v, reach, lo, hi):
    out = []
    for k in range(RAYS):
        a = 2.0 * math.pi * k / RAYS
        d = _add(_mul(u, math.cos(a)), _mul(v, math.sin(a)))
        hit = ray_near(surface, c, d, reach)
        dist = _len(_sub(hit[0], c)) if hit is not None else None
        out.append(dist if dist is not None and lo <= dist <= hi else None)
    return out


def section(surface, c, axis, r_guess):
    """Cut of the tube around c, across axis: rays from the centre to the wall,
    the centre moved to the middle of what they touch, then read again. Cut or
    None (not a tube here: rays that find no wall, or a shape far from round)."""
    u, v = _basis(axis)
    for _ in range(2):
        d = _rays(surface, c, u, v, 2.2 * r_guess, 0.3 * r_guess, 2.0 * r_guess)
        got = [(k, x) for k, x in enumerate(d) if x is not None]
        if len(got) < MIN_HITS * RAYS:
            return None
        pts = [(x * math.cos(2 * math.pi * k / RAYS), x * math.sin(2 * math.pi * k / RAYS)) for k, x in got]
        mx = sum(p[0] for p in pts) / len(pts)
        my = sum(p[1] for p in pts) / len(pts)
        c = _add(c, _add(_mul(u, mx), _mul(v, my)))
    d = _rays(surface, c, u, v, 2.2 * r_guess, 0.3 * r_guess, 2.0 * r_guess)
    got = [x for x in d if x is not None]
    if len(got) < MIN_HITS * RAYS:
        return None
    # holes filled from the neighbours around
    prof = list(d)
    for k in range(RAYS):
        if prof[k] is None:
            a = next(prof[(k - j) % RAYS] for j in range(1, RAYS) if prof[(k - j) % RAYS] is not None)
            b = next(prof[(k + j) % RAYS] for j in range(1, RAYS) if prof[(k + j) % RAYS] is not None)
            prof[k] = 0.5 * (a + b)
    r = sum(prof) / RAYS
    if max(prof) > OVAL * min(prof):
        return None
    rms = math.sqrt(sum((x - r) ** 2 for x in prof) / RAYS)
    return Cut(c, axis, r, rms, len(got) / float(RAYS), u, prof)


def loose_section(surface, c, axis, med, like=None):
    """v0.32.3: a cut where the tube is open on one side (it merges into a plate
    or the body there, like the legs of the jerrycan's handle): the wall it still
    has is fitted by a circle (at least half the rays), the shape of the tube is
    kept from `like`. Cut or None."""
    u, v = _basis(axis)
    d = _rays(surface, c, u, v, 2.2 * med, 0.5 * med, 1.6 * med)
    pts = [(x * math.cos(2 * math.pi * k / RAYS), x * math.sin(2 * math.pi * k / RAYS))
           for k, x in enumerate(d) if x is not None]
    if len(pts) < 0.5 * RAYS:
        return None
    # Kasa fit: x^2 + y^2 + D x + E y + F = 0
    sxx = sum(p[0] * p[0] for p in pts)
    syy = sum(p[1] * p[1] for p in pts)
    sxy = sum(p[0] * p[1] for p in pts)
    sx = sum(p[0] for p in pts)
    sy = sum(p[1] for p in pts)
    n = float(len(pts))
    zz = [p[0] * p[0] + p[1] * p[1] for p in pts]
    bx = -sum(z * p[0] for z, p in zip(zz, pts))
    by = -sum(z * p[1] for z, p in zip(zz, pts))
    b1 = -sum(zz)
    m = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]]
    rhs = [bx, by, b1]
    det = (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
           + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    if abs(det) < 1e-12:
        return None

    def solve(col):
        mm = [row[:] for row in m]
        for i in range(3):
            mm[i][col] = rhs[i]
        return (mm[0][0] * (mm[1][1] * mm[2][2] - mm[1][2] * mm[2][1])
                - mm[0][1] * (mm[1][0] * mm[2][2] - mm[1][2] * mm[2][0])
                + mm[0][2] * (mm[1][0] * mm[2][1] - mm[1][1] * mm[2][0])) / det
    D, E, F = solve(0), solve(1), solve(2)
    cx, cy = -0.5 * D, -0.5 * E
    r2 = cx * cx + cy * cy - F
    if r2 <= 0:
        return None
    r = math.sqrt(r2)
    rms = math.sqrt(sum((math.hypot(p[0] - cx, p[1] - cy) - r) ** 2 for p in pts) / n)
    if rms > 0.12 * r or abs(r - med) > RADIUS_DRIFT * med:
        return None
    centre = _add(c, _add(_mul(u, cx), _mul(v, cy)))
    if like is not None and like.r > 1e-9:
        prof = [x * r / like.r for x in like.profile]
        cut = Cut(centre, axis, r, rms, len(pts) / float(RAYS), None, prof)
        cut.u = _unit(_sub(like.u, _mul(axis, _dot(like.u, axis))))
        if _len(cut.u) < 0.5:
            cut.u = u
    else:
        cut = Cut(centre, axis, r, rms, len(pts) / float(RAYS), u, None)
    cut.loose = True
    return cut


def _patch(surface, p, n, size, count=7):
    """Points and normals of the scan in a square of `size` around p, across n."""
    u, v = _basis(n)
    pts, nrm = [], []
    h = 0.5 * size
    for i in range(count):
        for j in range(count):
            a = (2.0 * i / (count - 1) - 1.0) * h
            b = (2.0 * j / (count - 1) - 1.0) * h
            o = _add(p, _add(_add(_mul(u, a), _mul(v, b)), _mul(n, size)))
            hit = ray_near(surface, o, _mul(n, -1.0), 2.0 * size)
            if hit is not None:
                pts.append(hit[0])
                nrm.append(hit[1])
    return pts, nrm


def _axis_from_normals(normals):
    """Direction the normals turn around (least spread of the normals): the axis."""
    m = [[0.0] * 3 for _ in range(3)]
    for n in normals:
        for i in range(3):
            for j in range(3):
                m[i][j] += n[i] * n[j]
    # smallest eigenvector by inverse power iteration on m + eps
    eps = 1e-9 * (m[0][0] + m[1][1] + m[2][2] + 1.0)
    a = [[m[i][j] + (eps if i == j else 0.0) for j in range(3)] for i in range(3)]
    det = (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
           + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    if abs(det) < 1e-18:
        return None
    inv = [[(a[(j + 1) % 3][(i + 1) % 3] * a[(j + 2) % 3][(i + 2) % 3]
             - a[(j + 1) % 3][(i + 2) % 3] * a[(j + 2) % 3][(i + 1) % 3]) / det for j in range(3)] for i in range(3)]
    x = (0.577, 0.577, 0.577)
    for _ in range(40):
        y = tuple(sum(inv[i][j] * x[j] for j in range(3)) for i in range(3))
        x = _unit(y)
    return x


def settle(surface, cut, passes=4):
    """Read a cut again around its own centre and size until it stops moving
    (a first guess too small sees only part of the wall)."""
    for _ in range(passes):
        nxt = section(surface, cut.c, cut.axis, 1.15 * max(cut.profile))
        if nxt is None:
            break
        moved = _len(_sub(nxt.c, cut.c))
        cut = nxt
        if moved < 0.01 * cut.r:
            break
    return cut


def first_cut(surface, p, n, step):
    """The cut under the click: axis from the normals of a growing patch, then
    the round cut, its radius searched from small to large. (Cut, why)."""
    n = _unit(n)
    big = 0.5 * (getattr(surface, "size", None) or 100.0 * step)
    size = 2.0 * step
    axis = None
    while size <= big:
        pts, nrm = _patch(surface, p, n, size)
        if len(pts) >= 12 and max(1.0 - abs(_dot(q, n)) for q in nrm) >= 0.03:
            axis = _axis_from_normals(nrm)
            if axis is not None:
                break
        size *= 2.0
    if axis is None:
        return None, "no round tube under the click (flat here)"
    r = max(step, 0.1 * size)
    while r <= big:
        cut = section(surface, _sub(p, _mul(n, r)), axis, r)
        if cut is not None and abs(_len(_sub(p, cut.c)) - cut.wall_toward(p)) < 0.25 * cut.r:
            return settle(surface, cut), ""
        r *= 1.4
    return None, "no round tube under the click (the cut across is not a circle)"


class TubePath:
    """A tube read on the scan: its cuts, from start to end."""

    def __init__(self, cuts, closed=False, start=0.0, end=None, scale=1.0):
        self.cuts = cuts
        self.closed = closed
        self.start = start                 # trimmed start, along the centre line
        self.end = self.length() if end is None else float(end)
        self.scale = scale                 # the wall pushed out / in (radius handle)
        self._rad = None
        self._grow = {}                    # reading further past an end (extend)
        # v0.35.0 (Romain 18 h 25: « Avec shift on peut faire une nouvelle
        # extension dans la continuité, avec un nouvel anneau qu'on peut scale
        # radius avec Shift + drag. CTRL + Drag change la segmentation de tout le
        # mesh »): rings in between ([abscissa, radius factor]), the factor of
        # the start / end rings, and the segmentation (around, length of quads)
        self.joints = []
        self.start_scale = 1.0
        self.end_scale = 1.0
        self.around = None                 # None: from Rounding (BAKE page)
        self.along = 1.0                   # quad length factor along the tube
        # v0.35.1: direction of the straight part past each end (None: the
        # curve's own tangent). A Shift extension keeps the depth it is drawn at.
        self.dirs = [None, None]           # [before the start, past the end]

    def centre(self):
        return [c.c for c in self.cuts]

    def length(self):
        pts = self.centre() + ([self.cuts[0].c] if self.closed and self.cuts else [])
        return sum(_len(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1))

    def read_radius(self):
        """The radius of the tube read on the scan: one value for the whole tube
        (v0.34.0, Romain 18 h: « il ne faut pas matcher le scan, il faut juste
        prendre la moyenne et faire que ça reste un tube parfaitement avec le même
        rayon tout du long »)."""
        if self._rad is None:
            r = sorted(c.r for c in self.cuts)
            self._rad = r[len(r) // 2] if r else 0.0
        return self._rad

    def radius(self):
        return self.read_radius() * self.scale

    def rings(self):
        """[(abscissa, factor)] of the start ring, the joints and the end ring."""
        a, b = self.span()
        if self.closed:
            return [(a, 1.0), (b, 1.0)]
        js = sorted((min(max(x, a), b), f) for x, f in self.joints)
        return [(a, self.start_scale)] + js + [(b, self.end_scale)]

    def radius_at(self, x):
        """Radius at abscissa x: the tube's, times the ring factors (straight in
        between two rings: a cone; the same past the end rings)."""
        rs = self.rings()
        f = rs[0][1]
        if x >= rs[-1][0]:
            f = rs[-1][1]
        else:
            for (x0, f0), (x1, f1) in zip(rs, rs[1:]):
                if x0 <= x <= x1:
                    f = f0 if x1 - x0 < 1e-9 else f0 + (f1 - f0) * (x - x0) / (x1 - x0)
                    break
        return self.radius() * f

    def state(self):
        """What the edit changes (for undo). v0.35.1 (PC test of 0.35.0: Ctrl+Z
        gave the end back but not the read part a pulled ring had cut): the
        cuts read on the scan are part of it."""
        return {"start": self.start, "end": self.end, "scale": self.scale,
                "joints": [list(j) for j in self.joints], "start_scale": self.start_scale,
                "end_scale": self.end_scale, "around": self.around, "along": self.along,
                "cuts": _CutsSnap(copy.deepcopy(self.cuts)), "grow": copy.deepcopy(self._grow),
                "dirs": list(self.dirs)}

    def set_state(self, st):
        self.start, self.end, self.scale = st["start"], st["end"], st["scale"]
        self.joints = [list(j) for j in st["joints"]]
        self.start_scale, self.end_scale = st["start_scale"], st["end_scale"]
        self.around, self.along = st["around"], st["along"]
        if "cuts" in st:
            self.cuts = copy.deepcopy(list(st["cuts"]))
            self._grow = copy.deepcopy(st.get("grow") or {})
            self._rad = None
        self.dirs = list(st.get("dirs") or [None, None])

    def cuts_at(self, x):
        """(cut before, cut after, fraction) at abscissa x (an end cut past the ends)."""
        if not self.closed and self.cuts:
            if x <= 0.0:
                return self.cuts[0], self.cuts[0], 0.0
            if x >= self.length():
                return self.cuts[-1], self.cuts[-1], 0.0
        pts = self.centre() + ([self.cuts[0].c] if self.closed else [])
        cuts = self.cuts + ([self.cuts[0]] if self.closed else [])
        acc = 0.0
        for i in range(len(pts) - 1):
            seg = _len(_sub(pts[i + 1], pts[i]))
            if acc + seg >= x or i == len(pts) - 2:
                f = 0.0 if seg < 1e-12 else max(0.0, min(1.0, (x - acc) / seg))
                return cuts[i], cuts[i + 1], f
            acc += seg
        return self.cuts[0], self.cuts[0], 0.0

    def at(self, x):
        """(centre, axis, radius) at abscissa x along the centre line. v0.33.0
        (Romain, 17 h 14: « continuer la longueur du tube »): before 0 and past
        the length, the tube goes on straight along its end axis."""
        if not self.closed and self.cuts:
            L = self.length()
            if x < 0.0 or x > L:
                end = self.cuts[0] if x < 0.0 else self.cuts[-1]
                over = x if x < 0.0 else x - L
                own = self.dirs[1 if x > L else 0]
                ax = self.at(L if x > L else 0.0)[1]     # the curve's own tangent: no kink
                if own is not None and _dot(own, ax) < 1.0 - 1e-9:
                    # v0.35.1: a Shift extension bends from the tangent to its
                    # own direction over a few radii (a kink folds the quads)
                    t0, t1 = ax, tuple(own)
                    b = 3.0 * max(self.read_radius(), 1e-6) * (1.0 if over > 0 else -1.0)
                    k = min(1.0, over / b)
                    m = min(abs(over), abs(b)) * (1.0 if over > 0 else -1.0)
                    pos = _add(_add(end.c, _mul(t0, m)), _mul(_sub(t1, t0), m * m / (2.0 * b)))
                    if abs(over) > abs(b):
                        pos = _add(pos, _mul(t1, over - b))
                    return pos, _unit(_add(_mul(t0, 1.0 - k), _mul(t1, k))), self.radius_at(x)
                if own is not None:
                    ax = tuple(own)
                return _add(end.c, _mul(ax, over)), ax, self.radius_at(x)
        pts = self.centre() + ([self.cuts[0].c] if self.closed else [])
        cuts = self.cuts + ([self.cuts[0]] if self.closed else [])
        acc = 0.0
        for i in range(len(pts) - 1):
            seg = _len(_sub(pts[i + 1], pts[i]))
            if acc + seg >= x or i == len(pts) - 2:
                f = 0.0 if seg < 1e-12 else max(0.0, min(1.0, (x - acc) / seg))
                # v0.34.0: a smooth curve through the centres (Catmull-Rom) and
                # its own tangent, so the rings stay square to the tube in bends
                n = len(pts)
                p0 = pts[i - 1] if i > 0 else (pts[n - 2] if self.closed else _sub(_mul(pts[i], 2.0), pts[i + 1]))
                p3 = pts[i + 2] if i + 2 < n else (pts[1] if self.closed else _sub(_mul(pts[i + 1], 2.0), pts[i]))
                p1, p2 = pts[i], pts[i + 1]
                f2, f3 = f * f, f * f * f
                c = _mul(_add(_add(_mul(p1, 2.0), _mul(_sub(p2, p0), f)),
                              _add(_mul(_add(_sub(_mul(p0, 2.0), _mul(p1, 5.0)), _sub(_mul(p2, 4.0), p3)), f2),
                                   _mul(_add(_sub(_mul(p1, 3.0), p0), _sub(p3, _mul(p2, 3.0))), f3))), 0.5)
                dc = _mul(_add(_sub(p2, p0),
                               _add(_mul(_add(_sub(_mul(p0, 2.0), _mul(p1, 5.0)), _sub(_mul(p2, 4.0), p3)), 2.0 * f),
                                    _mul(_add(_sub(_mul(p1, 3.0), p0), _sub(p3, _mul(p2, 3.0))), 3.0 * f2))), 0.5)
                ax = _unit(dc)
                if _len(ax) < 0.5:
                    ax = _unit(_sub(p2, p1))
                return c, ax, self.radius_at(x)
            acc += seg
        c = self.cuts[0]
        return c.c, c.axis, self.radius_at(x)

    def cut_at(self, x, keep_end):
        """v0.34.1: the read part cut at abscissa x, the side toward keep_end
        (True: the start side is kept, the cuts past x go). A cut is put at x.
        Returns the shift of the abscissas (x when the start side goes)."""
        L = self.length()
        x = max(0.0, min(L, x))
        c, ax, _r = self.at(x)
        here = Cut(c, ax, self.read_radius(), 0.0, 1.0, None, [self.read_radius()] * RAYS)
        acc, pos = 0.0, [0.0]
        for i in range(len(self.cuts) - 1):
            acc += _len(_sub(self.cuts[i + 1].c, self.cuts[i].c))
            pos.append(acc)
        gap = 0.3 * self.read_radius()      # no cut right next to the new end
        if keep_end:
            kept = [q for q, p in zip(self.cuts, pos) if p < x - gap] + [here]
        else:
            rest = [(q, p) for q, p in zip(self.cuts, pos) if p > x + gap]
            kept = [here] + [q for q, _p in rest]
        if len(kept) < 2:
            return 0.0
        self.cuts = kept
        self._rad = None
        self._grow[bool(keep_end)] = {"leg": True, "done": True, "run": 0.0, "axis": None}
        self.dirs[1 if keep_end else 0] = None
        if keep_end:
            return 0.0
        # the abscissas of the part kept shift by what went before it
        return rest[0][1] - _len(_sub(rest[0][0].c, here.c))

    def span(self):
        """(start, end) abscissas of the part kept (all of it for a loop)."""
        return (0.0, self.length()) if self.closed else (self.start, self.end)

    def wall(self, x, d):
        """Point of the wall at abscissa x, toward direction d (across the axis):
        a round tube, one radius all along (v0.34.0)."""
        c, ax, r = self.at(x)
        d = _unit(_sub(d, _mul(ax, _dot(d, ax))))
        return _add(c, _mul(d, r))

    def ring(self, x, count=24, lift=0.0):
        """The wall around the tube at abscissa x (closed polyline, first point
        repeated). lift: drawn that much out of the wall (a fraction of the
        radius), so it is seen over the scan the tube lies on (v0.35.1)."""
        c, ax, r = self.at(x)                 # once (v0.35.1: not per point)
        u, v = _basis(ax)
        rr = r * (1.0 + lift)
        out = [_add(c, _mul(_add(_mul(u, math.cos(2.0 * math.pi * k / count)),
                                 _mul(v, math.sin(2.0 * math.pi * k / count))), rr)) for k in range(count)]
        return out + out[:1]

    def centre_line(self, x0=None, x1=None, count=None):
        """Centre points from x0 to x1 (the kept part by default)."""
        a, b = self.span()
        x0 = a if x0 is None else x0
        x1 = b if x1 is None else x1
        count = count or max(2, min(200, len(self.cuts) + 1))
        return [self.at(x0 + (x1 - x0) * i / float(count - 1))[0] for i in range(count)]

    def wall_lines(self, lines=4, count=None, lift=0.0):
        """A few lines along the wall of the kept part (parallel-transported, no twist)."""
        a, b = self.span()
        count = count or max(2, min(120, len(self.cuts) + 1))
        out = [[] for _ in range(lines)]
        frame_u = None
        for i in range(count):
            x = a + (b - a) * i / float(count - 1)
            c, ax, r = self.at(x)                 # once per place (v0.35.1)
            rr = r * (1.0 + lift)
            if frame_u is None:
                frame_u = _basis(ax)[0]
            u = _unit(_sub(frame_u, _mul(ax, _dot(frame_u, ax))))
            if _len(u) < 0.5:
                u = _basis(ax)[0]
            frame_u = u
            v = _cross(ax, u)
            for k in range(lines):
                t = 2.0 * math.pi * k / lines
                out[k].append(_add(c, _mul(_add(_mul(u, math.cos(t)), _mul(v, math.sin(t))), rr)))
        return out

    def nearest(self, q):
        """Abscissa of the centre line nearest to point q."""
        pts = self.centre() + ([self.cuts[0].c] if self.closed else [])
        best, bx, acc = None, 0.0, 0.0
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            ab = _sub(b, a)
            L2 = _dot(ab, ab)
            t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, _dot(_sub(q, a), ab) / L2))
            d = _len(_sub(q, _add(a, _mul(ab, t))))
            if best is None or d < best:
                best, bx = d, acc + t * math.sqrt(L2)
            acc += math.sqrt(L2)
        return bx

    def to_dict(self):
        r = lambda v: [round(float(x), 5) for x in v]   # noqa: E731
        d = {"closed": self.closed, "start": round(self.start, 5), "end": round(self.end, 5),
             "scale": round(self.scale, 5),
             "cuts": [{"c": r(c.c), "a": r(c.axis), "r": round(c.r, 5), "u": r(c.u), "p": r(c.profile)}
                      for c in self.cuts]}
        if self.joints:
            d["joints"] = [[round(x, 5), round(f, 5)] for x, f in self.joints]
        if self.start_scale != 1.0 or self.end_scale != 1.0:
            d["ring_scale"] = [round(self.start_scale, 5), round(self.end_scale, 5)]
        if self.around:
            d["around"] = int(self.around)
        if self.along != 1.0:
            d["along"] = round(self.along, 5)
        if any(v is not None for v in self.dirs):
            d["dirs"] = [r(v) if v is not None else None for v in self.dirs]
        return d

    @classmethod
    def from_dict(cls, d):
        cuts = [Cut(tuple(c["c"]), tuple(c["a"]), float(c["r"]), u=tuple(c["u"]) if c.get("u") else None,
                    profile=[float(x) for x in c["p"]] if c.get("p") else None) for c in d.get("cuts") or ()]
        tp = cls(cuts, bool(d.get("closed")), float(d.get("start", 0.0)), d.get("end"),
                 float(d.get("scale", 1.0) or 1.0))
        tp.joints = [[float(x), float(f)] for x, f in d.get("joints") or ()]
        rs = d.get("ring_scale") or (1.0, 1.0)
        tp.start_scale, tp.end_scale = float(rs[0]), float(rs[1])
        tp.around = int(d["around"]) if d.get("around") else None
        tp.along = float(d.get("along", 1.0) or 1.0)
        tp.dirs = [tuple(v) if v else None for v in (d.get("dirs") or (None, None))]
        return tp


def _smooth(cuts, closed, passes=3):
    """Centre line and radius without the scan's noise (the radius stays one
    value along a straight tube: median over a few cuts)."""
    n = len(cuts)
    if n < 5:
        return
    for _ in range(passes):
        cs = []
        for i in range(n):
            a = cuts[(i - 1) % n] if (closed or i > 0) else cuts[i]
            b = cuts[(i + 1) % n] if (closed or i < n - 1) else cuts[i]
            cs.append(_mul(_add(_add(a.c, b.c), _mul(cuts[i].c, 2.0)), 0.25))
        for c, q in zip(cuts, cs):
            c.c = q
    rs = [c.r for c in cuts]
    for i in range(n):
        w = [rs[(i + k) % n] for k in range(-3, 4) if closed or 0 <= i + k < n]
        m = sorted(w)[len(w) // 2]
        if cuts[i].r > 1e-12:
            cuts[i].profile = [x * m / cuts[i].r for x in cuts[i].profile]
        cuts[i].r = m
    for i in range(n):
        a = cuts[(i - 1) % n] if (closed or i > 0) else cuts[i]
        b = cuts[(i + 1) % n] if (closed or i < n - 1) else cuts[i]
        t = _unit(_sub(b.c, a.c))
        if _len(t) > 0.5:
            cuts[i].axis = t


def _rotate(v, axis, ang):
    c, s_ = math.cos(ang), math.sin(ang)
    return _add(_add(_mul(v, c), _mul(_cross(axis, v), s_)), _mul(axis, _dot(axis, v) * (1 - c)))


def _shape_gap(a, b):
    """How far the shape of cut a is from b's (at a's size), best of a few turns."""
    if not a.profile or not b.profile or b.r < 1e-9:
        return 0.0
    k = a.r / b.r
    best = None
    for sh in range(-2, 3):
        g = math.sqrt(sum((a.profile[i] - k * b.profile[(i + sh) % RAYS]) ** 2 for i in range(RAYS)) / RAYS)
        best = g if best is None else min(best, g)
    return best


def _try(surface, cur, way, med, d, step_len, loose=False):
    """Next cut going from cur along d (unit, the way of travel), or None."""
    guess = _add(cur.c, _mul(d, step_len))
    if loose:
        nxt = loose_section(surface, guess, _mul(d, way), med, cur)
        if nxt is None:
            return None
        t = _unit(_sub(nxt.c, cur.c))
        if _dot(t, d) < 0.5 or _dot(t, _mul(cur.axis, way)) < 0.2:
            return None
        # the circle of a half-open cut stays on the way it was looked for along
        # (at an open end of the tube, it would slide sideways)
        off = _sub(nxt.c, guess)
        if _len(_sub(off, _mul(d, _dot(off, d)))) > 0.35 * step_len:
            return None
        ax = _unit(_add(_mul(t, way), _mul(d, way)))
        again = loose_section(surface, nxt.c, ax, med, cur)
        nxt = again or nxt
        nxt.axis = ax
        return nxt
    nxt = section(surface, guess, _mul(d, way), med)
    if nxt is None or abs(nxt.r - med) > RADIUS_DRIFT * med:
        return None
    if nxt.rms > 0.12 * nxt.r and _shape_gap(nxt, cur) > 0.04 * nxt.r:
        return None     # v0.33.2: neither round nor the tube's shape (a leg open on one side, read wrong)
    t = _unit(_sub(nxt.c, cur.c))
    if _dot(t, d) < 0.5 or _dot(t, _mul(cur.axis, way)) < 0.2:
        return None
    off = _sub(nxt.c, guess)
    if _len(_sub(off, _mul(d, _dot(off, d)))) > 0.35 * step_len and _dot(d, _mul(cur.axis, way)) < 0.999:
        return None     # a turned cut that slides sideways: an open end, not a bend
    ax = _unit(_add(_mul(t, way), _mul(d, way)))
    again = section(surface, nxt.c, ax, med)
    if again is not None and abs(again.r - med) <= RADIUS_DRIFT * med:
        nxt = again
    nxt.axis = ax
    return nxt


def _advance(surface, cur, way, med, pace, prev=None):
    """v0.32.3 (Romain, 17 h 14: « Essaie de continuer la longueur du tube »): the
    next cut along the tube. Straight on (bent like the last step) first; in a
    bend, where the straight cut misses the wall, shorter steps and the axis
    turned by 12 to 60 degrees all around, with cuts open on one side (the
    tube merging into a plate or the body): the roundest one found goes on."""
    d0 = _mul(cur.axis, way)
    d = d0
    if prev is not None:
        # keep turning as the last step did (a bend of constant radius)
        bend = _cross(_mul(prev.axis, way), d0)
        if _len(bend) > 1e-6:
            ang = math.asin(min(1.0, _len(bend)))
            d = _unit(_rotate(d0, _unit(bend), ang))
    for cand in (d, d0):
        nxt = _try(surface, cur, way, med, cand, pace)
        if nxt is not None:
            return nxt
    u, v = _basis(d0)
    # open on one side (merging into a plate): the wall that is left, a circle
    for cand in (d, d0):
        nxt = _try(surface, cur, way, med, cand, pace, loose=True)
        if nxt is not None:
            return nxt
    for tilt in (8.0, 16.0, 25.0):       # v0.33.1: no sharp turn on a half-open cut
        best, score = None, None
        for k in range(8):
            az = 2.0 * math.pi * k / 8
            side = _add(_mul(u, math.cos(az)), _mul(v, math.sin(az)))
            cand = _unit(_add(_mul(d0, math.cos(math.radians(tilt))), _mul(side, math.sin(math.radians(tilt)))))
            nxt = _try(surface, cur, way, med, cand, 0.5 * pace, loose=True)
            if nxt is not None and (score is None or nxt.rms < score):
                best, score = nxt, nxt.rms
        if best is not None:
            return best
    return None


def _wall_gap(surface, cut):
    """Median distance from the wall of the cut (its profile) to the scan."""
    v = _cross(cut.axis, cut.u)
    gaps = []
    for k in range(0, RAYS, 2):
        a = 2.0 * math.pi * k / RAYS
        d = _add(_mul(cut.u, math.cos(a)), _mul(v, math.sin(a)))
        w = cut.radius_at(a)
        hit = ray_near(surface, cut.c, d, 2.0 * w)
        if hit is not None:
            gaps.append(abs(_len(_sub(hit[0], cut.c)) - w))
    if len(gaps) < 4:
        return float("inf")
    gaps.sort()
    return gaps[len(gaps) // 2]


def _leg(surface, cur, way, med, pace, quick=False):
    """v0.33.2 (PC test of 0.33.1: the elbow was found or not depending on where
    the click fell): past a tight elbow, the tube goes on as a leg merging into
    the body, open on one side (no closed cut there). The leg is looked for as
    such: half-open cuts in a direction turned 30 to 100 degrees from cur, a
    little past it, kept only if two more along the same line confirm it. Then
    the leg is read down to its end, and joined to cur by a smooth arc. [cuts]
    (arc + leg) or None; _leg.score says how good (lower is better)."""
    a = _mul(cur.axis, way)
    u, v = _basis(a)
    best, score = None, None
    tilts = (90.0, 75.0, 60.0, 45.0, 30.0) if quick else (90.0, 75.0, 60.0, 45.0, 30.0, 15.0)
    around = 12
    for tilt in tilts:
        t = math.radians(tilt)
        for k in range(around):
            az = 2.0 * math.pi * k / around
            side = _add(_mul(u, math.cos(az)), _mul(v, math.sin(az)))
            d = _unit(_add(_mul(a, math.cos(t)), _mul(side, math.sin(t))))
            for s1 in (0.0, 0.75, 1.5):
                for s2 in ((1.5,) if quick else (1.5, 2.5)):
                    q = _add(cur.c, _add(_mul(a, s1 * med), _mul(d, s2 * med)))
                    c1 = loose_section(surface, q, d, med, cur)
                    if c1 is None:
                        continue
                    off = _sub(c1.c, q)
                    if _len(_sub(off, _mul(d, _dot(off, d)))) > 0.6 * med:
                        continue
                    run = [c1]
                    for j in (1, 2):
                        cj = loose_section(surface, _add(c1.c, _mul(d, j * 0.8 * med)), d, med, cur)
                        if cj is None:
                            break
                        run.append(cj)
                    if len(run) < 3:
                        continue
                    line = _unit(_sub(run[2].c, run[0].c))
                    if _dot(line, d) < 0.9:
                        continue
                    if _dot(_sub(run[0].c, cur.c), a) < -0.25 * med:
                        continue        # behind cur: the bar itself
                    sc = sum(c.rms / c.r for c in run) / 3.0 + 0.3 * (1.0 - _dot(line, d))
                    if score is None or sc < score:
                        best, score = (run[0], line), sc
    if best is None:
        return None
    _leg.score = score
    top, d = best
    # up the leg toward the elbow, as far as its cuts go on
    for _ in range(6):
        c = loose_section(surface, _sub(top.c, _mul(d, 0.5 * pace)), d, med, cur)
        if c is None or _dot(_sub(c.c, cur.c), a) < 0.0 or _len(_sub(c.c, cur.c)) < 1.2 * med:
            break
        top = c
    # down the leg, to where it stops being a tube (the body)
    leg = [top]
    for _ in range(int(20.0 * med / pace)):
        last = leg[-1]
        ax = d if len(leg) < 3 else _unit(_sub(leg[-1].c, leg[-3].c))
        c = loose_section(surface, _add(last.c, _mul(ax, pace)), ax, med, cur)
        if c is None or _dot(_unit(_sub(c.c, last.c)), d) < math.cos(math.radians(25.0)):
            break
        leg.append(c)
    for i, c in enumerate(leg):
        c.leg = True          # read as a leg: its open side is the body
        nb = leg[min(i + 1, len(leg) - 1)].c if len(leg) > 1 else _add(c.c, d)
        pb = leg[max(i - 1, 0)].c if len(leg) > 1 else c.c
        ax = _unit(_sub(nb, pb)) if _len(_sub(nb, pb)) > 1e-9 else d
        c.axis = _mul(ax, way)
    # the arc: a cubic from cur (along a) to the top of the leg (along d)
    p0, p3 = cur.c, top.c
    h = 0.5 * _len(_sub(p3, p0))
    p1, p2 = _add(p0, _mul(a, h)), _sub(p3, _mul(d, h))

    def bez(f):
        g = 1.0 - f
        return _add(_add(_mul(p0, g * g * g), _mul(p1, 3 * g * g * f)), _add(_mul(p2, 3 * g * f * f), _mul(p3, f * f * f)))
    span = sum(_len(_sub(bez((i + 1) / 20.0), bez(i / 20.0))) for i in range(20))
    count = max(1, int(round(span / pace)))
    out = []
    for i in range(1, count):
        f = i / float(count)
        c = bez(f)
        ax = _unit(_sub(bez(min(1.0, f + 0.02)), bez(max(0.0, f - 0.02))))
        mid = Cut(c, _mul(ax, way), cur.r * (1 - f) + top.r * f, 0.0, 1.0, None,
                  [x * (1 - f) + y * f for x, y in zip(cur.profile, top.profile)])
        mid.u = _unit(_sub(cur.u, _mul(mid.axis, _dot(cur.u, mid.axis))))
        if _len(mid.u) < 0.5:
            mid.u = _basis(mid.axis)[0]
        mid.loose = True
        out.append(mid)
    return out + leg


_leg.score = 0.0


def _elbow(surface, cur, way, med, pace):
    """A tight elbow (bend radius about the tube's): no cut in it is round, the
    tube is found again past it. Cuts are looked for at the end of circular
    bends of 45 to 90 degrees all around (closed, or open on one side); the
    roundest one found is joined to cur by cuts along the arc. [cuts] or None
    (_elbow.score: how good the landing is, lower is better)."""
    d0 = _mul(cur.axis, way)
    u, v = _basis(d0)
    best, score = None, None
    for turn in (90.0, 75.0, 60.0, 45.0):
        th = math.radians(turn)
        for rad in (1.0, 1.5, 2.2, 3.0):
            R = rad * med
            for k in range(12):
                az = 2.0 * math.pi * k / 12
                side = _add(_mul(u, math.cos(az)), _mul(v, math.sin(az)))
                c = _add(cur.c, _add(_mul(d0, R * math.sin(th)), _mul(side, R * (1.0 - math.cos(th)))))
                ax_dir = _unit(_add(_mul(d0, math.cos(th)), _mul(side, math.sin(th))))
                # past the elbow, a closed round cut (v0.33.1: a half-open one
                # let it turn along the plate toward the next bar)
                cut = section(surface, c, _mul(ax_dir, way), med)
                if cut is None or abs(cut.r - med) > 0.25 * med:     # v0.33.1: not the swell of a junction
                    continue
                if _dot(_sub(cut.c, cur.c), d0) <= 0.2 * med or _len(_sub(cut.c, c)) > 0.35 * R:
                    continue
                cut.axis = _mul(ax_dir, way)
                if _wall_gap(surface, cut) > 0.12 * cut.r:
                    continue
                sc = cut.rms / max(cut.r, 1e-9) + 0.05 * rad - 0.002 * turn   # the fullest turn
                if score is None or sc < score:
                    best, score = (cut, side, th, R), sc
    if best is None:
        return None
    _elbow.score = score
    cut, side, th, R = best
    count = max(1, int(round(R * th / pace)))
    out = []
    for i in range(1, count):
        f = i / float(count)
        a = th * f
        c = _add(cur.c, _add(_mul(d0, R * math.sin(a)), _mul(side, R * (1.0 - math.cos(a)))))
        ax = _unit(_add(_mul(d0, math.cos(a)), _mul(side, math.sin(a))))
        mid = Cut(c, _mul(ax, way), cur.r * (1 - f) + cut.r * f, 0.0, 1.0, None,
                  [x * (1 - f) + y * f for x, y in zip(cur.profile, cut.profile)])
        mid.u = _unit(_sub(cur.u, _mul(mid.axis, _dot(cur.u, mid.axis))))
        if _len(mid.u) < 0.5:
            mid.u = _basis(mid.axis)[0]
        mid.loose = True
        out.append(mid)
    out.append(cut)
    return out


def _ease_bends(cuts, r, closed=False, ratio=1.6, passes=60, pop=True):
    """v0.34.0: a round tube of radius r cannot bend tighter than about r (its
    inner wall would fold, quads of 16-165 degrees): where the centre line turns
    tighter than ratio x r, it is relaxed (the corner of the bend cut a little;
    the scan is not matched there, the tube stays a tube). The ends stay."""
    n = len(cuts)
    if n < 4 or r <= 0:
        return

    def rho(i):
        a, b, c = cuts[(i - 1) % n].c, cuts[i].c, cuts[(i + 1) % n].c
        u, v = _sub(b, a), _sub(c, b)
        la, lb = _len(u), _len(v)
        if la < 1e-9 or lb < 1e-9:
            return float("inf")
        th = math.acos(max(-1.0, min(1.0, _dot(u, v) / (la * lb))))
        return float("inf") if th < 1e-6 else 0.5 * (la + lb) / th
    idx = range(n) if closed else range(1, n - 1)
    for _ in range(passes):
        tight = [i for i in idx if rho(i) < ratio * r]
        if not tight:
            break
        zone = set()
        for i in tight:
            for k in (-2, -1, 0, 1, 2):
                j = (i + k) % n if closed else i + k
                if closed or 0 < j < n - 1:
                    zone.add(j)
        new = {j: _mul(_add(_add(cuts[(j - 1) % n].c, cuts[(j + 1) % n].c), _mul(cuts[j].c, 2.0)), 0.25)
               for j in zone}
        for j, q in new.items():
            cuts[j].c = q
    if not closed and pop:
        # still too tight next to an end (the end cut does not move): that end
        # is dropped, the tube is shorter there (its ring can be pulled again)
        while n > 4 and rho(n - 2) < ratio * r:
            cuts.pop()
            n -= 1
        while n > 4 and rho(1) < ratio * r:
            cuts.pop(0)
            n -= 1
    idx = range(n) if closed else range(1, n - 1)
    for i in idx:
        t = _unit(_sub(cuts[(i + 1) % n].c, cuts[(i - 1) % n].c))
        if _len(t) > 0.5:
            cuts[i].axis = t


_elbow.score = 0.0


def trace(surface, p, n, step=None, max_cuts=600):
    """TubePath from a click on a tube (point p, normal n toward the eye), or
    None (trace.why says why)."""
    from .bevel_path import scales
    step = step or scales(surface)[0]
    first, why = first_cut(surface, p, n, step)
    if first is None:
        trace.why = why
        return None
    pace = max(0.5 * first.r, step)
    out = {1.0: [], -1.0: []}
    bent = {1.0: 0, -1.0: 0}
    closed = False
    for way in (1.0, -1.0):
        cur = first
        rs = [first.r]
        prev = None
        loose_run = 0.0
        run_axis = None
        elbows = 0
        for _ in range(max_cuts):
            med = sorted(rs)[len(rs) // 2]
            nxt = _advance(surface, cur, way, med, pace, prev)
            stop = nxt is None
            if not stop and getattr(nxt, "loose", False):
                if run_axis is None:
                    run_axis = cur.axis
                # half-open cuts carry the tube through an elbow or down a leg,
                # not across a whole plate nor round a corner (v0.33.1, PC test
                # of 0.33.0: 8 radii in a row went across to the next bar)
                if _dot(nxt.axis, run_axis) < math.cos(math.radians(35.0)) or \
                        loose_run + _len(_sub(nxt.c, cur.c)) > 4.0 * med:
                    stop = True
            if stop:
                bend = None
                if not elbows:
                    # past the last closed cut (the half-open ones after it may
                    # already lean into the plate): a leg open on one side
                    # (v0.33.2), else a closed tube past a tight elbow
                    keep = len(out[way])
                    while keep and getattr(out[way][keep - 1], "loose", False):
                        keep -= 1
                    base = out[way][keep - 1] if keep else first
                    leg = _leg(surface, base, way, med, pace)
                    if leg is not None:
                        del out[way][keep:]
                        out[way].extend(leg)
                        bent[way] = 1
                        break
                    bend = _elbow(surface, base, way, med, pace)
                    if bend is not None:
                        del out[way][keep:]
                if bend is None:
                    break
                elbows += 1          # one elbow each way (a handle: one at each end)
                bent[way] = elbows
                out[way].extend(bend[:-1])
                nxt = bend[-1]
                run_axis = None
                loose_run = 0.0      # the elbow ends on a closed cut
            elif getattr(nxt, "loose", False):
                loose_run += _len(_sub(nxt.c, cur.c))
            else:
                loose_run = 0.0
                run_axis = None
            prev = cur
            out[way].append(nxt)
            rs.append(nxt.r)
            cur = nxt
            if len(out[way]) > 6 and _len(_sub(nxt.c, first.c)) < 1.5 * pace:
                closed = True
                break
        if closed:
            out[-1.0] = []
            break
    cuts = list(reversed(out[-1.0])) + [first] + out[1.0]
    if len(cuts) < 3:
        trace.why = "the tube is too short to follow (%d cut)" % len(cuts)
        return None
    if not closed:
        # ends whose wall does not lie on the scan (drifted: a cut leaning out of
        # a free end of the tube) are dropped; v0.33.1: measured on the cuts' own
        # shape, before the repair below (the leg of a handle is rounder than the
        # bar: given the bar's shape, its cuts were dropped one by one)
        # v0.33.1 (PC test of 0.33.0: a step where the tube was carried on): an
        # end that ran straight into a junction (no elbow) swells and bends into
        # the other bar; its swollen cuts are dropped
        rmed = sorted(c.r for c in cuts)[len(cuts) // 2]
        i0 = cuts.index(first)
        for way in (1.0, -1.0):
            if bent[way]:
                continue
            idx = range(i0 + 1, len(cuts)) if way > 0 else range(i0 - 1, -1, -1)
            for i in idx:
                if cuts[i].r > 1.15 * rmed:
                    keep = cuts[:i] if way > 0 else cuts[i + 1:]
                    if len(keep) >= 3:
                        i0 -= 0 if way > 0 else i + 1
                        cuts = keep
                    break
        for end in (0, -1):
            while len(cuts) > 3 and not getattr(cuts[end], "leg", False) and \
                    _wall_gap(surface, cuts[end]) > 0.12 * cuts[end].r:
                cuts.pop(end)
        # the last cuts where the tube meets the body are no longer its shape
        # (one side opens onto the body)
        def ratio(c):
            return max(c.profile) / max(min(c.profile), 1e-9)
        ranked = sorted(cuts, key=ratio)
        ref = ranked[len(ranked) // 2]
        med = ratio(ref)
        # v0.32.3 (« continuer la longueur du tube »): instead of cutting them off,
        # those cuts take the tube's own shape (the median cut's), at their size,
        # so the tube goes on through the elbows and down the legs
        for c in cuts:
            if ratio(c) > 1.2 * med or getattr(c, "loose", False):
                c.profile = [x * c.r / ref.r for x in ref.profile]
                c.u = _unit(_sub(ref.u, _mul(c.axis, _dot(ref.u, c.axis))))
                if _len(c.u) < 0.5:
                    c.u = _basis(c.axis)[0]
    _smooth(cuts, closed)
    rr = sorted(c.r for c in cuts)
    _ease_bends(cuts, rr[len(rr) // 2], closed)
    trace.why = ""
    return TubePath(cuts, closed)


def extend(surface, tp, at_end, need, max_steps=8):
    """v0.34.0 (Romain 18 h: « il faut que l'utilisateur puisse prendre les
    anneaux de départ et de fin et les faire tirer [...] ça puisse s'adapter au
    scan, tout en maintenant une forme cylindrique »): the scan read further past
    one end of tp, a few steps at a time (while a ring is dragged), until `need`
    more length is read or the tube stops; past that, the tube goes on straight.
    Cuts are added to tp (round, its radius). Returns the length added before
    the start (the abscissas shift by it)."""
    if tp.closed or surface is None or len(tp.cuts) < 2 or need <= 0:
        return 0.0
    st = tp._grow.setdefault(bool(at_end), {"leg": False, "done": False, "run": 0.0, "axis": None})
    if tp.dirs[1 if at_end else 0] is not None:
        return 0.0          # v0.35.1: a Shift extension, straight on: not read further
    if st["done"]:
        return 0.0
    way = 1.0 if at_end else -1.0
    med = tp.read_radius()
    L = tp.length()
    pace = max(0.3 * med, min(med, L / max(1, len(tp.cuts) - 1)))
    added, new = 0.0, 0
    anchor = tp.cuts[0]
    for _ in range(max_steps):
        if added >= need:
            break
        cur = tp.cuts[-1] if at_end else tp.cuts[0]
        prev = tp.cuts[-2] if at_end else tp.cuts[1]
        nxt = _advance(surface, cur, way, med, pace, prev)
        if nxt is not None and getattr(nxt, "loose", False):
            st["axis"] = st["axis"] or cur.axis
            step = _sub(nxt.c, cur.c)
            if _dot(nxt.axis, st["axis"]) < math.cos(math.radians(35.0)) or _len(step) < 1e-9 or \
                    _dot(_unit(step), _mul(cur.axis, way)) < math.cos(math.radians(10.0)):
                nxt = None          # a half-open cut that turns: an elbow, or a free end
            else:
                nxt.axis = _mul(_unit(step), way)
                if _wall_gap(surface, nxt) > 0.12 * nxt.r:
                    nxt = None      # past a free end: its wall is not on the scan
        elif nxt is not None:
            st["axis"] = None
        run = [nxt] if nxt is not None else None
        if run is None and not st["leg"]:
            st["leg"] = True
            run = _leg(surface, cur, way, med, pace, quick=True)
        if not run:
            st["done"] = True
            break
        last = cur
        for c in run:
            step = _sub(c.c, last.c)
            if _len(step) < 1e-9 or _dot(_unit(step), _mul(last.axis, way)) < 0.3:
                st["done"] = True
                break
            c.axis = _mul(_unit(step), way)
            c.r = med
            c.profile = [med] * RAYS
            c.u = _basis(c.axis)[0]
            added += _len(step)
            new += 1
            if at_end:
                tp.cuts.append(c)
            else:
                tp.cuts.insert(0, c)
            last = c
        if st["done"]:
            break
    if new:
        # the new cuts and the two before them, smoothed (no kink where they meet)
        n = len(tp.cuts)
        idx = list(range(n - new - 2, n - 1)) if at_end else list(range(1, new + 2))
        idx = [i for i in idx if 0 < i < n - 1]
        for _ in range(2):
            cs = {i: _mul(_add(_add(tp.cuts[i - 1].c, tp.cuts[i + 1].c), _mul(tp.cuts[i].c, 2.0)), 0.25) for i in idx}
            for i, q in cs.items():
                tp.cuts[i].c = q
        for i in idx:
            t = _unit(_sub(tp.cuts[i + 1].c, tp.cuts[i - 1].c))
            if _len(t) > 0.5:
                tp.cuts[i].axis = t
        # only the end that grew is eased (the rest of the tube does not move)
        k = min(len(tp.cuts), new + 6)
        _ease_bends(tp.cuts[-k:] if at_end else tp.cuts[:k], med, pop=False)
        tp._rad = None
    if at_end or not new:
        return 0.0
    k = tp.cuts.index(anchor)
    return sum(_len(_sub(tp.cuts[i + 1].c, tp.cuts[i].c)) for i in range(k))


trace.why = ""


def _ring_places(tp, x0, span, size, max_turn=12.0):
    """Abscissas of the rings: about `size` apart, closer in the bends so that
    no quad spans more than max_turn degrees of turn (v0.34.0: quads in a tight
    elbow were trapezes of 60-120 degrees). Evenly spread within each stretch."""
    n = max(8, int(span / (size / 8.0)))
    fine = [x0 + span * i / float(n) for i in range(n + 1)]
    axes = [tp.at(x)[1] for x in fine]
    # cumulated "cost": length in quad sizes, or turn in max_turn steps
    cost = [0.0]
    for i in range(n):
        dl = (fine[i + 1] - fine[i]) / size
        dt = math.degrees(math.acos(max(-1.0, min(1.0, _dot(axes[i], axes[i + 1]))))) / max_turn
        cost.append(cost[-1] + max(dl, dt))
    rings = max(1, int(round(cost[-1])))
    out, j = [], 0
    for k in range(rings + 1):
        target = cost[-1] * k / float(rings)
        while j < n - 1 and cost[j + 1] < target:
            j += 1
        a, b = cost[j], cost[j + 1]
        t = 0.0 if b - a < 1e-12 else max(0.0, min(1.0, (target - a) / (b - a)))
        out.append(fine[j] + (fine[j + 1] - fine[j]) * t)
    out[0], out[-1] = x0, x0 + span
    return out


def tube_mesh(tp, around=8, size=0.0, offset=0.0):
    """Quads of the tube between its start and end cuts: (vertices, faces, info).
    around: segments around; size: length of the quads along (0 = square)."""
    r = tp.radius()
    if r <= 0 or len(tp.cuts) < 2:
        return [], [], {"rings": 0, "around": around}
    around = int(tp.around or around)          # v0.35.0: Ctrl + drag in the edit
    size = (size or (2.0 * math.pi * r / around)) * tp.along
    x0, x1 = tp.span()
    span = max(x1 - x0, 1e-9)
    xs = _ring_places(tp, x0, span, size)
    rings = len(xs) - 1
    if tp.closed:
        xs = xs[:-1]
    count = len(xs)
    verts = []
    frame_u = None
    for x in xs:
        c, ax, rr = tp.at(x)
        if frame_u is None:
            frame_u, _v = _basis(ax)
        # parallel transport: the seam does not twist along the tube
        u = _unit(_sub(frame_u, _mul(ax, _dot(frame_u, ax))))
        if _len(u) < 0.5:
            u, _v = _basis(ax)
        frame_u = u
        v = _cross(ax, u)
        for k in range(around):
            a = 2.0 * math.pi * k / around
            d = _add(_mul(u, math.cos(a)), _mul(v, math.sin(a)))
            verts.append(_add(c, _mul(d, rr + offset)))    # round (v0.34.0), ring radii (v0.35.0)
    faces = []
    last = count if tp.closed else count - 1
    for i in range(last):
        i2 = (i + 1) % count
        for k in range(around):
            k2 = (k + 1) % around
            faces.append((i * around + k, i * around + k2, i2 * around + k2, i2 * around + k))
    # quads facing out of the tube (away from its centre line), like the scan
    if faces:
        q = faces[0]
        p0, p1, p2, p3 = (verts[i] for i in q)
        nrm = _cross(_sub(p2, p0), _sub(p3, p1))
        mid = _mul(_add(_add(p0, p1), _add(p2, p3)), 0.25)
        if _dot(nrm, _sub(mid, tp.at(x0)[0])) < 0:
            faces = [tuple(reversed(f)) for f in faces]
    info = {"rings": count, "around": around, "radius": round(r, 4), "length": round(span, 3),
            "closed": tp.closed}
    return verts, faces, info
