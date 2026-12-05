"""Scan de test « engrenage épais » : 12 dents trapézoïdales, alésage central,
épaisseur, petits chanfreins sur les arêtes, bruit de scan.

Y : axe de l'engrenage (dessus à Y = THICK, dessous à Y = 0). Unités : cm.
Le profil des dents est exactement le polygone dessiné par gear_pts : on peut
donc le retracer avec un Tracé, comme un artiste qui suit la silhouette.
python scan_engrenage.py <racine> <fichier.obj>   -> exporte le scan en OBJ
"""
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from banc_formes import gear_pts  # noqa: E402

TEETH, R_ROOT, R_TIP = 12, 5.2, 6.6
BORE = 2.2
THICK = 1.6
CHAMFER = 0.12


def outline():
    return gear_pts(TEETH, R_ROOT, R_TIP)


def radius_at(theta, poly=None):
    """Distance du centre au contour du polygone dans la direction theta."""
    poly = poly or outline()
    d = (math.cos(theta), math.sin(theta))
    best = None
    for a, b in zip(poly, poly[1:] + poly[:1]):
        e = (b[0] - a[0], b[1] - a[1])
        den = d[0] * e[1] - d[1] * e[0]
        if abs(den) < 1e-12:
            continue
        t = (a[0] * e[1] - a[1] * e[0]) / den
        u = (a[0] * d[1] - a[1] * d[0]) / den
        if t > 0 and -1e-9 <= u <= 1 + 1e-9 and (best is None or t < best):
            best = t
    return best


def _profile(R):
    """Section (r, y) fermée : alésage, dessus, chanfrein, flanc, chanfrein, dessous."""
    c, T, rb = CHAMFER, THICK, BORE
    pts = []

    def seg(a, b, n):
        for k in range(n):
            t = k / float(n)
            pts.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    seg((rb, 0.0), (rb, T), 8)
    seg((rb, T), (R - c, T), 16)
    seg((R - c, T), (R, T - c), 2)
    seg((R, T - c), (R, c), 8)
    seg((R, c), (R - c, 0.0), 2)
    seg((R - c, 0.0), (rb, 0.0), 16)
    return pts


def build(seed=11, noise=0.012, cols=600):
    rnd = random.Random(seed)
    poly = outline()
    rows = None
    verts = []
    for j in range(cols):
        th = 2 * math.pi * j / cols
        prof = _profile(radius_at(th, poly))
        rows = len(prof)
        for r, y in prof:
            r += rnd.uniform(-noise, noise)
            y += rnd.uniform(-noise, noise)
            verts.append((r * math.cos(th), y, r * math.sin(th)))
    tris = []
    for j in range(cols):
        j2 = (j + 1) % cols
        for i in range(rows):
            i2 = (i + 1) % rows
            a, b = j * rows + i, j * rows + i2
            c, d = j2 * rows + i, j2 * rows + i2
            tris += [(a, c, d), (a, d, b)]
    return verts, tris


_SURF = None


def surface():
    global _SURF
    if _SURF is None:
        from plasma_dessin.core.surface import TriangleSurface
        v, t = build()
        _SURF = TriangleSurface(v, t)
    return _SURF


def write_obj(path):
    v, t = build()
    with open(path, "w") as f:
        f.write("# Scan de test engrenage epais (PLASMA, procedural)\n")
        for p in v:
            f.write("v %.5f %.5f %.5f\n" % p)
        for a, b, c in t:
            f.write("f %d %d %d\n" % (a + 1, b + 1, c + 1))


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])
    v, t = build()
    print(len(v), "sommets,", len(t), "triangles")
    if len(sys.argv) > 2:
        write_obj(sys.argv[2])
        print(sys.argv[2])
