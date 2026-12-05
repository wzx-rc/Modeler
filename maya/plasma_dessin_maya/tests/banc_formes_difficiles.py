"""Banc du Fill sur des formes difficiles (v0.20.4, Romain 5 déc 2026 21 h 15 :
« Tu as fait des tests de Fill sous différents paths ? Avec Bevel, forme étoile,
grand path tordu etc ? »). Passe par assembly.fill_regions, comme le bouton Fill.

python tests/banc_formes_difficiles.py <racine> <dossier_sortie>  -> planches PNG + tableau
"""
import math
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None
from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402
from plasma_dessin.core import classic as cl  # noqa: E402


def circle(i, c, r, n, ph=0.0):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, ph, n),
            "data": {"center": list(c), "radius": r, "phase": ph, "segments": n}}


def poly(i, pts, kind="trace"):
    return {"id": i, "type": kind, "closed": True, "points": [tuple(p) for p in pts]}


def rect_pts(c, w, h):
    return [(c[0] - w, c[1] - h), (c[0] + w, c[1] - h), (c[0] + w, c[1] + h), (c[0] - w, c[1] + h)]


def beveled(i, corners, radius, segments, kind="trace"):
    corners = [tuple(p) for p in corners]
    pts = geo.fillet_polygon(corners, radius, segments, corners=fill.find_corners(corners))
    return {"id": i, "type": kind, "closed": True, "points": pts,
            "data": {"corners": [list(p) for p in corners], "bevel": {"radius": radius, "segments": segments}}}


def star_pts(n, r_out, r_in, c=(0.0, 0.0), ph=-math.pi / 2):
    pts = []
    for k in range(2 * n):
        r = r_out if k % 2 == 0 else r_in
        a = ph + math.pi * k / n
        pts.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return pts


def offset_closed(pts, d):
    """Contour décalé vers l'intérieur de d (sommets sur les bissectrices)."""
    n = len(pts)
    area = fill.signed_area(pts)
    s = 1.0 if area > 0 else -1.0
    out = []
    for k in range(n):
        a, b, c = pts[k - 1], pts[k], pts[(k + 1) % n]
        n1 = (-(b[1] - a[1]), b[0] - a[0])
        n2 = (-(c[1] - b[1]), c[0] - b[0])
        l1, l2 = math.hypot(*n1) or 1.0, math.hypot(*n2) or 1.0
        m = (n1[0] / l1 + n2[0] / l2, n1[1] / l1 + n2[1] / l2)
        lm = math.hypot(*m) or 1.0
        cosh = max(0.3, (m[0] / lm * n1[0] / l1 + m[1] / lm * n1[1] / l1))
        out.append((b[0] + s * d * m[0] / lm / cosh, b[1] + s * d * m[1] / lm / cosh))
    return out


def band_pts(center_line, half):
    """Contour fermé d'une bande d'épaisseur 2*half le long d'une ligne."""
    left, right = [], []
    for k, p in enumerate(center_line):
        a = center_line[max(0, k - 1)]
        b = center_line[min(len(center_line) - 1, k + 1)]
        t = (b[0] - a[0], b[1] - a[1])
        lt = math.hypot(*t) or 1.0
        nx, ny = -t[1] / lt, t[0] / lt
        left.append((p[0] + nx * half, p[1] + ny * half))
        right.append((p[0] - nx * half, p[1] - ny * half))
    return left + right[::-1]


def snake(n=48, length=13.0, amp=2.5, waves=1.0):
    return [(-length / 2 + length * k / (n - 1),
             amp * math.sin(2 * math.pi * waves * k / (n - 1))) for k in range(n)]


def classic_blob(i, ctrl, mode=cl.SMOOTH):
    """Contour Classic fermé comme l'outil l'enregistre : 8 points par portion en Curve."""
    pts3 = [(x, 0.0, y) for x, y in ctrl]
    out = []
    n = len(pts3)
    for a in range(n):
        b = (a + 1) % n
        if mode == cl.LINEAR:
            out.append((pts3[a][0], pts3[a][2]))
            continue
        ctrl4 = cl.span_controls(pts3, a, b, True, set())
        for k in range(cl.SPAN_POINTS):
            q = cl.catmull(*ctrl4, k / float(cl.SPAN_POINTS))
            out.append((q[0], q[2]))
    return {"id": i, "type": "classic", "closed": True, "points": out}


SNAKE = snake()
SHAPES = [
    # --- étoiles
    ("Étoile 5 + cercle 20", [poly("o", star_pts(5, 6.5, 3.0)), circle("i", (0, 0), 1.6, 20)]),
    ("Étoile 5 creuse + cercle 20", [poly("o", star_pts(5, 6.8, 2.2)), circle("i", (0, 0), 1.2, 20)]),
    ("Étoile 5 bevel 3 + cercle 24", [beveled("o", star_pts(5, 6.5, 3.0), 0.6, 3), circle("i", (0, 0), 1.6, 24)]),
    ("Étoile 8 fine + cercle 32", [poly("o", star_pts(8, 6.8, 3.6)), circle("i", (0, 0), 2.0, 32)]),
    ("Étoile 5 + étoile 5 intérieure", [poly("o", star_pts(5, 6.5, 3.0)), poly("i", star_pts(5, 2.6, 1.2))]),
    ("Étoile 6 + hexagone", [poly("o", star_pts(6, 6.5, 3.8)), poly("i", geo.circle_points((0, 0), 2.2, 0.0, 6))]),
    # --- bevels
    ("Croix bevel 3 + carré", [beveled("o", [(-2, -6), (2, -6), (2, -2), (6, -2), (6, 2), (2, 2), (2, 6),
                                             (-2, 6), (-2, 2), (-6, 2), (-6, -2), (-2, -2)], 0.7, 3),
                               poly("i", rect_pts((0, 0), 1.0, 1.0), "rect")]),
    ("Rectangle bevel 8 + cercle 32", [beveled("o", rect_pts((0, 0), 7, 4.5), 2.0, 8, "rect"),
                                       circle("i", (0, 0), 2.0, 32)]),
    ("Bevel fort + cercle décentré", [beveled("o", rect_pts((0, 0), 6, 4), 3.0, 6, "rect"),
                                      circle("i", (2.6, 1.2), 1.4, 24)]),
    # --- grands paths tordus
    ("Grand S + petit cercle", [poly("o", band_pts(SNAKE, 1.0)), circle("i", SNAKE[12], 0.5, 16)]),
    ("Grand S + S intérieur", [poly("o", band_pts(SNAKE, 1.0)), poly("i", band_pts(SNAKE[4:-4], 0.4))]),
    ("U profond + cercle", [poly("o", [(-6, -5), (6, -5), (6, 5), (3, 5), (3, -2), (-3, -2), (-3, 5), (-6, 5)]),
                            circle("i", (0, -3.5), 0.9, 16)]),
    ("Bande 20:1 + fente", [poly("o", rect_pts((0, 0), 10, 0.9), "rect"),
                            beveled("i", rect_pts((0, 0), 8, 0.35), 0.3, 4, "rect")]),
    ("Contour en dents de scie + rectangle", [poly("o", [(-7, -4), (7, -4), (7, 4)] +
                                                   [(7 - 1.75 * k, 4 + (1.2 if k % 2 else 0)) for k in range(1, 8)] +
                                                   [(-7, 4)]),
                                              poly("i", rect_pts((0, 0), 3, 1.5), "rect")]),
    # --- Classic (v0.20)
    ("Classic Curve 6 points + cercle", [classic_blob("o", [(-6, -1), (-2, -5), (4, -4), (6.5, 1), (2, 5), (-4, 4)]),
                                         circle("i", (0, 0), 1.8, 24)]),
    ("Classic Linear 7 points + cercle", [classic_blob("o", [(-6, -2), (-1, -5), (5, -4), (6, 2), (1, 5.5), (-3, 3),
                                                             (-6, 3)], cl.LINEAR), circle("i", (0, 0), 1.8, 20)]),
    ("Classic Curve + cercle contre le bord", [classic_blob("o", [(-6, -1), (-2, -5), (4, -4), (6.5, 1), (2, 5), (-4, 4)]),
                                               circle("i", (3.4, -1.2), 1.7, 20)]),
    # --- emboîtements
    ("3 niveaux : carré > cercle > carré", [poly("o", rect_pts((0, 0), 6.5, 6.5), "rect"), circle("m", (0, 0), 4.2, 24),
                                            poly("i", rect_pts((0, 0), 1.5, 1.5), "rect")]),
    # --- formes seules (v0.20.5 : cœur de quads au centre)
    ("Étoile seule", [poly("o", star_pts(5, 6.5, 3.0))]),
    ("Rectangle seul", [poly("o", rect_pts((0, 0), 7, 4), "rect")]),
    ("Carré tourné seul", [poly("o", [(0, -6), (6, 0), (0, 6), (-6, 0)], "rect")]),
    ("Cercle 24 seul", [circle("o", (0, 0), 5.5, 24)]),
    ("Rectangle bevel 4 seul", [beveled("o", rect_pts((0, 0), 7, 4.5), 1.6, 4, "rect")]),
    ("Croix bevel seule", [beveled("o", [(-2, -6), (2, -6), (2, -2), (6, -2), (6, 2), (2, 2), (2, 6),
                                         (-2, 6), (-2, 2), (-6, 2), (-6, -2), (-2, -2)], 0.7, 3)]),
    ("Classic Curve seul", [classic_blob("o", [(-6, -1), (-2, -5), (4, -4), (6.5, 1), (2, 5), (-4, 4)])]),
    ("L seul", [poly("o", [(-6, -5), (6, -5), (6, 0), (0, 0), (0, 5), (-6, 5)])]),
    ("Étoile 8 fine seule", [poly("o", star_pts(8, 6.8, 3.6))]),
    ("Hexagone seul", [poly("o", geo.circle_points((0, 0), 6, 0.0, 6))]),
    ("Triangle seul", [poly("o", geo.circle_points((0, 1), 6.5, -math.pi / 2, 3))]),
    ("Grand S seul", [poly("o", band_pts(SNAKE, 1.0))]),
    # --- refus attendus (l'outil doit le dire, pas faire un maillage cassé)
    ("Rectangle + 2 cercles", [poly("o", rect_pts((0, 0), 7, 4), "rect"), circle("a", (-3, 0), 1.5, 16),
                               circle("b", (3, 0), 1.5, 16)]),
]


def check(r):
    """Contrôles du maillage : quads seulement, étanche (pas d'arête prise 3 fois), angles."""
    faces = r.faces
    bad = sum(1 for f in faces if len(f) != 4)
    edges = {}
    for f in faces:
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            edges[k] = edges.get(k, 0) + 1
    over = sum(1 for v in edges.values() if v > 2)
    return bad, over


def run(respect=True):
    rows = []
    for name, comps in SHAPES:
        try:
            r = assembly.fill_regions(comps, respect_segments=respect)
            q = r.info
            bad, over = check(r)
            verdict = "OK" if not (bad or over or q.get("flipped") or q.get("outside")) else "DÉFAUT"
            rows.append((name, r, verdict, "%s  %d quads, min %.0f°, %d parties%s%s" % (
                verdict, q["quads"], q.get("min_angle", 0.0), q.get("regions", 1),
                ", %d non-quads" % bad if bad else "", ", %d arêtes x3" % over if over else "")))
        except fill.FillError as e:
            rows.append((name, None, "REFUS", "REFUS : %s" % e))
        except Exception as e:  # noqa: BLE001 - un plantage du calcul est un défaut
            rows.append((name, None, "ERREUR", "ERREUR %s : %s" % (type(e).__name__, e)))
    return rows


def sheet(rows, title, path):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    cols, cw, ch = 4, 440, 400
    nrows = (len(rows) + cols - 1) // cols
    img = QtGui.QImage(cols * cw, nrows * ch + 40, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(27, 32, 39))
    g = QtGui.QPainter(img)
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font()
    f.setPointSize(13)
    g.setFont(f)
    g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 28, title + "   (rendus hors Maya, même calcul que le bouton Fill)")
    comps_by = dict(SHAPES)
    for k, (name, r, verdict, txt) in enumerate(rows):
        x0, y0 = (k % cols) * cw, 40 + (k // cols) * ch
        g.fillRect(x0 + 4, y0 + 4, cw - 8, ch - 8, QtGui.QColor(62, 62, 62))
        sc = 24.0

        def px(p):
            return QtCore.QPointF(x0 + cw / 2 + p[0] * sc, y0 + 200 - p[1] * sc)
        if r is not None:
            for fc in r.faces:
                g.setPen(QtGui.QPen(QtGui.QColor(92, 157, 255), 1))
                g.setBrush(QtGui.QColor(92, 157, 255, 50))
                g.drawPolygon(QtGui.QPolygonF([px(r.vertices[i]) for i in fc]))
        for c in comps_by[name]:
            g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2))
            g.setBrush(QtCore.Qt.NoBrush)
            g.drawPolygon(QtGui.QPolygonF([px(p) for p in c["points"]]))
        f.setPointSize(10)
        f.setBold(True)
        g.setFont(f)
        g.setPen(QtGui.QColor(235, 235, 235))
        g.drawText(x0 + 14, y0 + 24, name)
        f.setBold(False)
        f.setPointSize(8)
        g.setFont(f)
        col = {"OK": QtGui.QColor(140, 230, 160), "REFUS": QtGui.QColor(255, 190, 110)}.get(
            verdict, QtGui.QColor(255, 110, 110))
        g.setPen(col)
        g.drawText(QtCore.QRectF(x0 + 14, y0 + ch - 54, cw - 28, 46), QtCore.Qt.TextWordWrap, txt)
    g.end()
    assert img.save(path)
    print(path)


if __name__ == "__main__":
    for respect, label, fname in ((True, "Fill, formes difficiles (Respect segments : oui)", "40-fill-difficiles.png"),
                                  (False, "Fill, formes difficiles (Respect segments : non)", "41-fill-difficiles-libre.png")):
        rows = run(respect)
        print("==", label)
        for name, _r, _v, txt in rows:
            print("  %-40s %s" % (name, txt))
        if OUT:
            os.makedirs(OUT, exist_ok=True)
            sheet(rows, label, os.path.join(OUT, fname))
