"""Rendu hors Maya des fits v0.18 (plasma_retopo) sur le scan bruité de l'engrenage :
Circle cliqué sur l'alésage, Angle 18 puis 30 ; région captée en sable, cercle en vert.
python rendu_fit_hors_maya.py <racine> <fichier.png>"""
import math
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
app = QtWidgets.QApplication([])
import numpy as np  # noqa: E402
import scan_engrenage as se  # noqa: E402
from plasma_dessin.core import fit  # noqa: E402
from plasma_dessin.core.surface import Frame  # noqa: E402

surf = se.surface()
F = Frame("+Y")
V = np.asarray(surf.v)
T = np.asarray(surf.t)
YAW, PITCH, SC = math.radians(30), math.radians(52), 34.0
PW, PH = 620, 520


def proj(p, ox):
    p = np.atleast_2d(np.asarray(p, float))
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    xr = x * math.cos(YAW) - z * math.sin(YAW)
    zr = x * math.sin(YAW) + z * math.cos(YAW)
    sy = -y * math.cos(PITCH) + zr * math.sin(PITCH)
    depth = zr * math.cos(PITCH) + y * math.sin(PITCH)
    return np.column_stack((ox + PW / 2 + xr * SC, PH / 2 + 40 + sy * SC)), depth


def panel(g, ox, title, res, why):
    s2, dep = proj(V, ox)
    tri_d = dep[T].mean(axis=1)
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    n /= np.linalg.norm(n, axis=1)[:, None] + 1e-12
    light = np.asarray([0.3, 0.85, 0.42])
    light /= np.linalg.norm(light)
    shade = np.abs(n @ light)
    g.setPen(QtCore.Qt.NoPen)
    for i in np.argsort(tri_d):
        c = int(60 + 120 * shade[i])
        g.setBrush(QtGui.QColor(c, c, int(c * 1.04)))
        a, b, d = T[i]
        g.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*s2[a]), QtCore.QPointF(*s2[b]), QtCore.QPointF(*s2[d])]))
    if res is not None:
        g.setPen(QtGui.QPen(QtGui.QColor(242, 191, 115), 1.6))
        for a, b in res["outline"]:
            (pa,), _ = proj(a, ox)
            (pb,), _ = proj(b, ox)
            g.drawLine(QtCore.QPointF(*pa), QtCore.QPointF(*pb))
        f = res["fit"]
        ring = [fit._at(f, 2 * math.pi * k / 96) for k in range(97)]
        ring = [(q[0], se.THICK + 0.02, q[2]) for q in ring]
        pts, _ = proj(ring, ox)
        g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2.4))
        g.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*p) for p in pts]))
    g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(int(ox + 16), 30, title)
    g.setPen(QtGui.QColor(170, 180, 190))
    if res is not None:
        txt = "rayon %.3f (vrai : %.1f) · %d faces · RMS %.4f · couverture %.0f°" % (
            res["fit"]["radius"], se.BORE, res["faces"], res["fit"]["rms"],
            math.degrees(res["coverage"]["sweep"]))
    else:
        txt = why
    g.drawText(int(ox + 16), 50, txt)


img = QtGui.QImage(2 * PW, PH + 60, QtGui.QImage.Format_ARGB32)
img.fill(QtGui.QColor(14, 17, 21))
g = QtGui.QPainter(img)
g.setRenderHint(QtGui.QPainter.Antialiasing)
ray = ((0.0, 3.0, 0.0), (0.8, -0.6, 0.0))      # clic sur la paroi de l'alésage, vue plongeante
for k, ang in enumerate((18.0, 30.0)):
    res, why = fit.fit_round(surf, F, ray[0], ray[1], ang, 0.0)
    panel(g, k * PW, "Circle, clic sur l'alésage · Angle %.0f° (bruit de scan ±0,012)" % ang, res, why)
g.setPen(QtGui.QColor(120, 130, 140))
g.drawText(16, PH + 48, "RENDU HORS MAYA · région captée en sable (comme la sélection de faces de plasma_retopo), "
                        "cercle ajusté en vert")
g.end()
img.save(sys.argv[2])
print(sys.argv[2])
