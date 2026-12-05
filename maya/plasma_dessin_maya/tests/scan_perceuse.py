"""Scan de test « type perceuse » : maillage procédural fermé par pièces,
bruité comme un scan (pas de topologie propre, petites irrégularités).

X : vers l'avant (mèche), Y : haut, Z : côté. Unités : cm.
python scan_perceuse.py <racine> <fichier.obj>   -> exporte le scan en OBJ
"""
import math
import random
import sys


def _sgnpow(v, e):
    return math.copysign(abs(v) ** e, v)


class _Mesh:
    def __init__(self):
        self.v, self.t = [], []

    def grid(self, rows, cols, fn, close_cols=True):
        """Grille (rows + 1) x cols de sommets fn(i/rows, j/cols), refermée en j."""
        base = len(self.v)
        for i in range(rows + 1):
            for j in range(cols):
                self.v.append(fn(i / rows, j / cols))
        for i in range(rows):
            for j in range(cols if close_cols else cols - 1):
                a = base + i * cols + j
                b = base + i * cols + (j + 1) % cols
                c, d = a + cols, b + cols
                self.t += [(a, b, d), (a, d, c)]


def body_radius(x):
    """Rayons (y, z) du carter moteur le long de X (arrière arrondi)."""
    x0, x1 = -9.0, 5.0
    t = (x - x0) / (x1 - x0)
    ry, rz = 3.0 - 0.6 * t, 2.6 - 0.4 * t
    rear = min(1.0, (x - x0) / 2.2)
    k = math.sqrt(max(0.0, 1 - (1 - rear) ** 2))
    return ry * k, rz * k


def build(seed=7, noise=0.015):
    rnd = random.Random(seed)
    m = _Mesh()

    # Carter moteur : tube superelliptique, arrière en dôme, fentes d'aération.
    def body(s, a):
        x = -9.0 + 14.0 * s
        ry, rz = body_radius(x)
        th = 2 * math.pi * a
        cy, sz = math.cos(th), math.sin(th)
        y = ry * _sgnpow(cy, 0.8)
        z = rz * _sgnpow(sz, 0.8)
        # fentes : creux de 0,15 sur les flancs, entre x = -7 et -4,5
        if -7.0 < x < -4.5 and abs(y) < 1.2 and (x * 3) % 1.0 < 0.45:
            z *= 1 - 0.15 / max(rz, 1e-6)
        return (x, y, z)
    m.grid(120, 64, body)
    # Face avant du carter (anneau autour du mandrin).
    def body_front(s, a):
        th = 2 * math.pi * a
        ry, rz = body_radius(5.0)
        y = ry * _sgnpow(math.cos(th), 0.8) * (1 - s) + 1.6 * math.cos(th) * s
        z = rz * _sgnpow(math.sin(th), 0.8) * (1 - s) + 1.6 * math.sin(th) * s
        return (5.0, y, z)
    m.grid(6, 64, body_front)
    # Mandrin : cylindre strié, puis face avant.
    def chuck(s, a):
        x = 5.0 + 4.0 * s
        th = 2 * math.pi * a
        r = (1.6 - 0.4 * s) * (1 + 0.04 * math.cos(12 * th))
        return (x, r * math.cos(th), r * math.sin(th))
    m.grid(40, 48, chuck)
    def chuck_face(s, a):
        th = 2 * math.pi * a
        r = 1.2 * (1 - s) + 0.28 * s
        return (9.0 + 0.25 * s * (1 - s) * 4 * 0.2, r * math.cos(th), r * math.sin(th))
    m.grid(10, 48, chuck_face)
    # Mèche hélicoïdale (goujures).
    def bit(s, a):
        x = 9.0 + 6.0 * s
        th = 2 * math.pi * a
        r = 0.3 * (1 - 0.25 * max(0.0, math.cos(2 * th + 6 * x)))
        return (x, r * math.cos(th), r * math.sin(th))
    m.grid(30, 16, bit)
    # Poignée : tube elliptique le long d'un chemin incliné.
    p0, p1 = (-2.0, -1.0), (-3.6, -11.5)
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L = math.hypot(dx, dy)
    nx, ny = -dy / L, dx / L
    def handle(s, a):
        cx, cy = p0[0] + dx * s, p0[1] + dy * s
        th = 2 * math.pi * a
        bulge = 1 + 0.08 * math.sin(math.pi * s)
        r1, r2 = 1.8 * bulge, 1.5 * bulge
        u, w = r1 * _sgnpow(math.cos(th), 0.85), r2 * _sgnpow(math.sin(th), 0.85)
        return (cx + nx * u, cy + ny * u, w)
    m.grid(50, 40, handle)
    # Batterie : superellipsoïde (bloc arrondi).
    def battery(s, a):
        ph = -math.pi / 2 + math.pi * s
        th = 2 * math.pi * a
        e = 0.3
        cx, cy, cz = -3.0, -13.0, 0.0
        x = 4.6 * _sgnpow(math.cos(ph), e) * _sgnpow(math.cos(th), e)
        z = 3.2 * _sgnpow(math.cos(ph), e) * _sgnpow(math.sin(th), e)
        y = 2.0 * _sgnpow(math.sin(ph), e)
        return (cx + x, cy + y, cz + z)
    m.grid(40, 48, battery)
    # Gâchette.
    def trigger(s, a):
        ph = -math.pi / 2 + math.pi * s
        th = 2 * math.pi * a
        e = 0.6
        return (0.0 + 0.6 * _sgnpow(math.cos(ph), e) * _sgnpow(math.cos(th), e),
                -3.6 + 1.1 * _sgnpow(math.sin(ph), e),
                0.55 * _sgnpow(math.cos(ph), e) * _sgnpow(math.sin(th), e))
    m.grid(16, 16, trigger)

    # Bruit de scan.
    verts = [(x + rnd.uniform(-noise, noise), y + rnd.uniform(-noise, noise), z + rnd.uniform(-noise, noise))
             for x, y, z in m.v]
    return verts, m.t


def surface():
    sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else "..")
    from plasma_dessin.core.surface import TriangleSurface
    v, t = build()
    return TriangleSurface(v, t, cells=96)


def write_obj(path):
    v, t = build()
    with open(path, "w") as f:
        f.write("# Scan de test PLASMA type perceuse (procédural, bruité). Unités : cm\n")
        for p in v:
            f.write("v %.5f %.5f %.5f\n" % p)
        for a, b, c in t:
            f.write("f %d %d %d\n" % (a + 1, b + 1, c + 1))
    return len(v), len(t)


if __name__ == "__main__":
    print(write_obj(sys.argv[2]))
