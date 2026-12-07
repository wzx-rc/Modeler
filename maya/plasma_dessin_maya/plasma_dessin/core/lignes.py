"""Fill qui suit les lignes de force (v0.24.0).

Romain, 6 déc 2026 12 h 02 : « tester drivé par IA de dessiner quelques lignes
et faire le travail de retopo avec notre outil » ; premier essai sur un scan
(jerrycan) : le maillage ne suivait pas les nervures, car un trait dessiné à
l'intérieur d'une forme était ignoré. Romain, 10 h 58 : « Si c'est pas bon,
l'user va rajouter des traits, guides pour aider ».

Ici, les traits intérieurs deviennent des arêtes du maillage :

1. les traits (contour, formes fermées, traits ouverts intérieurs, guides) font
   un graphe plan : croisements, bout posé sur un trait (ou prolongé tout droit
   jusqu'à lui) ; un trait qui ne rejoint rien des deux côtés est laissé de côté ;
2. chaque face du graphe est un patch : ses 4 coins sont les angles les plus
   vifs, les points où des traits se rejoignent d'abord ;
   une face avec un seul trou (cadre autour d'un carré) est coupée en 4 par des
   traits ajoutés d'un coin à l'autre ;
3. le nombre de segments de chaque morceau de trait est choisi pour que deux
   côtés opposés d'un patch en aient autant (un sommet en T sur un côté est
   permis : le côté compte ses morceaux) ;
4. chaque patch est rempli en grille (Coons) ; un morceau partagé par deux
   patchs a les mêmes points des deux côtés : un seul maillage soudé.

Trous : une forme fermée (pas guide) qui n'en contient aucune autre reste un
trou, comme avant. Une forme fermée tracée en guide est une boucle d'arêtes,
remplie des deux côtés.

Hors de ces cas (face à 3 ou 5 côtés, plusieurs trous dans une face...) :
None et la raison ; le Fill habituel prend le relais.
"""
import math

from .blocks import _Mesh, _coons
from .fill import FillResult, _along, is_guide, point_in_polygon, quality, signed_area

SNAP = 0.03       # bout d'un trait posé sur un autre : à 3 % de la taille
EXTEND = 0.25     # bout prolongé tout droit jusqu'à un trait : 25 % de la taille au plus
JUNCTION_BONUS = 40.0   # degrés : un coin là où des traits se rejoignent passe devant
ROUND_CORNER = 50.0      # v0.41.15: total turn of a rounded run counted as a corner
MAX_CORNER = 165.0      # degrés : un angle plus ouvert n'est pas un coin


KEPT_TYPES = ("trace", "rect", "path")
CURVE_TYPES = ("curve",)                       # v0.28 Draw Curve: its points (not the samples)            # every point is one the user placed
SEGMENTED_TYPES = ("circle", "arc", "bevel", "segment")   # segments chosen by the user


class LayoutError(Exception):
    pass


def kept_points(comp, respect_segments=True):
    """Points of a drawing that stay vertices of the mesh (v0.25.0): the points
    of a polyline / rectangle / path and the vertices of their bevels (Romain,
    6 Dec 2026: "bevel vertex dans les angles pour epouser les arrondis"), and
    with Respect segments the segments of a circle, an arc or a bevel. A
    freehand or Classic stroke keeps none: its points are only samples."""
    data = comp.get("data") or {}
    kind = comp.get("type")
    if kind in KEPT_TYPES or data.get("bevel") or data.get("fillets"):
        return [tuple(p) for p in comp.get("points") or ()]
    if respect_segments and kind in SEGMENTED_TYPES:
        return [tuple(p) for p in comp.get("points") or ()]
    if kind in CURVE_TYPES:
        # Draw Curve: the points the artist placed (with Respect segments, every sample).
        if respect_segments:
            return [tuple(p) for p in comp.get("points") or ()]
        return [tuple(p) for p in (data.get("curve") or {}).get("points") or ()]
    return []


def _d(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _length(pts):
    return sum(_d(pts[i - 1], pts[i]) for i in range(1, len(pts)))


def _proj(p, a, b):
    """(distance, t, point) from p to the segment ab."""
    ab = (b[0] - a[0], b[1] - a[1])
    l2 = ab[0] * ab[0] + ab[1] * ab[1]
    t = 0.0 if l2 < 1e-30 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
    q = (a[0] + ab[0] * t, a[1] + ab[1] * t)
    return _d(p, q), t, q


def _cross_segs(a0, a1, b0, b1):
    r = (a1[0] - a0[0], a1[1] - a0[1])
    q = (b1[0] - b0[0], b1[1] - b0[1])
    den = r[0] * q[1] - r[1] * q[0]
    if abs(den) < 1e-30:
        return None
    w = (b0[0] - a0[0], b0[1] - a0[1])
    t = (w[0] * q[1] - w[1] * q[0]) / den
    s = (w[0] * r[1] - w[1] * r[0]) / den
    if -1e-12 <= t <= 1 + 1e-12 and -1e-12 <= s <= 1 + 1e-12:
        return min(1.0, max(0.0, t)), min(1.0, max(0.0, s))
    return None


class _Line:
    def __init__(self, pts, closed, comp, kind):
        out = []
        for p in pts:
            p = (float(p[0]), float(p[1]))
            if not out or _d(out[-1], p) > 1e-12:
                out.append(p)
        if closed and len(out) > 2 and _d(out[0], out[-1]) < 1e-12:
            out.pop()
        self.pts, self.closed, self.comp, self.kind = out, closed, comp, kind
        self.cuts = []      # (segment index, t) where the line is cut into edges

    def segs(self):
        n = len(self.pts)
        m = n if self.closed else n - 1
        return [(i, self.pts[i], self.pts[(i + 1) % n]) for i in range(m)]


# ------------------------------------------------------------ graphe plan
class _Graph:
    def __init__(self, tol):
        self.tol = tol
        self.nodes = []          # points
        self._grid = {}
        self.edges = []          # [u, v, pts, line]

    def node(self, p):
        cell = self.tol * 4.0
        kx, ky = int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in self._grid.get((kx + dx, ky + dy), ()):
                    if _d(self.nodes[i], p) <= self.tol:
                        return i
        self.nodes.append(p)
        self._grid.setdefault((kx, ky), []).append(len(self.nodes) - 1)
        return len(self.nodes) - 1


def _seg_grid(lines, cell):
    grid = {}
    for li, ln in enumerate(lines):
        for si, a, b in ln.segs():
            for i in range(int(math.floor(min(a[0], b[0]) / cell)), int(math.floor(max(a[0], b[0]) / cell)) + 1):
                for j in range(int(math.floor(min(a[1], b[1]) / cell)), int(math.floor(max(a[1], b[1]) / cell)) + 1):
                    grid.setdefault((i, j), []).append((li, si))
    return grid


def _nearest_on(lines, p, skip, maxd):
    """Nearest point of the other lines to p: (distance, line, seg, t, point) or None."""
    best = None
    for li, ln in enumerate(lines):
        if li == skip:
            continue
        for si, a, b in ln.segs():
            d, t, q = _proj(p, a, b)
            if d <= maxd and (best is None or d < best[0]):
                best = (d, li, si, t, q)
    return best


def _ray_hit(lines, p, direction, skip, maxd):
    """First line hit by the ray from p: (distance, line, seg, t, point) or None."""
    far = (p[0] + direction[0] * maxd, p[1] + direction[1] * maxd)
    best = None
    for li, ln in enumerate(lines):
        if li == skip:
            continue
        for si, a, b in ln.segs():
            hit = _cross_segs(p, far, a, b)
            if hit is None:
                continue
            d = hit[0] * maxd
            if d > 1e-9 and (best is None or d < best[0]):
                best = (d, li, si, hit[1], (a[0] + (b[0] - a[0]) * hit[1], a[1] + (b[1] - a[1]) * hit[1]))
    return best


def _end_dir(pts, at_start):
    seq = pts if not at_start else pts[::-1]
    total = _length(seq)
    if total < 1e-12:
        return None
    # chord of the last fifth of the line
    acc, k = 0.0, len(seq) - 1
    while k > 0 and acc < 0.2 * total:
        acc += _d(seq[k - 1], seq[k])
        k -= 1
    a, b = seq[k], seq[-1]
    l = _d(a, b)
    return None if l < 1e-12 else ((b[0] - a[0]) / l, (b[1] - a[1]) / l)


def _attach_ends(lines, size, notes):
    """Ends of the open lines put on the line they touch, or carried on to it."""
    for li, ln in enumerate(lines):
        if ln.closed:
            continue
        for at_start in (True, False):
            p = ln.pts[0] if at_start else ln.pts[-1]
            near = _nearest_on(lines, p, li, SNAP * size)
            if near is not None:
                q = near[4]
                if at_start:
                    ln.pts[0] = q
                else:
                    ln.pts[-1] = q
                lines[near[1]].cuts.append((near[2], near[3]))
                continue
            dr = _end_dir(ln.pts, at_start)
            hit = _ray_hit(lines, p, dr, li, EXTEND * size) if dr else None
            if hit is not None:
                if at_start:
                    ln.pts.insert(0, hit[4])
                else:
                    ln.pts.append(hit[4])
                lines[hit[1]].cuts.append((hit[2], hit[3]))
                notes["extended"] = notes.get("extended", 0) + 1


def _crossings(lines, size):
    cell = max(size / 16.0, 1e-9)
    grid = _seg_grid(lines, cell)
    seen = set()
    for bucket in grid.values():
        for x in range(len(bucket)):
            for y in range(x + 1, len(bucket)):
                (la, sa), (lb, sb) = bucket[x], bucket[y]
                if la == lb:
                    continue
                key = (la, sa, lb, sb) if (la, sa) < (lb, sb) else (lb, sb, la, sa)
                if key in seen:
                    continue
                seen.add(key)
                A, B = lines[la], lines[lb]
                na, nb = len(A.pts), len(B.pts)
                hit = _cross_segs(A.pts[sa], A.pts[(sa + 1) % na], B.pts[sb], B.pts[(sb + 1) % nb])
                if hit is not None:
                    A.cuts.append((sa, hit[0]))
                    B.cuts.append((sb, hit[1]))


def _corner_cuts(ln):
    """Closed line with nothing on it: cut at its corners (its sharpest turns)."""
    n = len(ln.pts)
    out = []
    for i in range(n):
        ang = _interior_free(ln.pts[i - 1], ln.pts[i], ln.pts[(i + 1) % n])
        if ang < 150.0:
            out.append((i, 0.0))
    return out or [(0, 0.0)]


def _interior_free(a, b, c):
    """Angle at b between ba and bc (0..180)."""
    v1, v2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
    l1, l2 = math.hypot(*v1), math.hypot(*v2)
    if l1 < 1e-12 or l2 < 1e-12:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))))


def _build(lines, tol, forced=()):
    """Graph of the lines, cut at their cuts. forced: points to cut at as well."""
    g = _Graph(tol)
    for p in forced:
        for ln in lines:
            for si, a, b in ln.segs():
                d, t, _q = _proj(p, a, b)
                if d <= tol:
                    ln.cuts.append((si, t))
    for li, ln in enumerate(lines):
        if len(ln.pts) < 2:
            continue
        cuts = list(ln.cuts)
        if not ln.closed:
            cuts += [(0, 0.0), (len(ln.pts) - 2, 1.0)]
        elif not cuts:
            cuts = _corner_cuts(ln)
        nseg = len(ln.segs())
        # walk the line, cut points sorted along it
        stops = sorted(set((min(si, nseg - 1), round(t, 12)) for si, t in cuts))
        pts_at = []
        for si, t in stops:
            a, b = ln.segs()[si][1], ln.segs()[si][2]
            pts_at.append((si, t, (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)))
        order = pts_at + ([(pts_at[0][0] + nseg, pts_at[0][1], pts_at[0][2])] if ln.closed else [])
        for k in range(len(order) - 1):
            s0, t0, p0 = order[k]
            s1, t1, p1 = order[k + 1]
            path = [p0]
            for s in range(s0 + 1, s1 + 1):
                path.append(ln.pts[s % len(ln.pts)])
            path.append(p1)
            clean = [path[0]]
            for q in path[1:]:
                if _d(clean[-1], q) > tol * 1e-3:
                    clean.append(q)
            if len(clean) < 2 or _length(clean) <= tol:
                continue
            u, v = g.node(clean[0]), g.node(clean[-1])
            clean[0], clean[-1] = g.nodes[u], g.nodes[v]
            g.edges.append([u, v, clean, li])
    return g


def _prune(g, lines, notes):
    """Edges hanging by one end (a line that reaches nothing there) are left out."""
    alive = [True] * len(g.edges)
    while True:
        deg = {}
        for e, (u, v, _p, _l) in enumerate(g.edges):
            if alive[e]:
                deg[u] = deg.get(u, 0) + 1
                deg[v] = deg.get(v, 0) + 1
        cut = [e for e, (u, v, _p, _l) in enumerate(g.edges) if alive[e] and u != v and (deg[u] == 1 or deg[v] == 1)]
        if not cut:
            break
        for e in cut:
            alive[e] = False
    dropped = {g.edges[e][3] for e in range(len(g.edges)) if not alive[e]}
    kept_lines = {g.edges[e][3] for e in range(len(g.edges)) if alive[e]}
    loose = sorted(l for l in dropped if l not in kept_lines)
    if loose:
        notes["loose"] = [lines[l].comp.get("id") for l in loose]
    g.edges = [g.edges[e] for e in range(len(g.edges)) if alive[e]]


# ------------------------------------------------------------ faces
def _faces(g):
    """Faces of the plane graph: [[(edge, forward)...]], keeping the face on the left."""
    out_at = {}
    for e, (u, v, pts, _l) in enumerate(g.edges):
        out_at.setdefault(u, []).append((math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0]), e, True))
        out_at.setdefault(v, []).append((math.atan2(pts[-2][1] - pts[-1][1], pts[-2][0] - pts[-1][0]), e, False))
    for lst in out_at.values():
        lst.sort()
    used = set()
    faces = []
    for e in range(len(g.edges)):
        for fw in (True, False):
            if (e, fw) in used:
                continue
            cyc = []
            he = (e, fw)
            while he not in used:
                used.add(he)
                cyc.append(he)
                ee, ff = he
                u, v = (g.edges[ee][0], g.edges[ee][1]) if ff else (g.edges[ee][1], g.edges[ee][0])
                lst = out_at[v]
                k = next(i for i, x in enumerate(lst) if x[1] == ee and x[2] == (not ff))
                _a, ne, nf = lst[k - 1]     # just clockwise from the way back
                he = (ne, nf)
                if len(cyc) > 4 * len(g.edges) + 4:
                    raise LayoutError("lines too tangled")
            faces.append(cyc)
    return faces


def _poly(g, cyc):
    pts = []
    for e, fw in cyc:
        p = g.edges[e][2] if fw else g.edges[e][2][::-1]
        pts.extend(p[:-1])
    return pts


def _inner_point(poly, holes=()):
    """A point inside the polygon and outside its holes (centre of the widest
    horizontal chord)."""
    rings = [poly] + [list(h) for h in holes]
    ys = sorted(set(p[1] for r in rings for p in r))
    best = None
    cands = [(ys[i] + ys[i + 1]) * 0.5 for i in range(len(ys) - 1)] or [ys[0]]
    if len(cands) > 60:
        step = len(cands) / 60.0
        cands = [cands[int(i * step)] for i in range(60)]
    for y in cands:
        xs = []
        for r in rings:
            n = len(r)
            for i in range(n):
                a, b = r[i], r[(i + 1) % n]
                if (a[1] > y) != (b[1] > y):
                    xs.append(a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]))
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            w = xs[k + 1] - xs[k]
            if best is None or w > best[0]:
                best = (w, ((xs[k] + xs[k + 1]) * 0.5, y))
    return best[1] if best else poly[0]


# ------------------------------------------------------------ coins et côtés
def _face_vertices(g, cyc):
    """[(point, node or None, edge position)] around the face, in order."""
    out = []
    for k, (e, fw) in enumerate(cyc):
        u, v, pts, _l = g.edges[e]
        seq = pts if fw else pts[::-1]
        node = u if fw else v
        out.append((seq[0], node, k))
        for p in seq[1:-1]:
            out.append((p, None, k))
    return out


def _corners(g, cyc, degree, junctions_first=False, near=0.0):
    """The 4 corners of a face. Sharpest turns first, a point where lines meet
    counting for more (JUNCTION_BONUS). A bend right next to such a point
    (closer than `near` along the face) gives its place to it.
    junctions_first: the points where lines meet come before any bend (a line
    drawn with a bend near its end otherwise makes patches that cannot agree
    on their segments)."""
    verts = _face_vertices(g, cyc)
    n = len(verts)
    inner_of, junction = {}, {}
    for i in range(n):
        a, b, c = verts[i - 1][0], verts[i][0], verts[(i + 1) % n][0]
        v1 = (b[0] - a[0], b[1] - a[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        turn = math.degrees(math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1]))
        inner_of[i] = 180.0 - turn      # face on the left: a left turn is a convex corner
        node = verts[i][1]
        junction[i] = node is not None and degree.get(node, 0) >= 3
    scored = []
    for i in range(n):
        inner = inner_of[i]
        if inner > (172.0 if junction[i] else MAX_CORNER):
            continue
        if junctions_first:
            score = inner - (1000.0 if junction[i] else 0.0)
        else:
            score = inner - (JUNCTION_BONUS if junction[i] else 0.0)
        scored.append((score, i))
    scored.sort()
    if len(scored) < 4:
        # v0.41.15: a rounded corner turns a little at each of its points; a run
        # of points turning the same way by ROUND_CORNER or more is one corner,
        # at its middle (an L whose ends are rounded, cut from its inner corner)
        taken = {i for _s, i in scored}
        turn = [180.0 - inner_of[i] for i in range(n)]
        flat = [i for i in range(n) if turn[i] <= 1.0 or i in taken]
        if flat:
            start = flat[0]
            run, total = [], 0.0
            for k in range(1, n + 1):
                i = (start + k) % n
                if turn[i] > 1.0 and i not in taken:
                    run.append(i)
                    total += turn[i]
                    continue
                if run and total >= ROUND_CORNER:
                    scored.append((180.0 - total, run[len(run) // 2]))
                run, total = [], 0.0
            scored.sort()
    if len(scored) < 4:
        raise LayoutError("a region of the lines has %d corners, it needs 4: add a line or a corner"
                          % len(scored))
    chosen = [i for _s, i in scored[:4]]
    if near > 0 and not junctions_first:
        # distance along the face between neighbours
        step = [_d(verts[i][0], verts[(i + 1) % n][0]) for i in range(n)]
        for k, i in enumerate(chosen):
            if junction[i]:
                continue
            for direction in (1, -1):
                j, run = i, 0.0
                while True:
                    run += step[j] if direction == 1 else step[(j - 1) % n]
                    j = (j + direction) % n
                    if run > near or j == i:
                        break
                    if junction[j] and j not in chosen and inner_of[j] <= 172.0:
                        chosen[k] = j
                        break
                if junction[chosen[k]]:
                    break
    if len(set(chosen)) < 4:
        raise LayoutError("a region of the lines has corners too close to each other: add a line")
    rest = [sc for sc, i in scored[4:] if i not in chosen]
    worst = max(sc for sc, i in scored if i in chosen) if not junctions_first else None
    if rest and worst is not None and rest[0] - worst < 5.0 and worst > 60.0 and not junctions_first:
        raise LayoutError("a region of the lines has more than 4 corners: add a line to split it")
    return sorted(chosen), verts


# ------------------------------------------------------------ anneau : 4 traits ajoutés
def _ring_chords(outer_poly, hole_poly):
    """4 straight lines from the hole's corners to the outline's (a frame
    around a square), or None."""
    def corners4(poly, toward=None):
        n = len(poly)
        sc = sorted((_interior_free(poly[i - 1], poly[i], poly[(i + 1) % n]), i) for i in range(n))
        if len(sc) >= 4 and sc[3][0] < 150.0:
            return [poly[i] for i in sorted(i for _a, i in sc[:4])]
        if toward is None:
            return None
        cx = sum(p[0] for p in poly) / n
        cy = sum(p[1] for p in poly) / n
        out = []
        for t in toward:
            ang = math.atan2(t[1] - cy, t[0] - cx)
            out.append(min(poly, key=lambda p: abs(math.remainder(math.atan2(p[1] - cy, p[0] - cx) - ang,
                                                                   2 * math.pi))))
        return out
    oc = corners4(outer_poly)
    hc = corners4(hole_poly, oc)
    if oc is None:
        oc = corners4(outer_poly, hc)
    if oc is None or hc is None or len(set(oc)) < 4 or len(set(hc)) < 4:
        return None
    # same turning sense, then the rotation that makes the shortest lines
    def ccw(pts):
        return pts if signed_area(pts) > 0 else pts[::-1]
    oc, hc = ccw(oc), ccw(hc)
    best = min(range(4), key=lambda r: sum(_d(hc[k], oc[(k + r) % 4]) for k in range(4)))
    return [(hc[k], oc[(k + best) % 4]) for k in range(4)]


# ------------------------------------------------------------ nombres de segments
def _counts(g, faces_sides, h, held=None, support=0.0):
    """Segments of every edge. held: {edge: number of its ends with a support
    loop}; such an edge keeps one short segment per held end."""
    want, n = [], []
    for e, (_u, _v, pts, _l) in enumerate(g.edges):
        ends = (held or {}).get(e, 0)
        length = _length(pts)
        free = max(length - support * ends, 0.0)
        w = max(free / h, 1e-9) + ends
        want.append(w)
        n.append(max(1 + ends if free > 0.5 * support else max(1, ends), int(round(w))))
    for _ in range(4000):
        bad = None
        for sides in faces_sides:
            for a, b in ((0, 2), (1, 3)):
                sa = sum(n[e] for e, _f in sides[a])
                sb = sum(n[e] for e, _f in sides[b])
                if sa != sb:
                    bad = (sides[a], sides[b]) if sa < sb else (sides[b], sides[a])
                    break
            if bad:
                break
        if bad is None:
            return n
        low = bad[0]
        e = min((e for e, _f in low), key=lambda e: n[e] / want[e])
        n[e] += 1
    raise LayoutError("no matching number of segments for these lines")


# ------------------------------------------------------------ remplissage
def _support_ends(g, lines):
    """{edge: (start held, end held)}: an end is held when another interior
    line leaves its node (not this edge's own line going straight on): the
    loops that hold that line cross this edge close to the node."""
    at = {}
    for e, (u, v, pts, li) in enumerate(g.edges):
        at.setdefault(u, []).append((e, (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])))
        at.setdefault(v, []).append((e, (pts[-2][0] - pts[-1][0], pts[-2][1] - pts[-1][1])))

    def holds(kind):
        return kind in ("line", "guide_loop")
    out = {}
    for e, (u, v, pts, li) in enumerate(g.edges):
        res = []
        for node, mine in ((u, (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])),
                           (v, (pts[-2][0] - pts[-1][0], pts[-2][1] - pts[-1][1]))):
            held = False
            for f, d in at[node]:
                if f == e or not holds(lines[g.edges[f][3]].kind):
                    continue
                if len(at[node]) == 2 and g.edges[f][3] == li:
                    continue      # a point of the line itself (bend, bevel vertex): nothing to hold
                l1, l2 = math.hypot(*mine), math.hypot(*d)
                if l1 < 1e-12 or l2 < 1e-12:
                    continue
                ang = math.degrees(math.acos(max(-1.0, min(1.0, (mine[0] * d[0] + mine[1] * d[1]) / (l1 * l2)))))
                if ang > 155.0 or ang < 30.0:
                    continue      # straight on (the same line carried on), or too close
                                  # to this edge for a loop to pass between them
                held = True
                break
            res.append(held)
        out[e] = tuple(res)
    return out


def _held_points(pts, n, start, end, support):
    """n segments along the polyline: a short first / last one (support) at a
    held end, the rest shared evenly."""
    length = _length(pts)
    k = int(start) + int(end)
    if not k or n <= k or support <= 0:
        return _along(pts, n)
    w = min(support, length / (k + 1.0) * 0.8)
    stops = [0.0]
    if start:
        stops.append(w)
    a, b = (w if start else 0.0), (length - w if end else length)
    m = n - k
    stops += [a + (b - a) * i / m for i in range(1, m)]
    if end:
        stops.append(length - w)
    stops.append(length)
    if start:
        stops.insert(2, None)
        stops = [x for x in stops if x is not None]
    stops = sorted(set(round(x, 12) for x in stops))
    if len(stops) != n + 1:      # numerical tie: fall back on even segments
        return _along(pts, n)
    acc = [0.0]
    for i in range(1, len(pts)):
        acc.append(acc[-1] + _d(pts[i - 1], pts[i]))
    out, j = [], 1
    for t in stops:
        while j < len(acc) - 1 and acc[j] < t:
            j += 1
        span = acc[j] - acc[j - 1]
        f = 0.0 if span < 1e-12 else min(1.0, max(0.0, (t - acc[j - 1]) / span))
        out.append((pts[j - 1][0] + (pts[j][0] - pts[j - 1][0]) * f, pts[j - 1][1] + (pts[j][1] - pts[j - 1][1]) * f))
    out[0], out[-1] = pts[0], pts[-1]
    return out


def fill_lines(components, rings=0, respect_segments=True, density=None, support=0.0):
    """Patchs entre les lignes de force, ou (None, raison). Rend un
    FillResult quand il y a des traits intérieurs (ou des formes fermées
    tracées en guide) et que chaque face se découpe en patch à 4 côtés."""
    comps = [c for c in components if len(c.get("points") or ()) >= 2]
    closed = [c for c in comps if c.get("closed") and len(c["points"]) >= 3]
    real = [c for c in closed if not is_guide(c)]
    if not real:
        return None, None
    outer = max(real, key=lambda c: abs(signed_area(c["points"])))
    opoly = [tuple(p) for p in outer["points"]]
    xs = [p[0] for p in opoly]
    ys = [p[1] for p in opoly]
    size = max(max(xs) - min(xs), max(ys) - min(ys), 1e-9)

    def inside(pts, share=0.8):
        pts = [tuple(p) for p in pts]
        near = sum(1 for p in pts if point_in_polygon(p, opoly) or
                   min(_proj(p, opoly[i - 1], opoly[i])[0] for i in range(len(opoly))) <= SNAP * size)
        return near >= share * len(pts)

    inner_closed = [c for c in closed if c is not outer and inside(c["points"], 1.0)]
    opens = [c for c in comps if not c.get("closed") and inside(c["points"])]
    guides_closed = [c for c in inner_closed if is_guide(c)]
    if not opens and not guides_closed:
        return None, None
    others = [c for c in comps if c is not outer and not any(c is k for k in inner_closed + opens)]
    if others:
        return None, "lines outside the outline: interior lines need one outline"

    holes = [c for c in inner_closed if not is_guide(c)
             and not any(o is not c and not is_guide(o) and all(point_in_polygon(tuple(p), c["points"])
                                                                 for p in o["points"]) for o in inner_closed)]
    h = (_length(opoly + [opoly[0]]) / float(density)) if density else math.sqrt(abs(signed_area(opoly))) / 10.0
    notes = {}
    tol = 1e-6 * size

    def make_lines(extra):
        lines = [_Line(outer["points"], True, outer, "outline")]
        lines += [_Line(c["points"], True, c, "guide_loop" if is_guide(c) else "loop") for c in inner_closed]
        lines += [_Line(c["points"], False, c, "line") for c in opens]
        lines += [_Line([a, b], False, {"id": None}, "chord") for a, b in extra]
        return lines

    def layout(extra, forced):
        notes.clear()
        lines = make_lines(extra)
        _attach_ends(lines, size, notes)
        _crossings(lines, size)
        g = _build(lines, tol, forced)
        _prune(g, lines, notes)
        if not g.edges:
            raise LayoutError("no line to fill")
        return lines, g

    support = max(0.0, float(support or 0.0))

    keep = []
    for c in [outer] + inner_closed + opens:
        keep += kept_points(c, respect_segments)

    def attempt_layout(junctions_first):
        extra, forced = [], list(keep)
        for attempt in range(4):
            try:
                lines, g = layout(extra, forced)
                cycles = _faces(g)
            except LayoutError as exc:
                return None, str(exc)
            degree = {}
            for u, v, _p, _l in g.edges:
                degree[u] = degree.get(u, 0) + 1
                degree[v] = degree.get(v, 0) + 1
            polys = [_poly(g, c) for c in cycles]
            bounded = [i for i, p in enumerate(polys) if len(p) >= 3 and signed_area(p) > 1e-12 * size * size]
            rims = [i for i, p in enumerate(polys) if i not in bounded and len(p) >= 2]
            # each separate piece's rim (negative face) goes as a hole into the smallest face around it
            main_rim = None
            holes_of = {i: [] for i in bounded}
            for r in rims:
                p = polys[r]
                if any(_d(q, opoly[0]) < 1e-9 for q in p) or abs(abs(signed_area(p)) - abs(signed_area(opoly))) < \
                        1e-9 * size * size:
                    main_rim = r
                    continue
                probe = p[0]
                around = [i for i in bounded if point_in_polygon(probe, polys[i])
                          and not any(_d(probe, q) < tol for q in polys[i])]
                if around:
                    host = min(around, key=lambda i: abs(signed_area(polys[i])))
                    holes_of[host].append(r)
            filled = []
            for i in bounded:
                # a face with a hole: fill the ring between them, not the hole
                pin = _inner_point(polys[i], [polys[r] for r in holes_of[i]])
                if not point_in_polygon(pin, opoly):
                    continue
                if any(point_in_polygon(pin, [tuple(p) for p in hc["points"]]) for hc in holes):
                    continue
                filled.append(i)
            for i in filled:
                seen_e = [e for e, _fw in cycles[i]]
                if len(set(seen_e)) != len(seen_e):
                    # a line that joins two shapes without closing a region (one
                    # spoke between an outline and its hole): the usual fill
                    # knows how to follow such a guide.
                    return None, None
            ringed = [i for i in filled if holes_of[i]]
            if ringed:
                if attempt >= 2:
                    return None, "a region with a hole could not be split in 4"
                new = []
                for i in ringed:
                    if len(holes_of[i]) > 1:
                        return None, "several shapes inside one region: add lines between them"
                    ch = _ring_chords(polys[i], polys[holes_of[i][0]][::-1])
                    if ch is None:
                        return None, "a region with a hole could not be split in 4"
                    new += ch
                extra = extra + new
                continue
            # corners of every face; corners in the middle of a line become cut points
            try:
                info_c = [_corners(g, cycles[i], degree, junctions_first, 0.5 * h) for i in filled]
            except LayoutError as exc:
                return None, str(exc)
            missing = []
            for idx, verts in info_c:
                for k in idx:
                    if verts[k][1] is None:
                        missing.append(verts[k][0])
            if missing:
                forced = forced + missing
                continue
            break
        else:
            return None, "the lines could not be laid out in patches"

        # sides: the edges between two corners
        faces_sides = []
        for (idx, verts), i in zip(info_c, filled):
            cyc = cycles[i]
            starts = [verts[k][2] for k in idx]      # corner k starts the edge at position verts[k][2]
            sides = []
            for s in range(4):
                a, b = starts[s], starts[(s + 1) % 4]
                run = []
                k = a
                while k != b or not run:
                    run.append(cyc[k % len(cyc)])
                    k = (k + 1) % len(cyc)
                    if len(run) > len(cyc):
                        return None, "a region of the lines could not be read"
                sides.append(run)
            if any(not s for s in sides):
                return None, "a region of the lines has an empty side"
            faces_sides.append(sides)
        ends = _support_ends(g, lines) if support > 0 else {}
        try:
            n = _counts(g, faces_sides, h, {e: int(a) + int(b) for e, (a, b) in ends.items()}, support)
        except LayoutError as exc:
            return None, str(exc)

        samples = {}

        def edge_pts(e, fw):
            if e not in samples:
                pts = g.edges[e][2]
                a, b = ends.get(e, (False, False))
                samples[e] = _held_points(pts, n[e], a, b, support)
            p = samples[e]
            return p if fw else p[::-1]

        def side_pts(run):
            out = []
            for e, fw in run:
                p = edge_pts(e, fw)
                out.extend(p if not out else p[1:])
            return out

        mesh = _Mesh()
        for sides in faces_sides:
            S = [side_pts(s) for s in sides]
            _coons(mesh, S[0], S[1], S[2][::-1], S[3][::-1])
        verts = list(mesh.v)
        faces = list(mesh.f)
        on_line = set()
        for e, pts in samples.items():
            for p in pts:
                on_line.add(mesh.vid(p))
        _smooth_if_folded(verts, faces, on_line)
        res = FillResult(verts, faces, len(opoly), 0, {})
        q = quality(res)
        if q["flipped"]:
            return None, "the patches between the lines fold over (%d quads): add lines where they bend" % q["flipped"]
        q.update({"lines": {"patches": len(faces_sides), "pieces": len(g.edges), "added": len(extra),
                            "loose": notes.get("loose", []), "extended": notes.get("extended", 0),
                            "support": support},
                  "regions": len(faces_sides), "outer": outer.get("id"),
                  "inner": [c.get("id") for c in inner_closed], "respect_segments": respect_segments,
                  "transitions": 0})
        res.info = q
        return res, None

    res, why = attempt_layout(False)
    if res is None:
        res2, why2 = attempt_layout(True)
        if res2 is not None:
            return res2, None
    return res, why


def _smooth_if_folded(verts, faces, fixed, rounds=60):
    """Folded quads (a patch bent too much for a plain grid): the free vertices
    are moved to the middle of their neighbours until nothing folds."""
    def folded():
        return [f for f in faces if signed_area([verts[i] for i in f]) <= 0]
    if not folded():
        return
    nb = {}
    for f in faces:
        for k in range(4):
            a, b = f[k], f[(k + 1) % 4]
            nb.setdefault(a, set()).add(b)
            nb.setdefault(b, set()).add(a)
    free = [i for i in nb if i not in fixed]
    for _ in range(rounds):
        for i in free:
            ns = nb[i]
            verts[i] = (sum(verts[j][0] for j in ns) / len(ns), sum(verts[j][1] for j in ns) / len(ns))
        if not folded():
            return
