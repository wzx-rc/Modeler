"""Shapes fitted on the scan with one click (Circle, Arc, Bevel), the way
plasma_retopo builds a hole, a cylinder or a bevel from a captured region.

Pure Python, no Maya: the scan answers `region(origin, direction, mode)`
(faces grown from the clicked face), this module fits the result in the 2D
drawing frame (u, v) and returns the points of an ordinary pending shape,
which then stays editable with its handles before W.

Region modes:
  * "cap"   clicked face roughly facing the viewer (flat top of a boss, floor of
            a hole): faces of the same orientation; the circle is its rim.
  * "wall"  clicked face seen edge-on (side of a boss or a hole): faces whose
            normal stays across the view axis; seen from the axis, the whole
            wall lies on the circle.
  * "plane" one flat face (each side of a Bevel).
"""
import math

WALL_MAX_DOT = math.sin(math.radians(35.0))  # |n . w| under this: wall seen edge-on
CAP_MIN_DOT = math.cos(math.radians(40.0))   # |n . w| over this: cap facing the viewer


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _angle(a, b):
    c = max(-1.0, min(1.0, _dot(a, b)))
    return math.degrees(math.acos(c))


def region_mode(normal, w):
    """'cap', 'wall' or None (too slanted to say) for the clicked face."""
    d = abs(_dot(normal, w))
    if d >= CAP_MIN_DOT:
        return "cap"
    if d <= WALL_MAX_DOT:
        return "wall"
    return None


def accept_rule(mode, seed_normal, w, step_deg=None, plane_deg=None):
    """Function (normal, neighbour normal) -> bool used to grow the region."""
    if mode == "cap":
        lim = plane_deg or 14.0
        step = step_deg or 12.0
        return lambda n, m: _angle(n, seed_normal) <= lim and _angle(n, m) <= step
    if mode == "wall":
        step = step_deg or 18.0
        return lambda n, m: abs(_dot(n, w)) <= WALL_MAX_DOT and _angle(n, m) <= step
    lim = plane_deg or 9.0
    step = step_deg or 9.0
    return lambda n, m: _angle(n, seed_normal) <= lim and _angle(n, m) <= step


def grow(seed, neighbours, normal, accept, limit=40000):
    """Faces reached from `seed` through neighbours whose normals pass `accept`,
    nearest first (breadth first)."""
    from collections import deque
    seen = {seed}
    order = [seed]
    stack = deque([seed])
    while stack and len(order) < limit:
        f = stack.popleft()
        nf = normal(f)
        for g in neighbours(f):
            if g in seen:
                continue
            seen.add(g)
            ng = normal(g)
            if accept(ng, nf):
                order.append(g)
                stack.append(g)
    return order


def capture(surface, origin, direction, w, mode=None, limit=15000):
    """Region of the scan under a mouse ray.

    `surface` answers pick_face(origin, direction), face_neighbours(f),
    face_normal(f) and face_points(f). Returns (dict, "") with "mode", "points"
    (3D points to fit) and "faces" (count), or (None, reason)."""
    seed = surface.pick_face(origin, direction)
    if seed is None:
        return None, "click on the scan"
    n0 = surface.face_normal(seed)
    mode = mode or region_mode(n0, w)
    if mode is None:
        return None, "this face is slanted: click the flat top or the side of the round shape"
    faces = grow(seed, surface.face_neighbours, surface.face_normal,
                 accept_rule(mode, n0, w), limit=limit)
    inside = set(faces)
    if mode == "cap":
        return _rim(surface, faces, inside, mode, seed)
    use = faces
    pts, seen, per_face = [], set(), []
    for f in use:
        fp = surface.face_points(f)
        # Edge middles too: a polygon (a square top...) then no longer passes for a circle.
        ring = list(fp) + [tuple((fp[i][k] + fp[(i + 1) % len(fp)][k]) / 2.0 for k in range(3))
                           for i in range(len(fp))]
        per_face.append(ring)
        for q in ring:
            key = (round(q[0], 7), round(q[1], 7), round(q[2], 7))
            if key not in seen:
                seen.add(key)
                pts.append(q)
    return {"mode": mode, "points": pts, "per_face": per_face, "faces": len(faces), "seed": seed}, ""


def _key(q):
    return (round(q[0], 7), round(q[1], 7), round(q[2], 7))


def _rim(surface, faces, inside, mode, seed):
    """Cap: the edges between the region and the rest (its rim), with their middles."""
    pts, seen = [], set()
    for f in faces:
        fp = surface.face_points(f)
        keys = [_key(q) for q in fp]
        for g in surface.face_neighbours(f):
            if g in inside:
                continue
            other = {_key(q) for q in surface.face_points(g)}
            shared = [i for i, k in enumerate(keys) if k in other]
            for i in shared:
                if keys[i] not in seen:
                    seen.add(keys[i])
                    pts.append(fp[i])
            if len(shared) == 2:
                a, b = fp[shared[0]], fp[shared[1]]
                m = tuple((a[k] + b[k]) / 2.0 for k in range(3))
                if _key(m) not in seen:
                    seen.add(_key(m))
                    pts.append(m)
    return {"mode": mode, "points": pts, "per_face": [], "faces": len(faces), "seed": seed}, ""


def round_part(per_face2d, start=8, rel_tol=0.02):
    """Points of the faces, nearest first, that stay on one circle: a rounded
    corner flows into flat walls with the same normals, so the wall region alone
    is not enough. Fit on the nearest faces, then add faces while they agree."""
    if len(per_face2d) < 3:
        return [q for f in per_face2d for q in f]
    k = min(start, len(per_face2d))
    kept = [q for f in per_face2d[:k] for q in f]
    fitted = fit_circle(kept)
    if fitted is None:
        return kept
    added = 0
    for face in per_face2d[k:]:
        c, r, rms = fitted
        tol = max(rel_tol * r, 2.5 * rms)
        if all(abs(math.hypot(q[0] - c[0], q[1] - c[1]) - r) <= tol for q in face):
            kept.extend(face)
            added += 1
            if added % 16 == 0:
                fitted = fit_circle(kept) or fitted
    return kept


# ------------------------------------------------------------------ 2D fits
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


def fit_line_trimmed(points):
    """fit_line, then again without the points far from the line (the start of a
    rounded part that crept into a flat side)."""
    line = fit_line(points)
    for _ in range(2):
        if line is None:
            return None
        o, d, rms = line
        keep = [p for p in points if abs((p[0] - o[0]) * -d[1] + (p[1] - o[1]) * d[0]) <= max(2.0 * rms, 1e-9)]
        if len(keep) == len(points) or len(keep) < 2:
            break
        points = keep
        line = fit_line(points)
    return line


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


def _intersect(p, d, q, e):
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-9:
        return None
    t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
    return (p[0] + d[0] * t, p[1] + d[1] * t)


# ------------------------------------------------------------------ shapes
def circle_shape(points2d, segments=16):
    """Circle tool: {"center", "rim", "radius", "rms"} or (None, reason)."""
    fit = fit_circle(points2d)
    if fit is None:
        return None, "not enough round surface here"
    c, r, rms = fit
    if r <= 1e-9 or rms > 0.04 * r:
        return None, "this surface is not round (seen from this axis)"
    return {"center": c, "rim": (c[0] + r, c[1]), "radius": r, "rms": rms}, ""


def arc_shape(points2d, min_sweep_deg=10.0):
    """Arc tool: {"start", "end", "through", "radius", "sweep", "rms"} or (None, reason).
    The arc covers the part of the circle where the surface is."""
    fit = fit_circle(points2d)
    if fit is None:
        return None, "not enough round surface here"
    c, r, rms = fit
    if r <= 1e-9 or rms > 0.04 * r:
        return None, "this surface is not round (seen from this axis)"
    start, sweep = coverage(points2d, c)
    if math.degrees(sweep) < min_sweep_deg:
        return None, "too little of the circle is visible to make an arc"
    sweep = min(sweep, 2 * math.pi - math.radians(2.0))

    def at(a):
        return (c[0] + r * math.cos(a), c[1] + r * math.sin(a))
    return {"start": at(start), "end": at(start + sweep), "through": at(start + sweep / 2.0),
            "radius": r, "sweep": sweep, "rms": rms}, ""


def bevel_shape(points_a, points_b):
    """Bevel tool from two flat sides A and B (2D points of each):
    {"a", "corner", "b", "radius", "angle"} or (None, reason).

    The corner is where the two sides' lines meet; each leg runs from the corner
    to the far end of its side; the radius is where the flat sides stop (the
    rounded part between them is not flat, so it is not in either region)."""
    la, lb = fit_line_trimmed(points_a), fit_line_trimmed(points_b)
    if la is None or lb is None:
        return None, "click two flat sides"
    corner = _intersect(la[0], la[1], lb[0], lb[1])
    if corner is None:
        return None, "the two sides are parallel: no corner between them"

    def leg(line, pts):
        o, d, _ = line
        # Orient the side's direction away from the corner.
        if (o[0] - corner[0]) * d[0] + (o[1] - corner[1]) * d[1] < 0:
            d = (-d[0], -d[1])
        ts = [(p[0] - corner[0]) * d[0] + (p[1] - corner[1]) * d[1] for p in pts]
        near, far = min(ts), max(ts)
        return d, max(near, 0.0), far

    da, near_a, far_a = leg(la, points_a)
    db, near_b, far_b = leg(lb, points_b)
    if far_a <= 1e-9 or far_b <= 1e-9:
        return None, "the corner is not between the two sides"
    cosang = max(-1.0, min(1.0, da[0] * db[0] + da[1] * db[1]))
    theta = math.acos(cosang)
    if theta < math.radians(5) or theta > math.radians(175):
        return None, "the two sides are almost aligned"
    retrait = min(near_a, near_b) if min(near_a, near_b) > 0 else 0.0
    retrait = min(retrait, 0.98 * min(far_a, far_b))
    radius = retrait * math.tan(theta / 2.0)
    a = (corner[0] + da[0] * far_a, corner[1] + da[1] * far_a)
    b = (corner[0] + db[0] * far_b, corner[1] + db[1] * far_b)
    return {"a": a, "corner": corner, "b": b, "radius": radius, "angle": math.degrees(theta)}, ""
