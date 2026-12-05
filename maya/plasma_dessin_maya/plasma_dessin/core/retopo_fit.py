"""Robust fits taken from Romain's plasma_retopo 0.3 (geometry.py, core.py),
the script he gave as the model for Circle, Arc and Bevel.

Same numerics, same defaults: RANSAC plane, cylinder whose axis comes from the
face normals (RANSAC then inlier refit), circle fitted in its own plane, angular
coverage of a partial cylinder with the "full turn probable" hint, and region
growing by angle (local + seed) or by seed plane. The only change: region
growing reads the scan lazily, face by face (callables), instead of an
adjacency table of the whole mesh, so a click never reads the whole scan.

Needs NumPy (shipped with Maya).
"""
import numpy as np


def unit(v):
    v = np.asarray(v, float)
    length = np.linalg.norm(v)
    if not np.isfinite(length) or length < 1e-12:
        raise ValueError("degenerate direction")
    return v / length


def basis(n):
    n = unit(n)
    a = np.eye(3)[np.argmin(abs(n))]
    u = unit(np.cross(a, n))
    return u, np.cross(n, u)


def fit_plane(points):
    p = np.asarray(points, dtype=float)
    if p.ndim != 2 or p.shape[1] != 3 or len(p) < 3 or not np.isfinite(p).all():
        raise ValueError("need at least three finite 3D points")
    center = p.mean(axis=0)
    _, s, vh = np.linalg.svd(p - center, full_matrices=False)
    if s[1] <= s[0] * 1e-10:
        raise ValueError("collinear points")
    n = vh[-1]
    return center, n, float(np.sqrt(np.mean(((p - center) @ n) ** 2)))


def robust_plane(points, tolerance=None, trials=160):
    p = np.asarray(points, float)
    fit_plane(p)
    scale = np.linalg.norm(np.ptp(p, axis=0))
    tol = float(tolerance if tolerance is not None else scale * .005)
    if tol <= 0:
        raise ValueError("positive tolerance required")
    rng = np.random.default_rng(42)
    best, score = None, (-1, -np.inf)
    for _ in range(trials):
        a, b, c = p[rng.choice(len(p), 3, replace=False)]
        v = np.cross(b - a, c - a)
        if np.linalg.norm(v) < 1e-12:
            continue
        d = abs((p - a) @ unit(v))
        mask = d <= tol
        key = (int(mask.sum()), -float(np.minimum(d, tol).sum()))
        if key > score:
            best, score = mask, key
    if best is None or best.sum() < 3:
        raise ValueError("no plane consensus")
    c, n, _ = fit_plane(p[best])
    d = abs((p - c) @ n)
    mask = d <= tol
    if mask.sum() >= 3:
        c, n, _ = fit_plane(p[mask])
        d = abs((p - c) @ n)
    return dict(center=c, normal=n, inliers=mask, rms=float(np.sqrt(np.mean(d[mask] ** 2))),
                max_error=float(d.max()), coverage=float(mask.mean()))


def fit_cylinder(points, normals):
    """Axis from the surface normals; algebraic circle fit in the cross-section.
    Needs a side region and reliable normals, not caps."""
    p, n = np.asarray(points, float), np.asarray(normals, float)
    if (p.ndim != 2 or p.shape[1] != 3 or p.shape != n.shape or len(p) < 6
            or not np.isfinite(p).all() or not np.isfinite(n).all()):
        raise ValueError("need matched finite point / normal samples")
    lengths = np.linalg.norm(n, axis=1)
    if np.any(lengths < 1e-12):
        raise ValueError("zero normal")
    _, s, vh = np.linalg.svd(n / lengths[:, None], full_matrices=False)
    if s[1] < s[0] * 1e-6:
        raise ValueError("insufficient normal variation")
    axis = vh[-1].copy()
    if axis[np.argmax(abs(axis))] < 0:
        axis = -axis
    helper = np.array([1., 0., 0.]) if abs(axis[0]) < .9 else np.array([0., 1., 0.])
    u = np.cross(helper, axis)
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    origin = p.mean(axis=0)
    q = p - origin
    x, y = q @ u, q @ v
    mat = np.column_stack((2 * x, 2 * y, np.ones(len(x))))
    sol, _, rank, _ = np.linalg.lstsq(mat, x * x + y * y, rcond=None)
    if rank < 3:
        raise ValueError("degenerate circle")
    a, b, c = sol
    r2 = c + a * a + b * b
    if r2 <= 0:
        raise ValueError("invalid radius")
    radius = float(np.sqrt(r2))
    center = origin + a * u + b * v
    z = (p - center) @ axis
    residual = np.hypot(x - a, y - b) - radius
    return dict(center=center, axis=axis, u=u, v=v, radius=radius, zmin=float(z.min()), zmax=float(z.max()),
                rms=float(np.sqrt(np.mean(residual ** 2))))


def robust_cylinder(points, normals, tolerance=None, trials=96):
    """RANSAC on side samples, then an inlier refit (plasma_retopo)."""
    p, n = np.asarray(points, float), np.asarray(normals, float)
    initial = fit_cylinder(p, n)
    scale = np.linalg.norm(np.ptp(p, axis=0))
    tol = float(tolerance if tolerance is not None else scale * .005)
    if not np.isfinite(tol) or tol <= 0 or trials < 1:
        raise ValueError("positive cylinder tolerance and trial count required")
    normalized = n / np.linalg.norm(n, axis=1)[:, None]

    def residual(f):
        q = p - f["center"]
        return abs(np.linalg.norm(q - (q @ f["axis"])[:, None] * f["axis"], axis=1) - f["radius"])

    def mask_for(f):
        d = residual(f)
        return (d <= tol) & (abs(normalized @ f["axis"]) < .25), d

    best, distances = mask_for(initial)
    score = (int(best.sum()), -float(np.minimum(distances, tol).sum()))
    rng = np.random.default_rng(42)
    for _ in range(trials):
        idx = rng.choice(len(p), min(8, len(p)), replace=False)
        try:
            f = fit_cylinder(p[idx], n[idx])
        except (ValueError, np.linalg.LinAlgError):
            continue
        mask, d = mask_for(f)
        key = (int(mask.sum()), -float(np.minimum(d, tol).sum()))
        if key > score:
            best, score = mask, key
    if best.sum() < 6:
        raise ValueError("no cylindrical consensus within the tolerance")
    f = fit_cylinder(p[best], n[best])
    mask, _ = mask_for(f)
    if mask.sum() < 6:
        raise ValueError("unstable cylindrical consensus")
    f = fit_cylinder(p[mask], n[mask])
    d = residual(f)
    f.update(inliers=mask, coverage=float(mask.mean()), rms=float(np.sqrt(np.mean(d[mask] ** 2))),
             max_error=float(d[mask].max()), rejected=int((~mask).sum()))
    return f


def analyze_cylinder_coverage(points, fit):
    """Start and sweep of the part of the turn the samples cover; suggests a full
    turn without ever closing an open shape on its own."""
    q = np.asarray(points, float) - fit["center"]
    angles = np.sort(np.mod(np.arctan2(q @ fit["v"], q @ fit["u"]), 2 * np.pi))
    if len(angles) < 3:
        raise ValueError("insufficient angular samples")
    angles = angles[np.r_[True, np.diff(angles) > 1e-7]]
    if len(angles) > 1 and angles[0] + 2 * np.pi - angles[-1] < 1e-7:
        angles = angles[:-1]
    if len(angles) < 3:
        raise ValueError("insufficient angular variation")
    gaps = np.diff(np.r_[angles, angles[0] + 2 * np.pi])
    largest = int(np.argmax(gaps))
    spacing = float(np.median(gaps))
    return dict(start=float(angles[(largest + 1) % len(angles)]), sweep=float(2 * np.pi - gaps[largest]),
                complete_candidate=bool(len(angles) >= 6 and gaps[largest] <= 1.6 * spacing),
                largest_gap=float(gaps[largest]), sample_spacing=spacing)


def fit_circle(points):
    """Circle in its own best plane (the rim of a hole or of a boss top)."""
    p = np.asarray(points, float)
    c, n, plane_rms = fit_plane(p)
    u, v = basis(n)
    q = p - c
    x, y = q @ u, q @ v
    sol, _, rank, _ = np.linalg.lstsq(np.column_stack((2 * x, 2 * y, np.ones(len(x)))), x * x + y * y, rcond=None)
    if rank < 3:
        raise ValueError("degenerate rim")
    a, b, k = sol
    r2 = k + a * a + b * b
    if r2 <= 0:
        raise ValueError("invalid radius")
    r = np.sqrt(r2)
    err = np.hypot(x - a, y - b) - r
    return dict(center=c + a * u + b * v, normal=n, u=u, v=v, radius=float(r),
                rms=float(np.sqrt(np.mean(err ** 2) + plane_rms ** 2)))


def plane_intersection(a, b):
    n, m = unit(a["normal"]), unit(b["normal"])
    d = unit(np.cross(n, m))
    mat = np.stack((n, m, d))
    anchor = (a["center"] + b["center"]) / 2
    rhs = np.array([n @ (a["center"] - anchor), m @ (b["center"] - anchor), 0])
    return anchor + np.linalg.solve(mat, rhs), d


# ------------------------------------------------------------------ regions (lazy)
def grow_region(seed, neighbours, normal, max_angle=18., reference_angle=180., limit=15000, accept=None):
    """Connected faces, local AND seed normal constraints (plasma_retopo grow_region).
    `accept(normal)` adds a constraint of the caller (Circle on a side: the
    normal stays across the view axis). Breadth first: nearest faces first."""
    local = np.cos(np.deg2rad(max_angle))
    ref = np.cos(np.deg2rad(reference_angle))
    n0 = unit(normal(seed))
    norms = {seed: n0}
    seen, queue = {seed}, [seed]
    for i in queue:
        ni = norms[i]
        for j in neighbours(i):
            if j in seen:
                continue
            nj = norms.get(j)
            if nj is None:
                try:
                    nj = norms[j] = unit(normal(j))
                except ValueError:
                    seen.add(j)
                    continue
            if ni @ nj >= local and n0 @ nj >= ref and (accept is None or accept(nj)):
                if len(seen) >= limit:
                    return queue
                seen.add(j)
                queue.append(j)
    return queue


def grow_planar_region(seed, neighbours, normal, center, max_angle=18., max_distance=.05, limit=15000):
    """Connected faces with a seed-plane constraint, against curved drift
    (plasma_retopo grow_planar_region)."""
    if max_distance <= 0:
        raise ValueError("positive distance required")
    threshold = np.cos(np.deg2rad(max_angle))
    n0 = unit(normal(seed))
    c0 = np.asarray(center(seed), float)
    seen, queue = {seed}, [seed]
    for i in queue:
        for j in neighbours(i):
            if j in seen:
                continue
            seen.add(j)
            try:
                nj = unit(normal(j))
            except ValueError:
                continue
            if n0 @ nj >= threshold and abs((np.asarray(center(j), float) - c0) @ n0) <= max_distance:
                if len(queue) >= limit:
                    return queue
                queue.append(j)
    return queue
