"""Relax du Fill (v0.41.2).

Romain, 7 déc 2026 13 h 59, deux maillages côte à côte : « La topo produite est
bien, il manquerait juste un Relax comme à droite ». Le Fill donne des quads
tassés au centre et étirés au bord (un lissage laplacien n'y change rien : le
maillage l'est déjà). Ici chaque sommet libre va vers le centre des faces qui
l'entourent, pondéré par leur aire : une grande face attire, une petite
repousse ; les tailles s'égalisent, les connexions ne changent pas. Le bord et
les traits dessinés à l'intérieur restent en place ; une face qui se
retournerait fait reculer le relax.
"""
import math

from .fill import is_guide, signed_area


def _on_lines(verts, components, tol, keep=0.0):
    """Indices of the vertices on a drawn line (outline, interior line, guide),
    or within `keep` of one (holding loops)."""
    segs = []
    for c in components:
        pts = [tuple(p) for p in c.get("points") or ()]
        n = len(pts)
        if n < 2:
            continue
        for i in range(n if c.get("closed") else n - 1):
            segs.append((pts[i], pts[(i + 1) % n]))
    reach = max(tol, keep)
    lens = sorted(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in segs)
    cell = max(reach * 4.0, lens[len(lens) // 2] if lens else 0.0, 1e-9)
    grid = {}
    for s, (a, b) in enumerate(segs):
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        for i in range(int(math.floor((x0 - reach) / cell)), int(math.floor((x1 + reach) / cell)) + 1):
            for j in range(int(math.floor((y0 - reach) / cell)), int(math.floor((y1 + reach) / cell)) + 1):
                grid.setdefault((i, j), []).append(s)
    out = set()
    for k, v in enumerate(verts):
        for s in grid.get((int(math.floor(v[0] / cell)), int(math.floor(v[1] / cell))), ()):
            a, b = segs[s]
            dx, dy = b[0] - a[0], b[1] - a[1]
            ll = dx * dx + dy * dy
            t = 0.0 if ll <= 1e-30 else max(0.0, min(1.0, ((v[0] - a[0]) * dx + (v[1] - a[1]) * dy) / ll))
            if math.hypot(a[0] + dx * t - v[0], a[1] + dy * t - v[1]) <= reach:
                out.add(k)
                break
    return out


def _border(faces):
    count = {}
    for f in faces:
        for k in range(len(f)):
            e = frozenset((f[k], f[(k + 1) % len(f)]))
            count[e] = count.get(e, 0) + 1
    out = set()
    for e, c in count.items():
        if c == 1:
            out |= e
    return out


def relax(verts, faces, components=(), support=0.0, iters=100, alpha=0.8):
    """Vertices relaxed (2D), same order; faces unchanged."""
    verts = [tuple(v) for v in verts]
    if not verts or not faces:
        return verts
    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    size = max(max(xs) - min(xs), max(ys) - min(ys), 1e-9)
    fixed = _border(faces) | _on_lines(verts, components, 1e-6 * size, keep=1.5 * float(support or 0.0))
    around = [[] for _ in verts]
    for fi, f in enumerate(faces):
        for i in f:
            around[i].append(fi)
    free = [i for i in range(len(verts)) if i not in fixed and around[i]]
    if not free:
        return verts
    sign = [1.0 if signed_area([verts[i] for i in f]) >= 0 else -1.0 for f in faces]
    pts = list(verts)
    tol = 1e-5 * size
    for _ in range(iters):
        area = [abs(signed_area([pts[i] for i in f])) for f in faces]
        cen = [(sum(pts[i][0] for i in f) / len(f), sum(pts[i][1] for i in f) / len(f)) for f in faces]
        new = list(pts)
        moved = 0.0
        for i in free:
            w = sum(area[fi] for fi in around[i])
            if w <= 1e-30:
                continue
            tx = sum(area[fi] * cen[fi][0] for fi in around[i]) / w
            ty = sum(area[fi] * cen[fi][1] for fi in around[i]) / w
            q = (pts[i][0] + alpha * (tx - pts[i][0]), pts[i][1] + alpha * (ty - pts[i][1]))
            moved = max(moved, abs(q[0] - pts[i][0]) + abs(q[1] - pts[i][1]))
            new[i] = q
        pts = new
        if moved < tol:
            break

    def flips(p):
        return sum(1 for f, sg in zip(faces, sign) if signed_area([p[i] for i in f]) * sg <= 0)
    if flips(pts) <= flips(verts):
        return pts
    # a face turned over: back off toward the mesh as it was
    for t in (0.5, 0.25, 0.1):
        mix = [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for a, b in zip(verts, pts)]
        if flips(mix) <= flips(verts):
            return mix
    return verts
