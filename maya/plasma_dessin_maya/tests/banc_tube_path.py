"""Banc du Tube Path (v0.32.0) sur la poignée du jerrycan, hors Maya.

Un clic sur la poignée (vue de face, comme dans Maya) : le tube est suivi dans
les deux sens, une coupe en travers à chaque pas ; puis les coupes de début / fin
glissées, et le tube de quads (Fill). Planches dans essais_hors_maya/tube_path_v0320/.

    python tests/banc_tube_path.py [racine] [dossier de sortie]
"""
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(HERE)
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ROOT, "essais_hors_maya", "tube_path_v0340")
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, sys.argv[:1]
import banc_jerrycan as bj          # noqa: E402
sys.argv = _argv

from plasma_dessin.core import assembly              # noqa: E402
from plasma_dessin.core import tube_path as tpm      # noqa: E402

CLICKS = ((0.0, 44.2), (5.0, 44.2), (-2.0, 44.2), (2.0, 44.2), (-4.0, 44.2), (3.0, 44.2))  # de face (+Z), sur la poignée
GREEN, WHITE, GREY, SAND = (80, 230, 120), (250, 250, 250), (140, 145, 150), (242, 190, 115)


def hit_front(surf, x, y):
    h = surf.ray_hit((x, y, 60.0), (0.0, 0.0, -1.0))
    if h is None:
        return None
    n = h[1] if h[1][2] > 0 else tuple(-c for c in h[1])
    return h[0], n


def render(path, surf, verts, faces, lines, yaw, pitch, size, scale, center, ss=2):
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
            if kind == "scan" and n[2] / l < 0.0:
                continue
            if kind == "mesh" and n[2] / l < 0.05:
                continue
            sh = abs(sum(n[j] / l * light[j] for j in range(3)))
            col = (150, 150, 150) if kind == "scan" else (92, 157, 255)
            z = sum(a[2] for a in p) / len(p) + (1000.0 if kind == "mesh" else 0.0)
            items.append((z, [scr(a) for a in p], tuple(int(c * (0.45 + 0.55 * sh)) for c in col), kind))
    items.sort(key=lambda it: it[0])
    im = Image.new("RGB", (w, h), (38, 40, 46))
    d = ImageDraw.Draw(im)
    for _z, poly, col, kind in items:
        d.polygon(poly, fill=col)
        if kind == "mesh":
            d.line(poly + [poly[0]], fill=(15, 35, 85), width=ss)
    for pts, col, width in lines:
        d.line([scr(turn(p)) for p in pts], fill=col, width=width * ss)
    im.resize(size, Image.LANCZOS).save(path)


def overlay(tp, read_all=True):
    out = []
    L = tp.length()
    a, b = tp.span()
    if read_all and a > 1e-6:
        out.append((tp.centre_line(0.0, a, 12), GREY, 2))
    if read_all and b < L - 1e-6:
        out.append((tp.centre_line(b, L, 12), GREY, 2))
    for wl in tp.wall_lines(4):
        out.append((wl, GREEN, 2))
    out.append((tp.centre_line(), GREEN, 3))
    out.append((tp.ring(a), WHITE, 3))
    out.append((tp.ring(b), WHITE, 3))
    return out


def main():
    surf = bj.load_scan()
    found = None
    every = []
    for x, y in CLICKS:
        p, n = hit_front(surf, x, y)
        t0 = time.time()
        tp = tpm.trace(surf, p, n)
        dt = time.time() - t0
        if tp is None:
            print("clic (%.1f, %.1f) : rien (%s)" % (x, y, tpm.trace.why))
            continue
        ends = tp.centre_line()
        vv, ff, _i = tpm.tube_mesh(tp, around=16, offset=0.05)
        rr = assembly.mesh_report(vv, ff)
        print("clic (%.1f, %.1f) : %d coupes en %.2f s, %.2f cm de long, rayon %.2f, de (%.2f, %.2f) à (%.2f, %.2f),"
              " %d quads %.0f-%.0f°" % (x, y, len(tp.cuts), dt, tp.length(), tp.radius(), ends[0][0], ends[0][1],
                                        ends[-1][0], ends[-1][1], rr["quads"], rr["min_angle"], rr["max_angle"]))
        every.append((x, tp, vv, ff, rr))
        if found is None or tp.length() > found.length():
            found = tp                  # the longest read is shown
    tp = found
    prof = tp.cuts[len(tp.cuts) // 2].profile
    print("coupe du milieu : paroi de %.2f à %.2f cm du centre (ovale)" % (min(prof), max(prof)))
    v, f, info = tpm.tube_mesh(tp, around=16, offset=0.05)
    rep = assembly.mesh_report(v, f)
    print("Fill : %d quads, %d anneaux x 16, angles %.0f-%.0f°" % (rep["quads"], info["rings"], rep["min_angle"],
                                                                 rep["max_angle"]))
    # start / end cuts pulled in by 1.5 cm, as with the handles
    L = tp.length()
    tp2 = tpm.TubePath.from_dict(tp.to_dict())
    tp2.start, tp2.end = 0.0, L
    v2, f2, info2 = tpm.tube_mesh(tp2, around=16, offset=0.05)
    print("tube entier : %d quads, %.2f cm" % (len(f2), info2["length"]))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        c = tp.at(0.5 * L)[0]
        views = (("face", 0, 0, (1000, 700), 55.0), ("3_4", 35, -25, (1000, 700), 50.0))
        for name, yaw, pitch, size, scale in views:
            render(os.path.join(OUT, "1_clic_%s.png" % name), surf, [], [], overlay(tp), yaw, pitch, size, scale, c)
            render(os.path.join(OUT, "2_coupes_glissees_%s.png" % name), surf, [], [], overlay(tp2), yaw, pitch,
                   size, scale, c)
            render(os.path.join(OUT, "3_fill_%s.png" % name), surf, v2, f2, [], yaw, pitch, size, scale, c)
        render(os.path.join(OUT, "0_bidon_entier.png"), surf, v2, f2, overlay(tp2), 25, -15, (900, 1000), 19.0,
               (0.5, 23.0, 0.0))
        # v0.33.1: the tube read from each click (same handle, six clicks)
        for x, t, vv, ff, rr in every:
            render(os.path.join(OUT, "4_clic_x%+.0f.png" % x), surf, vv, ff, overlay(t), 25, -15, (700, 520), 50.0,
                   tp.at(0.5 * L)[0])
        # v0.34.0: rings pulled. The tube read on the bar only, then its two
        # rings pulled outward: the scan is read further (elbow, leg), round tube
        short = tpm.TubePath([q for q in every[0][1].cuts if -4.0 <= q.c[0] <= 6.0 and q.c[1] > 43.5])
        vs, fs, _i = tpm.tube_mesh(short, around=16, offset=0.05)
        render(os.path.join(OUT, "5_anneaux_avant.png"), surf, vs, fs, overlay(short), 25, -15, (900, 650), 50.0,
               tp.at(0.5 * L)[0])
        t0 = time.time()
        steps = 0
        while steps < 60:
            a0, b0 = len(short.cuts), short.length()
            tpm.extend(surf, short, True, 0.6)
            tpm.extend(surf, short, False, 0.6)
            steps += 1
            if len(short.cuts) == a0:
                break
        short.start, short.end = 0.0, short.length()
        v3, f3, _i = tpm.tube_mesh(short, around=16, offset=0.05)
        r3 = assembly.mesh_report(v3, f3)
        print("anneaux tirés : %d pas en %.2f s (%.0f ms le pas), %.2f cm, %d quads, angles %.0f-%.0f°" % (
            steps, time.time() - t0, 1000.0 * (time.time() - t0) / max(1, steps), short.length(), r3["quads"],
            r3["min_angle"], r3["max_angle"]))
        render(os.path.join(OUT, "5_anneaux_tires.png"), surf, v3, f3, overlay(short), 25, -15, (900, 650), 50.0,
               tp.at(0.5 * L)[0])
        print("planches :", OUT)
    return tp


if __name__ == "__main__":
    main()
