"""Icônes dessinées de PLASMA : outils de la palette, nœuds de dessin et groupe
de rangement dans l'Outliner. Un seul tracé par forme, à n'importe quelle
taille : la palette le peint en direct, `tools/faire_icones.py` en fait des PNG."""
from .qt import QtCore, QtGui

GREEN = "#ff5560"
VIOLET = "#ab8cff"
SAND = "#f2bf73"
BLUE = "#5c9dff"      # polygonal: the meshes PLASMA makes (Fill, Thickness), v0.20.4
# WZX Retopo (Romain, 7 déc 2026 8 h 48 then 9 h 10, from two logos): the
# drawings yellow-green, the meshes blue
APPLE = "#cbcd28"
APPLE_DARK = "#1d1e05"
DRAW = APPLE
PATCH = "#00abee"
KINDS = ("segment", "freehand", "trace", "rect", "circle", "arc", "bevel", "path", "fillet", "classic",
         "bevel_path", "curve", "tube_path")


def paint(g, kind, w, h, color=GREEN, weight=1.0, minimal=False):
    """Dessine l'icône `kind` dans le rectangle (0, 0, w, h) du QPainter g.
    Le tracé est fait sur une grille 30 x 22, mise à l'échelle.
    weight: stroke multiplier (small palette icons use a thicker stroke so it
    stays about 1.4 px once scaled down). minimal: no point dots (small icons)."""
    if kind in ("logo", "group", "container", "logo_retopo"):
        _paint_brand(g, kind, w, h)
        return
    g.save()
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    s = min(w / 30.0, h / 22.0)
    g.translate((w - 30.0 * s) / 2.0, (h - 22.0 * s) / 2.0)
    g.scale(s, s)
    pen = QtGui.QPen(QtGui.QColor(color), 1.8 * weight)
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
    elif kind == "curve":
        # Draw Curve (v0.28.0): a curve through three points, one sand handle pair.
        path = QtGui.QPainterPath(QtCore.QPointF(4, 17))
        path.cubicTo(7, 6, 12, 5, 15, 9)
        path.cubicTo(18, 13, 22, 13, 26, 5)
        g.drawPath(path)
        dots = [(4, 17), (15, 9), (26, 5)]
        dash = QtGui.QPen(QtGui.QColor(SAND), 1.0 * weight, QtCore.Qt.DotLine)
        g.setPen(dash)
        g.drawLine(QtCore.QPointF(11, 5), QtCore.QPointF(19, 13))
        g.setPen(pen)
        sand = [(11, 5), (19, 13)]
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
    elif kind == "classic":
        # Classic (SplitIt-like): a smooth curve through placed points, one sharp corner.
        path = QtGui.QPainterPath(QtCore.QPointF(4, 17))
        path.cubicTo(6, 8, 11, 5, 15, 9)
        path.lineTo(20, 15)
        path.cubicTo(22, 17, 25, 12, 26, 5)
        g.drawPath(path)
        # Its points are what it is about: drawn even on the small palette icon.
        g.setPen(QtCore.Qt.NoPen)
        g.setBrush(QtGui.QColor(color))
        side = 4.2 if minimal else 3.6 * weight
        g.drawRect(QtCore.QRectF(20 - side / 2.0, 15 - side / 2.0, side, side))
        for x, y in ((4, 17), (26, 5)):
            g.drawEllipse(QtCore.QPointF(x, y), 2.3 if minimal else 1.8 * weight, 2.3 if minimal else 1.8 * weight)
        g.setBrush(QtGui.QColor(SAND))
        g.drawEllipse(QtCore.QPointF(15, 9), 2.3 if minimal else 2.2 * weight, 2.3 if minimal else 2.2 * weight)
        g.setPen(pen)
        g.setBrush(QtCore.Qt.NoBrush)
    elif kind == "bevel_path":
        # Bevel Path (v0.26.0): the two edges of a rounding going round a corner,
        # and a mark across where the corner starts.
        for off in (0.0, 5.0):
            path = QtGui.QPainterPath(QtCore.QPointF(3, 19 - off))
            path.lineTo(13 - off * 0.2, 19 - off)
            path.quadTo(22 - off, 19 - off, 22 - off, 10 - off * 0.2)
            path.lineTo(22 - off, 2)
            g.drawPath(path)
        g.setPen(QtGui.QPen(QtGui.QColor(SAND), 1.6 * weight, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        g.drawLine(QtCore.QPointF(12, 12), QtCore.QPointF(13, 20.5))
        g.setPen(pen)
    elif kind == "tube_path":
        # Tube Path (v0.32.0): a bent tube (two walls) with a ring across at each end.
        for off in (0.0, 6.0):
            path = QtGui.QPainterPath(QtCore.QPointF(3, 20 - off))
            path.lineTo(14, 20 - off)
            path.quadTo(23 - off, 20 - off, 23 - off, 11 - off * 0.3)
            path.lineTo(23 - off, 3)
            g.drawPath(path)
        g.setPen(QtGui.QPen(QtGui.QColor(SAND), 1.6 * weight, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        g.drawEllipse(QtCore.QRectF(1.6, 13.4, 3.2, 7.2))
        g.drawEllipse(QtCore.QRectF(16.4, 1.4, 7.2, 3.2))
        g.setPen(pen)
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
    elif kind == "mesh":
        # Polygonal (v0.20.4): a 2 x 2 patch of quads seen in perspective.
        quad = [(3, 16), (17, 20), (27, 7), (13, 3)]
        g.setBrush(QtGui.QColor(color).darker(260))
        g.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in quad]))
        g.setBrush(QtCore.Qt.NoBrush)
        mid = lambda a, b: ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)  # noqa: E731
        lines([mid(quad[0], quad[1]), mid(quad[3], quad[2])])
        lines([mid(quad[0], quad[3]), mid(quad[1], quad[2])])
        dots = quad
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
    if minimal:
        dots = []
    for x, y in dots:
        g.drawEllipse(QtCore.QPointF(x, y), 1.8 * weight, 1.8 * weight)
    g.setBrush(QtGui.QColor(SAND))
    for x, y in sand:
        g.drawEllipse(QtCore.QPointF(x, y), 2.2 * weight, 2.2 * weight)
    g.restore()


DARK = "#2a0d10"


def _force_lines(g, x0, y0, size, color, width):
    """Three flowing 'lines of force' converging to the right (the PLASMA mark)."""
    pen = QtGui.QPen(QtGui.QColor(color), width)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    g.setPen(pen)
    g.setBrush(QtCore.Qt.NoBrush)
    k = size / 24.0
    for dy in (-5.0, 0.0, 5.0):
        path = QtGui.QPainterPath(QtCore.QPointF(x0 + 4 * k, y0 + (14.5 + dy) * k))
        path.cubicTo(x0 + 10 * k, y0 + (14.5 + dy) * k, x0 + 14 * k, y0 + (9.5 + dy) * k,
                     x0 + 20 * k, y0 + (9.5 + dy) * k)
        g.drawPath(path)


def _paint_brand(g, kind, w, h):
    """Square icons on a 24 x 24 grid: the PLASMA mark (window, Attribute Editor)
    and the storage group (Outliner)."""
    g.save()
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    size = float(min(w, h))
    g.translate((w - size) / 2.0, (h - size) / 2.0)
    k = size / 24.0
    if kind in ("logo", "logo_retopo"):
        # The same mark for WZX Retopo, apple green (its shelf button sits right of the pink one).
        retopo = kind == "logo_retopo"
        g.setPen(QtCore.Qt.NoPen)
        g.setBrush(QtGui.QColor(APPLE if retopo else GREEN))
        g.drawRoundedRect(QtCore.QRectF(1.5 * k, 1.5 * k, 21 * k, 21 * k), 5 * k, 5 * k)
        _force_lines(g, 0, 0, size, APPLE_DARK if retopo else DARK, max(1.0, 2.2 * k))
    elif kind == "container":
        # Path Container (v0.20.2): a solid sand tile holding two drawings (a
        # rectangle and a circle), unlike the green folder of PLASMA_lines
        # (a sand outline only read as green at 20 px in Maya's Outliner).
        g.setPen(QtCore.Qt.NoPen)
        g.setBrush(QtGui.QColor(SAND))
        g.drawRoundedRect(QtCore.QRectF(2 * k, 2 * k, 20 * k, 20 * k), 4.5 * k, 4.5 * k)
        thin = QtGui.QPen(QtGui.QColor(DARK), max(1.0, 1.8 * k))
        g.setPen(thin)
        g.setBrush(QtCore.Qt.NoBrush)
        g.drawRoundedRect(QtCore.QRectF(5.5 * k, 6.5 * k, 8.5 * k, 7 * k), 1.8 * k, 1.8 * k)
        g.drawEllipse(QtCore.QPointF(15 * k, 14.5 * k), 4 * k, 4 * k)
    else:
        # Folder (storage group) filled dark green, green outline, the mark inside.
        path = QtGui.QPainterPath(QtCore.QPointF(2 * k, 6 * k))
        path.lineTo(2 * k, 4.5 * k)
        path.quadTo(2 * k, 3 * k, 3.5 * k, 3 * k)
        path.lineTo(8.5 * k, 3 * k)
        path.lineTo(10.5 * k, 5.5 * k)
        path.lineTo(20.5 * k, 5.5 * k)
        path.quadTo(22 * k, 5.5 * k, 22 * k, 7 * k)
        path.lineTo(22 * k, 19.5 * k)
        path.quadTo(22 * k, 21 * k, 20.5 * k, 21 * k)
        path.lineTo(3.5 * k, 21 * k)
        path.quadTo(2 * k, 21 * k, 2 * k, 19.5 * k)
        path.closeSubpath()
        pen = QtGui.QPen(QtGui.QColor(DRAW), max(1.0, 1.4 * k))
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        g.setPen(pen)
        g.setBrush(QtGui.QColor("#33341a"))
        g.drawPath(path)
        g.save()
        g.translate(4.5 * k, 6.5 * k)
        _force_lines(g, 0, 0, 15 * k, DRAW, max(1.0, 1.5 * k))
        g.restore()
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


def _sharp(kind, w, h, color, weight, ratio=2):
    """Pixmap drawn at `ratio` times the size: stays crisp on a 4K screen."""
    pm = QtGui.QPixmap(w * ratio, h * ratio)
    pm.fill(QtCore.Qt.transparent)
    g = QtGui.QPainter(pm)
    paint(g, kind, w * ratio, h * ratio, color, weight, minimal=True)
    g.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def tool_icon(kind, w=20, h=15, idle="#d0d0d0", on=GREEN, hover="#ffffff", off="#6a6a6a"):
    """Small palette tool icon, one colour per state: idle grey, white under
    the mouse, the colour of what the tool makes once picked, dim when disabled."""
    weight = 1.45
    ic = QtGui.QIcon()
    ic.addPixmap(_sharp(kind, w, h, idle, weight), QtGui.QIcon.Normal, QtGui.QIcon.Off)
    ic.addPixmap(_sharp(kind, w, h, on, weight), QtGui.QIcon.Normal, QtGui.QIcon.On)
    ic.addPixmap(_sharp(kind, w, h, hover, weight), QtGui.QIcon.Active, QtGui.QIcon.Off)
    ic.addPixmap(_sharp(kind, w, h, on, weight), QtGui.QIcon.Active, QtGui.QIcon.On)
    ic.addPixmap(_sharp(kind, w, h, off, weight), QtGui.QIcon.Disabled, QtGui.QIcon.Off)
    ic.addPixmap(_sharp(kind, w, h, off, weight), QtGui.QIcon.Disabled, QtGui.QIcon.On)
    return ic


def app_icon(kind="logo"):
    """Window icon (title bar, task bar): the PLASMA mark at several sizes
    (kind "logo_retopo": the apple green mark of WZX Retopo)."""
    ic = QtGui.QIcon()
    for px in (16, 20, 24, 32, 48, 64, 128):
        ic.addPixmap(pixmap(kind, px, px))
    return ic
