"""Icônes dessinées de PLASMA : outils de la palette, nœuds de dessin et groupe
de rangement dans l'Outliner. Un seul tracé par forme, à n'importe quelle
taille : la palette le peint en direct, `tools/faire_icones.py` en fait des PNG."""
from .qt import QtCore, QtGui

GREEN = "#63e2b0"
VIOLET = "#ab8cff"
SAND = "#f2bf73"
KINDS = ("segment", "freehand", "trace", "rect", "circle", "arc", "bevel", "path", "fillet")


def paint(g, kind, w, h, color=GREEN):
    """Dessine l'icône `kind` dans le rectangle (0, 0, w, h) du QPainter g.
    Le tracé est fait sur une grille 30 x 22, mise à l'échelle."""
    g.save()
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    s = min(w / 30.0, h / 22.0)
    g.translate((w - 30.0 * s) / 2.0, (h - 22.0 * s) / 2.0)
    g.scale(s, s)
    pen = QtGui.QPen(QtGui.QColor(color), 1.8)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    g.setPen(pen)
    g.setBrush(QtCore.Qt.NoBrush)
    dots, sand = [], []

    def lines(pts):
        for a, b in zip(pts, pts[1:]):
            g.drawLine(QtCore.QPointF(*a), QtCore.QPointF(*b))

    if kind == "segment":
        lines([(4, 17), (26, 5)])
        dots = [(4, 17), (15, 11), (26, 5)]
    elif kind == "freehand":
        path = QtGui.QPainterPath(QtCore.QPointF(3, 15))
        path.cubicTo(8, 2, 13, 22, 18, 10)
        path.cubicTo(21, 4, 25, 8, 27, 6)
        g.drawPath(path)
    elif kind == "trace":
        pts = [(4, 17), (10, 5), (19, 14), (26, 4)]
        lines(pts)
        dots = pts
    elif kind == "rect":
        g.drawRoundedRect(QtCore.QRectF(5, 4, 20, 14), 4, 4)
    elif kind == "circle":
        g.drawEllipse(QtCore.QPointF(15, 11), 8, 8)
        dots = [(23, 11), (15, 3), (7, 11), (15, 19)]
    elif kind == "arc":
        path = QtGui.QPainterPath(QtCore.QPointF(4, 18))
        path.quadTo(15, -4, 26, 18)
        g.drawPath(path)
        dots = [(4, 18), (26, 18)]
        sand = [(15, 7)]
    elif kind == "bevel":
        path = QtGui.QPainterPath(QtCore.QPointF(4, 18))
        path.lineTo(16, 18)
        path.quadTo(25, 18, 25, 9)
        path.lineTo(25, 3)
        g.drawPath(path)
        dots = [(4, 18), (25, 3)]
        sand = [(22, 15)]
    elif kind == "path":
        pts = [(4, 16), (11, 6), (20, 6), (26, 16)]
        lines(pts + [pts[0]])
        dots = pts
    elif kind == "fillet":
        # Un coin vif en pointillés, son arrondi en trait plein, le point visé en sable.
        dash = QtGui.QPen(QtGui.QColor(color), 1.2, QtCore.Qt.DotLine)
        g.setPen(dash)
        lines([(14, 18), (25, 18), (25, 10)])
        g.setPen(pen)
        path = QtGui.QPainterPath(QtCore.QPointF(4, 18))
        path.lineTo(14, 18)
        path.quadTo(25, 18, 25, 8)
        path.lineTo(25, 3)
        g.drawPath(path)
        sand = [(25, 18)]
    elif kind == "group":
        # Espace de rangement : un dossier avec un trait de dessin dedans.
        g.drawRoundedRect(QtCore.QRectF(4, 6, 22, 13), 2.5, 2.5)
        lines([(4, 6), (6, 3), (13, 3), (15, 6)])
        thin = QtGui.QPen(QtGui.QColor(color), 1.4)
        thin.setCapStyle(QtCore.Qt.RoundCap)
        g.setPen(thin)
        path = QtGui.QPainterPath(QtCore.QPointF(8, 15))
        path.cubicTo(12, 8, 16, 18, 22, 10)
        g.drawPath(path)
    elif kind == "straighten":
        # Redresser : une ligne tremblée devient une droite.
        thin = QtGui.QPen(QtGui.QColor(color), 1.2, QtCore.Qt.DotLine)
        g.setPen(thin)
        path = QtGui.QPainterPath(QtCore.QPointF(4, 8))
        path.cubicTo(9, 3, 13, 12, 17, 6)
        path.cubicTo(20, 3, 23, 10, 26, 7)
        g.drawPath(path)
        g.setPen(pen)
        lines([(4, 16), (26, 16)])
        dots = [(4, 16), (15, 16), (26, 16)]
    g.setPen(QtCore.Qt.NoPen)
    g.setBrush(QtGui.QColor(color))
    for x, y in dots:
        g.drawEllipse(QtCore.QPointF(x, y), 1.8, 1.8)
    g.setBrush(QtGui.QColor(SAND))
    for x, y in sand:
        g.drawEllipse(QtCore.QPointF(x, y), 2.2, 2.2)
    g.restore()


def pixmap(kind, w=30, h=22, color=GREEN):
    pm = QtGui.QPixmap(w, h)
    pm.fill(QtCore.Qt.transparent)
    g = QtGui.QPainter(pm)
    paint(g, kind, w, h, color)
    g.end()
    return pm


def icon(kind, color=GREEN):
    return QtGui.QIcon(pixmap(kind, 30, 22, color))
