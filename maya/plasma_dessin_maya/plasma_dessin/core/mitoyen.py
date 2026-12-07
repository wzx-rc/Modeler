"""v0.41.8 (Romain, 7 déc 15 h 45 : « il faut qu'il gère les edge draw partagés
[…] je vais dessiner un triangle avec les deux segments du bas seulement, le
troisième étant celui du haut existant. Il faut aussi que les paths créent un
maillage cohérent ») : formes mitoyennes.

Un trait ouvert dont les deux bouts sont posés sur le contour d'une forme
fermée, et qui part vers l'extérieur, dessine avec le tronçon de cette forme
entre ses deux bouts une forme voisine. Elle est remplie après la forme hôte,
avec sur l'arête partagée les sommets mêmes du maillage de l'hôte : les deux
maillages sont soudés, un seul maillage cohérent.

Pur Python (2D), sans Maya."""
from __future__ import annotations

import math

from .fill import FillError, is_guide, point_in_polygon, signed_area

SNAP = 0.03      # a line's end on a shape's outline: part of the size of the drawing


def _d(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _project(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll <= 1e-30 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    q = (a[0] + dx * t, a[1] + dy * t)
    return _d(p, q), t, q


def _on_loop(p, loop):
    """(distance, param k + t, point) of the nearest point of a closed polyline."""
    best = None
    n = len(loop)
    for k in range(n):
        d, t, q = _project(p, loop[k], loop[(k + 1) % n])
        if best is None or d < best[0] - 1e-15:
            best = (d, k + t, q)
    return best


def _size(components):
    pts = [p for c in components for p in (c.get("points") or ())]
    if not pts:
        return 1.0
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return max(math.hypot(max(xs) - min(xs), max(ys) - min(ys)), 1e-9)


def _closed(c):
    return bool(c.get("closed")) and not is_guide(c) and len(c.get("points") or ()) >= 3


def find(components, snap=SNAP):
    """[(open line, host shape)] : the open lines that draw a neighbour of a
    closed shape (both ends on its outline, the line outside of it)."""
    tol = snap * _size(components)
    hosts = [c for c in components if _closed(c)]
    out = []
    for c in components:
        pts = c.get("points") or ()
        if c.get("closed") or is_guide(c) or len(pts) < 2:
            continue
        a, b = tuple(pts[0]), tuple(pts[-1])
        if _d(a, b) <= tol and len(pts) < 4:
            continue
        best = None
        for h in hosts:
            loop = [tuple(p) for p in h["points"]]
            da, db = _on_loop(a, loop), _on_loop(b, loop)
            if da[0] > tol or db[0] > tol or _d(da[2], db[2]) <= 1e-9:
                continue
            mid = [tuple(p) for p in pts[1:-1]] or [((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)]
            outside = sum(1 for p in mid if not point_in_polygon(p, loop) and _on_loop(p, loop)[0] > 0.25 * tol)
            if outside * 2 <= len(mid):
                continue        # drawn inside the shape: a force line, not a neighbour
            if best is None or da[0] + db[0] < best[0]:
                best = (da[0] + db[0], h)
        if best is not None:
            out.append((c, best[1]))
    return out


def with_ends(components, pairs, snap=SNAP):
    """The components, each host given a point where a neighbour's end lands
    between two of its points (so that the end is a vertex of its mesh)."""
    tol = snap * _size(components)
    adds = {}
    for line, host in pairs:
        loop = [tuple(p) for p in host["points"]]
        for p in (tuple(line["points"][0]), tuple(line["points"][-1])):
            _dd, s, q = _on_loop(p, loop)
            k = int(math.floor(s)) % len(loop)
            near = min(_d(q, loop[k]), _d(q, loop[(k + 1) % len(loop)]))
            if near > max(0.25 * _d(loop[k], loop[(k + 1) % len(loop)]), 1e-9) or near > tol:
                adds.setdefault(id(host), []).append((s, q))
    if not adds:
        return components
    out = []
    for c in components:
        extra = adds.get(id(c))
        if not extra:
            out.append(c)
            continue
        loop = [tuple(p) for p in c["points"]]
        pts = []
        for k, p in enumerate(loop):
            pts.append(p)
            for s, q in sorted(e for e in extra if int(math.floor(e[0])) % len(loop) == k):
                if _d(q, pts[-1]) > 1e-9:
                    pts.append(q)
        new = dict(c)
        new["points"] = pts
        out.append(new)
    return out


def _border_on(verts, faces, loop, eps):
    """[(param along the loop, vertex index)] of the mesh's border vertices on
    a closed polyline, in order."""
    count = {}
    for f in faces:
        for k in range(len(f)):
            e = (f[k], f[(k + 1) % len(f)])
            key = (min(e), max(e))
            count[key] = count.get(key, 0) + 1
    border = set()
    for (i, j), n in count.items():
        if n == 1:
            border.update((i, j))
    out = []
    for i in border:
        d, s, _q = _on_loop(verts[i], loop)
        if d <= eps:
            out.append((s % len(loop), i))
    out.sort()
    return out


def neighbour_loop(line, host, verts, faces, snap=SNAP, size=None):
    """The closed outline of the neighbour: the line, then the vertices of the
    host's mesh along the shared edge. Returns (points, shared count)."""
    hloop = [tuple(p) for p in host["points"]]
    pts = [tuple(p) for p in line["points"]]
    size = size or _size([line, host])
    n = len(hloop)
    on = _border_on(verts, faces, hloop, 1e-6 * size)
    if len(on) < 2:
        raise FillError("Shared edge: the neighbour shape is not filled along it")
    sa = _on_loop(pts[0], hloop)[1] % n
    sb = _on_loop(pts[-1], hloop)[1] % n

    def nearest(s):
        return min(range(len(on)), key=lambda k: min(abs(on[k][0] - s), n - abs(on[k][0] - s)))
    ia, ib = nearest(sa), nearest(sb)
    if ia == ib:
        raise FillError("Shared edge: both ends of the line fall on the same point of the neighbour shape")
    m = len(on)
    # From the end of the line back to its start, along the host: one way or the other.
    fwd = [on[(ib + k) % m][1] for k in range((ia - ib) % m + 1)]
    bwd = [on[(ib - k) % m][1] for k in range((ib - ia) % m + 1)]
    inner = pts[1:-1]
    best = None
    for way in (fwd, bwd):
        other = bwd if way is fwd else fwd
        loop = [verts[way[-1]]] + inner + [verts[i] for i in way[:-1]]
        if len(loop) < 3:
            continue
        # The right side leaves the rest of the host out of the neighbour.
        rest = [verts[i] for i in other[1:-1]]
        swallowed = sum(1 for p in rest if point_in_polygon(p, loop))
        key = (swallowed * 2 > len(rest) if rest else False, abs(signed_area(loop)))
        if best is None or key < best[0]:
            best = (key, loop, len(way))
    if best is None:
        raise FillError("Shared edge: the line encloses no area with the neighbour shape")
    loop = best[1]
    # loop = [start on host] + line's own points + [end on host ... back along the host]
    own = len(inner) + 2
    if len(loop) % 2:
        # An odd count cannot close in quads: one more point on the line's
        # longest side (never on the shared edge, its vertices are the host's).
        k = max(range(own - 1), key=lambda i: _d(loop[i], loop[i + 1]))
        a, b = loop[k], loop[k + 1]
        loop = loop[:k + 1] + [((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)] + loop[k + 1:]
    return loop, best[2]


def chain(components, snap=SNAP):
    """[(line, host)] in the order they are filled: a line may close on the
    shape that an earlier line closes (host is then that earlier outline, a
    provisional component with the line's id)."""
    left = [c for c in components
            if not c.get("closed") and not is_guide(c) and len(c.get("points") or ()) >= 2]
    shapes = [c for c in components if _closed(c)]
    size = _size(components)
    made, out = [], []
    while left:
        found = [(ln, h) for ln, h in find(shapes + made + left, snap * size / _size(shapes + made + left))]
        if not found:
            break
        for ln, h in found:
            hp = [tuple(p) for p in h["points"]]
            try:
                loop, _n = neighbour_loop(ln, h, hp, [tuple(range(len(hp)))], size=size)
            except FillError:
                loop = None
            left[:] = [c for c in left if c is not ln]
            if loop is None:
                continue
            out.append((ln, h))
            made.append({"id": ln.get("id"), "type": "curve", "closed": True, "points": loop,
                         "data": {"provisional": True}})
    return out


def _seg3(p, a, b):
    d = [b[i] - a[i] for i in range(3)]
    ll = sum(x * x for x in d)
    t = 0.0 if ll <= 1e-30 else max(0.0, min(1.0, sum((p[i] - a[i]) * d[i] for i in range(3)) / ll))
    return math.sqrt(sum((a[i] + d[i] * t - p[i]) ** 2 for i in range(3)))


def hosts_of(lines, others, snap=SNAP):
    """The drawings (not selected) a selected open line closes on: closed shapes
    with both its ends on their outline, and open lines that are themselves
    neighbours of a shape (v0.41.10: a neighbour of a neighbour filled alone),
    with what they close on in turn. To give to the fill as context. The points
    are read in 3D ("points3") when every drawing has them, else in 2D."""
    def pts(c):
        return [tuple(p) for p in (c.get("points3") or ())]
    every = list(lines) + list(others)
    three = all(len(pts(c)) >= 2 for c in every)

    def get(c):
        return pts(c) if three else [tuple(p) + (0.0,) for p in (c.get("points") or ())]

    def on(e, hp, closed):
        n = len(hp)
        return min(_seg3(e, hp[k], hp[(k + 1) % n]) for k in range(n if closed else n - 1))
    out = []
    todo = [ln for ln in lines if not ln.get("closed") and not is_guide(ln) and len(get(ln)) >= 2]
    seen = set()
    while todo:
        ln = todo.pop(0)
        lp = get(ln)
        for h in others:
            if any(h is o for o in out) or is_guide(h):
                continue
            hp = get(h)
            closed = bool(h.get("closed"))
            if len(hp) < (3 if closed else 2):
                continue
            both = lp + hp
            size = max(math.sqrt(sum((max(p[i] for p in both) - min(p[i] for p in both)) ** 2
                                     for i in range(3))), 1e-9)
            tol = snap * size
            if all(on(e, hp, closed) <= tol for e in (lp[0], lp[-1])):
                out.append(h)
                if not closed and id(h) not in seen:
                    seen.add(id(h))
                    todo.append(h)        # an open neighbour: what it closes on comes too
    return out


def onto_points(line, host):
    """A copy of the line whose two ends are put on the nearest points of the
    host's outline (v0.41.10: the host is already meshed on its own points)."""
    hp = [tuple(p) for p in host["points"]]
    pts = [tuple(p) for p in line["points"]]
    for k in (0, len(pts) - 1):
        pts[k] = min(hp, key=lambda q: _d(q, pts[k]))
    if len(pts) > 2 and _d(pts[0], pts[1]) <= 1e-9:
        pts.pop(1)
    if len(pts) > 2 and _d(pts[-1], pts[-2]) <= 1e-9:
        pts.pop(-2)
    out = dict(line)
    out["points"] = pts
    return out
