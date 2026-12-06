"""Banc du retopo du jerrycan (scan de test, v0.25.0), hors Maya : mêmes calculs
que les boutons Fill (core/lignes.fill_lines) et Thickness (assembly.connect_loops).

Romain, 6 déc 2026 12 h 36 : « Fait tout le nécessaire, ajout d'outils,
modification algorithme etc pour le réussir » ; 12 h 50 : « des bevel vertex dans
les angles pour épouser les arrondis », « comment on retopo le gros bevel ? »,
« aide-toi d'analyse IA pour driver l'outil ».

Les traits viennent de la lecture du scan (carte des pentes de la face, voir
LISEZMOI v0.25.0) : contour = bord de la face plate avec un bevel par coin,
cadre guide dans la rainure carrée, un trait par bras de la croix, un trait du
coin rentrant du haut au coin du cadre.

python tests/banc_jerrycan.py <racine> <dossier_sortie>  -> tableau + planches PNG
"""
import math
import os
import struct
import sys
import zlib

ROOT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = sys.argv[2] if len(sys.argv) > 2 else None
sys.path.insert(0, ROOT)
from plasma_dessin.core import assembly, geometry as geo, lignes  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, TriangleSurface  # noqa: E402

FBX = os.path.join(ROOT, "plasma_dessin", "scans", "metal_jerrycan_1k.fbx")
OFFSET = 0.1

# ---- lecture du scan : polygone vif de la face plate (cm, vue de face) et rayon de chaque coin
SHARP = [(-15.85, 1.01), (17.05, 1.01), (17.15, 48.15), (5.44, 38.55), (-4.68, 38.46), (-15.85, 33.9)]
RADII = {0: 3.6, 1: 3.95, 2: 3.3, 5: 3.1}
BEVEL_SEGMENTS = 4
FRAME = [(-5.0, 14.65), (6.1, 14.65), (6.1, 25.9), (-5.0, 25.9)]          # axe de la rainure carrée
TIPS = {"tr": (14.3, 36.3), "tl": (-12.1, 32.4), "bl": (-13.1, 4.1), "br": (14.5, 7.4)}   # bouts des bras
SUPPORT = 0.6                                                              # demi-largeur des rainures


# ------------------------------------------------------------ FBX binaire (géométrie seule)
def read_fbx(path):
    d = open(path, "rb").read()
    if d[:20] != b"Kaydara FBX Binary  ":
        raise ValueError("not a binary FBX")
    big = struct.unpack_from("<I", d, 23)[0] >= 7500

    def node(pos):
        if big:
            end, nprops, _plen = struct.unpack_from("<QQQ", d, pos)
            pos += 24
        else:
            end, nprops, _plen = struct.unpack_from("<III", d, pos)
            pos += 12
        nl = d[pos]
        pos += 1
        name = d[pos:pos + nl].decode("ascii", "replace")
        pos += nl
        if end == 0:
            return None, pos
        props = []
        for _ in range(nprops):
            t = chr(d[pos])
            pos += 1
            if t in "YCIFDL":
                fmt = {"Y": "<h", "C": "<?", "I": "<i", "F": "<f", "D": "<d", "L": "<q"}[t]
                props.append(struct.unpack_from(fmt, d, pos)[0])
                pos += struct.calcsize(fmt)
            elif t in "fdlib":
                n, enc, clen = struct.unpack_from("<III", d, pos)
                pos += 12
                raw = d[pos:pos + clen]
                pos += clen
                if enc:
                    raw = zlib.decompress(raw)
                props.append(list(struct.unpack("<%d%s" % (n, {"f": "f", "d": "d", "l": "q", "i": "i", "b": "?"}[t]),
                                                raw)))
            else:
                n = struct.unpack_from("<I", d, pos)[0]
                pos += 4
                props.append(d[pos:pos + n])
                pos += n
        kids = []
        while pos < end:
            k, pos = node(pos)
            if k is None:
                break
            kids.append(k)
        return (name, props, kids), end

    def find(nodes, name):
        for n in nodes:
            if n[0] == name:
                yield n
            for k in find(n[2], name):
                yield k
    top, pos = [], 27
    while pos < len(d) - 200:
        n, pos = node(pos)
        if n is None:
            break
        top.append(n)
    g = next(find(top, "Geometry"))
    v = next(k[1][0] for k in g[2] if k[0] == "Vertices")
    idx = next(k[1][0] for k in g[2] if k[0] == "PolygonVertexIndex")
    verts = [(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)]
    tris, cur = [], []
    for i in idx:
        cur.append(-i - 1 if i < 0 else i)
        if i < 0:
            tris += [(cur[0], cur[k], cur[k + 1]) for k in range(1, len(cur) - 1)]
            cur = []
    return verts, tris


def load_scan():
    """Le scan comme « Import ScanTest » le pose dans Maya : cm, Y en haut, face vers +Z."""
    verts, tris = read_fbx(FBX)
    return TriangleSurface([(100 * x, 100 * z, -100 * y) for x, y, z in verts], tris, cells=96)


# ------------------------------------------------------------ les traits
def comp(i, pts, closed=False, guide=False, kind="trace"):
    return {"id": i, "type": kind, "closed": closed, "points": [tuple(map(float, p)) for p in pts],
            "data": ({"role": "guide"} if guide else {})}


def arc(i, seg=BEVEL_SEGMENTS):
    n = len(SHARP)
    return geo.fillet_corner(SHARP[i - 1], SHARP[i], SHARP[(i + 1) % n], RADII[i], seg)


def lines(seg=BEVEL_SEGMENTS):
    outline = geo.fillet_polyline(SHARP, RADII, seg, closed=True)
    ends = {"bl": arc(0, seg)[seg // 2], "br": arc(1, seg)[seg // 2 + 1], "tl": arc(5, seg)[seg // 2],
            "tr": (17.13, 37.3)}
    corner = {"tr": FRAME[2], "tl": FRAME[3], "bl": FRAME[0], "br": FRAME[1]}
    out = [comp("contour", outline, True), comp("cadre", FRAME, True, guide=True, kind="rect")]
    out += [comp("bras_" + k, [corner[k], TIPS[k], ends[k]]) for k in ("bl", "br", "tr", "tl")]
    out.append(comp("coin_haut", [SHARP[3], FRAME[2]]))
    return out


# ------------------------------------------------------------ calcul
def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def face(surf, axis):
    lf = Lifter(surf, OFFSET, "scan_jerrycan", Frame(axis))
    res, why = lignes.fill_lines(lines(), support=SUPPORT)
    if res is None:
        raise SystemExit("Fill refused: %s" % why)
    pts = lf.lift_all(res.vertices)
    faces = [tuple(f) for f in res.faces]
    a, b, c = (pts[i] for i in faces[0][:3])
    n = cross(sub(b, a), sub(c, a))
    w = lf.frame.w()
    if n[0] * w[0] + n[1] * w[1] + n[2] * w[2] < 0:
        faces = [tuple(reversed(f)) for f in faces]
    return pts, faces, res, lf


def gap_to_scan(surf, verts, faces, frame):
    """Écart du maillage au scan au milieu des quads et des arêtes (hors offset), vu dans l'axe."""
    out = []
    for f in faces:
        p = [verts[i] for i in f]
        mids = [tuple(sum(q[k] for q in p) / 4.0 for k in range(3))]
        mids += [tuple((p[k][j] + p[(k + 1) % 4][j]) / 2.0 for j in range(3)) for k in range(4)]
        for m in mids:
            u, v = frame.to2d(m)
            hit = surf.lift(frame, u, v)
            if hit is not None:
                out.append(abs(abs(m[frame.k] - hit[0][frame.k]) - OFFSET))
    out.sort()
    return out[len(out) // 2], out[int(len(out) * 0.95)], out[-1]


def body(surf, rounding=4, segments=0):
    pf, ff, res, lf = face(surf, "+Z")
    pb, fb, _res, _lf = face(surf, "-Z")
    k = len(pf)
    verts, faces = assembly.weld(list(pf) + list(pb), ff + [tuple(i + k for i in f) for f in fb])
    n_faces = len(faces)
    verts, faces, info = assembly.connect_loops(verts, faces, segments=segments, surface=surf, offset=OFFSET,
                                                rounding=rounding)
    return verts, faces, n_faces, info, res, (pf, ff, lf)


# ------------------------------------------------------------ rendu
def render(path, verts, faces, n_faces, yaw, pitch, size=(1300, 1500), scale=27.0, ss=2):
    from PIL import Image, ImageDraw
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))

    def turn(p):
        x, y, z = p[0] - 0.5, p[1] - 22.7, p[2]
        x, z = x * cy + z * sy, -x * sy + z * cy
        y, z = y * cp - z * sp, y * sp + z * cp
        return x, y, z
    w, h = size[0] * ss, size[1] * ss
    light = (0.35, 0.5, 0.8)
    ln = math.sqrt(sum(a * a for a in light))
    light = tuple(a / ln for a in light)
    rot = [turn(p) for p in verts]
    items = []
    for k, q in enumerate(faces):
        p = [rot[i] for i in q]
        n = cross(sub(p[2], p[0]), sub(p[3], p[1]))
        l = math.sqrt(sum(x * x for x in n)) or 1.0
        if n[2] / l < -0.05:
            continue
        sh = max(0.0, sum(n[j] / l * light[j] for j in range(3)))
        col = (92, 157, 255) if k < n_faces else (120, 220, 170)
        items.append((sum(a[2] for a in p) / 4.0, [(w / 2 + a[0] * scale * ss, h / 2 - a[1] * scale * ss) for a in p],
                      tuple(int(c * (0.55 + 0.5 * sh)) for c in col)))
    items.sort(key=lambda it: it[0])
    im = Image.new("RGB", (w, h), (38, 40, 46))
    d = ImageDraw.Draw(im)
    for _z, poly, col in items:
        d.polygon(poly, fill=col)
        d.line(poly + [poly[0]], fill=(20, 40, 90), width=ss)
    im.resize(size, Image.LANCZOS).save(path)


def main():
    surf = load_scan()
    print("scan : %d sommets, %d triangles" % (len(surf.v), len(surf.t)))
    verts, faces, n_faces, info, res, (pf, ff, lf) = body(surf)
    q = res.info
    med, p95, worst = gap_to_scan(surf, pf, ff, lf.frame)
    print("face : %d quads en %d patchs, angles min %.0f°, écart au scan médian %.3f, p95 %.3f, max %.3f cm"
          % (len(ff), q["lines"]["patches"], q["min_angle"], med, p95, worst))
    band = info["bands"][0]
    sh = band["shape"]
    print("bande : %d x %d, %d coupes lues sur %d, %d sommets hors scan" % (
        band["points"], band["segments"], sh["sections"], band["points"], info["missing"]))
    for u0, u1, t, kind in sh["features"]:
        print("   %-5s de %5.2f à %5.2f cm, %4.0f°" % (kind, u0, u1, t))
    print("   partage :", " ".join("%s%d" % (k[0], n) for k, n in sh["parts"] if n))
    rep = assembly.mesh_report(verts, faces)
    print("corps : %d quads, %s, angles %.0f° à %.0f°, %d arêtes de bord" % (
        rep["quads"], "fermé" if rep["watertight"] else "ouvert", rep["min_angle"], rep["max_angle"],
        rep["border_edges"]))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        render(os.path.join(OUT, "jerrycan_3_4.png"), verts, faces, n_faces, 40, -18)
        render(os.path.join(OUT, "jerrycan_dessus.png"), verts, faces, n_faces, 35, 38)
        render(os.path.join(OUT, "jerrycan_cote.png"), verts, faces, n_faces, 90, 0, size=(800, 1500))
        render(os.path.join(OUT, "jerrycan_face.png"), verts, faces, n_faces, 0, 0)
        print("planches :", OUT)
    return rep


if __name__ == "__main__":
    main()
