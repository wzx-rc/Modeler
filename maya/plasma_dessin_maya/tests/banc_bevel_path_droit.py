"""Banc v0.30.0 : Bevel Path en lignes droites et virages (Romain, 15 h 09), hors Maya.

Le même clic que banc_bevel_path.py sur le gros arrondi de la face du jerrycan ;
le chemin lu est réduit à ses points de force (coins + rayon) puis refait :
morceaux droits (rouge) et virages (jaune), bande de quads sans les vagues du scan.
Planches dans essais_hors_maya/bevel_path_v0300/.

    python tests/banc_bevel_path_droit.py [racine] [dossier de sortie]
"""
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(HERE)
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "essais_hors_maya", "bevel_path_v0300")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, sys.argv[:1]
import banc_bevel_path as bb        # noqa: E402
sys.argv = _argv

from plasma_dessin.core import assembly               # noqa: E402
from plasma_dessin.core import bevel_path as bpm      # noqa: E402

RED, YELLOW, GREEN, WHITE = (235, 60, 50), (250, 200, 40), (80, 230, 120), (255, 255, 255)


def render(path, surf, verts, faces, bp, yaw, pitch, size, scale, center, force=None, ss=2):
    from PIL import Image, ImageDraw
    bb.render(path, surf, verts, faces, bp, yaw, pitch, size=size, scale=scale, center=center, ss=ss)
    im = Image.open(path).resize((size[0] * ss, size[1] * ss))
    d = ImageDraw.Draw(im)
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    w, h = size[0] * ss, size[1] * ss

    def scr(p):
        x, y, z = p[0] - center[0], p[1] - center[1], p[2] - center[2]
        x, z = x * cy + z * sy, -x * sy + z * cy
        y, z = y * cp - z * sp, y * sp + z * cp
        return (w / 2 + x * scale * ss, h / 2 - y * scale * ss)
    st = bp.stations
    n = len(st)
    pieces = getattr(bp, "pieces", None) or [(0, n - 1 + (1 if bp.closed else 0), "raw")]
    for i0, i1, kind in pieces:
        col = RED if kind == "line" else YELLOW if kind == "turn" else GREEN
        for side in ("a", "b"):
            pts = [scr(getattr(st[i % n], side)) for i in range(i0, i1 + 1)]
            if len(pts) >= 2:
                d.line(pts, fill=col, width=3 * ss)
    if force:
        for c in force["corners"]:
            x, y = scr(c)
            r = 7 * ss
            d.ellipse([x - r, y - r, x + r, y + r], outline=WHITE, width=2 * ss)
    im.resize(size, Image.LANCZOS).save(path)


def main():
    surf = bb.bj.load_scan()
    hit = bb.click(surf, *bb.CLICK)
    bp = bpm.trace(surf, hit[0], hit[1], view=(0.0, 0.0, -1.0))
    t0 = time.time()
    force = bpm.rectify(bp)
    nb = bpm.rebuild(force)
    t = time.time() - t0
    print("lu : %d coupes ; refait en %.3f s : %d points de force, %d coupes" % (
        len(bp.stations), t, len(force["corners"]), len(nb.stations)))
    for c, r in zip(force["corners"], nb.force["radii"]):
        print("  coin (%.2f, %.2f, %.2f) rayon %.2f" % (c[0], c[1], c[2], r))
    res = {}
    for name, path in (("lu", bp), ("droit", nb)):
        v, f, info = bpm.strip(surf, path, rounding=4, offset=bb.OFFSET)
        rep = assembly.mesh_report(v, f)
        med, p95, worst, lost = bb.gap(surf, v, bb.vertex_normals(v, f))
        res[name] = (v, f, path)
        print("%s : %d quads, angles %.0f-%.0f°, écart au scan médiane %.3f p95 %.3f max %.3f cm" % (
            name, rep["quads"], rep["min_angle"], rep["max_angle"], med, p95, worst))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        for name in ("lu", "droit"):
            v, f, path = res[name]
            fc = force if name == "droit" else None
            render(os.path.join(OUT, "%s_face.png" % name), surf, v, f, path, 0, 0, (900, 1150), 21.0,
                   (0.5, 24.0, 0.0), fc)
            render(os.path.join(OUT, "%s_3_4.png" % name), surf, v, f, path, 35, -15, (900, 1150), 19.0,
                   (0.5, 23.0, 0.0), fc)
            render(os.path.join(OUT, "%s_coin_haut.png" % name), surf, v, f, path, 25, -10, (900, 700), 60.0,
                   (8.0, 42.0, 6.0), fc)
        from PIL import Image
        for view in ("face", "3_4", "coin_haut"):
            a = Image.open(os.path.join(OUT, "lu_%s.png" % view))
            b = Image.open(os.path.join(OUT, "droit_%s.png" % view))
            im = Image.new("RGB", (a.width + b.width + 12, a.height), (20, 20, 24))
            im.paste(a, (0, 0))
            im.paste(b, (a.width + 12, 0))
            im.save(os.path.join(OUT, "comparaison_%s.png" % view))
        print("planches :", OUT)
    return bp, nb, force


if __name__ == "__main__":
    main()
