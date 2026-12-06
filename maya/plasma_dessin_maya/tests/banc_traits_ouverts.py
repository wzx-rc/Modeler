"""Banc du Fill sur des traits ouverts et non connectés (v0.22.0, Romain 6 déc 2026 :
« Il ne doit pas y avoir nécessité que les path soient fermés, c'est l'algo qui
ferme "fictivement" s'il a besoin »). Passe par assembly.fill_regions, comme le
bouton Fill. Traits dessinés en vert, contour fictif en orange pointillé.

python tests/banc_traits_ouverts.py <racine> <dossier_sortie>  -> planche PNG + tableau
"""
import math
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None
from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402
from plasma_dessin.core.fermeture import close_open  # noqa: E402


def seg(i, a, b):
    return {"id": i, "type": "segment", "closed": False, "points": [tuple(a), tuple(b)], "data": {}}


def line(i, pts, kind="trace"):
    return {"id": i, "type": kind, "closed": False, "points": [tuple(p) for p in pts], "data": {}}


def circle(i, c, r, n):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, 0.0, n),
            "data": {"center": list(c), "radius": r, "phase": 0.0, "segments": n}}


def rect(i, x0, y0, x1, y1):
    return {"id": i, "type": "rectangle", "closed": True,
            "points": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], "data": {}}


def arc(i, c, r, a0, a1, n=16):
    return line(i, [(c[0] + r * math.cos(a0 + (a1 - a0) * k / n), c[1] + r * math.sin(a0 + (a1 - a0) * k / n))
                    for k in range(n + 1)], "arc")


def wobbly(i, a, b, amp, waves, n=14, seed=0.0):
    """A freehand stroke from a to b (a slight wave across)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    nx, ny = -dy / L, dx / L
    pts = []
    for k in range(n + 1):
        t = k / n
        w = amp * math.sin(math.pi * waves * t + seed)
        pts.append((a[0] + dx * t + nx * w, a[1] + dy * t + ny * w))
    return line(i, pts)


def sketch():
    """Five freehand strokes, roughly a pentagon: gaps at some corners, overshoots at others."""
    corners = [(0.0, 4.6), (4.4, 1.4), (2.7, -3.7), (-2.7, -3.7), (-4.4, 1.4)]
    out = []
    for k in range(5):
        a, b = corners[k], corners[(k + 1) % 5]
        d = (b[0] - a[0], b[1] - a[1])
        s0, s1 = (0.08, 0.92) if k % 2 == 0 else (-0.12, 1.1)
        out.append(wobbly("s%d" % k, (a[0] + d[0] * s0, a[1] + d[1] * s0),
                          (a[0] + d[0] * s1, a[1] + d[1] * s1), 0.18, 1 + k % 2, seed=0.4 * k))
    return out


SHAPES = [
    ("4 côtés qui ne se touchent pas", [seg("b", (-4, -3), (3.6, -3)), seg("r", (4, -2.6), (4, 2.6)),
                                         seg("t", (3.6, 3), (-3.6, 3)), seg("l", (-4, 2.6), (-4, -2.6))]),
    ("# : 4 traits qui dépassent", [seg("h1", (-5, -3), (5, -3)), seg("h2", (-5, 3), (5, 3)),
                                    seg("v1", (-4, -4), (-4, 4)), seg("v2", (4, -4), (4, 4))]),
    ("# + cercle", [seg("h1", (-5, -3), (5, -3)), seg("h2", (-5, 3), (5, 3)),
                    seg("v1", (-4, -4), (-4, 4)), seg("v2", (4, -4), (4, 4)), circle("c", (0, 0), 1.6, 16)]),
    ("U ouvert (1 trait)", [line("u", [(-4, 4), (-4, -3), (4, -3), (4, 4)], "polyline")]),
    ("Arc seul", [arc("a", (0, -2.5), 5, 0.0, math.pi)]),
    ("( ) : deux arcs", [arc("l", (3.5, 0), 6, math.radians(140), math.radians(220)),
                         arc("r", (-3.5, 0), 6, math.radians(-40), math.radians(40))]),
    ("Croquis : 5 traits main levée", sketch()),
    ("Triangle : 3 traits qui dépassent", [seg("a", (-5.5, -3), (5.5, -3)), seg("b", (-4.6, -4), (0.6, 4.8)),
                                           seg("c", (4.6, -4), (-0.6, 4.8))]),
    ("4 côtés + cercle + carré", [seg("b", (-4, -3), (3.6, -3)), seg("r", (4, -2.6), (4, 2.6)),
                                   seg("t", (3.6, 3), (-3.6, 3)), seg("l", (-4, 2.6), (-4, -2.6)),
                                   circle("c", (-1.8, 0), 1.2, 16), rect("q", 1, -1, 2.6, 1)]),
    ("Rectangle fermé + croix dedans (ignorée)", [rect("r", -4, -3, 4, 3), seg("h", (-2, 0), (2, 0)),
                                                   seg("v", (0, -1.5), (0, 1.5))]),
    ("L : 2 traits, coins ouverts", [line("a", [(-4, 4), (-4, -3), (4, -3)], "polyline"),
                                     line("b", [(4, 0), (-0.6, 0), (-0.6, 4)], "polyline")]),
    ("Rectangle : un côté trop court", [seg("b", (-4, -3), (3.4, -3)), seg("r", (4, -3.5), (4, 3.5)),
                                        seg("t", (4.5, 3), (-4.5, 3)), seg("l", (-4, 3.4), (-4, -3.4))]),
    ("Un segment seul", [seg("s", (-4, 0), (4, 0))]),
]


def check(r):
    bad = sum(1 for f in r.faces if len(f) != 4)
    edges = {}
    for f in r.faces:
        for a, b in zip(f, f[1:] + f[:1]):
            k = (min(a, b), max(a, b))
            edges[k] = edges.get(k, 0) + 1
    return bad, sum(1 for v in edges.values() if v > 2)


def run():
    rows = []
    for name, comps in SHAPES:
        _o, closing = close_open(comps)
        try:
            r = assembly.fill_regions(comps)
            q = r.info
            bad, over = check(r)
            verdict = "OK" if not (bad or over or q.get("flipped") or q.get("outside")) else "DÉFAUT"
            cl = q.get("closing") or {}
            how = ""
            if cl:
                how = " · %d trait%s ouvert%s, %d trou%s fermé%s, %d dépassement%s coupé%s" % (
                    cl["open"], "s" * (cl["open"] > 1), "s" * (cl["open"] > 1),
                    cl["gaps_closed"], "s" * (cl["gaps_closed"] > 1), "s" * (cl["gaps_closed"] > 1),
                    cl["trimmed"], "s" * (cl["trimmed"] > 1), "s" * (cl["trimmed"] > 1))
            rows.append((name, r, _o if closing else [], verdict, "%s  %d quads, min %.0f°%s%s%s" % (
                verdict, q["quads"], q.get("min_angle", 0.0), how,
                ", %d non-quads" % bad if bad else "", ", %d arêtes x3" % over if over else "")))
        except fill.FillError as e:
            rows.append((name, None, [], "REFUS", "REFUS : %s" % e))
        except Exception as e:  # noqa: BLE001 - un plantage du calcul est un défaut
            rows.append((name, None, [], "ERREUR", "ERREUR %s : %s" % (type(e).__name__, e)))
    return rows


def sheet(rows, title, path):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    cols, cw, ch = 4, 440, 420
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
    for k, (name, r, out, verdict, txt) in enumerate(rows):
        x0, y0 = (k % cols) * cw, 40 + (k // cols) * ch
        g.fillRect(x0 + 4, y0 + 4, cw - 8, ch - 8, QtGui.QColor(62, 62, 62))
        sc = 34.0

        def px(p):
            return QtCore.QPointF(x0 + cw / 2 + p[0] * sc, y0 + 205 - p[1] * sc)
        if r is not None:
            for fc in r.faces:
                g.setPen(QtGui.QPen(QtGui.QColor(92, 157, 255), 1))
                g.setBrush(QtGui.QColor(92, 157, 255, 50))
                g.drawPolygon(QtGui.QPolygonF([px(r.vertices[i]) for i in fc]))
        g.setBrush(QtCore.Qt.NoBrush)
        for c in out:
            if (c.get("data") or {}).get("fictive"):
                pen = QtGui.QPen(QtGui.QColor(255, 170, 70), 2, QtCore.Qt.DashLine)
                g.setPen(pen)
                g.drawPolygon(QtGui.QPolygonF([px(p) for p in c["points"]]))
        for c in comps_by[name]:
            g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2.5))
            poly = QtGui.QPolygonF([px(p) for p in c["points"]])
            if c.get("closed"):
                g.drawPolygon(poly)
            else:
                g.drawPolyline(poly)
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
        g.drawText(QtCore.QRectF(x0 + 14, y0 + ch - 58, cw - 28, 50), QtCore.Qt.TextWordWrap, txt)
    g.end()
    assert img.save(path)
    print(path)


if __name__ == "__main__":
    rows = run()
    for name, _r, _o, _v, txt in rows:
        print("  %-42s %s" % (name, txt))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        sheet(rows, "Fill sur traits ouverts (v0.22.0) : vert = traits dessinés, orange = fermeture fictive",
              os.path.join(OUT, "50-fill-traits-ouverts.png"))
