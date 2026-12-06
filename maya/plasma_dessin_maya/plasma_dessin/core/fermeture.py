"""Fermeture « fictive » des traits ouverts (v0.22.0).

Romain, 6 déc 2026 : « Il ne doit pas y avoir nécessité que les path soient
fermés, c'est l'algo qui ferme "fictivement" s'il a besoin, mais ce ne doit pas
être forcément matérialisé par l'user. On peut donc avoir plein de draw non
connectés et ça peut quand même fill. Si c'est pas bon, l'user va rajouter des
traits, guides pour aider etc. »

Les traits de bord ouverts (segments, main levée, arcs, polylignes, chemins
ouverts, Classic ouverts) deviennent un ou plusieurs contours fermés, calculés
à chaque Fill, jamais dessinés dans la scène :

1. les croisements entre traits sont trouvés ; un bout qui dépasse d'un
   croisement (court par rapport au trait) est coupé ;
2. un bout posé sur un autre trait (à 1 % de la taille près) s'y accroche ; un
   bout droit qui pointe vers un autre trait proche (20 % de la taille) est
   prolongé jusqu'à lui ;
3. les bouts restés libres sont reliés deux à deux, les plus proches d'abord
   (d'abord entre traits différents) : en coin vif si leurs directions se
   croisent tout près (deux traits droits), sinon par un segment droit (arcs) ;
4. le contour extérieur de ce réseau est le bord du Fill. Les traits qui
   restent à l'intérieur ne servent pas (pas encore en guides).

Les formes déjà fermées (cercles, rectangles...) ne sont pas touchées : un
cercle dans le contour fictif reste un trou. Un trait ouvert dessiné dans une
forme fermée n'est pas un bord : il reste ignoré, comme avant la v0.22.0.
"""
import math

from .fill import is_guide, point_in_polygon, signed_area


def _d(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _clean(points):
    out = []
    for p in points:
        q = (float(p[0]), float(p[1]))
        if not out or _d(q, out[-1]) > 1e-12:
            out.append(q)
    return out


def _all_inside(points, loop, tol=0.0):
    """Every point inside the loop, or on its edge (within tol): a line drawn
    from one side of a shape to the other stays inside it."""
    for p in points:
        q = (float(p[0]), float(p[1]))
        if point_in_polygon(q, loop):
            continue
        if tol <= 0 or not any(_project(q, loop[i], loop[(i + 1) % len(loop)])[0] <= tol
                               for i in range(len(loop))):
            return False
    return True


def _seg_inter(a, b, c, d, eps=1e-12):
    """(t, u) where segments ab and cd cross (inside both, ends included), or None."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < eps:
        return None
    qp = (c[0] - a[0], c[1] - a[1])
    t = (qp[0] * s[1] - qp[1] * s[0]) / den
    u = (qp[0] * r[1] - qp[1] * r[0]) / den
    if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
        return min(1.0, max(0.0, t)), min(1.0, max(0.0, u))
    return None


def _project(p, a, b):
    """(distance, t, point) of p onto segment ab."""
    ab = (b[0] - a[0], b[1] - a[1])
    L2 = ab[0] * ab[0] + ab[1] * ab[1]
    t = 0.0 if L2 < 1e-24 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / L2))
    q = (a[0] + ab[0] * t, a[1] + ab[1] * t)
    return _d(p, q), t, q


class _Curve:
    def __init__(self, cid, pts):
        self.id = cid
        self.pts = pts
        self.cum = [0.0]
        for i in range(1, len(pts)):
            self.cum.append(self.cum[-1] + _d(pts[i - 1], pts[i]))
        self.length = self.cum[-1]
        self.cuts = []          # (arc length, point) where another line crosses or meets it

    def at(self, seg, t):
        return self.cum[seg] + t * (self.cum[seg + 1] - self.cum[seg])

    def piece(self, s0, s1):
        """Points of the curve between arc lengths s0 < s1."""
        out = [self.point_at(s0)]
        for i in range(1, len(self.pts) - 1):
            if s0 < self.cum[i] < s1:
                out.append(self.pts[i])
        out.append(self.point_at(s1))
        return out

    def point_at(self, s):
        if s <= 0:
            return self.pts[0]
        if s >= self.length:
            return self.pts[-1]
        for i in range(1, len(self.pts)):
            if self.cum[i] >= s:
                seg = self.cum[i] - self.cum[i - 1]
                t = 0.0 if seg < 1e-15 else (s - self.cum[i - 1]) / seg
                a, b = self.pts[i - 1], self.pts[i]
                return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        return self.pts[-1]


def _end_ray(cv, side, part=0.25, flat=0.025):
    """Outward unit direction of a straight end (chord of its last quarter), or
    None when the end is curved (an arc keeps a straight bridge, not a point)."""
    span = part * cv.length
    if span <= 1e-12:
        return None
    if side == 0:
        p, back = cv.pts[0], cv.point_at(span)
        inner = [q for q, c in zip(cv.pts, cv.cum) if 0.0 < c < span]
    else:
        p, back = cv.pts[-1], cv.point_at(cv.length - span)
        inner = [q for q, c in zip(cv.pts, cv.cum) if cv.length - span < c < cv.length]
    L = _d(p, back)
    if L <= 1e-12:
        return None
    u = ((p[0] - back[0]) / L, (p[1] - back[1]) / L)
    for q in inner:
        if abs((q[0] - back[0]) * u[1] - (q[1] - back[1]) * u[0]) > flat * L:
            return None
    return u


def _ray_hit(p, u, a, b):
    """(distance along the ray, t on ab, point) where the ray p + u.s (s > 0) meets ab."""
    r = (b[0] - a[0], b[1] - a[1])
    den = u[0] * r[1] - u[1] * r[0]
    if abs(den) < 1e-12:
        return None
    qp = (a[0] - p[0], a[1] - p[1])
    s = (qp[0] * r[1] - qp[1] * r[0]) / den
    t = (qp[0] * u[1] - qp[1] * u[0]) / den
    if s <= 1e-12 or not (-1e-9 <= t <= 1 + 1e-9):
        return None
    t = min(1.0, max(0.0, t))
    return s, t, (a[0] + r[0] * t, a[1] + r[1] * t)


def _corner(p, up, q, uq, gap, reach=1.5):
    """Where the straight ends p (direction up) and q (direction uq) meet when both
    are carried on, if that is ahead of both and close (within reach x gap)."""
    if up is None or uq is None:
        return None
    den = up[0] * uq[1] - up[1] * uq[0]
    if abs(den) < 1e-6:
        return None
    qp = (q[0] - p[0], q[1] - p[1])
    s = (qp[0] * uq[1] - qp[1] * uq[0]) / den
    t = (qp[0] * up[1] - qp[1] * up[0]) / den
    if s <= 1e-12 or t <= 1e-12 or s > reach * gap or t > reach * gap:
        return None
    return (p[0] + up[0] * s, p[1] + up[1] * s)


def close_open(components, snap=0.01, overshoot=0.35, extend=0.2):
    """(composants, info) : les traits de bord ouverts remplacés par les
    contours fermés qu'ils dessinent. Sans trait ouvert : inchangés.

    snap : accroche d'un bout sur un autre trait, en part de la taille.
    overshoot : un bout au-delà d'un croisement, plus court que cette part du
    reste du trait (entre ses croisements), est un dépassement coupé.
    extend : un bout droit qui pointe vers un autre trait à moins de cette part
    de la taille est prolongé jusqu'à lui.
    info : {"open": n, "bridges": n, "gaps_closed": n, "extended": n,
            "trimmed": n, "loops": n, "ids": [...]}"""
    opens = [c for c in components
             if not c.get("closed") and not is_guide(c) and len(c.get("points") or ()) >= 2]
    # A line drawn inside a closed shape (its ends may touch the edge) is not a
    # border: it stays out (as before v0.22.0), otherwise its fictive closure
    # would become a hole.
    shapes = [c["points"] for c in components
              if c.get("closed") and not is_guide(c) and len(c.get("points") or ()) >= 3]
    if shapes:
        span = [q for sh in shapes for q in sh]
        ext = max(max(q[0] for q in span) - min(q[0] for q in span),
                  max(q[1] for q in span) - min(q[1] for q in span), 1e-9)
        opens = [c for c in opens if not any(_all_inside(c["points"], sh, snap * ext) for sh in shapes)]
    if not opens:
        return components, None
    curves = []
    for c in opens:
        pts = _clean(c["points"])
        if len(pts) >= 2:
            curves.append(_Curve(c.get("id"), pts))
    allpts = [p for cv in curves for p in cv.pts]
    xs, ys = [p[0] for p in allpts], [p[1] for p in allpts]
    size = max(math.hypot(max(xs) - min(xs), max(ys) - min(ys)), 1e-9)
    tol = snap * size

    # 1. Crossings between different lines (both ends of each segment included).
    for i, ci in enumerate(curves):
        for j in range(i + 1, len(curves)):
            cj = curves[j]
            for si in range(len(ci.pts) - 1):
                a, b = ci.pts[si], ci.pts[si + 1]
                for sj in range(len(cj.pts) - 1):
                    c_, d = cj.pts[sj], cj.pts[sj + 1]
                    if (max(a[0], b[0]) < min(c_[0], d[0]) or max(c_[0], d[0]) < min(a[0], b[0])
                            or max(a[1], b[1]) < min(c_[1], d[1]) or max(c_[1], d[1]) < min(a[1], b[1])):
                        continue
                    hit = _seg_inter(a, b, c_, d)
                    if hit is None:
                        continue
                    t, u = hit
                    p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                    ci.cuts.append((ci.at(si, t), p))
                    cj.cuts.append((cj.at(sj, u), p))

    # 2. Ends: met (on another line), extended to the line they point at, cut
    #    (overshoot past a crossing) or free.
    reach = extend * size
    pending = []       # (curve index, side, point, arc length of the end)
    trimmed = 0
    bridges = []       # straight fictive segments [(p, q)]
    for k, cv in enumerate(curves):
        cv.lo, cv.hi = 0.0, cv.length
        for side in (0, 1):
            p = cv.pts[0] if side == 0 else cv.pts[-1]
            s_end = 0.0 if side == 0 else cv.length
            # Already on a crossing (ends meet, or the end touches a line)?
            if any(abs(s - s_end) <= tol for s, _q in cv.cuts):
                continue
            pending.append((k, side, p, s_end))

    def overshoot_of(cv, side):
        """Arc length where a short tail past a crossing starts, or None."""
        cut = sorted(s for s, _q in cv.cuts)
        if not cut:
            return None
        tail = cut[0] if side == 0 else cv.length - cut[-1]
        # Short against the rest of the line (between its crossings, or past
        # its only crossing): it sticks out.
        rest = (cut[-1] - cut[0]) if len(cut) >= 2 else cv.length - tail
        if tail <= max(overshoot * rest, 3 * tol):
            return cut[0] if side == 0 else cut[-1]
        return None

    # 2a. Hooked on a line within the snap distance, or extended straight to the
    #     line it points at (a stroke stopped a little short of the next one).
    later = []
    extended = 0
    for k, side, p, s_end in pending:
        cv = curves[k]
        if overshoot_of(cv, side) is not None:
            later.append((k, side, p, s_end))
            continue
        best = None
        for m, other in enumerate(curves):
            if m == k:
                continue
            for si in range(len(other.pts) - 1):
                dd, t, q = _project(p, other.pts[si], other.pts[si + 1])
                if dd <= tol and (best is None or dd < best[0]):
                    best = (dd, m, other.at(si, t), q)
        if best is None:
            ray = _end_ray(cv, side)
            if ray is not None:
                for m, other in enumerate(curves):
                    if m == k:
                        continue
                    for si in range(len(other.pts) - 1):
                        hit = _ray_hit(p, ray, other.pts[si], other.pts[si + 1])
                        if hit is not None and hit[0] <= reach and (best is None or hit[0] < best[0]):
                            best = (hit[0], m, other.at(si, hit[1]), hit[2])
        if best is not None:
            _dd, m, s_other, q = best
            curves[m].cuts.append((s_other, q))
            cv.cuts.append((s_end, p))
            bridges.append((p, q))
            if _dd > tol:
                extended += 1
            continue
        later.append((k, side, p, s_end))

    # 2b. Past a crossing by a short tail: an overshoot, cut off. Otherwise free.
    ends = []          # (curve index, 0 start / 1 end, point)
    for k, side, p, s_end in later:
        cv = curves[k]
        if any(abs(s - s_end) <= tol for s, _q in cv.cuts):
            continue          # met meanwhile by a line extended to it
        at = overshoot_of(cv, side)
        if at is not None:
            if side == 0:
                cv.lo = at
            else:
                cv.hi = at
            trimmed += 1
            continue
        ends.append((k, side, p))

    # 3. Free ends joined two by two, the nearest first (other lines first). Two
    #    straight ends whose directions meet close by make a sharp corner there.
    used = set()
    pairs = []
    rays = {(k, side): _end_ray(curves[k], side) for k, side, _p in ends}
    for same in (False, True):
        cand = []
        for i in range(len(ends)):
            for j in range(i + 1, len(ends)):
                ki, kj = ends[i][0], ends[j][0]
                if (ki == kj) != same:
                    continue
                cand.append((_d(ends[i][2], ends[j][2]), i, j))
        cand.sort()
        for gap, i, j in cand:
            if i in used or j in used:
                continue
            used.update((i, j))
            p, q = ends[i][2], ends[j][2]
            corner = _corner(p, rays[ends[i][:2]], q, rays[ends[j][:2]], gap)
            if corner is not None:
                bridges += [(p, corner), (corner, q)]
            else:
                bridges.append((p, q))
            pairs.append((p, q))

    # 4. The network: pieces of the lines between their cuts, and the bridges.
    edges = []
    for cv in curves:
        marks = sorted({cv.lo, cv.hi} | {s for s, _q in cv.cuts if cv.lo + 1e-12 < s < cv.hi - 1e-12})
        for s0, s1 in zip(marks, marks[1:]):
            if s1 - s0 > 1e-12:
                piece = cv.piece(s0, s1)
                edges += list(zip(piece, piece[1:]))
    edges += [(p, q) for p, q in bridges if _d(p, q) > 1e-12]
    loops = _outer_loops(edges, max(1e-9 * size, 1e-12))
    loops = [lp for lp in loops if abs(signed_area(lp)) > 1e-6 * size * size]
    others = [c for c in components if c not in opens]
    made = []
    for n, lp in enumerate(loops):
        made.append({"id": "fictive-%d" % (n + 1), "type": "path", "closed": True, "points": lp,
                     "data": {"fictive": True, "from": [c.get("id") for c in opens]}})
    info = {"open": len(opens), "bridges": len(bridges),
            "gaps_closed": len(pairs) + extended, "extended": extended,
            "trimmed": trimmed, "loops": len(made),
            "ids": [c.get("id") for c in opens]}
    return others + made, info


def _outer_loops(edges, eps):
    """Outer boundaries (CCW) of a set of straight edges: crossings already
    split, dangling pieces pruned, then the outer face of each connected part."""
    index, verts = {}, []

    def vid(p):
        key = (round(p[0] / eps), round(p[1] / eps))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                k = (key[0] + dx, key[1] + dy)
                if k in index:
                    return index[k]
        index[key] = len(verts)
        verts.append(p)
        return index[key]

    adj = {}
    for p, q in edges:
        a, b = vid(p), vid(q)
        if a == b:
            continue
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    # Crossings inside straight pieces (bridges over lines): split them too.
    _split_crossings(adj, verts, vid)
    # Dangling pieces off.
    changed = True
    while changed:
        changed = False
        for v in [v for v, nb in adj.items() if len(nb) <= 1]:
            for w in adj.pop(v, ()):
                adj.get(w, set()).discard(v)
            changed = True
    if not adj:
        return []
    order = {}
    for v, nb in adj.items():
        order[v] = sorted(nb, key=lambda w: math.atan2(verts[w][1] - verts[v][1], verts[w][0] - verts[v][0]))
    seen = set()
    faces = []
    for v in adj:
        for w in adj[v]:
            if (v, w) in seen:
                continue
            face, a, b = [], v, w
            for _guard in range(len(verts) * 4 + 8):
                if (a, b) in seen:
                    break
                seen.add((a, b))
                face.append(a)
                ring = order[b]
                i = ring.index(a)
                a, b = b, ring[i - 1]          # next edge: the most clockwise turn
            if len(face) >= 3:
                faces.append([verts[i] for i in face])
    # With this turn, bounded faces run counter-clockwise; each outer face runs
    # clockwise (negative area): reversed, it is the outline.
    return [f[::-1] for f in faces if signed_area(f) < 0]


def _split_crossings(adj, verts, vid):
    edges = sorted({(min(a, b), max(a, b)) for a, nb in adj.items() for b in nb})
    splits = {}
    for i, (a, b) in enumerate(edges):
        pa, pb = verts[a], verts[b]
        for c, d in edges[i + 1:]:
            if len({a, b, c, d}) < 4:
                continue
            pc, pd = verts[c], verts[d]
            if (max(pa[0], pb[0]) < min(pc[0], pd[0]) or max(pc[0], pd[0]) < min(pa[0], pb[0])
                    or max(pa[1], pb[1]) < min(pc[1], pd[1]) or max(pc[1], pd[1]) < min(pa[1], pb[1])):
                continue
            hit = _seg_inter(pa, pb, pc, pd)
            if hit is None:
                continue
            t, u = hit
            if 1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9:
                x = vid((pa[0] + (pb[0] - pa[0]) * t, pa[1] + (pb[1] - pa[1]) * t))
                splits.setdefault((a, b), []).append((t, x))
                splits.setdefault((c, d), []).append((u, x))
    for (a, b), cuts in splits.items():
        adj[a].discard(b)
        adj[b].discard(a)
        chain = [a] + [x for _t, x in sorted(cuts)] + [b]
        for p, q in zip(chain, chain[1:]):
            if p != q:
                adj.setdefault(p, set()).add(q)
                adj.setdefault(q, set()).add(p)
