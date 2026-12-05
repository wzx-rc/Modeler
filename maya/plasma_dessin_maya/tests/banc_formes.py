"""Banc d'essai du remplissage sur des formes variées (hors Maya).

python banc_formes.py <racine> <dossier_sortie>   -> planches PNG + tableau texte
"""
import math, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
OUT = sys.argv[2] if len(sys.argv) > 2 else None
from plasma_dessin.core import fill, geometry as geo


def circle(i, c, r, n, ph=0.0):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, ph, n),
            "data": {"center": list(c), "radius": r, "phase": ph, "segments": n}}


def poly(i, pts, kind="trace"):
    return {"id": i, "type": kind, "closed": True, "points": [tuple(p) for p in pts]}


def rect(i, c, w, h):
    return poly(i, [(c[0] - w, c[1] - h), (c[0] + w, c[1] - h), (c[0] + w, c[1] + h), (c[0] - w, c[1] + h)], "rect")


def ngon(i, c, r, n, ph=0.0):
    return poly(i, geo.circle_points(c, r, ph, n))


def beveled(i, corners, radius, segments, kind="trace"):
    """Contour dont les coins vifs reçoivent un bevel (comme le fait l'outil)."""
    corners = [tuple(p) for p in corners]
    pts = geo.fillet_polygon(corners, radius, segments, corners=fill.find_corners(corners))
    return {"id": i, "type": kind, "closed": True, "points": pts,
            "data": {"corners": [list(p) for p in corners],
                     "bevel": {"radius": radius, "segments": segments}}}


def rect_pts(c, w, h):
    return [(c[0] - w, c[1] - h), (c[0] + w, c[1] - h), (c[0] + w, c[1] + h), (c[0] - w, c[1] + h)]


def gear_pts(teeth, r_root, r_tip, c=(0.0, 0.0)):
    """Engrenage à dents trapézoïdales : 5 points par dent."""
    pts = []
    step = 2 * math.pi / teeth
    for k in range(teeth):
        a0 = k * step
        for frac, r in ((0.0, r_root), (0.2, r_root), (0.35, r_tip), (0.65, r_tip), (0.8, r_root)):
            a = a0 + frac * step
            pts.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return pts


SHAPES = [
    ("Carré + cercle 20", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 2.5, 20)]),
    ("Carré + cercle décentré 24", [rect("o", (0, 0), 5, 5), circle("i", (1.6, -1.2), 1.8, 24)]),
    ("Rectangle + cercle 32", [rect("o", (0, 0), 8, 4), circle("i", (0, 0), 2.4, 32)]),
    ("Cercle 24 + cercle 12", [circle("o", (0, 0), 5, 24), circle("i", (0, 0), 2.0, 12)]),
    ("Cercle 24 + cercle 24 décentré", [circle("o", (0, 0), 5, 24), circle("i", (1.2, 0.8), 2.0, 24)]),
    ("Cercle + carré intérieur", [circle("o", (0, 0), 5, 24), rect("i", (0, 0), 1.8, 1.8)]),
    ("Hexagone + cercle 18", [ngon("o", (0, 0), 5.5, 6, 0.0), circle("i", (0, 0), 2.2, 18)]),
    ("Triangle + cercle 15", [ngon("o", (0, 0.8), 6.5, 3, -math.pi / 2), circle("i", (0, 1.6), 1.6, 15)]),
    ("Losange + cercle 16", [ngon("o", (0, 0), 6, 4, 0.0), circle("i", (0, 0), 2.0, 16)]),
    ("L concave + cercle 16", [poly("o", [(-6, -5), (6, -5), (6, 0), (0, 0), (0, 5), (-6, 5)]),
                               circle("i", (-3, -2.2), 1.6, 16)]),
    ("Contour libre + cercle 20", [poly("o", [(-6, -3), (-2, -5.5), (3, -4.8), (6.5, -1.5), (5.5, 3),
                                              (1.5, 5.2), (-3.5, 4.6), (-6.4, 1.2)]),
                                   circle("i", (0.2, 0), 2.2, 20)]),
    ("Carré + cercle près du bord", [rect("o", (0, 0), 5, 5), circle("i", (2.2, 0), 2.3, 20)]),
    ("Rectangle + rectangle décalé", [rect("o", (0, 0), 8, 4.5), rect("i", (2.5, -0.5), 2.0, 1.5)]),
    ("Carré + cercle 6 (grossier)", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 2.5, 6)]),
    # --- bevels
    ("Rectangle bevel 4 + cercle 24", [beveled("o", rect_pts((0, 0), 6, 4.5), 1.5, 4, "rect"),
                                       circle("i", (0, 0), 2.2, 24)]),
    ("Carré chanfreiné + cercle 16", [beveled("o", rect_pts((0, 0), 5, 5), 1.4, 1, "rect"),
                                      circle("i", (0, 0), 2.3, 16)]),
    ("Carré très arrondi + cercle 32", [beveled("o", rect_pts((0, 0), 5, 5), 3.5, 6, "rect"),
                                        circle("i", (0.8, 0.5), 2.0, 32)]),
    ("Rectangle + rectangle arrondi", [rect("o", (0, 0), 7.5, 5),
                                       beveled("i", rect_pts((0, 0), 3, 1.8), 0.9, 3, "rect")]),
    # --- engrenages
    ("Engrenage 12 dents + trou 48", [poly("o", gear_pts(12, 5.2, 6.6)), circle("i", (0, 0), 2.2, 48)]),
    ("Engrenage 12 dents + trou 60", [poly("o", gear_pts(12, 5.2, 6.6)), circle("i", (0, 0), 2.2, 60)]),
    ("Engrenage 8 dents chanfreinées + trou 64", [beveled("o", gear_pts(8, 4.8, 6.6), 0.35, 1),
                                                  circle("i", (0, 0), 2.0, 64)]),
    ("Engrenage 10 dents arrondies + trou 40", [beveled("o", gear_pts(10, 5.0, 6.6), 0.4, 3),
                                                circle("i", (0, 0), 2.0, 40)]),
]


def run(respect):
    rows = []
    for name, comps in SHAPES:
        try:
            r = fill.fill_components(comps, respect_segments=respect)
            q = r.info
            rows.append((name, r, "%3d quads  N=%2d  R=%d  min %4.1f°  écart moy %4.1f°  (blend %.1f, lissage %d)"
                         % (q["quads"], r.loop_points, r.rings, q["min_angle"], q["mean_dev"],
                            q["blend"], q["smooth"])))
        except fill.FillError as e:
            rows.append((name, None, "REFUSÉ : %s" % e))
    return rows


def sheet(rows, title, path):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    cols, cw, ch = 4, 440, 420
    nrows = (len(rows) + cols - 1) // cols
    img = QtGui.QImage(cols * cw, nrows * ch + 40, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(27, 32, 39))
    g = QtGui.QPainter(img); g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font(); f.setPointSize(13); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 28, title + "   (rendus hors Maya)")
    comps_by = dict(SHAPES)
    for k, (name, r, txt) in enumerate(rows):
        x0, y0 = (k % cols) * cw, 40 + (k // cols) * ch
        g.fillRect(x0 + 4, y0 + 4, cw - 8, ch - 8, QtGui.QColor(62, 62, 62))
        sc = 24.0
        def px(p): return QtCore.QPointF(x0 + cw / 2 + p[0] * sc, y0 + 205 + p[1] * sc)
        if r is not None:
            for fc in r.faces:
                g.setPen(QtGui.QPen(QtGui.QColor(70, 150, 230), 1)); g.setBrush(QtGui.QColor(70, 150, 230, 45))
                g.drawPolygon(QtGui.QPolygonF([px(r.vertices[i]) for i in fc]))
        for c in comps_by[name]:
            g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2)); g.setBrush(QtCore.Qt.NoBrush)
            g.drawPolygon(QtGui.QPolygonF([px(p) for p in c["points"]]))
        f.setPointSize(10); f.setBold(True); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
        g.drawText(x0 + 14, y0 + 24, name)
        f.setBold(False); f.setPointSize(8); g.setFont(f)
        g.setPen(QtGui.QColor(255, 160, 96) if r is None else QtGui.QColor(200, 205, 210))
        g.drawText(QtCore.QRectF(x0 + 14, y0 + ch - 50, cw - 28, 40), QtCore.Qt.TextWordWrap, txt)
    g.end(); assert img.save(path); print(path)


if __name__ == "__main__":
    for respect, label, fname in ((True, "Respecter les segments : OUI", "20-banc-respect-oui.png"),
                                  (False, "Respecter les segments : NON", "21-banc-respect-non.png")):
        rows = run(respect)
        print("==", label)
        for name, _, txt in rows:
            print("  %-32s %s" % (name, txt))
        if OUT:
            sheet(rows, label, os.path.join(OUT, fname))
