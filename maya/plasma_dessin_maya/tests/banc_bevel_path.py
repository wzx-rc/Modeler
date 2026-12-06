"""Banc du Bevel Path (v0.26.0) sur le scan du jerrycan, hors Maya.

Un clic sur le gros arrondi du flanc gauche (vu de face, comme dans Maya) :
lecture de ses deux bords tout autour de la face, traits en travers aux coins,
puis maillage de l'arrondi. Planches dans essais_hors_maya/bevel_path_v0260/.

    python tests/banc_bevel_path.py [racine] [dossier de sortie]
"""
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(HERE)
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "essais_hors_maya", "bevel_path_v0260")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, sys.argv[:1]
import banc_jerrycan as bj          # noqa: E402
sys.argv = _argv

from plasma_dessin.core import bevel_path as bpm      # noqa: E402
from plasma_dessin.core import assembly              # noqa: E402

OFFSET = 0.1
CLICK = (-16.5, 20.0)      # vu de face (+Z), sur l'arrondi du flanc gauche


def click(surf, x, y):
    return surf.ray_hit((x, y, 60.0), (0.0, 0.0, -1.0))


def gap(surf, verts, normals):
    out = []
    for v, n in zip(verts, normals):
        f = bpm.foot(surf, v, n, 1.0)
        if f is not None:
            out.append(abs(math.sqrt(sum((v[k] - f[0][k]) ** 2 for k in range(3))) - OFFSET))
    out.sort()
    return out[len(out) // 2], out[int(len(out) * 0.95)], out[-1], len(verts) - len(out)


def vertex_normals(verts, faces):
    acc = [[0.0, 0.0, 0.0] for _ in verts]
    for f in faces:
        p = [verts[i] for i in f]
        n = bj.cross(bj.sub(p[2], p[0]), bj.sub(p[3], p[1]))
        for i in f:
            for k in range(3):
                acc[i][k] += n[k]
    out = []
    for a in acc:
        ln = math.sqrt(sum(x * x for x in a)) or 1.0
        out.append(tuple(x / ln for x in a))
    return out


def render(path, surf, verts, faces, bp, yaw, pitch, size=(1400, 1500), scale=27.0, center=(0.5, 22.7, 0.0),
           ss=2):
    from PIL import Image, ImageDraw
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))

    def turn(p):
        x, y, z = p[0] - center[0], p[1] - center[1], p[2] - center[2]
        x, z = x * cy + z * sy, -x * sy + z * cy
        y, z = y * cp - z * sp, y * sp + z * cp
        return x, y, z
    w, h = size[0] * ss, size[1] * ss
    light = (0.35, 0.5, 0.8)
    ln = math.sqrt(sum(a * a for a in light))
    light = tuple(a / ln for a in light)

    def scr(a):
        return (w / 2 + a[0] * scale * ss, h / 2 - a[1] * scale * ss)
    items = []
    for kind, vs, fs in (("scan", surf.v, surf.t), ("mesh", verts, faces)):
        rot = [turn(p) for p in vs]
        for q in fs:
            p = [rot[i] for i in q]
            n = bj.cross(bj.sub(p[1], p[0]), bj.sub(p[2], p[0])) if len(q) == 3 else \
                bj.cross(bj.sub(p[2], p[0]), bj.sub(p[3], p[1]))
            l = math.sqrt(sum(x * x for x in n)) or 1.0
            if n[2] / l < (0.0 if kind == "scan" else 0.05):
                continue
            sh = abs(sum(n[j] / l * light[j] for j in range(3)))
            col = (150, 150, 150) if kind == "scan" else (92, 157, 255)
            # the mesh lies on the scan, at the offset: drawn over it (its back faces are culled)
            z = sum(a[2] for a in p) / len(p) + (1000.0 if kind == "mesh" else 0.0)
            items.append((z, [scr(a) for a in p], tuple(int(c * (0.45 + 0.55 * sh)) for c in col), kind))
    items.sort(key=lambda it: it[0])
    im = Image.new("RGB", (w, h), (38, 40, 46))
    d = ImageDraw.Draw(im)
    for _z, poly, col, kind in items:
        d.polygon(poly, fill=col)
        if kind == "mesh":
            d.line(poly + [poly[0]], fill=(15, 35, 85), width=ss)
    # rails and ticks on top
    for rail in (bp.rail_a, bp.rail_b):
        pts = [scr(turn(p)) for p in rail + ([rail[0]] if bp.closed else [])]
        d.line(pts, fill=(80, 230, 120), width=2 * ss)
    for a, b in bp.tick_segments():
        d.line([scr(turn(a)), scr(turn(b))], fill=(255, 90, 70), width=3 * ss)
    im.resize(size, Image.LANCZOS).save(path)


def main():
    surf = bj.load_scan()
    hit = click(surf, *CLICK)
    t0 = time.time()
    bp = bpm.trace(surf, hit[0], hit[1], view=(0.0, 0.0, -1.0))
    t_trace = time.time() - t0
    if bp is None:
        print("rien lu :", bpm.trace.why)
        return None
    t0 = time.time()
    verts, faces, info = bpm.strip(surf, bp, rounding=4, offset=OFFSET)
    t_strip = time.time() - t0
    rep = assembly.mesh_report(verts, faces)
    med, p95, worst, lost = gap(surf, verts, vertex_normals(verts, faces))
    face_side = [s.a for s in bp.stations]
    print("lecture : %.2f s, %d coupes, %s, %.1f cm de long, arrondi %.0f° sur %.2f cm, %d traits en travers"
          % (t_trace, len(bp.stations), "boucle fermée" if bp.closed else "ouvert", bp.length(), bp.mean_turn(),
             bp.mean_width(), len(bp.ticks)))
    print("bord côté face : z de %.2f à %.2f" % (min(p[2] for p in face_side), max(p[2] for p in face_side)))
    print("maillage : %.2f s, %d quads (%d colonnes x %d), angles %.0f° à %.0f°, %s"
          % (t_strip, rep["quads"], info["columns"], info["segments"], rep["min_angle"], rep["max_angle"],
             "fermé" if rep["watertight"] else "%d arêtes de bord" % rep["border_edges"]))
    print(info)
    print("écart au scan (hors offset) : médiane %.3f, p95 %.3f, max %.3f cm, %d sommets sans scan"
          % (med, p95, worst, lost))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        render(os.path.join(OUT, "bevel_path_3_4.png"), surf, verts, faces, bp, 35, -15)
        render(os.path.join(OUT, "bevel_path_coin_bas_gauche.png"), surf, verts, faces, bp, 40, -20,
               size=(1200, 1100), scale=110.0, center=(-15.5, 2.5, 7.5))
        render(os.path.join(OUT, "bevel_path_dessus.png"), surf, verts, faces, bp, 20, 40,
               size=(1400, 1000), scale=30.0, center=(0.5, 38.0, 0.0))
        print("planches :", OUT)
    return bp, verts, faces, info, rep


if __name__ == "__main__":
    main()
