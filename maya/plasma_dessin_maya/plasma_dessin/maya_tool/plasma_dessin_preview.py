"""Plug-in Maya (API 2.0) : aperçu du dessin dans le Viewport 2.0, et commande
annulable `plasmaQuadFill` qui crée le maillage du remplissage en quads.

Un localisateur temporaire, jamais sauvegardé, dessine l'état de la session
par MUIDrawManager : lignes en cours, fantôme, poignées, cible d'accroche et
textes d'aide. Rien n'est écrit dans la scène pendant le dessin.
"""
import json
import math

import maya.api.OpenMaya as om
import maya.api.OpenMayaRender as omr
import maya.api.OpenMayaUI as omui


def maya_useNewAPI():
    pass


NODE_NAME = "plasmaDessinPreview"
NODE_ID = om.MTypeId(0x0007F3A1)  # plage réservée aux plug-ins locaux
DB_CLASS = "drawdb/geometry/plasmaDessinPreview"
REGISTRANT = "plasmaDessinPreviewOverride"

# v0.19: the edge-line green a little darker, lines twice as thick.
# v0.40.1 (Romain, 7 déc 9 h 10: « Curve et Outliner aux nouvelles couleurs »): lines
# yellow-green #cbcd28 (drawings), meshes blue #00abee
ACCENT = om.MColor((0.80, 0.80, 0.16, 1.0))
ACCENT_DIM = om.MColor((0.80, 0.80, 0.16, 0.55))
SAND = om.MColor((0.95, 0.75, 0.45, 1.0))
WHITE = om.MColor((0.95, 0.96, 0.97, 1.0))
GREY = om.MColor((0.62, 0.66, 0.70, 0.9))
DARK = om.MColor((0.08, 0.10, 0.12, 1.0))
EDGE_BLUE = om.MColor((0.0, 0.67, 0.93, 1.0))   # v0.32.0: flat-line handles of a Bevel Path
WARN = om.MColor((1.0, 0.62, 0.35, 1.0))
# v0.39.4 (Romain, 7 déc 6 h 39: « Les poignées sont très peu visibles de cette
# couleur »): handles bright yellow on a dark ring, seen on the light grey scan
# v0.40.1: orange, apart from the yellow-green lines
HANDLE = om.MColor((1.0, 0.55, 0.12, 1.0))
GUIDE = om.MColor((0.67, 0.55, 1.0, 1.0))      # lignes guides internes
GUIDE_DIM = om.MColor((0.67, 0.55, 1.0, 0.45))
# Flat plane (v0.19, Romain: "gris foncé et plus transparent"): dark grey,
# very translucent, a fine grey grid and a light grey border.
PLANE_FILL = om.MColor((0.13, 0.14, 0.15, 0.13))
PLANE_CELL = om.MColor((0.50, 0.52, 0.55, 0.28))
PLANE_GLOW = om.MColor((0.30, 0.32, 0.35, 0.12))   # wide soft band under the border
PLANE_HALO = om.MColor((0.45, 0.47, 0.50, 0.30))
PLANE_EDGE = om.MColor((0.72, 0.74, 0.77, 0.95))
MODE_PLANE = om.MColor((0.66, 0.68, 0.71, 0.92))   # "FLAT PLANE" banner, grey like the plane
MODE_FREE = om.MColor((0.80, 0.80, 0.16, 1.0))
MODE_FREE_BACK = om.MColor((0.08, 0.10, 0.12, 0.85))
FIT_REGION = om.MColor((0.95, 0.75, 0.45, 0.8))   # scan region a fit captured (sand)
# Classic tool (v0.20): handles drawn like SplitIt V2's (screen pixels, dark ring).
CLASSIC_FIRST = om.MColor((1.0, 0.83, 0.64, 1.0))   # ring of the first point
UP = om.MVector(0.0, 1.0, 0.0)


def _label(dm, pos, text, color, back, width, height):
    """Centered text on a filled box. The box is the text's own background
    (text2d backgroundSize / backgroundColor), drawn under the text: a filled
    rect2d drawn first ends up OVER the text in VP2 (Maya 2027 showed the flat
    plane banner as an empty light-blue box, and dimmed the free-draw one)."""
    dm.setColor(color)
    try:
        dm.text2d(pos, _t(text), omr.MUIDrawManager.kCenter, [int(width), int(height)], back)
        return
    except Exception:  # noqa: BLE001 - older signature: outline box + bright text
        pass
    dm.setColor(back)
    dm.rect2d(om.MPoint(pos.x, pos.y + height * 0.25), om.MVector(0, 1, 0), width * 0.5, height * 0.5, False)
    dm.setColor(color if back.a < 0.5 or color.r + color.g + color.b > 1.5 else WHITE)
    dm.text2d(pos, _t(text), omr.MUIDrawManager.kCenter)


def _t(text):
    """Texte pour MUIDrawManager, qui ne sait dessiner que l'ASCII (un accent
    fait apparaître des carrés puis tout l'alphabet de la police)."""
    try:
        from plasma_dessin.core.texte import ascii_text
        return ascii_text(text)
    except Exception:
        return str(text).encode("ascii", "replace").decode("ascii")


def _overlay():
    try:
        from plasma_dessin.maya_tool import controller
        return controller.current_overlay()
    except Exception:
        return None


def _perf(name, t0):
    try:
        import time
        from plasma_dessin.maya_tool import perf
        perf.add(name, time.perf_counter() - t0)
    except Exception:
        pass



AXIS_COLORS = (om.MColor((0.93, 0.27, 0.27, 1.0)), om.MColor((0.40, 0.85, 0.30, 1.0)),
               om.MColor((0.25, 0.55, 1.0, 1.0)))
AXIS_HOT = om.MColor((1.0, 0.92, 0.35, 1.0))


AXIS_SKY = om.MColor((0.35, 0.80, 1.0, 1.0))   # v0.40.6: the offset arrow on the scan


def _draw_gizmo(dm, gz, pxc, w3c, px3=None):
    """Two arrows from the point, gz["px"] pixels long, the colour of the
    world axis each one runs along (X red, Y green, Z blue), yellow when hot.
    v0.40.3: a third one along gz["up"] (the plane's normal, no scan)."""
    at = gz["at"]
    c = pxc(at)
    if c is None:
        return
    a3 = w3c(at)
    length = float(gz.get("px", 56.0))
    eps = 1e-3
    tips = [(k, w3c((at[0] + ux * eps, at[1] + uy * eps))) for k, (ux, uy) in enumerate(gz["axes"])]
    up = gz.get("up")
    if up and px3 is not None:
        tips.append((2, om.MPoint(a3.x + up[0] * eps, a3.y + up[1] * eps, a3.z + up[2] * eps)))
    for k, q3 in tips:
        t = px3(q3) if px3 is not None else pxc((at[0] + gz["axes"][k][0] * eps, at[1] + gz["axes"][k][1] * eps))
        if t is None:
            continue
        vx_, vy_ = t.x - c.x, t.y - c.y
        L = (vx_ * vx_ + vy_ * vy_) ** 0.5
        if L < 1e-9:
            continue
        vx_, vy_ = vx_ / L, vy_ / L
        d3 = q3 - a3
        comp = [abs(d3.x), abs(d3.y), abs(d3.z)]
        col = AXIS_HOT if gz.get("hot") == k else (
            AXIS_SKY if (k == 2 and gz.get("offset")) else AXIS_COLORS[comp.index(max(comp))])
        tip = om.MPoint(c.x + vx_ * length, c.y + vy_ * length)
        base = om.MPoint(c.x + vx_ * (length - 11.0), c.y + vy_ * (length - 11.0))
        nx, ny = -vy_, vx_
        dm.setColor(om.MColor((0.08, 0.10, 0.12, 1.0)))
        dm.setLineWidth(5.0)
        dm.line2d(om.MPoint(c.x + vx_ * 9.0, c.y + vy_ * 9.0), base)
        dm.setColor(col)
        dm.setLineWidth(2.6)
        dm.line2d(om.MPoint(c.x + vx_ * 9.0, c.y + vy_ * 9.0), base)
        tri = om.MPointArray([tip, om.MPoint(base.x + nx * 5.0, base.y + ny * 5.0),
                              om.MPoint(base.x - nx * 5.0, base.y - ny * 5.0)])
        try:
            dm.mesh2d(omr.MUIDrawManager.kTriangles, tri)
        except Exception:  # noqa: BLE001 - older draw managers: the outline
            dm.line2d(tip, tri[1])
            dm.line2d(tip, tri[2])
            dm.line2d(tri[1], tri[2])
    dm.setColor(om.MColor((0.08, 0.10, 0.12, 1.0)))
    dm.rect2d(c, om.MVector(0, 1, 0), 5.0, 5.0, True)
    dm.setColor(om.MColor((1.0, 0.55, 0.12, 1.0)))
    dm.rect2d(c, om.MVector(0, 1, 0), 3.5, 3.5, True)

class PreviewNode(omui.MPxLocatorNode):
    def __init__(self):
        omui.MPxLocatorNode.__init__(self)

    @staticmethod
    def creator():
        return PreviewNode()

    @staticmethod
    def initialize():
        pass

    def isBounded(self):
        return False

    def excludeAsLocator(self):
        # Reste visible même si l'affichage des localisateurs est coupé.
        return False


class PreviewData(om.MUserData):
    """Kept by VP2 from frame to frame (deleteAfterUse False, as in Maya's
    footPrintNode sample) and released by Maya when the node goes, possibly
    when Maya quits after Python. It holds nothing (v0.19.4): the overlay,
    whose functions reach the controller, the scan and the session, is asked
    for in addUIDrawables and dropped at the end of the frame."""

    def __init__(self):
        try:
            om.MUserData.__init__(self, False)
        except TypeError:
            om.MUserData.__init__(self)


class PreviewOverride(omr.MPxDrawOverride):
    def __init__(self, obj):
        omr.MPxDrawOverride.__init__(self, obj, None, True)

    @staticmethod
    def creator(obj):
        return PreviewOverride(obj)

    def supportedDrawAPIs(self):
        return omr.MRenderer.kAllDevices

    def isBounded(self, objPath, cameraPath):
        return False

    def boundingBox(self, objPath, cameraPath):
        return om.MBoundingBox()

    def hasUIDrawables(self):
        return True

    def prepareForDraw(self, objPath, cameraPath, frameContext, oldData):
        return oldData if isinstance(oldData, PreviewData) else PreviewData()

    def addUIDrawables(self, objPath, dm, frameContext, data):
        ov = _overlay()
        if ov is None or not ov.active:
            return
        import time
        t_draw = time.perf_counter()
        try:
            self._draw(dm, frameContext, ov)
        finally:
            _perf("apercu.dessiner", t_draw)

    def _draw(self, dm, frameContext, ov):
        vx, vy, vw, vh = frameContext.getViewportDimensions()
        guide = getattr(ov, "guide", False)
        accent, accent_dim = (GUIDE, GUIDE_DIM) if guide else (ACCENT, ACCENT_DIM)
        vpm = frameContext.getMatrix(omr.MFrameContext.kViewProjMtx)

        lift = getattr(ov, "lift", None)  # mesh source : (x, z) -> (x, y, z) relevé

        def w3(p):
            if lift is not None:
                return om.MPoint(*lift(p))
            return om.MPoint(p[0], 0.0, p[1])

        def px(p):
            q = w3(p) * vpm
            if q.w <= 1e-9:
                return None
            return om.MPoint(vx + (q.x / q.w + 1.0) * 0.5 * vw,
                             vy + (q.y / q.w + 1.0) * 0.5 * vh)

        drape = getattr(ov, "drape", None)
        prim_map = getattr(ov, "prim_map", None)   # circle / rectangle kept flat on the scan

        def strip(points, closed, flat=False):
            if flat and prim_map is not None and len(points) >= 2:
                pts3 = prim_map(points)
                base3 = list(pts3)
                prim_line = getattr(ov, "prim_line", None)
                if prim_line is not None and len(pts3) >= 3:
                    try:
                        pts3 = prim_line(pts3, closed)
                    except Exception:  # noqa: BLE001 - the flat shape
                        pass
                arr = om.MPointArray([om.MPoint(*q) for q in pts3])
                if closed:
                    arr.append(om.MPoint(*pts3[0]))
                dm.lineStrip(arr, False)
                return base3
            if drape is not None and len(points) >= 2:  # la ligne épouse le scan
                pts3 = drape(points, closed)
                arr = om.MPointArray([om.MPoint(*q) for q in pts3])
                if closed:
                    arr.append(om.MPoint(*pts3[0]))
                dm.lineStrip(arr, False)
                at = getattr(pts3, "at", None)
                return [pts3[i] for i in at] if at else list(pts3)
            arr = om.MPointArray([w3(p) for p in points])
            if closed and points:
                arr.append(w3(points[0]))
            dm.lineStrip(arr, False)
            return [tuple(w3(p))[:3] for p in points]

        def begin():
            try:
                dm.beginDrawable(omr.MUIDrawManager.kNonSelectable)
            except Exception:
                dm.beginDrawable()

        # Plan net : bleu clair translucide et sa grille fine, dessinés avec la
        # profondeur de la scène : on voit où le scan passe devant ou derrière.
        quad = getattr(ov, "plane_quad", None)
        if quad and len(quad) == 4:
            begin()
            try:
                pts = [om.MPoint(*q) for q in quad]
                dm.setColor(PLANE_FILL)
                dm.mesh(omr.MUIDrawManager.kTriangles,
                        om.MPointArray([pts[0], pts[1], pts[2], pts[0], pts[2], pts[3]]))
                cells = getattr(ov, "plane_cells", None)
                if cells:
                    dm.setLineStyle(omr.MUIDrawManager.kSolid)
                    dm.setLineWidth(1.0)
                    dm.setColor(PLANE_CELL)
                    arr = om.MPointArray()
                    for a, b in cells:
                        arr.append(om.MPoint(*a))
                        arr.append(om.MPoint(*b))
                    dm.mesh(omr.MUIDrawManager.kLines, arr)
            except Exception:
                pass
            dm.endDrawable()

        bev = getattr(ov, "bevel3d", None)
        if bev:
            # v0.31.0: the Bevel Path being edited, as it will be rebuilt: straight
            # runs red, turns yellow, cuts across white.
            begin()
            try:
                for line, kind in bev:
                    if len(line) < 2 or kind in ("ring", "joint", "assist"):
                        continue
                    col = {"line": (0.92, 0.24, 0.20, 1.0), "turn": (0.98, 0.78, 0.16, 1.0),
                           "tube": (0.95, 0.27, 0.32, 1.0),              # v0.32.0 Tube Path wall
                           "trace": (0.55, 0.58, 0.62, 1.0)}.get(        # read, not kept
                        kind, (0.95, 0.95, 0.95, 1.0))
                    dm.setColor(om.MColor(col))
                    dm.setLineWidth({"cut": 2.0, "tube": 2.0, "trace": 1.5}.get(kind, 3.5))
                    dm.lineStrip(om.MPointArray([om.MPoint(*q) for q in line]), False)
            except Exception:
                pass
            dm.endDrawable()
            rings = [(line, kind) for line, kind in bev
                     if kind in ("ring", "joint", "assist") and len(line) >= 2]
            if rings:
                # v0.35.1 (Romain 18 h 38: the ring left behind must stay visible):
                # Tube Path rings drawn whole, over the scan the tube lies on
                begin()
                xr = hasattr(dm, "beginDrawInXray")
                try:
                    if xr:
                        dm.beginDrawInXray()
                    for line, kind in rings:
                        # v0.36.0: Assist proposals purple, until W / Esc
                        dm.setColor(om.MColor({"joint": (0.30, 0.86, 0.84, 1.0),
                                               "assist": (0.72, 0.42, 0.98, 1.0)}.get(
                                                   kind, (0.95, 0.95, 0.95, 1.0))))
                        dm.setLineWidth(3.0 if kind == "assist" else 2.6)
                        dm.lineStrip(om.MPointArray([om.MPoint(*q) for q in line]), False)
                    if xr:
                        dm.endDrawInXray()
                except Exception:
                    pass
                dm.endDrawable()

        classic = getattr(ov, "classic", None)
        if classic and len(classic.get("curve") or ()) >= 2:
            begin()
            try:
                try:
                    dm.setDepthPriority(omr.MRenderItem.sActiveWireDepthPriority)
                except Exception:
                    pass
                dm.setLineStyle(omr.MUIDrawManager.kDashed if guide else omr.MUIDrawManager.kSolid)
                dm.setLineWidth(2.8)
                dm.setColor(accent)
                arr = om.MPointArray([om.MPoint(*q) for q in classic["curve"]])
                if classic.get("closed"):
                    arr.append(om.MPoint(*classic["curve"][0]))
                dm.lineStrip(arr, False)
                dm.setLineStyle(omr.MUIDrawManager.kSolid)
            except Exception:
                pass
            dm.endDrawable()

        begin()
        xray = hasattr(dm, "beginDrawInXray")
        if xray:
            dm.beginDrawInXray()

        # Bord du plan net, toujours visible : un halo large et doux, puis le
        # trait cyan net par-dessus (bord lumineux).
        grid = getattr(ov, "plane_grid", None)
        if grid:
            dm.setLineStyle(omr.MUIDrawManager.kSolid)
            for width, color in ((7.0, PLANE_GLOW), (3.5, PLANE_HALO), (1.6, PLANE_EDGE)):
                dm.setLineWidth(width)
                dm.setColor(color)
                for a, b in grid:
                    dm.line(om.MPoint(*a), om.MPoint(*b))

        # Scan region captured by a fit (Circle / Arc / Bevel), like the face
        # selection plasma_retopo makes: its border, always visible.
        region = getattr(ov, "fit_region", None)
        if region:
            dm.setLineStyle(omr.MUIDrawManager.kSolid)
            dm.setLineWidth(1.5)
            dm.setColor(FIT_REGION)
            arr = om.MPointArray()
            for a, b in region:
                arr.append(om.MPoint(float(a[0]), float(a[1]), float(a[2])))
                arr.append(om.MPoint(float(b[0]), float(b[1]), float(b[2])))
            try:
                dm.mesh(omr.MUIDrawManager.kLines, arr)
            except Exception:
                for i in range(0, len(arr), 2):
                    dm.line(arr[i], arr[i + 1])

        # Points des composants validés : cibles possibles de reprise.
        dm.setColor(ACCENT_DIM)
        for p in ov.scene_points:
            s = px(p)
            if s is not None:
                dm.circle2d(s, 2.5, True)

        # Références idéales en pointillés.
        dm.setLineStyle(omr.MUIDrawManager.kDashed)
        dm.setLineWidth(1.0)
        dm.setColor(GREY)
        for circ in (ov.reference_circle, ov.ghost_circle):
            if circ is not None and circ[1] > 1e-9:
                if lift is None:
                    dm.circle(w3(circ[0]), UP, circ[1], False)
                else:  # posé sur le scan : cercle relevé point par point
                    c, r = circ
                    strip([(c[0] + r * math.cos(2 * math.pi * k / 64), c[1] + r * math.sin(2 * math.pi * k / 64))
                           for k in range(64)], True, flat=True)
        dm.setColor(accent)
        dm.setLineWidth(2.1)
        for a, b in ov.ghost_lines:
            strip([a, b], False)
        for pts in getattr(ov, "ghost_strips", ()):
            if len(pts) >= 2:
                strip(pts, False)
        # Control polygon and handles lifted together (lift_many): a control
        # point off the scan takes its neighbour's depth instead of the ground's.
        lift_many = getattr(ov, "lift_many", None)
        lifted = {}
        if lift_many is not None:
            seq = []
            for a, b in ov.control_lines:
                seq += [a, b]
            seq += [p for p, _role in ov.handles]
            if seq:
                try:
                    for p, q in zip(seq, lift_many(seq)):
                        lifted.setdefault((p[0], p[1]), q)
                except Exception:
                    lifted = {}
        if prim_map is not None and ov.handles:
            # Handles of a flat circle / rectangle: on its plane, with its outline.
            try:
                hs = [p for p, _role in ov.handles]
                for p, q in zip(hs, prim_map(hs)):
                    lifted[(p[0], p[1])] = q
            except Exception:
                pass

        def w3c(p):
            q = lifted.get((p[0], p[1]))
            return om.MPoint(*q) if q is not None else w3(p)

        def pxc(p):
            q = w3c(p) * vpm
            if q.w <= 1e-9:
                return None
            return om.MPoint(vx + (q.x / q.w + 1.0) * 0.5 * vw,
                             vy + (q.y / q.w + 1.0) * 0.5 * vh)

        # Poignées de tangente des courbes. v0.41.6 (Romain, 7 déc 15 h 33: « remet
        # les guides en violet »): violet like the guide lines.
        dm.setColor(GUIDE)
        dm.setLineWidth(1.6)
        for a, b in ov.control_lines:
            dm.line(w3c(a), w3c(b))

        # Composant en cours.
        dm.setLineStyle(omr.MUIDrawManager.kSolid)
        if len(ov.raw_stroke) >= 2:  # crayon : le trait brut suit la main
            dm.setColor(accent)
            dm.setLineWidth(2.8)
            # Chaque point du trait est relevé une fois puis gardé : pas de
            # redécoupe ni de lissage à chaque image pendant que la main dessine.
            dm.lineStrip(om.MPointArray([w3(p) for p in ov.raw_stroke]), False)
        if len(ov.smooth_curve) >= 2:  # courbe idéale fine sous la ligne segmentée
            dm.setColor(accent_dim)
            dm.setLineWidth(1.4)
            strip(ov.smooth_curve, False)
        dm.setLineWidth(3.5)   # v0.29.0: lines 30 % thinner
        dm.setColor(accent)
        if len(ov.pending_line) >= 2:
            if guide:  # ligne guide : violette et en tirets, pour ne pas la confondre avec un bord
                dm.setLineStyle(omr.MUIDrawManager.kDashed)
            marks = strip(ov.pending_line, ov.pending_closed, flat=True)
            dm.setLineStyle(omr.MUIDrawManager.kSolid)
            if getattr(ov, "seg_marks", False) and marks:
                # v0.41.6 WZX: the segmentation points, only while Segments change
                dm.setPointSize(6.0)
                dm.points(om.MPointArray([om.MPoint(*q) for q in marks]), False)
            elif getattr(ov, "fillet_marks", None) and marks:
                # v0.41.16 WZX: the points of a rounded point's arc stay marked
                fm = [marks[i] for i in ov.fillet_marks if 0 <= i < len(marks)]
                if fm:
                    dm.setPointSize(6.0)
                    dm.points(om.MPointArray([om.MPoint(*q) for q in fm]), False)

        # Centre du cercle.
        if ov.center is not None:
            s = px(ov.center)
            if s is not None:
                dm.setColor(GREY)
                dm.setLineWidth(1.0)
                dm.line2d(om.MPoint(s.x - 6, s.y), om.MPoint(s.x + 6, s.y))
                dm.line2d(om.MPoint(s.x, s.y - 6), om.MPoint(s.x, s.y + 6))

        # Poignées : mobiles en anneau vert, fixes en sable plein, saisie en grand.
        dm.setLineWidth(1.5)
        for p, role in ov.handles:
            s = pxc(p)
            if s is None:
                continue
            if role == "fixed":
                dm.setColor(DARK)
                dm.circle2d(s, 7.0, True)
                dm.setColor(HANDLE)
                dm.circle2d(s, 5.5, True)
            elif role == "mobile":
                dm.setColor(DARK)
                dm.circle2d(s, 4.0, True)
                dm.setColor(accent)
                dm.circle2d(s, 4.0, False)
            elif role == "anchor":
                dm.setColor(accent)
                dm.rect2d(s, om.MVector(0, 1, 0), 4.0, 4.0, True)
            elif role in ("bevel_cut", "bevel_edge"):
                # v0.32.0 (PC test of 0.31.0: all handles looked the same small
                # turquoise squares): cuts of the turns = sand discs, flat lines =
                # blue diamonds, both on a dark ring, bigger than the corners.
                dm.setColor(DARK)
                dm.circle2d(s, 7.5, True)
                if role == "bevel_cut":
                    dm.setColor(SAND)
                    dm.circle2d(s, 5.5, True)
                else:
                    dm.setColor(EDGE_BLUE)
                    dm.rect2d(s, om.MVector(1, 1, 0), 4.5, 4.5, True)
            elif role == "grip":  # point saisi sur la courbe
                dm.setColor(DARK)
                dm.circle2d(s, 7.0, True)
                dm.setColor(WHITE)
                dm.circle2d(s, 5.0, True)
            elif role == "insert":
                # v0.41.7: Shift over the line, the point a click adds (a + on it)
                dm.setColor(DARK)
                dm.circle2d(s, 6.5, True)
                dm.setColor(WHITE)
                dm.circle2d(s, 5.0, False)
                dm.line2d(om.MPoint(s.x - 4, s.y), om.MPoint(s.x + 4, s.y))
                dm.line2d(om.MPoint(s.x, s.y - 4), om.MPoint(s.x, s.y + 4))
            elif role == "tangent":
                dm.setColor(DARK)
                dm.circle2d(s, 6.5, True)
                dm.setColor(GUIDE)
                dm.circle2d(s, 5.0, True)
            elif role in ("move", "move_hot"):
                # Centre handle that moves the whole shape: a cross with a ring.
                big = role == "move_hot"
                r, arm = (6.0, 13.0) if big else (4.5, 10.0)
                dm.setColor(DARK)
                dm.circle2d(s, r, True)
                dm.setColor(SAND if big else accent)
                dm.circle2d(s, r, False)
                dm.line2d(om.MPoint(s.x - arm, s.y), om.MPoint(s.x - r, s.y))
                dm.line2d(om.MPoint(s.x + r, s.y), om.MPoint(s.x + arm, s.y))
                dm.line2d(om.MPoint(s.x, s.y - arm), om.MPoint(s.x, s.y - r))
                dm.line2d(om.MPoint(s.x, s.y + r), om.MPoint(s.x, s.y + arm))
            elif role == "hot":
                dm.setColor(DARK)
                dm.circle2d(s, 9.0, True)
                dm.setColor(WHITE)
                dm.circle2d(s, 7.0, True)
            elif role in ("point_sq", "hot_sq"):
                # v0.41.13 (Romain, 7 déc 17 h 13): a linear Pen point is a square
                hot_sq = role == "hot_sq"
                dm.setColor(DARK)
                dm.rect2d(s, om.MVector(0, 1, 0), 8.0 if hot_sq else 6.5, 8.0 if hot_sq else 6.5, True)
                dm.setColor(WHITE if hot_sq else accent)
                dm.rect2d(s, om.MVector(0, 1, 0), 6.0 if hot_sq else 5.0, 6.0 if hot_sq else 5.0, True)
            else:
                dm.setColor(DARK)
                dm.circle2d(s, 7.0, True)
                dm.setColor(accent)
                dm.circle2d(s, 5.5, True)

        # v0.40.2 (Romain, 7 déc 9 h 17): move manipulator of the selected Curve
        # point, two arrows along the drawing plane, coloured like Maya's axes
        gz = getattr(ov, "gizmo", None)
        if gz:
            def px3(q):
                r = q * vpm
                if r.w <= 1e-9:
                    return None
                return om.MPoint(vx + (r.x / r.w + 1.0) * 0.5 * vw, vy + (r.y / r.w + 1.0) * 0.5 * vh)
            _draw_gizmo(dm, gz, pxc, w3c, px3)

        # Classic handles: always on top, a fixed size in pixels (SplitIt V2):
        # a dark ring under a green disc, white and bigger when hot, a square for
        # a sharp corner, a ring around the first point of an open curve.
        if classic:
            for h in classic.get("handles") or ():
                q = om.MPoint(*h["p"]) * vpm
                if q.w <= 1e-9:
                    continue
                sx = vx + (q.x / q.w + 1.0) * 0.5 * vw
                sy = vy + (q.y / q.w + 1.0) * 0.5 * vh
                if not (vx <= sx <= vx + vw and vy <= sy <= vy + vh):
                    continue
                c2 = om.MPoint(sx, sy)
                hot = h.get("hot")
                # v0.20.1: bigger (seen at 4K in Maya, 4.5 px was hardly wider
                # than the 4 px curve).
                r_in, r_out = (9.0, 11.0) if hot else (7.0, 9.0)
                fill = WHITE if hot else (SAND if h.get("sand") else accent)
                if h.get("sharp"):
                    dm.setColor(DARK)
                    dm.rect2d(c2, om.MVector(0, 1, 0), r_out, r_out, True)
                    dm.setColor(fill)
                    dm.rect2d(c2, om.MVector(0, 1, 0), r_in, r_in, True)
                else:
                    dm.setColor(DARK)
                    dm.circle2d(c2, r_out, True)
                    dm.setColor(fill)
                    dm.circle2d(c2, r_in, True)
                if h.get("first"):
                    dm.setLineWidth(2.0)
                    dm.setColor(CLASSIC_FIRST)
                    dm.circle2d(c2, r_out + 3.5, False)

        # Étiquettes du nombre de segments (pavé sombre, chiffre clair).
        dm.setFontSize(omr.MUIDrawManager.kDefaultFontSize)
        for p, text in ov.badges:
            s = px(p)
            if s is None:
                continue
            half_w = 5.0 + 3.5 * len(text)
            _label(dm, om.MPoint(s.x, s.y - 6), text, WHITE, DARK, int(2 * half_w), 18)

        # Curseur : croix fine sur la grille, anneau sable sur un point existant.
        c = ov.cursor
        cs = px(c.pos) if c is not None else None
        if cs is not None:
            if c.kind in ("point", "pending"):
                dm.setColor(SAND)
                dm.setLineWidth(2.0)
                dm.circle2d(cs, 9.0, False)
            else:
                dm.setColor(WHITE)
                dm.setLineWidth(1.0)
                r = 5.0 if c.kind == "grid" else 3.0
                dm.line2d(om.MPoint(cs.x - r, cs.y), om.MPoint(cs.x + r, cs.y))
                dm.line2d(om.MPoint(cs.x, cs.y - r), om.MPoint(cs.x, cs.y + r))
            if ov.cursor_label:
                dm.setFontSize(16 if ov.segment_gesture else omr.MUIDrawManager.kDefaultFontSize)
                dm.setColor(SAND if ov.segment_gesture else WHITE)
                dm.text2d(om.MPoint(cs.x + 16, cs.y + 10), _t(ov.cursor_label))

        # Bandeau d'aide en haut à gauche de chaque vue.
        dm.setFontSize(omr.MUIDrawManager.kDefaultFontSize)
        top = vy + vh - 28
        dm.setColor(accent)
        dm.text2d(om.MPoint(vx + 14, top), _t("PLASMA  -  " + ov.tool_label))
        dm.setColor(WHITE)
        dm.text2d(om.MPoint(vx + 14, top - 18), _t(ov.hint))
        if ov.message:
            dm.setColor(WARN)
            dm.text2d(om.MPoint(vx + 14, top - 36), _t(ov.message))
        dm.setColor(GREY)
        dm.text2d(om.MPoint(vx + 14, vy + 14), _t(ov.keys))

        # Mode de dessin, en grand en haut au centre : libre (suit le scan) ou plan net.
        mode = getattr(ov, "mode", "")
        if mode:
            plane_on = mode.startswith("FLAT PLANE") or mode.startswith("PLAN")
            dm.setFontSize(18)
            c = om.MPoint(vx + vw * 0.5, top - 2)
            half_w = 12.0 + 5.6 * len(mode)
            _label(dm, c, mode, DARK if plane_on else MODE_FREE,
                   MODE_PLANE if plane_on else MODE_FREE_BACK, int(2 * half_w), 26)
            dm.setFontSize(omr.MUIDrawManager.kDefaultFontSize)

        if xray:
            dm.endDrawInXray()
        dm.endDrawable()


class QuadFillCmd(om.MPxCommand):
    """plasmaQuadFill '<json>' : crée un maillage de quads sur Y = 0.

    json = {"name": str, "vertices": [[x, z] ou [x, y, z], ...], "faces": [[i, j, k, l], ...]}
    Deux coordonnées : sommet sur Y = 0. Trois : sommet relevé sur un mesh source.
    Annulable : Ctrl+Z supprime le maillage, Ctrl+Y le remet (le MÊME nœud).

    v0.22.0 : Ctrl+Y recréait un nouveau nœud ; les commandes faites après
    celle-ci dans le même pas d'annulation (rename, parent, setAttr du style...)
    visaient encore l'ancien, supprimé : Maya plantait (access violation dans
    redo, essai du 6 déc 2026). Maintenant Ctrl+Z supprime par un MDagModifier
    gardé, et Ctrl+Y annule cette suppression : le même nœud revient.
    """
    NAME = "plasmaQuadFill"

    def __init__(self):
        om.MPxCommand.__init__(self)
        self._data = None
        self._handle = None
        self._path = None
        self._deleted = None

    @staticmethod
    def creator():
        return QuadFillCmd()

    @staticmethod
    def new_syntax():
        syntax = om.MSyntax()
        syntax.addArg(om.MSyntax.kString)
        return syntax

    def isUndoable(self):
        return True

    def doIt(self, args):
        db = om.MArgDatabase(self.syntax(), args)
        self._data = json.loads(db.commandArgumentString(0))
        self._create()

    def redoIt(self):
        if self._deleted is not None:
            # Ctrl+Y: the deletion of Ctrl+Z is undone, the same node comes back.
            self._deleted.undoIt()
            self._deleted = None
            self.clearResult()
            if self._handle is not None and self._handle.isValid():
                self.setResult(om.MFnDagNode(self._handle.object()).fullPathName())
            elif self._path:
                self.setResult(self._path)
            return
        self._create()

    def _create(self):
        d = self._data
        points = om.MPointArray([om.MPoint(v[0], v[1], v[2]) if len(v) == 3 else om.MPoint(v[0], 0.0, v[1])
                                 for v in d["vertices"]])
        counts = [len(f) for f in d["faces"]]
        connects = [i for f in d["faces"] for i in f]
        xform = om.MFnMesh().create(points, counts, connects)
        fn = om.MFnDagNode(xform)
        fn.setName(d.get("name", "plasma_quads_01"))
        path = fn.fullPathName()
        mod = om.MDGModifier()
        mod.commandToExecute('sets -e -forceElement initialShadingGroup "%s"' % path)
        mod.doIt()
        planes = d.get("planes")
        if planes:
            # Données du dessin pour le redressement : sommets issus d'une même face.
            tattr = om.MFnTypedAttribute()
            attr = tattr.create("plasmaPlanes", "plpl", om.MFnData.kString)
            dep = om.MFnDependencyNode(xform)
            dep.addAttribute(attr)
            dep.findPlug("plasmaPlanes", False).setString(json.dumps(planes))
        for attr_name, text in (d.get("attrs") or {}).items():
            # Attributs texte libres (ex. plasmaSource : les dessins du remplissage).
            tattr = om.MFnTypedAttribute()
            attr = tattr.create(attr_name, attr_name[:3] + str(len(attr_name)), om.MFnData.kString)
            dep = om.MFnDependencyNode(xform)
            dep.addAttribute(attr)
            dep.findPlug(attr_name, False).setString(text)
        self._handle = om.MObjectHandle(xform)
        self._path = path
        self.clearResult()
        self.setResult(path)

    def undoIt(self):
        if self._handle is not None and self._handle.isValid():
            mod = om.MDagModifier()
            mod.deleteNode(self._handle.object())
            mod.doIt()
            self._deleted = mod      # kept: Ctrl+Y undoes this deletion


class SetPointsCmd(om.MPxCommand):
    """plasmaSetPoints '<json>' : nouvelles positions des sommets d'un maillage
    (redressement). json = {"mesh": nom, "points": [[x, y, z], ...]} en espace
    monde. Annulable : Ctrl+Z remet les anciennes positions."""
    NAME = "plasmaSetPoints"

    def __init__(self):
        om.MPxCommand.__init__(self)
        self._path = None
        self._old = None
        self._new = None

    @staticmethod
    def creator():
        return SetPointsCmd()

    @staticmethod
    def new_syntax():
        syntax = om.MSyntax()
        syntax.addArg(om.MSyntax.kString)
        return syntax

    def isUndoable(self):
        return True

    def doIt(self, args):
        db = om.MArgDatabase(self.syntax(), args)
        d = json.loads(db.commandArgumentString(0))
        sel = om.MSelectionList()
        sel.add(d["mesh"])
        path = sel.getDagPath(0)
        path.extendToShape()
        self._path = path
        fn = om.MFnMesh(path)
        self._old = fn.getPoints(om.MSpace.kWorld)
        if len(d["points"]) != len(self._old):
            raise RuntimeError("plasmaSetPoints : %d points pour %d sommets" % (len(d["points"]), len(self._old)))
        self._new = om.MPointArray([om.MPoint(*p) for p in d["points"]])
        self.redoIt()

    def redoIt(self):
        om.MFnMesh(self._path).setPoints(self._new, om.MSpace.kWorld)

    def undoIt(self):
        om.MFnMesh(self._path).setPoints(self._old, om.MSpace.kWorld)


def initializePlugin(obj):
    plugin = om.MFnPlugin(obj, "PLASMA", "0.41.18", "Any")
    plugin.registerCommand(QuadFillCmd.NAME, QuadFillCmd.creator, QuadFillCmd.new_syntax)
    plugin.registerCommand(SetPointsCmd.NAME, SetPointsCmd.creator, SetPointsCmd.new_syntax)
    plugin.registerNode(NODE_NAME, NODE_ID, PreviewNode.creator, PreviewNode.initialize,
                        om.MPxNode.kLocatorNode, DB_CLASS)
    omr.MDrawRegistry.registerDrawOverrideCreator(DB_CLASS, REGISTRANT, PreviewOverride.creator)


def uninitializePlugin(obj):
    plugin = om.MFnPlugin(obj)
    plugin.deregisterCommand(QuadFillCmd.NAME)
    plugin.deregisterCommand(SetPointsCmd.NAME)
    omr.MDrawRegistry.deregisterDrawOverrideCreator(DB_CLASS, REGISTRANT)
    plugin.deregisterNode(NODE_ID)
