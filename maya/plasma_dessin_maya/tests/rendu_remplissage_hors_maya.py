"""Rendus du remplissage en quads (hors Maya) : python rendu_remplissage_hors_maya.py <racine> <dossier_sortie>"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
OUT = sys.argv[2]
from PySide6 import QtCore, QtGui, QtWidgets
app = QtWidgets.QApplication([])
from plasma_dessin.core import fill, geometry as geo

W, H, SC = 900, 560, 40.0
OX, OY = W / 2, H / 2 - 10
ACCENT = QtGui.QColor.fromRgbF(0.39, 0.89, 0.69)
SAND = QtGui.QColor.fromRgbF(0.95, 0.75, 0.45)
WIRE = QtGui.QColor(70, 150, 230)
FACE = QtGui.QColor(70, 150, 230, 45)
GUIDE = QtGui.QColor.fromRgbF(0.67, 0.55, 1.0)
TRANS = QtGui.QColor(242, 191, 115, 110)  # quads des transitions 3 vers 1

def px(p): return QtCore.QPointF(OX + p[0] * SC, OY + p[1] * SC)

def render(name, caption, comps, rings=0):
    img = QtGui.QImage(W, H + 34, QtGui.QImage.Format_ARGB32); img.fill(QtGui.QColor(68, 68, 68))
    g = QtGui.QPainter(img); g.setRenderHint(QtGui.QPainter.Antialiasing)
    g.setPen(QtGui.QPen(QtGui.QColor(85, 85, 85), 1))
    for i in range(-20, 21):
        g.drawLine(px((i, -20)), px((i, 20))); g.drawLine(px((-20, i)), px((20, i)))
    res = fill.fill_components(comps, rings=rings)
    marked = set(res.info.get("transition_faces", ()))
    for k, f in enumerate(res.faces):
        poly = QtGui.QPolygonF([px(res.vertices[i]) for i in f])
        g.setPen(QtGui.QPen(WIRE, 1.2)); g.setBrush(TRANS if k in marked else FACE); g.drawPolygon(poly)
    for c in comps:
        guide = fill.is_guide(c)
        col = GUIDE if guide else ACCENT
        pen = QtGui.QPen(col, 2.5)
        if guide:
            pen.setStyle(QtCore.Qt.DashLine)
        g.setPen(pen); g.setBrush(QtCore.Qt.NoBrush)
        poly = QtGui.QPolygonF([px(p) for p in c["points"]])
        g.drawPolygon(poly) if c["closed"] else g.drawPolyline(poly)
        if guide:
            continue
        for p in c["points"]:
            g.setPen(QtCore.Qt.NoPen); g.setBrush(col); g.drawEllipse(px(p), 3, 3)
    q = res.info
    f = g.font(); f.setPointSize(10); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 22, "PLASMA  ·  Remplissage en quads")
    if q.get("guides"):
        k = len(q["guides"])
        g.setPen(GUIDE); g.drawText(260, 22, "%d ligne%s guide%s" % (k, "s" * (k > 1), "s" * (k > 1)))
        g.setPen(QtGui.QColor(235, 235, 235))
    if q.get("transitions"):
        g.setPen(SAND); g.drawText(420, 22, "%d transitions 3 vers 1 (quads sable)" % q["transitions"])
        g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 40, "%d quads  ·  %d points par boucle  ·  %d anneau%s  ·  angle min %.0f°  ·  %d retourné(s)"
               % (q["quads"], res.loop_points, res.rings, "x" if res.rings > 1 else "", q["min_angle"], q["flipped"]))
    g.fillRect(0, H, W, 34, QtGui.QColor(27, 32, 39)); g.setPen(QtGui.QColor(200, 205, 210))
    g.drawText(QtCore.QRectF(12, H, W - 24, 34), QtCore.Qt.AlignVCenter, caption + "   (rendu hors Maya)")
    g.end(); path = os.path.join(OUT, name); assert img.save(path); print(path)

def square(c, h, w=None):
    w = w or h
    return [(c[0] - w, c[1] - h), (c[0] + w, c[1] - h), (c[0] + w, c[1] + h), (c[0] - w, c[1] + h)]

def comp(i, kind, pts): return {"id": i, "type": kind, "closed": True, "points": pts}

render("10-remplissage-carre-cercle-20.png", "10. Carré + cercle 20 segments au centre",
       [comp("a", "trace", square((0, 0), 5)), comp("b", "circle", geo.circle_points((0, 0), 2.5, 0.0, 20))])
render("11-remplissage-carre-cercle-16-anneaux4.png", "11. Carré + cercle 16 segments, 4 anneaux imposés",
       [comp("a", "trace", square((0, 0), 5)), comp("b", "circle", geo.circle_points((0, 0), 2.0, 0.3, 16))], rings=4)
render("12-remplissage-cercle-decentre.png", "12. Cercle 24 segments décentré dans le carré",
       [comp("a", "trace", square((0, 0), 5)), comp("b", "circle", geo.circle_points((1.6, -1.2), 1.8, 0.0, 24))])
render("13-remplissage-rectangle-cercle.png", "13. Rectangle + cercle 32 segments",
       [comp("a", "trace", square((0, 0), 4, 8)), comp("b", "circle", geo.circle_points((0, 0), 2.4, 0.0, 32))])

# Engrenages avec trou central
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import banc_formes as B  # noqa: E402
SC = 36.0
OY = H / 2 + 10
_render = render


def render_mode(name, caption, comps, respect):
    orig = fill.fill_components
    fill.fill_components = lambda c, rings=0: orig(c, rings=rings, respect_segments=respect)
    try:
        _render(name, caption, comps)
    finally:
        fill.fill_components = orig


render_mode("14-engrenage-12-dents-trou-60.png", "14. Engrenage 12 dents + trou rond 60 segments (Respecter les segments : oui)",
            [B.poly("o", B.gear_pts(12, 5.2, 6.6)), B.circle("i", (0, 0), 2.2, 60)], True)
render_mode("15-engrenage-dents-arrondies.png", "15. Engrenage 10 dents arrondies (bevel 3) + trou rond (Respecter les segments : non)",
            [B.beveled("o", B.gear_pts(10, 5.0, 6.6), 0.4, 3), B.circle("i", (0, 0), 2.0, 40)], False)

# Lignes guides (violet pointillé) : elles orientent les arêtes sans être des bords
import banc_guides as BG  # noqa: E402
SC = 40.0
OY = H / 2 - 10
cases = {name: (b, gd) for name, b, gd in BG.CASES}
b, gd = cases["Carré + cercle 20, 4 diagonales"]
render_mode("16-guides-diagonales.png", "16. Lignes guides : 4 diagonales imposent des rayons d'arêtes (Respecter : oui)", b + gd, True)
b, gd = cases["Carré + cercle 16, boucle guide arrondie"]
render_mode("17-guide-boucle-arrondie.png", "17. Ligne guide fermée : une boucle d'arêtes passe du carré au rond (Respecter : oui)", b + gd, True)
b, gd = cases["Carré + cercle 20, 4 guides courbes"]
render_mode("18-guides-courbes.png", "18. 4 lignes guides courbes : les arêtes tournent avec elles (Respecter : non)", b + gd, False)

# Bevels : tous leurs segments gardés, transitions 3 vers 1 vers un cercle moins segmenté
SC = 34.0
OY = H / 2 - 10
render_mode("24-bevel-6-segments-cercle-16.png", "24. Bevel 6 segments (28 points) + cercle 16 : tous les points gardés, 6 transitions 3 vers 1 (Respecter : oui)",
            [B.beveled("o", B.rect_pts((0, 0), 6, 4.5), 1.8, 6, "rect"), B.circle("i", (0, 0), 2.2, 16)], True)
render_mode("25-bevel-3-segments-cercle-12.png", "25. Bevel 3 segments (16 points) + cercle 12 : 2 transitions (Respecter : oui)",
            [B.beveled("o", B.rect_pts((0, 0), 5, 5), 1.5, 3, "rect"), B.circle("i", (0, 0), 2.2, 12)], True)
render_mode("26-bevel-mode-non.png", "26. Même bevel 6 segments, Respecter : non : les 28 points du bevel restent, le cercle s'aligne",
            [B.beveled("o", B.rect_pts((0, 0), 6, 4.5), 1.8, 6, "rect"), B.circle("i", (0, 0), 2.2, 16)], False)
