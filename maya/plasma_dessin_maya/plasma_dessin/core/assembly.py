"""Assemblage de plusieurs parties raccordées (au lieu de formes isolées).

Deux mécanismes, sans dépendance à Maya :

1. Remplir des formes emboîtées en plusieurs parties (`fill_regions`).
   Exemple, le dessus d'un engrenage : contour des dents > cercle du moyeu >
   trou. Chaque boucle qui contient exactement une autre boucle forme une
   partie. Les parties sont remplies de l'extérieur vers l'intérieur, et le
   bord commun reçoit les MÊMES sommets des deux côtés : les parties se
   soudent en un seul maillage (pas de fente, pas de sommet en T).

2. Raccorder deux bords en 3D (`connect_loops`).
   Exemple, l'épaisseur d'un engrenage : le contour du dessus et celui du
   dessous sont reliés par une bande de quads (le flanc des dents), et le trou
   du dessus à celui du dessous (l'alésage). La bande réutilise exactement
   les sommets des deux bords ; ses sommets intérieurs sont posés sur le scan
   (rayon court le long de la normale de la bande) puis décalés.

`mesh_report` vérifie l'assemblage : uniquement des quads, arêtes partagées
par exactement deux faces (étanche), orientation cohérente, angles.
"""
import math

from . import section

from .fill import FillError, FillResult, fill_components, is_guide, point_in_polygon, signed_area
from .surface import ray_near

MIN_ROWS_ON_SCAN = 3  # quads minimum dans la hauteur d'un raccord posé sur un scan : une rangée
# du milieu sans sommet de bord donne au redressement l'orientation fiable du flanc.


# ------------------------------------------------------------ parties emboîtées
def _loops_of(components):
    return [c for c in components
            if not is_guide(c) and c.get("closed") and len(c["points"]) >= 3]


def _inside(a, b):
    """La boucle a est entièrement dans la boucle b."""
    return all(point_in_polygon(tuple(p), b["points"]) for p in a["points"])


def regions(components):
    """Parties à remplir : [(contour, forme intérieure)], de l'extérieur vers
    l'intérieur. Une boucle qui contient exactement une boucle (directement)
    forme une partie avec elle ; la plus profonde reste un trou."""
    loops = sorted(_loops_of(components), key=lambda c: abs(signed_area(c["points"])), reverse=True)
    parent = {}
    for i, c in enumerate(loops):
        holders = [j for j in range(i) if _inside(c, loops[j])]
        parent[i] = holders[-1] if holders else None  # le plus petit qui la contient
    out = []
    for i, c in enumerate(loops):
        kids = [j for j in parent if parent[j] == i]
        if len(kids) > 1:
            raise FillError("Several shapes directly inside the same outline: this fill handles "
                            "only one per outline for now")
        if kids:
            out.append((c, loops[kids[0]]))
    return out


def _region_guides(guides, outer, inner):
    """Lignes guides de la partie : dans le contour, pas entièrement dans la forme intérieure."""
    out = []
    for g in guides:
        pts = [tuple(p) for p in g["points"]]
        if not any(point_in_polygon(p, outer["points"]) for p in pts):
            continue
        if all(point_in_polygon(p, inner["points"]) for p in pts):
            continue
        out.append(g)
    return out


def boundary_loops(faces):
    """Bords libres d'un maillage, en boucles d'indices orientées comme les faces."""
    directed = {}
    for f in faces:
        for k in range(len(f)):
            directed[(f[k], f[(k + 1) % len(f)])] = True
    nxt = {}
    for a, b in directed:
        if (b, a) not in directed:
            nxt.setdefault(a, []).append(b)
    loops, used = [], set()
    for a in list(nxt):
        for b in nxt[a]:
            if (a, b) in used:
                continue
            loop, cur, prev = [a], b, a
            used.add((a, b))
            while cur != a:
                loop.append(cur)
                cands = [c for c in nxt.get(cur, []) if (cur, c) not in used]
                if not cands:
                    break
                prev, cur = cur, cands[0]
                used.add((prev, cur))
            if cur == a:
                loops.append(loop)
    return loops


def _loop_match(loop_pts, comp_pts):
    """Écart moyen entre une boucle de sommets et les points d'un composant."""
    total = 0.0
    for p in loop_pts:
        total += min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in comp_pts)
    return total / max(1, len(loop_pts))


class _Welder:
    def __init__(self):
        self.verts, self.index = [], {}

    def add(self, p):
        key = (round(p[0], 9), round(p[1], 9))
        i = self.index.get(key)
        if i is None:
            i = self.index[key] = len(self.verts)
            self.verts.append(tuple(p))
        return i


def alone(components):
    """Formes fermées seules : ni dans une autre, ni autour d'une autre (v0.20.5 :
    elles se remplissent entières, avec un cœur de quads)."""
    loops = _loops_of(components)
    return [c for c in loops
            if not any(o is not c and (_inside(c, o) or _inside(o, c)) for o in loops)]


SPECK = 0.05


def _tiny_runs(pts, sides):
    """v0.41.15 (bench of 450 Pen shapes): when tiny rounded points are most of
    the outline's points they are the median side and stay. Reference = the side
    reached at half the outline's length; a run of sides shorter than SPECK of
    it, whose whole length is too, is one point (its middle). A real rounded
    corner is longer than that and keeps its points."""
    n = len(pts)
    if n < 6:
        return pts
    half, acc, ref = 0.5 * sum(sides), 0.0, sides[-1]
    for sd in sides:
        acc += sd
        if acc >= half:
            ref = sd
            break
    tol = SPECK * ref
    side = [math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) for i in range(n)]
    if all(sd < tol for sd in side):
        return pts
    start = next(i for i in range(n) if side[i] >= tol)      # a long side: runs never wrap
    keep, run = [], []
    for k in range(1, n + 1):
        i = (start + k) % n                                    # point i, then side i
        run.append(i)
        if side[i] < tol:
            continue
        length = sum(side[j] for j in run[:-1])
        if len(run) > 1 and length < tol:
            keep.append(run[len(run) // 2])
        else:
            keep.extend(run)
        run = []
    keep = sorted(set(keep))
    return [pts[i] for i in keep] if len(keep) >= 4 else pts


def _no_specks(c):
    """v0.41.13 (relevé 1736 : un point arrondi de rayon 0,012 donnait des côtés
    de 0,003 cm) : points of a closed Draw Curve closer than 5 % of its median
    side are one point."""
    pts = c.get("points") or ()
    if c.get("type") != "curve" or not c.get("closed") or len(pts) < 6:
        return c
    pts = [tuple(p) for p in pts]
    n = len(pts)
    sides = sorted(math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) for i in range(n))
    tol = 0.05 * sides[n // 2]
    out = []
    for p in pts:
        if out and math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) < tol:
            continue
        out.append(p)
    if len(out) > 3 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) < tol:
        out.pop()
    out = _tiny_runs(out, sides)
    if len(out) == n or len(out) < 4:
        return c
    new = dict(c)
    new["points"] = out
    return new


def _even_count(c):
    """v0.41.4 (Romain, 7 déc 14 h 35: « Keep curve segments doit prendre en
    compte les points du fillet vertex »): a closed Draw Curve keeps every
    point of its line as a vertex of the border; an odd count cannot close in
    quads, so its longest side gets one more point in its middle."""
    pts = c.get("points") or ()
    if c.get("type") != "curve" or not c.get("closed") or len(pts) < 4 or len(pts) % 2 == 0 \
            or (c.get("data") or {}).get("role") == "guide" or c.get("role") == "guide":
        return c
    pts = [tuple(p) for p in pts]
    n = len(pts)
    k = max(range(n), key=lambda i: math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]))
    a, b = pts[k], pts[(k + 1) % n]
    out = dict(c)
    out["points"] = pts[:k + 1] + [((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)] + pts[k + 1:]
    return out


def fill_regions(components, rings=0, respect_segments=True, density=None, lines=True, support=0.0,
                 size=None, relax=False, shared=True):
    """Remplit les traits : les traits de bord ouverts sont d'abord fermés
    « fictivement » (v0.22.0, `fermeture.close_open`), puis les lignes de force
    (v0.24.0, `lignes.fill_lines` : traits intérieurs = arêtes du maillage),
    sinon `_fill_regions`. lines=False : comme avant la v0.24.0."""
    from .fermeture import close_open
    from .lignes import fill_lines
    from . import mitoyen
    context = [c for c in components if (c.get("data") or {}).get("context")]
    pairs = mitoyen.chain(components) if shared else []
    if context and shared:
        # Shapes given only as neighbours (not selected): kept when a line closes on them.
        used = [h for _ln, h in pairs] + [ln for ln, _h in pairs]
        components = [c for c in components if not any(c is k for k in context) or any(c is h for h in used)]
    if pairs:
        # v0.41.8: lines that close on a neighbour shape, one welded mesh.
        return _fill_shared(components, pairs, rings, respect_segments, density, lines, support, size, relax)
    components = [_no_specks(c) for c in components]
    if respect_segments:
        components = [_even_count(c) for c in components]
    components, closing = close_open(components)
    if size and not density:
        # v0.24.0: wanted length of a quad's side -> points around the largest outline.
        loops = _loops_of(components)
        if loops:
            big = max(loops, key=lambda c: abs(signed_area(c["points"])))["points"]
            perim = sum(math.hypot(big[i][0] - big[i - 1][0], big[i][1] - big[i - 1][1]) for i in range(len(big)))
            density = max(4, int(round(perim / float(size))))
    if closing is not None and not closing["loops"] and not _loops_of(components):
        raise FillError("The open lines enclose no area: draw the missing sides, or more lines")
    # v0.24.0: lines drawn inside the outline are edges of the mesh (force lines).
    res, why = fill_lines(components, rings=rings, respect_segments=respect_segments, density=density,
                          support=support) if lines else (None, None)
    if res is None:
        try:
            res = _fill_regions(components, rings=rings, respect_segments=respect_segments, density=density)
        except FillError:
            # v0.39.4 (Romain, 7 déc 6 h 39: « Les Fill ne fonctionnent jamais »): a
            # single concave shape (V, L, notch) is cut from its inner corners
            # into patches, the way it would be done by hand
            res = _fill_cut(components, rings, respect_segments, density, support)
            if res is None:
                raise
        else:
            if lines and float(res.info.get("min_angle", 90.0)) < POOR_ANGLE:
                # v0.41.15: a concave shape filled in one block squeezes its quads
                # into the inner corners (6-13° on V and notches): the cut patches
                # are tried too, the better mesh is kept. Not with lines=False (a
                # cut adds border points: a shape closed on its neighbour must keep
                # exactly the points it shares)
                cut = _fill_cut(components, rings, respect_segments, density, support)
                if cut is not None and _better(cut.info, res.info):
                    res = cut
        if why:
            res.info["lines_note"] = why
    if closing is not None:
        res.info["closing"] = closing
    if relax:
        # v0.41.2 (Romain, 7 déc 13 h 59: « il manquerait juste un Relax »)
        from .relax import relax as _relax_even
        res.vertices = _relax_even(res.vertices, res.faces, components, support)
        res.info["relaxed"] = True
    return res


POOR_ANGLE = 20.0


def _better(a, b):
    """True when the fill info a beats b (fewer bad quads, then wider smallest angle)."""
    def bad(i):
        return int(i.get("flipped", 0) or 0) + int(i.get("outside", 0) or 0)
    return (bad(a), -float(a.get("min_angle", 0.0))) < (bad(b), -float(b.get("min_angle", 0.0)))


def _fill_shared(components, pairs, rings, respect_segments, density, lines, support, size, relax):
    """v0.41.8 (Romain, 7 déc 15 h 45: « gérer les edge draw partagés […] que les
    paths créent un maillage cohérent »): the shapes first, then each line that
    closes on one of them (core/mitoyen), filled with the vertices of the mesh
    already made along the shared edge, and welded to it.
    v0.41.10: drawings given as context (not selected, data.context) are meshed
    too, for the vertices of the shared edges, and their faces left out."""
    from . import mitoyen
    from .fill import face_area

    def ctx(c):
        return bool((c.get("data") or {}).get("context"))
    whole = mitoyen._size(components)
    todo = [ln for ln, _h in pairs]
    real = [(ln, h) for ln, h in pairs if not (h.get("data") or {}).get("provisional") and not ctx(h)]
    # A shape already meshed (context) keeps its vertices: a line's end that lands
    # between two of its points goes to the nearest one (no T on its mesh).
    moved = {}
    for ln, h in pairs:
        if ctx(h) and h.get("closed"):
            moved[id(ln)] = mitoyen.onto_points(ln, h)
    if moved:
        swap = {id(ln): moved[id(ln)] for ln, _h in pairs if id(ln) in moved}
        components = [swap.get(id(c), c) for c in components]
        pairs = [(swap.get(id(ln), ln), h) for ln, h in pairs]
    todo = [ln for ln, _h in pairs]
    components = mitoyen.with_ends(components, real)
    base = [c for c in components if not any(c is ln for ln in todo)]
    ghosts = [c for c in base if ctx(c) and c.get("closed")]
    rest = [c for c in base if not ctx(c)]
    welder = _Welder()
    parts = []                # (faces, kept)
    infos = []
    res = None
    groups = [([g], False) for g in ghosts] + ([(rest, True)] if any(c.get("closed") for c in rest) else [])
    for group, kept in groups:
        res = fill_regions(group, rings=rings, respect_segments=respect_segments, density=density, lines=lines,
                           support=support, size=size, relax=False, shared=False)
        remap = [welder.add(v) for v in res.vertices]
        parts.append(([tuple(remap[i] for i in f) for f in res.faces], kept))
        if kept:
            infos.append(res.info)
    if not parts:
        raise FillError("Nothing to fill")
    ref = face_area(welder.verts, parts[0][0][0]) > 0
    made, loops = 0, []
    done = {}                 # line id -> the outline it closed, host of the next ones
    for ln, host in pairs:
        if (host.get("data") or {}).get("provisional"):
            host = done.get(host.get("id"))
        else:
            # the same shape, with the points added where the ends land
            host = next((c for c in base if c.get("id") == host.get("id") and c.get("closed")), host)
        if host is None:
            continue
        faces = [f for fs, _k in parts for f in fs]
        loop, _n = mitoyen.neighbour_loop(ln, host, welder.verts, faces, size=whole)
        comp = {"id": ln.get("id"), "type": "curve", "closed": True, "points": loop,
                "data": {"shared": host.get("id")}}
        try:
            part = fill_regions([comp], rings=rings, respect_segments=True, lines=False, shared=False)
        except FillError as exc:
            raise FillError("Shape closed on its neighbour: %s" % exc)
        remap = [welder.add(v) for v in part.vertices]
        new = [tuple(remap[i] for i in f) for f in part.faces]
        new = [f if (face_area(welder.verts, f) > 0) == ref else tuple(reversed(f)) for f in new]
        parts.append((new, not ctx(ln)))
        done[ln.get("id")] = comp
        if not ctx(ln):
            infos.append(part.info)
            loops.append(comp)
            made += 1
    faces = [f for fs, kept in parts if kept for f in fs]
    if not faces or not infos:
        raise FillError("Nothing to fill: the selected lines close on nothing")
    used = sorted({i for f in faces for i in f})
    back = {i: k for k, i in enumerate(used)}
    verts = [welder.verts[i] for i in used]
    faces = [tuple(back[i] for i in f) for f in faces]
    info = dict(infos[0])
    info.update({"regions": len(infos), "quads": len(faces),
                 "min_angle": min(i.get("min_angle", 90.0) for i in infos),
                 "flipped": sum(i.get("flipped", 0) for i in infos),
                 "outside": sum(i.get("outside", 0) for i in infos),
                 "shared": made, "parts": infos})
    out = FillResult(verts, faces, res.loop_points, res.rings, info)
    if relax:
        from .relax import relax as _relax_even
        out.vertices = _relax_even(out.vertices, out.faces, [c for c in base if not ctx(c)] + loops, support)
        out.info["relaxed"] = True
    return out


def _fill_cut(components, rings, respect_segments, density, support):
    """v0.39.4: one closed shape alone, filled after cuts from its inner corners
    (core/autocut), or None."""
    from .autocut import fill_cut
    from .lignes import fill_lines
    comps = [c for c in components if len(c.get("points") or ()) >= 2]
    if len(comps) != 1 or not comps[0].get("closed") or len(comps[0]["points"]) < 4:
        return None
    try:
        return fill_cut(comps[0], fill_lines, rings=rings, respect_segments=respect_segments,
                        density=density, support=support)
    except Exception:  # noqa: BLE001 - the usual message stays
        return None


def _fill_regions(components, rings=0, respect_segments=True, density=None):
    """Remplit toutes les parties emboîtées et les soude en un seul maillage 2D.

    Une seule partie : résultat identique à fill_components. Les formes seules
    (v0.20.5) sont remplies entières, à côté des parties."""
    # v0.20.6 : contour à angles droits (et ses trous) -> grille de blocs.
    # v0.40.1 (Romain, 7 déc 9 h 12: « mettre en algo les réponses IA ») : the
    # templates the AI chose on the bench, as rules (core/gabarits).
    from .gabarits import fill_rounded_box
    box = fill_rounded_box(components, rings=rings, respect_segments=respect_segments, density=density)
    if box is not None:
        return box
    from .blocks import fill_blocks
    blk = fill_blocks(components, rings=rings, respect_segments=respect_segments, density=density)
    if blk is not None:
        return blk
    parts = regions(components)
    caps = alone(components)
    if caps and (parts or len(caps) > 1):
        rest = [c for c in components if not any(c is k for k in caps)]
        done = [_fill_regions(rest, rings, respect_segments, density)] if parts else []
        return _merge(done, caps, rings, respect_segments, density)
    if not parts:
        return fill_components(components, rings=rings, respect_segments=respect_segments, density=density)
    guides = [c for c in components if is_guide(c)]
    if len(parts) == 1:
        outer, inner = parts[0]
        return fill_components([outer, inner] + _region_guides(guides, outer, inner),
                               rings=rings, respect_segments=respect_segments, density=density)
    fixed = {}
    welder = _Welder()
    faces, infos, results = [], [], []
    for outer, inner in parts:
        key_o = outer.get("id") or id(outer)
        o = outer
        if key_o in fixed:
            # Bord déjà maillé par la partie extérieure : mêmes sommets, imposés.
            o = {"id": outer.get("id"), "type": "trace", "closed": True,
                 "points": fixed[key_o], "data": {"fixed": True}}
        try:
            res = fill_components([o, inner] + _region_guides(guides, outer, inner),
                                  rings=rings, respect_segments=respect_segments, density=density)
        except FillError as exc:
            raise FillError("Part %d of %d: %s" % (len(results) + 1, len(parts), exc))
        # Bord intérieur tel que maillé : imposé à la partie suivante.
        loops = boundary_loops(res.faces)
        if loops:
            best = min(loops, key=lambda lp: _loop_match([res.vertices[i] for i in lp], inner["points"]))
            fixed[inner.get("id") or id(inner)] = [tuple(res.vertices[i]) for i in best]
        remap = [welder.add(v) for v in res.vertices]
        faces += [tuple(remap[i] for i in f) for f in res.faces]
        infos.append(res.info)
        results.append(res)
    info = {
        "regions": len(parts),
        "quads": len(faces),
        "min_angle": min(i.get("min_angle", 90.0) for i in infos),
        "flipped": sum(i.get("flipped", 0) for i in infos),
        "outside": sum(i.get("outside", 0) for i in infos),
        "transitions": sum(i.get("transitions", 0) for i in infos),
        "guides": [g for i in infos for g in (i.get("guides") or [])],
        "parts": infos,
    }
    # Toutes les faces dans le même sens que la première partie.
    from .fill import face_area
    ref = face_area(welder.verts, faces[0]) > 0
    faces = [f if (face_area(welder.verts, f) > 0) == ref else tuple(reversed(f)) for f in faces]
    return FillResult(welder.verts, faces, results[0].loop_points, max(r.rings for r in results), info)


# ------------------------------------------------------------ raccord 3D
def _merge(done, caps, rings, respect_segments, density):
    """Résultats déjà faits + formes seules remplies, en un seul maillage 2D
    (des morceaux séparés : rien à souder entre eux)."""
    from .fill import fill_single, face_area
    results = list(done)
    for k, c in enumerate(caps):
        try:
            results.append(fill_single(c, rings=rings, respect_segments=respect_segments, density=density))
        except FillError as exc:
            raise FillError("Shape %d of %d alone: %s" % (k + 1, len(caps), exc))
    verts, faces = [], []
    for r in results:
        base = len(verts)
        verts += list(r.vertices)
        faces += [tuple(base + i for i in f) for f in r.faces]
    ref = face_area(verts, faces[0]) > 0
    faces = [f if (face_area(verts, f) > 0) == ref else tuple(reversed(f)) for f in faces]
    infos = [r.info for r in results]
    info = {"regions": len(results), "quads": len(faces),
            "min_angle": min(i.get("min_angle", 90.0) for i in infos),
            "flipped": sum(i.get("flipped", 0) for i in infos),
            "outside": sum(i.get("outside", 0) for i in infos),
            "transitions": sum(i.get("transitions", 0) for i in infos),
            "guides": [g for i in infos for g in (i.get("guides") or [])], "parts": infos}
    return FillResult(verts, faces, results[0].loop_points, max(r.rings for r in results), info)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _len(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _len(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


def _alignment(va, vb):
    """Meilleur décalage s pour la bande a_i <-> b_(s - i) (parcours opposés :
    c'est ce qui garde l'orientation des faces cohérente) et écart moyen."""
    n = len(va)
    best = None
    for s in range(n):
        d = sum(_len(_sub(va[i], vb[(s - i) % n])) for i in range(n)) / n
        if best is None or d < best[1]:
            best = (s, d)
    return best


def _components_of(faces, nverts):
    parent = list(range(nverts))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for f in faces:
        for k in range(1, len(f)):
            ra, rb = find(f[0]), find(f[k])
            if ra != rb:
                parent[ra] = rb
    return find


def weld(vertices, faces, eps=1e-5, with_map=False):
    """Fusionne les sommets confondus (plusieurs remplissages sélectionnés
    ensemble). Retourne (sommets, faces), et l'ancien -> nouvel indice si with_map."""
    index, out, remap = {}, [], []
    for p in vertices:
        key = tuple(int(round(c / eps)) for c in p)
        i = index.get(key)
        if i is None:
            i = index[key] = len(out)
            out.append(tuple(p))
        remap.append(i)
    if with_map:
        return out, [tuple(remap[i] for i in f) for f in faces], remap
    return out, [tuple(remap[i] for i in f) for f in faces]


def pair_loops(vertices, faces, max_ratio=1.5):
    """Associe les bords libres qui se font face (même nombre de sommets,
    écart moyen faible devant leur taille). Retourne [(boucle a, boucle b, s)]."""
    loops = boundary_loops(faces)
    cands = []
    for i in range(len(loops)):
        for j in range(i + 1, len(loops)):
            a, b = loops[i], loops[j]
            if len(a) != len(b):
                continue
            va = [vertices[k] for k in a]
            vb = [vertices[k] for k in b]
            s, d = _alignment(va, vb)
            size = max(sum(_len(_sub(p, q)) for p, q in zip(va, va[1:] + va[:1])) / (2 * math.pi), 1e-9)
            if d < max_ratio * size:
                cands.append((d / size, i, j, s))
    cands.sort()
    used, out = set(), []
    for _, i, j, s in cands:
        if i in used or j in used:
            continue
        used.update((i, j))
        out.append((loops[i], loops[j], s))
    return out, [lp for k, lp in enumerate(loops) if k not in used]


def connect_loops(vertices, faces, segments=0, surface=None, offset=0.0, pairs=None, rounding=0):
    """Raccorde les bords libres qui se font face par des bandes de quads.

    vertices : sommets 3D ; faces : quads. Les bandes réutilisent les sommets
    des bords (soudure exacte). segments : nombre de quads dans la hauteur de
    la bande (0 = automatique, quads à peu près carrés). Avec un scan
    (surface), les sommets intérieurs des bandes sont posés dessus et décalés
    de `offset` le long de sa normale.
    rounding (v0.25.0, avec un scan) : segments d'un arrondi de 90 degrés. Les
    rangées sont alors posées d'après la coupe du scan (section.py) : début et
    fin de chaque arrondi, arêtes vives, parties plates partagées ; 0 = rangées
    à intervalle égal, comme avant.
    Retourne (sommets, faces, info)."""
    verts = [tuple(v) for v in vertices]
    faces = [tuple(f) for f in faces]
    if pairs is None:
        pairs, unpaired = pair_loops(verts, faces)
    else:
        unpaired = []
    if not pairs:
        raise FillError("No pair of edges to connect: it takes two free edges facing each other "
                        "with the same number of vertices (e.g. top and bottom outlines)")
    bands, missing, rows_info = [], 0, []
    for a, b, s in pairs:
        n = len(a)
        bidx = [b[(s - i) % n] for i in range(n)]
        rung = sum(_len(_sub(verts[a[i]], verts[bidx[i]])) for i in range(n)) / n
        edge = sum(_len(_sub(verts[a[i]], verts[a[(i + 1) % n]])) +
                   _len(_sub(verts[bidx[i]], verts[bidx[(i + 1) % n]])) for i in range(n)) / (2 * n)
        shaped = None
        if surface is not None and rounding > 0:
            shaped = _shaped_rows(verts, faces, a, bidx, surface, offset, rung, edge, rounding, segments)
        if shaped is not None:
            grid, note = shaped
            m = len(grid) + 1
            rows = [list(a)]
            for line in grid:
                row = []
                for q in line:
                    row.append(len(verts))
                    verts.append(q)
                rows.append(row)
            rows.append(bidx)
        else:
            note = None
            # Avec un scan, au moins 2 quads dans la hauteur : la rangée du milieu se pose dessus.
            m = segments if segments > 0 else max(MIN_ROWS_ON_SCAN if surface is not None else 1,
                                                  int(round(rung / max(edge, 1e-9))))
            # Rangées : 0 = bord a, m = bord b, intérieures créées.
            rows = [list(a)]
            for r in range(1, m):
                t = r / float(m)
                row = []
                for i in range(n):
                    p = _add(_mul(verts[a[i]], 1 - t), _mul(verts[bidx[i]], t))
                    row.append(len(verts))
                    verts.append(p)
                rows.append(row)
            rows.append(bidx)
        # Quads : le bord a est parcouru à l'envers de sa partie (orientation cohérente).
        band = []
        for r in range(m):
            for i in range(n):
                j = (i + 1) % n
                band.append((rows[r][j], rows[r][i], rows[r + 1][i], rows[r + 1][j]))
        if shaped is None and surface is not None and m > 1:
            missing += _settle(verts, band, rows[1:-1], surface, offset, rung)
        if note:
            missing += note["failed"]
        bands += band
        rows_info.append({"points": n, "segments": m, "height": rung, "shape": note})
    faces = faces + bands
    return verts, faces, {"bands": rows_info, "band_quads": len(bands), "missing": missing,
                          "unpaired": len(unpaired)}


def _shaped_rows(verts, faces, a, bidx, surface, offset, rung, edge, rounding, segments):
    """Rangées intérieures d'une bande posées d'après la coupe du scan sous
    chaque colonne : ([rangée][colonne] -> point, note), ou None quand trop
    peu de coupes rejoignent l'autre bord (bande à rangées égales alors)."""
    n = len(a)
    normals = _vertex_normals(verts, faces, set(a) | set(bidx))
    cen = (0.0, 0.0, 0.0)
    for i in list(a) + list(bidx):
        cen = _add(cen, verts[i])
    cen = _mul(cen, 1.0 / (2 * n))
    step = max(rung / 90.0, 1e-9)
    paths = []
    for i in range(n):
        pa, pb = verts[a[i]], verts[bidx[i]]
        tan = _unit(_sub(verts[a[(i + 1) % n]], verts[a[i - 1]]))
        out = _unit(_sub(_mul(_add(pa, pb), 0.5), cen))
        try:
            paths.append(section.section(surface, pa, pb, tan, out, step, normals.get(a[i]), normals.get(bidx[i]),
                                         reach=max(4.0 * step, 3.0 * offset)))
        except Exception:  # noqa: BLE001 - a section that cannot be read is a missing one
            paths.append(None)
    plan = section.plan_rows(paths, edge, rounding, segments)
    if plan is None or plan.rows < 1:
        return None
    placed = [section.place_rows(plan, p) for p in paths]
    us = [u for u, _ok in placed]
    # a section that does not read like the others (it climbs the foot of a
    # handle, a spout set on the part) is left out: its column is laid between
    # its neighbours, the join passes under that other piece.
    good = [ok for _u, ok in placed]
    if sum(good) < max(3, n // 2):
        good = [p is not None for p in paths]
    base = section.place_rows(plan, None)[0]
    for i in range(n):
        if not good[i]:
            us[i] = list(base)
    # along the border: one odd column does not make a row zigzag
    for r in range(plan.rows):
        col = [us[i][r] for i in range(n)]
        med = [sorted((col[i - 1], col[i], col[(i + 1) % n]))[1] for i in range(n)]
        col = [0.25 * med[i - 1] + 0.5 * med[i] + 0.25 * med[(i + 1) % n] for i in range(n)]
        for i in range(n):
            us[i][r] = col[i]
    grid, failed = [], 0
    for r in range(plan.rows):
        line = []
        for i in range(n):
            path = paths[i]
            if not good[i]:
                t = us[i][r]
                line.append(_add(_mul(verts[a[i]], 1 - t), _mul(verts[bidx[i]], t)))
                continue
            q, up = path.at(us[i][r] * path.length)
            line.append(_add(q, _mul(up, offset)))
        grid.append(line)
    # a column without a section of its own: between its neighbours that have one
    bad = [i for i in range(n) if not good[i]]
    for i in bad:
        lo = hi = None
        for k in range(1, n):
            if lo is None and good[(i - k) % n]:
                lo = k
            if hi is None and good[(i + k) % n]:
                hi = k
            if lo is not None and hi is not None:
                break
        if lo is None or hi is None:
            failed += plan.rows
            continue
        f = lo / float(lo + hi)
        for r in range(plan.rows):
            t = us[i][r]
            straight = lambda j: _add(_mul(verts[a[j]], 1 - t), _mul(verts[bidx[j]], t))   # noqa: E731
            dl = _sub(grid[r][(i - lo) % n], straight((i - lo) % n))
            dh = _sub(grid[r][(i + hi) % n], straight((i + hi) % n))
            grid[r][i] = _add(straight(i), _add(_mul(dl, 1 - f), _mul(dh, f)))
    note = {"rows": plan.rows, "sections": n - len(bad), "failed": failed, "parts": list(zip(plan.kinds, plan.parts)),
            "bridged": bad, "unread": sum(1 for p in paths if p is None),
            "features": [(round(u0 * plan.length, 4), round(u1 * plan.length, 4), round(t, 1), kind)
                         for u0, u1, t, kind in plan.feats],
            "length": plan.length}
    return grid, note


def _vertex_normals(verts, faces, wanted):
    acc = {i: (0.0, 0.0, 0.0) for i in wanted}
    for f in faces:
        p = [verts[i] for i in f]
        nrm = _cross(_sub(p[2], p[0]), _sub(p[3], p[1]))
        for i in f:
            if i in acc:
                acc[i] = _add(acc[i], nrm)
    return {i: _unit(v) for i, v in acc.items()}


def _settle(verts, band, inner_rows, surface, offset, rung):
    """Pose les rangées intérieures d'une bande sur le scan : rayon court le
    long de la normale de la bande, puis décalage. Retourne les ratés."""
    wanted = [i for row in inner_rows for i in row]
    linear = {i: verts[i] for i in wanted}
    normals = _vertex_normals(verts, band, set(wanted))
    reach = max(4 * offset, 0.6 * rung)
    missing = 0
    for i in wanted:
        nrm = normals[i]
        if _len(nrm) < 0.5:
            missing += 1
            continue
        start = _add(verts[i], _mul(nrm, reach))
        hit = ray_near(surface, start, _mul(nrm, -1.0), 2 * reach)
        if hit is None:
            missing += 1
            continue
        q, n2 = hit
        if _dot(n2, nrm) < 0:
            n2 = _mul(n2, -1.0)
        verts[i] = _add(q, _mul(n2, offset))
    # Lissage léger du déplacement le long des rangées : le bruit du scan ne fait
    # pas onduler la bande, et les coins (dents) restent nets, car on lisse
    # l'écart à la position droite et non la position elle-même.
    for row in inner_rows:
        n = len(row)
        disp = [_sub(verts[i], linear[i]) for i in row]
        for _ in range(2):
            disp = [_add(_mul(disp[k], 0.5), _mul(_add(disp[k - 1], disp[(k + 1) % n]), 0.25)) for k in range(n)]
        for i, d in zip(row, disp):
            verts[i] = _add(linear[i], d)
    # Puis dans la hauteur (rangées intérieures seulement) : la bande reste
    # droite d'un bord à l'autre au lieu de suivre le bruit du scan.
    if len(inner_rows) > 1:
        n = len(inner_rows[0])
        for _ in range(2):
            disp = [[_sub(verts[i], linear[i]) for i in row] for row in inner_rows]
            for r, row in enumerate(inner_rows):
                lo, hi = disp[max(r - 1, 0)], disp[min(r + 1, len(inner_rows) - 1)]
                for k in range(n):
                    d = _add(_mul(disp[r][k], 0.5), _mul(_add(lo[k], hi[k]), 0.25))
                    verts[row[k]] = _add(linear[row[k]], d)
    return missing


# ------------------------------------------------------------ contrôle
def mesh_report(vertices, faces):
    """Contrôle d'un assemblage : quads, étanchéité, orientation, angles."""
    edges = {}
    directed = {}
    for f in faces:
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            edges[(min(a, b), max(a, b))] = edges.get((min(a, b), max(a, b)), 0) + 1
            directed[(a, b)] = directed.get((a, b), 0) + 1
    border = sum(1 for c in edges.values() if c == 1)
    nonmanifold = sum(1 for c in edges.values() if c > 2)
    flipped = sum(1 for c in directed.values() if c > 1)  # même arête dans le même sens : faces opposées
    used = set(i for f in faces for i in f)
    min_angle, max_angle = 180.0, 0.0
    for f in faces:
        p = [vertices[i] for i in f]
        for k in range(len(p)):
            v1, v2 = _sub(p[k - 1], p[k]), _sub(p[(k + 1) % len(p)], p[k])
            l1, l2 = _len(v1), _len(v2)
            if l1 < 1e-12 or l2 < 1e-12:
                min_angle = 0.0
                continue
            ang = math.degrees(math.acos(max(-1.0, min(1.0, _dot(v1, v2) / (l1 * l2)))))
            min_angle, max_angle = min(min_angle, ang), max(max_angle, ang)
    find = _components_of(faces, len(vertices))
    parts = len(set(find(i) for i in used))
    return {
        "faces": len(faces), "quads": sum(1 for f in faces if len(f) == 4),
        "vertices": len(used), "edges": len(edges),
        "border_edges": border, "nonmanifold_edges": nonmanifold, "inconsistent_edges": flipped,
        "euler": len(used) - len(edges) + len(faces), "pieces": parts,
        "watertight": border == 0 and nonmanifold == 0,
        "min_angle": min_angle, "max_angle": max_angle,
    }

