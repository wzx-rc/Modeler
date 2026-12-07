"""Shapes fitted on the scan with one click (Circle, Arc, Bevel), built like
Romain's plasma_retopo builds a hole, a cylinder or a bevel.

Same steps as the script:
  * the click grows a region of faces from the clicked face, by angle
    (`retopo_fit.grow_region`: local angle + seed angle) or by seed plane
    (`retopo_fit.grow_planar_region`: angle + distance to the seed plane);
  * the region is fitted in 3D with the script's robust fits: circle in its own
    plane (rim of a flat top or of a hole floor), RANSAC cylinder whose axis
    comes from the face normals (side of a boss or of a hole), RANSAC planes
    (each side of a bevel) and their intersection line;
  * the coverage of a partial cylinder gives the arc (start, sweep), the phase
    turns it, "full turn probable" is said, never forced.

The drawing then stays a 2D drawing in the projection frame (u, v): the fitted
shape is expressed there, and its handles stay editable before W. A fit whose
axis is not along the view axis (tilted over TILT_MAX_DEG) would not be a
circle in that frame: it is refused, with the projection to use instead.

Region modes:
  * "cap"   clicked face roughly facing the viewer (flat top of a boss, floor of
            a hole): its flat region; the circle is its border (the rim).
  * "wall"  clicked face seen edge-on (side of a boss or a hole): the side
            faces; the circle is the section of the cylinder.
  * "plane" one flat face (each side of a Bevel).
"""
import math
import time

from .surface import AXES

WALL_MAX_DOT = math.sin(math.radians(35.0))  # |n . w| under this: wall seen edge-on
CAP_MIN_DOT = math.cos(math.radians(40.0))   # |n . w| over this: cap facing the viewer
WALL_GROW_DOT = math.sin(math.radians(25.0))  # side faces kept while growing a wall
TILT_MAX_DEG = 15.0      # circle plane / cylinder axis / bevel edge vs the view axis
ROUND_MAX_RMS = 0.04     # rms / radius over this: not round
SEED_SPREAD_DEG = 25.0   # normals spread of the first faces fitted around the click
LIMIT = 15000            # faces read at most per click
DEFAULT_ANGLE = 18.0     # plasma_retopo "Angle de région"


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _angle(a, b):
    c = max(-1.0, min(1.0, _dot(a, b)))
    return math.degrees(math.acos(c))


def _key(q):
    return (round(q[0], 7), round(q[1], 7), round(q[2], 7))


def region_mode(normal, w):
    """'cap', 'wall' or None (too slanted to say) for the clicked face."""
    d = abs(_dot(normal, w))
    if d >= CAP_MIN_DOT:
        return "cap"
    if d <= WALL_MAX_DOT:
        return "wall"
    return None


def auto_tolerance(surface):
    """Distance to the seed plane while growing a flat region (Tolerance: Auto)."""
    return 0.004 * float(getattr(surface, "size", 1.0) or 1.0)


def projection_for(axis):
    """Label of the projection whose view axis is closest to `axis`."""
    k = max(range(3), key=lambda i: abs(axis[i]))
    sign = 1 if axis[k] >= 0 else -1
    for name, (kk, ss, label) in AXES.items():
        if kk == k and ss == sign:
            return label
    return "another projection"


def _tilt(axis, w):
    """Angle between a line direction and the view axis, in degrees (0..90)."""
    n = math.sqrt(_dot(axis, axis)) or 1.0
    return math.degrees(math.acos(min(1.0, abs(_dot(axis, w)) / n)))


def _tilt_refusal(what, axis, w, frame_label):
    t = _tilt(axis, w)
    if t <= TILT_MAX_DEG:
        return None
    other = projection_for(tuple(float(x) for x in axis))
    if other == frame_label:
        return ("%s is tilted %.0f deg from the %s view (%.0f at most): from this axis it is an "
                "ellipse, not a circle" % (what, t, frame_label, TILT_MAX_DEG))
    return "%s is tilted %.0f deg from the %s view: set Projection to %s" % (what, t, frame_label, other)


# ------------------------------------------------------------------ regions
def _boundary(surface, faces):
    """Boundary edges of a face set (edges used by one face of the set):
    (list of (key a, key b), {key: point})."""
    count, where = {}, {}
    for f in faces:
        fp = surface.face_points(f)
        keys = [_key(q) for q in fp]
        for i in range(len(fp)):
            a, b = keys[i], keys[(i + 1) % len(fp)]
            if a == b:
                continue
            where[a], where[b] = fp[i], fp[(i + 1) % len(fp)]
            e = (a, b) if a < b else (b, a)
            count[e] = count.get(e, 0) + 1
    return [e for e, c in count.items() if c == 1], where


def outline(surface, faces, limit=6000):
    """3D segments of the border of a captured region (drawn in the view, like
    the face selection plasma_retopo makes). The small holes a noisy scan leaves
    inside the region are not drawn."""
    edges, where = _boundary(surface, faces)
    loops = _loops(edges, where)
    if not loops:
        return []
    top = loops[0][0]
    out = []
    for length, es in loops:
        if length < 0.2 * top:
            break
        out += [(where[a], where[b]) for a, b in es]
    return out[:limit]


def _loops(edges, where):
    """Border edges split into connected loops: [(length, edges)], longest first."""
    parent = {}

    def find(x):
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x
    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    groups = {}
    for a, b in edges:
        groups.setdefault(find(a), []).append((a, b))
    out = [(sum(math.dist(where[a], where[b]) for a, b in es), es) for es in groups.values()]
    out.sort(key=lambda x: -x[0])
    return out


def _largest_loop(edges, where):
    """The longest border loop (the outer rim)."""
    loops = _loops(edges, where)
    return loops[0][1] if loops else []


def _rim_points(edges, where):
    """Points of a rim: its vertices and the middles of its edges (a polygon,
    a square top..., then no longer passes for a circle)."""
    pts, seen = [], set()
    for a, b in edges:
        for k in (a, b):
            if k not in seen:
                seen.add(k)
                pts.append(where[k])
        pa, pb = where[a], where[b]
        pts.append(tuple((pa[i] + pb[i]) * 0.5 for i in range(3)))
    return pts


def _center(surface):
    def c(f):
        fp = surface.face_points(f)
        n = float(len(fp))
        return tuple(sum(q[k] for q in fp) / n for k in range(3))
    return c


def _seed(surface, origin, direction):
    seed = surface.pick_face(origin, direction)
    if seed is None:
        return None, "click on the scan"
    return seed, ""


# ------------------------------------------------------------------ fits
def fit_round(surface, frame, origin, direction, angle=DEFAULT_ANGLE, tolerance=0.0):
    """Circle / Arc: the round shape under the mouse ray, fitted in 3D.

    Returns (dict, "") or (None, reason). The dict holds "where" ("rim" or
    "side"), "fit" (center, u, v, radius, rms, as plasma_retopo returns them),
    "coverage" (start, sweep, complete_candidate), "faces", "outline", "tilt"
    and "ms"."""
    from . import retopo_fit as rf
    import numpy as np
    t0 = time.perf_counter()
    surface = cached(surface)
    seed, why = _seed(surface, origin, direction)
    if seed is None:
        return None, why
    w = frame.w()
    n0 = surface.face_normal(seed)
    mode = region_mode(n0, w)
    if mode is None:
        return None, ("this face is slanted: click the flat top or the side of the round shape "
                      "(or set Projection to %s)" % projection_for(n0))
    angle = float(angle or DEFAULT_ANGLE)
    tol_grow = tolerance if tolerance > 0 else auto_tolerance(surface)
    tol_fit = tolerance if tolerance > 0 else None
    try:
        if mode == "cap":
            faces = rf.grow_planar_region(seed, surface.face_neighbours, surface.face_normal,
                                          _center(surface), max_angle=angle,
                                          max_distance=tol_grow, limit=LIMIT)
            edges, where = _boundary(surface, faces)
            loop = _largest_loop(edges, where)
            pts = _rim_points(loop, where)
            if len(pts) < 6:
                return None, _curved_hint(surface, seed, frame, angle, rf, np) or "not enough round border here"
            f = rf.fit_circle(pts)
            if f["rms"] > ROUND_MAX_RMS * f["radius"]:
                return None, (_curved_hint(surface, seed, frame, angle, rf, np)
                              or "the border of this flat face is not round")
            refuse = _tilt_refusal("this rim", f["normal"], w, frame.label)
            if refuse:
                return None, refuse
            cov = rf.analyze_cylinder_coverage(pts, f)
            tilt = _tilt(f["normal"], w)
        else:
            faces, f = _wall(surface, seed, frame, angle, tol_fit, rf, np)
            if faces is None:
                return None, f
            samples = np.asarray([q for g in faces for q in surface.face_points(g)], float)
            inl = f.get("inliers")
            if inl is not None and len(inl) == len(samples):
                samples = samples[inl]
            cov = rf.analyze_cylinder_coverage(samples, f)
            tilt = 0.0
    except (ValueError, np.linalg.LinAlgError) as e:
        return None, "not round here (%s)" % str(e).lower()
    return {"where": "rim" if mode == "cap" else "side", "fit": f, "coverage": cov,
            "faces": len(faces), "outline": outline(surface, faces), "tilt": tilt,
            "ms": (time.perf_counter() - t0) * 1000.0}, ""


class _Cached:
    """The scan as one fit reads it: each face (neighbours, corners, normal) is
    read once, in one call when the surface offers `face_info` (Maya: one
    MItMeshPolygon.setIndex instead of three), and kept on the surface for the
    next fits and live refits (Angle, Tolerance) until the scan moves.
    Everything else goes to the surface itself."""

    def __init__(self, surface):
        self._s = surface
        cache = getattr(surface, "fit_cache", None)
        if cache is None:
            cache = {}
            try:
                surface.fit_cache = cache
            except AttributeError:
                pass
        if len(cache) > 300000:
            cache.clear()
        self._c = cache
        self._info = getattr(surface, "face_info", None)

    def __getattr__(self, name):
        return getattr(self._s, name)

    def _entry(self, f):
        e = self._c.get(f)
        if e is None:
            if self._info is not None:
                nb, pts, n = self._info(f)
                e = [list(nb), [tuple(q) for q in pts], tuple(n)]
            else:
                e = [None, None, None]
            self._c[f] = e
        return e

    def face_neighbours(self, f):
        e = self._entry(f)
        if e[0] is None:
            e[0] = list(self._s.face_neighbours(f))
        return e[0]

    def face_points(self, f):
        e = self._entry(f)
        if e[1] is None:
            e[1] = [tuple(q) for q in self._s.face_points(f)]
        return e[1]

    def face_normal(self, f):
        e = self._entry(f)
        if e[2] is None:
            e[2] = tuple(self._s.face_normal(f))
        return e[2]


def cached(surface):
    return surface if isinstance(surface, _Cached) else _Cached(surface)


class _Faces:
    """Cached neighbours and normals of the scan faces met by one fit. Smoothed
    normals (the face and its neighbours, not across a sharp edge) let a noisy
    scan, whose small faces tilt every way, still grow its regions by angle."""

    def __init__(self, surface):
        self.surface = surface
        self._nb, self._n, self._s, self._p = {}, {}, {}, {}

    def points(self, f):
        p = self._p.get(f)
        if p is None:
            p = self._p[f] = [tuple(q) for q in self.surface.face_points(f)]
        return p

    def neighbours(self, f):
        nb = self._nb.get(f)
        if nb is None:
            nb = self._nb[f] = list(self.surface.face_neighbours(f))
        return nb

    def normal(self, f):
        n = self._n.get(f)
        if n is None:
            n = self._n[f] = tuple(self.surface.face_normal(f))
        return n

    def smooth(self, f):
        n = self._s.get(f)
        if n is None:
            n0 = self.normal(f)
            x, y, z = n0
            for g in self.neighbours(f):
                q = self.normal(g)
                if _dot(q, n0) >= 0.5:     # not across a sharp edge
                    x, y, z = x + q[0], y + q[1], z + q[2]
            length = math.sqrt(x * x + y * y + z * z) or 1.0
            n = self._s[f] = (x / length, y / length, z / length)
        return n


def _circle3(a, b, c):
    """Circle through three 2D points: (center, radius) or None."""
    d = 2.0 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-14:
        return None
    sa, sb, sc = a[0] ** 2 + a[1] ** 2, b[0] ** 2 + b[1] ** 2, c[0] ** 2 + c[1] ** 2
    ux = (sa * (b[1] - c[1]) + sb * (c[1] - a[1]) + sc * (a[1] - b[1])) / d
    uy = (sa * (c[0] - b[0]) + sb * (a[0] - c[0]) + sc * (b[0] - a[0])) / d
    return (ux, uy), math.hypot(a[0] - ux, a[1] - uy)


def _section_fit(p2, tol, np, trials=96):
    """Circle of the section seen from the view axis: RANSAC on 3 points (like
    plasma_retopo's robust fits), then a least-squares refit on the inliers.
    (center, radius, rms, inlier mask) or None."""
    n = len(p2)
    if n < 6:
        return None
    rng = np.random.default_rng(42)
    best, score = None, (-1, 0.0)
    for _ in range(trials):
        i, j, k = rng.choice(n, 3, replace=False)
        c = _circle3(p2[i], p2[j], p2[k])
        if c is None:
            continue
        (cx, cy), r = c
        d = np.abs(np.hypot(p2[:, 0] - cx, p2[:, 1] - cy) - r)
        mask = d <= (tol if tol else 0.02 * r)
        key = (int(mask.sum()), -float(np.minimum(d, tol or 0.02 * r).sum()))
        if key > score:
            best, score = mask, key
    if best is None or best.sum() < 6:
        return None
    for _ in range(2):
        sol = _kasa([tuple(q) for q in p2[best]])
        if sol is None:
            return None
        (cx, cy), r = sol
        d = np.abs(np.hypot(p2[:, 0] - cx, p2[:, 1] - cy) - r)
        mask = d <= (tol if tol else max(3.0 * float(np.sqrt(np.mean(d[best] ** 2))), 0.005 * r))
        if mask.sum() < 6:
            break
        best = mask
    rms = float(np.sqrt(np.mean(d[best] ** 2)))
    return (cx, cy), r, rms, best


def _wall(surface, seed, frame, angle, tol_fit, rf, np):
    """Side of a round shape seen edge-on: (faces, fit) or (None, reason).

    The circle is the section seen from the view axis (the drawing frame), so
    the cylinder axis is that axis: the fit does not need the face normals to
    find it, and a noisy scan does not throw it off. plasma_retopo's free-axis
    cylinder still runs when this fails, to tell a tilted axis.

    The region comes from one click and may run into flat walls (a rounded
    corner flows into them): the faces nearest the click are fitted first, the
    region keeps the connected faces on that circle, the fit runs again on
    them, until the region stops growing.

    The corners of the region are read once into arrays (row -> face): every
    later test (circle of a set of faces, faces on a circle) is one numpy
    operation over them, not a loop over the faces."""
    w = frame.w()
    fc = _Faces(surface)
    region = rf.grow_region(seed, fc.neighbours, fc.smooth, max_angle=angle,
                            reference_angle=180.0, limit=LIMIT,
                            accept=lambda n: abs(_dot(n, w)) <= WALL_GROW_DOT)
    n0 = fc.smooth(seed)
    local = []
    for f in region:
        local.append(f)
        if len(local) >= 12 and _angle(fc.smooth(f), n0) >= SEED_SPREAD_DEG:
            break

    index = {f: i for i, f in enumerate(region)}
    flat, owner = [], []
    for i, f in enumerate(region):
        pts = fc.points(f)
        flat.extend(pts)
        owner.extend([i] * len(pts))
    P3 = np.asarray(flat, float)
    Q = P3 @ np.asarray([frame.e1, frame.e2], float).T     # v0.41.0: any frame
    owner = np.asarray(owner, int)
    counts = np.maximum(np.bincount(owner, minlength=len(region)), 1)
    q_unit = 1e-6 * float(getattr(surface, "size", 1.0) or 1.0)

    def rows_of(face_mask):
        return face_mask[owner]

    def prefix(k):
        m = np.zeros(len(region), bool)
        m[:k] = True
        return m

    def section(face_mask):
        rows = rows_of(face_mask)
        # One sample per point seen from the axis (a straight wall puts its
        # top and bottom on the same point).
        p2 = np.unique(np.round(Q[rows] / q_unit), axis=0) * q_unit
        return rows, _section_fit(p2, tol_fit, np)

    def as_fit(rows, sec):
        (cx, cy), r, rms, mask = sec
        depth = float(np.mean(P3[rows] @ np.asarray(frame.axis_vector(), float)))
        u = frame.to3d(1.0, 0.0, 0.0)
        v = frame.to3d(0.0, 1.0, 0.0)
        return dict(center=np.asarray(frame.to3d(cx, cy, depth), float), axis=np.asarray(w, float),
                    u=np.asarray(u, float), v=np.asarray(v, float), radius=float(r), rms=rms,
                    inliers=mask, coverage=float(mask.mean()))

    def tilted():
        """plasma_retopo's free-axis cylinder on the clicked region: a clean
        round side whose axis is not the view axis."""
        return _cylinder_hint(fc, region[:4000], w, frame, rf, np)

    def good(sec):
        """A circle that explains most of the faces around the click (a band of a
        lying cylinder seen from above has a few points on many circles), over
        enough of the turn to be sure of its radius (a noisy scan: small patches
        fit the noise)."""
        if sec is None or sec[2] > ROUND_MAX_RMS * sec[1] or sec[3].mean() < 0.7:
            return False
        return True

    # Faces around the click first, then twice as many, until the circle is sure.
    k, sec, rows = len(local), None, None
    while True:
        rows, sec = section(prefix(k))
        if good(sec):
            cx, cy = sec[0]
            p2 = Q[rows]
            ang = np.sort(np.mod(np.arctan2(p2[:, 1] - cy, p2[:, 0] - cx), 2 * np.pi))
            gaps = np.diff(np.r_[ang, ang[0] + 2 * np.pi])
            if 2 * np.pi - gaps.max() >= math.radians(20.0) or k >= len(region):
                break
        if k >= len(region):
            return None, tilted() or "this surface is not round (seen from this axis)"
        k = min(len(region), 2 * k)
    fit = as_fit(rows, sec)

    def deviation(fit):
        """Mean distance of each region face to the circle of `fit` (the mean,
        not every corner: on a noisy scan, keeping only the faces whose noise
        points inward would pull the next fit inward)."""
        c = frame.to2d(fit["center"])
        d = np.abs(np.hypot(Q[:, 0] - c[0], Q[:, 1] - c[1]) - fit["radius"])
        return np.bincount(owner, weights=d, minlength=len(region)) / counts

    def consistent(fit):
        """Connected faces of the region that lie on `fit`, from the clicked one:
        a boolean mask over the region, or None."""
        tol = tol_fit if tol_fit else max(3.0 * fit["rms"], 0.01 * fit["radius"])
        on = deviation(fit) <= tol
        if not on[index[seed]]:
            return None
        kept = np.zeros(len(region), bool)
        kept[index[seed]] = True
        queue = [seed]
        for f in queue:
            for g in fc.neighbours(f):
                i = index.get(g)
                if i is None or kept[i] or not on[i]:
                    continue
                kept[i] = True
                queue.append(g)
        return kept

    kept = consistent(fit)
    if kept is None:
        return None, "this surface is not round where you clicked"
    for _ in range(5):
        rows, sec = section(kept)
        if sec is None:
            break
        f1 = as_fit(rows, sec)
        more = consistent(f1)
        if more is None:
            break
        fit = f1
        if more.sum() <= kept.sum():
            break
        kept = more
    if fit["rms"] > ROUND_MAX_RMS * fit["radius"]:
        return None, tilted() or "this surface is not round (seen from this axis)"
    return [f for f, k_ in zip(region, kept) if k_], fit


def _curved_hint(surface, seed, frame, angle, rf, np):
    """The clicked face looks like a top, but its border is not round: when the
    surface around it curves like a pipe seen from the side (a cylinder lying
    across the view), say which projection shows it round."""
    fc = _Faces(surface)
    region = rf.grow_region(seed, fc.neighbours, fc.smooth, max_angle=angle,
                            reference_angle=80.0, limit=4000)
    return _cylinder_hint(fc, region, frame.w(), frame, rf, np)


def _cylinder_hint(fc, faces, w, frame, rf, np):
    """A clean round surface whose axis is off the view axis (a pipe clicked
    from the wrong side): the refusal that names the projection to take, or
    None. Flat faces (normals all alike) or a loose fit say nothing."""
    faces = list(faces)
    if len(faces) < 12:
        return None
    pts = [(q, fc.normal(f)) for f in faces for q in fc.points(f)]
    p = np.asarray([a for a, _ in pts], float)
    nn = np.asarray([b for _, b in pts], float)
    mean = nn.mean(axis=0)
    norm = float(np.linalg.norm(mean))
    if norm < 1e-9:
        return None
    spread = float(np.degrees(np.arccos(np.clip(nn @ (mean / norm), -1.0, 1.0))).max())
    if spread < 8.0:
        return None
    try:
        f = rf.robust_cylinder(p, nn)
    except (ValueError, np.linalg.LinAlgError):
        return None
    if f["rms"] > ROUND_MAX_RMS * f["radius"]:
        return None
    extent = float(np.ptp(p, axis=0).max())
    if f["radius"] > 4.0 * max(extent, 1e-9):
        return None      # nearly flat: no axis worth naming
    return _tilt_refusal("the axis of this round surface", f["axis"], w, frame.label)


def fit_side(surface, origin, direction, angle=DEFAULT_ANGLE, tolerance=0.0):
    """One flat side of a Bevel: plasma_retopo's planar region and robust plane.
    (dict, "") with "fit" (center, normal oriented like the faces, rms...),
    "points" (inliers), "faces", "outline", "ms"; or (None, reason)."""
    from . import retopo_fit as rf
    import numpy as np
    t0 = time.perf_counter()
    surface = cached(surface)
    seed, why = _seed(surface, origin, direction)
    if seed is None:
        return None, why
    tol_grow = tolerance if tolerance > 0 else auto_tolerance(surface)
    try:
        faces = rf.grow_planar_region(seed, surface.face_neighbours, surface.face_normal,
                                      _center(surface), max_angle=float(angle or DEFAULT_ANGLE),
                                      max_distance=tol_grow, limit=LIMIT)
        pts, seen, mean = [], set(), [0.0, 0.0, 0.0]
        for f in faces:
            nf = surface.face_normal(f)
            for i in range(3):
                mean[i] += nf[i]
            for q in surface.face_points(f):
                k = _key(q)
                if k not in seen:
                    seen.add(k)
                    pts.append(q)
        p = np.asarray(pts, float)
        fit = rf.robust_plane(p, tolerance if tolerance > 0 else None)
    except (ValueError, np.linalg.LinAlgError) as e:
        return None, "no flat side here (%s)" % str(e).lower()
    if fit["normal"] @ np.asarray(mean) < 0:
        fit["normal"] = -fit["normal"]
    return {"fit": fit, "points": p[fit["inliers"]], "faces": len(faces), "ray": (origin, direction),
            "outline": outline(surface, faces), "ms": (time.perf_counter() - t0) * 1000.0}, ""


def bevel_from_sides(a, b, frame):
    """Bevel from two fitted flat sides: their intersection line seen end-on
    gives the corner; each leg runs along its side away from the corner.
    {"a", "corner", "b", "radius", "angle"} in the frame, or (None, reason)."""
    from . import retopo_fit as rf
    import numpy as np
    fa, fb = a["fit"], b["fit"]
    na, nb = rf.unit(fa["normal"]), rf.unit(fb["normal"])
    d = np.cross(na, nb)
    if np.linalg.norm(d) < math.sin(math.radians(5.0)):
        return None, "the two sides are parallel: no corner between them"
    refuse = _tilt_refusal("the edge between the two sides", d, frame.w(), frame.label)
    if refuse:
        return None, refuse
    try:
        p, d = rf.plane_intersection(fa, fb)
    except (ValueError, np.linalg.LinAlgError):
        return None, "the two sides are almost aligned"
    allp = np.concatenate((a["points"], b["points"]))
    p = p + d * float((allp.mean(axis=0) - p) @ d)

    def leg(n, pts):
        t = np.cross(d, n)
        t = t / (np.linalg.norm(t) or 1.0)
        if (pts.mean(axis=0) - p) @ t < 0:
            t = -t
        t2 = tuple(map(float, frame.to2d(t)))
        length = math.hypot(t2[0], t2[1]) or 1.0
        return (t2[0] / length, t2[1] / length), [tuple(map(float, frame.to2d(q))) for q in pts]
    da, pa = leg(na, a["points"])
    db, pb = leg(nb, b["points"])
    corner = tuple(map(float, frame.to2d(p)))
    return _bevel_legs(corner, da, pa, db, pb)


def _bevel_legs(corner, da, points_a, db, points_b):
    """Bevel in 2D from its corner and the direction of each side away from it.
    The radius comes from where the flat sides stop (the rounded part between
    them is not flat, so it is not in either side)."""
    def leg(d, pts):
        ts = [(q[0] - corner[0]) * d[0] + (q[1] - corner[1]) * d[1] for q in pts]
        return max(min(ts), 0.0), max(ts)
    near_a, far_a = leg(da, points_a)
    near_b, far_b = leg(db, points_b)
    if far_a <= 1e-9 or far_b <= 1e-9:
        return None, "the corner is not between the two sides"
    theta = math.acos(max(-1.0, min(1.0, da[0] * db[0] + da[1] * db[1])))
    if theta < math.radians(5) or theta > math.radians(175):
        return None, "the two sides are almost aligned"
    retrait = min(near_a, near_b) if min(near_a, near_b) > 0 else 0.0
    retrait = min(retrait, 0.98 * min(far_a, far_b))
    a = (corner[0] + da[0] * far_a, corner[1] + da[1] * far_a)
    b = (corner[0] + db[0] * far_b, corner[1] + db[1] * far_b)
    return {"a": a, "corner": corner, "b": b, "radius": retrait * math.tan(theta / 2.0),
            "angle": math.degrees(theta)}, ""


# ------------------------------------------------------------------ shapes in the frame
def _at(f, a):
    """Point of the fitted circle at angle a (in its own u, v), 3D."""
    c, u, v, r = f["center"], f["u"], f["v"], f["radius"]
    return tuple(float(c[i] + r * (math.cos(a) * u[i] + math.sin(a) * v[i])) for i in range(3))


def circle_points(res, frame, phase_deg=0.0):
    """Circle tool: (center, rim) in the frame. The rim handle sits where the
    surface starts (plasma_retopo's coverage start), turned by the phase."""
    f = res["fit"]
    a = res["coverage"]["start"] + math.radians(phase_deg)
    c = tuple(map(float, frame.to2d(f["center"])))
    return c, tuple(map(float, frame.to2d(_at(f, a))))


def arc_points(res, frame, phase_deg=0.0, min_sweep_deg=10.0):
    """Arc tool: (start, end, through) in the frame, or (None, reason). The arc
    covers the part of the turn where the surface is, turned by the phase."""
    f, cov = res["fit"], res["coverage"]
    sweep = cov["sweep"]
    if math.degrees(sweep) < min_sweep_deg:
        return None, "too little of the circle is visible to make an arc"
    sweep = min(sweep, 2 * math.pi - math.radians(2.0))
    s = cov["start"] + math.radians(phase_deg)
    pts = [tuple(map(float, frame.to2d(_at(f, a)))) for a in (s, s + sweep, s + sweep / 2.0)]
    return pts, ""


# ------------------------------------------------------------------ 2D fits (kept: tests, by hand)
def fit_circle(points):
    """Least-squares circle through 2D points: (center, radius, rms) or None.
    Algebraic fit, then two passes that drop points far from the circle."""
    pts = list(points)
    best = None
    for _ in range(3):
        if len(pts) < 3:
            break
        sol = _kasa(pts)
        if sol is None:
            break
        (cx, cz), r = sol
        res = [abs(math.hypot(p[0] - cx, p[1] - cz) - r) for p in pts]
        rms = math.sqrt(sum(e * e for e in res) / len(res))
        best = ((cx, cz), r, rms)
        keep = [p for p, e in zip(pts, res) if e <= max(2.5 * rms, 1e-9)]
        if len(keep) == len(pts) or len(keep) < 6:
            break
        pts = keep
    return best


def _kasa(pts):
    n = float(len(pts))
    mx = sum(p[0] for p in pts) / n
    mz = sum(p[1] for p in pts) / n
    suu = svv = suv = suuu = svvv = suvv = svuu = 0.0
    for x, z in pts:
        u, v = x - mx, z - mz
        uu, vv = u * u, v * v
        suu += uu
        svv += vv
        suv += u * v
        suuu += uu * u
        svvv += vv * v
        suvv += u * vv
        svuu += v * uu
    det = suu * svv - suv * suv
    if abs(det) < 1e-18 * max(1.0, (suu + svv) ** 2):
        return None
    b1 = 0.5 * (suuu + suvv)
    b2 = 0.5 * (svvv + svuu)
    uc = (b1 * svv - b2 * suv) / det
    vc = (suu * b2 - suv * b1) / det
    r = math.sqrt(uc * uc + vc * vc + (suu + svv) / n)
    return (mx + uc, mz + vc), r


def coverage(points, center):
    """(start angle, sweep) of the points around center: the largest empty gap
    is what the arc does not cover. sweep close to 2 pi = full circle."""
    if not points:
        return 0.0, 0.0
    angs = sorted(math.atan2(p[1] - center[1], p[0] - center[0]) % (2 * math.pi) for p in points)
    gaps = [(angs[(i + 1) % len(angs)] - angs[i]) % (2 * math.pi) for i in range(len(angs))]
    if len(angs) == 1:
        return angs[0], 0.0
    i = max(range(len(gaps)), key=lambda k: gaps[k])
    start = angs[(i + 1) % len(angs)]
    return start, 2 * math.pi - gaps[i]


def fit_line(points):
    """(centroid, unit direction, rms distance) of 2D points, or None."""
    n = len(points)
    if n < 2:
        return None
    mx = sum(p[0] for p in points) / n
    mz = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    szz = sum((p[1] - mz) ** 2 for p in points)
    sxz = sum((p[0] - mx) * (p[1] - mz) for p in points)
    ang = 0.5 * math.atan2(2 * sxz, sxx - szz)
    d = (math.cos(ang), math.sin(ang))
    rms = math.sqrt(sum(((p[0] - mx) * -d[1] + (p[1] - mz) * d[0]) ** 2 for p in points) / n)
    return (mx, mz), d, rms
