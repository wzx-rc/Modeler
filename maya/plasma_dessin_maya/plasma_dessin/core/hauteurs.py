"""Heights of a drawing's points above its plane, when there is no scan.

v0.40.3 (Romain, 7 déc 9 h 43: « En Ground mode ça permet de poser les points
au sol mais on peut les prendre et manipuler dans tous axes »): a point placed
on the ground can be raised along the plane's normal. The drawing keeps its
(u, v) points; each one may carry a height. The line between two points takes
a height interpolated along its length. A circle or a rectangle stays flat: it
is raised as a whole.

`Rise` is the function (u, v) -> height that the Lifter adds along the
plane's normal: exact on the line, the same inside a closed shape, fading out
away from an open line or outside a closed one (so the points of the other
drawings, far from it, stay where they are).
"""

import math

FLAT_KINDS = ("circle", "rect")


def _d2(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def _seg_near(p, a, b):
    """(squared distance, t) of p to segment ab."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L <= 1e-24 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    q = (a[0] + dx * t, a[1] + dy * t)
    return _d2(p, q), t


def _inside(p, poly):
    c = False
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if x > p[0]:
                c = not c
    return c


def clean(heights, n=None):
    """{index: height} without the zeros (and the indices past n)."""
    out = {}
    for k, v in (heights or {}).items():
        try:
            k, v = int(k), float(v)
        except (TypeError, ValueError):
            continue
        if abs(v) > 1e-12 and (n is None or 0 <= k < n):
            out[k] = v
    return out


def line_heights(line, ctrl, heights, closed):
    """Height of each vertex of `line` (the drawn polyline), interpolated by
    length between the control points `ctrl` that carry `heights`."""
    n = len(line)
    if n == 0:
        return []
    hs = clean(heights, len(ctrl))
    if not hs:
        return [0.0] * n
    s = [0.0]
    for j in range(1, n):
        s.append(s[-1] + math.sqrt(_d2(line[j - 1], line[j])))
    total = s[-1] + (math.sqrt(_d2(line[-1], line[0])) if closed else 0.0)
    # where each control point sits on the line (its nearest vertex)
    marks = []
    for k, c in enumerate(ctrl):
        j = min(range(n), key=lambda jj: _d2(line[jj], c))
        marks.append((s[j], hs.get(k, 0.0)))
    marks.sort()
    if len(marks) == 1:
        return [marks[0][1]] * n
    out = []
    for sj in s:
        if closed and total > 1e-12:
            # wrap: before the first mark, after the last one
            prev = max((m for m in marks if m[0] <= sj), default=(marks[-1][0] - total, marks[-1][1]))
            nxt = min((m for m in marks if m[0] > sj), default=(marks[0][0] + total, marks[0][1]))
        else:
            if sj <= marks[0][0]:
                out.append(marks[0][1])
                continue
            if sj >= marks[-1][0]:
                out.append(marks[-1][1])
                continue
            prev = max(m for m in marks if m[0] <= sj)
            nxt = min(m for m in marks if m[0] > sj)
        span = nxt[0] - prev[0]
        t = 0.0 if span <= 1e-12 else (sj - prev[0]) / span
        out.append(prev[1] + (nxt[1] - prev[1]) * t)
    return out


class Rise:
    """(u, v) -> height above the plane for one drawing (see the module)."""

    def __init__(self, line, hs, closed, flat=None):
        self.line = [tuple(q) for q in line]
        self.hs = list(hs)
        self.closed = bool(closed) and len(self.line) >= 3
        self.flat = flat
        if self.line:
            xs = [q[0] for q in self.line]
            ys = [q[1] for q in self.line]
            diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
        else:
            diag = 0.0
        self.reach = max(0.5 * diag, 1e-6)

    def __call__(self, p):
        line = self.line
        if not line:
            return 0.0
        if len(line) == 1:
            best = (_d2(p, line[0]), self.hs[0])
        else:
            best = None
            n = len(line)
            for j in range(n if self.closed else n - 1):
                a, b = line[j], line[(j + 1) % n]
                d, t = _seg_near(p, a, b)
                if best is None or d < best[0]:
                    h = self.flat if self.flat is not None else self.hs[j] + (self.hs[(j + 1) % n] - self.hs[j]) * t
                    best = (d, h)
        d2, h = best
        if self.closed and _inside(p, line):
            return h
        return h / (1.0 + d2 / (self.reach * self.reach))


def rise_for(kind, line, ctrl, heights, closed):
    """The Rise of a drawing, or None when no point is raised."""
    hs = clean(heights, len(ctrl))
    if not hs or not line:
        return None
    if kind in FLAT_KINDS:
        h = sum(hs.values()) / float(len(hs))
        return Rise(line, [h] * len(line), closed, flat=h)
    return Rise(line, line_heights(line, ctrl, hs, closed), closed)


def rise_from_data(data):
    """The Rise of a saved drawing (its "heights", its points, its control points)."""
    hs = data.get("heights")
    if not hs:
        return None
    kind = data.get("type")
    line = [tuple(q) for q in data.get("points") or []]
    if isinstance(data.get("curve"), dict) and data["curve"].get("points"):
        ctrl = [tuple(q) for q in data["curve"]["points"]]
    elif data.get("base_points"):
        ctrl = [tuple(q) for q in data["base_points"]]
    else:
        ctrl = [tuple(q) for q in data.get("controls") or line]
    return rise_for(kind, line, ctrl, hs, bool(data.get("closed")))
