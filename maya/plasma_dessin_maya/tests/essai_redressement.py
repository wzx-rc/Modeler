"""Essai du redressement « hard surface » sur le scan d'engrenage épais (hors Maya).

python essai_redressement.py <racine> [<dossier_sortie>]

A. Suit le scan (v0.12) : dessus et dessous relevés sur le scan, raccords.
B. A + Redresser (tolérance 5 %).
C. Plan de dessin : dessus et dessous dessinés sur un plan ajusté sur le scan
   d'un clic, raccords, puis Redresser (tolérance 5 %).

Mesures sur la forme idéale connue de l'engrenage (pas sur l'algorithme) :
planéité du dessus et du dessous (écart de hauteur), planéité des flancs
(écart de distance au contour des dents), alésage (écart de rayon), droiture
des arêtes verticales, et toujours : étanchéité, rien dans la matière.
"""
import math
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None

from plasma_dessin.core import assembly, fill, straighten as st  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, fit_plane  # noqa: E402
import essai_engrenage as E  # noqa: E402
import scan_engrenage as SG  # noqa: E402

TOL = 0.05


def face(axis, comps, plane_at=None):
    lf = Lifter(SG.surface(), offset=E.OFFSET, frame=Frame(axis))
    plane_info = None
    if plane_at is not None:
        plane, plane_info = fit_plane(SG.surface(), lf.frame, plane_at, 0.8)
        lf.set_plane(plane)
    res = assembly.fill_regions(comps)
    v3 = lf.lift_all(res.vertices)
    faces = fill.faces_y_up(res)
    if lf.frame.uv_cross_w() > 0:
        faces = [tuple(reversed(f)) for f in faces]
    return res, v3, faces, plane_info


def build(plane=False):
    comps = E.drawing()
    at = (4.3, 0.0) if plane else None  # clic sur la toile, entre le moyeu et les dents
    top, vt, ft, pt = face("+Y", comps, at)
    bot, vb, fb, pb = face("-Y", comps, at)
    k = len(vt)
    verts = vt + vb
    faces = ft + [tuple(i + k for i in f) for f in fb]
    verts, faces, info = assembly.connect_loops(verts, faces, surface=SG.surface(), offset=E.OFFSET)
    kind = ["dessus"] * k + ["dessous"] * k + ["raccord"] * (len(verts) - 2 * k)
    groups = [(range(0, k), plane), (range(k, 2 * k), plane)]  # données du dessin
    return {"verts": verts, "faces": faces, "kind": kind, "groups": groups, "band": info,
            "plane_info": (pt, pb), "top": top}


def measure(verts, faces, kind):
    top = [verts[i][1] for i, k in enumerate(kind) if k == "dessus"]
    bot = [verts[i][1] for i, k in enumerate(kind) if k == "dessous"]
    nbr = {}
    for f in faces:
        for a in range(len(f)):
            x, y = f[a], f[(a + 1) % len(f)]
            nbr.setdefault(x, set()).add(y)
            nbr.setdefault(y, set()).add(x)
    # Arêtes verticales des raccords : écart du sommet du milieu à la droite
    # qui joint ses voisins du dessus et du dessous.
    edge_dev = {"flanc": 0.0, "alesage": 0.0}
    bore = []
    for i, k in enumerate(kind):
        if k != "raccord":
            continue
        p = verts[i]
        zone = "alesage" if math.hypot(p[0], p[2]) < (SG.BORE + 3.4) / 2 else "flanc"
        if zone == "alesage":
            bore.append(math.hypot(p[0], p[2]))
        up = max(nbr[i], key=lambda j: verts[j][1])
        dn = min(nbr[i], key=lambda j: verts[j][1])
        a, b = verts[up], verts[dn]
        ab = st._sub(b, a)
        L = st._len(ab)
        if L < 1e-9:
            continue
        d = st._sub(p, a)
        edge_dev[zone] = max(edge_dev[zone], st._len(st._sub(d, st._mul(ab, st._dot(d, ab) / (L * L)))))
    # Pli des flancs : angle entre deux quads de raccord l'un au-dessus de l'autre.
    normals = [st._unit(st._face_normal(verts, f)) for f in faces]
    efaces = st._edge_faces(faces)
    fold = {"flanc": 0.0, "alesage": 0.0}
    for (a, b), fl in efaces.items():
        if len(fl) != 2 or kind[a] != "raccord" or kind[b] != "raccord":
            continue
        zone = "alesage" if math.hypot(verts[a][0], verts[a][2]) < (SG.BORE + 3.4) / 2 else "flanc"
        if abs(verts[a][1] - verts[b][1]) > 0.3 * st._len(st._sub(verts[a], verts[b])):
            continue  # arête verticale : sépare deux colonnes (angle voulu)
        c = max(-1.0, min(1.0, st._dot(normals[fl[0]], normals[fl[1]])))
        fold[zone] = max(fold[zone], math.degrees(math.acos(c)))
    rep = assembly.mesh_report(verts, faces)
    cl = E.clearance_report(verts, faces)
    return {"top": max(top) - min(top), "bottom": max(bot) - min(bot), "edge": edge_dev, "fold": fold,
            "bore": max(bore) - min(bore), "report": rep, "clear": cl}


def run():
    out = []
    a = build(plane=False)
    out.append(dict(title="A. Suit le scan (v0.12)", verts=a["verts"], data=a, info=None))
    vb, ib = st.straighten(a["verts"], a["faces"], TOL, groups=a["groups"])
    out.append(dict(title="B. Suit le scan + Redresser 5 %", verts=vb, data=a, info=ib))
    c = build(plane=True)
    vc, ic = st.straighten(c["verts"], c["faces"], TOL, groups=c["groups"])
    out.append(dict(title="C. Plan de dessin + Raccorder + Redresser 5 %", verts=vc, data=c, info=ic))
    for r in out:
        r["m"] = measure(r["verts"], r["data"]["faces"], r["data"]["kind"])
    return out


def summary(r):
    m, rep, cl = r["m"], r["m"]["report"], r["m"]["clear"]
    s = ("dessus : écart de hauteur %.3f · dessous %.3f · flancs des dents : pli %.1f°, arêtes verticales à "
         "%.3f de la droite · alésage : pli %.1f°, arêtes à %.3f, écart de rayon %.3f · %d quads, étanche : %s, "
         "dans la matière : %d sommets / %d arêtes · angles %.0f° à %.0f° · distance au scan %.3f à %.3f"
         % (m["top"], m["bottom"], m["fold"]["flanc"], m["edge"]["flanc"], m["fold"]["alesage"],
            m["edge"]["alesage"], m["bore"], rep["quads"],
            "oui" if rep["watertight"] else "NON",
            cl["inside_vertices"], cl["inside_edges"], rep["min_angle"], rep["max_angle"], cl["min"], cl["max"]))
    if r["info"]:
        i = r["info"]
        s += (" · redressement : %d plans (dont %d du dessin), %d arêtes droites, %d coins vifs, déplacement "
              "moyen %.3f, max %.3f" % (i["planes"], i["drawn_planes"], i["lines"], i["corners"],
                                         i["mean_move"], i["max_move"]))
    return s


# ------------------------------------------------------------ rendu hors Maya
def section(verts, faces, theta):
    """Coupe par le demi-plan vertical d'angle theta : segments (r, y)."""
    c, s = math.cos(theta), math.sin(theta)
    nrm = (-s, 0.0, c)
    segs = []
    for f in faces:
        pts = [verts[i] for i in f]
        cut = []
        for k in range(len(pts)):
            p, q = pts[k], pts[(k + 1) % len(pts)]
            dp = p[0] * nrm[0] + p[2] * nrm[2]
            dq = q[0] * nrm[0] + q[2] * nrm[2]
            if (dp < 0) != (dq < 0):
                t = dp / (dp - dq)
                x = tuple(p[i] + (q[i] - p[i]) * t for i in range(3))
                if x[0] * c + x[2] * s > 0:
                    cut.append((x[0] * c + x[2] * s, x[1]))
        if len(cut) == 2:
            segs.append(tuple(cut))
    return segs


def sheet(results, path):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    W, H = 1600, 1300
    img = QtGui.QImage(W, H, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(27, 32, 39))
    g = QtGui.QPainter(img)
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font()
    f.setPointSize(13); g.setFont(f); g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(14, 28, "Redressement hard surface sur le scan d'engrenage épais · tolérance 5 % · RENDUS HORS MAYA")
    f.setPointSize(10); g.setFont(f)
    s = SG.surface()
    scan = {"verts": s.v, "faces": s.t}
    # Ligne 1 : vue 3/4 zoomée sur deux dents, maillage seul, A / B / C.
    for col, r in enumerate(results):
        bx, by, bw, bh = 10 + col * 530, 44, 520, 400
        g.fillRect(bx, by, bw, bh, QtGui.QColor(68, 68, 68))
        g.setClipRect(bx, by, bw, bh)
        cam = E.Cam((-0.35, -0.55, -1.0), (0, 1, 0), 0, 0, 82)
        focus = (0.0, SG.THICK / 2, 5.0)
        cam.cx = bx + bw / 2 - cam.s * st._dot(focus, cam.r)
        cam.cy = by + bh / 2 + cam.s * st._dot(focus, cam.u)
        E.draw(g, cam, {"verts": r["verts"], "faces": r["data"]["faces"],
                        "parts": [("dessus" if r["data"]["kind"][fc[0]] == "dessus" and
                                   all(r["data"]["kind"][i] == "dessus" for i in fc) else
                                   "dessous" if all(r["data"]["kind"][i] == "dessous" for i in fc) else "raccord")
                                  for fc in r["data"]["faces"]]},
               QtCore, QtGui, scan=False, mesh=True, alpha=255)
        g.setClipping(False)
        g.setPen(QtGui.QColor(235, 235, 235))
        f.setBold(True); g.setFont(f)
        g.drawText(bx + 8, by + 18, r["title"])
        f.setBold(False); g.setFont(f)
        g.drawText(bx + 8, by + bh - 8, "maillage seul, vue 3/4 sur deux dents")
    # Ligne 2 : coupes radiales (scan gris, maillage coloré) à travers une dent.
    theta = math.radians(10.5 * 1.0 + 30 * 3 + 15)  # milieu du bout d'une dent
    for col, r in enumerate(results):
        bx, by, bw, bh = 10 + col * 530, 456, 520, 330
        g.fillRect(bx, by, bw, bh, QtGui.QColor(36, 42, 50))
        scan_cut = section(scan["verts"], scan["faces"], theta)
        xs = [q[0] for seg in scan_cut for q in seg]
        ys = [q[1] for seg in scan_cut for q in seg]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        sc = min((bw - 60) / max(x1 - x0, 1e-6), (bh - 90) / max(y1 - y0, 1e-6))
        ox = bx + bw / 2 - (x0 + x1) / 2 * sc
        oy = by + bh / 2 + 4 + (y0 + y1) / 2 * sc

        def px(p):
            return QtCore.QPointF(ox + p[0] * sc, oy - p[1] * sc)
        g.setClipRect(bx, by, bw, bh)
        g.setPen(QtGui.QPen(QtGui.QColor(150, 150, 150), 1.2))
        for a, b in scan_cut:
            g.drawLine(px(a), px(b))
        g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2.0))
        for a, b in section(r["verts"], r["data"]["faces"], theta):
            g.drawLine(px(a), px(b))
        g.setClipping(False)
        g.setPen(QtGui.QColor(235, 235, 235))
        g.drawText(bx + 8, by + 18, "Coupe radiale à travers une dent (gris : scan, vert : maillage)")
        g.drawText(bx + 8, by + bh - 10, "alésage à gauche, bout de la dent à droite · échelle x%.0f" % sc)
    # Ligne 3 : vue d'ensemble de C avec le scan.
    r = results[-1]
    bx, by, bw, bh = 10, 798, 700, 380
    g.fillRect(bx, by, bw, bh, QtGui.QColor(68, 68, 68))
    g.setClipRect(bx, by, bw, bh)
    cam = E.Cam((-0.9, -1.0, -1.3), (0, 1, 0), 0, 0, 30)
    focus = (0.0, SG.THICK / 2, 0.0)
    cam.cx = bx + bw / 2 - cam.s * st._dot(focus, cam.r)
    cam.cy = by + bh / 2 + cam.s * st._dot(focus, cam.u)
    parts = [("dessus" if all(r["data"]["kind"][i] == "dessus" for i in fc) else
              "dessous" if all(r["data"]["kind"][i] == "dessous" for i in fc) else "raccord")
             for fc in r["data"]["faces"]]
    E.draw(g, cam, {"verts": r["verts"], "faces": r["data"]["faces"], "parts": parts}, QtCore, QtGui,
           scan=True, mesh=True, alpha=230)
    g.setClipping(False)
    g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(bx + 8, by + 18, "C : ensemble sur le scan")
    # Plan de dessin : grille sur le dessus.
    bx2 = 720
    g.fillRect(bx2, by, 870, bh, QtGui.QColor(36, 42, 50))
    pt = r["data"]["plane_info"][0]
    lines = ["Plan de dessin ajusté d'un clic sur le scan (dessus) : %d rayons, %d gardés, écart quadratique %.4f, "
             "inclinaison %.2f°" % (pt["samples"], pt["kept"], pt["rms"], pt["tilt"])] if pt else []
    y = by + 22
    g.setPen(QtGui.QColor(200, 205, 210))
    for t in lines:
        g.drawText(QtCore.QRectF(bx2 + 10, y - 14, 850, 40), QtCore.Qt.TextWordWrap, t)
        y += 34
    for res in results:
        g.setPen(QtGui.QColor(235, 235, 235))
        f.setBold(True); g.setFont(f)
        g.drawText(bx2 + 10, y, res["title"])
        f.setBold(False); g.setFont(f)
        ok = res["m"]["report"]["watertight"] and not res["m"]["clear"]["inside_vertices"]
        g.setPen(QtGui.QColor(200, 205, 210) if ok else QtGui.QColor(255, 160, 96))
        g.drawText(QtCore.QRectF(bx2 + 10, y + 4, 850, 80), QtCore.Qt.TextWordWrap, summary(res))
        y += 100
    g.end()
    assert img.save(path)
    print(path)


if __name__ == "__main__":
    results = run()
    for r in results:
        print(r["title"])
        print("   ", summary(r))
    if OUT:
        sheet(results, os.path.join(OUT, "28-redressement-engrenage.png"))
