"""Classic tool (v0.20, Romain 5 Dec 18:16): "un mode pour scan ou on peut poser
simplement des points [...] sans la detection automatique de trajectoire, un
mode plus classique, on doit avoir le meme feeling que le draw de SplitIt V2".

What it copies from SplitIt V2 (its drawing, read on Romain's PC):
  * a click puts a point exactly under the cursor: one ray from the camera on
    the scan (or the flat plane, or the ground); a click beside it does nothing;
  * the curve goes THROUGH the points: uniform Catmull-Rom (tension 0.5), or
    straight chords in Linear mode; an open end and a sharp corner use a
    reflected ghost neighbour (straight start, broken tangent);
  * its samples are glued back onto the surface; nothing follows the mouse
    between clicks (no rubber band), hovering only lights the nearest point;
  * press on a point (12 px) and drag: it slides on the surface; Ctrl + click:
    insert in the nearest span; Shift + click on a point: sharp corner on / off,
    Shift + click beside: a new sharp point; click on the first point (moved
    5 px or less, 3 points or more): closes the loop; Delete / Backspace: removes
    the selected point (else the last one); Enter: closes the loop;
  * one undo step per gesture (Ctrl+Z / Ctrl+Shift+Z while the contour is open).

No Maya here: the surface is reached through `Access` (ray, glue, edge length).
"""
import math
from typing import List, Tuple

Vec3 = Tuple[float, float, float]

SMOOTH = "smooth"
LINEAR = "linear"
PICK_PX = 14.0       # a press this close to a point takes it (handles: 9 px, v0.20.1)
CLOSE_PX = 5.0       # a press on the first point that moves less: closes the loop
FIRST_SAMPLES = 12   # smooth span: first intervals before the adaptive split
MAX_SAMPLES = 64     # per span (SplitIt: 513; glued samples cost a ray each)
SPAN_POINTS = 8      # smooth span: segments kept in the drawing's 2D points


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
    return (0.0, 1.0, 0.0) if n < 1e-15 else (a[0] / n, a[1] / n, a[2] / n)


def _dist2_2d(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


# ------------------------------------------------------------ the curve
def spans(n, closed):
    """(i, j) of each span of a curve through n points."""
    if n < 2:
        return []
    out = [(i, i + 1) for i in range(n - 1)]
    if closed and n >= 3:
        out.append((n - 1, 0))
    return out


def span_controls(points, i, j, closed, sharp):
    """(p0, p1, p2, p3) of the span i -> j. An open end or a sharp corner gets a
    reflected ghost neighbour: the curve leaves it straight, the tangent breaks."""
    n = len(points)
    p1, p2 = points[i], points[j]
    if (not closed and i == 0) or i in sharp:
        p0 = _sub(_mul(p1, 2.0), p2)
    else:
        p0 = points[(i - 1) % n]
    if (not closed and j == n - 1) or j in sharp:
        p3 = _sub(_mul(p2, 2.0), p1)
    else:
        p3 = points[(j + 1) % n]
    return p0, p1, p2, p3


def catmull(p0, p1, p2, p3, u):
    """Uniform Catmull-Rom, tension 0.5: P(0) = p1, P(1) = p2."""
    u2, u3 = u * u, u * u * u
    return tuple(0.5 * (2.0 * p1[k] + (-p0[k] + p2[k]) * u
                        + (2.0 * p0[k] - 5.0 * p1[k] + 4.0 * p2[k] - p3[k]) * u2
                        + (-p0[k] + 3.0 * p1[k] - 3.0 * p2[k] + p3[k]) * u3) for k in range(3))


def _chord_gap(a, m, b):
    ab = _sub(b, a)
    n2 = _dot(ab, ab)
    if n2 < 1e-30:
        return _len(_sub(m, a))
    t = max(0.0, min(1.0, _dot(_sub(m, a), ab) / n2))
    return _len(_sub(m, _add(a, _mul(ab, t))))


def sample_span(ctrl, mode, tol, spacing=None, limit=MAX_SAMPLES):
    """Points of one span, ends exact. Smooth: FIRST_SAMPLES intervals, then an
    interval is cut in two while its curve leaves the chord by more than `tol`
    (tested at the middle and the quarters) or is longer than `spacing`."""
    p0, p1, p2, p3 = ctrl
    if mode == LINEAR:
        n = 1
        if spacing:
            n = max(1, min(limit, int(math.ceil(_len(_sub(p2, p1)) / spacing))))
        return [p1] + [_add(p1, _mul(_sub(p2, p1), k / float(n))) for k in range(1, n)] + [p2]
    ts = [k / float(FIRST_SAMPLES) for k in range(FIRST_SAMPLES + 1)]
    pts = {t: catmull(p0, p1, p2, p3, t) for t in ts}
    done = False
    while not done and len(ts) <= limit:
        done = True
        out = [ts[0]]
        for a, b in zip(ts, ts[1:]):
            pa, pb = pts[a], pts[b]
            cut = spacing is not None and _len(_sub(pb, pa)) > spacing
            if not cut:
                for f in (0.25, 0.5, 0.75):
                    t = a + (b - a) * f
                    if _chord_gap(pa, catmull(p0, p1, p2, p3, t), pb) > tol:
                        cut = True
                        break
            if cut and len(ts) + (len(out) - 1) < limit:
                m = 0.5 * (a + b)
                pts[m] = catmull(p0, p1, p2, p3, m)
                out.append(m)
                done = False
            out.append(b)
        ts = out
    line = [pts[t] for t in ts]
    line[0], line[-1] = p1, p2
    return line


def tolerance(points):
    """5e-4 x the diagonal of the points' box (SplitIt's default)."""
    if not points:
        return 1e-4
    lo = [min(p[k] for p in points) for k in range(3)]
    hi = [max(p[k] for p in points) for k in range(3)]
    return max(5e-4 * _len(_sub(tuple(hi), tuple(lo))), 1e-9)


# ------------------------------------------------------------ the surface
class Access:
    """What the classic tool needs from the support. `lifter` is the tool's
    core.surface.Lifter: the scan, the flat plane, or nothing (ground Y = 0)."""

    def __init__(self, lifter=None):
        self.lifter = lifter
        self._edge = None
        self._edge_of = None

    @property
    def surface(self):
        lf = self.lifter
        return None if lf is None else lf.surface

    @property
    def offset(self):
        lf = self.lifter
        return 0.0 if lf is None or lf.surface is None else float(lf.offset)

    def hit(self, ray):
        """(point, normal toward the eye) where the mouse ray meets the support."""
        if ray is None:
            return None
        o, d = ray
        d = _unit(d)
        s = self.surface
        if s is None:
            if abs(d[1]) < 1e-12:
                return None
            t = -o[1] / d[1]
            if t <= 0:
                return None
            return (o[0] + d[0] * t, 0.0, o[2] + d[2] * t), (0.0, 1.0 if d[1] < 0 else -1.0, 0.0)
        own = getattr(s, "ray_hit", None)
        if own is not None:
            got = own(o, d)
        else:
            p = s.ray(o, d)
            got = None
            if p is not None:
                got = (p, _plane_or_face_normal(s, p, d))
        if got is None:
            return None
        p, n = got
        if _dot(n, d) > 0:
            n = _mul(n, -1.0)
        return tuple(p), tuple(n)

    def glue(self, p, n, reach):
        """p brought back onto the support along n (first surface met coming
        from the n side within `reach`): (point, normal) or None."""
        s = self.surface
        if s is None:
            return (p[0], 0.0, p[2]), (0.0, 1.0, 0.0)
        if _is_plane(s):
            k = _dot(s.n, p) - s.d
            nn = s.n if _dot(s.n, n) >= 0 else _mul(s.n, -1.0)
            return _sub(p, _mul(s.n, k)), nn
        from .surface import ray_near
        start = _add(p, _mul(n, reach))
        got = ray_near(s, start, _mul(n, -1.0), 2.0 * reach)
        if got is None:
            return None
        q, nn = got
        if _dot(nn, n) < 0:
            nn = _mul(nn, -1.0)
        return tuple(q), tuple(nn)

    def edge_length(self):
        """Mean edge of the support mesh (spacing of Linear chords), or None."""
        s = self.surface
        if s is None or self._edge_of is s:
            return self._edge
        self._edge_of = s
        self._edge = None
        own = getattr(s, "edge_length", None)
        if callable(own):
            try:
                self._edge = own()
            except Exception:  # noqa: BLE001
                self._edge = None
        elif hasattr(s, "t") and hasattr(s, "v") and s.t:
            step = max(1, len(s.t) // 700)
            tot, cnt = 0.0, 0
            for a, b, c in s.t[::step]:
                for x, y in ((a, b), (b, c), (c, a)):
                    tot += _len(_sub(s.v[x], s.v[y]))
                    cnt += 1
            self._edge = tot / cnt if cnt else None
        return self._edge


def _is_plane(s):
    from .surface import PlaneSurface
    return isinstance(s, PlaneSurface)


def _plane_or_face_normal(s, p, d):
    if _is_plane(s):
        return s.n
    from .surface import ray_near
    back = _mul(_unit(d), -1.0)
    reach = max(1e-6, 1e-3 * (getattr(s, "size", 1.0) or 1.0))
    got = ray_near(s, _add(p, _mul(back, reach)), _unit(d), 2.0 * reach)
    return got[1] if got is not None else back


# ------------------------------------------------------------ the contour
class Contour:
    """Points the curve goes through (3D, on the support), their normals (toward
    the eye when they were placed), sharp corners, open / closed, mode."""

    def __init__(self, mode=SMOOTH):
        self.points: List[Vec3] = []
        self.normals: List[Vec3] = []
        self.sharp = set()
        self.closed = False
        self.mode = mode
        self.selected = -1

    def state(self):
        return (list(self.points), list(self.normals), set(self.sharp), self.closed, self.mode, self.selected)

    def restore(self, st):
        self.points, self.normals, sharp, self.closed, self.mode, self.selected = (
            list(st[0]), list(st[1]), st[2], st[3], st[4], st[5])
        self.sharp = set(sharp)

    def valid(self):
        n = len(self.points)
        return n >= 3 if self.closed else n >= 2

    def spans(self):
        return spans(len(self.points), self.closed)

    def span_key(self, i, j):
        c = span_controls(self.points, i, j, self.closed, self.sharp)
        return (self.mode, c)

    def raw_span(self, i, j, tol=None, spacing=None):
        c = span_controls(self.points, i, j, self.closed, self.sharp)
        mode = self.mode if len(self.points) >= 3 else LINEAR
        return sample_span(c, mode, tol if tol is not None else tolerance(self.points), spacing)

    def insert_index(self, p):
        """Index the point p takes: inside the span whose curve passes nearest."""
        best = None
        tol = tolerance(self.points)
        for i, j in self.spans():
            for q in self.raw_span(i, j, tol):
                d = _len(_sub(q, p))
                if best is None or d < best[0]:
                    best = (d, j if j != 0 else len(self.points))
        return len(self.points) if best is None else best[1]

    def insert(self, index, p, n):
        self.points.insert(index, p)
        self.normals.insert(index, n)
        self.sharp = {k + 1 if k >= index else k for k in self.sharp}

    def remove(self, index):
        if not 0 <= index < len(self.points):
            return False
        self.points.pop(index)
        self.normals.pop(index)
        self.sharp = {k - 1 if k > index else k for k in self.sharp if k != index}
        if self.closed and len(self.points) < 3:
            self.closed = False
        self.selected = -1
        return True


class Editor:
    """Gestures of the classic tool on one contour, with one undo step per
    gesture. Events: screen (pixels), shift, ctrl, ray. `access` reaches the
    support, `project3(p) -> screen` places 3D points on the screen."""

    def __init__(self, mode=SMOOTH):
        self.c = Contour(mode)
        self.undo = []
        self.redo = []
        self.gesture = None
        self.hover = -1
        self._glued = {}

    # ---- undo
    def _push(self, before):
        if before != self.c.state():
            self.undo.append(before)
            del self.undo[:-200]
            self.redo = []

    def can_undo(self):
        return bool(self.undo) and self.gesture is None

    def can_redo(self):
        return bool(self.redo) and self.gesture is None

    def undo_step(self):
        if not self.can_undo():
            return False
        self.redo.append(self.c.state())
        self.c.restore(self.undo.pop())
        return True

    def redo_step(self):
        if not self.can_redo():
            return False
        self.undo.append(self.c.state())
        self.c.restore(self.redo.pop())
        return True

    def empty(self):
        return not self.c.points

    # ---- picking
    def nearest(self, screen, project3, px=PICK_PX):
        best = None
        for i, p in enumerate(self.c.points):
            s = project3(p)
            if s is None:
                continue
            d2 = _dist2_2d(s, screen)
            if d2 <= px * px and (best is None or d2 < best[0]):
                best = (d2, i)
        return -1 if best is None else best[1]

    def hover_at(self, screen, project3):
        h = self.nearest(screen, project3)
        changed = h != self.hover
        self.hover = h
        return changed

    # ---- gestures
    def press(self, ev, access, project3):
        """Returns "point", "moved", "sharp", "closed_new" (the closed contour
        must be validated first, then press again), "miss" or None."""
        before = self.c.state()
        c = self.c
        mod = "shift" if ev.shift else ("ctrl" if ev.ctrl else "")
        i = self.nearest(ev.screen, project3)
        if mod == "shift" and i >= 0:
            if i in c.sharp:
                c.sharp.discard(i)
            else:
                c.sharp.add(i)
            c.selected = i
            self._push(before)
            return "sharp"
        if i >= 0 and mod != "ctrl":
            c.selected = i
            self.gesture = {"index": i, "before": before, "start": ev.screen, "moved": False,
                            "close": i == 0 and not mod and not c.closed and len(c.points) >= 3}
            return "point"
        got = access.hit(ev.ray)
        if got is None:
            return "miss"
        p, n = got
        if mod == "ctrl" and len(c.points) >= 2:
            k = c.insert_index(p)
            c.insert(k, p, n)
        elif not c.closed:
            c.insert(len(c.points), p, n)
            k = len(c.points) - 1
        else:
            return "closed_new"
        if mod == "shift":
            c.sharp.add(k)
        c.selected = k
        self.gesture = {"index": k, "before": before, "start": ev.screen, "moved": True, "close": False}
        return "point"

    def drag(self, ev, access):
        g = self.gesture
        if g is None:
            return False
        if g["close"] and not g["moved"]:
            if _dist2_2d(ev.screen, g["start"]) <= CLOSE_PX * CLOSE_PX:
                return False
            g["close"] = False
        got = access.hit(ev.ray)
        if got is None:
            return False      # off the support: the point stays where it was
        k = g["index"]
        self.c.points[k], self.c.normals[k] = got
        g["moved"] = True
        return True

    def release(self, ev=None):
        g = self.gesture
        self.gesture = None
        if g is None:
            return None
        closed = False
        if g["close"] and not g["moved"] and len(self.c.points) >= 3:
            self.c.closed = True
            closed = True
        self._push(g["before"])
        return "closed" if closed else "point"

    def cancel_gesture(self):
        g = self.gesture
        self.gesture = None
        if g is not None:
            self.c.restore(g["before"])
            return True
        return False

    # ---- commands (each one undo step)
    def close(self):
        if self.c.closed or len(self.c.points) < 3:
            return False
        before = self.c.state()
        self.c.closed = True
        self._push(before)
        return True

    def remove_point(self):
        c = self.c
        if not c.points:
            return False
        before = c.state()
        k = c.selected if 0 <= c.selected < len(c.points) else len(c.points) - 1
        c.remove(k)
        self._push(before)
        return True

    def clear(self):
        """Esc: the contour goes, Ctrl+Z brings it back."""
        if not self.c.points:
            return False
        before = self.c.state()
        self.c.restore(([], [], set(), False, self.c.mode, -1))
        self.gesture = None
        self._push(before)
        return True

    def set_mode(self, mode):
        if mode not in (SMOOTH, LINEAR) or mode == self.c.mode:
            return False
        before = self.c.state()
        self.c.mode = mode
        self._push(before)
        return True

    def load(self, points, normals, sharp, closed, mode):
        self.c = Contour(mode if mode in (SMOOTH, LINEAR) else SMOOTH)
        self.c.points = [tuple(map(float, p)) for p in points]
        self.c.normals = [tuple(map(float, n)) for n in normals] if len(normals) == len(points) \
            else [(0.0, 1.0, 0.0)] * len(points)
        self.c.sharp = {int(k) for k in sharp if 0 <= int(k) < len(points)}
        self.c.closed = bool(closed) and len(points) >= 3
        self.undo, self.redo, self.gesture, self.hover = [], [], None, -1

    # ---- the curve on the support
    def curve(self, access, offset=None):
        """[(points, normals)] of each span, glued on the support and lifted by
        the support's offset along the normal. Spans already glued are reused."""
        c = self.c
        if len(c.points) < 2:
            return []
        off = access.offset if offset is None else offset
        tol = tolerance(c.points)
        edge = access.edge_length()
        out = []
        for i, j in c.spans():
            key = (c.span_key(i, j), c.normals[i], c.normals[j], off, id(access.surface), c.closed,
                   len(c.points) >= 3)
            got = self._glued.get(key)
            if got is None:
                spacing = None
                if edge:
                    chord = _len(_sub(c.points[j], c.points[i]))
                    spacing = max(0.5 * edge if c.mode == LINEAR else 2.0 * edge, chord / MAX_SAMPLES)
                raw = c.raw_span(i, j, tol, spacing)
                got = _glue_span(raw, c.normals[i], c.normals[j], access, off)
                if len(self._glued) > 2048:
                    self._glued.clear()
                self._glued[key] = got
            out.append(got)
        return out

    def polyline(self, access, offset=None):
        """The whole curve as one 3D line (closing point not repeated)."""
        line = []
        for pts, _nrm in self.curve(access, offset):
            line.extend(pts if not line else pts[1:])
        if self.c.closed and len(line) > 2:
            line.pop()
        return line

    def drawing_points(self, access, offset=None):
        """Points kept by the drawing (fill, snapping): the control points in
        Linear mode, SPAN_POINTS per span in Smooth mode (on the glued curve)."""
        c = self.c
        out = []
        for (pts, _n), (i, j) in zip(self.curve(access, offset), c.spans()):
            if c.mode == LINEAR or len(c.points) < 3:
                seq = [pts[0], pts[-1]]
            else:
                seq = _even(pts, SPAN_POINTS)
            out.extend(seq if not out else seq[1:])
        if c.closed and len(out) > 2:
            out.pop()
        if len(c.points) == 1:
            out = [c.points[0]]
        return out


def _glue_span(raw, n0, n1, access, off):
    reach = 0.5 * max(_len(_sub(raw[-1], raw[0])), 1e-9)
    edge = access.edge_length()
    if edge:
        reach = max(reach, 4.0 * edge)
    pts, nrms = [], []
    last = len(raw) - 1
    for k, p in enumerate(raw):
        t = k / float(last) if last else 0.0
        n = _unit(_add(_mul(n0, 1.0 - t), _mul(n1, t)))
        if k in (0, last):
            got = (p, n0 if k == 0 else n1)   # the clicked points stay exact
        else:
            got = access.glue(p, n, reach)
            if got is None:
                got = (p, n)
        q, nn = got
        pts.append(_add(q, _mul(nn, off)) if off else tuple(q))
        nrms.append(tuple(nn))
    return pts, nrms


def _even(pts, n):
    """n + 1 points evenly spaced (arc length) along a polyline, ends kept."""
    if len(pts) < 2:
        return list(pts)
    acc = [0.0]
    for a, b in zip(pts, pts[1:]):
        acc.append(acc[-1] + _len(_sub(b, a)))
    total = acc[-1]
    if total < 1e-15:
        return [pts[0], pts[-1]]
    out = [pts[0]]
    k = 1
    for s in range(1, n):
        target = total * s / float(n)
        while k < len(acc) - 1 and acc[k] < target:
            k += 1
        a, b = pts[k - 1], pts[k]
        seg = acc[k] - acc[k - 1]
        f = 0.0 if seg < 1e-15 else (target - acc[k - 1]) / seg
        out.append(_add(a, _mul(_sub(b, a), f)))
    out.append(pts[-1])
    return out
