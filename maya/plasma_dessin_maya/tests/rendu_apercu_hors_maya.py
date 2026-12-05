"""Rend l'Overlay de la vraie Session avec QPainter, en reproduisant les tracés du plug-in VP2."""
import math, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[1] + "/tests")
OUT = sys.argv[2]
from PySide6 import QtCore, QtGui, QtWidgets
app = QtWidgets.QApplication([])
import test_core as T
from plasma_dessin.core import session as S

W, H = 900, 560
SC = T.SCALE
ACCENT = QtGui.QColor.fromRgbF(0.39, 0.89, 0.69)
ACCENT_DIM = QtGui.QColor.fromRgbF(0.39, 0.89, 0.69, 0.45)
SAND = QtGui.QColor.fromRgbF(0.95, 0.75, 0.45)
WHITE = QtGui.QColor.fromRgbF(0.95, 0.96, 0.97)
GREY = QtGui.QColor.fromRgbF(0.62, 0.66, 0.70, 0.9)
DARK = QtGui.QColor.fromRgbF(0.08, 0.10, 0.12)
WARN = QtGui.QColor.fromRgbF(1.0, 0.62, 0.35)
GUIDE = QtGui.QColor.fromRgbF(0.67, 0.55, 1.0)

def px(p): return QtCore.QPointF(p[0] * SC, p[1] * SC)

def render(sess, name, caption, scene_curves=()):
    ov = sess.overlay()
    acc = GUIDE if ov.guide else ACCENT
    img = QtGui.QImage(W, H, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(68, 68, 68))  # gris de fond Maya
    g = QtGui.QPainter(img); g.setRenderHint(QtGui.QPainter.Antialiasing)
    # Grille du sol (vue de dessus)
    for i in range(0, W, int(SC)):
        g.setPen(QtGui.QPen(QtGui.QColor(90, 90, 90), 1)); g.drawLine(i, 0, i, H)
    for j in range(0, H, int(SC)):
        g.drawLine(0, j, W, j)
    for i in range(0, W, int(SC * 5)):
        g.setPen(QtGui.QPen(QtGui.QColor(110, 110, 110), 1)); g.drawLine(i, 0, i, H)
    for j in range(0, H, int(SC * 5)):
        g.drawLine(0, j, W, j)
    # Courbes déjà validées (couleur des courbes créées)
    for item in scene_curves:  # liste de points, ou (points, fermée, guide)
        pts, closed, is_guide = item if isinstance(item, tuple) else (item, False, False)
        g.setPen(QtGui.QPen(GUIDE if is_guide else ACCENT, 1.5 if is_guide else 2))
        poly = QtGui.QPolygonF([px(p) for p in pts])
        g.drawPolygon(poly) if closed else g.drawPolyline(poly)
    def pen(c, w=1.0, dash=False):
        p = QtGui.QPen(c, w); 
        if dash: p.setStyle(QtCore.Qt.DashLine)
        g.setPen(p); g.setBrush(QtCore.Qt.NoBrush)
    def dot(p, r, c, fill=True):
        g.setPen(QtGui.QPen(c, 1.5)); g.setBrush(c if fill else QtCore.Qt.NoBrush)
        g.drawEllipse(px(p), r, r)
    for p in ov.scene_points: dot(p, 2.5, ACCENT_DIM)
    pen(GREY, 1, True)
    for circ in (ov.reference_circle, ov.ghost_circle):
        if circ: g.drawEllipse(px(circ[0]), circ[1] * SC, circ[1] * SC)
    pen(acc, 1.5, True)
    for a, b in ov.ghost_lines: g.drawLine(px(a), px(b))
    pen(SAND, 1, True)
    for a, b in ov.control_lines: g.drawLine(px(a), px(b))
    if len(ov.raw_stroke) >= 2:
        pen(WHITE, 1.5); g.drawPolyline(QtGui.QPolygonF([px(p) for p in ov.raw_stroke]))
    if len(ov.smooth_curve) >= 2:
        pen(ACCENT_DIM, 1); g.drawPolyline(QtGui.QPolygonF([px(p) for p in ov.smooth_curve]))
    if len(ov.pending_line) >= 2:
        pen(acc, 2.5, ov.guide)
        poly = QtGui.QPolygonF([px(p) for p in ov.pending_line])
        g.drawPolygon(poly) if ov.pending_closed else g.drawPolyline(poly)
    if ov.center:
        c = px(ov.center); pen(GREY, 1)
        g.drawLine(c + QtCore.QPointF(-6, 0), c + QtCore.QPointF(6, 0)); g.drawLine(c + QtCore.QPointF(0, -6), c + QtCore.QPointF(0, 6))
    for p, role in ov.handles:
        if role == "fixed": dot(p, 5, SAND)
        elif role == "mobile": dot(p, 3.5, DARK); dot(p, 3.5, acc, False)
        elif role == "anchor":
            g.setPen(QtCore.Qt.NoPen); g.setBrush(ACCENT); q = px(p); g.drawRect(QtCore.QRectF(q.x() - 4, q.y() - 4, 8, 8))
        elif role == "tangent": dot(p, 3.5, SAND)
        elif role == "grip": dot(p, 4, SAND)
        elif role == "hot": dot(p, 8, SAND, False); dot(p, 4, SAND)
        else: dot(p, 4, acc)
    f = g.font(); f.setPointSize(9); g.setFont(f)
    for p, text in ov.badges:
        q = px(p); hw = 5 + 3.5 * len(text)
        r = QtCore.QRectF(q.x() - hw, q.y() - 9, 2 * hw, 18)
        g.setPen(QtCore.Qt.NoPen); g.setBrush(DARK); g.drawRect(r)
        g.setPen(WHITE); g.drawText(r, QtCore.Qt.AlignCenter, text)
    c = ov.cursor
    if c is not None:
        cs = px(c.pos)
        if c.kind in ("point", "pending"): pen(SAND, 2); g.drawEllipse(cs, 9, 9)
        else:
            pen(WHITE, 1); r = 5 if c.kind == "grid" else 3
            g.drawLine(cs + QtCore.QPointF(-r, 0), cs + QtCore.QPointF(r, 0)); g.drawLine(cs + QtCore.QPointF(0, -r), cs + QtCore.QPointF(0, r))
        if ov.cursor_label:
            f.setPointSize(12 if ov.segment_gesture else 9); g.setFont(f)
            g.setPen(SAND if ov.segment_gesture else WHITE); g.drawText(cs + QtCore.QPointF(16, -10), ov.cursor_label)
        # flèche souris
        g.setPen(QtGui.QPen(QtCore.Qt.black, 1)); g.setBrush(QtCore.Qt.white)
        a = cs + QtCore.QPointF(1, 1)
        g.drawPolygon(QtGui.QPolygonF([a, a + QtCore.QPointF(0, 16), a + QtCore.QPointF(4, 12), a + QtCore.QPointF(8, 19), a + QtCore.QPointF(10, 18), a + QtCore.QPointF(6, 11), a + QtCore.QPointF(12, 11)]))
    f.setPointSize(9); g.setFont(f)
    g.setPen(acc); g.drawText(14, 22, "PLASMA  ·  " + ov.tool_label)
    g.setPen(WHITE); g.drawText(14, 40, ov.hint)
    if ov.message: g.setPen(WARN); g.drawText(14, 58, ov.message)
    g.setPen(GREY); g.drawText(14, H - 14, ov.keys)
    # Bandeau : ceci est un rendu hors Maya
    g.setPen(QtCore.Qt.NoPen); g.setBrush(QtGui.QColor(20, 24, 28, 230)); g.drawRect(0, H - 0, W, 0)
    g.end()
    full = QtGui.QImage(W, H + 34, QtGui.QImage.Format_ARGB32); full.fill(QtGui.QColor(27, 32, 39))
    g2 = QtGui.QPainter(full); g2.drawImage(0, 0, img)
    f2 = g2.font(); f2.setPointSize(10); g2.setFont(f2); g2.setPen(QtGui.QColor(200, 205, 210))
    g2.drawText(QtCore.QRectF(12, H, W - 24, 34), QtCore.Qt.AlignVCenter, caption + "   (rendu de l'aperçu hors Maya)")
    g2.end()
    path = os.path.join(OUT, name); img_ok = full.save(path); assert img_ok, path
    print(path)

ev, drag, click = T.ev, T.drag, T.click
def new(): return T.new_session(grid_snap=False)

# 1. Segment posé, droit
s, _ = new(); drag(s, 160, 380, 640, 180); s.on_move(ev(500, 320))
render(s, "01-segment-pose.png", "1. Segment posé (2 points), encore droit")
# 2. Maj + glisser : 6 segments
s.on_press(ev(520, 330, shift=True, middle=True)); s.on_move(ev(580, 330, shift=True, middle=True))
render(s, "02-segment-maj-glisser-6.png", "2. Maj + glisser : 6 segments répartis régulièrement")
s.on_release(ev(580, 330, shift=True, middle=True))
# 3. Survol de la ligne : point de saisie
s.on_move(ev(340, 305))
render(s, "03-segment-saisie-ligne.png", "3. Survol de la ligne : le point de saisie apparaît sous le curseur")
# 4. Cintrer en tirant la ligne
s.on_press(ev(340, 305))
for i in range(1, 11): s.on_move(ev(340 - 3 * i, 305 - 9 * i))
render(s, "04-segment-cintre.png", "4. Tirer la ligne : elle se cintre, polygone de contrôle en pointillés")
s.on_release(ev(310, 215))
# 4. Main levée en cours
s2, _ = new(); s2.set_tool(S.FREEHAND)
pts = []
for i in range(0, 121):
    t = i / 120.0
    x = 120 + 640 * t
    y = 300 - 170 * math.sin(math.pi * t) + 40 * math.sin(3 * math.pi * t) + (1.8 if i % 2 else -1.8)
    pts.append((x, y))
s2.on_move(ev(*pts[0])); s2.on_press(ev(*pts[0]))
for p in pts[1:95]: s2.on_move(ev(*p))
render(s2, "05-main-levee-crayon.png", "5. Main levée : le trait brut suit la main (tremblement compris)")
for p in pts[95:]: s2.on_move(ev(*p))
s2.on_release(ev(*pts[-1])); s2.on_move(ev(760, 420))
render(s2, "06-main-levee-vectorisee.png", "6. Au relâchement : courbe propre, peu de points de contrôle")
# 7. Tirer un point de contrôle
q = s2.pending.ctrl[2]; hp = (q[0] * 20, q[1] * 20)
s2.on_move(ev(*hp)); s2.on_press(ev(*hp))
for i in range(1, 9): s2.on_move(ev(hp[0] + 4 * i, hp[1] - 8 * i))
render(s2, "07-main-levee-point-controle.png", "7. Tirer un point de contrôle : la courbe suit et reste lisse")
s2.on_release(ev(hp[0] + 32, hp[1] - 64))
# 7. Circle + Shift
s3, _ = new(); s3.set_tool(S.CIRCLE); drag(s3, 450, 290, 450, 150)
s3.on_press(ev(600, 400, shift=True, middle=True)); s3.on_move(ev(648, 400, shift=True, middle=True))
render(s3, "08-cercle-maj-glisser.png", "8. Cercle : Maj + glisser, point de départ fixe (sable)")
# 9. Rectangle + bevel : tirer la poignée du coin, puis Maj + glisser
s4, _ = new(); s4.set_tool(S.RECT); drag(s4, 200, 120, 640, 440)
g0 = s4.pending.bevel_grip(); gp = (g0[0] * 20, g0[1] * 20)
s4.on_move(ev(*gp)); s4.on_press(ev(*gp))
for i in range(1, 11): s4.on_move(ev(gp[0] - 2.5 * i, gp[1] + 2.5 * i))
render(s4, "09-rectangle-bevel-rayon.png", "9. Rectangle : tirer la poignée du coin arrondit les 4 coins (bevel)")
s4.on_release(ev(gp[0] - 25, gp[1] + 25))
s4.on_press(ev(700, 500, shift=True, middle=True)); s4.on_move(ev(724, 500, shift=True, middle=True))
render(s4, "10-rectangle-bevel-segments.png", "10. Maj + glisser : segments du bevel (ici 6)")

# 11. Ligne guide : touche G, la ligne devient violette et en tirets
s5, sc5 = new()
s5.set_tool(S.RECT); drag(s5, 200, 80, 680, 480); s5.on_key(S.VALIDATE)       # carré (10,4)-(34,24)
s5.set_tool(S.CIRCLE); drag(s5, 440, 280, 520, 280); s5.on_key(S.VALIDATE)    # cercle r = 4, 16 segments
s5.on_key(S.GUIDE); s5.set_tool(S.SEGMENT)
k = 4 * 2 ** -0.5
for cx, cz, dx, dz in ((680, 80, 1, -1), (200, 80, -1, -1)):
    click(s5, cx, cz); click(s5, 440 + dx * k * 20, 280 + dz * k * 20); s5.on_key(S.VALIDATE)
click(s5, 200, 480); s5.on_move(ev(440 - k * 20, 280 + k * 20))
curves = []
for d in sc5.created:
    curves.append(([tuple(p) for p in d["points"]], d["closed"], d.get("role") == "guide"))
render(s5, "11-ligne-guide-pose.png", "11. G : mode ligne guide. Les guides sont violettes, en tirets pendant la pose", curves)
