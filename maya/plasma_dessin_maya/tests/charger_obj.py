"""Charge un scan OBJ (v / f, polygones triangulés en éventail) en
TriangleSurface, pour rejouer les essais hors Maya sur un vrai scan."""


def load_obj(path, scale=1.0):
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    from plasma_dessin.core.surface import TriangleSurface
    verts, tris = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("v "):
                x, y, z = (float(c) for c in line.split()[1:4])
                verts.append((x * scale, y * scale, z * scale))
            elif line.startswith("f "):
                idx = []
                for tok in line.split()[1:]:
                    i = int(tok.split("/")[0])
                    idx.append(i - 1 if i > 0 else len(verts) + i)
                tris += [(idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1)]
    return TriangleSurface(verts, tris, cells=128)
