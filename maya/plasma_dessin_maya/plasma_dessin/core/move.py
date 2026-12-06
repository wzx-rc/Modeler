"""Déplacer des dessins (v0.21.1).

Romain, 6 déc 2026 : « Possibilité de déplacer les Draw Curve ». Les dessins
se déplacent avec l'outil Move de Maya ; au relâché, le décalage du transform
est reporté dans les données du dessin (coordonnées monde), le transform revient
à zéro, et les maillages liés sont refaits.

Ici, sans Maya : le décalage d'un dessin dans son repère, et ses données
décalées. Les champs 2D sont dans le repère de projection du dessin (sol : x, z) ;
les champs 3D sont en coordonnées monde.
"""
import copy

from .surface import Frame

# Champs 2D (repère du dessin) : listes de points, ou un point.
_LISTS_2D = ("points", "corners", "control_polygon", "base_points")
_POINTS_2D = ("center",)


def frame_of(data):
    """Repère de projection du dessin : celui de son scan, sinon le sol (+Y)."""
    surf = data.get("surface") or {}
    return Frame(surf.get("axis", "+Y") if surf else "+Y")


def delta2d(data, t3):
    """Décalage monde t3 vu dans le repère du dessin (u, v)."""
    f = frame_of(data)
    return f.to2d(t3)


def _add2(p, d):
    return [float(p[0]) + d[0], float(p[1]) + d[1]] + [float(x) for x in p[2:]]


def _add3(p, t):
    return [float(p[0]) + t[0], float(p[1]) + t[1], float(p[2]) + t[2]]


def shift_data(data, t3, rigid=False):
    """Données du dessin déplacé de t3 (monde).

    Les champs 2D sont décalés dans le repère du dessin ; ses liens (accroches
    à d'autres dessins) sont lâchés, comme avec la croix de déplacement.
    rigid : les champs 3D (ligne affichée, points sur le scan, primitive) sont
    décalés aussi, tels quels. Sinon la ligne affichée est retirée et la scène
    refait ligne et surface sur le support (le dessin épouse alors le scan à sa
    nouvelle place).
    Un Classic garde toujours ses points 3D, décalés : il n'est jamais drapé."""
    out = copy.deepcopy(data)
    d = delta2d(data, t3)
    for key in _LISTS_2D:
        if out.get(key):
            out[key] = [_add2(q, d) for q in out[key]]
    for key in _POINTS_2D:
        if out.get(key):
            out[key] = _add2(out[key], d)
    arc = out.get("arc")
    if isinstance(arc, dict):
        for key in ("start", "end", "through"):
            if arc.get(key):
                arc[key] = _add2(arc[key], d)
    corner = out.get("corner")
    if isinstance(corner, dict) and corner.get("points"):
        corner["points"] = [_add2(q, d) for q in corner["points"]]
    fp = out.get("fit_plane")
    if isinstance(fp, dict) and fp.get("point"):
        fp["point"] = _add3(fp["point"], t3)
    cl = out.get("classic")
    if isinstance(cl, dict) and cl.get("points"):
        cl["points"] = [_add3(q, t3) for q in cl["points"]]
    out["refs"] = {}
    classic = out.get("type") == "classic"
    if not rigid and not classic:
        out.pop("draw3d", None)     # laid again on the support by the scene (surface too)
    if rigid or classic:
        if out.get("draw3d"):
            out["draw3d"] = [_add3(q, t3) for q in out["draw3d"]]
        surf = out.get("surface")
        if isinstance(surf, dict):
            for key in ("points3d", "curve3d"):
                if surf.get(key):
                    surf[key] = [_add3(q, t3) for q in surf[key]]
            prim = surf.get("primitive")
            if isinstance(prim, dict):
                for key in ("point", "center"):
                    if prim.get(key) and len(prim[key]) == 3:
                        prim[key] = _add3(prim[key], t3)
            plane = surf.get("plane")
            if isinstance(plane, dict) and plane.get("point") and len(plane["point"]) == 3:
                plane["point"] = _add3(plane["point"], t3)    # its drawing plane goes with it
        if classic and not rigid:
            # The scene keeps a Classic line as given (curve3d / points3d).
            out["curve3d"] = out.pop("draw3d", None) or []
            pts3 = (out.get("surface") or {}).get("points3d")
            if pts3:
                out["points3d"] = pts3
    return out


def same_support(data, lifter):
    """True when the drawing lies on the current support (same scan and side,
    or the ground with no scan): its line can then be laid again on it."""
    surf = data.get("surface") or {}
    if not surf:
        return not lifter.active
    if not lifter.active or surf.get("air"):
        # A line on a plane in the air (v0.23.0) moves as it is, its plane with it.
        return False
    if surf.get("axis", "+Y") != lifter.frame.name:
        return False
    mesh = (surf.get("mesh") or "").split("|")[-1]
    if mesh != (lifter.name or "").split("|")[-1] or bool(surf.get("plane")) != (lifter.plane is not None):
        return False
    if surf.get("plane"):
        from .surface import PlaneSurface
        try:
            return PlaneSurface.from_dict(surf["plane"]).same(lifter.plane)
        except (KeyError, TypeError, ValueError):
            return False
    return True
