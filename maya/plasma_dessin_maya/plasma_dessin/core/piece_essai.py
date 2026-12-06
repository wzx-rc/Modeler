"""Test piece with known answers for the one-click fits (Circle, Arc, Bevel),
dense and slightly noisy like a scan. Used by the Maya bench (made into a
mesh there) and by the tests off Maya (TriangleSurface), with the same clicks.

Three shells in one mesh, seen from the top (+Y):
- a round boss R = 6, height 4, with a blind hole r = 2.5 whose floor is at y = 1;
- a corner of two flat sides at 90 deg, their edge vertical at (20, *, -20);
- a cylinder R = 3 lying along Z at (-20, 3, 0), clicked from the top: refused,
  the answer is to look from the front.
"""
import math
import random

BOSS_R, HOLE_R, BOSS_H, FLOOR_Y = 6.0, 2.5, 4.0, 1.0
CORNER = (20.0, -20.0)          # (x, z) of the vertical edge
LYING = (-20.0, 3.0, 0.0)       # center of the lying cylinder
LYING_R, LYING_HALF = 3.0, 5.0

DOWN = (0.0, -1.0, 0.0)

# name, tool, rays (one per click), expectation
CLICKS = [
    ("circle_hole_floor", "circle", [((0.6, 30.0, 0.4), DOWN)], {"radius": HOLE_R}),
    ("circle_boss_top", "circle", [((4.2, 30.0, 0.5), DOWN)], {"radius": BOSS_R}),
    ("circle_boss_side", "circle", [((30.0, 2.0, 0.7), (-1.0, 0.0, 0.0))], {"radius": BOSS_R}),
    ("arc_boss_side", "arc", [((30.0, 2.0, 0.7), (-1.0, 0.0, 0.0))], {"radius": BOSS_R}),
    ("bevel_corner", "bevel", [((50.0, 2.5, CORNER[1] - 4.0), (-1.0, 0.0, 0.0)),
                               ((CORNER[0] - 4.0, 2.5, 10.0), (0.0, 0.0, -1.0))], {"angle": 90.0}),
    ("circle_lying_cylinder", "circle", [((LYING[0] + 0.4, 30.0, 1.0), DOWN)], {"refused": "Front (+Z)"}),
]


def _grid(rows, outward, verts, tris):
    """Rows of points (same count each) joined by two triangles per cell, wound
    so the first cell's normal agrees with `outward(point)`."""
    base = len(verts)
    m = len(rows[0])
    for r in rows:
        verts.extend(r)
    cells = []
    for k in range(len(rows) - 1):
        for i in range(m - 1):
            a, b = base + k * m + i, base + k * m + i + 1
            c, d = base + (k + 1) * m + i + 1, base + (k + 1) * m + i
            cells += [(a, b, c), (a, c, d)]
    _orient(cells, verts, outward, tris)


def _ring_grid(rings, outward, verts, tris, center=None):
    """Closed rings (same count) joined in a tube; optional fan to a center."""
    base = len(verts)
    n = len(rings[0])
    for r in rings:
        verts.extend(r)
    cells = []
    for k in range(len(rings) - 1):
        for i in range(n):
            j = (i + 1) % n
            a, b, c, d = base + k * n + i, base + k * n + j, base + (k + 1) * n + j, base + (k + 1) * n + i
            cells += [(a, b, c), (a, c, d)]
    if center is not None:
        verts.append(center)
        ci = len(verts) - 1
        last = base + (len(rings) - 1) * n
        cells += [(last + i, last + (i + 1) % n, ci) for i in range(n)]
    _orient(cells, verts, outward, tris)


def _normal(t, verts):
    a, b, c = (verts[i] for i in t)
    u = [b[k] - a[k] for k in range(3)]
    v = [c[k] - a[k] for k in range(3)]
    return (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])


def _orient(cells, verts, outward, tris):
    t = cells[0]
    n = _normal(t, verts)
    p = verts[t[0]]
    o = outward(p)
    if n[0] * o[0] + n[1] * o[1] + n[2] * o[2] < 0:
        cells = [(a, c, b) for a, b, c in cells]
    tris.extend(cells)


def build(n=256, noise=0.0015, seed=5):
    """(vertices, triangles): the three shells, ~70 000 triangles for n = 256.
    noise: relative jitter of the radii and of the flat sides (a scan)."""
    rnd = random.Random(seed)

    def j(x):
        return x * (1.0 + rnd.uniform(-noise, noise))

    verts, tris = [], []

    # Boss with a blind hole: outer wall up, top inward, hole wall down, floor.
    def ring(r, y):
        return [(j(r) * math.cos(2 * math.pi * i / n), y, j(r) * math.sin(2 * math.pi * i / n))
                for i in range(n)]
    rings = [ring(BOSS_R, BOSS_H * k / 16.0) for k in range(17)]
    rings += [ring(BOSS_R + (HOLE_R - BOSS_R) * k / 10.0, BOSS_H) for k in range(1, 11)]
    rings += [ring(HOLE_R, BOSS_H + (FLOOR_Y - BOSS_H) * k / 12.0) for k in range(1, 13)]
    rings += [ring(HOLE_R * (1.0 - k / 9.0), FLOOR_Y) for k in range(1, 9)]
    _ring_grid(rings, lambda p: (p[0], 0.0, p[2]), verts, tris, center=(0.0, FLOOR_Y, 0.0))

    # Corner: side A faces +X (x = CORNER x), side B faces +Z (z = CORNER z).
    cx, cz = CORNER
    cols = 48
    path = [(cx, cz - 8.0 + 8.0 * i / cols) for i in range(cols)]
    path += [(cx - 8.0 * i / cols, cz) for i in range(cols + 1)]
    rows = []
    for k in range(25):
        y = 5.0 * k / 24.0
        row = []
        for x, z in path:
            if abs(x - cx) < 1e-9 and abs(z - cz) < 1e-9:
                row.append((x, y, z))
            elif abs(x - cx) < 1e-9:
                row.append((x + rnd.uniform(-noise, noise) * 6.0, y, z))
            else:
                row.append((x, y, z + rnd.uniform(-noise, noise) * 6.0))
        rows.append(row)
    _grid(rows, lambda p: (1.0, 0.0, 0.0), verts, tris)

    # Cylinder lying along Z.
    lx, ly, lz = LYING
    tube = []
    for k in range(21):
        z = lz - LYING_HALF + 2.0 * LYING_HALF * k / 20.0
        tube.append([(lx + j(LYING_R) * math.cos(2 * math.pi * i / 128), ly + j(LYING_R) * math.sin(2 * math.pi * i / 128), z)
                     for i in range(128)])
    _ring_grid(tube, lambda p: (p[0] - lx, p[1] - ly, 0.0), verts, tris)
    return verts, tris


def check(name, expect, ok, message, radius=None):
    """(passed, detail) for one click of CLICKS."""
    if "refused" in expect:
        # Since 0.30 a refused fit starts the shape by hand: the reason stays in the message.
        msg = message or ""
        return (expect["refused"] in msg and (not ok or "by hand" in msg)), message
    if not ok:
        return False, message
    if "radius" in expect:
        if radius is None:
            return False, "no radius"
        err = abs(radius - expect["radius"]) / expect["radius"]
        return err <= 0.02, "radius %.3f (expected %.3f, %.1f %%)" % (radius, expect["radius"], 100 * err)
    if "angle" in expect:
        import re
        m = re.search(r"corner (\d+(?:\.\d+)?) deg", message or "")
        if not m:
            return False, message
        a = float(m.group(1))
        return abs(a - expect["angle"]) <= 3.0, "corner %.0f deg (expected %.0f)" % (a, expect["angle"])
    return ok, message
