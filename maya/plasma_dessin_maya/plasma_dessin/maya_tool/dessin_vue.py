"""Dessin des nœuds `plasmaDessin` dans le Viewport 2.0.

Appelé par le plug-in `plasma_dessin_noeuds` à chaque rafraîchissement ; ce
module est rechargé avec le paquet, ce qui permet de changer l'aspect des
dessins sans décharger le plug-in. `prepare` et `bounds` sont du Python pur
(testés hors Maya) ; seul `draw` touche l'API Maya.
"""
import json

BORD = (0.80, 0.80, 0.16)     # v0.40.1 : vert-jaune #cbcd28 (Romain, 7 déc 9 h 10) : lignes de bord
GUIDE = (0.67, 0.55, 1.0)     # violet : lignes guides internes
LEAD = (0.97, 0.98, 1.0)      # sélection principale
ACTIVE = (0.93, 0.95, 0.68)   # sélection
TEMPLATE = (0.45, 0.48, 0.52)
STRAIGHT = (0.92, 0.24, 0.20)  # v0.30.0 Bevel Path : morceau droit (rouge)
TURN = (0.98, 0.78, 0.16)      # v0.30.0 Bevel Path : virage (jaune)
MAX_DOTS = 400                # au-delà, les points de segmentation ne sont pas dessinés
SHOW_DOTS = True              # v0.41.6: WZX Retopo turns the segmentation points off (Romain 15 h 33)


_PREPARED = {}   # texte du nœud -> géométrie prête (le JSON n'est lu qu'une fois)
_BOUNDS = {}     # texte du nœud -> boîte englobante


def _fillet_dots(d, dots):
    """Dots of the arcs of the rounded Pen points (data curve.fillet_marks)."""
    marks = (d.get("curve") or (d.get("data") or {}).get("curve") or {}).get("fillet_marks") or ()
    if not marks or len(dots) != len(d.get("points") or ()):
        return []
    return [tuple(dots[i]) for i in marks if 0 <= i < len(dots)]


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
    if not surf.get("points3d") and d.get("heights") and len(d.get("draw3d") or ()) == len(dots):
        # v0.40.3 (Romain, 7 déc 9 h 57: « encore des points d'accroche visibles »):
        # points raised above the ground, their dots on the raised line
        dots = d["draw3d"]
    line = d.get("draw3d") or dots
    cd = d.get("classic") if d.get("type") == "classic" else None
    if isinstance(cd, dict) and cd.get("points"):
        # Classic (v0.20): the dots are the clicked points, on the line.
        off = float(surf.get("offset") or 0.0)
        nrm = cd.get("normals") or []
        dots = [[p[k] + (nrm[i][k] * off if i < len(nrm) else 0.0) for k in range(3)]
                for i, p in enumerate(cd["points"])]
    extra = []
    handles = []
    closed = bool(d.get("closed"))
    bp = d.get("bevel_path") if d.get("type") == "bevel_path" else None
    if isinstance(bp, dict) and bp.get("stations"):
        # Bevel Path (v0.26.0): both edges of the rounding, lifted by the offset,
        # and a mark across at every corner start / end.
        off = float(surf.get("offset") or 0.0)

        def up(p, n):
            return tuple(p[k] + n[k] * off for k in range(3))
        st = bp["stations"]
        line = [up(s["a"], s["na"]) for s in st]
        extra.append(([up(s["b"], s["nb"]) for s in st], bool(bp.get("closed"))))
        for i in bp.get("ticks") or []:
            if 0 <= i < len(st):
                extra.append(([up(st[i]["a"], st[i]["na"]), up(st[i]["b"], st[i]["nb"])], False))
        closed = bool(bp.get("closed"))
        dots = []
        force = bp.get("force")
        if isinstance(force, dict) and bp.get("pieces"):
            # v0.30.0 (Romain, 15 h 09: « Identifier ligne droite et virage (rouge et
            # jaune) »): straight runs red, turns yellow, on both edges; the force
            # points (corners, moved to edit it) as dots.
            n = len(st)
            for i0, i1, kind in bp["pieces"]:
                col = STRAIGHT if kind == "line" else TURN
                for side, nside in (("a", "na"), ("b", "nb")):
                    pts = [up(st[i % n][side], st[i % n][nside]) for i in range(int(i0), int(i1) + 1)]
                    if len(pts) >= 2:
                        extra.append((pts, False, col))
            # v0.30.2 (Romain, 15 h 44: « plein de points volants »): the corners sit
            # out of each rounded turn, in the air: shown only while selected.
            handles = [tuple(c) for c in force.get("corners") or ()]
    tpd = d.get("tube_path") if d.get("type") == "tube_path" else None
    if isinstance(tpd, dict) and tpd.get("cuts"):
        # Tube Path (v0.32.0): its centre line, four lines along its wall and a
        # ring at its start and end cuts (the wall of the scan, offset included).
        try:
            from ..core import tube_path as tpm
            tp = tpm.TubePath.from_dict(tpd)
            off = float(surf.get("offset") or 0.0)
            r0 = tp.radius()
            if off and r0 > 1e-9:
                tp.scale *= (r0 + off) / r0
            line = tp.centre_line()
            closed = bool(tp.closed)
            dots = [] if closed else [line[0], line[-1]]
            for w in tp.wall_lines(4):
                extra.append((w, False))
            if not closed:
                a, b = tp.span()
                # v0.35.2 (PC test of 0.35.1: after W the joint ring was not
                # seen, under the scan where the tube swells): the rings are
                # drawn a little out of the wall, the joints turquoise
                # v0.35.3 (PC test of 0.35.2: still unseen, the jerrycan handle
                # is an oval, wider than the round tube): drawn over the scan
                extra.append((tp.ring(a, 32, 0.06), False, None, True))
                extra.append((tp.ring(b, 32, 0.06), False, None, True))
                for x, _f in tp.joints:
                    if a < x < b:
                        extra.append((tp.ring(x, 32, 0.08), False, (0.30, 0.86, 0.84), True))
        except Exception:  # noqa: BLE001 - shown as its plain line
            pass
    return {
        "line": [tuple(p) for p in line],
        "dots": [tuple(p) for p in dots],
        "fdots": _fillet_dots(d, dots),
        "closed": closed,
        "guide": d.get("role") == "guide",
        "type": d.get("type", ""),
        "extra": extra,
        "handles": handles,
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
    pts = (pr["line"] + pr["dots"] + list(pr.get("handles") or ())
           + [q for item in pr.get("extra") or () for q in item[0]])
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
    # v0.19: lines twice as thick (Romain: "traits x2 plus gros"); v0.29.0: 30 %
    # thinner (Romain, 6 Dec 2026 15 h 02: « Fait les traits 30% plus fin »).
    width = (4.2 if selected else 2.1 if guide else 2.8)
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
        xarr = []
        for item in prepared.get("extra") or ():
            ln, closed = item[0], item[1]
            if len(ln) >= 2:
                a = om.MPointArray([om.MPoint(*p) for p in ln])
                if closed:
                    a.append(om.MPoint(*ln[0]))
                xarr.append((a, item[2] if len(item) > 2 else None, bool(item[3]) if len(item) > 3 else False))
        hs = prepared.get("handles") or ()
        harr = om.MPointArray([om.MPoint(*p) for p in hs]) if hs else None
        arrays = prepared["_arrays"] = (arr, darr, xarr, harr)
    arr, darr, xarr, harr = arrays
    if arr is not None:
        dm.setColor(om.MColor(st["color"] + (1.0,)))
        dm.setLineWidth(st["width"])
        dm.setLineStyle(omr.MUIDrawManager.kDashed if st["dashed"] else omr.MUIDrawManager.kSolid)
        dm.lineStrip(arr, False)
        for a, col, xr in xarr:
            if col is None and not xr:
                dm.lineStrip(a, False)
        dm.setLineStyle(omr.MUIDrawManager.kSolid)
        # coloured pieces (Bevel Path: straight red, turns yellow) over the role colour
        for a, col, xr in xarr:
            if col is not None and not xr:
                dm.setColor(om.MColor(col + (1.0,)))
                dm.setLineWidth(st["width"] + 0.7)   # v0.30.2: readable (PC test of 0.30.1)
                dm.lineStrip(a, False)
        # v0.35.3: Tube Path rings, seen whole over the scan (x-ray)
        over = [(a, col) for a, col, xr in xarr if xr]
        if over:
            inx = hasattr(dm, "beginDrawInXray")
            if inx:
                dm.beginDrawInXray()
            try:
                for a, col in over:
                    dm.setColor(om.MColor((col or st["color"]) + (1.0,)))
                    dm.setLineWidth(st["width"])
                    dm.lineStrip(a, False)
            finally:
                if inx:
                    dm.endDrawInXray()
    if darr is not None and SHOW_DOTS:
        dm.setColor(om.MColor(st["dot_color"] + (1.0,)))
        dm.setPointSize(st["dot"])
        dm.points(darr, False)
    elif not SHOW_DOTS and prepared.get("fdots"):
        # v0.41.16 (Romain, 7 déc 18 h 25): segmentation points hidden, those of
        # the rounded points (Fillet Points) shown
        farr = prepared.get("_farr")
        if farr is None:
            farr = prepared["_farr"] = om.MPointArray([om.MPoint(*p) for p in prepared["fdots"]])
        dm.setColor(om.MColor(st["dot_color"] + (1.0,)))
        dm.setPointSize(st["dot"])
        dm.points(farr, False)
    if harr is not None and status in ("lead", "active"):
        dm.setColor(om.MColor(st["dot_color"] + (1.0,)))
        dm.setPointSize(st["dot"] + 2.0)
        dm.points(harr, False)
