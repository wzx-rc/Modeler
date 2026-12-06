"""Banc du Fill entre des traits posés sur plusieurs plans, sans scan (v0.23.0,
Romain 6 déc 2026, carte « Traits dans l'air, sans scan »). Même calcul que le
bouton Fill (core/air.fill_3d). Vue en perspective cavalière : traits en vert,
maillage bleu ombré.

python tests/banc_traits_air.py <racine> <dossier_sortie>  -> planche PNG + tableau
"""
import math
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None
from plasma_dessin.core import air, fill  # noqa: E402

PLANES = [(0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)]


def line(i, f, n=16, closed=False, kind="trace"):
    pts = [f(k / float(n)) for k in range(n + (0 if closed else 1))]
    return {"id": i, "type": kind, "closed": closed, "points3": pts, "data": {}}


def poly(i, pts, closed=True, kind="rect"):
    return {"id": i, "type": kind, "closed": closed, "points3": [tuple(p) for p in pts], "data": {}}


def bump(t):
    return math.sin(math.pi * t)


RECT = poly("r", [(0, 0, 0), (6, 0, 0), (6, 0, 4), (0, 0, 4)])
FRONT = line("f", lambda t: (6 * t, 2 * bump(t), 2.0))
SIDE = line("s", lambda t: (3.0, 2 * bump(t), 4 * t))

SHAPES = [
    ("Contour au sol + profil de face + profil de côté", [RECT, FRONT, SIDE]),
    ("Contour au sol + profil de face seul", [RECT, FRONT]),
    ("4 traits : 2 arcs de face + 2 rails au sol", [
        line("a", lambda t: (6 * t, 1.5 * bump(t), 0.0)), line("b", lambda t: (6 * t, 1.5 * bump(t), 4.0)),
        line("c", lambda t: (0.0, 0.0, 4 * t), 4, kind="segment"),
        line("d", lambda t: (6.0, 0.0, 4 * t), 4, kind="segment")]),
    ("Profil de face + profil de côté (sans contour)", [FRONT, SIDE]),
    ("Cercle au sol + 2 profils (dôme)", [
        line("c", lambda t: (3 + 3 * math.cos(2 * math.pi * t), 0.0, 3 + 3 * math.sin(2 * math.pi * t)), 24,
             closed=True, kind="circle"),
        line("f", lambda t: (6 * t, 2.2 * bump(t), 3.0)), line("s", lambda t: (3.0, 2.2 * bump(t), 6 * t))]),
    ("Contour + profil en S (selle)", [RECT, line("f", lambda t: (6 * t, 1.2 * math.sin(2 * math.pi * t), 2.0))]),
    ("Contour au sol + cercle (trou) + 2 profils", [
        poly("r", [(0, 0, 0), (8, 0, 0), (8, 0, 6), (0, 0, 6)]),
        line("h", lambda t: (6 + 0.8 * math.cos(2 * math.pi * t), 1.6, 3 + 0.8 * math.sin(2 * math.pi * t)), 12,
             closed=True, kind="circle"),
        line("f", lambda t: (8 * t, 2 * bump(t), 3.0)), line("s", lambda t: (4.0, 2 * bump(t), 6 * t))]),
    ("Traits au sol seuls (plat, comme avant)", [RECT]),
    # v0.23.1 (essai Maya du 6 déc) : profil de face monté de 0.5 après coup,
    # il ne rejoint plus ni le contour ni le profil de côté ; il est le plus récent.
    ("Profil de face monté de 0.5 (modifié en dernier)", [
        RECT, dict(line("f", lambda t: (6 * t, 2 * bump(t) + 0.5, 2.0), 24), data={"edited": 2.0}),
        dict(SIDE, data={"edited": 1.0})]),
]


def run():
    rows = []
    for name, comps in SHAPES:
        try:
            v, f, info, _res = air.fill_3d(comps, normals=PLANES)
            w = tuple(info["air"]["normal"])
            flipped = 0
            for fc in f:
                a, b, c = v[fc[0]], v[fc[1]], v[fc[2]]
                flipped += air._dot(air._cross(air._sub(b, a), air._sub(c, a)), w) <= 0
            verdict = "OK" if not flipped else "DÉFAUT"
            txt = "%s  %d quads, min %.0f° (à plat), hauteur %.2f%s" % (
                verdict, len(f), info.get("min_angle", 0.0), info["air"]["rise"],
                ", %d quads retournés" % flipped if flipped else "")
            rows.append((name, (v, f), verdict, txt))
        except fill.FillError as e:
            rows.append((name, None, "REFUS", "REFUS : %s" % e))
        except Exception as e:  # noqa: BLE001
            rows.append((name, None, "ERREUR", "ERREUR %s : %s" % (type(e).__name__, e)))
    return rows


def _view(p):
    """Perspective-like oblique view: x to the right, z away, y up."""
    yaw, pitch = math.radians(-35), math.radians(28)
    x, y, z = p[0] - 3.5, p[1], p[2] - 2.5
    xr = x * math.cos(yaw) - z * math.sin(yaw)
    zr = x * math.sin(yaw) + z * math.cos(yaw)
    yr = y * math.cos(pitch) - zr * math.sin(pitch)
    depth = y * math.sin(pitch) + zr * math.cos(pitch)
    return xr, yr, depth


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
    g.drawText(14, 28, title)
    comps_by = dict(SHAPES)
    light = air._unit((0.4, 1.0, 0.6))
    for k, (name, mesh, verdict, txt) in enumerate(rows):
        x0, y0 = (k % cols) * cw, 40 + (k // cols) * ch
        g.fillRect(x0 + 4, y0 + 4, cw - 8, ch - 8, QtGui.QColor(62, 62, 62))
        sc = 38.0

        def px(p):
            a, b, _d = _view(p)
            return QtCore.QPointF(x0 + cw / 2 + a * sc, y0 + 215 - b * sc)
        if mesh is not None:
            v, faces = mesh
            order = sorted(faces, key=lambda fc: -sum(_view(v[i])[2] for i in fc))
            for fc in order:
                a, b, c = v[fc[0]], v[fc[1]], v[fc[2]]
                n = air._unit(air._cross(air._sub(b, a), air._sub(c, a)))
                lit = 0.35 + 0.65 * abs(air._dot(n, light))
                col = QtGui.QColor(int(60 + 60 * lit), int(110 + 80 * lit), int(170 + 85 * lit))
                g.setPen(QtGui.QPen(QtGui.QColor(30, 50, 90), 0.8))
                g.setBrush(col)
                g.drawPolygon(QtGui.QPolygonF([px(v[i]) for i in fc]))
        g.setBrush(QtCore.Qt.NoBrush)
        for c in comps_by[name]:
            g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2.5))
            poly_ = QtGui.QPolygonF([px(p) for p in c["points3"]])
            if c.get("closed"):
                g.drawPolygon(poly_)
            else:
                g.drawPolyline(poly_)
        f.setPointSize(10)
        f.setBold(True)
        g.setFont(f)
        g.setPen(QtGui.QColor(235, 235, 235))
        g.drawText(x0 + 14, y0 + 24, name)
        f.setBold(False)
        f.setPointSize(8)
        g.setFont(f)
        colr = {"OK": QtGui.QColor(140, 230, 160), "REFUS": QtGui.QColor(255, 190, 110)}.get(
            verdict, QtGui.QColor(255, 110, 110))
        g.setPen(colr)
        g.drawText(QtCore.QRectF(x0 + 14, y0 + ch - 50, cw - 28, 44), QtCore.Qt.TextWordWrap, txt)
    g.end()
    assert img.save(path)
    print(path)


if __name__ == "__main__":
    rows = run()
    for name, _m, _v, txt in rows:
        print("  %-50s %s" % (name, txt))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        sheet(rows, "Fill entre des traits dans l'air (v0.23.1) : vert = traits, bleu = maillage   "
                    "(rendus hors Maya, même calcul que le bouton Fill)",
              os.path.join(OUT, "60-fill-traits-air.png"))
