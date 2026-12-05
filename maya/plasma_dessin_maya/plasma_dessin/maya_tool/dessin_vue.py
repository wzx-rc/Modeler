"""Dessin des nœuds `plasmaDessin` dans le Viewport 2.0.

Appelé par le plug-in `plasma_dessin_noeuds` à chaque rafraîchissement ; ce
module est rechargé avec le paquet, ce qui permet de changer l'aspect des
dessins sans décharger le plug-in. `prepare` et `bounds` sont du Python pur
(testés hors Maya) ; seul `draw` touche l'API Maya.
"""
import json

BORD = (0.27, 0.77, 0.55)     # vert (v0.19 : un peu plus foncé) : lignes de bord
GUIDE = (0.67, 0.55, 1.0)     # violet : lignes guides internes
LEAD = (0.97, 0.98, 1.0)      # sélection principale
ACTIVE = (0.80, 1.0, 0.92)    # sélection
TEMPLATE = (0.45, 0.48, 0.52)
MAX_DOTS = 400                # au-delà, les points de segmentation ne sont pas dessinés


_PREPARED = {}   # texte du nœud -> géométrie prête (le JSON n'est lu qu'une fois)
_BOUNDS = {}     # texte du nœud -> boîte englobante


def prepare(text):
    """Géométrie à dessiner depuis le JSON du nœud, gardée en mémoire : Maya
    redemande chaque dessin à chaque image, le JSON n'est relu que s'il change."""
    hit = _PREPARED.get(text)
    if hit is None:
        if len(_PREPARED) > 2000:
            _PREPARED.clear()
        hit = _PREPARED[text] = _prepare(text) or False
    return hit or None


def _prepare(text):
    """Géométrie à dessiner depuis le JSON du nœud.

    line : polyligne 3D affichée (épouse le scan si le dessin a été posé dessus)
    dots : points de segmentation 3D (sommets du futur maillage)
    """
    try:
        d = json.loads(text or "{}")
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    surf = d.get("surface") or {}
    dots = surf.get("points3d") or [[p[0], 0.0, p[1]] for p in d.get("points", [])]
    line = d.get("draw3d") or dots
    cd = d.get("classic") if d.get("type") == "classic" else None
    if isinstance(cd, dict) and cd.get("points"):
        # Classic (v0.20): the dots are the clicked points, on the line.
        off = float(surf.get("offset") or 0.0)
        nrm = cd.get("normals") or []
        dots = [[p[k] + (nrm[i][k] * off if i < len(nrm) else 0.0) for k in range(3)]
                for i, p in enumerate(cd["points"])]
    return {
        "line": [tuple(p) for p in line],
        "dots": [tuple(p) for p in dots],
        "closed": bool(d.get("closed")),
        "guide": d.get("role") == "guide",
        "type": d.get("type", ""),
    }


def bounds(text):
    """(min, max) de la boîte englobante, avec une petite marge."""
    hit = _BOUNDS.get(text)
    if hit is None:
        if len(_BOUNDS) > 2000:
            _BOUNDS.clear()
        hit = _BOUNDS[text] = _bounds(text)
    return hit


def _bounds(text):
    pr = prepare(text) or {"line": [], "dots": []}
    pts = pr["line"] + pr["dots"]
    if not pts:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    pad = 0.01 * max(hi[i] - lo[i] for i in range(3)) + 1e-4
    return tuple(v - pad for v in lo), tuple(v + pad for v in hi)


def style(prepared, status):
    """Couleur, épaisseur, tirets et taille des points selon le rôle et la sélection."""
    guide = prepared["guide"]
    base = GUIDE if guide else BORD
    color = {"lead": LEAD, "active": ACTIVE, "template": TEMPLATE}.get(status, base)
    selected = status in ("lead", "active")
    # v0.19: lines twice as thick (Romain: "traits x2 plus gros").
    width = (6.0 if selected else 3.0 if guide else 4.0)
    dot = 7.0 if selected else 5.0
    return {"color": color, "width": width, "dashed": guide, "dot": dot, "dot_color": base if selected else color}


def is_edited(uuid):
    """Le dessin en cours d'édition est caché : l'aperçu de l'outil le remplace."""
    try:
        from . import controller
        c = controller._controller
        return c is not None and c.session.editing == uuid
    except Exception:  # noqa: BLE001
        return False


def draw(dm, prepared, status, frameContext=None):
    import maya.api.OpenMaya as om
    import maya.api.OpenMayaRender as omr
    st = style(prepared, status)
    # Les tableaux de points Maya sont faits une fois par dessin puis gardés.
    arrays = prepared.get("_arrays")
    if arrays is None:
        line = prepared["line"]
        arr = None
        if len(line) >= 2:
            arr = om.MPointArray([om.MPoint(*p) for p in line])
            if prepared["closed"]:
                arr.append(om.MPoint(*line[0]))
        dots = prepared["dots"]
        darr = om.MPointArray([om.MPoint(*p) for p in dots]) if dots and len(dots) <= MAX_DOTS else None
        arrays = prepared["_arrays"] = (arr, darr)
    arr, darr = arrays
    if arr is not None:
        dm.setColor(om.MColor(st["color"] + (1.0,)))
        dm.setLineWidth(st["width"])
        dm.setLineStyle(omr.MUIDrawManager.kDashed if st["dashed"] else omr.MUIDrawManager.kSolid)
        dm.lineStrip(arr, False)
        dm.setLineStyle(omr.MUIDrawManager.kSolid)
    if darr is not None:
        dm.setColor(om.MColor(st["dot_color"] + (1.0,)))
        dm.setPointSize(st["dot"])
        dm.points(darr, False)
