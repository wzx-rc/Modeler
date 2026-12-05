"""Chemin : des courbes ouvertes jointes bout à bout en une seule ligne.

Comme « Joindre » dans un logiciel de dessin vectoriel : les morceaux dont
les extrémités se touchent (à la tolérance près) sont mis bout à bout, dans
le bon sens. Si la chaîne revient sur son départ, le chemin est fermé et peut
servir de contour (ou de forme intérieure) au remplissage en quads.

Les points de chaque morceau sont gardés tels quels (sa segmentation devient
celle du chemin), la jonction n'est comptée qu'une fois.
"""
import math


def _d(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _length(pts, closed=False):
    n = len(pts)
    total = sum(_d(pts[i], pts[i + 1]) for i in range(n - 1))
    if closed and n > 2:
        total += _d(pts[-1], pts[0])
    return total


def default_tolerance(pieces):
    """0,5 % de la diagonale de l'ensemble : les extrémités accrochées
    (identiques) se joignent, des courbes Maya presque jointives aussi."""
    pts = [p for pc in pieces for p in pc["points"]]
    if not pts:
        return 1e-9
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    return max(1e-9, 0.005 * diag)


def join(pieces, tol=None, close=False):
    """pieces : [{"id", "points": [(u, v), ...], "closed": bool}].

    Retourne (chemins, info). chemins : [{"points", "closed", "ids"}] ;
    info : {"tolerance", "kept_closed": ids des formes déjà fermées (gardées
    à part), "gaps": [écart entre les deux bouts de chaque chemin resté ouvert],
    "forced": nombre de chemins fermés de force (close=True)}.
    """
    if tol is None:
        tol = default_tolerance(pieces)
    open_pieces = []
    kept_closed = []
    for pc in pieces:
        pts = [tuple(p) for p in pc["points"]]
        if pc.get("closed"):
            kept_closed.append(pc.get("id"))
            continue
        # Points doublés consécutifs : retirés.
        clean = [pts[0]] if pts else []
        for q in pts[1:]:
            if _d(q, clean[-1]) > 1e-12:
                clean.append(q)
        if len(clean) >= 2:
            open_pieces.append({"id": pc.get("id"), "points": clean})

    paths = []
    remaining = list(open_pieces)
    while remaining:
        first = remaining.pop(0)
        chain = list(first["points"])
        ids = [first["id"]]
        grown = True
        while grown:
            grown = False
            if len(chain) > 2 and _d(chain[0], chain[-1]) <= tol:
                break  # la boucle est bouclée
            best = None
            for k, pc in enumerate(remaining):
                a, b = pc["points"][0], pc["points"][-1]
                for where, end, other, rev in (("end", chain[-1], a, False), ("end", chain[-1], b, True),
                                               ("start", chain[0], b, False), ("start", chain[0], a, True)):
                    d = _d(end, other)
                    if d <= tol and (best is None or d < best[0]):
                        best = (d, k, where, rev)
            if best is None:
                break
            _, k, where, rev = best
            pc = remaining.pop(k)
            pts = list(reversed(pc["points"])) if rev else list(pc["points"])
            if where == "end":
                chain = chain + pts[1:]
                ids.append(pc["id"])
            else:
                chain = pts[:-1] + chain
                ids.insert(0, pc["id"])
            grown = True
        closed = len(chain) >= 4 and _d(chain[0], chain[-1]) <= tol
        if closed:
            chain = chain[:-1]
        paths.append({"points": chain, "closed": closed, "ids": ids})

    gaps, forced = [], 0
    for pth in paths:
        if pth["closed"]:
            continue
        gap = _d(pth["points"][0], pth["points"][-1])
        if close and len(pth["points"]) >= 3:
            pth["closed"] = True
            forced += 1
        else:
            gaps.append(gap)
    return paths, {"tolerance": tol, "kept_closed": kept_closed, "gaps": gaps, "forced": forced}


def describe(paths, info):
    """Phrase pour l'artiste."""
    n = len(paths)
    if n == 0:
        return "Aucune courbe ouverte à joindre"
    closed = sum(1 for p in paths if p["closed"])
    parts = []
    if n == 1:
        p = paths[0]
        parts.append("Chemin %s : %d courbe%s, %d points" % (
            "fermé" if p["closed"] else "ouvert", len(p["ids"]), "s" if len(p["ids"]) > 1 else "",
            len(p["points"])))
    else:
        parts.append("%d chemins (%d fermé%s)" % (n, closed, "s" if closed > 1 else ""))
    if info.get("forced"):
        parts.append("fermé de force par un segment droit")
    if info.get("gaps"):
        parts.append("extrémités à %.3g l'une de l'autre : coche « Fermer » pour le fermer, "
                     "ou accroche les bouts" % min(info["gaps"]))
    if info.get("kept_closed"):
        parts.append("%d forme%s déjà fermée%s laissée%s telle%s quelle%s" % (
            (len(info["kept_closed"]),) + ("s",) * 5 if len(info["kept_closed"]) > 1
            else (1, "", "", "", "", "")))
    return " · ".join(parts)
