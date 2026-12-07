"""Mesh source (scan) : le dessin reste plan (u, v), puis chaque point est
relevé sur le mesh dans l'axe de projection choisi (dessus, côté, face...) et
décalé le long de sa normale.

Le noyau du dessin ne change pas : il travaille toujours dans un plan 2D (u, v)
(x, z vu de dessus par défaut). Une `Surface` répond à deux questions :
  * lift(frame, u, v) -> (point 3D, normale) du premier point du mesh vu depuis
                         l'observateur dans l'axe du repère, ou None ;
  * ray(o, d)         -> point 3D touché par un rayon (souris), ou None.
`Lifter` applique le décalage et met les résultats en cache. Sans surface, il
rend (x, 0, z) : le comportement d'origine (sol Y = 0) est inchangé.

Limite assumée : projection plane. Les parties cachées vues depuis l'axe
choisi ne sont pas atteignables, et les zones très inclinées par rapport à
l'axe donnent des quads étirés en 3D : on change d'axe pour elles.
"""
import math
from typing import Callable, Optional, Tuple

Vec2 = Tuple[float, float]
Vec3 = Tuple[float, float, float]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(v):
    n = math.sqrt(_dot(v, v))
    return (0.0, 1.0, 0.0) if n < 1e-15 else (v[0] / n, v[1] / n, v[2] / n)


# ------------------------------------------------------------ axes de projection
# Le dessin se fait dans un plan (u, v) ; la projection relève chaque point le
# long de -w, depuis le côté w du scan (là où se trouve celui qui regarde).
AXES = {
    "+Y": (1, 1, "Top (+Y)"),
    "-Y": (1, -1, "Bottom (-Y)"),
    "+X": (0, 1, "Right (+X)"),
    "-X": (0, -1, "Left (-X)"),
    "+Z": (2, 1, "Front (+Z)"),
    "-Z": (2, -1, "Back (-Z)"),
}
_UV = {1: (0, 2), 0: (2, 1), 2: (0, 1)}  # axe -> indices (u, v)


class Frame:
    """Repère de projection : (u, v) dans le plan, w vers l'observateur.

    Axis frames ("+Y", "-X"...) as before. v0.41.0 (Romain, 7 déc 12 h 44 :
    dessin tout en 3D, sans aucun axe) : a free frame, named "@" + its
    vectors, has any direction (the view at the first click, then the
    drawing's own plane) ; its third coordinate is the depth along w."""

    def __init__(self, name="+Y"):
        self.name = name
        if name.startswith("@"):
            vals = [float(x) for x in name[1:].split(",")]
            w, e1 = _unit(tuple(vals[0:3])), tuple(vals[3:6])
            k_ = _dot(e1, w)
            e1 = _unit((e1[0] - w[0] * k_, e1[1] - w[1] * k_, e1[2] - w[2] * k_))
            self.k, self.sign, self.label = None, 1, "View"
            self.iu = self.iv = None
            self.a, self.e1, self.e2 = w, e1, _cross(w, e1)
            self.free = True
        else:
            self.k, self.sign, self.label = AXES[name]
            self.iu, self.iv = _UV[self.k]
            self.a = tuple(1.0 if i == self.k else 0.0 for i in range(3))
            self.e1 = tuple(1.0 if i == self.iu else 0.0 for i in range(3))
            self.e2 = tuple(1.0 if i == self.iv else 0.0 for i in range(3))
            self.free = False

    @staticmethod
    def free_name(w, e1=None):
        """Name of the free frame looking along -w (w toward the viewer)."""
        w = _unit(tuple(w))
        if e1 is None:
            up = (0.0, 1.0, 0.0) if abs(w[1]) < 0.95 else (0.0, 0.0, -1.0)
            e1 = _cross(up, w)
        k_ = _dot(e1, w)
        e1 = _unit((e1[0] - w[0] * k_, e1[1] - w[1] * k_, e1[2] - w[2] * k_))
        return "@" + ",".join("%.9f" % x for x in tuple(w) + tuple(e1))

    def to3d(self, u, v, w):
        if not self.free:
            p = [0.0, 0.0, 0.0]
            p[self.iu], p[self.iv], p[self.k] = u, v, w
            return tuple(p)
        a, e1, e2 = self.a, self.e1, self.e2
        return tuple(e1[i] * u + e2[i] * v + a[i] * w for i in range(3))

    def to2d(self, p):
        if not self.free:
            return (p[self.iu], p[self.iv])
        return (_dot(p, self.e1), _dot(p, self.e2))

    def coord(self, p):
        """The third coordinate of to3d: p[k] on an axis, depth on a free frame."""
        return p[self.k] if not self.free else _dot(p, self.a)

    def depth(self, p):
        """Plus grand = plus près de l'observateur."""
        return self.coord(p) * self.sign

    def w(self):
        return tuple(x * self.sign for x in self.a)

    def axis_vector(self):
        """Unit vector of the third coordinate (+k for an axis frame)."""
        return self.a

    def u_vector(self):
        return self.e1

    def box2d(self, lo, hi):
        """((u, v) min, (u, v) max) of the box lo..hi seen in this frame."""
        if not self.free:
            return (lo[self.iu], lo[self.iv]), (hi[self.iu], hi[self.iv])
        pts = [self.to2d((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
        return ((min(p[0] for p in pts), min(p[1] for p in pts)),
                (max(p[0] for p in pts), max(p[1] for p in pts)))

    def coord_range(self, lo, hi):
        """(min, max) of the third coordinate over the box lo..hi."""
        if not self.free:
            return lo[self.k], hi[self.k]
        cs = [self.coord((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
        return min(cs), max(cs)

    def uv_cross_w(self):
        """Signe de (u x v) . w : orientation des faces vues de l'observateur."""
        return _dot(_cross(self.e1, self.e2), self.w())


TOP = Frame("+Y")


def side_facing(normal):
    """v0.27.0: the side (projection axis) a surface with this normal is drawn
    from: the axis closest to the normal, on the side it faces."""
    k = max(range(3), key=lambda i: abs(normal[i]))
    return ("+" if normal[k] >= 0 else "-") + "XYZ"[k]


def _straight2d(line, tol=1e-6):
    """The drawn span is a straight segment (its points on its chord)."""
    a, b = line[0], line[-1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-12:
        return False
    return all(abs((q[0] - a[0]) * dy - (q[1] - a[1]) * dx) / L <= tol * max(L, 1.0) for q in line[1:-1])


def _bow_at(bow, t):
    """The bow at t (0..1 along the span): its values joined by a smooth curve."""
    n = len(bow) - 1
    x = max(0.0, min(1.0, t)) * n
    i = min(n - 1, int(x))
    f = x - i
    p0 = bow[i - 1] if i > 0 else 2.0 * bow[0] - bow[1]
    p1, p2 = bow[i], bow[i + 1]
    p3 = bow[i + 2] if i + 2 <= n else 2.0 * bow[n] - bow[n - 1]
    return 0.5 * ((2.0 * p1) + (p2 - p0) * f + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * f * f
                  + (3.0 * p1 - p0 - 3.0 * p2 + p3) * f * f * f)


def _smooth3(values, weights, stiff):
    """values smoothed between two ends held at zero: the least squares of the
    weighted gaps to `values` plus stiff x (third differences)^2. Seven bands,
    solved without pivot (the system is symmetric positive)."""
    n = len(values)
    m = n + 2
    # bands of D3' D3 over the n inner values (the two ends are zero)
    A = [[0.0] * 7 for _ in range(n)]          # A[i][3 + d] = entry (i, i + d)
    for j in range(m - 3):
        row = ((j, -1.0), (j + 1, 3.0), (j + 2, -3.0), (j + 3, 1.0))
        for ia, ca in row:
            if not 1 <= ia <= n:
                continue
            for ib, cb in row:
                if 1 <= ib <= n:
                    A[ia - 1][3 + ib - ia] += stiff * ca * cb
    y = [0.0] * n
    floor = 1e-6 * stiff + 1e-12
    for i in range(n):
        A[i][3] += weights[i] + floor
        y[i] = weights[i] * values[i]
    for i in range(n):
        piv = A[i][3]
        for r in range(i + 1, min(n, i + 4)):
            f = A[r][3 + i - r] / piv
            if f == 0.0:
                continue
            for c in range(i, min(n, i + 4)):
                A[r][3 + c - r] -= f * A[i][3 + c - i]
            y[r] -= f * y[i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        v = y[i]
        for c in range(i + 1, min(n, i + 4)):
            v -= A[i][3 + c - i] * x[c]
        x[i] = v / A[i][3]
    return x


def _solve(A, y):
    """Small dense system A x = y (Gauss, partial pivot), or None when singular."""
    n = len(y)
    M = [list(A[i]) + [y[i]] for i in range(n)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-14:
            return None
        M[c], M[p] = M[p], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            for k in range(c, n + 1):
                M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for c in range(n - 1, -1, -1):
        x[c] = (M[c][n] - sum(M[c][k] * x[k] for k in range(c + 1, n))) / M[c][c]
    return x


class TriangleSurface:
    """Surface en Python pur (tests, rendus hors Maya) : triangles + une grille
    2D par axe de projection, construite à la demande."""

    def __init__(self, vertices, triangles, cells=64):
        self.v = [tuple(map(float, p)) for p in vertices]
        self.t = [tuple(t) for t in triangles]
        self.cells = cells
        self.lo = [min(p[i] for p in self.v) for i in range(3)]
        self.hi = [max(p[i] for p in self.v) for i in range(3)]
        self.normals = [_unit(_cross(_sub(self.v[b], self.v[a]), _sub(self.v[c], self.v[a])))
                        for a, b, c in self.t]
        self.size = max(self.hi[i] - self.lo[i] for i in range(3)) or 1e-9
        self._grids = {}

    def _grid(self, frame):
        """Grid of the triangles seen in the frame: (cells, cu, cv, ix, lo2,
        projected vertices (u, v, third coordinate)). Keyed by the frame's name
        (v0.41.0: any direction, not only the axes)."""
        g = self._grids.get(frame.name)
        if g is not None:
            return g
        proj = [frame.to2d(p) + (frame.coord(p),) for p in self.v]
        lo2 = (min(p[0] for p in proj), min(p[1] for p in proj))
        hi2 = (max(p[0] for p in proj), max(p[1] for p in proj))
        cu = max((hi2[0] - lo2[0]) / self.cells, 1e-9)
        cv = max((hi2[1] - lo2[1]) / self.cells, 1e-9)
        cells = {}

        def ix(x, i, c):
            return max(0, min(self.cells - 1, int((x - lo2[i]) / c)))
        for n, tri in enumerate(self.t):
            pts = [proj[i] for i in tri]
            i0, i1 = ix(min(p[0] for p in pts), 0, cu), ix(max(p[0] for p in pts), 0, cu)
            j0, j1 = ix(min(p[1] for p in pts), 1, cv), ix(max(p[1] for p in pts), 1, cv)
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    cells.setdefault((i, j), []).append(n)
        g = (cells, cu, cv, ix, proj)
        self._grids[frame.name] = g
        return g

    def lift(self, frame, u, v):
        """Premier point du scan vu depuis l'observateur, à la verticale de (u, v)
        dans l'axe du repère : (point 3D, normale tournée vers l'observateur)."""
        cells, cu, cv, ix, proj = self._grid(frame)
        best = None
        wv = frame.w()
        for n in cells.get((ix(u, 0, cu), ix(v, 1, cv)), ()):
            a, b, c = (proj[i] for i in self.t[n])
            d = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(d) < 1e-15:
                continue
            l1 = ((b[1] - c[1]) * (u - c[0]) + (c[0] - b[0]) * (v - c[1])) / d
            l2 = ((c[1] - a[1]) * (u - c[0]) + (a[0] - c[0]) * (v - c[1])) / d
            l3 = 1.0 - l1 - l2
            if min(l1, l2, l3) < -1e-9:
                continue
            w = l1 * a[2] + l2 * b[2] + l3 * c[2]
            if best is None or w * frame.sign > best[0]:
                nrm = self.normals[n]
                if _dot(nrm, wv) < 0:
                    nrm = (-nrm[0], -nrm[1], -nrm[2])
                best = (w * frame.sign, frame.to3d(u, v, w), nrm)
        return None if best is None else (best[1], best[2])

    # ---- faces (one-click fits: Circle, Arc, Bevel on the scan)
    def pick_face(self, origin, direction):
        hit = self._ray_hit(origin, direction)
        return None if hit is None else hit[1]

    def face_normal(self, f):
        return self.normals[f]

    def face_points(self, f):
        return [self.v[i] for i in self.t[f]]

    def face_neighbours(self, f):
        if not hasattr(self, "_adj"):
            edges = {}
            for n, (a, b, c) in enumerate(self.t):
                for e in ((a, b), (b, c), (c, a)):
                    edges.setdefault((min(e), max(e)), []).append(n)
            adj = [[] for _ in self.t]
            for tris in edges.values():
                for x in tris:
                    adj[x].extend(y for y in tris if y != x)
            self._adj = adj
        return self._adj[f]

    def ray(self, origin, direction):
        hit = self._ray_hit(origin, direction)
        return None if hit is None else hit[0]

    def ray_hit(self, origin, direction):
        """(point, normal of the face) of the first hit, or None (Classic tool)."""
        hit = self._ray_hit(origin, direction)
        return None if hit is None else (hit[0], self.normals[hit[1]])

    def _ray_hit(self, origin, direction):
        """Premier triangle touché (Möller-Trumbore, sans accélération : tests)."""
        best = None
        best_n = None
        for n, (a, b, c) in enumerate(self.t):
            pa, pb, pc = self.v[a], self.v[b], self.v[c]
            e1, e2 = _sub(pb, pa), _sub(pc, pa)
            h = _cross(direction, e2)
            det = _dot(e1, h)
            if abs(det) < 1e-15:
                continue
            s = _sub(origin, pa)
            u = _dot(s, h) / det
            if u < -1e-9 or u > 1 + 1e-9:
                continue
            q = _cross(s, e1)
            v = _dot(direction, q) / det
            if v < -1e-9 or u + v > 1 + 1e-9:
                continue
            t = _dot(e2, q) / det
            if t > 1e-9 and (best is None or t < best):
                best = t
                best_n = n
        if best is None:
            return None
        return tuple(origin[i] + direction[i] * best for i in range(3)), best_n


class _Voxels:
    """Grille 3D des triangles (rayons courts autour d'un point)."""

    def __init__(self, surf, cells=48):
        self.s = surf
        self.c = max(surf.size / cells, 1e-9)
        self.cells = {}
        for n, tri in enumerate(surf.t):
            pts = [surf.v[i] for i in tri]
            lo = [int(math.floor(min(p[i] for p in pts) / self.c)) for i in range(3)]
            hi = [int(math.floor(max(p[i] for p in pts) / self.c)) for i in range(3)]
            for i in range(lo[0], hi[0] + 1):
                for j in range(lo[1], hi[1] + 1):
                    for k in range(lo[2], hi[2] + 1):
                        self.cells.setdefault((i, j, k), []).append(n)

    def near(self, a, b):
        lo = [int(math.floor(min(a[i], b[i]) / self.c)) for i in range(3)]
        hi = [int(math.floor(max(a[i], b[i]) / self.c)) for i in range(3)]
        out = set()
        for i in range(lo[0], hi[0] + 1):
            for j in range(lo[1], hi[1] + 1):
                for k in range(lo[2], hi[2] + 1):
                    out.update(self.cells.get((i, j, k), ()))
        return out


def _tri_hit(pa, pb, pc, origin, direction):
    e1, e2 = _sub(pb, pa), _sub(pc, pa)
    h = _cross(direction, e2)
    det = _dot(e1, h)
    if abs(det) < 1e-15:
        return None
    s = _sub(origin, pa)
    u = _dot(s, h) / det
    if u < -1e-9 or u > 1 + 1e-9:
        return None
    q = _cross(s, e1)
    v = _dot(direction, q) / det
    if v < -1e-9 or u + v > 1 + 1e-9:
        return None
    t = _dot(e2, q) / det
    return t if t > 1e-9 else None


def ray_near(surf, origin, direction, reach):
    """Premier point du scan sur le segment origin -> origin + direction * reach
    (direction unitaire) : (point, normale tournée vers l'origine) ou None.

    Accepte une TriangleSurface (grille 3D construite une fois) ou toute
    surface qui fournit sa propre méthode ray_near (Maya)."""
    own = getattr(surf, "ray_near", None)
    if own is not None:
        return own(origin, direction, reach)
    vox = getattr(surf, "_voxels", None)
    if vox is None:
        vox = surf._voxels = _Voxels(surf)
    end = tuple(origin[i] + direction[i] * reach for i in range(3))
    best = None
    for n in vox.near(origin, end):
        a, b, c = surf.t[n]
        t = _tri_hit(surf.v[a], surf.v[b], surf.v[c], origin, direction)
        if t is not None and t <= reach and (best is None or t < best[0]):
            best = (t, n)
    if best is None:
        return None
    t, n = best
    nrm = surf.normals[n]
    if _dot(nrm, direction) > 0:
        nrm = (-nrm[0], -nrm[1], -nrm[2])
    return tuple(origin[i] + direction[i] * t for i in range(3)), nrm


class PlaneSurface:
    """Plan de dessin (hard surface) : on dessine sur un plan net, ajusté sur le
    scan, au lieu de suivre ses bosses. Même interface qu'un scan (lift, ray)."""

    def __init__(self, point, normal, size=10.0):
        self.point = tuple(map(float, point))
        self.n = _unit(tuple(map(float, normal)))
        self.d = _dot(self.n, self.point)
        self.size = float(size)

    def exists(self):
        return True

    def lift(self, frame, u, v):
        w = frame.w()
        den = _dot(self.n, w)
        if abs(den) < 0.15:  # plan presque parallèle à l'axe de projection
            return None
        p0 = frame.to3d(u, v, 0.0)
        t = (self.d - _dot(self.n, p0)) / den
        p = (p0[0] + w[0] * t, p0[1] + w[1] * t, p0[2] + w[2] * t)
        clip = getattr(self, "clip", None)
        if clip is not None and any(p[i] < clip[0][i] or p[i] > clip[1][i] for i in range(3)):
            # v0.30.0 (Romain, 15 h 09: « Des points volent dans le vide »): a plane
            # tilted from the axis sends far clicks far off in depth; past the scan's
            # box (with a margin) the point is off the plane, like off the scan.
            return None
        nrm = self.n if den > 0 else (-self.n[0], -self.n[1], -self.n[2])
        return p, nrm

    def ray(self, origin, direction):
        den = _dot(self.n, direction)
        if abs(den) < 1e-12:
            return None
        t = (self.d - _dot(self.n, origin)) / den
        if t <= 0:
            return None
        return tuple(origin[i] + direction[i] * t for i in range(3))

    def grid(self, half=None, lines=10):
        """Segments 3D d'une grille sur le plan, centrée sur son point (affichage)."""
        half = half or self.size * 0.35
        a = (1.0, 0.0, 0.0) if abs(self.n[0]) < 0.9 else (0.0, 0.0, 1.0)
        e1 = _unit(_cross(self.n, a))
        e2 = _cross(self.n, e1)
        out = []
        for k in range(-lines, lines + 1):
            t = half * k / float(lines)
            for ea, eb in ((e1, e2), (e2, e1)):
                p = tuple(self.point[i] + ea[i] * t for i in range(3))
                out.append((tuple(p[i] - eb[i] * half for i in range(3)),
                            tuple(p[i] + eb[i] * half for i in range(3))))
        return out

    def quad(self, half=None, along=None, lift=0.0):
        """Quatre coins 3D d'un rectangle du plan, centré sur son point (affichage
        du plan net dans la vue). along : direction 3D à suivre pour un côté (un
        axe de la vue de dessin), projetée sur le plan. lift : décalage le long
        de la normale (le dessin est posé à cette distance du plan)."""
        half = half or self.size * 0.35
        a = along if along is not None else ((1.0, 0.0, 0.0) if abs(self.n[0]) < 0.9 else (0.0, 0.0, 1.0))
        k = _dot(a, self.n)
        e1 = (a[0] - self.n[0] * k, a[1] - self.n[1] * k, a[2] - self.n[2] * k)
        if _dot(e1, e1) < 1e-12:
            a = (1.0, 0.0, 0.0) if abs(self.n[0]) < 0.9 else (0.0, 0.0, 1.0)
            e1 = _cross(self.n, a)
        e1 = _unit(e1)
        e2 = _cross(self.n, e1)
        c = tuple(self.point[i] + self.n[i] * lift for i in range(3))
        return [tuple(c[i] + e1[i] * half * sx + e2[i] * half * sy for i in range(3))
                for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

    def quad_cover(self, points, along=None, lift=0.0, margin=0.08):
        """v0.30.0 (Romain, 15 h 09: « Le display du plane doit être plus grand et
        remplir à l'échelle de l'objet scan »): the plane's rectangle that covers
        the footprint of points (the scan's vertices) seen along the normal, with
        a margin, sides along `along` like quad()."""
        if not points:
            return self.quad(along=along, lift=lift)
        a = along if along is not None else ((1.0, 0.0, 0.0) if abs(self.n[0]) < 0.9 else (0.0, 0.0, 1.0))
        k = _dot(a, self.n)
        e1 = (a[0] - self.n[0] * k, a[1] - self.n[1] * k, a[2] - self.n[2] * k)
        if _dot(e1, e1) < 1e-12:
            a = (1.0, 0.0, 0.0) if abs(self.n[0]) < 0.9 else (0.0, 0.0, 1.0)
            e1 = _cross(self.n, a)
        e1 = _unit(e1)
        e2 = _cross(self.n, e1)
        us = [_dot(_sub(p, self.point), e1) for p in points]
        vs = [_dot(_sub(p, self.point), e2) for p in points]
        u0, u1, v0, v1 = min(us), max(us), min(vs), max(vs)
        m = margin * max(u1 - u0, v1 - v0, 1e-6)
        u0, u1, v0, v1 = u0 - m, u1 + m, v0 - m, v1 + m
        c = tuple(self.point[i] + self.n[i] * lift for i in range(3))
        return [tuple(c[i] + e1[i] * u + e2[i] * v for i in range(3))
                for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]

    def to_dict(self):
        return {"point": list(self.point), "normal": list(self.n), "size": self.size}

    @classmethod
    def from_dict(cls, d):
        return cls(d["point"], d["normal"], d.get("size", 10.0))

    def same(self, other, eps=1e-6):
        return other is not None and _dot(self.n, other.n) > 1 - eps and abs(self.d - other.d) < eps * max(1.0, self.size)


def _smallest_axis(points):
    """Normale du plan moyen : plus petit axe de la covariance."""
    n = float(len(points))
    c = tuple(sum(p[i] for p in points) / n for i in range(3))
    cov = [[0.0] * 3 for _ in range(3)]
    for p in points:
        d = _sub(p, c)
        for i in range(3):
            for j in range(3):
                cov[i][j] += d[i] * d[j]

    def power(m, v):
        for _ in range(60):
            w = tuple(sum(m[i][j] * v[j] for j in range(3)) for i in range(3))
            l = math.sqrt(_dot(w, w))
            if l < 1e-30:
                return v, 0.0
            v = (w[0] / l, w[1] / l, w[2] / l)
        return v, l
    _, lmax = power(cov, _unit((1.0, 0.7, 0.3)))
    shifted = [[(lmax if i == j else 0.0) - cov[i][j] for j in range(3)] for i in range(3)]
    v, _ = power(shifted, _unit((0.3, 1.0, 0.5)))
    return c, v


def fit_plane(surface, frame, center, radius, samples=11):
    """Plan moyen du scan autour de center (u, v), dans l'axe de projection.

    Des rayons sont lancés sur une grille dans le disque ; le plan est ajusté
    puis réajusté sans les points trop éloignés (bord, bosse, autre face).
    Retourne (PlaneSurface, info) ou (None, info)."""
    pts = []
    for i in range(samples):
        for j in range(samples):
            du = (2.0 * i / (samples - 1) - 1.0) * radius
            dv = (2.0 * j / (samples - 1) - 1.0) * radius
            if du * du + dv * dv > radius * radius:
                continue
            hit = surface.lift(frame, center[0] + du, center[1] + dv)
            if hit is not None:
                pts.append(hit[0])
    info = {"samples": len(pts), "kept": 0, "rms": None}
    if len(pts) < 6:
        return None, info
    kept = pts
    c, n = _smallest_axis(kept)
    for _ in range(3):
        res = sorted(abs(_dot(n, _sub(p, c))) for p in pts)
        lim = max(2.5 * res[len(res) // 2], 1e-6 * getattr(surface, "size", 1.0))
        kept = [p for p in pts if abs(_dot(n, _sub(p, c))) <= lim]
        if len(kept) < 6:
            kept = pts
            break
        c, n = _smallest_axis(kept)
    w = frame.w()
    if _dot(n, w) < 0:
        n = (-n[0], -n[1], -n[2])
    # Point du plan sous le centre du clic (là où la grille s'affiche).
    plane = PlaneSurface(c, n, getattr(surface, "size", 10.0))
    under = plane.lift(frame, center[0], center[1])
    if under is not None:
        plane = PlaneSurface(under[0], n, plane.size)
    info.update(kept=len(kept),
                rms=math.sqrt(sum(_dot(n, _sub(p, c)) ** 2 for p in kept) / len(kept)),
                tilt=math.degrees(math.acos(max(-1.0, min(1.0, abs(_dot(n, w)))))))
    return plane, info


def _turn(w, n):
    """Smallest rotation taking the unit vector w onto the unit vector n
    (Rodrigues), as a function of a 3D vector."""
    c = max(-1.0, min(1.0, _dot(w, n)))
    k = _cross(w, n)
    s = math.sqrt(_dot(k, k))
    if s < 1e-12:
        if c > 0:
            return lambda d: tuple(d)
        a = (1.0, 0.0, 0.0) if abs(w[0]) < 0.9 else (0.0, 0.0, 1.0)
        k, s, c = _unit(_cross(w, a)), 0.0, -1.0
    else:
        k = (k[0] / s, k[1] / s, k[2] / s)

    def turn(d):
        kd = _cross(k, d)
        e = _dot(k, d) * (1.0 - c)
        return tuple(d[i] * c + kd[i] * s + k[i] * e for i in range(3))
    return turn


class Primitive:
    """A circle or a rectangle on the scan kept as it was drawn (v0.19, Romain:
    "conserver leur forme primitive et juste s'aligner sur le scan en restant
    bien droit"): its plane is the scan's mean plane around it, through the
    scan under its centre, snapped to the projection axis under `snap` degrees;
    the 2D shape is turned onto that plane around its centre, so a circle stays
    a circle and a rectangle a rectangle, flat, instead of following each bump."""

    SNAP_DEG = 8.0

    def __init__(self, point, normal, frame, center, offset=0.0):
        self.point = tuple(map(float, point))
        self.n = _unit(tuple(map(float, normal)))
        self.frame = frame
        self.center = (float(center[0]), float(center[1]))
        self.offset = float(offset)
        self._turn = _turn(frame.w(), self.n)

    def map(self, points):
        """2D points of the shape -> 3D points on its plane, offset along its normal."""
        fr, c = self.frame, self.center
        base = tuple(self.point[i] + self.n[i] * self.offset for i in range(3))
        out = []
        for p in points:
            r = self._turn(fr.to3d(p[0] - c[0], p[1] - c[1], 0.0))
            out.append((base[0] + r[0], base[1] + r[1], base[2] + r[2]))
        return out

    @classmethod
    def from_fit(cls, d, frame, center, offset=0.0):
        """From a scan fit's plane {"point", "normal"} (Circle fitted on a round
        face): through the fit's centre, normal turned toward the viewer."""
        n = _unit(tuple(map(float, d["normal"])))
        if _dot(n, frame.w()) < 0:
            n = (-n[0], -n[1], -n[2])
        if abs(_dot(n, frame.w())) < 0.2:
            return None          # seen edge-on: draped as before
        return cls(d["point"], n, frame, center, offset)

    @classmethod
    def from_dict(cls, d, frame):
        return cls(d["point"], d["normal"], frame, d["center"], d.get("offset", 0.0))

    def tilt(self):
        return math.degrees(math.acos(max(-1.0, min(1.0, _dot(self.n, self.frame.w())))))

    def to_dict(self):
        return {"point": list(self.point), "normal": list(self.n), "center": list(self.center),
                "offset": self.offset}


def primitive_on(lifter, center, extent, points=(), snap_deg=Primitive.SNAP_DEG, samples=11):
    """Primitive for a circle / rectangle drawn on the scan (not on a flat
    plane, not on the ground), or None (then it is draped as before).

    center, extent: the shape's centre (u, v) and the radius of the disc the
    scan is read in. points: the shape's own 2D points; the plane is raised so
    that most of the scan under them stays below it (a mean plane alone sinks
    into a rounded face)."""
    if lifter.surface is None or lifter.plane is not None or lifter.scan is None:
        return None
    plane, info = fit_plane(lifter.scan, lifter.frame, center, max(float(extent), 1e-6), samples)
    if plane is None:
        return None
    w = lifter.frame.w()
    n = plane.n
    if math.degrees(math.acos(max(-1.0, min(1.0, abs(_dot(n, w)))))) < snap_deg:
        n = w
        plane = PlaneSurface(plane.point, n, plane.size)
    # Move the plane so that the outline sits on the scan, not in it nor
    # floating over it: the scan is read all along the outline (not only at
    # its points: a rectangle has four, and the middle of its sides went into
    # a rounded face, v0.19.1 captures), and the plane goes to the 95th
    # percentile of those heights (a speck of noise does not lift the shape).
    ups = []
    for p in _along(list(points), samples=96) or [center]:
        hit = lifter.scan.lift(lifter.frame, p[0], p[1])
        if hit is not None:
            ups.append(_dot(n, _sub(hit[0], plane.point)))
    point = plane.point
    if ups:
        ups.sort()
        up = ups[min(len(ups) - 1, int(0.95 * len(ups)))]
        point = tuple(point[i] + n[i] * up for i in range(3))
    return Primitive(point, n, lifter.frame, center, lifter.offset)


def _along(points, samples=96, closed=True):
    """About `samples` points spread evenly along the polyline (closed)."""
    if len(points) < 2:
        return list(points)
    loop = points + [points[0]] if closed else points
    lens = [math.hypot(loop[k + 1][0] - loop[k][0], loop[k + 1][1] - loop[k][1]) for k in range(len(loop) - 1)]
    total = sum(lens)
    if total <= 0:
        return list(points)
    out = []
    for k, L in enumerate(lens):
        n = max(1, int(round(samples * L / total)))
        a, b = loop[k], loop[k + 1]
        for i in range(n):
            t = i / float(n)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def primitive_extent(kind, points2d, data=None):
    """(centre, radius of the disc to read the scan in) of a circle or a
    rectangle, from its data or its points."""
    data = data or {}
    if kind == "circle" and "center" in data and "radius" in data:
        return tuple(data["center"]), float(data["radius"])
    pts = [tuple(p) for p in (data.get("corners") or points2d)]
    if not pts:
        return None
    lo = (min(p[0] for p in pts), min(p[1] for p in pts))
    hi = (max(p[0] for p in pts), max(p[1] for p in pts))
    c = ((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0)
    return c, 0.5 * math.hypot(hi[0] - lo[0], hi[1] - lo[1])


PRIMITIVE_KINDS = ("circle", "rect")


def _seg_dist2(p, a, b):
    ab = (b[0] - a[0], b[1] - a[1])
    l2 = ab[0] * ab[0] + ab[1] * ab[1]
    t = 0.0 if l2 < 1e-24 else max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / l2))
    return math.hypot(p[0] - a[0] - ab[0] * t, p[1] - a[1] - ab[1] * t)


def _in_loop(p, loop):
    inside = False
    j = len(loop) - 1
    for i in range(len(loop)):
        a, b = loop[i], loop[j]
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if p[0] < x:
                inside = not inside
        j = i
    return inside


def _loop_area(loop):
    return abs(sum(loop[k - 1][0] * loop[k][1] - loop[k][0] * loop[k - 1][1]
                   for k in range(len(loop)))) / 2.0


def primitive_vertices(components, vertices, frame, lift=None):
    """{index: 3D point} for the fill vertices that belong to a flat circle /
    rectangle (its data keeps its plane).

    On its outline: on that plane, exactly where the drawing is. Inside it
    (and on no other drawing): turned like the outline, so the rows follow it
    in the view, then put back on the scan by lift(list of (u, v)) -> list of
    3D points (the patch still lies on the scan; on a flat face it is flat).
    Without lift, inner vertices stay on the plane too.

    A vertex on the outline of a drawing that follows the scan is left to the
    scan (it must meet that drawing); inside nested primitives, the smallest
    one wins."""
    prims, others = [], []
    for comp in components:
        loop = [tuple(p[:2]) for p in comp.get("points") or ()]
        if len(loop) < 2:
            continue
        data = comp.get("data") or {}
        d = (data.get("surface") or {}).get("primitive")
        prim = None
        if d and comp.get("closed") and len(loop) >= 3:
            try:
                prim = Primitive.from_dict(d, frame)
            except (KeyError, TypeError, ValueError):
                prim = None
        size = max(max(p[0] for p in loop) - min(p[0] for p in loop),
                   max(p[1] for p in loop) - min(p[1] for p in loop), 1e-9)
        tol = 1e-5 * size
        if prim is None:
            others.append((loop, bool(comp.get("closed")), tol))
            continue
        circle = None
        if comp.get("type") == "circle" and "center" in data and "radius" in data:
            circle = (tuple(data["center"]), float(data["radius"]))
        prims.append((_loop_area(loop), prim, loop, circle, tol))
    if not prims:
        return {}
    prims.sort(key=lambda e: e[0])

    def on_line(v, loop, closed, tol):
        ks = range(len(loop)) if closed else range(1, len(loop))
        return any(_seg_dist2(v, loop[k - 1], loop[k]) <= tol for k in ks)

    out, inner = {}, []
    for i, v in enumerate(vertices):
        v = (v[0], v[1])
        for _area, prim, loop, circle, tol in prims:
            if circle is not None:
                on = abs(math.hypot(v[0] - circle[0][0], v[1] - circle[0][1]) - circle[1]) <= tol
            else:
                on = on_line(v, loop, True, tol)
            if on:
                out[i] = prim.map([v])[0]
                break
            if _in_loop(v, loop):
                if not any(on_line(v, lp, cl, t) for lp, cl, t in others):
                    out[i] = prim.map([v])[0]
                    inner.append(i)
                break
    if inner and lift is not None:
        lifted = lift([frame.to2d(out[i]) for i in inner])
        for i, q in zip(inner, lifted):
            if q is not None:
                out[i] = tuple(q)
    return out


def heightfield(fn, x0, x1, z0, z1, nx, nz):
    """Grille triangulée y = fn(x, z) : un « scan » de test."""
    verts = []
    for j in range(nz + 1):
        for i in range(nx + 1):
            x = x0 + (x1 - x0) * i / nx
            z = z0 + (z1 - z0) * j / nz
            verts.append((x, fn(x, z), z))
    tris = []
    for j in range(nz):
        for i in range(nx):
            a = j * (nx + 1) + i
            b, c, d = a + 1, a + nx + 2, a + nx + 1
            tris += [(a, d, c), (a, c, b)]
    return TriangleSurface(verts, tris)


def scan_clip(scan, margin=0.3):
    """The scan's box grown by margin x its size: where a flat plane over it is
    kept (None without a scan: a plane in the air has no end)."""
    lo, hi = getattr(scan, "lo", None), getattr(scan, "hi", None)
    if scan is None or lo is None or hi is None:
        return None
    m = margin * (getattr(scan, "size", None) or max(hi[i] - lo[i] for i in range(3)) or 1.0)
    return (tuple(lo[i] - m for i in range(3)), tuple(hi[i] + m for i in range(3)))


class UV(tuple):
    """v0.38.0: (u, v) of the drawing frame that remembers where it was taken on
    the scan (its anchor: 3D point and normal), front or back, whatever lies in
    front of it along the axis. Behaves as the plain tuple everywhere else."""

    def __new__(cls, uv, p3=None, n=None):
        self = tuple.__new__(cls, (float(uv[0]), float(uv[1])))
        self.p3, self.n = p3, n
        return self

    def __getnewargs__(self):
        return (tuple(self), self.p3, self.n)


def _akey(p):
    return (round(float(p[0]), 5), round(float(p[1]), 5))


class Lifter:
    """(u, v) du dessin -> point 3D posé sur le mesh source, décalé de `offset`.

    Le décalage suit la normale du mesh (côté observateur), pour que lignes et
    quads flottent un peu au-dessus du scan sans s'y enfoncer, même en pente.
    Sans mesh source : (x, 0, z), le sol d'origine.
    """

    def __init__(self, surface=None, offset=0.0, name="", frame=None):
        self.surface = surface   # ce sur quoi on dessine : le scan, ou le plan de dessin
        self.scan = surface      # le mesh source lui-même
        self.plane = None        # plan de dessin (PlaneSurface) ou None
        self.offset = offset
        self.name = name
        self.frame = frame or Frame("+Y")
        self._cache = {}
        self._drapes = {}   # aperçu : lignes déjà relevées
        self._prims = {}    # circles / rectangles kept flat (scene.primitive)
        self._anchors = {}  # v0.38.0: (u, v) -> (3D point on the scan, normal) where it was taken
        self._near = {}     # cell -> keys of _anchors (near_anchor)
        self._floats = {}   # v0.39.4: (u, v) -> depth of a handle (not on the scan)
        # v0.38.0: (eye, view direction, ortho) of the view the cursor is in:
        # lines are pressed on the scan along the line of sight (pose3d.lay)
        self.view = None
        # v0.40.3: heights of the drawing in progress above its plane, without
        # a scan (core.hauteurs.Rise, or None); rise_key changes with it
        self.follow_scan = False   # v0.41.3 WZX Retopo: the line laid where the Fill puts its border
        self.rise = None
        self.rise_key = 0

    def set_rise(self, rise, key=None):
        """v0.40.3: the Rise of the drawing in progress (None: flat)."""
        if rise is None and self.rise is None:
            return
        self.rise = rise
        self.rise_key += 1

    def _rising(self):
        """A Rise to add (no scan, not already inside a raised call)."""
        return self.rise is not None and not getattr(self, "_in_rise", False)

    def raised(self, q, p=None):
        """3D point q raised by the Rise at (u, v) p (its own (u, v) when None),
        along the plane's normal. Unchanged on a scan or without a Rise."""
        r = self.rise
        if r is None or q is None:
            return q
        if self.scan is not None:
            # v0.40.6 (Romain, 7 déc 10 h 58): on the scan, a force point's own
            # offset, along the scan's normal where it was taken
            a = self.anchor(p) if p is not None else None
            if a is None:
                return q
            try:
                h = float(r(p))
            except Exception:  # noqa: BLE001
                return q
            n = a[1]
            return (q[0] + n[0] * h, q[1] + n[1] * h, q[2] + n[2] * h) if h else q
        if p is None:
            p = self.frame.to2d(q)
        try:
            h = float(r(p))
        except Exception:  # noqa: BLE001 - a wrong height never stops the drawing
            return q
        if not h:
            return q
        w = self.frame.w()
        return (q[0] + w[0] * h, q[1] + w[1] * h, q[2] + w[2] * h)

    # ---- v0.38.0: anchors (the place a point was taken on the scan)
    def remember(self, p, p3, n):
        if len(self._anchors) > 200000:
            self._anchors.clear()
            self._floats.clear()
            self._near.clear()
        k = _akey(p)
        if k not in self._anchors:
            c = self._near_cell(p)
            self._near.setdefault(c, []).append(k)
        self._anchors[k] = (tuple(p3), tuple(n))

    def _near_cell(self, p):
        h = max(self.drape_step() * 2.0, 1e-6)
        return (int(math.floor(p[0] / h)), int(math.floor(p[1] / h)))

    def near_anchor(self, p, rings=1):
        """The anchor remembered nearest to p within `rings` cells of two drape
        steps (the cursor went there): its depth guides a point that has none.
        v0.38.1 (PC test of 0.38.0: grid snap moved points 0.15-6.6 cm off the
        click and lost the new laying): the search widens ring by ring."""
        if self.scan is None or self.plane is not None or not self._anchors:
            return None
        cx, cy = self._near_cell(p)
        best = None
        for r in range(0, rings + 1):
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    for k in self._near.get((cx + dx, cy + dy), ()):
                        d = (k[0] - p[0]) ** 2 + (k[1] - p[1]) ** 2
                        if best is None or d < best[0]:
                            best = (d, k)
            if best is not None and r >= 1:
                break
        return None if best is None else self._anchors.get(best[1])

    def _hint_rings(self):
        """Rings of near_anchor for points without an anchor: ~5 % of the scan."""
        size = getattr(self.scan, "size", None) or 0.0
        h = max(self.drape_step() * 2.0, 1e-6)
        return max(1, min(12, int(math.ceil(0.05 * size / h)))) if size else 2

    def anchor(self, p):
        """(3D point, normal) where p was taken on the scan, or None."""
        if self.scan is None or self.plane is not None:
            return None
        p3 = getattr(p, "p3", None)
        if p3 is not None:
            if _akey(p) not in self._anchors:
                self.remember(p, p3, p.n)    # v0.38.4: kept for the save (plain lists there)
            return (p3, p.n)
        return self._anchors.get(_akey(p))

    # ---- v0.39.4: handles off the scan
    def unanchor(self, p):
        """v0.41.16: p is no longer a place on the scan (a Pen handle whose spot
        had been read under the mouse while it was pulled)."""
        k = _akey(p)
        if self._anchors.pop(k, None) is not None:
            lst = self._near.get(self._near_cell(p))
            if lst and k in lst:
                lst.remove(k)

    def unfloat(self, p):
        """v0.41.16: p is no longer a handle in the air."""
        self._floats.pop(_akey(p), None)

    def float_at(self, p, depth):
        """A handle at (u, v) = p is drawn at `depth` along the axis (its point's
        own), not dropped onto the scan (Romain, 7 déc 6 h 39: « les poignées ne
        doivent pas se snap au scan »)."""
        if len(self._floats) > 4000:
            self._floats.clear()
        self._floats[_akey(p)] = float(depth)

    def floating(self, p):
        w = self._floats.get(_akey(p)) if self._floats else None
        return None if w is None else self.frame.to3d(p[0], p[1], w)

    def plane_uv(self, ray, depth):
        """(u, v) where the mouse ray meets the plane of the axis at `depth` (a
        handle dragged stays under the mouse), or None."""
        if ray is None:
            return None
        (o, d), a = ray, self.frame.axis_vector()
        dk = _dot(d, a)
        if abs(dk) < 1e-9:
            return None
        t = (depth - _dot(o, a)) / dk
        q = (o[0] + d[0] * t, o[1] + d[1] * t, o[2] + d[2] * t)
        return self.frame.to2d(q)

    def off_anchor(self, p3, n):
        """v0.38.6: the place on the scan where a point was taken, offset like
        the laid line (pose3d.lay): along the line of sight, so its handle is
        drawn where it was clicked (the PC test of 0.38.4 found the first point
        of a Draw Curve 15 px off its click: offset along the normal, and the
        click to close the curve on it missed). Without a view, along the normal."""
        d = self.lift_offset
        if self.view is not None and d:
            from . import pose3d
            eye, look, ortho = self.view
            sv = pose3d._unit(pose3d._mul(look, -1.0)) if ortho else pose3d._unit(pose3d._sub(eye, p3))
            if sv is not None:
                return pose3d._add(p3, pose3d.offset_vector(sv, tuple(n), d))   # v0.41.0: far side too
        return (p3[0] + n[0] * d, p3[1] + n[1] * d, p3[2] + n[2] * d)

    def remember_data(self, data):
        """Anchors of a saved drawing (surface.anchors3d), for its edit and its
        snaps."""
        surf = (data or {}).get("surface") or {}
        if surf.get("axis") != self.frame.name or self.plane is not None:
            return
        pts, an = data.get("points") or [], surf.get("anchors3d") or []
        for q, a in zip(pts, an):
            if a and len(a) >= 6:
                self.remember(q, a[:3], a[3:6])

    def anchored(self, data, pts):
        """v0.41.10 (essai PC 0.41.9 : un trait commencé sur le point d'une forme
        dessinée dans un autre repère partait du mauvais endroit, « crochet ») :
        the points of a saved drawing seen in the current frame, each given the
        place it has on the scan (a UV with its anchor), so that a point snapped
        on it keeps that place. Its own anchors when it has some there (force
        points), else its line point brought back down by the offset along the
        normal of its nearest anchor."""
        surf = (data or {}).get("surface") or {}
        p3 = [tuple(q) for q in surf.get("points3d") or ()]
        if self.scan is None or self.plane is not None or not p3 or not pts:
            return list(pts)
        an = list(surf.get("anchors3d") or ())
        an += [None] * (len(p3) - len(an))
        known = [(i, tuple(a[:3]), tuple(a[3:6])) for i, a in enumerate(an) if a and len(a) >= 6]
        off = float(surf.get("offset", self.offset) or 0.0)
        flat = [self.to2d(q) for q in p3]
        same = len(pts) == len(p3)          # one point each, in order
        out = []
        for idx, q in enumerate(pts):
            if getattr(q, "p3", None) is not None:
                out.append(q)
                continue
            if same:
                i = idx
            else:
                i = min(range(len(flat)), key=lambda k: (flat[k][0] - q[0]) ** 2 + (flat[k][1] - q[1]) ** 2)
                if (flat[i][0] - q[0]) ** 2 + (flat[i][1] - q[1]) ** 2 > 1e-8:
                    out.append(q)
                    continue
            a = an[i]
            if a and len(a) >= 6:
                out.append(UV(q, tuple(a[:3]), tuple(a[3:6])))
                continue
            if not known:
                out.append(q)
                continue
            _k, _a3, n = min(known, key=lambda t: sum((t[1][j] - p3[i][j]) ** 2 for j in range(3)))
            out.append(UV(q, tuple(p3[i][j] - n[j] * off for j in range(3)), n))
        return out

    @property
    def active(self):
        return self.surface is not None

    @property
    def air(self):
        """v0.23.0: drawing plane in the air (Top / Front / Side), no scan."""
        return self.scan is None and self.plane is not None

    @property
    def lift_offset(self):
        """Offset above the support: the scan's; none on a plane in the air."""
        return self.offset if self.scan is not None else 0.0

    def set_surface(self, surface, name=""):
        """Mesh source (scan). Le retirer retire aussi le plan de dessin."""
        self.scan, self.name = surface, name
        if surface is None:
            self.plane = None
        elif self.plane is not None:
            self.plane.clip = scan_clip(surface)
        self.surface = self.plane or surface
        self._cache.clear()
        self._drapes.clear()
        self._prims.clear()
        self._anchors.clear()
        self._floats.clear()
        self._near.clear()

    def set_plane(self, plane):
        """Plan de dessin : le dessin se pose sur ce plan, plus sur le scan."""
        if plane is not None:
            plane.clip = scan_clip(self.scan)
        self.plane = plane
        self.surface = plane or self.scan
        self._cache.clear()
        self._drapes.clear()
        self._prims.clear()
        self._anchors.clear()
        self._floats.clear()
        self._near.clear()

    def forget(self):
        """Lifted points kept so far: dropped (the scan moved)."""
        self._cache.clear()
        self._drapes.clear()
        self._prims.clear()
        self._anchors.clear()
        self._floats.clear()
        self._near.clear()

    def set_offset(self, offset):
        self.offset = max(0.0, float(offset))
        self._cache.clear()
        self._drapes.clear()
        self._prims.clear()

    def set_frame(self, name):
        self.frame = Frame(name)
        self._cache.clear()
        self._drapes.clear()
        self._prims.clear()
        self._anchors.clear()
        self._floats.clear()
        self._near.clear()

    def sample(self, p):
        """(point du scan, normale) sous p, ou None hors du mesh."""
        if self.surface is None:
            return ((p[0], 0.0, p[1]), (0.0, 1.0, 0.0))
        key = (round(p[0], 6), round(p[1], 6))
        hit = self._cache.get(key, False)
        if hit is False:
            if len(self._cache) > 50000:
                self._cache.clear()
            if self._outside(p):
                hit = None      # beside the scan's box seen from the axis: no ray can touch it
            else:
                hit = self.surface.lift(self.frame, p[0], p[1])
            self._cache[key] = hit
        return hit

    def _outside(self, p):
        """(u, v) outside the box of the source mesh seen along the axis.
        v0.18.4 bench: a freehand curve gone far off the scan cost 400 000 rays
        (sample_near searches 48 points around each miss), 4.8 s for one image."""
        s = self.surface
        lo, hi = getattr(s, "lo", None), getattr(s, "hi", None)
        if lo is None or hi is None:
            return False
        fr = self.frame
        eps = 1e-9 * (getattr(s, "size", 1.0) or 1.0)
        lo2, hi2 = fr.box2d(lo, hi)
        return (p[0] < lo2[0] - eps or p[0] > hi2[0] + eps
                or p[1] < lo2[1] - eps or p[1] > hi2[1] + eps)

    def to3d(self, p, fallback=None):
        """Point 3D décalé. Hors du mesh : profondeur `fallback` (ou 0), sans décalage."""
        if not self._rising():
            return self._to3d(p, fallback)
        self._in_rise = True
        try:
            q = self._to3d(p, fallback)
        finally:
            self._in_rise = False
        return self.raised(q, p)

    def _to3d(self, p, fallback=None):
        if self.surface is None:
            return (p[0], 0.0, p[1])
        a = self.anchor(p)
        if a is not None:
            return self.off_anchor(a[0], a[1])
        f = self.floating(p)
        if f is not None:
            return f
        hit = self.sample(p)
        if hit is None:
            return self.frame.to3d(p[0], p[1], self.mid_depth() if fallback is None else fallback)
        q, n = hit
        d = self.lift_offset
        return (q[0] + n[0] * d, q[1] + n[1] * d, q[2] + n[2] * d)

    def sample_near(self, p, rings=6):
        """Comme sample, mais un point qui tombe juste à côté du scan (bord,
        coin arrondi par le scan) prend la hauteur et la normale du scan le
        plus proche, jusqu'à quelques pas de découpe autour."""
        hit = self.sample(p)
        if hit is not None or self.surface is None:
            return hit
        step = self.drape_step() * 0.5
        fr = self.frame
        w = fr.w()
        for k in range(1, rings + 1):
            hits = []
            for a in range(8):
                ang = math.pi * a / 4.0
                h = self.sample((p[0] + k * step * math.cos(ang), p[1] + k * step * math.sin(ang)))
                if h is not None:
                    hits.append(h)
            if hits:
                # Le plus près de l'observateur (le dessus, pas le bas d'un flanc).
                q3, n = max(hits, key=lambda h: fr.depth(h[0]))
                if _dot(n, w) < 0.5:
                    n = w  # bord vertical : décalage dans l'axe, pas sur le côté
                return (fr.to3d(p[0], p[1], fr.coord(q3)), n)
        return None

    def lift_all(self, points, near=True):
        if not self._rising():
            return self._lift_all(points, near)
        self._in_rise = True
        try:
            out = self._lift_all(points, near)
        finally:
            self._in_rise = False
        return [self.raised(q, p) for q, p in zip(out, points)]

    def _lift_all(self, points, near=True):
        """Relève une liste. Un point juste à côté du scan prend la hauteur du
        scan voisin (sample_near) ; sinon la profondeur du voisin relevé le
        plus proche dans la liste. near=False (aperçu pendant un geste) : pas
        de recherche autour, un point hors du scan coûte un seul rayon."""
        out = [None] * len(points)
        known = []
        for i, p in enumerate(points):
            if self.surface is None:
                out[i] = self.to3d(p)
                known.append(i)
                continue
            hit = self.anchor(p)
            if hit is not None:
                out[i] = self.off_anchor(hit[0], hit[1])
                known.append(i)
                continue
            f = self.floating(p)
            if f is not None:
                out[i] = f
                known.append(i)
                continue
            hit = self.sample_near(p) if near else self.sample(p)
            if hit is not None:
                q, n = hit
                d = self.lift_offset
                out[i] = (q[0] + n[0] * d, q[1] + n[1] * d, q[2] + n[2] * d)
                known.append(i)
        # A point off the scan takes the depth of the nearest lifted point in the
        # list (the earlier one on a tie): one pass each way, not a search of
        # every lifted point for each missing one.
        n = len(points)
        prev, nxt = [None] * n, [None] * n
        last = None
        for i in range(n):
            if out[i] is not None:
                last = i
            prev[i] = last
        last = None
        for i in range(n - 1, -1, -1):
            if out[i] is not None:
                last = i
            nxt[i] = last
        coord = self.frame.coord
        filled = list(out)
        mid = self.mid_depth()
        for i, p in enumerate(points):
            if out[i] is None:
                w = mid
                a, b = prev[i], nxt[i]
                j = a if b is None or (a is not None and i - a <= b - i) else b
                if j is not None:
                    w = coord(out[j])
                filled[i] = self.frame.to3d(p[0], p[1], w)
        return filled

    def mid_depth(self):
        """v0.30.2 (Romain, 15 h 44: « Il y a encore plein de points volants »): a
        point that touches nothing, with no lifted neighbour, sits at the middle of
        the scan along the axis, not on the plane w = 0 (the ground, seen from Top:
        a Draw Curve drawn beside the jerrycan landed 92 cm away on the floor)."""
        scan = self.scan
        lo, hi = getattr(scan, "lo", None), getattr(scan, "hi", None)
        if scan is None or lo is None or hi is None:
            return 0.0
        c0, c1 = self.frame.coord_range(lo, hi)
        return 0.5 * (c0 + c1)

    def to2d(self, p3):
        """Point 3D -> (u, v) du repère courant (sol : (x, z))."""
        return self.frame.to2d(p3) if self.surface is not None else (p3[0], p3[2])

    def drape_step(self):
        """Pas de découpe des lignes posées sur le scan (1/200 de sa taille)."""
        return getattr(self.surface, "size", 100.0) / 200.0

    def drape(self, points, closed=False, coarse=1.0, near=True, passes=24):
        """Ligne qui épouse le scan : chaque segment est redécoupé en pas
        réguliers, et chaque pas est relevé.

        coarse > 1, near=False, passes réduites : version légère pour l'aperçu
        pendant un geste (voir drape_preview)."""
        if self.surface is None or len(points) < 2:
            return self.lift_all(points)
        if self.plane is not None:
            # Sur un plan net, une ligne droite reste droite : rien à redécouper.
            return self.lift_all(points, near=False)
        anchors = [self.anchor(p) for p in points]
        # v0.38.3 (PC tests of 0.38.1 / 0.38.2: Draw Curve waved, 135 deg, and
        # Auto Path floated when the points between took the depth of the
        # cursor's passes): as in 0.38.0, a line with anchors is laid between
        # them only; the cursor's passes guide a line that has none
        if any(a is not None for a in anchors):
            return self._lay(points, anchors, closed, coarse)
        hints = [self.near_anchor(p) for p in points]
        if sum(1 for h in hints if h is not None) >= max(1, len(points) // 4):
            return self._lay(points, anchors, closed, coarse, hints)
        step = self.drape_step() * coarse
        pts = list(points) + ([points[0]] if closed else [])
        dense = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            n = max(1, int(math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / step)))
            n = min(n, 400)
            dense += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
        if closed:
            dense.pop()
        return self.smooth_over(self.lift_all(dense, near=near), closed, passes=passes)

    def _lay(self, points, anchors, closed, coarse, hints=None):
        """v0.38.0 (Romain, 21 h 46: « entre deux point le trait doit rester
        stable [...] Reprend tout de zero niveau detection »): the line in 3D
        between the places its points were taken (core/pose3d), not dropped
        along the axis point by point. A point without an anchor (grid snap,
        points between those of a curve) gets the depth of its anchored
        neighbours, blended along the line."""
        from . import pose3d
        fr = self.frame
        acc = [0.0]
        for i in range(1, len(points)):
            acc.append(acc[-1] + math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]))
        guide = [a if a is not None else (hints[i] if hints else None) for i, a in enumerate(anchors)]
        known = [i for i, a in enumerate(guide) if a is not None]
        base = []
        normals = []
        for i, p in enumerate(points):
            if anchors[i] is not None:
                base.append(tuple(anchors[i][0]))
                continue
            if guide[i] is not None:
                base.append(fr.to3d(p[0], p[1], fr.coord(guide[i][0])))
                continue
            a = max((k for k in known if k < i), default=None)
            b = min((k for k in known if k > i), default=None)
            if a is None or b is None:
                w = fr.coord(guide[a if b is None else b][0])
            else:
                t = (acc[i] - acc[a]) / max(acc[b] - acc[a], 1e-12)
                w = fr.coord(guide[a][0]) + (fr.coord(guide[b][0]) - fr.coord(guide[a][0])) * t
            base.append(fr.to3d(p[0], p[1], w))
        # v0.40.5 (Romain, 7 déc 10 h 35: « les points de force sont bien snap sur le
        # mesh [...] les points de segmentation doivent surtout interpoler entre 2
        # points, le scan doit juste guider un peu la forme »): between two force
        # points (anchors) the line is pure: interpolated, bent by the scan's
        # curvature at both ends, lifted in one smooth bump only where the scan
        # would hide it. No point between is pressed onto the scan.
        keys = {i: (tuple(a[0]), tuple(a[1])) for i, a in enumerate(anchors) if a is not None}
        taken = dict(keys)       # where the force points were taken, before their own offset
        rises = {}
        if self.rise is not None:
            # v0.40.6: each force point at its own offset from the scan
            for i in list(keys):
                try:
                    h = float(self.rise(points[i]))
                except Exception:  # noqa: BLE001
                    h = 0.0
                if h:
                    A, n = keys[i]
                    keys[i] = ((A[0] + n[0] * h, A[1] + n[1] * h, A[2] + n[2] * h), n)
                    rises[i] = h
        if getattr(self, "follow_scan", False) and hints is None and keys and self.scan is not None:
            try:
                laid = self._follow(points, taken, closed, coarse, rises)
            except Exception:  # noqa: BLE001 - the pure line then
                laid = None
            if laid is not None:
                return laid
        if hints is None and len(keys) >= 2 and (closed or (0 in keys and len(points) - 1 in keys)):
            try:
                pure = pose3d.pure_line(self.scan, base, keys, self.drape_step() * coarse,
                                        offset=self.lift_offset, closed=closed, view=self.view)
            except Exception:  # noqa: BLE001 - the pressed line then
                pure = None
            if pure is not None:
                return pure
        # the anchors are fixed; the hints only guide the depth and the normals
        nrm = [None if g is None else (None, g[1]) for g in guide]
        return pose3d.lay(self.scan, anchors, self.drape_step() * coarse, offset=self.lift_offset,
                          closed=closed, base=base, normals=nrm, view=self.view)

    def place_near(self, p, near3):
        """v0.38.5: the point of the scan at (u, v) = p, near the depth of near3
        (a sample of the stroke beside it): pressed along the line of sight."""
        if self.scan is None or self.plane is not None:
            return None
        from . import pose3d
        fr = self.frame
        est = fr.to3d(p[0], p[1], fr.coord(near3))
        if self.view is None:
            return None
        eye, look, ortho = self.view
        sv = pose3d._unit(pose3d._mul(look, -1.0)) if ortho else pose3d._unit(pose3d._sub(eye, est))
        reach = max(4.0 * self.drape_step(), 1.0)
        h = pose3d.height(self.scan, est, sv, reach, front=True)
        if h is None:
            return None
        return pose3d._add(est, pose3d._mul(sv, h))

    def place_along(self, p, near3, n):
        """v0.41.1: the point of the scan at (u, v) = p, near the depth of near3
        (a clicked point beside it, whose scan normal is n), pressed along n,
        not the line of sight: the points of a rounded corner of a Pen on a
        sphere's flank (Romain, 7 déc 13 h 50: the line went 10 cm off the
        sphere on both sides of the rounded point, which had no anchor)."""
        if self.scan is None or self.plane is not None:
            return None
        from . import pose3d
        est = self.frame.to3d(p[0], p[1], self.frame.coord(near3))
        n = pose3d._unit(tuple(n))
        reach = max(4.0 * self.drape_step(), 1.0, 2.0 * math.dist(est, tuple(near3)))
        h = pose3d.height(self.scan, est, n, reach)
        if h is None:
            return None
        return pose3d._add(est, pose3d._mul(n, h))

    def press_line(self, pts3, closed=False):
        """v0.38.1: a flat 3D line (circle, rectangle on the scan) pressed onto
        the scan along the line of sight, smooth (PC test of 0.38.0: a circle
        on the skull floated 2-4 cm in front of it). Unchanged without a view."""
        if self.scan is None or self.plane is not None or self.view is None or len(pts3) < 3:
            return pts3
        from . import pose3d
        eye, look, ortho = self.view
        off = self.lift_offset
        worst = 0.0
        # v0.38.2 (PC test of 0.38.1: a 16-point circle 2-4 cm in front of the
        # skull stayed flat, the scan beyond a 1 cm reach): reach = the shape
        span = max(math.dist(a, b) for a in pts3[:64] for b in pts3[:64])
        reach = max(4.0 * self.drape_step(), 1.0, 0.75 * span)
        for q in pts3:
            sv = pose3d._unit(pose3d._mul(look, -1.0)) if ortho else pose3d._unit(pose3d._sub(eye, q))
            h = pose3d.height(self.scan, tuple(q), sv, reach, front=True)
            if h is None:
                continue
            worst = max(worst, abs(h + off))
        if worst <= 0.5 * off + 1e-3 * (getattr(self.scan, "size", None) or 1.0):
            return pts3                     # on a flat face: the flat shape stays exact
        key = ("press", bool(closed), tuple(tuple(round(c, 6) for c in q) for q in pts3), self.view)
        hit = self._drapes.get(key)
        if hit is not None:
            return hit
        # v0.39.5 (Romain, 7 déc 8 h 08, rectangle on a sphere: « pas fluide [...] on
        # dirait des artefacts ») : its corners on the scan, a pure line between
        # them bent by the scan's curvature (pose3d.pure_line), nothing snapped
        keys = {}
        for i in pose3d.corner_keys(pts3, closed):
            got = self._scan_along_sight(pts3[i], reach)
            if got is None:
                keys = None
                break
            keys[i] = got
        if keys:
            res = pose3d.pure_line(self.scan, [tuple(q) for q in pts3], keys, self.drape_step(), offset=off,
                                   closed=closed, view=self.view)
            if res is not None:
                if len(self._drapes) > 256:
                    self._drapes.clear()
                self._drapes[key] = res
                return res
        return pose3d.lay(self.scan, [None] * len(pts3), self.drape_step(), offset=off,
                          closed=closed, base=[tuple(q) for q in pts3], view=self.view)

    def _scan_along_sight(self, q, reach):
        """(point, normal toward the eye) of the scan seen through q, the
        nearest to the eye within reach on both sides of q, or None."""
        from . import pose3d
        eye, look, ortho = self.view
        sv = pose3d._unit(pose3d._mul(look, -1.0)) if ortho else pose3d._unit(pose3d._sub(eye, q))
        near = getattr(self.scan, "ray_hit_near", None)
        start = pose3d._add(tuple(q), pose3d._mul(sv, reach))
        back = pose3d._mul(sv, -1.0)
        hit = near(start, back, 2.0 * reach) if near is not None else None
        if hit is None:
            # seen beside the scan: the scan under it along the axis
            try:
                hit = self.sample_near(self.to2d(q))
            except Exception:  # noqa: BLE001 - a support that cannot be lifted along the axis
                hit = None
            if hit is None:
                return None
        p3, n = tuple(hit[0]), tuple(hit[1])
        if pose3d._dot(n, sv) < 0:
            n = pose3d._mul(n, -1.0)
        return p3, pose3d._unit(n, sv)

    def drape_preview(self, points, closed=False, moving=False):
        if not self._rising() or self.scan is not None:
            return self._drape_preview(points, closed, moving)    # on the scan: _lay offsets the keys
        self._in_rise = True
        try:
            out = self._drape_preview(points, closed, moving)
        finally:
            self._in_rise = False
        raised = [self.raised(q) for q in out]
        at = getattr(out, "at", None)
        if at is not None:
            from .pose3d import Laid
            raised = Laid(raised, at)
        return raised

    def _drape_preview(self, points, closed=False, moving=False):
        """Ligne relevée pour l'aperçu de la vue, redemandée à chaque image.

        Tant que les points ne changent pas, la ligne déjà calculée est rendue
        telle quelle. Pendant un geste (moving), les points changent à chaque
        image : découpe trois fois plus large, pas de recherche au bord du
        scan, lissage court. La ligne exacte revient dès que le geste s'arrête."""
        if self.surface is None or len(points) < 2:
            return self.lift_all(points, near=False)
        key = (bool(closed), bool(moving), tuple(points), self.rise_key if self.rise is not None else 0)
        hit = self._drapes.get(key)
        if hit is None:
            if len(self._drapes) > 256:
                self._drapes.clear()
            if moving:
                hit = self.drape(points, closed, coarse=3.0, near=False, passes=6)
            else:
                hit = self.drape(points, closed)
            self._drapes[key] = hit
        return hit

    def _follow(self, points, keys, closed, coarse, heights=None):
        """WZX Retopo: the line between the force points, in 3D.

        v0.41.5 (Romain, 7 déc 14 h 46, tête : « la ligne entre 2 points vrille
        quand je bouge le curseur [...] il ne devrait rien y avoir d'autre qu'une
        interpolation entre les points », « simplifier le calcul et rendre plus
        robuste le Pen Draw ») : one rule for every span between two force
        points (keys: index -> (place on the scan, normal)):

        - its shape seen from the drawing is the drawn curve, nothing else;
        - its depth goes straight from one force point to the other, plus ONE
          smooth bow (_span_bow: a few readings of the scan under the span,
          smoothed until only its curvature is left). The scan gives the curvature, never the detail:
          no point between is pressed on it, so a rough scan, a hole or a moving
          handle cannot shake the line;
        - it is offset along a normal turned from one force point to the other.

        (v0.41.3 read the scan under each point of the line: fine on the smooth
        sphere, 18 kinks over 20 deg and 2 cm of travel for 0.06 cm of handle on
        the head.) heights: index -> offset of that force point above the scan.
        Returns Laid (the dense line, and the index in it of each point)."""
        from . import pose3d
        fr = self.frame
        n = len(points)
        if n < 2 or not keys:
            return None
        heights = heights or {}
        sign = fr.sign
        m = n if closed else n - 1                       # segments of the drawn line
        seg = [math.hypot(points[(i + 1) % n][0] - points[i][0], points[(i + 1) % n][1] - points[i][1])
               for i in range(m)]
        order = sorted(k for k in keys if 0 <= k < n)
        if not order:
            return None
        spans = []                                       # (first segment, segments, key before, key after)
        if closed:
            for c, ia in enumerate(order):
                ib = order[(c + 1) % len(order)]
                spans.append((ia, (ib - ia) % n or n, ia, ib))
        else:
            if order[0] > 0:
                spans.append((0, order[0], None, order[0]))
            spans += [(ia, ib - ia, ia, ib) for ia, ib in zip(order, order[1:])]
            if order[-1] < n - 1:
                spans.append((order[-1], n - 1 - order[-1], order[-1], None))
        where = [None] * m                               # segment -> (profile, t at its start, t at its end)
        for first, count, ia, ib in spans:
            idx = [(first + j) % m if closed else first + j for j in range(count)]
            total = sum(seg[i] for i in idx) or 1e-12
            ka, kb = keys.get(ia), keys.get(ib)
            ka, kb = ka or kb, kb or ka
            da, db = fr.coord(ka[0]) * sign, fr.coord(kb[0]) * sign      # larger = nearer the eye
            bow = None
            if ia is not None and ib is not None:
                line = [points[i] for i in idx] + [points[(idx[-1] + 1) % n]]
                bow = self._span_bow(line, da, db)
                if _straight2d(line):
                    # v0.41.7 (Romain, 7 déc 15 h 42: « montre vraiment la draw line en
                    # linéaire entre deux points linéaires ») : a span drawn straight
                    # is the straight line from one force point to the other; it only
                    # rises where the scan would hide it (a round part: a sphere)
                    bow = tuple(max(0.0, v) for v in bow)
            prof = (da, db, bow, tuple(ka[1]), tuple(kb[1]),
                    float(heights.get(ia, 0.0) if ia is not None else heights.get(ib, 0.0)),
                    float(heights.get(ib, 0.0) if ib is not None else heights.get(ia, 0.0)))
            run = 0.0
            for i in idx:
                where[i] = (prof, run / total, (run + seg[i]) / total)
                run += seg[i]
        off = self.lift_offset
        step = max(self.drape_step() * coarse, 1e-9)

        def place(q, prof, t):
            da, db, bow, na, nb, ha, hb = prof
            d = da + (db - da) * t
            if bow is not None:
                d += _bow_at(bow, t)
            nv = pose3d._unit(pose3d._lerp(na, nb, t), na)
            return pose3d._add(fr.to3d(q[0], q[1], d * sign), pose3d._mul(nv, off + ha + (hb - ha) * t))

        def at_key(i):
            p3, nv = keys[i]
            return pose3d._add(p3, pose3d._mul(nv, off + float(heights.get(i, 0.0))))

        out, at = [], []
        for i in range(m):
            prof, t0, t1 = where[i]
            a, b = points[i], points[(i + 1) % n]
            at.append(len(out))
            k = min(200, max(1, int(math.ceil(seg[i] / step))))
            for j in range(k):
                if j == 0 and i in keys:
                    out.append(at_key(i))
                    continue
                f = j / float(k)
                out.append(place((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), prof, t0 + (t1 - t0) * f))
        if not closed:
            at.append(len(out))
            out.append(at_key(n - 1) if n - 1 in keys else place(points[-1], where[-1][0], 1.0))
        return pose3d.Laid(out, at[:n])

    BOW_SAMPLES = 24      # readings of the scan under a span
    BOW_WAVE = 0.5        # shortest wave the bow may keep, in spans
    BOW_OVER = 12.0       # weight of a reading over the line against one under it
    BOW_PASSES = 3        # light smoothing of the taut string (v0.41.13)

    def _span_bow(self, line, da, db):
        """The bow of a span between two force points: what is added to the
        straight depth da -> db, at BOW_SAMPLES + 2 places evenly spread along
        the drawn span `line` (zero at both ends: the force points stay where
        they were taken).

        It is the scan read under the span, then smoothed until nothing shorter
        than BOW_WAVE spans is left (the change of its curvature is what is
        penalised: an even bow costs nothing, so a sphere or a cylinder is
        followed, and the grain of a rough scan is not). A reading far under the
        line (hole, mouth, gap between two parts) pulls little, so the line
        steps over it; a wall seen edge-on is not read; where nothing is read
        the bow carries on. Kept for the span as drawn (a span that does not
        change is not read again)."""
        key = ("bow", self.frame.name, tuple(line), round(da, 6), round(db, 6))
        got = self._cache.get(key)
        if got is not None:
            return got
        fr = self.frame
        sign = fr.sign
        w = fr.w()
        acc = [0.0]
        for p, q in zip(line, line[1:]):
            acc.append(acc[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
        total = acc[-1]
        n = self.BOW_SAMPLES
        rs, trust = [0.0] * n, [0.0] * n
        if total > 1e-9:
            j = 0
            for k in range(n):
                t = (k + 1) / float(n + 1)
                run = t * total
                while j < len(acc) - 2 and acc[j + 1] < run:
                    j += 1
                f = (run - acc[j]) / max(acc[j + 1] - acc[j], 1e-12)
                q = (line[j][0] + (line[j + 1][0] - line[j][0]) * f, line[j][1] + (line[j + 1][1] - line[j][1]) * f)
                hit = self.sample(q)
                if hit is None:
                    continue
                # a wall seen edge-on has no depth to trust: it fades out (0.3 -> 0.7)
                x = max(0.0, min(1.0, (abs(_dot(hit[1], w)) - 0.3) / 0.4))
                r = fr.coord(hit[0]) * sign - (da + (db - da) * t)
                # deeper under the straight line than a quarter of the span: a hole,
                # not read at all (it fades out from an eighth)
                y = max(0.0, min(1.0, (r / total + 0.25) / 0.125))
                rs[k] = max(-0.25 * total, min(0.5 * total, r))
                trust[k] = x * x * (3.0 - 2.0 * x) * y * y * (3.0 - 2.0 * y)
        bow = (0.0,) * (n + 2)
        if any(t > 0.5 for t in trust):
            # v0.41.13 (Romain, 7 déc 17 h 13: « des lignes qui veulent suivre le
            # scan au lieu de faire une tension lissée entre 2 points ») : a taut
            # string between the two force points, laid over the scan: it rests on
            # what rises over the straight line (a sphere, a bump: followed) and
            # spans what lies under it (a hollow, the grain: straight). One arch
            # at most, never an S. Then slightly smoothed (it stays an arch).
            ts = [0.0] + [(k + 1) / float(n + 1) for k in range(n)] + [1.0]
            hs = [0.0] + [max(0.0, r) if t > 0.5 else None for r, t in zip(rs, trust)] + [0.0]
            pts = [(t, h) for t, h in zip(ts, hs) if h is not None]
            hull = []
            for p in pts:                       # upper hull (concave majorant)
                while len(hull) >= 2 and ((hull[-1][0] - hull[-2][0]) * (p[1] - hull[-2][1])
                                          - (hull[-1][1] - hull[-2][1]) * (p[0] - hull[-2][0])) >= 0:
                    hull.pop()
                hull.append(p)
            g = []
            j = 0
            for t in ts:
                while j < len(hull) - 2 and hull[j + 1][0] < t:
                    j += 1
                (t0, h0), (t1, h1) = hull[j], hull[j + 1]
                g.append(h0 + (h1 - h0) * (t - t0) / max(t1 - t0, 1e-12))
            for _ in range(self.BOW_PASSES):
                g = [0.0] + [0.25 * g[i - 1] + 0.5 * g[i] + 0.25 * g[i + 1] for i in range(1, n + 1)] + [0.0]
            bow = tuple(g)
        if len(self._cache) > 50000:
            self._cache.clear()
        self._cache[key] = bow
        return bow

    def smooth_over(self, pts3, closed=False, passes=24):
        """Lisse la ligne relevée sans jamais passer sous le scan : elle enjambe
        les creux (fentes, trous, bruit du scan) et garde les bosses.

        Lissage de la profondeur (dans l'axe de projection) en gardant à chaque
        passe le maximum entre la valeur lissée et la valeur relevée."""
        if self.surface is None or len(pts3) < 3:
            return pts3
        fr = self.frame
        raw = [fr.depth(p) for p in pts3]
        d = list(raw)
        n = len(d)
        for _ in range(passes):
            new = list(d)
            for i in range(n):
                if not closed and i in (0, n - 1):
                    continue
                a, b = d[i - 1], d[(i + 1) % n]
                new[i] = max(raw[i], 0.25 * a + 0.5 * d[i] + 0.25 * b)
            d = new
        out = []
        for p, r, v in zip(pts3, raw, d):
            ax = fr.axis_vector()
            out.append(tuple(p[i] + ax[i] * (v - r) * fr.sign for i in range(3)))
        return out

    def missing(self, points):
        """Nombre de points hors du mesh source (même en cherchant tout près)."""
        if self.surface is None:
            return 0
        return sum(1 for p in points if self.sample_near(p) is None)


def clearance(lifter, points2d, points3d, edges, samples=3):
    """Écart minimal entre les arêtes droites créées et le scan, mesuré dans
    l'axe de projection en quelques points de chaque arête (hors extrémités).

    Une arête est droite entre deux sommets relevés : sur une bosse, le scan
    peut remonter au-dessus d'elle si le décalage est plus petit que la flèche.
    Renvoie (écart minimal, nombre d'arêtes traversées par le scan)."""
    if lifter.surface is None:
        return float("inf"), 0
    fr = lifter.frame
    worst, crossed = float("inf"), 0
    for a, b in edges:
        low = float("inf")
        for k in range(1, samples + 1):
            t = k / float(samples + 1)
            q = tuple(points3d[a][i] + (points3d[b][i] - points3d[a][i]) * t for i in range(3))
            hit = lifter.surface.lift(fr, *fr.to2d(q))
            if hit is not None:
                low = min(low, fr.depth(q) - fr.depth(hit[0]))
        if low < 0:
            crossed += 1
        worst = min(worst, low)
    return worst, crossed


def quad_stats(points3d, faces):
    """Qualité 3D des quads relevés : angle minimal, écart moyen à 90°."""
    min_angle, dev, count = 180.0, 0.0, 0
    for f in faces:
        pts = [points3d[i] for i in f]
        for k in range(len(pts)):
            a, b, c = pts[k - 1], pts[k], pts[(k + 1) % len(pts)]
            v1, v2 = _sub(a, b), _sub(c, b)
            l1, l2 = math.sqrt(_dot(v1, v1)), math.sqrt(_dot(v2, v2))
            if l1 < 1e-12 or l2 < 1e-12:
                min_angle = 0.0
                continue
            ang = math.degrees(math.acos(max(-1.0, min(1.0, _dot(v1, v2) / (l1 * l2)))))
            min_angle = min(min_angle, ang)
            dev += abs(90.0 - ang)
            count += 1
    return {"min_angle_3d": min_angle, "mean_dev_3d": dev / max(count, 1)}


def mesh_edges(faces):
    out = set()
    for f in faces:
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            out.add((min(a, b), max(a, b)))
    return sorted(out)


def mouse_ground(lifter: Lifter, origin: Vec3, direction: Vec3,
                 plane: Callable[[Vec3, Vec3], Optional[Vec2]]) -> Optional[Vec2]:
    """Point (u, v) visé par la souris : sur le mesh source s'il y en a un
    (premier point touché), sinon sur le sol Y = 0 via `plane`."""
    if lifter.surface is None:
        return plane(origin, direction)
    if lifter.plane is None and getattr(lifter.surface, "ray_hit", None) is not None:
        # v0.38.0: the place on the scan is kept with the point (its anchor)
        got = lifter.surface.ray_hit(origin, direction)
        if got is None:
            return beside_scan(lifter, origin, direction)
        q, n = got
        if lifter.view is None:
            lifter.view = (tuple(origin), tuple(direction), False)
        if n[0] * direction[0] + n[1] * direction[1] + n[2] * direction[2] > 0:
            n = (-n[0], -n[1], -n[2])        # toward the eye
        uv = UV(lifter.frame.to2d(q), tuple(q), tuple(n))
        lifter.remember(uv, uv.p3, uv.n)
        return uv
    hit = lifter.surface.ray(origin, direction)
    if hit is None:
        return beside_scan(lifter, origin, direction)
    return lifter.frame.to2d(hit)


def beside_scan(lifter, origin, direction, margin=0.3):
    """v0.30.1: a cursor just beside the scan (a corner of a rounded outline, the
    force point of a Bevel Path) still gives its (u, v): the ray meets the plane
    across the axis at the middle of the scan. None farther than margin x the
    scan's size from its box seen along the axis."""
    scan = lifter.scan
    lo, hi = getattr(scan, "lo", None), getattr(scan, "hi", None)
    if scan is None or lo is None or hi is None:
        return None
    fr = lifter.frame
    a = fr.axis_vector()
    dk = _dot(direction, a)
    if abs(dk) < 1e-9:
        return None
    c0, c1 = fr.coord_range(lo, hi)
    w0 = 0.5 * (c0 + c1)
    t = (w0 - _dot(origin, a)) / dk
    q = tuple(origin[i] + direction[i] * t for i in range(3))
    u, v = fr.to2d(q)
    m = margin * (getattr(scan, "size", None) or max(hi[i] - lo[i] for i in range(3)))
    lo2, hi2 = fr.box2d(lo, hi)
    if not (lo2[0] - m <= u <= hi2[0] + m and lo2[1] - m <= v <= hi2[1] + m):
        return None
    return (u, v)
