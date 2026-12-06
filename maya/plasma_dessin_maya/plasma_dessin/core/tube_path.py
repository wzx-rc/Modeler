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

    def centre(self):
        return [c.c for c in self.cuts]

    def length(self):
        pts = self.centre() + ([self.cuts[0].c] if self.closed and self.cuts else [])
        return sum(_len(_sub(pts[i + 1], pts[i])) for i in range(len(pts) - 1))

    def radius(self):
        r = sorted(c.r for c in self.cuts)
        return r[len(r) // 2] * self.scale if r else 0.0

    def cuts_at(self, x):
        """(cut before, cut after, fraction) at abscissa x."""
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
        """(centre, axis, radius) at abscissa x along the centre line."""
        pts = self.centre() + ([self.cuts[0].c] if self.closed else [])
        cuts = self.cuts + ([self.cuts[0]] if self.closed else [])
        acc = 0.0
        for i in range(len(pts) - 1):
            seg = _len(_sub(pts[i + 1], pts[i]))
            if acc + seg >= x or i == len(pts) - 2:
                f = 0.0 if seg < 1e-12 else max(0.0, min(1.0, (x - acc) / seg))
                c = _add(pts[i], _mul(_sub(pts[i + 1], pts[i]), f))
                ax = _unit(_add(_mul(cuts[i].axis, 1 - f), _mul(cuts[i + 1].axis, f)))
                if _len(ax) < 0.5:
                    ax = _unit(_sub(pts[i + 1], pts[i]))
                return c, ax, (cuts[i].r * (1 - f) + cuts[i + 1].r * f) * self.scale
            acc += seg
        c = self.cuts[0]
        return c.c, c.axis, c.r * self.scale

    def span(self):
        """(start, end) abscissas of the part kept (all of it for a loop)."""
        return (0.0, self.length()) if self.closed else (self.start, self.end)

    def wall(self, x, d):
        """Point of the wall at abscissa x, toward direction d (across the axis)."""
        c, ax, _r = self.at(x)
        ca, cb, f = self.cuts_at(x)
        d = _unit(_sub(d, _mul(ax, _dot(d, ax))))
        w = (ca.radius_at(ca.angle_of(d)) * (1 - f) + cb.radius_at(cb.angle_of(d)) * f) * self.scale
        return _add(c, _mul(d, w))

    def ring(self, x, count=24):
        """The wall around the tube at abscissa x (closed polyline, first point repeated)."""
        c, ax, _r = self.at(x)
        u, v = _basis(ax)
        out = [self.wall(x, _add(_mul(u, math.cos(2.0 * math.pi * k / count)),
                                  _mul(v, math.sin(2.0 * math.pi * k / count)))) for k in range(count)]
        return out + out[:1]

    def centre_line(self, x0=None, x1=None, count=None):
        """Centre points from x0 to x1 (the kept part by default)."""
        a, b = self.span()
        x0 = a if x0 is None else x0
        x1 = b if x1 is None else x1
        count = count or max(2, min(200, len(self.cuts) + 1))
        return [self.at(x0 + (x1 - x0) * i / float(count - 1))[0] for i in range(count)]

    def wall_lines(self, lines=4, count=None):
        """A few lines along the wall of the kept part (parallel-transported, no twist)."""
        a, b = self.span()
        count = count or max(2, min(120, len(self.cuts) + 1))
        out = [[] for _ in range(lines)]
        frame_u = None
        for i in range(count):
            x = a + (b - a) * i / float(count - 1)
            _c, ax, _r = self.at(x)
            if frame_u is None:
                frame_u = _basis(ax)[0]
            u = _unit(_sub(frame_u, _mul(ax, _dot(frame_u, ax))))
            if _len(u) < 0.5:
                u = _basis(ax)[0]
            frame_u = u
            v = _cross(ax, u)
            for k in range(lines):
                t = 2.0 * math.pi * k / lines
                out[k].append(self.wall(x, _add(_mul(u, math.cos(t)), _mul(v, math.sin(t)))))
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
        return {"closed": self.closed, "start": round(self.start, 5), "end": round(self.end, 5),
                "scale": round(self.scale, 5),
                "cuts": [{"c": r(c.c), "a": r(c.axis), "r": round(c.r, 5), "u": r(c.u), "p": r(c.profile)}
                         for c in self.cuts]}

    @classmethod
    def from_dict(cls, d):
        cuts = [Cut(tuple(c["c"]), tuple(c["a"]), float(c["r"]), u=tuple(c["u"]) if c.get("u") else None,
                    profile=[float(x) for x in c["p"]] if c.get("p") else None) for c in d.get("cuts") or ()]
        return cls(cuts, bool(d.get("closed")), float(d.get("start", 0.0)), d.get("end"),
                   float(d.get("scale", 1.0) or 1.0))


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
    closed = False
    for way in (1.0, -1.0):
        cur = first
        rs = [first.r]
        for _ in range(max_cuts):
            d = _mul(cur.axis, way)
            guess = _add(cur.c, _mul(d, pace))
            med = sorted(rs)[len(rs) // 2]
            nxt = section(surface, guess, cur.axis, med)
            if nxt is None or abs(nxt.r - med) > RADIUS_DRIFT * med:
                break
            # the axis follows the centre line (a bent tube)
            t = _unit(_sub(nxt.c, cur.c))
            if _dot(t, d) < 0.5:
                break
            ax = _unit(_add(_mul(t, way), _mul(cur.axis, 1.0)))
            nxt = section(surface, nxt.c, ax, med) or nxt
            nxt.axis = ax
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
        # the last cuts where the tube meets the body are no longer its shape
        # (one side opens onto the body): cut off, the tube ends on a clean cut
        def ratio(c):
            return max(c.profile) / max(min(c.profile), 1e-9)
        med = sorted(ratio(c) for c in cuts)[len(cuts) // 2]
        while len(cuts) > 3 and ratio(cuts[0]) > 1.2 * med:
            cuts.pop(0)
        while len(cuts) > 3 and ratio(cuts[-1]) > 1.2 * med:
            cuts.pop()
    _smooth(cuts, closed)
    trace.why = ""
    return TubePath(cuts, closed)


trace.why = ""


def tube_mesh(tp, around=8, size=0.0, offset=0.0):
    """Quads of the tube between its start and end cuts: (vertices, faces, info).
    around: segments around; size: length of the quads along (0 = square)."""
    r = tp.radius()
    if r <= 0 or len(tp.cuts) < 2:
        return [], [], {"rings": 0, "around": around}
    size = size or (2.0 * math.pi * r / around)
    x0, x1 = tp.span()
    span = max(x1 - x0, 1e-9)
    rings = max(1, int(round(span / size)))
    count = rings if tp.closed else rings + 1
    verts = []
    frame_u = None
    for i in range(count):
        x = x0 + span * i / float(rings)
        c, ax, rr = tp.at(x)
        ca, cb, f = tp.cuts_at(x)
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
            wall = (ca.radius_at(ca.angle_of(d)) * (1 - f) + cb.radius_at(cb.angle_of(d)) * f) * tp.scale
            verts.append(_add(c, _mul(d, wall + offset)))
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
