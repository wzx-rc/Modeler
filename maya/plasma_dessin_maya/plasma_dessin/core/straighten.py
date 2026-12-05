"""Redressement « hard surface » d'un maillage de quads posé sur un scan.

Le remplissage suit le scan, donc ses bosses et son bruit. Le redressement
retrouve les formes nettes que le scan représente :

  * faces presque coplanaires (2, 4... faces voisines, ou une face entière
    d'une pièce) : aplaties sur leur plan moyen ;
  * arêtes presque alignées (chaînes d'arêtes qui se suivent) : redressées
    sur leur droite moyenne ;
  * données du dessin : les sommets issus de formes tracées sur une même face
    (même plan de dessin) forment un groupe imposé, aplati exactement.

Tolérance (par défaut 5 %) :
  * faces : une face rejoint un plan si sa normale s'en écarte de moins de
    atan(2 x tolérance) (5,7° à 5 %) et si ses sommets en sont à moins de
    tolérance x taille du plan ;
  * arêtes : une chaîne continue tant que chaque virage est sous le même
    angle et que ses sommets restent à moins de tolérance x sa longueur de
    la droite qui joint ses bouts.

Résolution : chaque sommet doit être sur tous ses plans et droites. Un sommet
sur 1 plan y est projeté, sur 2 plans il va sur leur intersection (arête
vive), sur 3 plans à leur point commun (coin vif). Moindres carrés 3 x 3 par
sommet, avec un léger rappel vers sa position (stabilité), puis les plans
sont réajustés et on recommence quelques fois. Topologie inchangée.
"""
import math


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _len(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _len(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-15 else (0.0, 0.0, 0.0)


def _face_normal(verts, f):
    """Normale pondérée par l'aire (quad : produit des diagonales)."""
    p = [verts[i] for i in f]
    if len(p) == 4:
        c = _cross(_sub(p[2], p[0]), _sub(p[3], p[1]))
        return _mul(c, 0.5)
    acc = (0.0, 0.0, 0.0)
    for k in range(1, len(p) - 1):
        acc = _add(acc, _mul(_cross(_sub(p[k], p[0]), _sub(p[k + 1], p[0])), 0.5))
    return acc


def _diam(points):
    lo = [min(p[i] for p in points) for i in range(3)]
    hi = [max(p[i] for p in points) for i in range(3)]
    return _len(_sub(tuple(hi), tuple(lo)))


def _centroid(points):
    n = float(len(points))
    return (sum(p[0] for p in points) / n, sum(p[1] for p in points) / n, sum(p[2] for p in points) / n)


def _solve3(m, b):
    """Résout m x = b (3 x 3) par Cramer ; None si singulier."""
    (a, b_, c), (d, e, f), (g, h, i) = m
    det = a * (e * i - f * h) - b_ * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-18:
        return None
    x = (b[0] * (e * i - f * h) - b_ * (b[1] * i - f * b[2]) + c * (b[1] * h - e * b[2])) / det
    y = (a * (b[1] * i - f * b[2]) - b[0] * (d * i - f * g) + c * (d * b[2] - b[1] * g)) / det
    z = (a * (e * b[2] - b[1] * h) - b_ * (d * b[2] - b[1] * g) + b[0] * (d * h - e * g)) / det
    return (x, y, z)


def _principal(points):
    """Direction principale (droite moyenne) par itération de puissance."""
    c = _centroid(points)
    cov = [[0.0] * 3 for _ in range(3)]
    for p in points:
        d = _sub(p, c)
        for i in range(3):
            for j in range(3):
                cov[i][j] += d[i] * d[j]
    v = _unit(_sub(points[-1], points[0])) or (1.0, 0.0, 0.0)
    for _ in range(30):
        w = tuple(sum(cov[i][j] * v[j] for j in range(3)) for i in range(3))
        n = _len(w)
        if n < 1e-18:
            break
        v = _mul(w, 1.0 / n)
    return c, v


class Plane:
    def __init__(self, faces, verts_idx, weight=1.0, exact=False, source="auto"):
        self.faces = list(faces)
        self.verts = sorted(verts_idx)
        self.weight = weight
        self.exact = exact
        self.source = source
        self.n = (0.0, 1.0, 0.0)
        self.d = 0.0

    def fit(self, verts, faces_all):
        acc = (0.0, 0.0, 0.0)
        core = getattr(self, "core", None) or self.faces
        for fi in core:
            acc = _add(acc, _face_normal(verts, faces_all[fi]))
        n = _unit(acc)
        if _len(n) < 0.5:
            n = (0.0, 1.0, 0.0)
        cv = set(i for fi in core for i in faces_all[fi])
        c = _centroid([verts[i] for i in cv])
        self.n, self.d = n, _dot(n, c)

    def deviation(self, verts):
        return max(abs(_dot(self.n, verts[i]) - self.d) for i in self.verts)


class Line:
    def __init__(self, verts_idx):
        self.verts = list(verts_idx)
        self.c = (0.0, 0.0, 0.0)
        self.u = (1.0, 0.0, 0.0)

    def fit(self, verts):
        self.c, self.u = _principal([verts[i] for i in self.verts])

    def planes(self):
        """Deux plans perpendiculaires dont l'intersection est la droite."""
        u = self.u
        a = (1.0, 0.0, 0.0) if abs(u[0]) < 0.9 else (0.0, 1.0, 0.0)
        e1 = _unit(_cross(u, a))
        e2 = _unit(_cross(u, e1))
        return [(e1, _dot(e1, self.c)), (e2, _dot(e2, self.c))]


# ------------------------------------------------------------ détection
def _edge_faces(faces):
    out = {}
    for fi, f in enumerate(faces):
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            out.setdefault((min(a, b), max(a, b)), []).append(fi)
    return out


def find_planes(verts, faces, tolerance=0.05, groups=None):
    """Plans du modèle. groups : [(indices de sommets, exact)] issus du dessin
    (formes tracées sur une même face) ; un groupe exact est toujours aplati,
    un autre seulement s'il est plat à la tolérance près."""
    ang = math.atan(2.0 * tolerance)
    cos_tol = math.cos(ang)
    cos_tol3 = math.cos(min(3.0 * ang, math.radians(30.0)))
    efaces = _edge_faces(faces)
    neigh = [[] for _ in faces]
    for fl in efaces.values():
        for a in fl:
            for b in fl:
                if a != b:
                    neigh[a].append(b)
    normals = [_face_normal(verts, f) for f in faces]
    owner = [None] * len(faces)
    planes = []
    # 1. Groupes issus du dessin.
    for idx, exact in (groups or []):
        vs = set(idx)
        fl = [fi for fi, f in enumerate(faces) if owner[fi] is None and all(i in vs for i in f)]
        if not fl:
            continue
        pl = Plane(fl, set(i for fi in fl for i in faces[fi]), weight=4.0 if exact else 2.0,
                   exact=exact, source="dessin")
        pl.fit(verts, faces)
        size = _diam([verts[i] for i in pl.verts])
        if not exact and pl.deviation(verts) > tolerance * size:
            continue  # la face dessinée n'est pas plate : laissée à la détection
        for fi in fl:
            owner[fi] = len(planes)
        planes.append(pl)
    claimed = {}  # sommet -> normales des plans déjà trouvés qui le contiennent
    for pl in planes:
        for i in pl.verts:
            claimed.setdefault(i, []).append(pl.n)
    cos_crease = math.cos(math.radians(60.0))  # arête vive : plans à plus de 60°

    def on_crease(i, n):
        """Sommet sur un plan voisin franchement incliné (arête vive à venir)."""
        return any(abs(_dot(m, n)) < cos_crease for m in claimed.get(i, ()))
    # 2. Croissance de régions, des plus grandes faces aux plus petites.
    # Une face dont certains sommets appartiennent déjà à un plan voisin (le
    # bord d'une face plate) est jugée sur ses autres sommets : ces sommets-là
    # iront à l'intersection des deux plans (arête vive), même si la face
    # paraît inclinée parce qu'ils sont encore sur l'arrondi du scan.
    # Germes : d'abord les faces loin des plans déjà trouvés (cœur des surfaces),
    # puis les faces de bord, qui rejoignent alors le plan de leur voisine.
    order = sorted(range(len(faces)),
                   key=lambda i: (any(j in claimed for j in faces[i]), -_len(normals[i])))
    for seed in order:
        if owner[seed] is not None or _len(normals[seed]) < 1e-15:
            continue
        pid = len(planes)
        region, vset = [seed], set(faces[seed])
        rim = set()
        owner[seed] = pid
        acc = normals[seed]
        pts_sum = (0.0, 0.0, 0.0)
        for i in vset:
            pts_sum = _add(pts_sum, verts[i])
        frontier = list(neigh[seed])
        while frontier:
            fi = frontier.pop()
            if owner[fi] is not None:
                continue
            nf = _unit(normals[fi])
            n = _unit(acc)
            # Relâché seulement si la face n'apporte aucun sommet libre nouveau :
            # ses sommets sont soit déjà dans la région, soit sur un plan voisin.
            edge = any(on_crease(i, n) for i in faces[fi]) and \
                all(on_crease(i, n) or i in vset for i in faces[fi])
            if _dot(nf, n) < (cos_tol3 if edge else cos_tol):
                continue
            c = _mul(pts_sum, 1.0 / len(vset))
            newv = vset | set(faces[fi])
            size = _diam([verts[i] for i in newv])
            judged = [i for i in newv if not on_crease(i, n)] or list(newv)
            if max(abs(_dot(n, _sub(verts[i], c))) for i in judged) > tolerance * size:
                continue
            owner[fi] = pid
            region.append(fi)
            if edge:
                rim.add(fi)  # face de bord : ne fait pas pencher le plan
            else:
                acc = _add(acc, normals[fi])
            for i in faces[fi]:
                if i not in vset:
                    vset.add(i)
                    pts_sum = _add(pts_sum, verts[i])
            frontier.extend(neigh[fi])
        pl = Plane(region, vset, weight=1.0 if len(region) > 1 else 0.3)
        pl.core = [fi for fi in region if fi not in rim] or region
        pl.fit(verts, faces)
        planes.append(pl)
        if len(region) > 1:
            for i in vset:
                claimed.setdefault(i, []).append(pl.n)
    return planes, owner


def find_lines(verts, faces, tolerance=0.05, min_vertices=3):
    """Chaînes d'arêtes presque alignées (boucles d'arêtes qui se suivent)."""
    cos_tol = math.cos(math.atan(2.0 * tolerance))
    efaces = _edge_faces(faces)
    vedges = {}
    for a, b in efaces:
        vedges.setdefault(a, []).append(b)
        vedges.setdefault(b, []).append(a)

    def share_face(e1, e2):
        f1 = set(efaces[(min(e1), max(e1))])
        return bool(f1 & set(efaces[(min(e2), max(e2))]))

    def step(prev, cur):
        """Arête qui prolonge (prev, cur) : pas sur une même face, virage le plus faible."""
        d0 = _unit(_sub(verts[cur], verts[prev]))
        best = None
        for nxt in vedges.get(cur, []):
            if nxt == prev or share_face((prev, cur), (cur, nxt)):
                continue
            c = _dot(d0, _unit(_sub(verts[nxt], verts[cur])))
            if c >= cos_tol and (best is None or c > best[0]):
                best = (c, nxt)
        return None if best is None else best[1]

    def straight(chain):
        a, b = verts[chain[0]], verts[chain[-1]]
        L = _len(_sub(b, a))
        if L < 1e-12:
            return False
        u = _mul(_sub(b, a), 1.0 / L)
        for i in chain[1:-1]:
            d = _sub(verts[i], a)
            if _len(_sub(d, _mul(u, _dot(d, u)))) > tolerance * L:
                return False
        return True

    used = set()
    lines = []
    for (a, b) in sorted(efaces):
        if (a, b) in used:
            continue
        chain = [a, b]
        for direction in (0, 1):
            while True:
                prev, cur = (chain[-2], chain[-1]) if direction == 0 else (chain[1], chain[0])
                nxt = step(prev, cur)
                if nxt is None or nxt in chain:
                    break
                trial = chain + [nxt] if direction == 0 else [nxt] + chain
                if not straight(trial):
                    break
                chain = trial
        for x, y in zip(chain, chain[1:]):
            used.add((min(x, y), max(x, y)))
        if len(chain) >= min_vertices:
            lines.append(Line(chain))
    return lines


# ------------------------------------------------------------ redressement
def straighten(vertices, faces, tolerance=0.05, groups=None, iterations=4, lines=True,
               line_weight=0.5, max_move=None, passes=2):
    """Redresse le maillage. Retourne (sommets, info).

    Deux passes : la seconde redétecte plans et droites sur le résultat de la
    première (les bords de faces encore arrondis par le scan y deviennent nets)."""
    verts = [tuple(map(float, v)) for v in vertices]
    first = None
    for _ in range(max(1, passes)):
        verts, info = _straighten_once(verts, faces, tolerance, groups, iterations, lines, line_weight, max_move)
        first = first or info
    moves = [_len(_sub(a, tuple(map(float, b)))) for a, b in zip(verts, vertices)]
    info["planarity_before"] = first["planarity_before"]
    info["max_move"] = max(moves) if moves else 0.0
    info["mean_move"] = sum(moves) / max(1, len(moves))
    info["passes"] = max(1, passes)
    return verts, info


def _straighten_once(vertices, faces, tolerance, groups, iterations, lines, line_weight, max_move):
    x0 = [tuple(map(float, v)) for v in vertices]
    faces = [tuple(f) for f in faces]
    verts = list(x0)
    planes, owner = find_planes(verts, faces, tolerance, groups)
    chains = find_lines(verts, faces, tolerance) if lines else []
    # Longueur d'arête locale : limite de déplacement par sommet.
    local = [0.0] * len(verts)
    count = [0] * len(verts)
    for f in faces:
        for k in range(len(f)):
            a, b = f[k], f[(k + 1) % len(f)]
            L = _len(_sub(verts[a], verts[b]))
            for i in (a, b):
                local[i] += L
                count[i] += 1
    local = [local[i] / count[i] if count[i] else 0.0 for i in range(len(verts))]
    cap = [0.6 * local[i] if max_move is None else max_move for i in range(len(verts))]
    v_planes = [[] for _ in verts]
    for pid, pl in enumerate(planes):
        if len(pl.faces) > 1 or pl.exact:
            for i in pl.verts:
                v_planes[i].append(pid)
    # Une face seule (non rattachée) ne contraint que les sommets sans autre plan :
    # elle ne doit pas retenir le bord d'un plan franc.
    for pid, pl in enumerate(planes):
        if len(pl.faces) == 1 and not pl.exact:
            for i in pl.verts:
                if not v_planes[i]:
                    v_planes[i].append(pid)
    v_lines = [[] for _ in verts]
    for lid, ln in enumerate(chains):
        for i in ln.verts:
            v_lines[i].append(lid)
    before = _planarity(planes, verts, faces)
    capped = 0
    eps = 1e-3
    for it in range(iterations + 1):
        final = it == iterations  # dernière passe : plans seuls, pour une planéité exacte
        for pl in planes:
            pl.fit(verts, faces)
        for ln in chains:
            ln.fit(verts)
        new = list(verts)
        capped = 0
        for i in range(len(verts)):
            if not v_planes[i] and (final or not v_lines[i]):
                continue
            e = 1e-7 if final else eps
            m = [[e, 0.0, 0.0], [0.0, e, 0.0], [0.0, 0.0, e]]
            b = list(_mul(verts[i], e))
            cons = [(planes[p].n, planes[p].d, planes[p].weight) for p in v_planes[i]]
            strong = [p for p in v_planes[i] if len(planes[p].faces) > 1 or planes[p].exact]
            if not final and len(strong) < 2:
                # Sur une arête vive ou un coin, les plans décident seuls : une droite
                # presque parallèle à l'arête rendrait le calcul instable.
                for lid in v_lines[i]:
                    ln = chains[lid]
                    if strong:
                        # Sommet sur un plan : la droite est prise dans ce plan (sinon elle
                        # le percerait en un point lointain et tirerait le sommet).
                        pn = planes[strong[0]].n
                        side = _unit(_cross(ln.u, pn))
                        if _len(side) > 0.5:
                            cons.append((side, _dot(side, ln.c), line_weight))
                    else:
                        cons += [(n, d, line_weight) for n, d in ln.planes()]
            for n, d, w in cons:
                for r in range(3):
                    for c in range(3):
                        m[r][c] += w * n[r] * n[c]
                    b[r] += w * n[r] * d
            x = _solve3(m, b)
            if x is None:
                continue
            if _len(_sub(x, x0[i])) > cap[i]:
                # Contraintes incompatibles ici (plans presque parallèles...) :
                # on se contente du plan principal du sommet.
                capped += 1
                main = max(v_planes[i], key=lambda p: (planes[p].weight, len(planes[p].faces)), default=None)
                if main is None:
                    continue
                pl = planes[main]
                x = _sub(x0[i], _mul(pl.n, _dot(pl.n, x0[i]) - pl.d))
                if _len(_sub(x, x0[i])) > cap[i]:
                    continue
            new[i] = x
        verts = new
    for pl in planes:
        pl.fit(verts, faces)
    moves = [_len(_sub(verts[i], x0[i])) for i in range(len(verts))]
    multi = [p for p in planes if len(p.faces) > 1]
    info = {
        "planes": len(multi), "single_faces": len(planes) - len(multi),
        "drawn_planes": sum(1 for p in planes if p.source == "dessin"),
        "lines": len(chains),
        "max_move": max(moves) if moves else 0.0,
        "mean_move": sum(moves) / max(1, len(moves)),
        "capped": capped,
        "planarity_before": before, "planarity_after": _planarity(planes, verts, faces),
        "corners": sum(1 for i in range(len(verts)) if len(set(v_planes[i])) >= 3),
        "tolerance": tolerance,
    }
    return verts, info


def _planarity(planes, verts, faces):
    """Écart maximal au plan moyen, relatif à la taille, sur les plans de 2 faces et plus."""
    worst = 0.0
    for pl in planes:
        if len(pl.faces) < 2:
            continue
        acc = (0.0, 0.0, 0.0)
        for fi in pl.faces:
            acc = _add(acc, _face_normal(verts, faces[fi]))
        n = _unit(acc)
        c = _centroid([verts[i] for i in pl.verts])
        size = _diam([verts[i] for i in pl.verts]) or 1.0
        dev = max(abs(_dot(n, _sub(verts[i], c))) for i in pl.verts) / size
        worst = max(worst, dev)
    return worst


def line_straightness(verts, lines):
    """Écart maximal à la droite moyenne, relatif à la longueur, pour des chaînes."""
    worst = 0.0
    for ln in lines:
        c, u = _principal([verts[i] for i in ln.verts])
        L = _len(_sub(verts[ln.verts[-1]], verts[ln.verts[0]])) or 1.0
        for i in ln.verts:
            d = _sub(verts[i], c)
            worst = max(worst, _len(_sub(d, _mul(u, _dot(d, u)))) / L)
    return worst
