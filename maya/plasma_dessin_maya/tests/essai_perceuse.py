"""Essai du mesh source sur un scan de perceuse (hors Maya).

python essai_perceuse.py <racine> <dossier_sortie>
Dessine sur le scan de test, dans plusieurs axes de projection, remplit en
quads, relève sur le scan avec décalage et mesure la qualité en 3D.
"""
import math, os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None
from plasma_dessin.core import fill, geometry as geo  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, clearance, mesh_edges, quad_stats  # noqa: E402
import scan_perceuse as SP  # noqa: E402
from banc_formes import beveled, rect_pts  # noqa: E402

OFFSET = 0.1
SCAN = SP.surface()


def circle(i, c, r, n, guide=False):
    d = {"center": list(c), "radius": r, "phase": 0.0, "segments": n}
    if guide:
        d["role"] = "guide"
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points(c, r, 0.0, n), "data": d}


def trace(i, pts, closed=True, guide=False):
    return {"id": i, "type": "trace" if closed else "segment", "closed": closed,
            "points": [tuple(p) for p in pts], "data": {"role": "guide"} if guide else {}}


def handle_outline(y0, y1, half):
    p0, p1 = (-2.0, -1.0), (-3.6, -11.5)
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L = math.hypot(dx, dy)
    nx, ny = -dy / L, dx / L

    def at(y, side):
        s = (y - p0[1]) / dy
        return (p0[0] + dx * s + nx * half * side, y + ny * half * side * 0)
    return [at(y0, -1), at(y0, 1), at(y1, 1), at(y1, -1)], (p0[0] + dx * ((0.5 * (y0 + y1) - p0[1]) / dy),
                                                             0.5 * (y0 + y1))


hand, hand_c = handle_outline(-4.6, -10.2, 1.45)

CASES = [
    ("A. Carter, vue de côté (+Z) : rectangle arrondi + cercle, 2 guides", "+Z", False, [
        beveled("o", rect_pts((-2.0, 0.1), 5.0, 1.7), 0.8, 3, "rect"),
        circle("i", (-1.5, 0.1), 1.0, 16),
        trace("g1", [(-7.0, 0.1), (-2.5, 0.1)], closed=False, guide=True),
        trace("g2", [(3.0, 0.1), (-0.5, 0.1)], closed=False, guide=True)]),
    ("B. Poignée, vue de côté (+Z) : contour + cercle", "+Z", False, [
        trace("o", hand), circle("i", hand_c, 0.6, 12)]),
    ("C. Mandrin, vue de face (+X) : anneau autour de la mèche", "+X", True, [
        circle("o", (0.0, 0.0), 1.1, 24), circle("i", (0.0, 0.0), 0.45, 24)]),
    ("D. Dessus du carter (+Y) : rectangle + cercle", "+Y", True, [
        trace("o", rect_pts((-2.0, 0.0), 4.0, 1.4)), circle("i", (-3.0, 0.0), 0.7, 16)]),
]


def run_case(title, axis, respect, comps):
    lf = Lifter(SCAN, offset=OFFSET, frame=Frame(axis))
    res = fill.fill_components(comps, respect_segments=respect)
    v3 = lf.lift_all(res.vertices)
    faces = fill.faces_y_up(res)
    if lf.frame.uv_cross_w() > 0:
        faces = [tuple(reversed(f)) for f in faces]
    gap, crossed = clearance(lf, res.vertices, v3, mesh_edges(res.faces))
    st = quad_stats(v3, res.faces)
    lines = [(lf.drape([tuple(p) for p in c["points"]], closed=c["closed"]), fill.is_guide(c)) for c in comps]
    info = {"quads": len(res.faces), "min2d": res.info["min_angle"], "min3d": st["min_angle_3d"],
            "dev3d": st["mean_dev_3d"], "gap": gap, "crossed": crossed,
            "missing": lf.missing(res.vertices), "respect": respect}
    return {"title": title, "axis": axis, "res": res, "v3": v3, "faces": faces, "lines": lines,
            "info": info, "comps": comps, "lifter": lf}


def summary(r):
    i = r["info"]
    return ("%d quads · angle min %.0f° vu dans l'axe, %.0f° en 3D · écart moyen à 90° : %.0f° en 3D · "
            "arêtes traversées par le scan : %d · sommets hors scan : %d · respecter : %s"
            % (i["quads"], i["min2d"], i["min3d"], i["dev3d"], i["crossed"], i["missing"],
               "oui" if i["respect"] else "non"))


# ------------------------------------------------------------ rendu
def _n(a):
    l = math.sqrt(sum(x * x for x in a)) or 1.0
    return tuple(x / l for x in a)


def _c(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _d(a, b):
    return sum(x * y for x, y in zip(a, b))


class Cam:
    def __init__(self, forward, up, cx, cy, scale):
        self.f = _n(forward)
        self.r = _n(_c(self.f, up))
        self.u = _c(self.r, self.f)
        self.cx, self.cy, self.s = cx, cy, scale

    def px(self, p, QtCore):
        return QtCore.QPointF(self.cx + self.s * _d(p, self.r), self.cy - self.s * _d(p, self.u))

    def depth(self, p):
        return _d(p, self.f)


def draw_view(g, cam, results, QtCore, QtGui, label, focus=None):
    light = _n((0.3, 0.8, 0.5))
    v, t = SCAN.v, SCAN.t
    tris = []
    for k, (a, b, c) in enumerate(t):
        n = SCAN.normals[k]
        if _d(n, cam.f) > 0:
            continue
        P = (v[a], v[b], v[c])
        sh = max(0.12, _d(n, light))
        tris.append((sum(cam.depth(p) for p in P), [cam.px(p, QtCore) for p in P], sh))
    tris.sort(key=lambda x: -x[0])
    for _, q, sh in tris:
        col = QtGui.QColor(int(70 + 140 * sh), int(68 + 136 * sh), int(64 + 128 * sh))
        g.setPen(QtGui.QPen(col, 0.6))
        g.setBrush(col)
        g.drawPolygon(QtGui.QPolygonF(q))
    for r in results:
        if focus is not None and r is not focus:
            continue
        v3 = r["v3"]
        g.setPen(QtGui.QPen(QtGui.QColor(70, 150, 230), 1.0))
        g.setBrush(QtGui.QColor(70, 150, 230, 80))
        for f in sorted(r["faces"], key=lambda f: -sum(cam.depth(v3[i]) for i in f)):
            # Face vue de dos (autre côté de l'objet) : non dessinée.
            a, b, c = v3[f[0]], v3[f[1]], v3[f[2]]
            n = _c(tuple(b[i] - a[i] for i in range(3)), tuple(c[i] - a[i] for i in range(3)))
            if _d(n, cam.f) > 0:
                continue
            g.drawPolygon(QtGui.QPolygonF([cam.px(v3[i], QtCore) for i in f]))
        for pts, guide in r["lines"]:
            pen = QtGui.QPen(QtGui.QColor.fromRgbF(0.67, 0.55, 1.0) if guide else QtGui.QColor.fromRgbF(0.39, 0.89, 0.69), 2.2)
            if guide:
                pen.setStyle(QtCore.Qt.DashLine)
            g.setPen(pen)
            g.setBrush(QtCore.Qt.NoBrush)
            closed = len(pts) > 2 and not guide
            poly = QtGui.QPolygonF([cam.px(p, QtCore) for p in pts])
            g.drawPolygon(poly) if closed else g.drawPolyline(poly)
    return label


def sheet(results, path, extra=()):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    W, H = 1500, 1180
    img = QtGui.QImage(W, H, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(27, 32, 39))
    g = QtGui.QPainter(img)
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font()
    # Grande vue 3/4.
    g.fillRect(10, 40, 900, 720, QtGui.QColor(68, 68, 68))
    g.setClipRect(10, 40, 900, 720)
    draw_view(g, Cam((-1.0, -0.6, -1.6), (0, 1, 0), 500, 330, 27), results, QtCore, QtGui, "")
    g.setClipping(False)
    f.setPointSize(13); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 28, "Scan de test « perceuse » (15 000 sommets, bruité) · mesh source, décalage %.2f cm · rendus hors Maya" % OFFSET)
    f.setPointSize(10); g.setFont(f)
    g.drawText(20, 60, "Vue 3/4 : les 4 essais relevés sur le scan")
    # Vues dans l'axe de chaque essai.
    views = {
        "+Z": ((0, 0, -1), (0, 1, 0)),
        "+X": ((-1, 0, 0), (0, 1, 0)),
        "+Y": ((0, -1, 0), (0, 0, -1)),
    }
    boxes = [(920, 40), (1210, 40), (920, 420), (1210, 420)]
    for (bx, by), r in zip(boxes, results):
        fwd, up = views[r["axis"]]
        g.fillRect(bx, by, 280, 370, QtGui.QColor(68, 68, 68))
        g.setClipRect(bx, by, 280, 370)
        # Cadre centré sur l'essai.
        cen = [sum(p[i] for p in r["v3"]) / len(r["v3"]) for i in range(3)]
        span = max(max(abs(_d(tuple(p[i] - cen[i] for i in range(3)), ax)) for p in r["v3"])
                   for ax in (_n(_c(fwd, up)), up))
        scale = 110.0 / max(span, 1e-6)
        cam = Cam(fwd, up, 0, 0, scale)
        cam.cx = bx + 140 - scale * _d(cen, cam.r)
        cam.cy = by + 200 + scale * _d(cen, cam.u)
        draw_view(g, cam, results, QtCore, QtGui, "", focus=r)
        g.setClipping(False)
        g.setPen(QtGui.QColor(235, 235, 235))
        f.setPointSize(9); f.setBold(True); g.setFont(f)
        g.drawText(QtCore.QRectF(bx + 8, by + 6, 266, 36), QtCore.Qt.TextWordWrap, r["title"])
        f.setBold(False); g.setFont(f)
        g.drawText(bx + 8, by + 362, "vue dans l'axe %s (%s)" % (r["axis"], Frame(r["axis"]).label))
    # Tableau.
    y = 800
    f.setPointSize(10); g.setFont(f)
    for r in list(results) + list(extra):
        g.setPen(QtGui.QColor(235, 235, 235))
        f.setBold(True); g.setFont(f)
        g.drawText(20, y, r["title"])
        f.setBold(False); g.setFont(f)
        i = r["info"]
        g.setPen(QtGui.QColor(255, 160, 96) if i["min3d"] < 25 or i["crossed"] else QtGui.QColor(200, 205, 210))
        g.drawText(QtCore.QRectF(20, y + 6, W - 40, 40), QtCore.Qt.TextWordWrap, summary(r))
        y += 72
    g.end()
    assert img.save(path)
    print(path)


EXTRA = [
    ("D bis. Même dessin, respecter : non (densité libre)", "+Y", False, CASES[3][3]),
]


if __name__ == "__main__":
    results = [run_case(*c) for c in CASES]
    extra = [run_case(*c) for c in EXTRA]
    for r in results + extra:
        print(r["title"])
        print("   ", summary(r))
    if OUT:
        sheet(results, os.path.join(OUT, "23-essai-scan-perceuse.png"), extra)
