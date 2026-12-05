"""Banc d'essai des lignes guides (hors Maya).

python banc_guides.py <racine> <dossier_sortie>   -> planche PNG + tableau texte
Pour chaque cas : sans guide | guides, respecter OUI | guides, respecter NON.
"""
import math, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None
from plasma_dessin.core import fill  # noqa: E402
from banc_formes import circle, poly, rect, beveled, rect_pts, gear_pts  # noqa: E402


def guide(i, pts, closed=False, kind="segment"):
    return {"id": i, "type": kind, "closed": closed, "points": [tuple(p) for p in pts],
            "data": {"role": "guide"}}


def as_guide(comp):
    comp = dict(comp)
    comp["data"] = dict(comp.get("data") or {}, role="guide")
    return comp


def diag(r_in):
    k = r_in / 2 ** 0.5
    return [guide("d%d" % n, [(sx * 5, sz * 5), (sx * k, sz * k)])
            for n, (sx, sz) in enumerate([(1, 1), (-1, 1), (-1, -1), (1, -1)])]


def swirl(count, r_in, turn=1.0):
    """Guides courbes en tourbillon : du milieu de chaque côté vers le cercle."""
    out = []
    for n in range(count):
        a = 2 * math.pi * n / count
        ca, sa = math.cos(a), math.sin(a)
        rot = lambda p: (p[0] * ca - p[1] * sa, p[0] * sa + p[1] * ca)  # noqa: E731
        p0, p2 = (5.0, 0.0), (r_in * math.cos(turn), r_in * math.sin(turn))
        p1 = (3.6, 2.4)
        pts = [rot(((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
                    (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]))
               for t in [k / 12.0 for k in range(13)]]
        out.append(guide("t%d" % n, pts, kind="freehand"))
    return out


CASES = [
    ("Carré + cercle 20, 4 diagonales", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 2.5, 20)], diag(2.5)),
    ("Carré + cercle 16, boucle guide ronde", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 2.0, 16)],
     [as_guide(circle("g", (0, 0), 3.4, 16))]),
    ("Carré + cercle 16, boucle guide arrondie", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 1.8, 16)],
     [as_guide(beveled("g", rect_pts((0, 0), 3.6, 3.6), 1.8, 4, "rect"))]),
    ("Rectangle + cercle 32, 2 guides", [rect("o", (0, 0), 8, 4), circle("i", (0, 0), 2.4, 32)],
     [guide("a", [(0, -4), (0, -2.4)]), guide("b", [(0, 4), (0, 2.4)])]),
    ("Carré + cercle 20, 4 guides courbes", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 2.0, 20)],
     swirl(4, 2.0)),
    ("L concave + cercle 16, guide au coin", [poly("o", [(-6, -5), (6, -5), (6, 0), (0, 0), (0, 5), (-6, 5)]),
                                             circle("i", (-3, -2.2), 1.6, 16)],
     [guide("c", [(0, 0), (-1.87, -1.07)])]),
    ("Engrenage 12 + trou 60, boucle guide", [poly("o", gear_pts(12, 5.2, 6.6)), circle("i", (0, 0), 2.2, 60)],
     [as_guide(circle("g", (0, 0), 4.3, 60))]),
    ("Guide qui ne touche pas le cercle", [rect("o", (0, 0), 5, 5), circle("i", (0, 0), 2.5, 20)],
     [guide("x", [(4, 4), (3.2, 3.2)])]),
]


def _run(comps, respect):
    try:
        r = fill.fill_components(comps, respect_segments=respect)
        q = r.info
        return r, "%d quads  N=%d  anneaux %s  min %.1f°  écart %.1f°" % (
            q["quads"], r.loop_points, "+".join(str(b) for b in q.get("bands", [r.rings])),
            q["min_angle"], q["mean_dev"])
    except fill.FillError as e:
        return None, "REFUSÉ : %s" % e


def run():
    rows = []
    for name, borders, guides in CASES:
        rows.append((name, borders, guides, [
            ("sans guide (non)",) + _run(borders, False),
            ("guides, respecter OUI",) + _run(borders + guides, True),
            ("guides, respecter NON",) + _run(borders + guides, False)]))
    return rows


def sheet(rows, path):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    cw, ch = 380, 370
    img = QtGui.QImage(3 * cw, len(rows) * ch + 40, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(27, 32, 39))
    g = QtGui.QPainter(img)
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font()
    f.setPointSize(13)
    g.setFont(f)
    g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 28, "Lignes guides : bords en vert, guides en violet pointillé   (rendus hors Maya)")
    for ri, (name, borders, guides, cols) in enumerate(rows):
        for ci, (label, r, txt) in enumerate(cols):
            x0, y0 = ci * cw, 40 + ri * ch
            g.fillRect(x0 + 4, y0 + 4, cw - 8, ch - 8, QtGui.QColor(62, 62, 62))
            sc = 21.0

            def px(p):
                return QtCore.QPointF(x0 + cw / 2 + p[0] * sc, y0 + 185 + p[1] * sc)
            if r is not None:
                g.setPen(QtGui.QPen(QtGui.QColor(70, 150, 230), 1))
                g.setBrush(QtGui.QColor(70, 150, 230, 45))
                for fc in r.faces:
                    g.drawPolygon(QtGui.QPolygonF([px(r.vertices[i]) for i in fc]))
            g.setBrush(QtCore.Qt.NoBrush)
            g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2))
            for c in borders:
                g.drawPolygon(QtGui.QPolygonF([px(p) for p in c["points"]]))
            if ci:
                pen = QtGui.QPen(QtGui.QColor(170, 140, 255), 2.5)
                pen.setStyle(QtCore.Qt.DashLine)
                g.setPen(pen)
                for c in guides:
                    poly_ = QtGui.QPolygonF([px(p) for p in c["points"]])
                    (g.drawPolygon if c["closed"] else g.drawPolyline)(poly_)
            f.setPointSize(10)
            f.setBold(True)
            g.setFont(f)
            g.setPen(QtGui.QColor(235, 235, 235))
            g.drawText(x0 + 14, y0 + 24, name if ci == 0 else "")
            f.setBold(False)
            f.setPointSize(9)
            g.setFont(f)
            g.setPen(QtGui.QColor(170, 140, 255) if ci else QtGui.QColor(160, 165, 170))
            g.drawText(x0 + 14, y0 + 42, label)
            f.setPointSize(8)
            g.setFont(f)
            g.setPen(QtGui.QColor(255, 160, 96) if r is None else QtGui.QColor(200, 205, 210))
            g.drawText(QtCore.QRectF(x0 + 14, y0 + ch - 46, cw - 28, 40), QtCore.Qt.TextWordWrap, txt)
    g.end()
    assert img.save(path)
    print(path)


if __name__ == "__main__":
    rows = run()
    for name, _, _, cols in rows:
        print(name)
        for label, _, txt in cols:
            print("   %-24s %s" % (label, txt))
    if OUT:
        sheet(rows, os.path.join(OUT, "22-banc-lignes-guides.png"))
