"""Essai d'assemblage sur un scan d'engrenage épais (hors Maya).

python essai_engrenage.py <racine> [<dossier_sortie>]

Ce que ferait l'artiste dans Maya :
  1. Projection Dessus (+Y) : Tracé du contour des dents, cercle du moyeu,
     cercle de l'alésage, puis Remplir -> 2 parties soudées (couronne + moyeu).
  2. Projection Dessous (-Y) : mêmes formes (accroche sur les points du
     dessus), puis Remplir.
  3. Sélection des deux remplissages, Raccorder -> flanc des dents et alésage.
Résultat attendu : un seul maillage fermé (étanche), uniquement des quads,
qui flotte au-dessus du scan sans jamais passer dedans.
"""
import math
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None

from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, _Voxels, _sub, _dot  # noqa: E402
import scan_engrenage as SG  # noqa: E402

OFFSET = 0.08


def circle(i, r, n):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points((0.0, 0.0), r, 0.0, n),
            "data": {"center": [0.0, 0.0], "radius": r, "phase": 0.0, "segments": n}}


def trace(i, pts):
    return {"id": i, "type": "trace", "closed": True, "points": [tuple(p) for p in pts], "data": {}}


def drawing(hub_segments=60, bore_segments=30, inset=0.995):
    """Ce que l'artiste trace (vue de dessus) : il suit la silhouette des dents
    à l'œil, un poil à l'intérieur ; le cercle de l'alésage un poil à l'extérieur."""
    gear = [(x * inset, z * inset) for x, z in SG.outline()]
    return [trace("dents", gear), circle("moyeu", 3.4, hub_segments),
            circle("alesage", SG.BORE * 1.01, bore_segments)]


def face(axis, comps, respect=True):
    """Remplit une face (toutes ses parties) et la relève sur le scan."""
    lf = Lifter(SG.surface(), offset=OFFSET, frame=Frame(axis))
    res = assembly.fill_regions(comps, respect_segments=respect)
    v3 = lf.lift_all(res.vertices)
    faces = fill.faces_y_up(res)
    if lf.frame.uv_cross_w() > 0:
        faces = [tuple(reversed(f)) for f in faces]
    return res, v3, faces, lf.missing(res.vertices)


def assemble(respect=True, hub_segments=60, bore_segments=30):
    comps = drawing(hub_segments, bore_segments)
    top, v_top, f_top, miss_top = face("+Y", comps, respect)
    bot, v_bot, f_bot, miss_bot = face("-Y", comps, respect)
    # Les deux remplissages sélectionnés ensemble (Maya : la sélection).
    verts = list(v_top) + list(v_bot)
    k = len(v_top)
    faces = list(f_top) + [tuple(i + k for i in f) for f in f_bot]
    parts = ["dessus"] * len(f_top) + ["dessous"] * len(f_bot)
    verts, faces, info = assembly.connect_loops(verts, faces, surface=SG.surface(), offset=OFFSET)
    parts += ["raccord"] * info["band_quads"]
    # Région du dessus de chaque face (couronne / moyeu), pour le rendu.
    return {"comps": comps, "top": top, "bottom": bot, "verts": verts, "faces": faces, "parts": parts,
            "band": info, "missing": miss_top + miss_bot, "report": assembly.mesh_report(verts, faces),
            "clear": clearance_report(verts, faces), "respect": respect}


# ------------------------------------------------------------ contrôle sur le scan
def _closest_on_tri(p, a, b, c):
    """Point le plus proche de p sur le triangle abc (Ericson)."""
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return a
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1 / (d1 - d3)
        return tuple(a[i] + ab[i] * v for i in range(3))
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2 / (d2 - d6)
        return tuple(a[i] + ac[i] * w for i in range(3))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return tuple(b[i] + (c[i] - b[i]) * w for i in range(3))
    den = 1.0 / (va + vb + vc)
    v, w = vb * den, vc * den
    return tuple(a[i] + ab[i] * v + ac[i] * w for i in range(3))


def scan_distance(p, reach=0.6):
    s = SG.surface()
    vox = getattr(s, "_voxels", None) or _Voxels(s)
    s._voxels = vox
    lo = tuple(x - reach for x in p)
    hi = tuple(x + reach for x in p)
    best = None
    for n in vox.near(lo, hi):
        a, b, c = (s.v[i] for i in s.t[n])
        q = _closest_on_tri(p, a, b, c)
        d = math.sqrt(sum((p[i] - q[i]) ** 2 for i in range(3)))
        if best is None or d < best:
            best = d
    return reach if best is None else best


def inside_solid(p):
    """Sûrement dans la matière (cœur de l'engrenage, chanfreins et bruit exclus)."""
    r = math.hypot(p[0], p[2])
    m = SG.CHAMFER + 0.03
    if not (m < p[1] < SG.THICK - m) or r < SG.BORE + 0.03:
        return False
    return r < SG.radius_at(math.atan2(p[2], p[0])) - m


def clearance_report(verts, faces):
    used = sorted(set(i for f in faces for i in f))
    ds = [scan_distance(verts[i]) for i in used]
    edges = set()
    for f in faces:
        for k in range(4):
            a, b = f[k], f[(k + 1) % 4]
            edges.add((min(a, b), max(a, b)))
    inside_v = sum(1 for i in used if inside_solid(verts[i]))
    inside_e = 0
    for a, b in edges:
        for t in (0.25, 0.5, 0.75):
            q = tuple(verts[a][i] * (1 - t) + verts[b][i] * t for i in range(3))
            if inside_solid(q):
                inside_e += 1
                break
    return {"min": min(ds), "max": max(ds), "mean": sum(ds) / len(ds),
            "inside_vertices": inside_v, "inside_edges": inside_e}


def summary(r):
    rep, cl, band = r["report"], r["clear"], r["band"]
    return ("%d quads (%d faces non quads) · %d sommets · arêtes de bord libre : %d · non manifold : %d · "
            "orientation incohérente : %d · Euler V-E+F = %d (0 attendu : anneau fermé) · %d pièce(s) · "
            "angle min %.0f° · bandes : %s · distance au scan %.3f à %.3f (moyenne %.3f, décalage %.2f) · "
            "sommets dans la matière : %d · arêtes qui la traversent : %d · sommets hors scan : %d"
            % (rep["quads"], rep["faces"] - rep["quads"], rep["vertices"], rep["border_edges"],
               rep["nonmanifold_edges"], rep["inconsistent_edges"], rep["euler"], rep["pieces"],
               rep["min_angle"], ", ".join("%d pts x %d" % (b["points"], b["segments"]) for b in band["bands"]),
               cl["min"], cl["max"], cl["mean"], OFFSET, cl["inside_vertices"], cl["inside_edges"],
               r["missing"] + band["missing"]))


# ------------------------------------------------------------ rendu hors Maya
def _n(a):
    l = math.sqrt(sum(x * x for x in a)) or 1.0
    return tuple(x / l for x in a)


def _c(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


class Cam:
    def __init__(self, forward, up, cx, cy, scale):
        self.f = _n(forward)
        self.r = _n(_c(self.f, up))
        self.u = _c(self.r, self.f)
        self.cx, self.cy, self.s = cx, cy, scale

    def px(self, p, QtCore):
        return QtCore.QPointF(self.cx + self.s * _dot(p, self.r), self.cy - self.s * _dot(p, self.u))

    def depth(self, p):
        return _dot(p, self.f)


COLORS = {"dessus": (99, 226, 176), "dessous": (90, 170, 235), "raccord": (242, 190, 115)}


def draw(g, cam, r, QtCore, QtGui, scan=True, mesh=True, alpha=225):
    light = _n((0.4, 0.9, 0.3))
    s = SG.surface()
    polys = []
    if scan:
        for k, (a, b, c) in enumerate(s.t):
            n = s.normals[k]
            P = (s.v[a], s.v[b], s.v[c])
            if _dot(n, cam.f) > 0:
                continue
            sh = max(0.15, abs(_dot(n, light)))
            col = QtGui.QColor(int(70 + 120 * sh), int(68 + 118 * sh), int(64 + 112 * sh))
            polys.append((sum(cam.depth(p) for p in P) / 3.0, [cam.px(p, QtCore) for p in P], col, None))
    if mesh:
        v = r["verts"]
        for f, part in zip(r["faces"], r["parts"]):
            P = [v[i] for i in f]
            n = _n(_c(_sub(P[2], P[0]), _sub(P[3], P[1])))
            if _dot(n, cam.f) > 0:
                continue
            sh = 0.55 + 0.45 * abs(_dot(n, light))
            base = COLORS[part]
            col = QtGui.QColor(int(base[0] * sh), int(base[1] * sh), int(base[2] * sh), alpha)
            # Le maillage fermé enveloppe le scan : il est toujours devant lui.
            polys.append((sum(cam.depth(p) for p in P) / 4.0 - 1e6, [cam.px(p, QtCore) for p in P], col,
                          QtGui.QColor(20, 30, 30)))
    polys.sort(key=lambda x: -x[0])
    for _, q, col, edge in polys:
        g.setPen(QtGui.QPen(edge, 0.9) if edge is not None else QtGui.QPen(col, 0.6))
        g.setBrush(col)
        g.drawPolygon(QtGui.QPolygonF(q))


def draw_2d(g, res, box, QtCore, QtGui, comps):
    x0, y0, w, h = box
    sc = min(w, h) / 14.6
    cx, cy = x0 + w / 2, y0 + h / 2

    def px(p):
        return QtCore.QPointF(cx + p[0] * sc, cy + p[1] * sc)
    parts = res.info.get("parts")
    g.setPen(QtGui.QPen(QtGui.QColor(70, 150, 230), 1.0))
    g.setBrush(QtGui.QColor(70, 150, 230, 60))
    for f in res.faces:
        g.drawPolygon(QtGui.QPolygonF([px(res.vertices[i]) for i in f]))
    for c in comps:
        g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2.0))
        g.setBrush(QtCore.Qt.NoBrush)
        g.drawPolygon(QtGui.QPolygonF([px(p) for p in c["points"]]))
    return parts


def sheet(results, path):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    W, H = 1600, 1240
    img = QtGui.QImage(W, H, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(27, 32, 39))
    g = QtGui.QPainter(img)
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font()
    r = results[0]
    f.setPointSize(13); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 28, "Engrenage épais en plusieurs parties raccordées · scan de test bruité (31 200 sommets) · "
                       "décalage %.2f cm · RENDUS HORS MAYA" % OFFSET)
    f.setPointSize(10); g.setFont(f)
    views = [
        ((10, 44, 780, 560), Cam((-0.9, -1.0, -1.3), (0, 1, 0), 0, 0, 44), True, True,
         "3/4 dessus : maillage (vert dessus, sable raccords) sur le scan gris"),
        ((800, 44, 790, 560), Cam((-0.8, 1.0, -1.2), (0, 1, 0), 0, 0, 44), True, True,
         "3/4 dessous : face du dessous (bleu) raccordée par le flanc et l'alésage"),
        ((10, 614, 520, 420), Cam((-0.9, -0.75, -1.3), (0, 1, 0), 0, 0, 30), False, True,
         "Maillage seul (sans le scan)"),
        ((1070, 614, 520, 420), Cam((-0.35, -0.55, -1.0), (0, 1, 0), 0, 0, 105), True, True,
         "Zoom sur une dent (maillage semi-transparent sur le scan)"),
    ]
    for (bx, by, bw, bh), cam, scan, mesh, label in views:
        g.fillRect(bx, by, bw, bh, QtGui.QColor(68, 68, 68))
        g.setClipRect(bx, by, bw, bh)
        focus = (0.0, SG.THICK / 2, 0.0) if cam.s < 100 else (0.0, SG.THICK / 2, 5.6)
        cam.cx = bx + bw / 2 - cam.s * _dot(focus, cam.r)
        cam.cy = by + bh / 2 + cam.s * _dot(focus, cam.u)
        draw(g, cam, r, QtCore, QtGui, scan=scan, mesh=mesh, alpha=150 if cam.s > 100 else 225)
        g.setClipping(False)
        g.setPen(QtGui.QColor(235, 235, 235))
        g.drawText(bx + 8, by + 18, label)
    # Dessin vu de dessus (2D) : les 3 boucles et les 2 parties soudées.
    bx, by, bw, bh = 540, 614, 520, 420
    g.fillRect(bx, by, bw, bh, QtGui.QColor(36, 42, 50))
    g.setClipRect(bx, by, bw, bh)
    draw_2d(g, r["top"], (bx, by + 10, bw, bh - 10), QtCore, QtGui, r["comps"])
    g.setClipping(False)
    g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(bx + 8, by + 18, "Dessin vu de dessus : dents + moyeu + alésage = 2 parties soudées")
    y = 1056
    for res in results:
        g.setPen(QtGui.QColor(235, 235, 235))
        f.setBold(True); g.setFont(f)
        g.drawText(20, y, res["title"])
        f.setBold(False); g.setFont(f)
        ok = res["report"]["watertight"] and not res["clear"]["inside_vertices"] and not res["clear"]["inside_edges"]
        g.setPen(QtGui.QColor(200, 205, 210) if ok else QtGui.QColor(255, 160, 96))
        g.drawText(QtCore.QRectF(20, y + 6, W - 40, 52), QtCore.Qt.TextWordWrap, summary(res))
        y += 64
    g.end()
    assert img.save(path)
    print(path)


CASES = [
    ("A. Respecter les segments : oui (moyeu 60, alésage 30)", dict(respect=True, hub_segments=60, bore_segments=30)),
    ("B. Respecter les segments : non (densité libre)", dict(respect=False, hub_segments=60, bore_segments=30)),
]


if __name__ == "__main__":
    results = []
    for title, kw in CASES:
        r = assemble(**kw)
        r["title"] = title
        results.append(r)
        print(title)
        print("   ", summary(r))
    if OUT:
        sheet(results, os.path.join(OUT, "27-engrenage-epais-assemblage.png"))
