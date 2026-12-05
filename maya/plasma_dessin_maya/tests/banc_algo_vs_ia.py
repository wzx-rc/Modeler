"""Algo contre IA sur les 31 formes du banc (Romain, 5 déc 2026 21 h 24-21 h 25 :
« Essaie de faire tous les mêmes motifs test mais drivés par toi. Et tu me mets
en capture côte à côte Algo vs IA » ; « refais-les tous, même ceux qui ont
fonctionné »).

Gauche : le bouton Fill (assembly.fill_regions, Respect segments : oui).
Droite : le découpage choisi par moi pour chaque forme (fonctions ci-dessous),
rempli par tests/ia_outils.py.

python tests/banc_algo_vs_ia.py <racine> <dossier_sortie>
"""
import json
import math
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import banc_formes_difficiles as BF  # noqa: E402  (pose aussi la racine dans sys.path)
from ia_outils import (Outline, Mesh, ang, centroid, check_border, disk, dist, grid4,  # noqa: E402
                       lerp, mid_insert, on_outlines, patch, plen, refine, relax_best, ring, round_corner, seg,
                       stats)
from plasma_dessin.core import assembly, fill, geometry as geo  # noqa: E402

OUT = sys.argv[2] if len(sys.argv) > 2 else None
LAYOUTS = {}


def layout(name, note):
    def deco(fn):
        LAYOUTS[name] = (fn, note)
        return fn
    return deco


def comp(comps, i):
    return next(c for c in comps if c["id"] == i)


def reflex(pts):
    """Sommets rentrants d'une boucle CCW."""
    n = len(pts)
    out = []
    for i in range(n):
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
        if (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) < -1e-12:
            out.append(b)
    return out


def ccw(pts):
    pts = [tuple(p) for p in pts]
    return pts if fill.signed_area(pts) > 0 else pts[::-1]


def circle_ids(I, c, targets):
    """Indices du cercle les plus proches en angle de chaque cible, croissants et distincts."""
    n = len(I.pts)
    a0 = ang(c, I.pts[0])
    step = 2 * math.pi / n
    raw = [((ang(c, t) - a0) % (2 * math.pi)) / step for t in targets]
    ids = [int(round(r)) % n for r in raw]
    for k in range(1, len(ids)):
        while (ids[k] - ids[0]) % n <= (ids[k - 1] - ids[0]) % n and k:
            ids[k] = (ids[k] + 1) % n
    return ids


def band_sides(pts, n):
    """Côtés d'une bande band_pts : (gauche, droite), même sens."""
    pts = [tuple(p) for p in pts]
    return pts[:n], pts[n:][::-1]


# ------------------------------------------------------------ étoiles + trou
def star_ring(comps, rings=3, counts=None):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    c = centroid(I.pts)
    cuts = reflex(ccw(comp(comps, "o")["points"]))
    ids = circle_ids(I, c, cuts)
    ring(m, O, I, [(p, I.pts[i]) for p, i in zip(cuts, ids)], rings, counts=counts)
    return m


@layout("Étoile 5 + cercle 20", "1 secteur par branche, coupé aux creux, 4 x 3")
def _s1(comps):
    return star_ring(comps)


@layout("Étoile 5 creuse + cercle 20", "1 secteur par branche, coupé aux creux, 4 x 3")
def _s2(comps):
    return star_ring(comps)


@layout("Étoile 5 bevel 3 + cercle 24", "1 secteur par branche (8 segments contre 4 ou 6 du trou, transitions 3 -> 1)")
def _s3(comps):
    m = Mesh()
    o = comp(comps, "o")
    O, I = Outline.of(o), Outline.of(comp(comps, "i"))
    corners = ccw(o["data"]["corners"])
    cuts = [O.pts[O.project(p)[0]] for p in reflex(corners)]   # 1er point du segment du milieu
    ids = circle_ids(I, (0.0, 0.0), cuts)
    n = len(I.pts)
    for k in range(1, 5):   # 4 ou 6 segments du trou par branche : écart pair avec les 8 du contour
        if (ids[k] - ids[k - 1]) % n % 2:
            ids[k] = (ids[k] + 1) % n
    ring(m, O, I, [(p, I.pts[i]) for p, i in zip(cuts, ids)], 3)
    return m


@layout("Étoile 8 fine + cercle 32", "1 secteur par branche, coupé aux creux, 4 x 3")
def _s4(comps):
    return star_ring(comps)


@layout("Étoile 5 + étoile 5 intérieure", "creux relié au creux, pointe à la pointe, 4 x 3")
def _s5(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    co = reflex(ccw(comp(comps, "o")["points"]))
    ci = reflex(ccw(comp(comps, "i")["points"]))
    pairs = [(p, min(ci, key=lambda q: abs((ang((0, 0), q) - ang((0, 0), p) + math.pi) % (2 * math.pi) - math.pi)))
             for p in co]
    ring(m, O, I, pairs, 3, counts=[(4, 4)] * 5)
    return m


@layout("Étoile 6 + hexagone", "creux de l'étoile reliés aux coins de l'hexagone, 4 x 3")
def _s6(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    co = reflex(ccw(comp(comps, "o")["points"]))
    pairs = [(p, I.by_angle((0, 0), ang((0, 0), p))) for p in co]
    ring(m, O, I, pairs, 3, counts=[(4, 4)] * 6)
    return m


# ------------------------------------------------------------ croix
CROSS = [(-2, -6), (2, -6), (2, -2), (6, -2), (6, 2), (2, 2), (2, 6), (-2, 6), (-2, 2), (-6, 2), (-6, -2), (-2, -2)]


def cross_layout(comps, hole=None, ny=3, nx=4, q=1, r=0.7, s=3, rings=2):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    P = [tuple(map(float, p)) for p in CROSS]
    n = len(P)

    def unit(a, b):
        d = dist(a, b)
        return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)
    M = {k: O.pts[O.idx(O.project(P[k])[1])] for k in (2, 5, 8, 11)}
    sides = {}
    for A, C1, C2, D in ((11, 0, 1, 2), (2, 3, 4, 5), (5, 6, 7, 8), (8, 9, 10, 11)):
        arc1 = mid_insert(geo.fillet_corner(P[A], P[C1], P[C2], r, s))
        arc2 = mid_insert(geo.fillet_corner(P[C1], P[C2], P[D % n], r, s))
        u, w = unit(P[C1], P[A]), unit(P[C1], P[C2])
        Q1 = (P[C1][0] + r * (u[0] + w[0]), P[C1][1] + r * (u[1] + w[1]))
        u, w = unit(P[C2], P[C1]), unit(P[C2], P[D])
        Q2 = (P[C2][0] + r * (u[0] + w[0]), P[C2][1] + r * (u[1] + w[1]))
        MA, MD = M[A], M[D]
        ax = unit(MA, MD)

        def foot(p):
            t = (p[0] - MA[0]) * ax[0] + (p[1] - MA[1]) * ax[1]
            return (MA[0] + ax[0] * t, MA[1] + ax[1] * t)
        XA, XD = foot(Q1), foot(Q2)
        round_corner(m, Q1, arc1, q)
        round_corner(m, Q2, arc2, q)
        k = (len(arc1) - 1) // 2 + q
        # bout de la branche
        patch(m, seg(Q1, Q2, ny), seg(Q2, arc2[0], k), O.take(arc1[-1], arc2[0], ny), seg(Q1, arc1[-1], k))
        # bandes le long des deux côtés
        patch(m, O.take(MA, arc1[0], nx), seg(arc1[0], Q1, k), seg(XA, Q1, nx), seg(MA, XA, k))
        patch(m, seg(XD, Q2, nx), seg(Q2, arc2[-1], k), O.take(arc2[-1], MD, nx)[::-1], seg(XD, MD, k))
        # cœur de la branche
        patch(m, seg(XA, Q1, nx), seg(Q1, Q2, ny), seg(XD, Q2, nx), seg(XA, XD, ny))
        sides[A] = seg(MA, XA, k) + seg(XA, XD, ny)[1:] + seg(XD, MD, k)[1:]
    sb, sr, st, sl = sides[11], sides[2], sides[5], sides[8]
    if hole is None:
        patch(m, sb, sr, st[::-1], sl[::-1])
    else:
        loop = sb[:-1] + sr[:-1] + st[:-1] + sl[:-1]
        C = Outline(loop, "keep")
        H = Outline.of(hole)
        hc = ccw(hole["points"])
        nn = len(sb) - 1
        pairs = [(M[11], min(hc, key=lambda p: dist(p, (-1, -1)))), (M[2], min(hc, key=lambda p: dist(p, (1, -1)))),
                 (M[5], min(hc, key=lambda p: dist(p, (1, 1)))), (M[8], min(hc, key=lambda p: dist(p, (-1, 1))))]
        ring(m, C, H, pairs, rings, counts=[(nn, nn)] * 4)
    return m


@layout("Croix bevel 3 + carré", "carré central percé + 4 branches (cœur, bandes, coins arrondis à 3 patchs)")
def _s7(comps):
    return cross_layout(comps, hole=comp(comps, "i"))


@layout("Croix bevel seule", "carré central + 4 branches (cœur, bandes, coins arrondis à 3 patchs)")
def _s24(comps):
    return cross_layout(comps)


# ------------------------------------------------------------ rectangles arrondis
def rounded_rect(m, O, P, r, s, nx, ny, q, Qs=None, core=None):
    """P : 4 coins d'origine (CCW, coin bas-gauche d'abord). Coins arrondis à
    3 patchs, 4 bandes, cœur nx x ny (ou core(Q))."""
    arcs, Q = [], []
    for k in range(4):
        arc = geo.fillet_corner(P[k - 1], P[k], P[(k + 1) % 4], r, s)
        arcs.append(arc)
        if Qs:
            Q.append(Qs[k])
        else:
            a, b = P[k - 1], P[(k + 1) % 4]
            u = ((a[0] - P[k][0]) / dist(a, P[k]), (a[1] - P[k][1]) / dist(a, P[k]))
            w = ((b[0] - P[k][0]) / dist(b, P[k]), (b[1] - P[k][1]) / dist(b, P[k]))
            Q.append((P[k][0] + r * (u[0] + w[0]), P[k][1] + r * (u[1] + w[1])))
    kq = s // 2 + q
    for k in range(4):
        round_corner(m, Q[k], arcs[k], q)
    for k in range(4):
        n = nx if k % 2 == 0 else ny
        k2 = (k + 1) % 4
        patch(m, seg(Q[k], Q[k2], n), seg(Q[k2], arcs[k2][0], kq), O.take(arcs[k][-1], arcs[k2][0], n),
              seg(Q[k], arcs[k][-1], kq))
    if core is None:
        patch(m, seg(Q[0], Q[1], nx), seg(Q[1], Q[2], ny), seg(Q[3], Q[2], nx), seg(Q[0], Q[3], ny))
    else:
        core(Q)
    return Q


def rect_loop(Q, nx, ny):
    out = []
    for k in range(4):
        out.extend(seg(Q[k], Q[(k + 1) % 4], nx if k % 2 == 0 else ny)[:-1])
    return out


@layout("Rectangle bevel 8 + cercle 32", "coins arrondis à 3 patchs, bandes, cœur percé (10 + 6 = 16 par demi-cercle)")
def _s8(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    P = [(-7, -4.5), (7, -4.5), (7, 4.5), (-7, 4.5)]
    Qs = [(-5, -3.0), (5, -3.0), (5, 3.0), (-5, 3.0)]

    def core(Q):
        C = Outline(rect_loop(Q, 10, 6), "keep")
        ids = circle_ids(I, (0, 0), Q)
        ring(m, C, I, [(Q[k], I.pts[ids[k]]) for k in range(4)], 3)
    rounded_rect(m, O, P, 2.0, 8, 10, 6, 1, Qs=Qs, core=core)
    return m


@layout("Rectangle bevel 4 seul", "coins arrondis à 3 patchs (sommet à 3 arêtes au milieu de l'arc), bandes, grille")
def _s23(comps):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    rounded_rect(m, O, [(-7, -4.5), (7, -4.5), (7, 4.5), (-7, 4.5)], 1.6, 4, 10, 6, 1)
    return m


@layout("Bevel fort + cercle décentré", "coupé en deux à x = 0 : moitié gauche arrondie sans trou, moitié droite = anneau du trou")
def _s9(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    P = [(-6.0, -4.0), (6.0, -4.0), (6.0, 4.0), (-6.0, 4.0)]
    arcs = [geo.fillet_corner(P[k - 1], P[k], P[(k + 1) % 4], 3.0, 6) for k in range(4)]
    Q = [(-3.0, -1.0), (3.0, -1.0), (3.0, 1.0), (-3.0, 1.0)]
    q, nx, ny = 1, 3, 2
    kq = 3 + q
    Xb, Xt, B0, T0 = (0.0, -1.0), (0.0, 1.0), (0.0, -4.0), (0.0, 4.0)
    O.mark([B0, T0])
    round_corner(m, Q[0], arcs[0], q)
    round_corner(m, Q[3], arcs[3], q)
    patch(m, seg(Q[3], Q[0], ny), seg(Q[0], arcs[0][0], kq), O.take(arcs[3][-1], arcs[0][0], ny),
          seg(Q[3], arcs[3][-1], kq))
    patch(m, O.take(arcs[0][-1], B0, nx), seg(B0, Xb, kq), seg(Q[0], Xb, nx), seg(arcs[0][-1], Q[0], kq))
    patch(m, seg(Q[3], Xt, nx), seg(Xt, T0, kq), O.take(T0, arcs[3][0], nx)[::-1], seg(Q[3], arcs[3][0], kq))
    patch(m, seg(Q[0], Xb, nx), seg(Xb, Xt, ny), seg(Q[3], Xt, nx), seg(Q[0], Q[3], ny))
    cut = seg(T0, Xt, kq) + seg(Xt, Xb, ny)[1:] + seg(Xb, B0, kq)[1:]
    right = [O.pts[k] for k in O.path(B0, T0)] + cut[1:-1]
    Ro = Outline(right, "keep")
    c = (2.6, 1.2)
    tg = [B0, arcs[1][3], arcs[2][3], T0]
    # 4 / 7 / 5 / 8 segments du trou contre 4 / 7 / 4->5 / 10 : la coupe x = 0
    # (10 segments, partagée avec la moitié gauche) garde ses points.
    ids = [16, 20, 3, 8]
    ring(m, Ro, I, [(tg[k], I.pts[ids[k]]) for k in range(4)], 3)
    return m


# ------------------------------------------------------------ grands paths tordus
@layout("Grand S + petit cercle", "la bande suivie de bout en bout (4 quads de large), le trou dans un bloc carré")
def _s10(comps):
    m = Mesh()
    o = comp(comps, "o")
    I = Outline.of(comp(comps, "i"))
    Lp, Rp = band_sides(o["points"], 48)
    k0, k1, w = 9, 15, 4
    X = {k: seg(Rp[k], Lp[k], w) for k in (0, k0, k1, 47)}
    patch(m, Rp[:k0 + 1], X[k0], Lp[:k0 + 1], X[0])
    patch(m, Rp[k1:], X[47], Lp[k1:], X[k1])
    loop = Rp[k0:k1] + X[k1][:-1] + Lp[k0 + 1:k1 + 1][::-1] + X[k0][::-1][:-1]
    H = Outline(loop, "keep")
    tg = [Rp[k0], Rp[k1], Lp[k1], Lp[k0]]
    ids = circle_ids(I, BF.SNAKE[12], tg)
    ring(m, H, I, [(tg[k], I.pts[ids[k]]) for k in range(4)], 2)
    return m


@layout("Grand S + S intérieur", "deux bandes parallèles le long du S + 2 bouts en U (3 transitions chacun)")
def _s11(comps):
    m = Mesh()
    Lp, Rp = band_sides(comp(comps, "o")["points"], 48)
    Li, Ri = band_sides(comp(comps, "i")["points"], 40)
    r = 2
    patch(m, Li, seg(Li[-1], Lp[43], r), Lp[4:44], seg(Li[0], Lp[4], r))
    patch(m, Ri, seg(Ri[-1], Rp[43], r), Rp[4:44], seg(Ri[0], Rp[4], r))
    patch(m, seg(Ri[0], Li[0], 3), seg(Li[0], Lp[4], r), Rp[:5][::-1] + Lp[:5], seg(Ri[0], Rp[4], r))
    patch(m, seg(Ri[-1], Li[-1], 3), seg(Li[-1], Lp[43], r), Rp[43:] + Lp[43:][::-1], seg(Ri[-1], Rp[43], r))
    return m


def macro(m, xs, ys, nx, ny, cells=None, holes=None, rings=2):
    cells = cells or [(i, j) for i in range(len(nx)) for j in range(len(ny))]
    holes = holes or {}
    for i, j in cells:
        P00, P10, P11, P01 = (xs[i], ys[j]), (xs[i + 1], ys[j]), (xs[i + 1], ys[j + 1]), (xs[i], ys[j + 1])
        if (i, j) in holes:
            I, c = holes[(i, j)]
            loop = (seg(P00, P10, nx[i])[:-1] + seg(P10, P11, ny[j])[:-1] + seg(P11, P01, nx[i])[:-1]
                    + seg(P01, P00, ny[j])[:-1])
            C = Outline(loop, "keep")
            tg = [P00, P10, P11, P01]
            ids = circle_ids(I, c, tg)
            ring(m, C, I, [(tg[k], I.pts[ids[k]]) for k in range(4)], rings,
                 counts=[(nx[i], nx[i]), (ny[j], ny[j]), (nx[i], nx[i]), (ny[j], ny[j])])
        else:
            grid4(m, P00, P10, P11, P01, nx[i], ny[j])


@layout("U profond + cercle", "5 blocs en grille (le trou dans le bloc du fond), 3 / 6 / 3 x 2 / 7")
def _s12(comps):
    m = Mesh()
    I = Outline.of(comp(comps, "i"))
    macro(m, [-6, -3, 3, 6], [-5, -2, 5], [3, 6, 3], [2, 7], cells=[(0, 0), (1, 0), (2, 0), (0, 1), (2, 1)],
          holes={(1, 0): (I, (0.0, -3.5))})
    return m


@layout("Bande 20:1 + fente", "anneau de 4 secteurs, coins du cadre reliés au milieu des arrondis de la fente")
def _s13(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    oc = [(-10, -0.9), (10, -0.9), (10, 0.9), (-10, 0.9)]
    ic = [I.project(p)[1] for p in [(-8, -0.35), (8, -0.35), (8, 0.35), (-8, 0.35)]]
    ring(m, O, I, list(zip(oc, ic)), 2, h=1.0)
    return m


@layout("Contour en dents de scie + rectangle", "anneau de 4 secteurs : chaque dent descend sur le rectangle, 8 / 4 x 3")
def _s14(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    ring(m, O, I, list(zip([(-7, -4), (7, -4), (7, 4), (-7, 4)], [(-3, -1.5), (3, -1.5), (3, 1.5), (-3, 1.5)])), 3,
         counts=[(8, 8), (4, 4), (8, 8), (4, 4)])
    return m


# ------------------------------------------------------------ Classic
CURVE6 = [(-6, -1), (-2, -5), (4, -4), (6.5, 1), (2, 5), (-4, 4)]
LIN7 = [(-6, -2), (-1, -5), (5, -4), (6, 2), (1, 5.5), (-3, 3), (-6, 3)]


@layout("Classic Curve 6 points + cercle", "6 secteurs, un par point de contrôle")
def _s15(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    ids = circle_ids(I, (0, 0), CURVE6)
    ring(m, O, I, [(p, I.pts[i]) for p, i in zip(CURVE6, ids)], 3)
    return m


@layout("Classic Linear 7 points + cercle", "7 secteurs, un par coin")
def _s16(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    ids = circle_ids(I, (0, 0), LIN7)
    ring(m, O, I, [(p, I.pts[i]) for p, i in zip(LIN7, ids)], 3)
    return m


def cut_x(O, x):
    """Points où la droite verticale x coupe la boucle (bas, haut)."""
    hits = []
    n = len(O.pts)
    for i in range(n):
        a, b = O.pts[i], O.pts[(i + 1) % n]
        if (a[0] - x) * (b[0] - x) < 0:
            t = (x - a[0]) / (b[0] - a[0])
            hits.append((x, a[1] + (b[1] - a[1]) * t))
    hits.sort(key=lambda p: p[1])
    return hits[0], hits[-1]


@layout("Classic Curve + cercle contre le bord", "6 secteurs, un par point de contrôle")
def _s17(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    ids = circle_ids(I, (3.4, -1.2), CURVE6)
    ring(m, O, I, [(p, I.pts[i]) for p, i in zip(CURVE6, ids)], 3)
    return m


def _s17_split(comps):
    m = Mesh()
    O, I = Outline.of(comp(comps, "o")), Outline.of(comp(comps, "i"))
    c = (3.4, -1.2)
    B0, T0 = cut_x(O, 0.8)
    O.mark([B0, T0])
    R1, R2 = O.ray(c, math.radians(-60)), O.ray(c, math.radians(45))
    O.mark([R1, R2])
    tg = [B0, R1, R2, T0]
    ids = circle_ids(I, c, tg)
    n = len(I.pts)
    cnt = [(ids[(k + 1) % 4] - ids[k]) % n for k in range(4)]
    cut = seg(T0, B0, cnt[3])
    Ro = Outline([O.pts[k] for k in O.path(B0, T0)] + cut[1:-1], "free")
    ring(m, Ro, I, [(tg[k], I.pts[ids[k]]) for k in range(4)], 2, counts=[(x, x) for x in cnt])
    left = [O.pts[k] for k in O.path(T0, B0)]
    acc = [0.0]
    for i in range(1, len(left)):
        acc.append(acc[-1] + dist(left[i - 1], left[i]))
    P1 = left[min(range(len(left)), key=lambda i: abs(acc[i] - 0.3 * acc[-1]))]
    P2 = left[min(range(len(left)), key=lambda i: abs(acc[i] - 0.7 * acc[-1]))]
    Lo = Outline(left + cut[::-1][1:-1], "free")
    h = plen(cut) / cnt[3]
    a = max(1, int(round(plen(left[:left.index(P1) + 1]) / h)))
    disk(m, Lo, [T0, P1, P2, B0], frac=0.5, rings=2, counts=(a, cnt[3]))
    return m


# ------------------------------------------------------------ emboîtements
@layout("3 niveaux : carré > cercle > carré", "deux anneaux de 4 secteurs, coins reliés à 45°, 6 x 3")
def _s18(comps):
    m = Mesh()
    O, M, I = (Outline.of(comp(comps, k)) for k in ("o", "m", "i"))
    oc, ic = [(-6.5, -6.5), (6.5, -6.5), (6.5, 6.5), (-6.5, 6.5)], [(-1.5, -1.5), (1.5, -1.5), (1.5, 1.5), (-1.5, 1.5)]
    mids = [M.pts[i] for i in circle_ids(M, (0, 0), oc)]
    ring(m, O, M, list(zip(oc, mids)), 3)
    ring(m, M, I, list(zip(mids, ic)), 3)
    return m


# ------------------------------------------------------------ formes seules
def star_alone(comps, e=4, frac=0.55, rings=3):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    pts = ccw(comp(comps, "o")["points"])
    cv = reflex(pts)
    c = centroid(pts)
    n = len(cv)
    p = [lerp(c, q, frac) for q in cv]
    if n % 2:
        d = e // 2
        mids = [lerp(p[k], p[(k + 1) % n], 0.5) for k in range(n)]
        for k in range(n):
            patch(m, seg(c, mids[k - 1], d), seg(mids[k - 1], p[k], d), seg(mids[k], p[k], d), seg(c, mids[k], d))
    else:
        loop = []
        for k in range(n):
            loop.extend(seg(p[k], p[(k + 1) % n], e)[:-1])
        a = n * e // 4
        disk(m, Outline(loop, "keep"), [p[0], p[n // 4], p[n // 2], p[3 * n // 4]], frac=0.55, rings=2,
             counts=(a, a), center=c)
    for k in range(n):
        k2 = (k + 1) % n
        patch(m, seg(p[k], p[k2], e), seg(p[k2], cv[k2], rings), O.take(cv[k], cv[k2], e), seg(p[k], cv[k], rings))
    return m


@layout("Étoile seule", "pentagone central (5 quads) + 1 patch par branche, la pointe au milieu")
def _s19(comps):
    return star_alone(comps)


@layout("Étoile 8 fine seule", "octogone central (cœur 8 x 8) + 1 patch par branche")
def _s27(comps):
    return star_alone(comps, e=4, frac=0.62, rings=3)


@layout("Rectangle seul", "une grille 14 x 8")
def _s20(comps):
    m = Mesh()
    macro(m, [-7, 7], [-4, 4], [14], [8])
    return m


@layout("Carré tourné seul", "une grille 8 x 8 dans les axes du carré")
def _s21(comps):
    m = Mesh()
    grid4(m, (0, -6), (6, 0), (0, 6), (-6, 0), 8, 8)
    return m


@layout("Cercle 24 seul", "cœur 6 x 6 aligné à 45° + anneau de 2")
def _s22(comps):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    disk(m, O, [O.pts[3], O.pts[9], O.pts[15], O.pts[21]], frac=0.6, rings=2)
    return m


@layout("Classic Curve seul", "cœur dans les axes de la forme + anneau de 2")
def _s25(comps):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    c = centroid(O.pts)
    cut = [O.ray(c, math.radians(a)) for a in (225, 315, 45, 135)]
    disk(m, O, cut, frac=0.55, rings=2, h=1.1)
    return m


@layout("L seul", "3 blocs en grille 6 x 5")
def _s26(comps):
    m = Mesh()
    macro(m, [-6, 0, 6], [-5, 0, 5], [6, 6], [5, 5], cells=[(0, 0), (1, 0), (0, 1)])
    return m


@layout("Hexagone seul", "3 losanges 6 x 6 depuis le centre")
def _s28(comps):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    v = list(O.pts)
    c = (0.0, 0.0)
    for k in (0, 2, 4):
        a, b, d = v[k], v[k + 1], v[(k + 2) % 6]
        patch(m, seg(c, a, 6), O.take(a, b, 6), O.take(b, d, 6)[::-1], seg(c, d, 6))
    return m


@layout("Triangle seul", "3 quads depuis le centre et le milieu des côtés, 5 x 5 chacun")
def _s29(comps):
    m = Mesh()
    O = Outline.of(comp(comps, "o"))
    v = list(O.pts)
    c = centroid(v)
    mids = [lerp(v[k], v[(k + 1) % 3], 0.5) for k in range(3)]
    O.mark(mids)
    for k in range(3):
        patch(m, seg(c, mids[k - 1], 5), O.take(mids[k - 1], v[k], 5), O.take(v[k], mids[k], 5)[::-1],
              seg(c, mids[k], 5))
    return m


@layout("Grand S seul", "une seule bande qui suit le S, 47 x 4")
def _s30(comps):
    m = Mesh()
    Lp, Rp = band_sides(comp(comps, "o")["points"], 48)
    patch(m, Rp, seg(Rp[-1], Lp[-1], 4), Lp, seg(Rp[0], Lp[0], 4))
    return m


@layout("Rectangle + 2 cercles", "grille 5 x 3 blocs, un trou dans chaque bloc du milieu")
def _s31(comps):
    m = Mesh()
    A, B = Outline.of(comp(comps, "a")), Outline.of(comp(comps, "b"))
    macro(m, [-7, -5, -1, 1, 5, 7], [-4, -2, 2, 4], [2, 4, 2, 4, 2], [2, 4, 2],
          holes={(1, 1): (A, (-3.0, 0.0)), (3, 1): (B, (3.0, 0.0))})
    return m


# ------------------------------------------------------------ banc
def measure(verts, faces):
    st = stats(verts, faces)
    return {"quads": st["quads"], "min": round(st["min_angle"], 1), "max": round(st["max_angle"], 1),
            "irreguliers": st["irregular"], "non_convexes": st["nonconvex"], "aretes_x3": st["over"],
            "autres": st["other"]}


def run():
    rows = []
    for name, comps in BF.SHAPES:
        row = {"name": name}
        try:
            r = assembly.fill_regions(comps, respect_segments=True)
            row["algo"] = (r.vertices, [list(f) for f in r.faces])
            row["algo_m"] = measure(r.vertices, r.faces)
        except fill.FillError as e:
            row["algo_err"] = "refus : %s" % e
        except Exception as e:  # noqa: BLE001
            row["algo_err"] = "erreur %s : %s" % (type(e).__name__, e)
        fn, note = LAYOUTS[name]
        row["note"] = note
        try:
            m = fn(comps)
            it = relax_best(m, fixed=on_outlines(m, comps))
            row["ia"] = (m.v, m.f)
            row["ia_m"] = measure(m.v, m.f)
            row["ia_m"]["lissage"] = it
            miss, off = check_border(m, comps)
            row["ia_m"]["bord_manquant"], row["ia_m"]["bord_hors"] = miss, off
            row["ia_m"]["degeneres"] = m.bad
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            row["ia_err"] = "erreur %s : %s" % (type(e).__name__, e)
        rows.append(row)
    return rows


def line(mm):
    s = "%d quads, angles %.0f° à %.0f°, %d sommets irréguliers" % (mm["quads"], mm["min"], mm["max"], mm["irreguliers"])
    if mm.get("non_convexes"):
        s += ", %d non convexes" % mm["non_convexes"]
    for k, lab in (("aretes_x3", "arêtes x3"), ("bord_manquant", "points du contour manquants"),
                   ("bord_hors", "points hors contour"), ("degeneres", "dégénérés"), ("autres", "non-quads")):
        if mm.get(k):
            s += ", %d %s" % (mm[k], lab)
    return s


def sheets(rows, out_dir, per=8):
    from PySide6 import QtCore, QtGui, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert _app is not None
    pw, ph, top = 470, 470, 64
    cols = 2
    shapes = dict(BF.SHAPES)
    paths = []
    for sh in range(0, len(rows), per):
        chunk = rows[sh:sh + per]
        nrows = (len(chunk) + cols - 1) // cols
        img = QtGui.QImage(cols * 2 * pw + (cols - 1) * 16, top + nrows * (ph + 96), QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor(22, 26, 32))
        g = QtGui.QPainter(img)
        g.setRenderHint(QtGui.QPainter.Antialiasing)
        f = g.font()
        f.setPointSize(15)
        f.setBold(True)
        g.setFont(f)
        g.setPen(QtGui.QColor(235, 235, 235))
        g.drawText(16, 34, "Fill : Algo (bleu, bouton Fill 0.20.5)  contre  IA (orange, découpage choisi par Claude)"
                   "   %d-%d / %d" % (sh + 1, sh + len(chunk), len(rows)))
        f.setBold(False)
        f.setPointSize(9)
        g.setFont(f)
        g.setPen(QtGui.QColor(150, 160, 170))
        g.drawText(16, 54, "Mêmes contours, Respect segments : oui. Sommet irrégulier = sommet intérieur qui "
                   "n'a pas 4 arêtes. Rendu hors Maya.")
        for k, row in enumerate(chunk):
            cx0 = (k % cols) * (2 * pw + 16)
            cy0 = top + (k // cols) * (ph + 96)
            comps = shapes[row["name"]]
            allp = [p for c in comps for p in c["points"]]
            xs, ys = [p[0] for p in allp], [p[1] for p in allp]
            span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-6)
            sc = (pw - 60) / span
            mx, my = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
            for side, (key, col, lab) in enumerate((("algo", QtGui.QColor(92, 157, 255), "Algo"),
                                                    ("ia", QtGui.QColor(255, 176, 72), "IA"))):
                x0 = cx0 + side * pw
                g.fillRect(x0 + 3, cy0 + 3, pw - 6, ph + 90, QtGui.QColor(44, 48, 56))

                def px(p, x0=x0):
                    return QtCore.QPointF(x0 + pw / 2 + (p[0] - mx) * sc, cy0 + 40 + (ph - 40) / 2 - (p[1] - my) * sc)
                data = row.get(key)
                if data:
                    vv, ff = data
                    g.setPen(QtGui.QPen(col, 1.1))
                    g.setBrush(QtGui.QColor(col.red(), col.green(), col.blue(), 40))
                    for fc in ff:
                        g.drawPolygon(QtGui.QPolygonF([px(vv[i]) for i in fc]))
                g.setBrush(QtCore.Qt.NoBrush)
                g.setPen(QtGui.QPen(QtGui.QColor(99, 226, 176), 2))
                for c in comps:
                    g.drawPolygon(QtGui.QPolygonF([px(p) for p in c["points"]]))
                f.setPointSize(11)
                f.setBold(True)
                g.setFont(f)
                g.setPen(col)
                g.drawText(x0 + 14, cy0 + 26, lab + (("  " + row["name"]) if side == 0 else ""))
                f.setBold(False)
                f.setPointSize(9)
                g.setFont(f)
                if key == "algo":
                    txt = line(row["algo_m"]) if "algo_m" in row else row.get("algo_err", "")
                    good = "algo_m" in row
                else:
                    txt = (line(row["ia_m"]) if "ia_m" in row else row.get("ia_err", "")) + "\n" + row["note"]
                    good = "ia_m" in row
                g.setPen(QtGui.QColor(225, 228, 232) if good else QtGui.QColor(255, 170, 110))
                g.drawText(QtCore.QRectF(x0 + 14, cy0 + ph + 6, pw - 28, 84), QtCore.Qt.TextWordWrap, txt)
        g.end()
        path = os.path.join(out_dir, "algo_vs_ia_%d.png" % (sh // per + 1))
        assert img.save(path)
        paths.append(path)
    return paths


if __name__ == "__main__":
    rows = run()
    for row in rows:
        a = line(row["algo_m"]) if "algo_m" in row else row.get("algo_err")
        b = line(row["ia_m"]) if "ia_m" in row else row.get("ia_err")
        print("%-40s\n   algo : %s\n   IA   : %s" % (row["name"], a, b))
    if OUT:
        os.makedirs(OUT, exist_ok=True)
        for p in sheets(rows, OUT):
            print(p)
        with open(os.path.join(OUT, "algo_vs_ia.json"), "w", encoding="utf-8") as fh:
            json.dump([{k: v for k, v in r.items() if k not in ("algo", "ia")} for r in rows], fh,
                      ensure_ascii=False, indent=1)
