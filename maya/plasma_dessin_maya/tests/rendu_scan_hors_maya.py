"""Rendu hors Maya du dessin posé sur un mesh source (scan de test) :
python rendu_scan_hors_maya.py <racine> <dossier_sortie>"""
import math, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[2]
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
app = QtWidgets.QApplication([])
from plasma_dessin.core import fill  # noqa: E402
from plasma_dessin.core.surface import TOP, Lifter, clearance, heightfield, mesh_edges  # noqa: E402
import banc_guides as BG  # noqa: E402

OFFSET = 0.15


def relief(x, z):  # « scan » de test : relief doux + petites bosses
    return (1.6 * math.sin(x / 2.6) * math.cos(z / 3.1) + 0.12 * math.sin(x * 1.3 + z * 0.7)
            + 0.08 * x - 0.05 * z)


scan = heightfield(relief, -8, 8, -8, 8, 64, 64)
lf = Lifter(scan, offset=OFFSET, name="scan_test")

borders = [BG.rect("o", (0, 0), 5, 5), BG.circle("i", (0, 0), 2.5, 20)]
guides = BG.diag(2.5)
res = fill.fill_components(borders + guides, respect_segments=True)
verts3 = lf.lift_all(res.vertices)
GAP, CROSSED = clearance(lf, res.vertices, verts3, mesh_edges(res.faces))

W, H = 1100, 640
YAW, PITCH, SC = math.radians(35), math.radians(38), 34.0
EXAG = 1.0


def proj(p):
    x, y, z = p
    xr = x * math.cos(YAW) - z * math.sin(YAW)
    zr = x * math.sin(YAW) + z * math.cos(YAW)
    sy = -y * EXAG * math.cos(PITCH) + zr * math.sin(PITCH)
    depth = zr * math.cos(PITCH) + y * math.sin(PITCH)
    return QtCore.QPointF(W * 0.36 + xr * SC, H * 0.47 + sy * SC), depth


img = QtGui.QImage(W, H + 34, QtGui.QImage.Format_ARGB32)
img.fill(QtGui.QColor(68, 68, 68))
g = QtGui.QPainter(img)
g.setRenderHint(QtGui.QPainter.Antialiasing)
# Scan : triangles ombrés, du fond vers l'avant.
light = (0.4, 0.85, -0.35)
tris = []
for k, (a, b, c) in enumerate(scan.t):
    pts = [scan.v[a], scan.v[b], scan.v[c]]
    q = [proj(p) for p in pts]
    n = scan.normals[k]
    shade = max(0.0, n[0] * light[0] + n[1] * light[1] + n[2] * light[2])
    tris.append((sum(d for _, d in q) / 3, [p for p, _ in q], shade))
tris.sort(key=lambda t: -t[0])
for _, poly, shade in tris:
    v = int(95 + 110 * shade)
    col = QtGui.QColor(v, v - 4, v - 10)
    g.setPen(QtGui.QPen(col, 0.6))
    g.setBrush(col)
    g.drawPolygon(QtGui.QPolygonF(poly))
# Quads relevés et décalés.
g.setPen(QtGui.QPen(QtGui.QColor(70, 150, 230), 1.1))
g.setBrush(QtGui.QColor(70, 150, 230, 70))
for f in sorted(res.faces, key=lambda f: -sum(proj(verts3[i])[1] for i in f)):
    g.drawPolygon(QtGui.QPolygonF([proj(verts3[i])[0] for i in f]))
# Lignes de bord (vert) et guides (violet), relevées.
for c in borders + guides:
    guide = fill.is_guide(c)
    pen = QtGui.QPen(QtGui.QColor.fromRgbF(0.67, 0.55, 1.0) if guide else QtGui.QColor.fromRgbF(0.39, 0.89, 0.69), 2.4)
    if guide:
        pen.setStyle(QtCore.Qt.DashLine)
    g.setPen(pen)
    g.setBrush(QtCore.Qt.NoBrush)
    pts = lf.drape([tuple(p) for p in c["points"]], closed=c["closed"])  # comme les courbes Maya
    poly = QtGui.QPolygonF([proj(p)[0] for p in pts])
    g.drawPolygon(poly) if c["closed"] else g.drawPolyline(poly)

# Encadré : coupe en z = 0, hauteur exagérée, pour voir le décalage.
bx, by, bw, bh = 760, 60, 320, 250
g.fillRect(bx, by, bw, bh, QtGui.QColor(40, 44, 50))
g.setPen(QtGui.QColor(220, 220, 220))
f = g.font(); f.setPointSize(9); g.setFont(f)
x0, x1 = 3.2, 5.2
HPX = (bw - 40) / (x1 - x0)
ys = [relief(x0 + (x1 - x0) * k / 40, 0) for k in range(41)]
ymin, ymax = min(ys), max(ys) + OFFSET * 1.3
VX = max(1, min(4, int((bh - 110) / ((ymax - ymin) * HPX))))
ymid = 0.5 * (ymin + ymax)
g.drawText(bx + 10, by + 18, "Coupe en Z = 0, hauteurs x %d" % VX)


def cs(x, y):
    return QtCore.QPointF(bx + 20 + (x - x0) * HPX, by + 30 + (bh - 80) * 0.5 - (y - ymid) * HPX * VX)


prof = [(x0 + (x1 - x0) * k / 80, 0.0) for k in range(81)]
g.setPen(QtGui.QPen(QtGui.QColor(170, 166, 160), 2))
g.drawPolyline(QtGui.QPolygonF([cs(x, scan.lift(TOP, x, 0.0)[0][1]) for x, _ in prof]))
row = [(v, p) for v, p in zip(res.vertices, verts3) if abs(v[1]) < 1e-9 and x0 - 1e-9 <= v[0] <= x1 + 1e-9]
row.sort()
g.setPen(QtGui.QPen(QtGui.QColor(70, 150, 230), 2))
g.drawPolyline(QtGui.QPolygonF([cs(p[0], p[1]) for _, p in row]))
for v, p in row:
    g.setPen(QtCore.Qt.NoPen); g.setBrush(QtGui.QColor(70, 150, 230)); g.drawEllipse(cs(p[0], p[1]), 3.5, 3.5)
    base = cs(v[0], scan.lift(TOP, *v)[0][1])
    pen = QtGui.QPen(QtGui.QColor.fromRgbF(0.95, 0.75, 0.45), 1); pen.setStyle(QtCore.Qt.DotLine)
    g.setPen(pen); g.drawLine(base, cs(p[0], p[1]))
g.setPen(QtGui.QColor.fromRgbF(0.95, 0.75, 0.45))
g.drawText(bx + 10, by + bh - 28, "pointillés sable : décalage %.2f le long de la normale" % OFFSET)
g.setPen(QtGui.QColor(170, 166, 160)); g.drawText(bx + 10, by + bh - 12, "gris : scan      bleu : quads créés")

q = res.info
f.setPointSize(10); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
g.drawText(14, 22, "PLASMA  ·  Mesh source : scan_test  ·  décalage %.2f" % OFFSET)
g.drawText(14, 40, "%d quads relevés sur le scan  ·  4 lignes guides  ·  angle min %.0f° (vu de dessus)  ·  "
           "écart mini arêtes / scan %.3f (%d arête traversée)" % (q["quads"], q["min_angle"], GAP, CROSSED))
g.fillRect(0, H, W, 34, QtGui.QColor(27, 32, 39)); g.setPen(QtGui.QColor(200, 205, 210))
g.drawText(QtCore.QRectF(12, H, W - 24, 34), QtCore.Qt.AlignVCenter,
           "19. Dessin et quads posés sur un mesh source, décalés au-dessus du scan   (rendu hors Maya, scan de test généré)")
g.end()
path = os.path.join(OUT, "19-mesh-source-scan-decalage.png")
assert img.save(path)
print(path)
