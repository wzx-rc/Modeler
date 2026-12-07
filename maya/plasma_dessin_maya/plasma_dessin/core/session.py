"""Machine d'états du dessin au sol. Aucune dépendance à Maya.

La session reçoit des événements déjà traduits (pointeur écran + point du
sol, touches abstraites) et tient l'état du composant en cours. La couche
Maya ne fait que traduire les événements, dessiner l'`Overlay` renvoyé et
créer les courbes validées via un adaptateur de scène.

Gestes de pose (Segment, Tracé, Cercle) :
  * presser pose un point à l'endroit visé (avec accroche) ;
  * glisser avant de relâcher déplace ce point (ou, au premier point,
    crée directement le second : cliquer-glisser) ;
  * relâcher le fixe.
Main levée : presser-glisser dessine au crayon ; au relâchement le trait est
vectorisé en courbe propre avec le moins de points de contrôle possible.

Mode édition des courbes, commun à Segment et Main levée (avant W) :
  * la courbe suit un polygone de contrôle en pointillés (spline quadratique,
    lisse par construction) ;
  * saisir la courbe n'importe où la cintre : le point saisi suit le curseur ;
  * saisir un point de contrôle le déplace ;
  * saisir une extrémité la déplace (avec accroche aux points existants) ;
  * Maj + glisser avec le bouton du milieu, horizontalement, règle le nombre
    de segments (comme les curseurs virtuels de Maya) ; les points
    se répartissent à intervalles égaux le long de la courbe.
"""
import copy
import json
import math
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from . import spline as sp
from . import geometry as geo
from . import fit as fitmod
from . import classic as cl
from . import bevel_path as bpm
from . import tube_path as tpm
from . import hauteurs

SEGMENT = "segment"
FREEHAND = "freehand"
TRACE = "trace"
CIRCLE = "circle"
RECT = "rect"
ARC = "arc"       # arc de cercle : départ, arrivée, point de passage
BEVEL = "bevel"   # angle arrondi : départ, coin, arrivée + rayon
CURVE = "curve"   # v0.28.0 Draw Curve: points joined by curves (pen tool), Shift = straight
KINDS = (SEGMENT, FREEHAND, TRACE, RECT, CIRCLE, ARC, BEVEL, CURVE)
PATH = "path"   # chemin : courbes jointes bout à bout (pas un outil de dessin)
FILLET = "fillet"  # outil « Bevel point » : arrondit un coin d'un dessin déjà validé
CLASSIC = "classic"  # v0.20: points placed like SplitIt V2 (core.classic)
BEVEL_PATH = "bevel_path"  # v0.26.0: a rounding of the scan read by a click or a drag (core.bevel_path)
TUBE_PATH = "tube_path"    # v0.32.0: a tube of the scan read by a click (core.tube_path)
LABELS = {SEGMENT: "Segment", FREEHAND: "Freehand", TRACE: "Polyline", RECT: "Rectangle",
          CIRCLE: "Circle", ARC: "Arc", BEVEL: "Bevel", PATH: "Path", FILLET: "Bevel point",
          CLASSIC: "Classic", BEVEL_PATH: "Bevel Path", CURVE: "Draw Curve",
          TUBE_PATH: "Tube Path"}


def rect_corners(a, b):
    """Rectangle aligné sur X et Z, défini par deux coins opposés."""
    return [a, (b[0], a[1]), b, (a[0], b[1])]
CURVES = (SEGMENT, FREEHAND)

VALIDATE = "validate"
AXIS_NAMES = ("U", "V", "height / offset")   # v0.40.3: the manipulator's arrows
CANCEL = "cancel"
BACK = "back"
GUIDE = "guide"   # bascule ligne de bord / ligne guide
ENTER = "enter"   # Enter: validates, like W (Classic: closes the loop first)
DELETE = "delete"  # Delete (Classic only: removes the selected point)
UNDO = "undo"     # Ctrl+Z while a Classic contour has steps to undo
REDO = "redo"     # Ctrl+Shift+Z / Ctrl+Y
BEVEL_PATH_KEYS = "Click: the whole rounding   Drag: a stretch of it   Esc: drop the drag   Ctrl+Z: undo"
def _screen_gap(sc, at):
    """Distance in pixels from `at` to the polyline sc (None points skipped)."""
    best = float("inf")
    prev = None
    for q in sc:
        if q is None:
            prev = None
            continue
        if prev is None:
            best = min(best, geo.dist(q, at))
        else:
            dx, dy = q[0] - prev[0], q[1] - prev[1]
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((at[0] - prev[0]) * dx + (at[1] - prev[1]) * dy) / L2))
            best = min(best, math.hypot(prev[0] + dx * t - at[0], prev[1] + dy * t - at[1]))
        prev = q
    return best


class _NoChunk:
    def __enter__(self):
        return None

    def __exit__(self, *_):
        return False


ASSIST_TRIES = 25     # v0.36.1: a one-click proposal: its pixel, then up to 24 around it
ASSIST_KEYS = "Assist: W keeps the proposals (purple)   Esc drops them"
TUBE_PATH_KEYS = "Click: the whole tube   Drag along it: a stretch   Esc: drop the drag   Ctrl+Z: undo"
TUBE_EDIT_KEYS = ("Drag a white ring: start / end   Shift + drag a ring: new extension (centre) / its radius "
                  "(circle)   Ctrl + drag: segmentation   Sand handle: radius   W save   Esc leave it   "
                  "Ctrl+Z: undo a move")
CLASSIC_KEYS = ("W validate   Enter close the loop   Esc clear (Ctrl+Z brings it back)   "
                "Delete / Backspace: remove the point   Ctrl+Z: undo a point   G: guide line")

KEYS_HELP = ("W validate   Esc cancel   Backspace: previous step   G: guide line   "
             "Shift + middle drag: segments   Ctrl: no snapping")

Vec2 = Tuple[float, float]


@dataclass
class Settings:
    grid_snap: bool = True
    grid_step: float = 1.0
    point_snap: bool = True
    snap_px: float = 12.0
    drag_px: float = 4.0
    offset_arrow: bool = True              # v0.41.6: the sky-blue offset arrow on the scan (WZX: hidden)
    seg_dots_on_change: bool = False       # v0.41.6 WZX: segmentation points shown only while Segments change
    pen_handle_px: float = 18.0            # v0.41.5 Pen: a shorter drag at the press = a corner (Linear)
    px_per_segment: float = 12.0
    circle_segments: int = 16
    circle_min: int = 3
    circle_max: int = 64
    curve_min: int = 1
    curve_max: int = 64
    freehand_px_per_segment: float = 40.0  # densité initiale d'un trait main levée
    freehand_tolerance_px: float = 5.0     # écart maximal toléré par la vectorisation
    stroke_step_px: float = 2.0
    freehand_auto: bool = False            # v0.27: Auto Path (vectorize the stroke); off = kept as drawn
    curve_auto: bool = False               # v0.37.0: Draw Curve, Auto Path: a dragged stroke becomes its points
    auto_edit: bool = True                 # v0.37.0: a drawing just made stays in edit (its handles)
    edit_after_draw: bool = False          # v0.40.3 WZX Retopo: a drawing done -> edit mode, no tool armed
    own_plane: bool = False                # v0.41.0 WZX Retopo: a Pen on the scan kept in its own plane
    pick_px: float = 8.0                   # v0.37.0: a click this near a saved drawing's line edits it
    freehand_step_px: float = 16.0         # Freehand without Auto Path: a point every ... pixels
    arc_segments: int = 8
    rect_segments: int = 4                 # v0.40.0: rounded corners of a new Rectangle
    fillet_segments: int = 6               # outil Bevel point
    scan_fit: bool = True                  # Circle / Arc / Bevel: one click fits the scan
    fit_angle: float = 18.0                # plasma_retopo "region angle" (deg)
    fit_tolerance: float = 0.0             # fit tolerance in scene units, 0 = Auto
    fit_phase: float = 0.0                 # turns the fitted circle / arc (deg)
    circle_from: str = "center"            # Circle by hand: "center" (center, radius), "edge" (across) or
    #                                        "corner" (v0.38.0: from the start point, like the rectangle)
    min_length: float = 1e-4
    classic_mode: str = "smooth"           # Classic tool: "smooth" (Curve) or "linear"
    # v0.39.0 (Romain, 7 déc 5 h 31, maquettes « Lazy / Rounded Polyline / Pen /
    # Tangent Arc »): how Draw Curve builds its curve
    curve_mode: str = "points"             # points / pen / rounded / arcs / lazy
    round_radius: float = 0.0              # Rounded Polyline: last radius set (0 = from the first corner)
    lazy_rope_px: float = 20.0             # Lazy Stroke: the pen follows the mouse on a rope this long
    lazy_tolerance: float = 2.5            # Lazy Stroke: x freehand_tolerance_px for the fit (fewer points)


@dataclass
class Pointer:
    """Un événement souris traduit.

    screen : position en pixels logiques (origine en haut à gauche).
    world  : point (x, z) du sol sous le curseur, ou None hors du sol.
    project: fonction (x, z) -> (sx, sy) en pixels, ou None si hors vue.
    """
    screen: Vec2
    world: Optional[Vec2]
    project: Callable[[Vec2], Optional[Vec2]]
    shift: bool = False
    ctrl: bool = False
    middle: bool = False  # bouton du milieu (Maj + milieu = segments)
    ray: Optional[tuple] = None   # (origin, direction) of the mouse ray in 3D, when known
    project3: Optional[Callable] = None   # (x, y, z) -> (sx, sy) in pixels, or None (Classic)


@dataclass
class SnapPoint:
    comp_id: str
    index: int
    pos: Vec2


@dataclass
class Target:
    """Point visé après accroche. kind : free, grid, point, pending."""
    pos: Vec2
    kind: str
    ref: object = None


def _turn(a, p, b):
    """Turn angle (radians) of a path a -> p -> b, None when a point is doubled."""
    d1 = (p[0] - a[0], p[1] - a[1])
    d2 = (b[0] - p[0], b[1] - p[1])
    l1, l2 = math.hypot(*d1), math.hypot(*d2)
    if l1 < 1e-9 or l2 < 1e-9:
        return None
    c = max(-1.0, min(1.0, (d1[0] * d2[0] + d1[1] * d2[1]) / (l1 * l2)))
    phi = math.acos(c)
    return phi if phi > 1e-3 else None


def _mid(a, b):
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


def tangent_arc(a, d, b, segments):
    """v0.39.0 Tangent Arcs: the circle arc leaving a along the unit direction
    d and ending at b. Returns (points after a, direction at b). Segments per
    quarter turn (regular edges in every bend); b on the line of d: straight."""
    ab = (b[0] - a[0], b[1] - a[1])
    L2 = ab[0] * ab[0] + ab[1] * ab[1]
    nrm = (-d[1], d[0])
    h = ab[0] * nrm[0] + ab[1] * nrm[1]
    if L2 < 1e-18 or abs(h) < 1e-6 * math.sqrt(L2):
        L = math.sqrt(L2) or 1.0
        return [b], (ab[0] / L, ab[1] / L)
    r = L2 / (2.0 * h)                       # signed: > 0 turns left
    c = (a[0] + nrm[0] * r, a[1] + nrm[1] * r)
    a0 = math.atan2(a[1] - c[1], a[0] - c[0])
    a1 = math.atan2(b[1] - c[1], b[0] - c[0])
    if r > 0:
        sweep = (a1 - a0) % (2.0 * math.pi)
    else:
        sweep = -((a0 - a1) % (2.0 * math.pi))
    n = max(1, int(math.ceil(max(1, int(segments)) * abs(sweep) / (0.5 * math.pi) - 1e-9)))
    R = abs(r)
    pts = [(c[0] + R * math.cos(a0 + sweep * j / n), c[1] + R * math.sin(a0 + sweep * j / n))
           for j in range(1, n)] + [b]
    s = 1.0 if r > 0 else -1.0
    return pts, (-math.sin(a1) * s, math.cos(a1) * s)


class _Sample(tuple):
    """(u, v) with the place on the scan where it lies (p3, n), like a stroke sample."""

    def __new__(cls, uv, p3, n):
        self = tuple.__new__(cls, (float(uv[0]), float(uv[1])))
        self.p3, self.n = p3, n
        return self


def _copy(ctrl):
    return list(ctrl) if ctrl is not None else None


def _even(fine, seg):
    """seg + 1 points along the polyline `fine`, at equal lengths (v0.40.8)."""
    acc = [0.0]
    for p, q in zip(fine, fine[1:]):
        acc.append(acc[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
    total = acc[-1]
    if total <= 1e-12:
        return [fine[0]] * seg + [fine[-1]]
    out, j = [fine[0]], 0
    for k in range(1, seg):
        target = total * k / float(seg)
        while j < len(acc) - 2 and acc[j + 1] < target:
            j += 1
        span = acc[j + 1] - acc[j]
        t = 0.0 if span <= 1e-15 else (target - acc[j]) / span
        a, b = fine[j], fine[j + 1]
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    out.append(fine[-1])
    return out


@dataclass
class Pending:
    kind: str
    points: List[Vec2]
    segments: int = 16
    closed: bool = False
    refs: dict = field(default_factory=dict)  # index ou "start"/"end" -> (comp_id, point)
    ctrl: Optional[list] = None    # courbes : polygone de contrôle [départ, Q1..Qn, arrivée]
    bent: bool = False             # segment cintré (sinon il reste droit)
    bevel: float = 0.0             # rectangle, bevel : rayon du bevel des coins (0 = coins vifs)
    fillets: dict = field(default_factory=dict)  # tracé : indice du coin -> rayon (Bevel point)
    fillet_segments: int = 6
    fillet_segs: dict = field(default_factory=dict)  # v0.40.1 Pen: rounded point -> its own segments
    edge: Optional[Vec2] = None    # circle drawn across (from its edge): the first point, while placing
    edge_ref: object = None        # snap of that first point (it ends on the rim, index 1)
    corner: bool = False           # v0.38.0: edge is a corner of the circle's square (like a rectangle)
    tangents: dict = field(default_factory=dict)   # Draw Curve: point -> handle offset (else automatic)
    straight: set = field(default_factory=set)     # Draw Curve: i = the span ending at point i is straight
    bevel_edit: Optional[dict] = None   # v0.31.0: Bevel Path being edited (sections, handles in view)
    mode: str = "points"           # v0.39.0 Draw Curve: points / pen / rounded / arcs / lazy
    tin: dict = field(default_factory=dict)   # v0.39.0 Pen: point -> its own incoming handle (broken)
    heights: dict = field(default_factory=dict)   # v0.40.3: point -> height above the plane (no scan)

    # ------------------------------------------------------------ état
    def needs_more(self):
        if self.kind in (TRACE, CURVE):
            return not self.closed
        if self.kind == FREEHAND:
            return self.ctrl is None
        if self.kind in (ARC, BEVEL):
            return len(self.points) < 3
        return len(self.points) < 2

    def editable_curve(self):
        return self.kind in CURVES and self.ctrl is not None

    def corner_points(self):
        """Corners that Bevel point can round: a rectangle's four corners, else the points."""
        if self.kind == RECT and len(self.points) == 2:
            return rect_corners(self.points[0], self.points[1])
        return self.points

    def segmentable(self):
        if self.kind == RECT:
            return len(self.points) == 2 and (self.bevel > 0 or bool(self.fillets))
        if self.kind == BEVEL:
            return len(self.points) == 3 and self.bevel > 0
        if self.kind == ARC:
            return len(self.points) == 3
        if self.kind == CURVE:
            return len(self.points) >= 2 and len(self.straight) < len(self.points) - (0 if self.closed else 1)
        return (self.kind == CIRCLE and len(self.points) == 2) or self.editable_curve()

    # ------------------------------------------------------------ bevel du rectangle
    def _corner_frame(self):
        """Bevel (angle arrondi) : (coin, bissectrice, angle, rayon maximal)."""
        a, c, b = self.points
        theta = geo.corner_angle(a, c, b)
        if theta is None or theta < 1e-3 or abs(theta - math.pi) < 1e-3:
            return c, (0.0, 0.0), None, 0.0
        l1, l2 = geo.dist(a, c), geo.dist(b, c)
        u = ((a[0] - c[0]) / l1 + (b[0] - c[0]) / l2, (a[1] - c[1]) / l1 + (b[1] - c[1]) / l2)
        lu = math.hypot(*u)
        u = (u[0] / lu, u[1] / lu)
        return c, u, theta, min(l1, l2) * 0.98 * math.tan(theta / 2.0)

    def _rect_frame(self):
        a, b = self.points
        c = (b[0], a[1])                     # coin qui porte la poignée
        cx, cz = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
        sx = 1.0 if cx >= c[0] else -1.0
        sz = 1.0 if cz >= c[1] else -1.0
        u = (sx / math.sqrt(2.0), sz / math.sqrt(2.0))   # diagonale vers l'intérieur
        half = min(abs(b[0] - a[0]), abs(b[1] - a[1])) / 2.0
        return c, u, half

    def bevel_radius(self):
        if self.kind == CURVE:
            # v0.39.0 Rounded Polyline: one radius for its corners; v0.39.1 (PC
            # test: 1.45 cm pulled for a corner taking 1.32): no more than the
            # widest corner takes
            return max(0.0, min(self.bevel, self.round_max()))
        if self.kind == BEVEL:
            if len(self.points) < 3:
                return 0.0
            return max(0.0, min(self.bevel, self._corner_frame()[3]))
        if len(self.points) < 2:
            return 0.0
        return min(self.bevel, self._rect_frame()[2])

    def bevel_grip(self):
        """Poignée au milieu de l'arc du coin : la tirer vers l'intérieur arrondit."""
        if self.kind == CURVE:
            return None     # v0.39.2: one radius handle per corner (grab_points)
        if self.kind == BEVEL:
            c, u, theta, _ = self._corner_frame()
            if theta is None:
                return c
            k = self.bevel_radius() * (1.0 / math.sin(theta / 2.0) - 1.0)
            return (c[0] + u[0] * k, c[1] + u[1] * k)
        c, u, _ = self._rect_frame()
        k = (math.sqrt(2.0) - 1.0) * self.bevel_radius()
        return (c[0] + u[0] * k, c[1] + u[1] * k)

    def default_bevel(self):
        """Bevel : rayon de départ, pour que la poignée soit visible hors du coin."""
        if self.kind == BEVEL and len(self.points) == 3 and self.bevel <= 0:
            self.bevel = self._corner_frame()[3] * 0.35

    def round_max(self):
        """Radius every corner of the Rounded Polyline takes (half their sides):
        v0.39.2 (PC test of 0.39.1: 4.89 read for a corner taking 1.32), the
        smallest, so the one radius is the radius of each corner."""
        n = len(self.points)
        best = None
        for k in range(n) if self.closed else range(1, n - 1):
            a, c, b = self.points[k - 1], self.points[k], self.points[(k + 1) % n]
            theta = geo.corner_angle(a, c, b)
            if theta is None or theta < 1e-3 or abs(theta - math.pi) < 1e-3:
                continue
            r = 0.5 * min(geo.dist(a, c), geo.dist(b, c)) * math.tan(theta / 2.0)
            best = r if best is None else min(best, r)
        return best if best is not None else float("inf")

    def is_round_corner(self, k):
        n = len(self.points)
        return n >= 3 and (self.closed or 0 < k < n - 1)

    def corner_radius(self, k):
        """v0.39.2 (Romain, 7 déc 6 h 03: « Chaque point a sa propre valeur de
        radius »): the radius of corner k (its own, else the curve's), no more
        than the corner takes (half its sides)."""
        fr = self._round_frame(k)
        if fr is None:
            return 0.0
        return max(0.0, min(self.fillets.get(k, self.bevel), fr[3]))

    def round_grip(self, k):
        """v0.39.3 (PC test of 0.39.2: on a nearly flat corner the two handles
        were 3 px apart): the radius handle, the corner pushed out along its
        bisector, at least a fifth of its shorter side from the curve."""
        fr = self._round_frame(k)
        mid = self.round_mid(k)
        if fr is None or mid is None:
            return self.points[k]
        c, u, theta, _ = fr
        n = len(self.points)
        side = min(geo.dist(self.points[k - 1], c), geo.dist(self.points[(k + 1) % n], c))
        d = max(geo.dist(mid, c), 0.2 * side)
        return (mid[0] - u[0] * d, mid[1] - u[1] * d)

    def round_mid(self, k):
        """Middle of the arc of corner k (on the curve), or None."""
        fr = self._round_frame(k)
        if fr is None:
            return None
        c, u, theta, _ = fr
        d = self.corner_radius(k) * (1.0 / math.sin(theta / 2.0) - 1.0)
        return (c[0] + u[0] * d, c[1] + u[1] * d)

    def _round_frame(self, k=None):
        """Rounded Polyline: (corner, bisector, angle, max radius) of corner k
        (default: the 2nd point; the 1st of a closed one)."""
        n = len(self.points)
        if n < 3:
            return None
        if k is None:
            k = 0 if self.closed else 1
        if not self.is_round_corner(k):
            return None
        a, c, b = self.points[k - 1], self.points[k], self.points[(k + 1) % n]
        theta = geo.corner_angle(a, c, b)
        if theta is None or theta < 1e-3 or abs(theta - math.pi) < 1e-3:
            return None
        l1, l2 = geo.dist(a, c), geo.dist(b, c)
        u = ((a[0] - c[0]) / l1 + (b[0] - c[0]) / l2, (a[1] - c[1]) / l1 + (b[1] - c[1]) / l2)
        lu = math.hypot(*u)
        if lu < 1e-12:
            return None
        u = (u[0] / lu, u[1] / lu)
        return c, u, theta, 0.5 * min(l1, l2) * math.tan(theta / 2.0)

    def set_bevel_from(self, pos):
        if self.kind == CURVE:
            fr = self._round_frame()
            if fr is not None:
                c, u, theta, _ = fr
                t = (pos[0] - c[0]) * u[0] + (pos[1] - c[1]) * u[1]
                self.bevel = max(0.0, t / (1.0 / math.sin(theta / 2.0) - 1.0))
                self.bevel = self.bevel_radius()
            return
        if self.kind == BEVEL:
            c, u, theta, rmax = self._corner_frame()
            if theta is None:
                return
            t = (pos[0] - c[0]) * u[0] + (pos[1] - c[1]) * u[1]
            self.bevel = max(0.0, min(rmax, t / (1.0 / math.sin(theta / 2.0) - 1.0)))
            return
        c, u, half = self._rect_frame()
        t = (pos[0] - c[0]) * u[0] + (pos[1] - c[1]) * u[1]
        self.bevel = max(0.0, min(half, t / (math.sqrt(2.0) - 1.0)))

    def radius(self):
        return geo.dist(self.points[0], self.points[1])

    def phase(self):
        return geo.phase_of(self.points[0], self.points[1])

    def sync(self):
        """Après une pose : un segment de deux points devient une courbe droite."""
        if self.heights:
            self.heights = {k: v for k, v in self.heights.items() if k < len(self.points)}
        if self.kind == CURVE:
            n = len(self.points)
            self.tangents = {k: v for k, v in self.tangents.items() if k < n}
            self.tin = {k: v for k, v in self.tin.items() if k < n}
            self.fillets = {k: v for k, v in self.fillets.items() if k < n}
            self.fillet_segs = {k: v for k, v in self.fillet_segs.items() if k < n}
            self.straight = {k for k in self.straight if k < n}
            return
        if self.kind != SEGMENT:
            return
        if len(self.points) < 2:
            self.ctrl, self.bent = None, False
        elif self.ctrl is None or not self.bent:
            self.ctrl = sp.straight(self.points[0], self.points[1])
        else:
            self.ctrl = [self.points[0]] + self.ctrl[1:-1] + [self.points[1]]

    def _points_from_ctrl(self):
        self.points = [self.ctrl[0], self.ctrl[-1]]

    # ------------------------------------------------------------ Draw Curve (v0.28.0)
    def span_count(self):
        n = len(self.points)
        return 0 if n < 2 else (n if self.closed else n - 1)

    def span_straight(self, k):
        """Span k goes from point k to point k+1 (the last one of a closed curve back to 0)."""
        return (k + 1) % len(self.points) in self.straight

    def tangent(self, i):
        """Handle offset of point i: the one pulled by the artist, else automatic
        (Catmull-Rom: the curve goes smoothly through the points; next to a
        straight span, along it, so the join has no kink)."""
        pts, n = self.points, len(self.points)
        has_prev = self.closed or i > 0
        has_next = self.closed or i < n - 1
        prev = pts[(i - 1) % n] if has_prev else None
        nxt = pts[(i + 1) % n] if has_next else None
        in_straight = has_prev and i in self.straight
        out_straight = has_next and ((i + 1) % n) in self.straight
        if i in self.tangents:
            t = self.tangents[i]
            # v0.28.1: next to a straight span, a pulled handle keeps its length but
            # lies along the straight line, so the curve joins it without a hook.
            if in_straight != out_straight:
                a, b = (prev, pts[i]) if in_straight else (pts[i], nxt)
                d = geo.dist(a, b)
                if d > 0:
                    ln = math.hypot(t[0], t[1])
                    return ((b[0] - a[0]) / d * ln, (b[1] - a[1]) / d * ln)
            return t
        if in_straight and nxt is not None and not out_straight:
            d = geo.dist(prev, pts[i]) or 1.0
            ln = geo.dist(pts[i], nxt) / 3.0
            return ((pts[i][0] - prev[0]) / d * ln, (pts[i][1] - prev[1]) / d * ln)
        if out_straight and prev is not None and not in_straight:
            d = geo.dist(pts[i], nxt) or 1.0
            ln = geo.dist(prev, pts[i]) / 3.0
            return ((nxt[0] - pts[i][0]) / d * ln, (nxt[1] - pts[i][1]) / d * ln)
        if prev is not None and nxt is not None:
            return ((nxt[0] - prev[0]) / 6.0, (nxt[1] - prev[1]) / 6.0)
        if nxt is not None:
            return ((nxt[0] - pts[i][0]) / 3.0, (nxt[1] - pts[i][1]) / 3.0)
        if prev is not None:
            return ((pts[i][0] - prev[0]) / 3.0, (pts[i][1] - prev[1]) / 3.0)
        return (0.0, 0.0)

    def tangent_in(self, i):
        """v0.39.0 Pen: the incoming handle of point i (its own once broken)."""
        return self.tin.get(i) or self.tangent(i)

    def span_bezier(self, k):
        n = len(self.points)
        a, b = self.points[k], self.points[(k + 1) % n]
        ta, tb = self.tangent(k), self.tangent_in((k + 1) % n)
        return a, (a[0] + ta[0], a[1] + ta[1]), (b[0] - tb[0], b[1] - tb[1]), b

    def _span_segments(self):
        """v0.39.2 (PC test of 0.39.1: a Lazy curve with a short span had edges
        of 0.02 cm beside edges of 0.3, sharp turns in 3D): the segments of the
        curved spans follow their length, `segments` on a span of mean length."""
        n = len(self.points)
        seg = max(1, int(self.segments))
        spans = self.span_count()
        lens = {}
        pen = self.mode == "pen"
        for k in range(spans):
            if pen or not self.span_straight(k):
                # v0.40.8: a Pen's straight spans are cut too (Segments counts for all)
                lens[k] = geo.dist(self.points[k], self.points[(k + 1) % n])
        if len(lens) < 2:
            return {k: seg for k in lens}
        mean = sum(lens.values()) / len(lens)
        if mean <= 0:
            return {k: seg for k in lens}
        return {k: max(1, min(4 * seg, int(round(seg * L / mean)))) for k, L in lens.items()}

    def _curve_polyline(self, marks=None):
        out = [self.points[0]]
        if marks is not None:
            marks.append(0)
        spans = self.span_count()
        segs = self._span_segments()
        if self.mode == "pen":
            return self._pen_even_polyline(spans, segs, marks, out)
        for k in range(spans):
            last = self.closed and k == spans - 1
            if self.span_straight(k):
                if not last:
                    out.append(self.points[(k + 1) % len(self.points)])
                    if marks is not None:
                        marks.append(len(out) - 1)
                continue
            seg = segs[k]
            a, c1, c2, b = self.span_bezier(k)
            for j in range(1, seg + 1):
                if last and j == seg:
                    break
                if j == seg:
                    out.append(b)
                    if marks is not None:
                        marks.append(len(out) - 1)
                    continue
                t = j / float(seg)
                u = 1.0 - t
                w = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
                out.append((w[0] * a[0] + w[1] * c1[0] + w[2] * c2[0] + w[3] * b[0],
                            w[0] * a[1] + w[1] * c1[1] + w[2] * c2[1] + w[3] * b[1]))
        return out

    def _pen_even_polyline(self, spans, segs, marks, out):
        """v0.40.8 (Romain, 7 déc 12 h 22: « trop de points de segmentation »: on a
        span between two corners the points bunched up at both ends, 0.09 cm
        beside 1.2, and the straight closing span was one 14 cm edge; the Fill
        then found no centre patch): each span of a Pen is cut in `segs[k]`
        pieces of equal length along it, straight spans as well."""
        n = len(self.points)
        for k in range(spans):
            last = self.closed and k == spans - 1
            seg = max(1, segs.get(k, 1))
            if self.span_straight(k):
                a, b = self.points[k], self.points[(k + 1) % n]
                pts = [(a[0] + (b[0] - a[0]) * j / float(seg), a[1] + (b[1] - a[1]) * j / float(seg))
                       for j in range(seg + 1)]
            else:
                a, c1, c2, b = self.span_bezier(k)
                fine = []
                m = max(16, 8 * seg)
                for j in range(m + 1):
                    t = j / float(m)
                    u = 1.0 - t
                    w = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
                    fine.append((w[0] * a[0] + w[1] * c1[0] + w[2] * c2[0] + w[3] * b[0],
                                 w[0] * a[1] + w[1] * c1[1] + w[2] * c2[1] + w[3] * b[1]))
                pts = _even(fine, seg)
            for j in range(1, seg + 1):
                if last and j == seg:
                    break
                out.append(pts[j] if j < seg else self.points[(k + 1) % n])
                if j == seg and marks is not None:
                    marks.append(len(out) - 1)
        return out

    def pen_fillet_max(self, i):
        """v0.39.6: the largest radius point i of a Pen admits (its setback at
        most half of each side next to it), or 0 (an end, a flat point)."""
        n = len(self.points)
        if n < 3 or (not self.closed and i in (0, n - 1)):
            return 0.0
        a, b, c = self.points[i - 1], self.points[i], self.points[(i + 1) % n]
        u1, u2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
        l1, l2 = math.hypot(*u1), math.hypot(*u2)
        if l1 < 1e-12 or l2 < 1e-12:
            return 0.0
        cos_t = max(-1.0, min(1.0, (u1[0] * u2[0] + u1[1] * u2[1]) / (l1 * l2)))
        theta = math.acos(cos_t)
        if theta < 1e-3 or abs(theta - math.pi) < 1e-3:
            return 0.0
        return 0.5 * min(l1, l2) * math.tan(theta / 2.0)

    def pen_round_segments(self, i):
        """v0.40.1: segments of the arc of rounded point i (its own, else the Pen's)."""
        return max(1, min(24, int(self.fillet_segs.get(i, self.fillet_segments))))

    def pen_round_grip(self, i):
        """v0.40.1 (Romain, 7 déc 9 h 10: « une poignée de contrôle du radius et
        de la segmentation d'un bevel point »): the handle of rounded point i of a
        Pen, on its arc (its middle), pushed off the point when the arc is tiny.
        Returns (handle, bisector toward the arc, arc middle per unit of radius)
        or None."""
        r = self.fillets.get(i, 0.0)
        if r <= 1e-9 or self.kind != CURVE or self.mode != "pen":
            return None
        marks = []
        line = self._curve_polyline(marks)
        n = len(line)
        if i >= len(marks) or n < 3:
            return None
        j = marks[i]
        if not self.closed and j in (0, n - 1):
            return None
        b, a, c = line[j], line[j - 1], line[(j + 1) % n]
        u1, u2 = (a[0] - b[0], a[1] - b[1]), (c[0] - b[0], c[1] - b[1])
        l1, l2 = math.hypot(*u1), math.hypot(*u2)
        if l1 < 1e-12 or l2 < 1e-12:
            return None
        u1, u2 = (u1[0] / l1, u1[1] / l1), (u2[0] / l2, u2[1] / l2)
        theta = math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1])))
        if theta < 1e-3 or abs(theta - math.pi) < 1e-3:
            return None
        w = (u1[0] + u2[0], u1[1] + u2[1])
        lw = math.hypot(*w)
        if lw < 1e-12:
            return None
        w = (w[0] / lw, w[1] / lw)
        per = 1.0 / math.sin(theta / 2.0) - 1.0
        r = min(r, self.pen_fillet_max(i) or r)
        m = len(self.points)
        side = min(geo.dist(self.points[i - 1], b), geo.dist(self.points[(i + 1) % m], b))
        # v0.41.7 (Romain, 7 déc 15 h 42: « mettre le point de radius sur la curve »):
        # on the arc, its middle, even when the arc is small
        d = r * per
        return (b[0] + w[0] * d, b[1] + w[1] * d), w, per

    def fillet_marks(self):
        """v0.41.16 (Romain, 7 déc 18 h 25: « garde caché les points de segment sur
        les lignes, mais re-laisse afficher ceux des Fillet Points »): indices, in
        the line, of the points of the arcs of the rounded Pen points."""
        if self.kind != CURVE or self.mode != "pen" or not self.fillets:
            return []
        try:
            line = self.polyline()[0]
            saved = self.fillets
            self.fillets = {}
            try:
                before = self.polyline()[0]
            finally:
                self.fillets = saved
        except Exception:  # noqa: BLE001
            return []
        own = {(round(q[0], 6), round(q[1], 6)) for q in before}
        return [i for i, q in enumerate(line) if (round(q[0], 6), round(q[1], 6)) not in own]

    def _pen_filleted(self):
        """v0.39.6 (Romain, 7 déc 8 h 42: « Shift + Drag, ça arrondit un point »):
        the Pen line, each rounded point cut back on both sides and joined by a
        circular arc tangent to the line there."""
        marks = []
        line = self._curve_polyline(marks)
        n = len(line)
        cut = {}
        for i, r in self.fillets.items():
            if r <= 1e-9 or i >= len(marks):
                continue
            j = marks[i]
            if not self.closed and j in (0, n - 1):
                continue
            prev, nxt = line[j - 1], line[(j + 1) % n]
            b = line[j]
            u1, u2 = (prev[0] - b[0], prev[1] - b[1]), (nxt[0] - b[0], nxt[1] - b[1])
            l1, l2 = math.hypot(*u1), math.hypot(*u2)
            if l1 < 1e-12 or l2 < 1e-12:
                continue
            u1, u2 = (u1[0] / l1, u1[1] / l1), (u2[0] / l2, u2[1] / l2)
            theta = math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1])))
            if theta < 1e-3 or abs(theta - math.pi) < 1e-3:
                continue
            r = min(r, self.pen_fillet_max(i) or r)
            d = r / math.tan(theta / 2.0)
            far_a = (b[0] + u1[0] * 2 * d, b[1] + u1[1] * 2 * d)
            far_c = (b[0] + u2[0] * 2 * d, b[1] + u2[1] * 2 * d)
            arc = geo.fillet_corner(far_a, b, far_c, r, self.pen_round_segments(i))
            # the line's own points within the setback go: walk both ways
            drop = {j}
            for step in (-1, 1):
                acc, k = 0.0, j
                while True:
                    k2 = k + step
                    if not self.closed and not 0 <= k2 < n:
                        break
                    k2 %= n
                    acc += geo.dist(line[k], line[k2])
                    if acc >= d - 1e-9 or k2 in [marks[m] for m in self.fillets if m < len(marks)]:
                        break
                    drop.add(k2)
                    k = k2
            cut[j] = (arc, drop)
        if not cut:
            return line
        dropped = set()
        for _j, (_arc, drop) in cut.items():
            dropped |= drop
        out = []
        for k in range(n):
            if k in cut:
                out += cut[k][0]
            elif k not in dropped:
                out.append(line[k])
        clean = []
        for q in out:
            if not clean or geo.dist(q, clean[-1]) > 1e-9:
                clean.append(q)
        if self.closed and len(clean) > 1 and geo.dist(clean[0], clean[-1]) <= 1e-9:
            clean.pop()
        return clean

    def curve_handles(self):
        """(("t", i, side), position) of the handles: side +1 toward the next point,
        -1 toward the previous one, only on the sides that bend."""
        out = []
        n = len(self.points)
        if n < 2:
            return out
        if self.mode == "rounded":
            return out          # its corners and one radius grip
        if self.mode == "arcs":
            # the direction the first arc leaves in (the others follow, tangent)
            d = self._arc_start_dir()
            ln = geo.dist(self.points[0], self.points[1]) / 3.0
            return [(("t", 0, 1), (self.points[0][0] + d[0] * ln, self.points[0][1] + d[1] * ln))]
        for i in range(n):
            t = self.tangent(i)
            ti = self.tangent_in(i)
            corner = self.mode == "pen" and math.hypot(t[0], t[1]) < 1e-12 and i not in self.tin
            if corner:
                continue        # a Pen corner: no handle on top of its point
            if (self.closed or i < n - 1) and not self.span_straight(i):
                out.append((("t", i, 1), (self.points[i][0] + t[0], self.points[i][1] + t[1])))
            if (self.closed or i > 0) and i not in self.straight:
                out.append((("t", i, -1), (self.points[i][0] - ti[0], self.points[i][1] - ti[1])))
        return out

    # ------------------------------------------------------------ v0.39.0 Tangent Arcs
    def _arc_start_dir(self):
        a, b = self.points[0], self.points[1]
        t = self.tangents.get(0)
        if t is not None and math.hypot(t[0], t[1]) > 1e-12:
            ln = math.hypot(t[0], t[1])
            return (t[0] / ln, t[1] / ln)
        d = geo.dist(a, b) or 1.0
        return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)

    def _arcs(self):
        """Pieces of a Tangent Arcs curve: [(points without the start, direction
        at the end)], each arc tangent to the piece before it (the first one
        leaves along its handle, else straight). Shift-placed points: straight."""
        n = len(self.points)
        d = self._arc_start_dir()
        out = []
        spans = self.span_count()
        for k in range(spans):
            a, b = self.points[k], self.points[(k + 1) % n]
            first_straight = k == 0 and 0 not in self.tangents
            if self.span_straight(k) or first_straight:
                L = geo.dist(a, b) or 1.0
                d = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
                out.append(([b], d))
                continue
            pts, d = tangent_arc(a, d, b, self.segments)
            out.append((pts, d))
        return out

    def arc_dir_at(self, i):
        """Direction of the Tangent Arcs curve when it reaches point i (i >= 1)."""
        pieces = self._arcs()
        return pieces[i - 1][1] if 0 < i <= len(pieces) else self._arc_start_dir()

    def _arcs_polyline(self):
        out = [self.points[0]]
        for pts, _d in self._arcs():
            for q in pts:
                if geo.dist(q, out[-1]) > 1e-9:     # v0.39.3: no edge of length 0
                    out.append(q)
        if self.closed and len(out) > 1 and geo.dist(out[0], out[-1]) <= 1e-9:
            out.pop()
        return out

    def _rounded_polyline(self):
        radii = {i: self.corner_radius(i) for i in range(len(self.points))}
        return geo.fillet_polyline(self.points, radii, max(1, int(self.segments)), self.closed)

    def curve_insert(self, k, q, tangent=(0.0, 0.0)):
        """v0.41.7: a point inserted at index k of a Draw Curve (between k - 1
        and k; k = len(points) on a closed one: on the closing span). Its
        neighbours keep their settings; a straight span stays straight on both
        sides."""
        n = len(self.points)
        k = max(1, min(n, int(k)))
        span_straight = (k % n) in self.straight if self.closed else k in self.straight
        if k == n:
            self.points.append(q)
        else:
            self.points.insert(k, q)
        shift = lambda d: {(j + 1 if j >= k else j): v for j, v in d.items()}  # noqa: E731
        self.tangents = shift(self.tangents)
        self.tin = shift(self.tin)
        self.fillets = shift(self.fillets)
        self.fillet_segs = shift(self.fillet_segs)
        self.heights = shift(self.heights)
        self.refs = {(j + 1 if isinstance(j, int) and j >= k else j): v for j, v in self.refs.items()}
        st = set()
        for j in self.straight:
            if self.closed and j == 0 and k == n:
                st.add(0)               # the closing span, now from the new point
            else:
                st.add(j + 1 if j >= k else j)
        if span_straight:
            st.add(k)
            if k == n and self.closed:
                st.add(0)
        self.straight = st
        self.tangents[k] = tuple(tangent)

    def curve_remove(self, i):
        """Point i of a Draw Curve removed; its neighbours keep their settings."""
        del self.points[i]
        shift = lambda d: {(k - 1 if k > i else k): v for k, v in d.items() if k != i}  # noqa: E731
        self.tangents = shift(self.tangents)
        self.tin = shift(self.tin)
        self.fillets = shift(self.fillets)
        self.fillet_segs = shift(self.fillet_segs)
        self.heights = shift(self.heights)
        self.refs = {(k - 1 if isinstance(k, int) and k > i else k): v for k, v in self.refs.items() if k != i}
        self.straight = {(k - 1 if k > i else k) for k in self.straight if k != i}
        if self.closed and len(self.points) < 3:
            self.closed = False

    def polyline(self):
        """Points de la ligne résultante et indicateur de fermeture."""
        if self.kind == CURVE:
            if len(self.points) < 2:
                return list(self.points), False
            if self.mode == "rounded":
                return self._rounded_polyline(), self.closed
            if self.mode == "arcs":
                return self._arcs_polyline(), self.closed
            if self.mode == "pen" and any(r > 1e-9 for r in self.fillets.values()):
                return self._pen_filleted(), self.closed
            return self._curve_polyline(), self.closed
        if self.kind == CIRCLE:
            if len(self.points) < 2:
                return [], False
            pts = geo.circle_points(self.points[0], self.radius(), self.phase(), self.segments)
            pts[0] = self.points[1]  # le point de phase reste exactement fixe
            return pts, True
        if self.editable_curve():
            pts = sp.resample(self.ctrl, self.segments)
            if self.closed and self.kind == FREEHAND and len(pts) >= 4:
                # v0.38.6: a stroke that came back on its start is a loop
                if geo.dist(pts[0], pts[-1]) <= 1e-9:
                    pts = pts[:-1]
                return pts, True
            return pts, False
        if self.kind == RECT:
            if len(self.points) < 2:
                return [], False
            corners = rect_corners(self.points[0], self.points[1])
            r = self.bevel_radius()
            if self.fillets:
                # Bevel point: each corner its own radius (the others keep the bevel).
                radii = {i: self.fillets.get(i, r) for i in range(4)}
                return geo.fillet_polyline(corners, radii, self.segments, closed=True), True
            if r > 0:
                return geo.fillet_polygon(corners, r, self.segments), True
            return corners, True
        if self.kind == ARC:
            if len(self.points) < 3:
                return list(self.points), False
            return geo.arc_points(self.points[0], self.points[2], self.points[1], self.segments), False
        if self.kind == BEVEL:
            if len(self.points) < 3:
                return list(self.points), False
            a, c, b = self.points
            r = self.bevel_radius()
            arc = geo.fillet_corner(a, c, b, r, self.segments, max_retrait=min(geo.dist(a, c), geo.dist(b, c)))
            out = []
            for q in [a] + arc + [b]:
                if not out or geo.dist(q, out[-1]) > 1e-9:
                    out.append(q)
            return out, False
        if self.fillets and len(self.points) >= 3:
            return geo.fillet_polyline(self.points, self.fillets, self.fillet_segments, self.closed), self.closed
        return list(self.points), self.closed

    # ------------------------------------------------------------ déplacement
    def move_handle(self, editing=False):
        """Centre of the shape, the handle that moves it whole (v0.19.2, Romain:
        "pouvoir manipuler et déplacer une forme comme les cercles"), or None.

        Not for a circle (its centre already moves it) nor a segment (grabbing
        its middle bends it); a polyline only once closed, or when edited
        (while it is being placed, a click near its middle adds a point)."""
        if self.kind in (CIRCLE, SEGMENT):
            return None
        if self.kind == FREEHAND:
            if self.ctrl is None:
                return None
        elif self.kind == RECT:
            if len(self.points) != 2:
                return None
        elif self.kind in (ARC, BEVEL):
            if len(self.points) != 3:
                return None
        elif self.kind in (TRACE, CURVE):
            if len(self.points) < 2 or not (self.closed or editing):
                return None
        else:
            return None
        pts, _closed = self.polyline()
        if not pts:
            return None
        lo = (min(q[0] for q in pts), min(q[1] for q in pts))
        hi = (max(q[0] for q in pts), max(q[1] for q in pts))
        return ((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0)

    def move_from(self, origin, ctrl, d):
        """Shape moved by d from its points / control polygon at the start of the gesture."""
        self.points = [(q[0] + d[0], q[1] + d[1]) for q in origin]
        if ctrl is not None:
            self.ctrl = [(q[0] + d[0], q[1] + d[1]) for q in ctrl]

    # ------------------------------------------------------------ poignées
    def controls_visible(self):
        return self.kind == FREEHAND or self.bent

    def grab_points(self):
        """(référence, position) des éléments ponctuels saisissables."""
        if self.kind == RECT and len(self.points) == 2:
            return list(enumerate(self.points)) + [(("bevel", 0), self.bevel_grip())]
        if self.kind == BEVEL and len(self.points) == 3:
            # La poignée d'abord : à distance égale du coin, c'est elle qu'on saisit.
            return [(("bevel", 0), self.bevel_grip())] + list(enumerate(self.points))
        if self.kind == CURVE:
            if self.mode == "rounded":
                # v0.39.2 (Romain, 6 h 03: « celle sur la curve pour le placement et
                # celle éloignée pour radius »): a rounded corner has its handle on
                # the curve (the middle of its arc) to move it, and the corner
                # itself, away from the curve, for its radius. An end or a
                # corner without radius: the point, to move it.
                out = []
                for i, q in enumerate(self.points):
                    mid = self.round_mid(i) if self.corner_radius(i) > 0 else None
                    if mid is None:
                        out.append((i, q))
                    else:
                        out.append((("mid", i), mid))
                        out.append((("rad", i), self.round_grip(i)))
                return out
            out = list(enumerate(self.points)) + self.curve_handles()
            if self.mode == "pen":
                for i in sorted(self.fillets):
                    gr = self.pen_round_grip(i)
                    if gr is not None:
                        out.append((("prad", i), gr[0]))
            return out
        if not self.editable_curve():
            extra = list(self.bevel_edit.get("handles") or ()) if self.bevel_edit else []
            return list(enumerate(self.points)) + extra
        out = [(("e", 0), self.ctrl[0]), (("e", 1), self.ctrl[-1])]
        if self.controls_visible():
            for i in range(1, len(self.ctrl) - 1):
                out.append((("q", i), self.ctrl[i]))
        return out

    def curve_hit(self, project, screen, radius):
        """Point de la courbe le plus proche du curseur (saisie de la ligne)."""
        best = None
        for pos, j, t in sp.sample(self.ctrl, 24):
            sc = project(pos)
            if sc is None:
                continue
            d = geo.dist(sc, screen)
            if d <= radius and (best is None or d < best[0]):
                best = (d, pos, j, t)
        return best

    def ref_pos(self, ref):
        if ref[0] == "move":
            return self.move_handle()
        if ref[0] == "bevel":
            return self.bevel_grip()
        if ref[0] == "curve":
            return sp.point(self.ctrl, ref[1], ref[2])
        for r, p in self.grab_points():
            if r == ref:
                return p
        return None

    def move_curve(self, ref, pos, origin):
        """Édition d'une courbe depuis le polygone `origin` (début du geste)."""
        ctrl = _copy(origin)
        if ref[0] == "e":
            k = 0 if ref[1] == 0 else len(ctrl) - 1
            if self.kind == SEGMENT and not self.bent:
                ends = [ctrl[0], ctrl[-1]]
                ends[0 if k == 0 else 1] = pos
                ctrl = sp.straight(ends[0], ends[1])
            else:
                ctrl[k] = pos
                if self.closed and self.kind == FREEHAND:
                    ctrl[len(ctrl) - 1 - k] = pos      # v0.38.6: a loop's two ends are one point
        elif ref[0] == "q":
            ctrl[ref[1]] = pos
            self.bent = True
        elif ref[0] == "curve":
            ctrl = sp.drag_curve(origin, ref[1], ref[2], pos)
            self.bent = True
        self.ctrl = ctrl
        self._points_from_ctrl()

    def straighten(self):
        self.ctrl = sp.straight(self.ctrl[0], self.ctrl[-1])
        self.bent = False

    # ------------------------------------------------------------ validation
    def check(self, min_length):
        """(valide, raison) pour la validation W."""
        if self.kind == FREEHAND:
            if self.ctrl is None:
                return False, "Draw the stroke first"
            return True, ""
        if self.kind == RECT:
            if len(self.points) < 2:
                return False, "Place the opposite corner of the rectangle"
            a, b = self.points
            if abs(a[0] - b[0]) < min_length or abs(a[1] - b[1]) < min_length:
                return False, "Flat rectangle: move the two corners apart on both axes"
            return True, ""
        if self.kind in (SEGMENT, CIRCLE):
            if len(self.points) < 2:
                return False, ("Place the end of the segment" if self.kind == SEGMENT
                               else "Place the radius of the circle")
            if geo.dist(self.points[0], self.points[1]) < min_length:
                return False, "Zero-size shape"
            return True, ""
        if self.kind == ARC:
            if len(self.points) < 3:
                return False, ("Place the end of the arc" if len(self.points) < 2
                               else "Place a point the arc goes through to bend it")
            if geo.dist(self.points[0], self.points[1]) < min_length:
                return False, "Zero-size arc"
            return True, ""
        if self.kind == BEVEL:
            if len(self.points) < 3:
                return False, ("Place the corner of the bevel" if len(self.points) < 2
                               else "Place the end of the bevel")
            if self._corner_frame()[2] is None:
                return False, "Flat bevel: the three points are aligned or on top of each other"
            return True, ""
        need = 3 if self.closed else 2
        if len(self.points) < need:
            return False, ("A curve needs at least two points" if self.kind == CURVE
                           else "A polyline needs at least two points")
        return True, ""


def _seg_dist(p, a, b):
    """Distance from p to the segment a-b (screen pixels)."""
    d = (b[0] - a[0], b[1] - a[1])
    l2 = d[0] * d[0] + d[1] * d[1]
    t = 0.0 if l2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / l2))
    return math.hypot(p[0] - a[0] - d[0] * t, p[1] - a[1] - d[1] * t)


@dataclass
class Overlay:
    """Tout ce que la couche d'affichage doit dessiner. Coordonnées sol (x, z)."""
    active: bool = False
    tool_label: str = ""
    hint: str = ""
    message: str = ""
    keys: str = KEYS_HELP
    scene_points: List[Vec2] = field(default_factory=list)
    pending_line: List[Vec2] = field(default_factory=list)
    pending_closed: bool = False
    smooth_curve: List[Vec2] = field(default_factory=list)   # courbe idéale fine
    raw_stroke: List[Vec2] = field(default_factory=list)     # trait au crayon en cours
    ghost_lines: List[Tuple[Vec2, Vec2]] = field(default_factory=list)
    control_lines: List[Tuple[Vec2, Vec2]] = field(default_factory=list)  # pointillés ancre-poignée
    ghost_strips: List[List[Vec2]] = field(default_factory=list)  # fantômes en plusieurs points (arc)
    reference_circle: Optional[Tuple[Vec2, float]] = None
    ghost_circle: Optional[Tuple[Vec2, float]] = None
    center: Optional[Vec2] = None
    handles: List[Tuple[Vec2, str]] = field(default_factory=list)
    # rôles : point, fixed, mobile, anchor, tangent, hot
    badges: List[Tuple[Vec2, str]] = field(default_factory=list)
    cursor: Optional[Target] = None
    cursor_label: str = ""
    segment_gesture: bool = False
    seg_marks: bool = False  # v0.41.6 WZX: mark the vertices of the line in progress
    fillet_marks: list = field(default_factory=list)   # v0.41.16 WZX: line indices of the rounded points' arcs, always marked
    seg_dots: bool = True   # v0.41.6: the segmentation points of the drawing in progress shown
    guide: bool = False   # les lignes dessinées sont des lignes guides (autre couleur)
    lift: Optional[Callable] = None  # mesh source : (x, z) -> (x, y, z) relevé sur le scan
    drape: Optional[Callable] = None  # mesh source : polyligne (x, z) -> ligne 3D qui épouse le scan
    plane_grid: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = field(default_factory=list)
    plane_quad: List[Tuple[float, float, float]] = field(default_factory=list)  # 4 coins du plan net
    plane_cells: list = field(default_factory=list)  # grid lines of the flat plane (3D segments)
    fit_region: list = field(default_factory=list)  # 3D border of the scan region a fit captured
    mode: str = ""   # « DESSIN LIBRE » ou « PLAN NET : ON », affiché en grand dans la vue
    classic: Optional[dict] = None   # Classic tool: curve (3D), closed, handles
    bevel3d: list = field(default_factory=list)   # v0.31.0: Bevel Path being edited, [(3D line, kind)]
    gizmo: Optional[dict] = None   # v0.40.2: move manipulator of a Curve point {at, axes, hot}


def _badge_anchor(p):
    """L'étiquette se place au milieu de la courbe, côté polygone de contrôle."""
    mid = sp.resample(p.ctrl, 2)[1]
    if p.controls_visible() and len(p.ctrl) == 3:
        q = p.ctrl[1]
        return ((mid[0] * 2 + q[0]) / 3.0, (mid[1] * 2 + q[1]) / 3.0)
    return mid


def pending_from_data(data):
    """Composant validé (données plasmaData) -> composant en cours, pour l'éditer.

    Retourne (Pending, rôle guide). Un chemin s'édite comme un tracé (points
    déplaçables, fermé ou non)."""
    kind = data.get("type")
    pts = [tuple(q) for q in data.get("points", [])]
    refs = {}
    for k, r in (data.get("refs") or {}).items():
        key = int(k) if str(k).lstrip("-").isdigit() else k
        refs[key] = (r.get("component"), r.get("point"))
    guide = data.get("role") == "guide"
    if kind == CIRCLE and "center" in data:
        c, r, ph = tuple(data["center"]), float(data["radius"]), float(data.get("phase", 0.0))
        rim = pts[0] if pts else (c[0] + r * math.cos(ph), c[1] + r * math.sin(ph))
        p = Pending(CIRCLE, [c, rim], segments=int(data.get("segments", len(pts) or 16)))
    elif kind == RECT and data.get("corners"):
        cs = [tuple(q) for q in data["corners"]]
        bevel = data.get("bevel") or {}
        p = Pending(RECT, [cs[0], cs[2]], segments=int(bevel.get("segments", 4)),
                    bevel=float(bevel.get("radius", 0.0)),
                    fillets={int(k): float(v) for k, v in (bevel.get("corners") or {}).items()})
    elif kind in CURVES and data.get("control_polygon"):
        ctrl = [tuple(q) for q in data["control_polygon"]]
        p = Pending(kind, [ctrl[0], ctrl[-1]], segments=int(data.get("segments", max(1, len(pts) - 1))),
                    ctrl=ctrl, closed=kind == FREEHAND and bool(data.get("closed")))
        if kind == SEGMENT:
            p.bent = len(ctrl) != 3 or geo.dist(ctrl[1], sp.straight(ctrl[0], ctrl[-1])[1]) > 1e-9
    elif kind == ARC and data.get("arc"):
        arc = data["arc"]
        p = Pending(ARC, [tuple(arc["start"]), tuple(arc["end"]), tuple(arc["through"])],
                    segments=int(data.get("segments", max(1, len(pts) - 1))))
    elif kind == BEVEL and data.get("corner"):
        co = data["corner"]
        p = Pending(BEVEL, [tuple(q) for q in co["points"]], segments=int(co.get("segments", 4)),
                    bevel=float(co.get("radius", 0.0)))
    elif kind == CURVE and data.get("curve"):
        cv = data["curve"]
        p = Pending(CURVE, [tuple(q) for q in cv["points"]], closed=bool(data.get("closed")),
                    segments=int(cv.get("segments", 8)))
        p.tangents = {int(k): tuple(v) for k, v in (cv.get("tangents") or {}).items()}
        p.straight = {int(k) for k in cv.get("straight") or ()}
        p.mode = cv.get("mode") or "points"
        p.tin = {int(k): tuple(v) for k, v in (cv.get("tin") or {}).items()}
        p.bevel = float(cv.get("radius", 0.0) or 0.0)
        p.fillets = {int(k): float(v) for k, v in (cv.get("corners") or {}).items()}
        p.fillet_segments = int(data.get("fillet_segments", p.fillet_segments))
        p.fillet_segs = {int(k): int(v) for k, v in (cv.get("corner_segments") or {}).items()}
    elif data.get("base_points"):
        p = Pending(TRACE, [tuple(q) for q in data["base_points"]], closed=bool(data.get("closed")),
                    fillets={int(k): float(v) for k, v in (data.get("fillets") or {}).items()},
                    fillet_segments=int(data.get("fillet_segments", 6)))
    else:
        p = Pending(TRACE, pts, closed=bool(data.get("closed")))
    p.refs = {k: v for k, v in refs.items() if k in ("start", "end") or (isinstance(k, int) and k < len(p.points))}
    p.heights = hauteurs.clean(data.get("heights"), len(p.points))     # v0.40.3
    return p, guide


FIT_KINDS = (CIRCLE, ARC, BEVEL)

CURVE_MODE_HINTS = {
    "points": "Draw Curve, Points: the curve goes through each click (click-drag: its handles)",
    "pen": "Draw Curve, Pen: click = a corner, click-drag = a smooth point and its handles, "
           "Shift + drag a point: round it, Ctrl + drag: segments, Ctrl + drag a handle: break it",
    "rounded": "Draw Curve, Rounded Polyline: click the corners  ·  handle on the curve: move a corner  ·  "
               "sand handle: its radius (Shift: all)",
    "arcs": "Draw Curve, Tangent Arcs (out of the palette since v0.39.3): each click adds an arc tangent to the piece before, "
            "Shift + click: straight and tangent",
    "lazy": "Draw Curve, Lazy Stroke: drag, the pen follows the mouse on a rope (the shakes stay on it)",
}


class LifterFitter:
    """One-click fits on the scan (Circle, Arc, Bevel), read through the
    drawing's Lifter: the scan mesh (also under a flat plane), in the current
    projection frame. The fits are plasma_retopo's (core.fit, core.retopo_fit)."""

    def __init__(self, lifter):
        self.lifter = lifter

    def available(self):
        scan = self.lifter.scan
        return scan is not None and hasattr(scan, "pick_face")

    @property
    def frame(self):
        return self.lifter.frame

    def _check(self, ray):
        if not self.available():
            return "no scan: pick one in Support"
        if ray is None:
            return "no mouse ray"
        return ""

    def round(self, ray, angle, tolerance):
        why = self._check(ray)
        if why:
            return None, why
        return fitmod.fit_round(self.lifter.scan, self.frame, ray[0], ray[1], angle, tolerance)

    def side(self, ray, angle, tolerance):
        why = self._check(ray)
        if why:
            return None, why
        return fitmod.fit_side(self.lifter.scan, ray[0], ray[1], angle, tolerance)

    def bevel(self, a, b):
        return fitmod.bevel_from_sides(a, b, self.frame)


class Session:
    def __init__(self, scene, settings=None, on_change=None):
        self.scene = scene
        self.settings = settings or Settings()
        self.on_change = on_change
        self.tool = SEGMENT
        self.pending: Optional[Pending] = None
        self.hover: Optional[Target] = None
        self.cursor_world = None     # where the cursor is now on the support (None: off it)
        self.gesture: Optional[dict] = None
        self.message = ""
        self.shift_held = False
        self._replaying = False   # v0.39.6: a Ctrl click of the Pen replayed at its release
        self.point_sel = None        # v0.40.2: the Curve point that has the move manipulator
        self._insert_hover = None    # v0.41.7: (index, place, handle) Shift + click would add
        self._project = None         # projection of the last mouse event (manipulator size)
        self._gizmo_hover = None
        self._gizmo_last = None     # v0.40.7: the arrows as last drawn (screen), grabbed from there
        # v0.40.3 (Romain, 7 déc 9 h 43): with settings.edit_after_draw, False =
        # edit mode (no Pen / Circle / Rectangle lit): a click edits, never draws
        self.drawing = True
        self.unit = "cm"
        # Ligne guide : interne, elle oriente le remplissage sans en être un bord.
        self.guide = False
        # Édition d'un dessin déjà validé : son identifiant, son type d'origine,
        # et l'état guide / outil à remettre ensuite.
        self.editing = None
        self._edit_type = None
        self._before_edit = None
        # Posé par la couche Maya : begin_edit(comp_id) vérifie le support et
        # appelle edit() ; sert à l'outil Bevel point (édition d'un clic).
        self.begin_edit = None
        # v0.29.0: Ctrl+Z while drawing undoes the last step (point placed, point
        # moved, stroke...): the drawing in progress as it was before each press.
        self.pose_undo = []
        self._press_before = None
        # Bevel point: the corner under the cursor, highlighted before the press.
        self.fillet_hover = None
        # One-click fits on the scan (Circle, Arc, Bevel), like plasma_retopo.
        self.fitter = None
        self.fit_a = None     # Bevel: first flat side captured (core.fit.fit_side)
        self.fit_ctx = None   # last fit: rays and result, refitted when its options change
        # Classic tool (v0.20): its contour, and the support it is drawn on (the
        # Maya layer points `access.lifter` at the scene's lifter).
        self.classic = cl.Editor(self.settings.classic_mode)
        self.access = cl.Access(getattr(scene, "lifter", None))
        # Bevel Path (v0.26.0): the stroke being dragged on the scan, and the
        # last rounding read (for the message and the tests).
        self.bevel_stroke = None
        self.bevel_last = None
        self._bevel_editing = None   # v0.30.0: force points of the Bevel Path being edited
        # Tube Path (v0.32.0): the click / drag on the scan, the last tube read,
        # and the tube being edited (its cuts and handles).
        self.tube_stroke = None
        self.tube_last = None
        self.assist = None             # v0.36.0: Claude's proposals, shown until W / Esc
        self.tube_edit = None

    # ------------------------------------------------------------ utilitaires
    def _changed(self):
        if self.pending is not None and self.pending.bevel_edit is not None:
            try:
                self._bevel_handles(self.pending)
            except Exception:  # noqa: BLE001 - handles only, never blocks the edit
                pass
        if self.pending is None:
            self.point_sel = None   # v0.40.2: the manipulator goes with its drawing
        self._sync_rise()
        if self.pending is None and self.pose_undo:
            self.pose_undo = []     # validated, cancelled or fully undone: a new drawing starts clean
        if self.on_change:
            self.on_change()

    def _warn(self, text):
        self.message = text
        self._changed()

    # ------------------------------------------------------------ v0.40.3: heights (Ground)
    def _lifter(self):
        return getattr(self.scene, "lifter", None)

    def heights_on(self):
        """v0.40.3 (Romain, 7 déc 9 h 43): points can leave the plane (a third
        arrow) when there is no scan: on the ground or a plane in the air."""
        lf = self._lifter()
        return lf is not None and getattr(lf, "scan", 1) is None and hasattr(lf, "set_rise")

    def offset_on(self):
        """v0.40.6 (Romain, 7 déc 10 h 58): on the scan, a force point has its own
        offset from the mesh (one sky-blue arrow, pulled or pushed)."""
        lf = self._lifter()
        return (lf is not None and getattr(lf, "scan", None) is not None and getattr(lf, "plane", 1) is None
                and hasattr(lf, "set_rise"))

    def _sync_rise(self):
        """The Lifter raises the drawing in progress by its points' heights."""
        lf = self._lifter()
        if lf is None or not hasattr(lf, "set_rise"):
            return
        p = self.pending
        rise, sig = None, None
        if p is not None and p.heights and ((self.heights_on() and p.kind in self.DRAW_KINDS + (TRACE,))
                                           or (self.offset_on() and p.kind == CURVE)):
            try:
                line, closed = p.polyline()
                sig = (p.kind, tuple(map(tuple, line)), tuple(sorted(p.heights.items())), bool(closed))
                if sig == getattr(self, "_rise_sig", None):
                    return
                rise = hauteurs.rise_for(p.kind, line, p.points, p.heights, closed)
            except Exception:  # noqa: BLE001 - flat then
                rise = None
        if sig == getattr(self, "_rise_sig", None) and rise is None and lf.rise is None:
            return
        self._rise_sig = sig
        lf.set_rise(rise)

    def _up_at(self, c):
        """Direction of the third arrow at point c: the plane's normal, or on the
        scan the normal where the point was taken (v0.40.6)."""
        lf = self._lifter()
        if self.offset_on():
            a = lf.anchor(c)
            if a is None:
                raise ValueError("no anchor")
            return tuple(a[1])
        return tuple(lf.frame.w())

    def offset_target(self):
        """v0.41.6 (Romain, 7 déc 15 h 33: « le slider Offset dynamique, si une
        sélection ça l'offset en interactif »): what the Offset slider moves on
        the scan: ("point", i) a selected point of the drawing, ("drawing",) the
        drawing in progress or in edit, None (the default for the next ones)."""
        p = self.pending
        if p is None or p.kind not in self.DRAW_KINDS or not self.offset_on() or not p.points:
            return None
        i = self.point_sel
        if i is not None and 0 <= i < len(p.points):
            return ("point", i)
        return ("drawing",)

    def selection_offset(self):
        """Offset from the scan of the selection (global offset + its own)."""
        t = self.offset_target()
        if t is None:
            return None
        base = float(getattr(self._lifter(), "offset", 0.0) or 0.0)
        p = self.pending
        if t[0] == "point":
            return base + float(p.heights.get(t[1], 0.0))
        hs = [float(p.heights.get(i, 0.0)) for i in range(len(p.points))]
        return base + sum(hs) / len(hs)

    def set_selection_offset(self, value):
        """The selection at `value` from the scan, live; the whole drawing keeps
        the differences between its points."""
        t = self.offset_target()
        if t is None:
            return False
        base = float(getattr(self._lifter(), "offset", 0.0) or 0.0)
        v = max(0.0, float(value))
        p = self.pending
        if t[0] == "point":
            self.set_point_height(t[1], v - base)
        else:
            d = v - self.selection_offset()
            for i in range(len(p.points)):
                h = float(p.heights.get(i, 0.0)) + d
                h = max(h, -base)
                if abs(h) < 1e-12:
                    p.heights.pop(i, None)
                else:
                    p.heights[i] = h
        self._sync_rise()
        self.message = "Offset %s" % self._fmt(v)
        self._changed()
        return True

    def point_height(self, i):
        p = self.pending
        if p is None:
            return 0.0
        if p.kind in hauteurs.FLAT_KINDS:
            hs = hauteurs.clean(p.heights)
            return sum(hs.values()) / len(hs) if hs else 0.0
        return float(p.heights.get(i, 0.0))

    def set_point_height(self, i, h):
        """Height of point i above the plane; a circle / rectangle rises whole."""
        p = self.pending
        h = 0.0 if abs(h) < 1e-12 else float(h)
        if p.kind in hauteurs.FLAT_KINDS:
            p.heights = {k: h for k in range(len(p.points))} if h else {}
        elif h:
            p.heights[i] = h
        else:
            p.heights.pop(i, None)

    def _set_point(self, index, target):
        p = self.pending
        if p.kind == CIRCLE and p.edge is not None and index == 0 and len(p.points) == 1:
            # Circle across, first point moved before the second one: it is still the edge.
            p.points[0] = p.edge = target.pos
            p.edge_ref = target.ref if target.kind == "point" else None
            return
        p.points[index] = target.pos
        if target.kind == "point":
            p.refs[index] = target.ref
        else:
            p.refs.pop(index, None)

    def _snaps(self):
        """Points d'accroche de la scène, sans ceux du dessin en cours d'édition."""
        pts = self.scene.snap_points()
        if self.editing is None:
            return pts
        return [q for q in pts if q.comp_id != self.editing]

    # ------------------------------------------------------------ édition d'un dessin validé
    def edit(self, comp_id, data):
        """Reprend un dessin validé pour le modifier : W le réécrit, Échap le laisse."""
        if data.get("type") == CLASSIC:
            return self._classic_edit(comp_id, data)
        if data.get("type") == BEVEL_PATH:
            return self._bevel_edit(comp_id, data)
        if data.get("type") == TUBE_PATH:
            return self._tube_edit(comp_id, data)
        if self.tool == CLASSIC and not self.classic.empty():
            self._warn("Classic contour in progress: W to validate or Esc to clear it before editing")
            return False
        if self.pending is not None:
            self._warn("%s in progress: W to validate or Esc to cancel before editing"
                       % LABELS[self.pending.kind])
            return False
        try:
            p, guide = pending_from_data(data)
        except (KeyError, IndexError, TypeError, ValueError):
            self._warn("Unreadable drawing data: this drawing cannot be edited")
            return False
        self._before_edit = (self.tool, self.guide)
        self.pending = p
        self.editing = comp_id
        self._edit_type = data.get("type")
        try:
            self._edit_orig = json.dumps(self.export(p), sort_keys=True)
        except Exception:  # noqa: BLE001 - then any W saves
            self._edit_orig = None
        self.tool = p.kind
        self.guide = guide
        self.gesture = None
        self.message = "Editing: move the points, W to save, Esc to leave it as it was"
        self._changed()
        return True

    # ------------------------------------------------------------ Bevel Path éditable (v0.30.0)
    def _bevel_to2(self):
        lf = self.access.lifter
        if lf is not None and lf.surface is not None:
            return lf.frame.to2d, lf.frame
        return (lambda q: (q[0], q[2])), None

    def _bevel_edit(self, comp_id, data):
        """Romain, 15 h 09: « que les curve soit editable via des points de force
        (pas 400 points) ». A Bevel Path is edited as a polyline of its force
        points: its corners, each with its radius (Bevel point, middle drag);
        W rebuilds both edges and the strip from them."""
        bpd = data.get("bevel_path") or {}
        force = bpd.get("force")
        if not force:
            self._warn("This Bevel Path was read before 0.30 (no force points): click the rounding again "
                       "for an editable one, Delete removes this one")
            return False
        if self.pending is not None:
            self._warn("%s in progress: W to validate or Esc to cancel before editing"
                       % LABELS[self.pending.kind])
            return False
        to2, frame = self._bevel_to2()
        corners = [tuple(c) for c in force["corners"]]
        pts = [tuple(float(x) for x in to2(c)) for c in corners]
        closed = bool(force["closed"])
        fillets = {j: float(r) for j, r in enumerate(force.get("radii") or []) if r > 1e-9
                   and (closed or 0 < j < len(pts) - 1)}
        p = Pending(TRACE, pts, closed=closed, fillets=fillets)
        p.fillet_segments = self.settings.fillet_segments
        p.bevel_edit = {"sections": copy.deepcopy(force["sections"]), "handles": []}
        self._before_edit = (self.tool, self.guide)
        self._bevel_editing = {"force": force, "corners2d": list(pts),
                               "depths": [frame.coord(c) if frame is not None else c[1] for c in corners]}
        self.pending = p
        self.editing = comp_id
        self._edit_type = BEVEL_PATH
        self.tool = TRACE
        self.guide = False
        self.gesture = None
        self.message = ("Bevel Path: drag a corner to move it, a sand cut along the path for its turn's "
                        "radius, a blue edge handle across for that flat line (Shift: every run). "
                        "W rebuilds it, Esc leaves it")
        self._changed()
        return True

    def _bevel_from_pending(self, p):
        """BevelPath rebuilt from the edited polyline: each point back in 3D at its
        old depth (a new point: its neighbours'), each run keeps the cut of the
        nearest old run."""
        ed = self._bevel_editing or {}
        force = ed.get("force")
        if not force:
            return None
        to2, frame = self._bevel_to2()
        old2, depths = ed["corners2d"], ed["depths"]
        old3 = [tuple(c) for c in force["corners"]]
        closed = bool(p.closed)
        corners = []
        for q in p.points:
            j = min(range(len(old2)), key=lambda k: geo.dist(old2[k], q))
            if frame is not None:
                corners.append(frame.to3d(q[0], q[1], depths[j]))
            else:
                corners.append((q[0], old3[j][1], q[1]))
        m = len(corners)
        src = (p.bevel_edit or {}).get("sections") or force["sections"]
        old_runs = len(src)
        runs = m if closed else m - 1
        if runs == old_runs:
            sections = [copy.deepcopy(x) for x in src]
        else:
            mids_old = [_mid(old2[k], old2[(k + 1) % len(old2)]) for k in range(old_runs)]
            sections = []
            for k in range(runs):
                mid = _mid(p.points[k], p.points[(k + 1) % m])
                j = min(range(old_runs), key=lambda i: geo.dist(mids_old[i], mid))
                sections.append(copy.deepcopy(src[j]))
        radii = [float(p.fillets.get(j, 0.0)) for j in range(m)]
        new = dict(force, corners=[list(map(float, c)) for c in corners], radii=radii, sections=sections,
                   closed=closed)
        return bpm.rebuild(new)

    def _bevel_frame3(self, p, k):
        """3D of run k of the edited Bevel Path: (corner a, corner b, along, across, up)."""
        ed = self._bevel_editing or {}
        to2, frame = self._bevel_to2()
        m = len(p.points)

        def p3(i):
            q = p.points[i % m]
            old2, depths = ed["corners2d"], ed["depths"]
            j = min(range(len(old2)), key=lambda t: geo.dist(old2[t], q))
            return frame.to3d(q[0], q[1], depths[j]) if frame is not None else (q[0], depths[j], q[1])
        a, b = p3(k), p3(k + 1)
        d = bpm._unit(bpm._sub(b, a))
        up0 = tuple(p.bevel_edit["sections"][k]["up"])
        up = bpm._unit(bpm._sub(up0, bpm._mul(d, bpm._dot(up0, d))))
        x = bpm._cross(up, d)
        return a, b, d, x, up, to2

    def _bevel_preview(self, p):
        """Both edges of the Bevel Path as it would be rebuilt now (straight runs /
        turns) and its cuts across, in 3D, for the view while editing."""
        key = (tuple(p.points), tuple(sorted(p.fillets.items())), bool(p.closed),
               repr((p.bevel_edit or {}).get("sections")))
        cache = getattr(self, "_bevel_prev", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        out = []
        try:
            bp = self._bevel_from_pending(p)
        except Exception:  # noqa: BLE001
            bp = None
        if bp is not None:
            st = bp.stations
            n = len(st)
            # v0.32.2 (PC test of 0.32.1: moved-in lines missing, turns alone): an
            # edge a hair under the scan is hidden by it; the preview is lifted
            # along the normals a little (and by the drawing offset)
            lf = self.access.lifter
            lift = 0.06 + float(getattr(lf, "offset", 0.0) or 0.0)

            def up(i, side):
                s_ = st[i % n]
                return bpm._add(getattr(s_, side), bpm._mul(getattr(s_, "n" + side), lift))
            for i0, i1, kind in bp.pieces or ():
                for side in ("a", "b"):
                    out.append(([up(i, side) for i in range(i0, i1 + 1)], kind))
            for i in bp.ticks:
                out.append(([up(i, "a"), up(i, "b")], "cut"))
        self._bevel_prev = (key, out)
        return out

    def _bevel_handles(self, p):
        """v0.31.0 (Romain, 16 h 20: « Descendre les points de coupe, ajuster les
        lignes de plan, régler les radius etc... avec des handle viewport »): the
        handles of a Bevel Path being edited, besides its corners: on each side of
        a rounded corner, the cut where its turn starts / ends (slides along the
        path: the radius); in the middle of each straight run, both edges of the
        rounding (moved across: where the flat sides stop)."""
        out = []
        pts = p.points
        m = len(pts)
        closed = p.closed
        for j in range(m):
            r = p.fillets.get(j, 0.0)
            if r <= 1e-9 or (not closed and (j == 0 or j == m - 1)):
                continue
            P, A, B = pts[j], pts[(j - 1) % m], pts[(j + 1) % m]
            phi = _turn(A, P, B)
            if phi is None:
                continue
            T = r * math.tan(0.5 * phi)
            for side, Q in ((0, A), (1, B)):
                L = geo.dist(P, Q)
                if L < 1e-9:
                    continue
                t = min(T, 0.98 * L)
                out.append((("cut", j, side), (P[0] + (Q[0] - P[0]) * t / L, P[1] + (Q[1] - P[1]) * t / L)))
        runs = m if closed else m - 1
        secs = p.bevel_edit["sections"]
        for k in range(min(runs, len(secs))):
            a, b, d, x, up, to2 = self._bevel_frame3(p, k)
            mid = bpm._mul(bpm._add(a, b), 0.5)
            for side in ("a", "b"):
                u, v = secs[k][side]
                q = bpm._add(mid, bpm._add(bpm._mul(x, u), bpm._mul(up, v)))
                out.append((("edge", k, side), tuple(float(c) for c in to2(q))))
        p.bevel_edit["handles"] = out

    def _bevel_handle_drag(self, p, ref, pos, shift=False):
        if pos is None:
            return
        if ref[0] == "cut":
            j, side = ref[1], ref[2]
            m = len(p.points)
            P = p.points[j]
            Q = p.points[(j - 1) % m] if side == 0 else p.points[(j + 1) % m]
            L = geo.dist(P, Q)
            phi = _turn(p.points[(j - 1) % m], P, p.points[(j + 1) % m])
            if L < 1e-9 or phi is None:
                return
            t = ((pos[0] - P[0]) * (Q[0] - P[0]) + (pos[1] - P[1]) * (Q[1] - P[1])) / L
            t = max(0.0, min(0.98 * L, t))
            p.fillets[j] = t / math.tan(0.5 * phi)
            self.message = "Bevel Path: turn radius %s" % self._fmt(p.fillets[j])
            return
        k, side = ref[1], ref[2]
        a, b, d, x, up, to2 = self._bevel_frame3(p, k)
        secs = p.bevel_edit["sections"]
        u, v = secs[k][side]
        # v0.32.0 (PC test of 0.31.0: the face edge moved in went up out of the
        # face, z 9.3 for 8.6): the edge slides along ITS face (across its normal),
        # not along the cut's own axes, which lean with the rounding.
        ta = self._edge_slide(secs[k], side)
        mid = bpm._mul(bpm._add(a, b), 0.5)
        here = bpm._add(mid, bpm._add(bpm._mul(x, u), bpm._mul(up, v)))
        base = to2(here)
        along3 = bpm._add(bpm._mul(x, ta[0]), bpm._mul(up, ta[1]))
        tip = to2(bpm._add(here, along3))
        dir2 = (tip[0] - base[0], tip[1] - base[1])
        n2 = dir2[0] * dir2[0] + dir2[1] * dir2[1]
        if n2 < 0.04 * self._unit2(to2, here):
            # its face seen end-on: a slide would not show (nor be meant) in this view
            self.message = "Bevel Path: this edge's face is seen end-on, turn the view to slide it"
            return
        t = ((pos[0] - base[0]) * dir2[0] + (pos[1] - base[1]) * dir2[1]) / n2
        nu, nv = u + t * ta[0], v + t * ta[1]
        other = secs[k]["b" if side == "a" else "a"]
        if math.hypot(nu - other[0], nv - other[1]) < 0.1 * max(math.hypot(u - other[0], v - other[1]), 0.1):
            return          # the two edges cannot meet
        for i in (range(len(secs)) if shift else (k,)):
            if i == k:
                continue
            ti = self._edge_slide(secs[i], side)
            secs[i][side] = [secs[i][side][0] + t * ti[0], secs[i][side][1] + t * ti[1]]
        secs[k][side] = [nu, nv]
        width = math.hypot(secs[k]["a"][0] - secs[k]["b"][0], secs[k]["a"][1] - secs[k]["b"][1])
        self.message = "Bevel Path: edge moved along its face, rounding %s wide%s" % (
            self._fmt(width), " (every run)" if shift else "")

    @staticmethod
    def _unit2(to2, q):
        """Squared length on the view plane of a unit length at q (scale of to2)."""
        o = to2(q)
        best = 0.0
        for d in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
            t = to2(bpm._add(q, d))
            best = max(best, (t[0] - o[0]) ** 2 + (t[1] - o[1]) ** 2)
        return best

    @staticmethod
    def _edge_slide(sec_, side):
        """Unit direction, in the cut's (across, up) axes, along the face of edge
        `side` (across its normal), pointing away from the other edge."""
        nrm = sec_.get("n" + side) or [0.0, 1.0]
        ta = (nrm[1], -nrm[0])
        ln = math.hypot(ta[0], ta[1]) or 1.0
        ta = (ta[0] / ln, ta[1] / ln)
        o = sec_["b" if side == "a" else "a"]
        me = sec_[side]
        if (me[0] - o[0]) * ta[0] + (me[1] - o[1]) * ta[1] < 0:
            ta = (-ta[0], -ta[1])
        return ta

    def _update_note(self):
        """Ce que la scène a refait après la modification (maillages liés)."""
        note = getattr(self.scene, "update_note", None)
        try:
            text = note() if callable(note) else ""
        except Exception:  # noqa: BLE001
            text = ""
        return " · " + text if text else ""

    def _auto_edit(self, cid):
        """v0.37.0: the drawing just made goes on in edit, its handles shown; W,
        Esc or a click away from it ends that."""
        if not self.settings.auto_edit or cid is None or self.begin_edit is None:
            return False
        said = self.message
        try:
            ok = self.begin_edit(cid)
        except Exception:  # noqa: BLE001 - the drawing is made, only its edit is lost
            ok = False
        if ok:
            self.message = "%s  ·  editing it: drag its handles, click elsewhere for the next one, W / Esc: done" % (
                said.split("  ·  ")[0])
        else:
            self.message = said
        return ok

    def _pick_saved(self, ev):
        """v0.37.0: id of the saved drawing whose line is under the click (within
        pick_px), or None. For the line tools a click on one of its points stays
        a snap (a new line starting there)."""
        lines = getattr(self.scene, "pick_lines", None)
        f = getattr(ev, "project3", None)
        if lines is None or f is None:
            return None
        try:
            items = lines()
        except Exception:  # noqa: BLE001
            return None
        line_tool = self.tool not in (BEVEL_PATH, TUBE_PATH) and not (
            self.settings.edit_after_draw and not self.drawing)     # v0.40.6: edit mode, its points pick it
        best = None
        for cid, line, pts in items:
            sc = [f(q) for q in line]
            d = _screen_gap(sc, ev.screen)
            if d > self.settings.pick_px or (best is not None and d >= best[0]):
                continue
            if line_tool:
                near_pt = [f(q) for q in pts]
                if any(q is not None and geo.dist(q, ev.screen) <= self.settings.snap_px for q in near_pt):
                    continue
            best = (d, cid)
        return best[1] if best else None

    def _away_from_edit(self, ev):
        """v0.37.0: True when a click is off the drawing being edited: no handle
        near it, and its line farther than 3 x pick_px."""
        p = self.pending
        if self.resolve_pending_near(ev):
            return False
        reach = 3.0 * self.settings.pick_px
        try:
            line, _ = p.polyline()
        except Exception:  # noqa: BLE001
            line = list(p.points)
        sc = [ev.project(q) for q in line]
        if p.closed and sc:
            sc = sc + [sc[0]]
        if _screen_gap(sc, ev.screen) <= reach:
            return False
        f = getattr(ev, "project3", None)
        if p.bevel_edit is not None and f is not None:
            for ln, _kind in self._bevel_preview(p):
                if _screen_gap([f(q) for q in ln], ev.screen) <= reach:
                    return False
        return True

    def _edit_after_draw(self, cid, p):
        """v0.40.3 (Romain, 7 déc 9 h 43: « Quand un draw est fini on sort du mode
        draw et passe en édition [...] Il faut recliquer sur un pour redraw »):
        the drawing just made goes on in edit, no tool is lit any more."""
        self.drawing = False
        label = self.label(p.kind)
        ok = False
        if cid is not None and self.begin_edit is not None and getattr(self, "_edit_new", True):
            try:
                ok = bool(self.begin_edit(cid))
            except Exception:  # noqa: BLE001 - the drawing is made, only its edit is lost
                ok = False
        if ok:
            self.message = "%s done  ·  edit mode: drag its points, W applies  ·  Pen / Circle / Rectangle: a new one" % label
        else:
            self.message = "%s done  ·  edit mode: click a line to edit it  ·  Pen / Circle / Rectangle: a new one" % label
        self._changed()
        return True

    def _edit_only(self):
        """v0.40.3: WZX edit mode on a drawing: its points move, none is added."""
        return self.settings.edit_after_draw and not self.drawing and self.pending is not None

    def _finish_draw(self):
        """v0.40.3: a shape that is complete (Pen closed, circle, rectangle) is
        done at once in edit mode, as W."""
        p = self.pending
        if (not self.settings.edit_after_draw or not self.drawing or self.editing is not None or p is None
                or p.kind not in self.DRAW_KINDS):
            return False
        ok, _ = p.check(self.settings.min_length)
        return bool(ok) and self.on_key(VALIDATE)

    def draw_with(self, kind):
        """v0.40.3 WZX Retopo, Pen / Circle / Rectangle clicked: what is drawn or
        edited is applied first, then a new drawing of that kind."""
        self._close_current()
        if self.editing is not None:
            # v0.41.8: never drawing and editing at once (relevé 1547)
            self.pending = None
            self._end_edit()
        if self.tool != kind:
            self.set_tool(kind)
        self.drawing = True
        self._changed()

    def draw_off(self):
        """v0.40.3: the lit tool clicked again: the drawing in progress is done
        (in edit), and no tool is lit (edit mode)."""
        p = self.pending
        if p is not None and self.editing is None:
            ok, _ = p.check(self.settings.min_length)
            if ok:
                self.on_key(VALIDATE)
            else:
                self.on_key(CANCEL)
        self.drawing = False
        self._changed()

    def _close_current(self):
        """Drawing in progress applied (or dropped when unfinished), edit saved."""
        p = self.pending
        if p is not None and self.editing is None:
            ok, _ = p.check(self.settings.min_length)
            self._edit_new = False
            try:
                if not (ok and self.on_key(VALIDATE)):
                    self.on_key(CANCEL)
            finally:
                self._edit_new = True
        if self.pending is not None and self.editing is not None:
            if not self.on_key(VALIDATE):
                self.on_key(CANCEL)

    def _press_after_save(self, ev):
        """v0.37.0: the click that saved the edited drawing is then a new click.
        v0.38.0 (PC test of 0.37.0): with Bevel Path / Tube Path, it only picks
        another drawing to edit; it does not read the scan under it (a click on
        a flat face made a false tube, and « no rounding under the cursor »
        hid « modified »): the next click reads."""
        said = self.message
        if self.tool in (BEVEL_PATH, TUBE_PATH):
            cid = self._pick_saved(ev) if self.begin_edit is not None else None
            if cid is not None and self.begin_edit(cid):
                return
            self.message = said
            self._changed()
            return
        self.on_press(ev)
        if not self.message:
            self.message = said

    def resolve_pending_near(self, ev):
        """A point or handle of the drawing in progress within 1.5 x snap_px."""
        p = self.pending
        for _ref, pos in p.grab_points():
            q = ev.project(pos)
            if q is not None and geo.dist(q, ev.screen) <= 1.5 * self.settings.snap_px:
                return True
        return False

    def _end_edit(self):
        self._edit_orig = None
        self._bevel_editing = None
        self.tube_edit = None
        if self._before_edit is not None:
            self.tool, self.guide = self._before_edit
        self.editing = None
        self._edit_type = None
        self._before_edit = None

    def _seg_range(self, kind):
        s = self.settings
        if kind == CIRCLE:
            return s.circle_min, s.circle_max
        if kind in (RECT, BEVEL):
            return 1, 24
        if kind == FREEHAND:
            return s.curve_min, 4 * s.curve_max     # v0.38.6: two per span of a long stroke
        return s.curve_min, s.curve_max

    def _snap_existing(self, ev):
        """Accroche aux seuls points existants (début et fin d'un trait)."""
        if ev.ctrl or not self.settings.point_snap or ev.world is None:
            return None
        best = None
        for snap in self._snaps():
            sc = ev.project(snap.pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0]):
                best = (d, snap)
        if best is None:
            return None
        return Target(best[1].pos, "point", (best[1].comp_id, best[1].index))

    def _refit_frame(self, p, keep=0.85):
        """v0.41.0 (Romain, 7 déc 12 h 44, « dessin tout en 3D, sans aucun axe ») :
        a Pen on the scan is kept flat in the plane where it lies best (its own
        mean plane through the points taken on the scan), not the view of its
        first click : a line that goes round a shape is no longer squashed or
        folded. Done when it is saved, only when the current frame shortens it
        (its length seen there < keep x its length in its own plane). The
        points keep their place on the scan; the handles turn with the frame."""
        from .surface import Frame, UV, _smallest_axis
        lf = self._lifter()
        if (lf is None or not self._on_scan() or p is None or p.kind != CURVE or len(p.points) < 3
                or getattr(lf, "frame", None) is None):
            return False
        old = lf.frame
        took = []
        for q in p.points:
            a = lf.anchor(q)
            took.append((tuple(a[0]), tuple(a[1])) if a is not None else (tuple(lf.to3d(q)), None))
        pts3 = [t[0] for t in took]
        _c, w = _smallest_axis(pts3)
        wo = old.w()
        if sum(w[i] * wo[i] for i in range(3)) < 0:
            w = (-w[0], -w[1], -w[2])
        new = Frame(Frame.free_name(w, old.u_vector()))

        def length(fr):
            q2 = [fr.to2d(x) for x in pts3]
            pairs = list(zip(q2, q2[1:])) + ([(q2[-1], q2[0])] if p.closed else [])
            return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairs)
        if length(old) >= keep * length(new):
            return False

        def turn(t):
            v3 = tuple(old.e1[i] * t[0] + old.e2[i] * t[1] for i in range(3))
            return (sum(v3[i] * new.e1[i] for i in range(3)), sum(v3[i] * new.e2[i] for i in range(3)))
        pts = []
        for (p3, n) in took:
            q = new.to2d(p3)
            pts.append(UV(q, p3, n) if n is not None else q)
        ctrl = None
        if p.ctrl is not None:
            ctrl = [new.to2d(lf.to3d(q)) for q in p.ctrl]
        lf.set_frame(new.name)
        for q, (p3, n) in zip(pts, took):
            if n is not None:
                lf.remember(q, p3, n)
        p.points = pts
        p.ctrl = ctrl
        p.tangents = {i: turn(t) for i, t in p.tangents.items()}
        p.tin = {i: turn(t) for i, t in p.tin.items()}
        self.cursor_world = None
        inv = getattr(self.scene, "invalidate", None)
        if inv is not None:
            inv()
        return True

    def _on_scan(self):
        """v0.38.2: lines are laid on a scan (not the ground, not a flat plane)."""
        lf = getattr(self.scene, "lifter", None)
        return lf is not None and getattr(lf, "scan", None) is not None and getattr(lf, "plane", 1) is None

    def resolve(self, ev, include_pending=True):
        """Accroche : point existant (pixels écran) > grille > libre."""
        if ev.world is None:
            return None
        s = self.settings
        if not ev.ctrl:
            candidates = []
            if include_pending and self.pending is not None:
                for ref, p in self.pending.grab_points():
                    candidates.append(("pending", ref, p))
                mh = self.pending.move_handle(self.editing is not None)
                if mh is not None:
                    candidates.append(("pending", ("move", 0), mh))
            if s.point_snap:
                for snap in self._snaps():
                    candidates.append(("point", (snap.comp_id, snap.index), snap.pos))
            best = None
            for kind, ref, pos in candidates:
                sc = ev.project(pos)
                if sc is None:
                    continue
                d = geo.dist(sc, ev.screen)
                # À distance égale, les éléments du composant en cours gagnent.
                if d <= s.snap_px and (best is None or d < best[0] - 1e-6):
                    best = (d, kind, ref, pos)
            if best:
                return Target(best[3], best[1], best[2])
            p = self.pending
            if include_pending and p is not None and p.editable_curve():
                hit = p.curve_hit(ev.project, ev.screen, s.snap_px)
                if hit is not None:
                    return Target(hit[1], "pending", ("curve", hit[2], hit[3]))
            if s.grid_snap and s.grid_step > 0 and self._edit_type != BEVEL_PATH and not self._on_scan():
                # (v0.38.2, PC test of 0.38.1: on a scan the grid, flat along the
                # side's axis, moved points up to 6.6 cm off the click and lost
                # their place on the scan: it only applies on the ground / a plane)
                # (v0.31.0: the force points of a Bevel Path move freely, PC test of 0.30.4)
                return Target(geo.snap_to_grid(ev.world, s.grid_step), "grid")
        return Target(ev.world, "free")

    # ------------------------------------------------------------ one-click fits
    def fit_active(self, kind=None):
        """Circle / Arc / Bevel fit the scan in one click (Settings.scan_fit, scan set)."""
        kind = kind or self.tool
        return (kind in FIT_KINDS and self.settings.scan_fit and self.fitter is not None
                and self.fitter.available())

    def set_freehand_auto(self, on):
        """v0.28.0 (Romain, 13 h 48): Auto Path guesses a clean curve from the
        stroke (the vectorization of before); off, the stroke stays as drawn,
        a point every few pixels, each one movable."""
        self.settings.freehand_auto = bool(on)
        self.message = ("Freehand, Auto Path: the stroke becomes a clean curve with few points"
                        if on else "Freehand: the stroke stays as drawn, a point every %g pixels"
                        % self.settings.freehand_step_px)
        self._changed()

    CURVE_MODES = ("points", "pen", "rounded", "arcs", "lazy")

    def set_curve_mode(self, mode):
        """v0.39.0 (Romain, 7 déc 5 h 31, from the mockups: « Lazy / Rounded
        Polyline / Pen / Tangent Arc »): how Draw Curve builds its curve. The
        curve in progress (or in edit) takes it too."""
        if mode not in self.CURVE_MODES:
            raise ValueError(mode)
        self.settings.curve_mode = mode
        p = self.pending
        if p is not None and p.kind == CURVE and p.mode != mode:
            p.mode = mode
            if mode == "rounded" and p.bevel <= 0 and len(p.points) >= 3:
                p.bevel = self.settings.round_radius or 0.3 * min(geo.dist(p.points[0], p.points[1]),
                                                                  geo.dist(p.points[1], p.points[2]))
        self.message = CURVE_MODE_HINTS[mode]
        self._changed()

    def set_lazy_rope(self, px):
        """v0.39.2 (Romain, 7 déc 6 h 03: « Lazy bien : ajouter un slider
        d'intensité »): the rope between the mouse and the pen, in pixels."""
        self.settings.lazy_rope_px = max(0.0, float(px))
        self.message = "Lazy Stroke: rope of %d px" % round(self.settings.lazy_rope_px)
        self._changed()

    def set_curve_auto(self, on):
        """v0.37.0 (Romain, 21 h 32: « Tu as pas laissé l'option auto path sur
        Draw Curve comme il réagissait avant »): Draw Curve with Auto Path, a
        stroke dragged on the scan is guessed as a clean curve (the Freehand
        vectorization of before) and becomes a Draw Curve: few points, its
        handles editable. A click still places a point."""
        self.settings.curve_auto = bool(on)
        self.message = ("Draw Curve, Auto Path: drag a stroke, it becomes a clean curve with few points "
                        "(a click still places a point)" if on
                        else "Draw Curve: click the points (click-drag: pull the handles)")
        self._changed()

    def set_scan_fit(self, on):
        self.settings.scan_fit = bool(on)
        self.fit_a = None
        self.message = ("Fit to scan: Circle, Arc and Bevel take their shape from the scan in one click"
                        if on else "Fit to scan off: Circle, Arc and Bevel are drawn by hand")
        self._changed()

    def set_circle_from(self, mode):
        """Circle by hand: from its center (center, then radius), from its edge
        (a point of the edge, then the opposite one: the diameter) or, v0.38.0
        (Romain, 21 h 46: « ne pas draw par le centre mais par le point de
        départ (comme pour le rectangle) »), from a corner of its square."""
        mode = mode if mode in ("edge", "corner") else "center"
        self.settings.circle_from = mode
        if self.settings.scan_fit:
            # v0.38.1 (PC test of 0.38.0: Start was greyed out while Fit was on):
            # choosing how to draw a circle by hand turns the fit off
            self.settings.scan_fit = False
            self.fit_a = None
        self.message = {
            "edge": "Circle from the edge: click a point of the edge, then the opposite one",
            "corner": "Circle from the start point: click a corner, then the opposite corner (like a rectangle)",
            "center": "Circle from the center: click the center, then the radius",
        }[mode]
        self._changed()

    @staticmethod
    def corner_circle(a, b):
        """v0.38.0: circle in the square from corner a toward b (side: the larger
        of the two spans, like a rectangle with Shift). (center, rim point)."""
        dx, dy = b[0] - a[0], b[1] - a[1]
        side = max(abs(dx), abs(dy))
        cx = a[0] + math.copysign(side * 0.5, dx if dx else 1.0)
        cy = a[1] + math.copysign(side * 0.5, dy if dy else 1.0)
        return (cx, cy), (cx, a[1])

    def _edge_circle(self, p, target):
        """Circle drawn across: the point just placed is the opposite side of the
        first one. The circle becomes center (middle) + rim (the first point)."""
        if p.kind != CIRCLE or p.edge is None or len(p.points) != 2:
            return
        a, b = p.edge, target.pos
        p.refs.pop(0, None)
        p.refs.pop(1, None)
        if p.corner:
            c, rim = self.corner_circle(a, b)
            p.points = [c, rim]
            return
        p.points = [((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5), a]
        if p.edge_ref is not None:
            p.refs[1] = p.edge_ref

    def _press_fit(self, ev):
        if self.tool == BEVEL:
            return self._fit_side(ev.ray)
        return self._fit_round(self.tool, ev.ray)

    def _fit_round(self, kind, ray, segments=None):
        """Circle / Arc from the round shape under the ray (plasma_retopo's cylinder
        or rim fit). True when the pending shape was made."""
        s = self.settings
        name = LABELS[kind]
        res, why = self.fitter.round(ray, s.fit_angle, s.fit_tolerance)
        if res is None:
            self._warn("%s fit: %s" % (name, why))
            return False
        shape, why = self._fit_shape(kind, res)
        if shape is None:
            self._warn("%s fit: %s" % (name, why))
            return False
        n = segments or (s.circle_segments if kind == CIRCLE else s.arc_segments)
        self.pending = Pending(kind, list(shape), segments=n)
        self.fit_ctx = {"kind": kind, "rays": [ray], "res": res, "pending": self.pending}
        self.message = self._fit_message(kind, res)
        self._changed()
        return True

    def _fit_shape(self, kind, res):
        frame, phase = self.fitter.frame, self.settings.fit_phase
        if kind == CIRCLE:
            return fitmod.circle_points(res, frame, phase), ""
        return fitmod.arc_points(res, frame, phase)

    def _fit_message(self, kind, res):
        f, cov = res["fit"], res["coverage"]
        stats = "%d faces, RMS %s, %.0f ms" % (res["faces"], self._fmt(f["rms"]), res["ms"])
        tilt = (", axis %.0f deg off the view" % res["tilt"]) if res["tilt"] >= 3.0 else ""
        if kind == CIRCLE:
            return ("Circle fitted on the %s: radius %s (%s%s). Drag the center or the rim to adjust, "
                    "W to validate" % (res["where"], self._fmt(f["radius"]), stats, tilt))
        sweep = min(math.degrees(cov["sweep"]), 358.0)
        full = ". Full turn probable: use Circle" if cov["complete_candidate"] else ""
        return ("Arc fitted on the %s: radius %s, %.0f deg (%s%s)%s. Drag its 3 points to adjust, "
                "W to validate" % (res["where"], self._fmt(f["radius"]), sweep, stats, tilt, full))

    def _fit_side(self, ray, again=False):
        """Bevel: each click captures one flat side (plasma_retopo's planar region
        and robust plane); the second one makes the bevel."""
        s = self.settings
        side, why = self.fitter.side(ray, s.fit_angle, s.fit_tolerance)
        if side is None:
            self._warn("Bevel fit: %s" % why)
            return False
        if self.fit_a is None or again:
            self.fit_a = side
            self.message = ("Bevel: side A captured (%d faces, RMS %s, %.0f ms). Click the second flat side"
                            % (side["faces"], self._fmt(side["fit"]["rms"]), side["ms"]))
            self._changed()
            return True
        return self._fit_bevel(self.fit_a, side)

    def _fit_bevel(self, a, b, segments=None):
        res, why = self.fitter.bevel(a, b)
        self.fit_a = None
        if res is None:
            self._warn("Bevel fit: %s. Click side A again" % why)
            return False
        p = self.pending = Pending(BEVEL, [res["a"], res["corner"], res["b"]], segments=segments or 4,
                                   bevel=res["radius"])
        if p.bevel <= 0:
            p.default_bevel()
        self.fit_ctx = {"kind": BEVEL, "rays": [a["ray"], b["ray"]], "sides": (a, b), "pending": p}
        rms = max(a["fit"]["rms"], b["fit"]["rms"])
        self.message = ("Bevel fitted: corner %.0f deg, radius %s (sides %d + %d faces, RMS %s). "
                        "Drag the sand handle or the points to adjust, W to validate"
                        % (res["angle"], self._fmt(p.bevel_radius()), a["faces"], b["faces"], self._fmt(rms)))
        self._changed()
        return True

    def _fit_live(self):
        """The last fit, while its shape is still the one being drawn."""
        ctx = self.fit_ctx
        if ctx is not None and self.pending is not None and ctx["pending"] is self.pending:
            return ctx
        return None

    def set_fit_option(self, key, value):
        """Angle / tolerance / phase of the fits (plasma_retopo's parameters).
        Like the script, the current fit is rebuilt with the new value."""
        if key not in ("angle", "tolerance", "phase"):
            raise ValueError(key)
        setattr(self.settings, "fit_" + key, float(value))
        ctx = self._fit_live()
        if ctx is not None:
            p = self.pending
            if ctx["kind"] == BEVEL:
                if key != "phase":
                    a, b = ctx["sides"]
                    sa, why = self.fitter.side(a["ray"], self.settings.fit_angle, self.settings.fit_tolerance)
                    sb, why2 = (self.fitter.side(b["ray"], self.settings.fit_angle, self.settings.fit_tolerance)
                                if sa is not None else (None, why))
                    if sa is None or sb is None:
                        self._warn("Bevel fit: %s" % (why or why2))
                        return
                    self.pending = None
                    if not self._fit_bevel(sa, sb, p.segments):
                        self.pending = p
                return
            if key == "phase":
                shape, why = self._fit_shape(ctx["kind"], ctx["res"])
                if shape is None:
                    self._warn("%s fit: %s" % (LABELS[ctx["kind"]], why))
                    return
                p.points = list(shape)
                self._changed()
                return
            self.pending = None
            if not self._fit_round(ctx["kind"], ctx["rays"][0], p.segments):
                self.pending, self.fit_ctx = p, ctx
            return
        if key != "phase" and self.fit_a is not None and self.pending is None:
            self._fit_side(self.fit_a["ray"], again=True)
            return
        self._changed()

    def fit_region(self):
        """3D border of the scan region of the current fit (side A while waiting
        for side B), drawn in the view."""
        if self.pending is None and self.fit_a is not None:
            return self.fit_a["outline"]
        ctx = self._fit_live()
        if ctx is None:
            return []
        if ctx["kind"] == BEVEL:
            return ctx["sides"][0]["outline"] + ctx["sides"][1]["outline"]
        return ctx["res"]["outline"]

    # ------------------------------------------------------------ commandes
    def set_tool(self, kind):
        if kind not in LABELS or kind == PATH:
            raise ValueError(kind)
        note = ""
        if self.tool == CLASSIC and kind != CLASSIC and not self.classic.empty():
            if self.classic.c.valid() and self._classic_validate():
                note = "Classic curve validated. "
            else:
                self._classic_reset()
                note = "Unfinished classic curve dropped. "
        if self.pending is not None and self.pending.kind != kind:
            # v0.19 (Romain): another tool validates the drawing in progress, as W
            # would; an unfinished one (a single point...) is dropped.
            p = self.pending
            ok, _reason = p.check(self.settings.min_length)
            if ok and self.on_key(VALIDATE):
                note = "%s validated. " % LABELS[p.kind]
            else:
                self.on_key(CANCEL)
                note = "Unfinished %s dropped. " % LABELS[p.kind].lower()
        if self.tube_edit is not None and kind != TUBE_PATH:
            self._tube_key(VALIDATE)      # v0.32.0: another tool saves the Tube Path being edited, as W
            note = self.message + ". "
        self.tool = kind
        self.fit_a = None
        self.bevel_stroke = None
        self.tube_stroke = None
        self.message = note.strip()
        self._changed()
        return True

    def set_guide(self, on):
        """Les lignes suivantes (et celle en cours) sont des lignes guides."""
        self.guide = bool(on)
        self.message = ("Guide line: it steers the fill without being an edge"
                        if self.guide else "Edge line")
        self._changed()

    def label(self, kind=None):
        text = LABELS[kind or self.tool]
        return text + " guide" if self.guide else text

    def curve_segments(self):
        """Segments of a bent segment or a freehand stroke: the Segments value
        (v0.19; before, 1 for a bent segment, drawn straight, and 2 or so for a
        short freehand stroke)."""
        s = self.settings
        return geo.clamp(int(s.circle_segments), max(2, s.curve_min), s.curve_max)

    def current_segments(self):
        p = self.pending
        if p is not None and p.segmentable():
            return p.segments
        if self.tool == FILLET:
            return self.settings.fillet_segments
        if self.tool == ARC:
            return self.settings.arc_segments
        return self.settings.circle_segments

    def set_segments(self, n):
        """Règle la segmentation du composant en cours (ou du prochain cercle,
        du prochain arc, du prochain bevel de point)."""
        p = self.pending
        if p is not None and p.segmentable():
            lo, hi = self._seg_range(p.kind)
            old = p.polyline()[0] if p.kind == FREEHAND else None
            p.segments = geo.clamp(int(n), lo, hi)
            if p.kind == FREEHAND:
                # v0.38.7: new points, their place; v0.38.8 (PC test of 0.38.7: a
                # Freehand reopened after W had no stroke left, 2 anchors on 156
                # points): from the anchors of the line it had.
                self._anchor_line(p.polyline()[0], getattr(p, "raw", None) or self._line_samples(old))
            if p.kind == CIRCLE:
                self.settings.circle_segments = p.segments
            elif p.kind == ARC:
                self.settings.arc_segments = p.segments
        elif self.tool == FILLET:
            self.settings.fillet_segments = geo.clamp(int(n), 1, 24)
        elif self.tool == ARC:
            self.settings.arc_segments = geo.clamp(int(n), self.settings.curve_min, self.settings.curve_max)
        else:
            s = self.settings
            s.circle_segments = geo.clamp(int(n), s.circle_min, s.circle_max)
        self._changed()

    # Ancien nom, gardé pour compatibilité.
    set_circle_segments = set_segments

    DRAW_KINDS = (CURVE, CIRCLE, RECT)

    def draw_segments(self):
        """WZX Retopo (v0.40.0): the Segments value shown, the active line's
        (in progress or in edit) or the one the next Pen / Circle / Rectangle
        takes."""
        p = self.pending
        if p is not None and p.kind in self.DRAW_KINDS:
            return int(p.segments)
        return int(self.settings.arc_segments)

    def set_draw_segments(self, n):
        """WZX Retopo (v0.40.0, Romain, 7 déc 8 h 48: « un slider de segmentation,
        6 par défaut ; si je change avant de prendre le pen, il aura cette
        segmentation ; si je prends une line active, ça change la line active »).
        One value for the next Pen (segments of each curved span), Circle
        (around) and Rectangle (each rounded corner); the active line takes it
        too. The value stays for the next drawings."""
        s = self.settings
        n = max(1, int(n))
        s.arc_segments = geo.clamp(n, s.curve_min, s.curve_max)
        s.circle_segments = geo.clamp(n, s.circle_min, s.circle_max)
        s.rect_segments = geo.clamp(n, 1, 24)
        p = self.pending
        if p is not None and p.kind in self.DRAW_KINDS:
            lo, hi = self._seg_range(p.kind)
            p.segments = geo.clamp(n, lo, hi)
        self._seg_flash = time.time()
        self._changed()

    SEG_FLASH = 1.5    # seconds the segmentation points stay after a change of Segments

    def seg_dots_shown(self):
        """v0.41.6 (Romain, 7 déc 15 h 33: « n'affiche pas les points de segmentation
        sur le Draw, ils apparaissent seulement quand on fait une modification de
        Segment en shortcut ou UI »): with settings.seg_dots_on_change, the
        segmentation points are shown during a segments gesture and SEG_FLASH
        seconds after Segments changed in the palette."""
        if not self.settings.seg_dots_on_change:
            return True
        g = self.gesture
        if g is not None and g.get("mode") in ("segments", "ctrl_seg", "prad_seg"):
            return True
        return time.time() - getattr(self, "_seg_flash", 0.0) < self.SEG_FLASH

    def set_shift(self, held):
        if held == self.shift_held:
            return
        self.shift_held = held
        if not held and self.gesture and self.gesture["mode"] == "segments" and self.gesture.get("key") != "ctrl":
            self.gesture = None
        self._changed()

    # ------------------------------------------------------------ souris
    def on_leave(self):
        if self.tool == CLASSIC and self.classic.gesture is None and self.classic.hover >= 0:
            self.classic.hover = -1
            self._changed()
            return
        if self.gesture is None:
            self.hover = None
            self._changed()

    GIZMO_PX = 56.0

    def _gizmo_point(self):
        """v0.40.2 (Romain, 7 déc 9 h 17: « un petit manipulateur avec axes quand je
        sélectionne un point de Curve pour pouvoir le déplacer »): the index of
        the selected point of the Curve in progress or in edit, or None."""
        p, i = self.pending, self.point_sel
        if p is None or p.kind not in self.DRAW_KINDS or i is None or not 0 <= i < len(p.points):
            return None
        return i

    def _gizmo_axes(self, project, project3=None):
        """The manipulator on screen: (centre, [(axis, tip, pixels per unit)]),
        its two arrows along the drawing plane's axes, GIZMO_PX long; None.
        v0.40.3: a third one (axis 2) along the plane's normal without a scan."""
        i = self._gizmo_point()
        if i is None or project is None:
            return None
        c = self.pending.points[i]
        sc = project(c)
        if sc is None:
            return None
        pts = self.pending.points
        span = max(max(q[0] for q in pts) - min(q[0] for q in pts),
                   max(q[1] for q in pts) - min(q[1] for q in pts), 1e-6)
        eps = 1e-3 * span
        out = []
        if project3 is None:
            project3 = getattr(self, "_project3", None)
        on_scan = self.offset_on()
        dirs = [] if on_scan else [(0, (1.0, 0.0)), (1, (0.0, 1.0))]
        arrow = not on_scan or self.settings.offset_arrow     # v0.41.6 (Romain 15 h 33: « cache les flèches bleues offset »)
        if project3 is not None and arrow and (self.heights_on() or (on_scan and self.pending.kind == CURVE)):
            dirs.append((2, None))
        for a, d in dirs:
            if d is None:
                lf = self._lifter()
                try:
                    c3 = lf.to3d(c)
                    w = self._up_at(c)
                    q = project3((c3[0] + w[0] * eps, c3[1] + w[1] * eps, c3[2] + w[2] * eps))
                except Exception:  # noqa: BLE001
                    q = None
            else:
                q = project((c[0] + d[0] * eps, c[1] + d[1] * eps))
            if q is None:
                continue
            v = (q[0] - sc[0], q[1] - sc[1])
            L = math.hypot(*v)
            if L < 1e-9 or L / eps < 1e-9:
                continue
            ppu = L / eps
            tip = (sc[0] + v[0] / L * self.GIZMO_PX, sc[1] + v[1] / L * self.GIZMO_PX)
            out.append((a, tip, ppu))
        if out:
            self._gizmo_last = (sc, out)      # v0.40.7: what is drawn is what is grabbed
        return (sc, out) if out else None

    def _gizmo_hit(self, ev):
        """Axis of the manipulator under the cursor (0, 1, 2), or None. Its centre
        is the point itself (a plain grab)."""
        gz = self._gizmo_axes(ev.project, getattr(ev, "project3", None)) or getattr(self, "_gizmo_last", None)
        if gz is None:
            return None
        sc, axes = gz
        best = None
        # v0.40.7 (Romain, 7 déc 11 h 35: « la flèche bleue n'est pas sélectionnable »):
        # a wider grip (10 px around it, a little past its tip, 6 px off the point)
        for a, tip, _ in axes:
            far = (sc[0] + (tip[0] - sc[0]) * 1.2, sc[1] + (tip[1] - sc[1]) * 1.2)
            d = _seg_dist(ev.screen, sc, far)
            if geo.dist(ev.screen, sc) > 6.0 and d <= 10.0 and (best is None or d < best[0]):
                best = (d, a)
        return None if best is None else best[1]

    def _gizmo_press(self, ev):
        a = self._gizmo_hit(ev)
        if a is None:
            return False
        i = self._gizmo_point()
        gz = self._gizmo_axes(ev.project, getattr(ev, "project3", None)) or getattr(self, "_gizmo_last", None)
        if gz is None or i is None:
            return False
        sc, axes = gz
        tip, ppu = next((t, q) for k, t, q in axes if k == a)
        L = geo.dist(sc, tip) or 1.0
        self._press_before = (copy.deepcopy(self.pending), self.editing)
        self.gesture = {"mode": "axis", "axis": a, "index": i, "origin": self.pending.points[i],
                        "press": ev.screen, "dir": ((tip[0] - sc[0]) / L, (tip[1] - sc[1]) / L),
                        "ppu": ppu, "dragging": False, "h0": self.point_height(i)}
        self.message = "Move along %s" % AXIS_NAMES[a]
        self._changed()
        return True

    def on_press(self, ev):
        self.message = ""
        self.gesture = None
        self._project = ev.project
        self._project3 = getattr(ev, "project3", None)
        if not ev.ctrl and not ev.shift and self._gizmo_press(ev):
            return          # v0.40.7: left or middle button on an arrow
        if not ev.middle and not ev.ctrl and not ev.shift:
            # v0.37.0 (Romain, 21 h 32: « Les draw doivent être selectionnable en
            # click dessus (comme ds outliner) / Aussi auto edit mode après creation »)
            if (self.editing is not None and self.tube_edit is None and self.pending is not None
                    and self._away_from_edit(ev)):
                # a click away from the drawing being edited: it is saved (if it
                # changed) and the click starts the next drawing
                self.on_key(VALIDATE)
                if self.editing is None:
                    self._press_after_save(ev)
                return
            # v0.41.8 (Romain, 7 déc 15 h 45: « il n'arrive pas à enchaîner une nouvelle
            # curve quand je veux reprendre une zone en mitoyen d'une existante » ;
            # relevé 1547 : le clic sur la courbe voisine l'ouvrait en édition) : with a
            # tool lit (WZX, drawing), a click on a saved drawing starts the new one
            # there, snapped to its point; it is edited only when no tool is lit
            armed = self.settings.edit_after_draw and self.drawing
            if (self.pending is None and self.editing is None and self.tube_edit is None
                    and self.begin_edit is not None and self.tool != FILLET and not armed
                    and (self.tool != CLASSIC or self.classic.empty())):
                cid = self._pick_saved(ev)
                if cid is not None and self.begin_edit(cid):
                    if not (self.settings.edit_after_draw and not self.drawing and self.pending is not None
                            and self.resolve_pending_near(ev)):
                        return
                    # v0.40.6 (Romain, 7 déc 10 h 58: « dès que je vais sur une Draw ou un
                    # de ses points, possibilité de le prendre et direct edit »): the
                    # press that opened it grabs the point under it, in one go
        if (self.settings.edit_after_draw and not self.drawing and self.pending is None
                and self.tool in self.DRAW_KINDS):
            # v0.40.3: edit mode, nothing under the click: nothing is drawn
            self._changed()
            return
        if ev.middle and not ev.shift and self.pending is None and self.tool in (CLASSIC, BEVEL_PATH) \
                and (self.tool != CLASSIC or self.classic.empty()):
            return self._middle_press(ev)
        if self.tool == CLASSIC:
            return self._classic_press(ev)
        if self.tool == BEVEL_PATH:
            return self._bevel_press(ev)
        if self.tool == TUBE_PATH:
            return self._tube_press(ev)
        s = self.settings
        p = self.pending
        self._press_before = (copy.deepcopy(p), self.editing)
        if ev.middle:
            # Bouton du milieu : Maj + milieu = segments ; sans Maj (v0.29.0) :
            # déplacer un point, ou le rayon du bevel. Alt + milieu reste la
            # caméra de Maya, qui ne nous parvient pas.
            if not ev.shift:
                return self._middle_press(ev)
            if p is not None and p.segmentable():
                self.gesture = {"mode": "segments", "x0": ev.screen[0], "n0": p.segments}
                self._changed()
            elif p is not None and p.kind == RECT and len(p.points) == 2:
                self._warn("Round a corner first (sand handle), then Shift + middle drag for its segments")
            elif p is not None and p.kind in (CIRCLE, SEGMENT):
                self._warn("Place the second point first, then Shift + middle drag for the segments")
            else:
                self._warn("Shift + middle drag sets the segments of a shape already drawn")
            return
        if ev.world is None:
            self._warn("The cursor is not over the drawing surface")
            return
        if (p is not None and p.kind == FREEHAND and p.ctrl is not None and (ev.ctrl or ev.shift)
                and self._freehand_modifier_press(ev)):
            return
        if (p is not None and p.kind == CURVE and p.mode == "pen" and ev.ctrl and not ev.shift
                and not self._replaying and self._pen_round_seg_press(ev)):
            return
        if p is not None and p.kind == CURVE and ev.ctrl and not ev.shift and self._curve_ctrl_press(ev):
            return
        if p is not None and p.kind == CURVE and p.mode == "pen" and not self._replaying:
            # v0.39.6 (Romain, 7 déc 8 h 42): Pen, Shift + drag on a point rounds it;
            # Ctrl + drag sets the segments (a Ctrl click still places a point
            # without snapping)
            # v0.41.7 (Romain, 7 déc 15 h 42): Shift + drag on the radius point of a
            # rounded point = its segments; Shift + click on the line = a new point
            if ev.shift and not ev.ctrl and self._pen_round_seg_press(ev):
                return
            if ev.shift and not ev.ctrl and self._pen_round_press(ev):
                return
            if ev.shift and not ev.ctrl and self._pen_insert_press(ev):
                return
            if ev.ctrl and not ev.shift and p.segmentable():
                self.gesture = {"mode": "ctrl_seg", "x0": ev.screen[0], "press": ev.screen,
                                "n0": p.segments, "key": "ctrl", "press_ev": ev}
                self._changed()
                return
        if self.tool == FILLET and p is None:
            self._press_fillet(ev)
            return
        if p is None and self.fit_active():
            had_a = self.fit_a is not None
            if self._press_fit(ev):
                return
            if self.tool == BEVEL and (had_a or self.fit_a is not None):
                return      # side A kept, or side B refused: the message says what to click
            # v0.30.0 (Romain, 15 h 09: « Le cercle ne marche pas en scan mode ou Flat
            # Plane »): no round shape / flat side under the click, the shape is
            # drawn by hand from it, as on the ground.
            why = self.message
            self.fit_a = None
            self.message = ""
            note = "%s by hand (%s)" % (LABELS[self.tool], why.split(": ", 1)[-1]) if why else ""
        else:
            note = ""
        t = self.resolve(ev)
        if t is None:
            return
        self.hover = t
        if t.kind == "pending":
            self.gesture = {"mode": "grab", "index": t.ref, "press": ev.screen,
                            "dragging": False, "origin": list(p.points),
                            "ctrl": _copy(p.ctrl), "bent": p.bent,
                            "refs": dict(p.refs), "anchor": t.pos}
            self._changed()
            return
        if p is None and self.tool == CURVE and (s.curve_mode == "lazy"
                                                  or (s.curve_auto and s.curve_mode == "points")):
            # v0.37.0: Draw Curve, Auto Path: a stroke (a click alone: a point)
            # v0.39.0: Lazy Stroke: the stroke is the pen on its rope behind the mouse
            start = self._snap_existing(ev) or Target(ev.world, "free")
            p = self.pending = Pending(FREEHAND, [start.pos])
            if start.kind == "point":
                p.refs["start"] = start.ref
            self.gesture = {"mode": "stroke", "raw": [start.pos], "screen": [ev.screen],
                            "press": ev.screen, "to_curve": True, "start": start}
            if s.curve_mode == "lazy":
                self.gesture.update({"lazy": True, "pen_w": tuple(start.pos), "pen_s": ev.screen,
                                     "mouse": [ev.world], "rope": None})
        elif p is None and self.tool == FREEHAND:
            start = self._snap_existing(ev) or Target(ev.world, "free")
            p = self.pending = Pending(FREEHAND, [start.pos])
            if start.kind == "point":
                p.refs["start"] = start.ref
            self.gesture = {"mode": "stroke", "raw": [start.pos], "screen": [ev.screen],
                            "press": ev.screen}
        elif p is None:
            p = self.pending = Pending(self.tool, [t.pos], segments=(
                s.circle_segments if self.tool == CIRCLE else s.rect_segments if self.tool == RECT
                else 4 if self.tool == BEVEL
                else s.arc_segments if self.tool in (ARC, CURVE) else s.curve_min))
            if self.tool == CURVE:
                p.mode = s.curve_mode
            if self.tool == CIRCLE and s.circle_from in ("edge", "corner"):
                p.edge = t.pos
                p.corner = s.circle_from == "corner"
                p.edge_ref = t.ref if (t.kind == "point" and not p.corner) else None
            elif t.kind == "point":
                p.refs[0] = t.ref
            self.gesture = {"mode": "place", "index": 0, "first": True,
                            "press": ev.screen, "dragging": False}
        elif p.needs_more() and p.kind != FREEHAND and self._edit_only():
            # v0.40.3 (Romain, 7 déc 9 h 55: « en mode edit ne pas reproposer de la
            # continuer [...] il faut reprendre le tool Pen pour ça »): no new point
            self._press_before = None
            self._changed()
            return
        elif p.needs_more() and p.kind != FREEHAND:
            p.points.append(t.pos)
            if t.kind == "point":
                p.refs[len(p.points) - 1] = t.ref
            p.sync()
            self._edge_circle(p, t)
            self.gesture = {"mode": "place", "index": len(p.points) - 1, "first": False,
                            "press": ev.screen, "dragging": False}
        elif p.kind == SEGMENT and self.editing is None:
            if not self._chain_segment(t, ev):
                return
        else:
            self._warn("%s ready: W to validate, Esc to cancel" % LABELS[p.kind])
            return
        if note and not self.message:
            self.message = note
        g = self.gesture
        if p.kind == CURVE and g is not None and g["mode"] == "place":
            # Draw Curve: dragging after the click pulls the handles of the new
            # point (a curve through it); Shift: the span to it is straight.
            # v0.39.0: Rounded Polyline and Tangent Arcs have no handles: the
            # drag moves the point (the first point of Tangent Arcs: its direction).
            i = g["index"]
            g["pen"] = p.mode in ("points", "pen", "lazy") or (p.mode == "arcs" and i == 0)
            g["first"] = False
            if ev.shift and i > 0:
                p.straight.add(i)
                if p.mode == "arcs" and i >= 2:
                    # straight AND tangent: the point goes on the line the curve leaves along
                    a, d = p.points[i - 1], p.arc_dir_at(i - 1)
                    q = p.points[i]
                    t = max((q[0] - a[0]) * d[0] + (q[1] - a[1]) * d[1], 10.0 * s.min_length)
                    p.points[i] = (a[0] + d[0] * t, a[1] + d[1] * t)
                    p.refs.pop(i, None)
            self.message = "Draw Curve: %d point%s%s" % (
                len(p.points), "s" if len(p.points) > 1 else "",
                ", straight to this one" if i in p.straight else "")
        self._changed()

    # ------------------------------------------------------------ bouton du milieu (v0.29.0)
    def _grab_under(self, ev, radius=None):
        """Ref of the drawing in progress under the cursor: a point or a handle,
        else (curves) a point of the line, or None."""
        p = self.pending
        radius = radius or self.settings.snap_px
        best = None
        for ref, pos in p.grab_points():
            sc = ev.project(pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= radius and (best is None or d < best[0] - 1e-6):
                best = (d, ref)
        if best is not None:
            return best[1]
        if p.editable_curve():
            hit = p.curve_hit(ev.project, ev.screen, radius)
            if hit is not None:
                return ("curve", hit[2], hit[3])
        return None

    def _start_grab(self, ref, ev, autosave=False):
        p = self.pending
        self.gesture = {"mode": "grab", "index": ref, "press": ev.screen, "dragging": False,
                        "origin": list(p.points), "ctrl": _copy(p.ctrl), "bent": p.bent,
                        "refs": dict(p.refs), "autosave": autosave, "tangents": copy.deepcopy(p.tangents),
                        "anchor": p.ref_pos(ref) if isinstance(ref, tuple) else p.points[ref]}

    def _middle_press(self, ev):
        """Romain, 6 déc 2026 15 h 02 : « MMB déplace des points d'une courbe, même
        déjà posée et validée » et « MMB + drag permet de set le radius du bevel ».
        Middle drag on a point of the drawing in progress moves it; on a Bevel or a
        rectangle elsewhere, sets the radius; on a point of a validated line, moves
        it and saves at the release (its mesh follows), whatever the tool."""
        p = self.pending
        if ev.world is None or ev.project is None:
            return
        if p is not None:
            ref = self._grab_under(ev)
            if ref is not None:
                self._start_grab(ref, ev)
                self._changed()
                return
            if ((p.kind == BEVEL and len(p.points) == 3) or (p.kind == RECT and len(p.points) == 2)
                    or (p.kind == CURVE and p.mode == "rounded" and len(p.points) >= 3)):
                c = p.points[1] if p.kind in (BEVEL, CURVE) else p.points[0]
                a, b = ev.project(c), ev.project((c[0] + 1.0, c[1]))
                ppu = geo.dist(a, b) if (a is not None and b is not None) else 0.0
                self.gesture = {"mode": "radius", "x0": ev.screen[0], "r0": p.bevel_radius(),
                                "ppu": ppu or 20.0}
                self.message = "Bevel radius: drag right to round more, left for less"
                self._changed()
                return
            self._warn("Middle drag: on a point to move it")
            return
        best = None
        for snap in self._snaps():
            sc = ev.project(snap.pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= 1.5 * self.settings.snap_px and (best is None or d < best[0]):
                best = (d, snap.comp_id)
        if best is None or self.begin_edit is None:
            return
        if not self.begin_edit(best[1]) or self.pending is None:
            return
        ref = self._grab_under(ev, 1.5 * self.settings.snap_px)
        if ref is None or (isinstance(ref, tuple) and ref[0] == "move"):
            self.pending = None
            self._end_edit()
            self._warn("Middle drag: press on a point of the line to move it")
            return
        self._press_before = None     # one Maya undo step, not a drawing step
        self._start_grab(ref, ev, autosave=True)
        self.message = "Middle drag: move the point, release to save"
        self._changed()

    def _pen_insert_hit(self, ev):
        """v0.41.7 (Romain, 7 déc 15 h 42: « Shift + clic sur une curve ajoute un
        point, un + sur le curseur et un aperçu avant le clic »): where Shift +
        click adds a point to the Pen in progress or in edit: (index of the new
        point, its place, its handle) on the line under the cursor, not on one of
        its points; or None."""
        p = self.pending
        if (p is None or p.kind != CURVE or p.mode != "pen" or len(p.points) < 2
                or ev is None or ev.project is None):
            return None
        snap = self.settings.snap_px
        for _ref, pos in p.grab_points():
            sc = ev.project(pos)
            if sc is not None and geo.dist(sc, ev.screen) <= snap:
                return None          # on a point or a handle: not on the line
        marks = []
        saved = p.fillets
        p.fillets = {}
        try:
            line = p._curve_polyline(marks)
        finally:
            p.fillets = saved
        if p.closed:
            line = line + [line[0]]
            marks = marks + [len(line) - 1]
        best = None
        scr = [ev.project(q) for q in line]
        for j in range(len(line) - 1):
            a, b = scr[j], scr[j + 1]
            if a is None or b is None:
                continue
            ab = (b[0] - a[0], b[1] - a[1])
            L2 = ab[0] ** 2 + ab[1] ** 2
            t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((ev.screen[0] - a[0]) * ab[0]
                                                           + (ev.screen[1] - a[1]) * ab[1]) / L2))
            d = geo.dist(ev.screen, (a[0] + ab[0] * t, a[1] + ab[1] * t))
            if d <= snap and (best is None or d < best[0]):
                best = (d, j, t)
        if best is None:
            return None
        _, j, t = best
        q0, q1 = line[j], line[j + 1]
        q = (q0[0] + (q1[0] - q0[0]) * t, q0[1] + (q1[1] - q0[1]) * t)
        k = next(m for m in range(len(marks)) if marks[m] > j)       # the point after it
        tan = (0.0, 0.0)
        ka, kb = marks[k - 1], marks[k]
        from .surface import _straight2d
        if not _straight2d(line[ka:kb + 1]):
            # a point on a curved span keeps the curve: its handle along the line
            lead = sum(geo.dist(line[i], line[i + 1]) for i in range(ka, j)) + geo.dist(q0, q)
            rest = sum(geo.dist(line[i], line[i + 1]) for i in range(j + 1, kb)) + geo.dist(q, q1)
            dx, dy = q1[0] - q0[0], q1[1] - q0[1]
            ln = math.hypot(dx, dy)
            if ln > 1e-12:
                h = min(lead, rest) / 3.0
                tan = (dx / ln * h, dy / ln * h)
        return k, q, tan

    def _pen_insert_press(self, ev):
        hit = self._pen_insert_hit(ev)
        if hit is None:
            return False
        k, q, tan = hit
        p = self.pending
        p.curve_insert(k, q, tan)
        lf = self._lifter()
        try:
            self._anchor_derived(p)
        except Exception:  # noqa: BLE001
            pass
        if lf is not None and getattr(ev.world, "p3", None) is not None and lf.anchor(q) is None:
            lf.remember(q, ev.world.p3, ev.world.n)
        self.point_sel = k if k < len(p.points) else None
        self.gesture = None
        self.message = "Point added: %d points" % len(p.points)
        self._push_undo()
        self._changed()
        return True

    def _pen_round_seg_press(self, ev):
        """v0.40.1: Ctrl + drag on the handle of a rounded Pen point sets the
        segments of its arc (v0.41.7: Shift + drag too). False when no such
        handle is under the cursor."""
        p = self.pending
        best = None
        for ref, pos in p.grab_points():
            if not (isinstance(ref, tuple) and ref[0] == "prad"):
                continue
            sc = ev.project(pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0]):
                best = (d, ref[1])
        if best is None:
            return False
        i = best[1]
        self.gesture = {"mode": "prad_seg", "index": i, "x0": ev.screen[0], "press": ev.screen,
                        "n0": p.pen_round_segments(i)}
        self.message = "Pen: drag left / right for the segments of this rounded point"
        self._changed()
        return True

    def _pen_round_press(self, ev):
        """v0.39.6: Shift + press on a point of a Pen (not an end of an open one):
        the drag rounds it. False when no such point is under the cursor."""
        p = self.pending
        best = None
        for ref, pos in p.grab_points():
            if not isinstance(ref, int):
                continue
            sc = ev.project(pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0] - 1e-6):
                best = (d, ref)
        if best is None:
            return False
        i = best[1]
        if p.pen_fillet_max(i) <= 0:
            self._warn("This point cannot be rounded (an end, or a flat point)")
            return True
        if (any(abs(c) > 1e-12 for c in p.tangents.get(i, (0.0, 0.0))) or i in p.tin) and i not in p.fillets:
            # v0.40.4 (Romain, 7 déc 9 h 57: « le Fillet point ne marche pas si c'est
            # un point avec déjà un Bézier [...] il réinitialise le point sans
            # poignées »): a smooth point becomes a corner first, then it rounds
            p.tangents[i] = (0.0, 0.0)
            p.tin.pop(i, None)
        self.gesture = {"mode": "pen_round", "index": i, "r0": p.fillets.get(i, 0.0),
                        "d0": geo.dist(ev.world, p.points[i]) if ev.world is not None else 0.0,
                        "dragging": False, "press": ev.screen}
        self.message = "Pen: drag to round this point"
        self._changed()
        return True

    def _curve_ctrl_press(self, ev):
        """Draw Curve, Ctrl + click: on a point, removes it; on a handle, gives the
        point its automatic handles back. False when nothing is under the cursor."""
        p = self.pending
        best = None
        for ref, pos in p.grab_points():
            sc = ev.project(pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0] - 1e-6):
                best = (d, ref)
        if best is None:
            return False
        ref = best[1]
        if isinstance(ref, tuple) and ref[0] == "t" and p.mode == "pen":
            # v0.39.0 Pen: Ctrl + drag a handle breaks it (that side alone);
            # Ctrl + click: the point smooth and automatic again (at the release)
            self._start_grab(ref, ev)
            self.gesture["break"] = True
            self.message = "Pen: drag to move this handle alone (broken tangent)"
            self._changed()
            return True
        if isinstance(ref, tuple) and ref[0] == "t":
            p.tangents.pop(ref[1], None)
            p.tin.pop(ref[1], None)
            self.message = "Draw Curve: automatic handles again on this point"
        elif isinstance(ref, tuple):
            return False
        elif len(p.points) <= 2:
            self._warn("A curve keeps two points at least: Esc cancels it")
            return True
        else:
            p.curve_remove(ref)
            self.message = "Point removed: %d left" % len(p.points)
        self._changed()
        return True

    def _chain_segment(self, t, ev):
        """Segment placed and a click elsewhere (v0.19, Romain: segments chain):
        it is validated and the next one starts at its end, joined to it, and
        ends at the click. W ends the chain, Esc drops only the last one."""
        self._press_before = None      # the previous segment is validated: not an undo step
        p = self.pending
        ok, reason = p.check(self.settings.min_length)
        if not ok:
            self._warn(reason)
            return False
        if geo.dist(p.points[1], t.pos) < self.settings.min_length:
            self._warn("Point on top of the end of the segment")
            return False
        data = self.export(p)
        comp_id = self.scene.create(data)
        nxt = self.pending = Pending(SEGMENT, [p.points[1]], segments=self.settings.curve_min)
        if comp_id is not None:
            nxt.refs[0] = (comp_id, len(data["points"]) - 1)
        nxt.points.append(t.pos)
        if t.kind == "point":
            nxt.refs[1] = t.ref
        nxt.sync()
        self.gesture = {"mode": "place", "index": 1, "first": False,
                        "press": ev.screen, "dragging": False}
        self.message = "%s validated, the next one goes on from its end (W ends, Esc drops it)" % self.label(SEGMENT)
        return True

    def on_move(self, ev):
        if self.tool == CLASSIC:
            return self._classic_move(ev)
        if self.tool == BEVEL_PATH:
            return self._bevel_move(ev)
        if self.tool == TUBE_PATH:
            return self._tube_move(ev)
        s = self.settings
        g = self.gesture
        p = self.pending
        self._project = ev.project
        self._project3 = getattr(ev, "project3", None)
        self._gizmo_hover = self._gizmo_hit(ev) if g is None else None
        if g is not None and g["mode"] == "axis":
            if p is not None and g["index"] < len(p.points):
                dx, dy = ev.screen[0] - g["press"][0], ev.screen[1] - g["press"][1]
                t = (dx * g["dir"][0] + dy * g["dir"][1]) / max(g["ppu"], 1e-12)
                if abs(dx) + abs(dy) >= s.drag_px:
                    g["dragging"] = True
                o = g["origin"]
                if g["axis"] == 2:
                    # v0.40.3: up / down, off the ground; v0.40.6 on the scan: its offset
                    h = g.get("h0", 0.0) + t
                    if self.offset_on():
                        lf = self._lifter()
                        h = max(h, -float(getattr(lf, "offset", 0.0) or 0.0))     # never into the scan
                    self.set_point_height(g["index"], h)
                    self.message = "%s %s" % ("Offset" if self.offset_on() else "Height",
                                              self._fmt(self.point_height(g["index"])
                                                        + (float(getattr(self._lifter(), "offset", 0.0) or 0.0)
                                                           if self.offset_on() else 0.0)))
                else:
                    pos = (o[0] + t, o[1]) if g["axis"] == 0 else (o[0], o[1] + t)
                    if p.kind == CIRCLE and g["index"] == 0 and len(p.points) == 2:
                        # the centre carries the circle (as its plain grab)
                        r = p.points[1]
                        p.points[1] = (r[0] + pos[0] - p.points[0][0], r[1] + pos[1] - p.points[0][1])
                        p.refs.pop(1, None)
                    self._set_point(g["index"], Target(pos, "free"))
                    p.sync()
                    self.message = "Moved %s along %s" % (self._fmt(abs(t)), AXIS_NAMES[g["axis"]])
            self._changed()
            return
        self.cursor_world = ev.world      # v0.30.4: None off the scan (no snaps shown then)
        if ev.shift != self.shift_held:
            self.shift_held = ev.shift
        self._insert_hover = None
        if ev.shift and not ev.ctrl and g is None and p is not None and p.kind == CURVE:
            try:
                self._insert_hover = self._pen_insert_hit(ev)
            except Exception:  # noqa: BLE001 - no preview then
                self._insert_hover = None
        if g is not None and g["mode"] == "ctrl_seg":
            if abs(ev.screen[0] - g["press"][0]) + abs(ev.screen[1] - g["press"][1]) >= s.drag_px:
                g["mode"] = "segments"      # v0.39.6: Ctrl + drag = segments (Pen)
            else:
                return
        if g is not None and g["mode"] == "prad_seg":
            if p is not None:
                i = g["index"]
                n = max(1, min(24, g["n0"] + int(round((ev.screen[0] - g["x0"]) / s.px_per_segment))))
                p.fillet_segs[i] = n
                self.message = "Pen: rounded point, %d segment%s" % (n, "s" * (n > 1))
            self._changed()
            return
        if g is not None and g["mode"] == "pen_round":
            i = g["index"]
            if ev.world is not None and p is not None and i < len(p.points):
                g["dragging"] = True
                r = max(0.0, g["r0"] + geo.dist(ev.world, p.points[i]) - g["d0"])
                top = p.pen_fillet_max(i)
                r = min(r, top)
                p.fillets[i] = r
                self.message = "Pen: point radius %s%s" % (self._fmt(r), "  (its maximum)" if r >= top - 1e-9 else "")
            self._changed()
            return
        if g is not None and g["mode"] == "segments":
            # Le compteur suit la souris (pas d'accroche pendant ce geste).
            self.hover = Target(ev.world, "free") if ev.world is not None else self.hover
            if not (ev.ctrl if g.get("key") == "ctrl" else ev.shift):
                self.gesture = None  # relâcher Maj conserve la valeur
            else:
                lo, hi = self._seg_range(p.kind)
                dx = ev.screen[0] - g["x0"]
                raw = g["n0"] + int(dx / s.px_per_segment)
                n = geo.clamp(raw, lo, hi)
                if raw != n:
                    # Butée : on recale l'origine pour que le retour soit immédiat.
                    g["x0"] = ev.screen[0] - (n - g["n0"]) * s.px_per_segment
                p.segments = n
                if p.kind == CIRCLE:
                    s.circle_segments = n
            self._changed()
            return
        if g is not None and g["mode"] == "fillet":
            self.hover = Target(ev.world, "free") if ev.world is not None else self.hover
            if not g["dragging"] and geo.dist(ev.screen, g["press"]) > s.drag_px:
                g["dragging"] = True
            if g["dragging"] and ev.world is not None:
                world = ev.world
                sc = ev.project(self._fillet_corner_pos(g)) if ev.project else None
                if sc is not None and geo.dist(sc, ev.screen) <= s.drag_px:
                    world = self._fillet_corner_pos(g)   # revenu sur le coin : coin vif
                self._drag_fillet(g, world)
            self._changed()
            return
        if g is not None and g["mode"] == "radius":
            r = max(0.0, g["r0"] + (ev.screen[0] - g["x0"]) / g["ppu"])
            p.bevel = r
            p.bevel = p.bevel_radius()          # clamped to what the corner allows
            if p.kind == CURVE:
                s.round_radius = p.bevel
                p.fillets = {}                  # v0.39.2: the middle drag, every corner
            if p.kind == BEVEL and p.segments < 2 and p.bevel > 0:
                p.segments = max(p.segments, 4)
            self.hover = Target(ev.world, "free") if ev.world is not None else self.hover
            self._changed()
            return
        if g is not None and g["mode"] == "stroke" and g.get("lazy"):
            if ev.world is not None:
                self._lazy_move(g, ev)
            self.hover = Target(ev.world, "free") if ev.world is not None else None
            self._changed()
            return
        if g is not None and g["mode"] == "stroke":
            if ev.world is not None and geo.dist(ev.screen, g["screen"][-1]) >= s.stroke_step_px:
                g["raw"].append(ev.world)
                g["screen"].append(ev.screen)
            self.hover = Target(ev.world, "free") if ev.world is not None else None
            self._changed()
            return

        if g is None and p is None and self.tool == FILLET:
            self.fillet_hover = self._corner_under(ev)
            self.hover = Target(ev.world, "free") if ev.world is not None else None
            self._changed()
            return
        self.fillet_hover = None
        in_gesture = g is not None
        t = self.resolve(ev, include_pending=not in_gesture)
        if t is not None:
            self.hover = t
        if not in_gesture or t is None:
            self._changed()
            return

        if g["mode"] == "place" and g.get("pen"):
            # v0.41.5 (Romain, 7 déc 14 h 46: « quand on pose un point avec un très
            # léger glissé ça fait un petit bézier, éviter ça, il faut que ça fasse
            # un Linear » ; relevé : poignée de 0,16 cm, 4 px, sur des tronçons de
            # 15 cm): a Pen handle is born past pen_handle_px from the press; nearer
            # (the hand slipped, or came back) the point is a corner.
            pen = p.mode == "pen"
            far = geo.dist(ev.screen, g["press"]) > (max(s.drag_px, s.pen_handle_px) if pen else s.drag_px)
            if not g["dragging"] and far:
                g["dragging"] = True
            if g["dragging"] and ev.world is not None:
                i = g["index"]
                a = p.points[i]
                p.tangents[i] = (ev.world[0] - a[0], ev.world[1] - a[1]) if far or not pen else (0.0, 0.0)
                self.hover = Target(ev.world, "free")
            self._changed()
            return
        if not g["dragging"] and geo.dist(ev.screen, g["press"]) > s.drag_px:
            g["dragging"] = True
            if g["mode"] == "place" and g["first"] and p.needs_more():
                # Cliquer-glisser : le second point naît et suit le curseur.
                p.points.append(t.pos)
                g["index"] = len(p.points) - 1
                g["first"] = False
        if g["dragging"]:
            if g["mode"] == "place" and not g["first"]:
                self._set_point(g["index"], t)
                p.sync()
                self._edge_circle(p, t)
            elif g["mode"] == "grab":
                ref = g["index"]
                if ref == ("move", 0):
                    # The centre handle moves the whole shape; its joins to other
                    # drawings are let go (they stay where they are).
                    a = g["anchor"]
                    p.move_from(g["origin"], g["ctrl"], (t.pos[0] - a[0], t.pos[1] - a[1]))
                    p.refs = {}
                elif isinstance(ref, tuple) and ref[0] in ("cut", "edge") and p.bevel_edit is not None:
                    self._bevel_handle_drag(p, ref, ev.world, ev.shift)
                elif isinstance(ref, tuple) and ref[0] == "mid" and p.kind == CURVE:
                    # v0.39.2 Round: the handle on the curve moves its corner
                    k = ref[1]
                    o, a = g["origin"][k], g["anchor"]
                    p.points[k] = (o[0] + t.pos[0] - a[0], o[1] + t.pos[1] - a[1])
                    p.refs.pop(k, None)
                elif isinstance(ref, tuple) and ref[0] == "prad" and p.kind == CURVE:
                    # v0.40.1 Pen: the handle of a rounded point sets its radius
                    # (away from the point: rounder), one for one with the hand
                    k = ref[1]
                    gr = p.pen_round_grip(k)
                    if gr is not None:
                        _, wdir, per = gr
                        top = p.pen_fillet_max(k)
                        r0 = g.setdefault("r0", min(p.fillets.get(k, 0.0), top))
                        hw = self._handle_world(p, ref, ev)
                        a = g["anchor"]
                        dd = (hw[0] - a[0]) * wdir[0] + (hw[1] - a[1]) * wdir[1]
                        r = max(0.0, min(top, r0 + dd / max(per, 0.05)))
                        p.fillets[k] = max(r, 1e-6)    # 0 at release: sharp again
                        g["prad_r"] = r
                        self.message = "Pen: point radius %s%s" % (
                            self._fmt(r), "  (its maximum)" if r >= top - 1e-9 else "")
                elif isinstance(ref, tuple) and ref[0] == "rad" and p.kind == CURVE:
                    # v0.39.2 Round: the corner itself, away from the curve, sets its
                    # radius (toward the curve: rounder); Shift: every corner
                    k = ref[1]
                    fr = p._round_frame(k)
                    if fr is not None:
                        c, u, theta, _ = fr
                        r0 = g.setdefault("r0", p.corner_radius(k))
                        hw = self._handle_world(p, ref, ev)     # v0.39.4: in the air, under the mouse
                        a = g["anchor"]
                        dd = (hw[0] - a[0]) * u[0] + (hw[1] - a[1]) * u[1]
                        # v0.39.3 (PC test: 30 px took a corner to its maximum):
                        # the radius follows the hand one for one
                        r = max(0.0, min(fr[3], r0 + dd))
                        if ev.shift:
                            p.bevel, p.fillets = r, {}
                        else:
                            p.fillets[k] = r
                        s.round_radius = r
                        self.message = "%s radius %s%s" % (
                            "Every corner:" if ev.shift else "Corner", self._fmt(r),
                            "  (its maximum)" if r >= fr[3] - 1e-9 else "")
                elif isinstance(ref, tuple) and ref[0] == "bevel":
                    p.set_bevel_from(ev.world)
                    if p.kind == CURVE:
                        s.round_radius = p.bevel         # v0.39.0: the next Rounded Polyline too
                elif isinstance(ref, tuple) and ref[0] == "t":
                    # Draw Curve handle: both sides of the point move together (smooth).
                    # v0.39.0 Pen: a broken one (Ctrl + drag) moves alone.
                    i = ref[1]
                    a = p.points[i]
                    hw = self._handle_world(p, ref, ev)     # v0.39.4: in the air, under the mouse
                    d = (hw[0] - a[0], hw[1] - a[1])
                    if g.get("break") or i in p.tin:
                        if i not in p.tin:
                            p.tin[i] = p.tangent(i)
                        if ref[2] > 0:
                            p.tangents[i] = d
                        else:
                            p.tin[i] = (-d[0], -d[1])
                    else:
                        p.tangents[i] = d if ref[2] > 0 else (-d[0], -d[1])
                elif isinstance(ref, tuple):
                    self._grab_curve(ref, t, ev, g)
                else:
                    t = self._raised_target(p, ref, ev, t)
                    if p.kind == CIRCLE and ref == 0:
                        # Saisir le centre déplace tout le cercle (rayon et phase gardés).
                        o = g["origin"]
                        d = (t.pos[0] - o[0][0], t.pos[1] - o[0][1])
                        p.points[1] = (o[1][0] + d[0], o[1][1] + d[1])
                        p.refs.pop(1, None)
                    self._set_point(ref, t)
        self._changed()

    # ------------------------------------------------------------ outil Bevel point
    def _corner_under(self, ev):
        """Point of a validated drawing under the cursor (Bevel point hover), or None."""
        if ev.world is None or ev.project is None:
            return None
        best = None
        for snap in self._snaps():
            sc = ev.project(snap.pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0]):
                best = (d, snap.pos)
        return best[1] if best else None

    def _press_fillet(self, ev):
        """Presse sur un coin d'un dessin validé : il passe en édition le temps
        du geste, glisser règle le rayon, relâcher enregistre."""
        if ev.world is None or ev.project is None:
            return
        best = None
        for snap in self._snaps():
            sc = ev.project(snap.pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0]):
                best = (d, snap)
        if best is None:
            self._warn("Bevel point: press on a corner of a polyline, path or rectangle, then drag")
            return
        snap = best[1]
        if self.begin_edit is None or not self.begin_edit(snap.comp_id):
            if self.pending is None and not self.message:
                self._warn("This drawing cannot be edited here")
            return
        p = self.pending
        index = None
        if p.kind == BEVEL:
            index = "bevel"
        elif p.kind == RECT and len(p.points) == 2:
            # One corner only: the one nearest to the pressed point.
            cs = p.corner_points()
            index = min(range(4), key=lambda k: geo.dist(cs[k], snap.pos))
        elif p.kind == TRACE and len(p.points) >= 3:
            # Le coin d'origine le plus proche du point visé (un point d'un bevel
            # déjà fait renvoie à son coin).
            i = min(range(len(p.points)), key=lambda k: geo.dist(p.points[k], snap.pos))
            if p.closed or 0 < i < len(p.points) - 1:
                index = i
        if index is None:
            kind = p.kind
            self.pending = None
            self._end_edit()
            self.tool = FILLET
            if kind == TRACE:
                self._warn("Bevel point: this point is the end of a line, not a corner")
            elif kind == SEGMENT:
                self._warn("Bevel point: join the segments with \"Make path\" first, "
                           "then round the corner of the path")
            else:
                self._warn("Bevel point: only on a corner of a polyline, path, bevel or rectangle")
            return
        # Après l'édition d'un clic, on revient à l'outil Bevel point.
        self._before_edit = (FILLET, self._before_edit[1] if self._before_edit else self.guide)
        if p.kind == TRACE:
            p.fillet_segments = self.settings.fillet_segments
        elif p.bevel <= 0 and not p.fillets:
            p.segments = self.settings.fillet_segments
        self.gesture = {"mode": "fillet", "index": index, "press": ev.screen, "dragging": False,
                        "bevel": p.bevel, "fillets": dict(p.fillets)}
        self.message = ""
        self._changed()

    def _fillet_corner_pos(self, g):
        p = self.pending
        if g["index"] == "bevel":
            return p.points[1]
        return p.corner_points()[g["index"]]

    def _drag_fillet(self, g, world):
        """Le retrait du bevel le long des côtés vaut la distance coin-curseur."""
        p = self.pending
        d = geo.dist(self._fillet_corner_pos(g), world)
        if g["index"] == "bevel":
            theta = p._corner_frame()[2]
            p.bevel = 0.0 if theta is None else min(d * math.tan(theta / 2.0), p._corner_frame()[3])
            return
        i = g["index"]
        pts = p.corner_points()
        n = len(pts)
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
        theta = geo.corner_angle(a, b, c)
        if theta is None or theta < 1e-3 or abs(theta - math.pi) < 1e-3:
            return
        retrait = min(d, min(geo.dist(a, b), geo.dist(b, c)) / 2.0)
        r = retrait * math.tan(theta / 2.0)
        if r <= 1e-9 and not (p.kind == RECT and p.bevel > 0):
            p.fillets.pop(i, None)
        else:
            p.fillets[i] = r      # a rectangle corner can also go back to sharp (0)

    def _fillet_radius(self, g):
        p = self.pending
        if g["index"] == "bevel":
            return p.bevel_radius()
        default = p.bevel_radius() if p.kind == RECT else 0.0
        return p.fillets.get(g["index"], default)

    def _finish_fillet(self, g):
        p = self.pending
        if not g["dragging"]:
            self.pending = None
            self._end_edit()
            self._warn("Bevel point: press on the corner and drag to set the radius")
            return
        r = self._fillet_radius(g)
        if self.on_key(VALIDATE):
            note = self.message.split(")", 1)[1] if ")" in self.message else ""
            self.message = ("Corner rounded, radius %s (Ctrl+Z to undo)" % self._fmt(r) if r > 0
                            else "Corner made sharp again (Ctrl+Z to undo)") + note
            self._changed()

    def _grab_curve(self, ref, t, ev, g):
        p = self.pending
        # Ancres : accroche normale ; poignées et milieux : libres (pas de saut de grille).
        pos = t.pos if ref[0] == "a" else ev.world
        p.bent = g["bent"]
        p.move_curve(ref, pos, g["ctrl"])
        if p.kind == SEGMENT and p.bent and p.segments < 2:
            # Bent: the drawn line follows the curve (1 segment stayed straight).
            p.segments = self.curve_segments()
        if ref[0] != "e":
            return
        if p.kind == SEGMENT:
            key = ref[1]
        else:
            key = "start" if ref[1] == 0 else "end"
        if t.kind == "point":
            p.refs[key] = t.ref
        else:
            p.refs.pop(key, None)

    def _finish_stroke(self, g, ev):
        s = self.settings
        p = self.pending
        raw, screen = g["raw"], g["screen"]
        end = None if g.get("lazy") else self._snap_existing(ev)
        if end is not None:
            raw = raw + [end.pos]
            screen = screen + [ev.screen]
            p.refs["end"] = end.ref
        screen_len = sum(geo.dist(screen[i], screen[i + 1]) for i in range(len(screen) - 1))
        world_len = sum(geo.dist(raw[i], raw[i + 1]) for i in range(len(raw) - 1))
        keep = g.get("keep")
        ctrl = None
        if screen_len >= 3 * s.drag_px and world_len >= s.min_length:
            ctrl = self._stroke_ctrl(raw, world_len / screen_len, auto=True if g.get("to_curve") else None,
                                     scale=self._lazy_scale() if g.get("lazy") else 1.0)
        if g.get("to_curve"):
            return self._stroke_to_curve(g, ctrl)
        if not ctrl:
            if keep is not None:
                # Shift + drag too short: the stroke stays as it was.
                p.ctrl, p.refs = g["before"]
                p._points_from_ctrl()
                self._warn("Too short to continue the stroke: it stays as it was")
                return
            self.pending = None
            self._warn("Stroke too short: press and drag to draw")
            return
        if keep is not None:
            ctrl = list(keep[:-1]) + list(ctrl)     # the new part starts on the point taken
        p.closed = False
        if end is None and self._stroke_loops(screen, ctrl):
            # v0.38.6 (PC test of 0.38.4: a Freehand stroke back on its start
            # stayed open): the stroke is a loop, its two ends one point.
            ctrl = list(ctrl)
            # v0.39.1 (PC test: a 148 deg kink where the loop closed): the join
            # point between the two controls beside it, the loop goes on smooth
            if "start" not in p.refs:
                a, b = ctrl[1], ctrl[-2]
                ctrl[0] = ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)
            ctrl[-1] = ctrl[0]
            p.closed = True
            p.refs.pop("end", None)
        p.ctrl = ctrl
        p._points_from_ctrl()
        self._anchor_from_stroke(list(p.points) + list(ctrl), raw)
        if s.freehand_auto:
            p.segments = self.curve_segments()
            n = len(ctrl) - 2
            self.message = "Stroke vectorized: %d points, %d control point%s between the two ends%s" % (
                len(ctrl), n, "s" if n > 1 else "", " (closed loop)" if p.closed else "")
        else:
            p.segments = self._kept_segments(ctrl)
            self.message = ("Stroke %s: %d points  ·  Ctrl+click a point: remove it  ·  "
                            "Shift + drag from a point: continue the stroke"
                            % ("closed" if p.closed else "continued" if keep is not None else "kept as drawn",
                               len(ctrl)))
        # v0.38.7 (PC test of 0.38.6: the saved Freehand line had 1 anchor, its
        # two ends, and was laid again from it, 0.19 cm off the stroke, a 148°
        # kink): each point of the saved line takes its place from the stroke.
        p.raw = list(raw)
        self._anchor_line(p.polyline()[0], raw)

    def _kept_segments(self, ctrl):
        """v0.38.6 (PC test of 0.38.4: the saved Freehand line, 64 segments,
        strayed 0.4 cm from the stroke drawn over it): two segments per span of
        the stroke, so the line saved is the one seen."""
        s = self.settings
        return geo.clamp(2 * (len(ctrl) - 1), self.curve_segments(), 4 * s.curve_max)

    def _stroke_loops(self, screen, ctrl, extra=0.0):
        """v0.38.6: the stroke ended back on its start (within 1.5 x snap_px on
        the screen, + the rope of a Lazy Stroke) after going round: a loop."""
        if len(screen) < 4 or len(ctrl) < 4:
            return False
        s = self.settings
        gap = geo.dist(screen[0], screen[-1])
        far = max(geo.dist(screen[0], q) for q in screen)
        return gap <= 1.5 * s.snap_px + extra and far >= 4.0 * s.snap_px + extra

    def _stroke_to_curve(self, g, ctrl):
        """v0.37.0: the stroke of Draw Curve + Auto Path made a Draw Curve (its
        control points); a click without a stroke places its first point."""
        p = self.pending
        refs = dict(p.refs)
        if not ctrl:
            start = g["start"]
            q = self.pending = Pending(CURVE, [start.pos], segments=self.settings.arc_segments)
            q.mode = self.settings.curve_mode
            if start.kind == "point":
                q.refs[0] = start.ref
            self.message = "Draw Curve: 1 point (drag a stroke for an Auto Path curve)"
            return
        # The fitted spline passes through its ends only: the Draw Curve gets
        # points ON it (the ends and the middle of each span), as many as controls
        n = sp.spans(ctrl)
        pts = ([tuple(ctrl[0])] + [tuple(sp.point(ctrl, j, 0.5)) for j in range(n)] + [tuple(ctrl[-1])]
               if n >= 1 else [tuple(c) for c in ctrl])
        lazy = bool(g.get("lazy"))
        loop = "end" not in refs and len(pts) >= 4 and self._stroke_loops(
            g["screen"], ctrl, extra=self.settings.lazy_rope_px if lazy else 0.0)
        if loop:
            pts = pts[:-1]      # v0.38.6: back on its start, a closed Draw Curve
        q = self.pending = Pending(CURVE, pts, segments=self.settings.arc_segments, closed=loop)
        q.mode = "lazy" if lazy else "points"
        if "start" in refs:
            q.refs[0] = refs["start"]
        if "end" in refs:
            q.refs[len(pts) - 1] = refs["end"]
        q.sync()
        self._anchor_from_stroke(q.points, g.get("mouse") or g["raw"])
        how = "Lazy Stroke" if lazy else "Auto Path"
        self.message = ("Draw Curve, %s: %d points  ·  click: next point  ·  drag a point or its "
                        "handles to correct  ·  W" % (how, len(pts))) if not loop else (
            "Draw Curve, %s: closed loop of %d points  ·  drag a point or its handles to correct  ·  W"
            % (how, len(pts)))

    def _lazy_scale(self):
        """v0.39.3 (PC test of 0.39.2: 0 % and 33 % gave the same line): the
        intensity also smooths the fit, x1 at 0 % up to x7 at 100 %."""
        return 1.0 + self.settings.lazy_rope_px / 10.0

    def _lazy_move(self, g, ev):
        """v0.39.0 Lazy Stroke: the pen stays still until the mouse is a rope
        length away, then is pulled behind it: the shakes of the hand stay on
        the rope, the stroke is the path of the pen."""
        s = self.settings
        if geo.dist(ev.screen, g["mouse_s"] if "mouse_s" in g else g["press"]) >= s.stroke_step_px:
            g["mouse"].append(ev.world)
            g["mouse_s"] = ev.screen
        pw, ps = g["pen_w"], g["pen_s"]
        d = geo.dist(ps, ev.screen)
        rope = s.lazy_rope_px
        if d > rope:
            f = 1.0 - rope / d
            pw = (pw[0] + (ev.world[0] - pw[0]) * f, pw[1] + (ev.world[1] - pw[1]) * f)
            ps = (ps[0] + (ev.screen[0] - ps[0]) * f, ps[1] + (ev.screen[1] - ps[1]) * f)
            g["pen_w"], g["pen_s"] = pw, ps
            if geo.dist(ps, g["screen"][-1]) >= s.stroke_step_px:
                g["raw"].append(pw)
                g["screen"].append(ps)
        g["rope"] = (pw, tuple(ev.world))

    def _only_force_anchors(self, p, lf):
        """v0.41.16 (Romain, 7 déc 18 h 25, relevé 1827: « il y a encore des
        soucis », une pointe de 20 cm) : a line that follows the scan is laid
        between its force points only. A point of the line that kept a place on
        the scan read earlier under the mouse (behind the edge of a plate here)
        became a force point and pulled the line to it: only the points of the
        drawing keep a place on the scan."""
        if (p.mode != "pen" or not getattr(lf, "follow_scan", False)
                or getattr(lf, "unanchor", None) is None):
            return
        own = {(round(float(q[0]), 5), round(float(q[1]), 5)) for q in p.points}
        try:
            line = p.polyline()[0]
        except Exception:  # noqa: BLE001
            return
        for q in line:
            if getattr(q, "p3", None) is not None:
                continue
            if (round(float(q[0]), 5), round(float(q[1]), 5)) not in own and lf.anchor(q) is not None:
                lf.unanchor(q)

    def _anchor_derived(self, p):
        """v0.39.1 (PC test of 0.39.0: a Rounded Polyline had no anchor, its
        clicked corners are not on its line, and floated 0.8 cm off the scan):
        a point of the line, or a point moved off its click (Shift in Tangent
        Arcs), without a place on the scan takes it beside the nearest clicked
        point, at its depth (Lifter.place_near)."""
        lf = getattr(self.scene, "lifter", None)
        if (p is None or p.kind != CURVE or lf is None or getattr(lf, "place_near", None) is None
                or not self._on_scan()):
            return
        self._only_force_anchors(p, lf)
        try:
            known = [(q, lf.anchor(q)) for q in p.points]
        except Exception:  # noqa: BLE001
            return
        known = [(q, a) for q, a in known if a is not None]
        if not known:
            return
        todo = [q for q in p.points if lf.anchor(q) is None]
        if p.mode == "rounded":
            todo += [q for q in p.polyline()[0] if lf.anchor(q) is None]
        arcs = []
        if p.mode == "pen" and p.fillets and not getattr(lf, "follow_scan", False):
            # (v0.41.3: a line that follows the scan takes its arc there itself)
            # v0.41.1 (Romain, 7 déc 13 h 50, relevé : 3 ancres pour 4 points de
            # force, la ligne à 10,6 cm de la sphère des deux côtés du point arrondi) :
            # the arc of a rounded point replaces it on the line; its points take
            # their place on the scan beside the rounded point, along its normal.
            # v0.41.3 (relevé 14 h 08: a 17 cm rounding anchored the whole line,
            # every segmentation point became a key, kinks everywhere): only the
            # points off the line as it was before the rounding are on its arc.
            saved = p.fillets
            p.fillets = {}
            try:
                before = p.polyline()[0]
            finally:
                p.fillets = saved
            line = p.polyline()[0]
            xs = [q[0] for q in line] or [0.0]
            ys = [q[1] for q in line] or [0.0]
            tol = 1e-4 * max(max(xs) - min(xs), max(ys) - min(ys), 1e-9)
            segs = list(zip(before, before[1:] + before[:1]))
            for q in line:
                if lf.anchor(q) is None and min(geo.dist_point_segment(q, a, b) for a, b in segs) > tol:
                    arcs.append(q)
        place_along = getattr(lf, "place_along", None)
        for q in todo + arcs:
            c, a = min(known, key=lambda k: (k[0][0] - q[0]) ** 2 + (k[0][1] - q[1]) ** 2)
            p3 = None
            if q in arcs and place_along is not None:
                p3 = place_along(q, a[0], a[1])
            p3 = p3 or lf.place_near(q, a[0])
            lf.remember(tuple(q), p3 or a[0], a[1])

    def _handle_depth(self, p, ref):
        """v0.39.4: depth along the axis of a Draw Curve handle (Pen tangent,
        Round radius): its point's place on the scan, or None."""
        lf = getattr(self.scene, "lifter", None)
        if (p is None or p.kind != CURVE or lf is None or getattr(lf, "float_at", None) is None
                or not isinstance(ref, tuple) or ref[0] not in ("t", "rad", "mid", "prad") or not self._on_scan()):
            return None
        k = ref[1]
        if not 0 <= k < len(p.points):
            return None
        a = lf.anchor(p.points[k])
        return None if a is None else lf.frame.coord(a[0])

    def _float_handles(self, p):
        """v0.39.4 (Romain, 7 déc 6 h 39: « les poignées ne doivent pas se snap au
        scan »): a handle is drawn and picked at its point's depth, in the air,
        not dropped onto the scan under it."""
        lf = getattr(self.scene, "lifter", None)
        if p is None or p.kind != CURVE or lf is None or getattr(lf, "float_at", None) is None:
            return
        try:
            grabs = p.grab_points()
        except Exception:  # noqa: BLE001
            return
        follow = bool(getattr(lf, "follow_scan", False))
        for ref, pos in grabs:
            if follow and isinstance(ref, tuple) and ref[0] == "prad":
                # v0.41.16 (relevé 1827): the radius grip of a rounded Pen point sits
                # on the line; floating there, the line's own point took its depth
                # (3 cm behind its neighbours). It stays with the line.
                unfloat = getattr(lf, "unfloat", None)
                if unfloat is not None:
                    unfloat(pos)
                continue
            w = self._handle_depth(p, ref)
            if w is None:
                continue
            if lf.anchor(pos) is not None:
                # v0.41.16 (Romain, 7 déc 18 h 23, relevé 1823: « les tangents aussi
                # essaie de snap le scan », « elles doivent pas se casser et rester
                # sur le même axe »): the handle pulled kept the place on the scan
                # read under the mouse (9.65 cm deeper than its point), its twin
                # floated: both float at their point's depth, on one axis
                forget = getattr(lf, "unanchor", None)
                if forget is None or ref[0] != "t":
                    continue        # a grip on the line (Round) keeps the line's place
                forget(pos)
            lf.float_at(pos, w)

    def _raised_target(self, p, ref, ev, t):
        """v0.40.3: a point raised above the ground, dragged, stays at its height
        under the mouse (the mouse on the plane at its height, not the ground)."""
        lf = self._lifter()
        if (not isinstance(ref, int) or not 0 <= ref < len(p.points) or not self.heights_on()
                or getattr(lf, "rise", None) is None or getattr(ev, "ray", None) is None):
            return t
        if abs(self.point_height(ref)) < 1e-12:
            return t
        try:
            uv = lf.plane_uv(ev.ray, lf.frame.coord(lf.to3d(p.points[ref])))
        except Exception:  # noqa: BLE001
            uv = None
        return t if uv is None else Target(uv, "free")

    def _handle_world(self, p, ref, ev):
        """The mouse on the plane of the handle's depth (it stays under the mouse),
        else ev.world."""
        w = self._handle_depth(p, ref)
        lf = getattr(self.scene, "lifter", None)
        if (w is None and isinstance(ref, tuple) and len(ref) > 1 and isinstance(ref[1], int)
                and 0 <= ref[1] < len(p.points) and self.heights_on() and getattr(lf, "rise", None) is not None
                and abs(self.point_height(ref[1])) > 1e-12):
            try:
                w = lf.frame.coord(lf.to3d(p.points[ref[1]]))     # v0.40.3: its raised point's height
            except Exception:  # noqa: BLE001
                w = None
        if w is not None and getattr(ev, "ray", None) is not None:
            uv = lf.plane_uv(ev.ray, w)
            if uv is not None:
                return uv
        return ev.world

    def _anchor_line(self, line, raw, every=4):
        """v0.38.8 (PC test of 0.38.7: every point of the Freehand line anchored
        followed each bump of the scan, 18 angles over 45 deg): one point in
        `every` (and the ends) takes its place from the stroke, the line is laid
        smooth between them."""
        if not line or not raw:
            return
        pick = list(line[::every])
        if tuple(pick[-1]) != tuple(line[-1]):
            pick.append(line[-1])
        self._anchor_from_stroke(pick, raw)

    def _line_samples(self, line):
        """The anchored points of a line, as stroke samples (place on the scan)."""
        lf = getattr(self.scene, "lifter", None)
        if lf is None or not line or getattr(lf, "anchor", None) is None:
            return []
        out = []
        for q in line:
            try:
                a = lf.anchor(q)
            except Exception:  # noqa: BLE001
                return []
            if a is not None:
                out.append(_Sample(q, a[0], a[1]))
        return out

    def _anchor_from_stroke(self, points, raw):
        """v0.38.4 (Romain, 7 déc 5 h 01: « Il faut bien garder le tracé qu'on voit
        en edit mode / Quand je sors de la curve elle change totalement »): the
        points of a vectorized stroke (Auto Path, Freehand) were not clicked, so
        they had no place on the scan: a closed curve had one anchor and was
        laid again from it, through the rivets. Each takes the place on the scan
        of the nearest sample of the stroke (where the cursor went)."""
        lf = getattr(self.scene, "lifter", None)
        if lf is None or not hasattr(lf, "remember") or lf.anchor is None:
            return
        samples = [r for r in raw if getattr(r, "p3", None) is not None]
        if not samples:
            return
        for q in points:
            try:
                if lf.anchor(q) is not None:
                    continue
            except Exception:  # noqa: BLE001
                return
            best = min(samples, key=lambda r: (r[0] - q[0]) ** 2 + (r[1] - q[1]) ** 2)
            place = getattr(lf, "place_near", None)
            p3 = place(q, best.p3) if place is not None else None
            # v0.38.5 (PC test of 0.38.4: Auto Path around the visor plate, 28
            # angles over 45 deg): the point is put on the scan where IT is, at
            # the depth of the sample, not at the sample (a few px aside)
            lf.remember(tuple(q), p3 or best.p3, best.n)

    def _stroke_ctrl(self, raw, world_per_px, auto=None, scale=1.0):
        """Control polygon of a stroke: the vectorization (Auto Path) or the
        stroke as drawn, a point every freehand_step_px, lightly smoothed."""
        s = self.settings
        if s.freehand_auto if auto is None else auto:
            return sp.fit_stroke(raw, s.freehand_tolerance_px * scale * world_per_px)
        pts = sp.clean_stroke(raw, s.freehand_step_px * world_per_px)
        pts = sp.smooth_stroke(pts, 1)
        if len(pts) < 2 or geo.dist(pts[0], pts[-1]) < s.min_length and len(pts) < 3:
            return None
        if len(pts) == 2:
            return sp.straight(pts[0], pts[1])
        return pts

    def _pending_ctrl_under(self, ev):
        """Point of the pending stroke under the cursor (ends first), or None."""
        p = self.pending
        best = None
        for ref, pos in p.grab_points():
            sc = ev.project(pos)
            if sc is None:
                continue
            d = geo.dist(sc, ev.screen)
            if d <= self.settings.snap_px and (best is None or d < best[0] - 1e-6):
                best = (d, ref)
        return best[1] if best else None

    def _freehand_modifier_press(self, ev):
        """v0.28.0 (Romain, 13 h 48: « En mode FreeHand : CTRL : Supp un point /
        SHIFT maintenue : permet de prendre un point et continuer le tracé avec de
        nouveaux points »). Ctrl + click on a point removes it; Shift + press on a
        point (elsewhere: the nearer end) draws on from it, the part after it is
        redrawn. Returns False when the press is not for this."""
        p = self.pending
        ref = self._pending_ctrl_under(ev)
        if ev.ctrl and not ev.shift:
            if ref is None or ref[0] not in ("e", "q"):
                return False
            self._freehand_remove(p, ref)
            self._changed()
            return True
        ctrl = _copy(p.ctrl)
        before = (_copy(p.ctrl), dict(p.refs))
        if ref is None or ref[0] not in ("e", "q"):
            d = []
            for k in (0, -1):
                sc = ev.project(ctrl[k])
                d.append(geo.dist(sc, ev.screen) if sc is not None else float("inf"))
            ref = ("e", 0) if d[0] < d[1] else ("e", 1)
        if ref == ("e", 0):
            ctrl.reverse()
            refs = {}
            if "end" in p.refs:
                refs["start"] = p.refs["end"]
            p.refs = refs
            keep = ctrl
        else:
            p.refs.pop("end", None)
            keep = ctrl if ref == ("e", 1) else ctrl[:ref[1] + 1]
        start = keep[-1]
        self.gesture = {"mode": "stroke", "raw": [start], "screen": [ev.project(start) or ev.screen],
                        "press": ev.screen, "keep": keep, "before": before}
        self.message = "Freehand: draw on from this point, release to keep it"
        self._changed()
        return True

    def _freehand_remove(self, p, ref):
        ctrl = _copy(p.ctrl)
        if len(ctrl) <= 3:
            if ref[0] == "q":
                p.ctrl = sp.straight(ctrl[0], ctrl[-1])
                p._points_from_ctrl()
                self.message = "Point removed: the stroke is a straight line"
            else:
                self._warn("A stroke keeps its two ends: Backspace redraws it, Esc cancels")
            return
        if ref[0] == "e":
            p.closed = False        # v0.38.6: a loop loses an end, it opens
        if ref == ("e", 0):
            ctrl = ctrl[1:]
            p.refs.pop("start", None)
        elif ref == ("e", 1):
            ctrl = ctrl[:-1]
            p.refs.pop("end", None)
        else:
            del ctrl[ref[1]]
        p.ctrl = ctrl
        p._points_from_ctrl()
        if not self.settings.freehand_auto:
            p.segments = self._kept_segments(ctrl)
        self.message = "Point removed: %d left" % len(ctrl)

    def on_release(self, ev):
        if self.tool == CLASSIC:
            return self._classic_release(ev)
        if self.tool == BEVEL_PATH:
            return self._bevel_release(ev)
        if self.tool == TUBE_PATH:
            return self._tube_release(ev)
        g = self.gesture
        self.gesture = None
        p = self.pending
        if g is None or p is None:
            self._changed()
            return
        s = self.settings
        if g["mode"] == "axis":
            self._push_undo()
            self._changed()
            return
        if g["mode"] == "ctrl_seg":
            # v0.39.6: a Ctrl click (no drag): a point placed without snapping, as before
            self._replaying = True
            try:
                self.on_press(g["press_ev"])
                self.on_release(ev)
            finally:
                self._replaying = False
            return
        if g["mode"] == "prad_seg":
            self._push_undo()
            self._changed()
            return
        if g["mode"] == "pen_round":
            i = g["index"]
            if p.fillets.get(i, 0.0) <= 1e-9:
                p.fillets.pop(i, None)
            self.message = ("Pen: point radius %s" % self._fmt(p.fillets[i])) if i in p.fillets else \
                "Pen: point sharp again"
            self._push_undo()
            self._changed()
            return
        if g["mode"] == "segments":
            self.message = "Segments: %d" % p.segments
            self._changed()
            return
        if g["mode"] == "fillet":
            self._finish_fillet(g)
            return
        if g["mode"] == "radius":
            self.message = "Bevel radius %s" % self._fmt(p.bevel_radius())
            self._push_undo()
            self._changed()
            return
        if g.get("autosave"):
            # v0.30.0 (PC test of 0.29.0): a drag that ends where it began (the
            # grid sends the point back to its cell) saves nothing, no undo step.
            same = (list(p.points) == list(g["origin"]) and _copy(p.ctrl) == g["ctrl"]
                    and p.tangents == g.get("tangents"))
            if not g["dragging"] or same:
                self.pending = None
                self._end_edit()
                self.message = "Point not moved (same grid cell)" if g["dragging"] else ""
                self._changed()
                return
            if self.on_key(VALIDATE):
                self.message = "Point moved (Ctrl+Z to undo)" + (
                    self.message.split(")", 1)[1] if ")" in self.message else "")
                self._changed()
            return
        if g["mode"] == "stroke":
            self._finish_stroke(g, ev)
        elif g["mode"] == "grab":
            i = g["index"]
            if p.kind in self.DRAW_KINDS and isinstance(i, int):
                self.point_sel = i                # v0.40.2: the manipulator goes on it
            if isinstance(i, tuple) and i[0] == "prad" and p.fillets.get(i[1], 0.0) <= 1e-5:
                p.fillets.pop(i[1], None)         # v0.40.1: dragged onto the point, sharp again
                p.fillet_segs.pop(i[1], None)
                self.message = "Pen: point sharp again"
            if not g["dragging"] and g.get("break"):
                p.tangents.pop(i[1], None)
                p.tin.pop(i[1], None)
                self.message = "Pen: this point smooth again, automatic handles"
                self._changed()
                return
            if not g["dragging"]:
                if p.kind in (TRACE, CURVE) and i == 0 and len(p.points) >= 3 and not p.closed:
                    p.closed = True
                    if p.kind == CURVE and (ev.shift or (s.edit_after_draw and p.mode == "pen")):
                        # v0.40.7 (Romain, 7 déc 11 h 36: « pour le point end il doit faire
                        # une poignée linéaire d'office pour éviter les soucis d'interpolation
                        # avec le START »): the closing span END -> START is straight
                        p.straight.add(0)
                    self.message = "%s closed (%d points): W to validate" % (LABELS[p.kind], len(p.points))
                elif p.needs_more():
                    self._warn("Point on top of a point already placed")
                    return
            elif p.kind in (SEGMENT, CIRCLE) and len(p.points) == 2 and p.radius() < s.min_length:
                p.points, p.ctrl, p.bent = g["origin"], g["ctrl"], g["bent"]
                p.refs = g["refs"]
                self._warn("The two ends cannot be on top of each other")
                return
        elif g["mode"] == "place":
            i = g["index"]
            if i > 0 and geo.dist(p.points[i], p.points[i - 1]) < s.min_length:
                p.points.pop(i)
                p.refs.pop(i, None)
                p.sync()
                self._warn("Point on top of the previous one")
                return
            if p.kind == CIRCLE and len(p.points) == 2:
                p.edge, p.edge_ref, p.corner = None, None, False   # from now on: center + rim
            if p.kind == CURVE and p.mode == "pen" and not g.get("dragging"):
                p.tangents[i] = (0.0, 0.0)          # v0.39.0 Pen: a click is a corner
            if p.kind == CURVE and p.mode == "rounded" and p.bevel <= 0 and len(p.points) >= 3:
                fr = p._round_frame()
                p.bevel = s.round_radius or (0.3 * min(geo.dist(p.points[0], p.points[1]),
                                                       geo.dist(p.points[1], p.points[2])) if fr else 0.0)
            p.default_bevel()
            if not p.needs_more() and p.kind in (CIRCLE, ARC, BEVEL, RECT, SEGMENT):
                # v0.30.1 (PC test of 0.30.0): the second click of a circle said nothing
                self.message = "%s ready: W to validate, Esc to cancel" % LABELS[p.kind]
        self._push_undo()
        if self.pending is p and not p.needs_more() and self._finish_draw():     # v0.40.3: done -> edit
            return
        self._changed()

    def _push_undo(self):
        """The drawing as it was before this press goes on the Ctrl+Z stack when
        the gesture changed it (v0.29.0)."""
        before, self._press_before = self._press_before, None
        if before is None:
            return
        snap, editing = before
        if editing != self.editing or snap == self.pending:
            return
        self.pose_undo.append(snap)
        del self.pose_undo[:-200]

    # ------------------------------------------------------------ clavier
    def on_key(self, action):
        if self.assist is not None and action in (VALIDATE, ENTER, CANCEL):
            return self._assist_key(action)
        if self.tool == CLASSIC and action != GUIDE:
            return self._classic_key(action)
        if self.tool == TUBE_PATH and action != GUIDE:
            return self._tube_key(action)
        if self.tool == BEVEL_PATH and action == CANCEL and self.bevel_stroke is not None:
            self.bevel_stroke = None
            self.message = "Bevel Path: drag dropped"
            self._changed()
            return True
        if action == ENTER:
            action = VALIDATE
        if action == UNDO and (self.pending is not None or self.pose_undo):
            # v0.29.0 (Romain, 15 h 02: « Le Ctrl+Z doit annuler la pose de point
            # pendant le draw »): one step of the drawing in progress.
            self.gesture = None
            if not self.pose_undo:
                self._warn("Nothing more to undo in this drawing: Esc cancels it, W validates it")
                return True
            self.pending = self.pose_undo.pop()
            if self.pending is None:
                self.message = "%s dropped (Ctrl+Z)" % LABELS.get(self.tool, "Drawing")
            else:
                self.message = "Undone (Ctrl+Z): %d point%s" % (
                    len(self.pending.points), "s" if len(self.pending.points) != 1 else "")
            self._changed()
            return True
        if action in (DELETE, UNDO, REDO):
            return False
        self.gesture = None
        p = self.pending
        if action == VALIDATE:
            if p is None:
                self._warn("Nothing to validate: draw a shape first")
                return False
            ok, reason = p.check(self.settings.min_length)
            if not ok:
                self._warn(reason)
                return False
            if self.editing is not None and self._edit_type == BEVEL_PATH:
                ed = self._bevel_editing or {}
                force = ed.get("force") or {}
                old_r = {j: float(r) for j, r in enumerate(force.get("radii") or []) if r > 1e-9}
                if (bool(p.closed) == bool(force.get("closed")) and len(p.points) == len(ed.get("corners2d") or ())
                        and all(geo.dist(a, b) < 1e-9 for a, b in zip(p.points, ed["corners2d"]))
                        and {j: r for j, r in p.fillets.items() if r > 1e-9}.keys() == old_r.keys()
                        and all(abs(p.fillets[j] - old_r[j]) < 1e-9 for j in old_r)
                        and (p.bevel_edit is None or p.bevel_edit.get("sections") == force.get("sections"))):
                    # v0.30.1 (PC test of 0.30.0): nothing moved, nothing saved
                    self.pending = None
                    self._end_edit()
                    self.message = "Bevel Path unchanged"
                    self._changed()
                    return True
                bp = self._bevel_from_pending(p)
                if bp is None:
                    self._warn("Bevel Path: these force points do not make a path (two at least, "
                               "three on a loop)")
                    return False
                self.scene.update(self.editing, self.export_bevel(bp))
                self.bevel_last = bp
                self.pending = None
                self._bevel_editing = None
                self._end_edit()
                lines, turns = bpm.counts(bp)
                self.message = "Bevel Path modified: %d straight run%s, %d turn%s (Ctrl+Z to undo)%s" % (
                    lines, "s" * (lines != 1), turns, "s" * (turns != 1), self._update_note())
                self._changed()
                return True
            if self.settings.own_plane:
                self._refit_frame(p)
            data = self.export(p)
            if self.editing is not None:
                if self._edit_type == "path":
                    data["type"] = "path"
                if (getattr(self, "_edit_orig", None) is not None and self._edit_type != "path"
                        and json.dumps(data, sort_keys=True) == self._edit_orig):
                    # v0.37.0: left as it was (auto edit, click away): nothing written
                    label = LABELS.get(data["type"], "Drawing")
                    self.pending = None
                    self._end_edit()
                    self.message = "%s unchanged" % label
                    self._changed()
                    return True
                self.scene.update(self.editing, data)
                label = LABELS.get(data["type"], "Drawing")
                self.pending = None
                self._end_edit()
                self.message = "%s modified (Ctrl+Z to undo)%s" % (label, self._update_note())
                self._changed()
                return True
            cid = self.scene.create(data)
            self.pending = None
            if self.settings.edit_after_draw:
                return self._edit_after_draw(cid, p)
            # v0.39.2 (Romain, 7 déc 6 h 03: « Quand j'appuie sur W, Q, Enter pour
            # toutes les curves : les valide et en sort, prêt pour une nouvelle »):
            # no edit after W; a click on the line edits it again.
            self.message = "%s validated  ·  ready for the next one (click a line to edit it)" % self.label(p.kind)
            self._changed()
            return True
        if action == GUIDE:
            self.set_guide(not self.guide)
            return True
        if action == CANCEL:
            if p is None and self.fit_a is not None:
                self.fit_a = None
                self.message = "Bevel: side A dropped"
                self._changed()
                return True
            if p is None:
                return False
            self.pending = None
            if self.editing is not None:
                self._end_edit()
                self.message = "Editing dropped: the drawing stays as it was"
            else:
                self.message = "%s cancelled" % LABELS[p.kind]
            self._changed()
            return True
        if action == BACK:
            if p is None:
                return False
            if p.kind == FREEHAND:
                self.pending = None  # on redessine le trait
            elif p.kind == SEGMENT and p.bent:
                p.straighten()
                p.segments = self.settings.curve_min
            elif p.closed:
                p.closed = False
            else:
                p.refs.pop(len(p.points) - 1, None)
                p.points.pop()
                if p.kind == BEVEL:
                    p.bevel = 0.0
                p.fillets = {k: v for k, v in p.fillets.items() if k < len(p.points)}
                p.sync()
                if not p.points:
                    self.pending = None
            self.message = ""
            self._changed()
            return True
        raise ValueError(action)

    # ------------------------------------------------------------ sorties
    def export(self, p):
        self._anchor_derived(p)
        pts, closed = p.polyline()
        data = {
            "type": p.kind,
            "points": [[x, z] for x, z in pts],
            "closed": closed,
            "refs": {str(k): {"component": r[0], "point": r[1]}
                     for k, r in sorted(p.refs.items(), key=lambda kv: str(kv[0]))},
        }
        if p.kind == CIRCLE:
            data.update({
                "center": list(p.points[0]),
                "radius": p.radius(),
                "phase": p.phase(),
                "segments": p.segments,
            })
            ctx = self.fit_ctx
            if ctx is not None and ctx["pending"] is p and ctx["kind"] == CIRCLE:
                # Fitted on a round face: its own plane (centre and axis of the
                # fit) keeps the circle flat on it, v0.19.1.
                f = ctx["res"]["fit"]
                u, v = f["u"], f["v"]
                data["fit_plane"] = {"point": [float(x) for x in f["center"]],
                                     "normal": [float(u[1] * v[2] - u[2] * v[1]),
                                                float(u[2] * v[0] - u[0] * v[2]),
                                                float(u[0] * v[1] - u[1] * v[0])]}
        if p.kind == RECT:
            data["corners"] = [list(q) for q in rect_corners(p.points[0], p.points[1])]
            if p.bevel_radius() > 0 or p.fillets:
                data["bevel"] = {"radius": p.bevel_radius(), "segments": p.segments}
                if p.fillets:
                    data["bevel"]["corners"] = {str(k): v for k, v in sorted(p.fillets.items())}
        if p.kind == ARC:
            data.update({"arc": {"start": list(p.points[0]), "end": list(p.points[1]),
                                 "through": list(p.points[2])},
                         "segments": p.segments})
        if p.kind == BEVEL:
            data["corner"] = {"points": [list(q) for q in p.points], "radius": p.bevel_radius(),
                              "segments": p.segments}
        if p.kind == TRACE and p.fillets:
            # Tracé à coins arrondis : les coins d'origine restent éditables.
            data.update({"base_points": [list(q) for q in p.points],
                         "fillets": {str(k): v for k, v in sorted(p.fillets.items())},
                         "fillet_segments": p.fillet_segments})
        if p.kind == CURVE:
            data["curve"] = {"points": [list(q) for q in p.points],
                             "tangents": {str(k): list(v) for k, v in sorted(p.tangents.items())},
                             "straight": sorted(p.straight), "segments": p.segments,
                             "mode": p.mode}
            fm = p.fillet_marks()
            if fm:
                data["curve"]["fillet_marks"] = fm       # v0.41.16: their dots stay shown
            if p.tin:
                data["curve"]["tin"] = {str(k): list(v) for k, v in sorted(p.tin.items())}
            if p.mode == "rounded":
                data["curve"]["radius"] = p.bevel_radius()
                if p.fillets:
                    data["curve"]["corners"] = {str(k): p.corner_radius(k) for k in sorted(p.fillets)}
            elif p.mode == "pen" and p.fillets:
                # v0.39.6: the Pen's rounded points
                data["curve"]["corners"] = {str(k): float(r) for k, r in sorted(p.fillets.items()) if r > 1e-9}
                data["fillet_segments"] = p.fillet_segments
                segs = {str(k): int(v) for k, v in sorted(p.fillet_segs.items()) if k in p.fillets}
                if segs:
                    data["curve"]["corner_segments"] = segs
            data["segments"] = p.segments
        if self.guide:
            data["role"] = "guide"
        if p.editable_curve():
            data.update({
                "segments": p.segments,
                "control_polygon": [list(q) for q in p.ctrl],
            })
        hs = hauteurs.clean(p.heights, len(p.points))
        if hs:
            # v0.40.3: points raised above the ground (no scan)
            data["heights"] = {str(k): v for k, v in sorted(hs.items())}
        return data

    # ------------------------------------------------------------ Bevel Path (v0.26.0)
    def _bevel_surface(self):
        """The scan the rounding is read on, or None (with the reason said)."""
        lf = self.access.lifter
        scan = None if lf is None else getattr(lf, "scan", None)
        if scan is None:
            self._warn("Bevel Path reads a rounding of a scan: pick a source mesh first (Support)")
            return None
        return scan

    def _bevel_hit(self, ev, scan):
        ray = getattr(ev, "ray", None)
        if ray is None:
            return None
        o, d = ray
        n = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]) or 1.0
        d = (d[0] / n, d[1] / n, d[2] / n)
        own = getattr(scan, "ray_hit", None)
        if own is None:
            return None
        return own(o, d)

    @staticmethod
    def _bevel_far(a, b, scan, part):
        """a and b more than `part` of the scan's size apart."""
        size = getattr(scan, "size", None) or 10.0
        return math.dist(a, b) > part * size

    def _bevel_press(self, ev):
        if ev.middle:
            return
        scan = self._bevel_surface()
        if scan is None:
            return
        hit = self._bevel_hit(ev, scan)
        if hit is None:
            self._warn("Bevel Path: click on the scan, on a rounding")
            return
        self.bevel_stroke = {"pts": [hit], "screen": [tuple(ev.screen)], "view": tuple(ev.ray[1])}
        self._changed()

    def _bevel_move(self, ev):
        st = self.bevel_stroke
        if st is None:
            return
        last = st["screen"][-1]
        scan = self.access.lifter.scan if self.access.lifter is not None else None
        hit = self._bevel_hit(ev, scan) if scan is not None else None
        moved = (ev.screen[0] - last[0]) ** 2 + (ev.screen[1] - last[1]) ** 2 >= 16.0
        if hit is not None and not moved:
            # the pointer may not move on screen (scripted gestures): its point on the scan does
            moved = self._bevel_far(st["pts"][-1][0], hit[0], scan, 1.0 / 400.0)
        if hit is not None and moved:
            st["pts"].append(hit)
            st["screen"].append(tuple(ev.screen))
            self._changed()

    def _bevel_release(self, ev):
        st = self.bevel_stroke
        self.bevel_stroke = None
        if st is None:
            self._changed()
            return
        scan = self._bevel_surface()
        if scan is None:
            return
        pts = st["pts"]
        s0, s1 = st["screen"][0], st["screen"][-1]
        dragged = len(pts) >= 3 and (math.hypot(s1[0] - s0[0], s1[1] - s0[1]) >= 12.0
                                     or self._bevel_far(pts[0][0], pts[-1][0], scan, 1.0 / 100.0))
        p, n = pts[0]
        try:
            bp = bpm.trace(scan, p, n, view=st.get("view"))
        except Exception as exc:  # noqa: BLE001 - said, nothing made
            self._warn("Bevel Path: the scan could not be read here (%s)" % exc)
            return
        if bp is None:
            self._warn("Bevel Path: %s. Click on the rounding itself, between its two flat sides" % bpm.trace.why)
            return
        if dragged:
            part = bpm.trim(bp, pts[0][0], pts[-1][0], pts[len(pts) // 2][0])
            if part is None:
                self._warn("Bevel Path: drag along the rounding (the drag stayed on one spot of it)")
                return
            bp = part
        # v0.30.0 (Romain, 15 h 09): straight runs and turns, not the scan's waves
        bp = bpm.straighten(bp)
        data = self.export_bevel(bp)
        cid = self.scene.create(data)
        self.bevel_last = bp
        if bp.force is not None:
            lines, turns = bpm.counts(bp)
            shape = "%d straight run%s, %d turn%s, %d force points (edit: move them)" % (
                lines, "s" * (lines != 1), turns, "s" * (turns != 1), len(bp.force["corners"]))
        else:
            shape = "%d corner mark%s (no straight run: kept as read)" % (len(bp.ticks), "s" * (len(bp.ticks) != 1))
        self.message = ("Bevel Path: rounding of %d deg, %.3g %s wide, %.3g %s%s, %s"
                        "  ·  QUAD MESH > Fill makes its quads" % (
                            round(bp.mean_turn()), bp.mean_width(), self.unit, bp.length(), self.unit,
                            " (closed loop)" if bp.closed else "", shape))
        if bp.force is not None:
            self._auto_edit(cid)
        self._changed()

    def export_bevel(self, bp):
        """Data of a Bevel Path as a drawing: its stations (both edges, normals,
        corner marks) and, as its points, the face-side edge at the corner marks
        (snapping: a contour drawn on the face can start where a corner starts)."""
        lf = self.access.lifter
        if lf is not None and lf.surface is not None:
            to2 = lf.frame.to2d
        else:
            def to2(q):
                return (q[0], q[2])
        rail = bp.rail_a
        if bp.force is not None:
            # v0.30.0: its points are its force points (the corners), moved to edit it
            marks = [tuple(c) for c in bp.force["corners"]]
        else:
            marks = [rail[i] for i in bp.ticks] or [rail[0], rail[len(rail) // 2]]
        return {
            "type": BEVEL_PATH,
            "points": [[float(x) for x in to2(q)] for q in marks],
            "closed": bool(bp.closed and bp.force is not None),   # v0.30.1: a loop of force points
            "refs": {},
            "bevel_path": bp.to_dict(),
            "curve3d": [list(map(float, q)) for q in rail],
            "points3d": [list(map(float, q)) for q in marks],
        }

    # ------------------------------------------------------------ Assist (v0.36.0)
    # Romain, 19 h 04 / card 20 h 13: « Bouton Assist ». Claude proposes drawings
    # on a capture of the view (core/assist.py); the Maya layer gives a ray per
    # pixel it chose. They are read on the scan here, shown in purple, and made
    # only on W (Esc drops them).
    def assist_build(self, props, rays, view=None, words=""):
        """props: from assist.parse; rays: per proposal, one (origin, direction)
        per pixel. Returns the number of proposals kept."""
        scan = self._bevel_surface()
        if scan is None:
            return 0

        class _Ray:
            def __init__(self, ray):
                self.ray = ray
        items, failed = [], []
        for prop, prays in zip(props, rays):
            hits = [self._bevel_hit(_Ray(r), scan) for r in prays]
            hits = [(p, self._toward_eye(n, r[1])) for h, r in zip(hits, prays) if h is not None
                    for p, n in [h]]
            try:
                item = self._assist_item(prop, hits, scan, view)
            except Exception as exc:  # noqa: BLE001 - one proposal lost, said
                item, why = None, str(exc)[:60]
            else:
                why = None if item is not None else "not on the scan"
            if item is None:
                failed.append("%s (%s)" % (prop["kind"], why or "unreadable"))
                continue
            item["why"] = prop.get("why", "")
            items.append(item)
        if not items:
            self.assist = None
            self._warn("Assist: nothing usable proposed%s%s" % (
                (": " + ", ".join(failed)) if failed else "", (" · " + words) if words else ""))
            return 0
        self.assist = {"items": items, "failed": failed, "words": words}
        counts = {}
        for it in items:
            counts[it["label"]] = counts.get(it["label"], 0) + 1
        self.message = "Assist proposes %s%s  ·  W keeps them, Esc drops them%s" % (
            ", ".join("%d %s" % (n, k) for k, n in sorted(counts.items())),
            (" (%d not readable)" % len(failed)) if failed else "",
            (" · " + words) if words else "")
        self._changed()
        return len(items)

    @staticmethod
    def _toward_eye(n, d):
        if n[0] * d[0] + n[1] * d[1] + n[2] * d[2] > 0:
            return (-n[0], -n[1], -n[2])
        return n

    def _assist_item(self, prop, hits, scan, view):
        kind = prop["kind"]
        if kind in ("tube", "bevel"):
            # v0.36.1: the click, then the hits around it (the Maya layer gives
            # them nearest first) until one is read on the scan
            why = None
            for p, n in hits[:ASSIST_TRIES]:
                if kind == "tube":
                    tp = tpm.trace(scan, p, n)
                    if tp is None:
                        why = why or tpm.trace.why
                        continue
                    a, b = tp.span()
                    lines = [tp.centre_line(), tp.ring(a, 24, 0.06), tp.ring(b, 24, 0.06)]
                    return {"data": self.export_tube(tp), "lines": lines, "label": "Tube Path"}
                bp = bpm.trace(scan, p, n, view=view)
                if bp is None:
                    why = why or bpm.trace.why
                    continue
                bp = bpm.straighten(bp)
                return {"data": self.export_bevel(bp), "lines": [bp.rail_a, bp.rail_b], "label": "Bevel Path"}
            if why:
                raise ValueError(why)
            return None
        if len(hits) < 2:
            return None
        ed = cl.Editor(cl.LINEAR)
        pts = [tuple(p) for p, _n in hits]
        nrm = [tuple(n) for _p, n in hits]
        closed = bool(prop.get("closed")) and len(pts) >= 3
        ed.load(pts, nrm, set(range(len(pts))), closed, cl.LINEAR)
        data = self.export_classic(ed)
        data.pop("role", None)
        line = [tuple(q) for q in data["curve3d"]]
        if closed and line:
            line = line + [line[0]]
        return {"data": data, "lines": [line], "label": "line"}

    def _assist_key(self, action):
        a = self.assist
        self.assist = None
        if action == CANCEL:
            self.message = "Assist: proposals dropped"
            self._changed()
            return True
        made = 0
        chunk = getattr(self.scene, "undo_chunk", None)
        with (chunk("PLASMA: Assist") if chunk else _NoChunk()):
            for it in a["items"]:
                if self.scene.create(it["data"]) is not None:
                    made += 1
        self.message = "Assist: %d drawing%s made (Ctrl+Z to undo)  ·  QUAD MESH > Fill makes the quads" % (
            made, "s" * (made != 1))
        self._changed()
        return True

    # ------------------------------------------------------------ Tube Path (v0.32.0)
    # Romain, 16 h 20: « Pour les cylindre il faut un composant aussi [...] un click
    # et détection autant avec des coupe end start qu'on peut ajuster (comme le
    # bevel composant) ». A click on a tube of the scan follows it both ways until
    # it stops being a tube; its start / end cuts and its radius are then handles.
    def _tube_press(self, ev):
        if ev.middle:
            return
        self._tube_view = tuple(ev.ray[1]) if getattr(ev, "ray", None) else None
        ed = self.tube_edit
        if ed is not None:
            tp = ed["tp"]
            if ev.ctrl:
                # v0.35.0 (Romain 18 h 25: « CTRL + Drag change la segmentation de
                # tout le mesh »): left / right = around, up / down = along
                ed["undo"].append(tp.state())
                ed["redo"] = []
                ed["grab"] = {"ref": "seg", "s0": tuple(ev.screen), "around0": int(tp.around or 16),
                              "along0": tp.along}
                self._changed()
                return
            ref = self._tube_handle_under(ev)
            ring = None
            if ev.shift and ref not in ("start", "end"):
                ring = self._tube_ring_under(ev)
            if ref is None and ring is None and not ev.shift and not ev.ctrl:
                # v0.37.0: a click away from the tube being edited saves it, then
                # is a new click (another tube, or another drawing to edit)
                self._tube_key(VALIDATE)
                self._press_after_save(ev)
                return
            if ref is None and ring is None:
                self.message = ("Tube Path: drag a white ring (start / end), the sand handle (radius); "
                                "Shift + drag a ring: new extension (from its centre) or its radius (its circle); "
                                "Ctrl + drag: segmentation. W saves")
                self._changed()
                return
            ed["undo"].append(tp.state())
            ed["redo"] = []
            if ring is not None:
                ed["grab"] = {"ref": "wall", "ring": ring}
            else:
                ed["grab"] = {"ref": ref, "scale0": tp.scale, "shift": bool(ev.shift)}
                if ev.shift and ref in ("start", "end") and not tp.closed:
                    # « une nouvelle extension dans la continuité, avec un nouvel
                    # anneau »: the ring stays where it is, as a joint; a new end
                    # ring is pulled on, straight in line with the tube
                    # v0.37.0 (Romain, 21 h 32: « pour tube shift perd la
                    # trajectoire du scan »): the new part follows the scan as a
                    # plain pull does (read further where it is still a tube,
                    # straight on past it); the 0.35.1 cut of the read part past
                    # the ring and its straight direction are gone
                    x = tp.end if ref == "end" else tp.start
                    f = tp.end_scale if ref == "end" else tp.start_scale
                    tp.joints.append([x, f])
                    self.message = "Tube Path: new extension, drag it out (the ring left behind is a joint)"
            self._changed()
            return
        scan = self._bevel_surface()
        if scan is None:
            return
        hit = self._bevel_hit(ev, scan)
        if hit is None:
            self._warn("Tube Path: click on the scan, on a tube (handle, hose, bar)")
            return
        self.tube_stroke = {"pts": [hit], "screen": [tuple(ev.screen)], "view": tuple(ev.ray[1])}
        self._changed()

    def _tube_move(self, ev):
        if getattr(ev, "ray", None):
            self._tube_view = tuple(ev.ray[1])
        ed = self.tube_edit
        if ed is not None:
            g = ed.get("grab")
            if g is None:
                hot = self._tube_handle_under(ev)
                if hot != ed.get("hover"):
                    ed["hover"] = hot
                    self._changed()
                return
            self._tube_drag(ev, g)
            self._changed()
            return
        st = self.tube_stroke
        if st is None:
            return
        scan = self.access.lifter.scan if self.access.lifter is not None else None
        hit = self._bevel_hit(ev, scan) if scan is not None else None
        last = st["screen"][-1]
        moved = (ev.screen[0] - last[0]) ** 2 + (ev.screen[1] - last[1]) ** 2 >= 16.0
        if hit is not None and not moved:
            moved = self._bevel_far(st["pts"][-1][0], hit[0], scan, 1.0 / 400.0)
        if hit is not None and moved:
            st["pts"].append(hit)
            st["screen"].append(tuple(ev.screen))
            self._changed()

    def _tube_release(self, ev):
        ed = self.tube_edit
        if ed is not None:
            g = ed.pop("grab", None)
            ed["grab"] = None
            if g is not None:
                tp = ed["tp"]
                if g.get("shift") and g.get("ref") in ("start", "end") and tp.joints:
                    # an extension not pulled out: no joint on top of its ring
                    # (v0.35.1: and the read part as it was)
                    x = tp.end if g["ref"] == "end" else tp.start
                    if any(abs(j[0] - x) < 1e-6 for j in tp.joints):
                        if ed["undo"]:
                            tp.set_state(ed["undo"][-1])
                        else:
                            tp.joints = [j for j in tp.joints if abs(j[0] - x) > 1e-6]
                if ed["undo"] and ed["undo"][-1] == tp.state():
                    ed["undo"].pop()          # nothing moved: no undo step
            self._changed()
            return
        st = self.tube_stroke
        self.tube_stroke = None
        if st is None:
            self._changed()
            return
        scan = self._bevel_surface()
        if scan is None:
            return
        pts = st["pts"]
        s0, s1 = st["screen"][0], st["screen"][-1]
        dragged = len(pts) >= 3 and (math.hypot(s1[0] - s0[0], s1[1] - s0[1]) >= 12.0
                                     or self._bevel_far(pts[0][0], pts[-1][0], scan, 1.0 / 100.0))
        p, n = pts[0]
        view = st.get("view")
        if view is not None and n[0] * view[0] + n[1] * view[1] + n[2] * view[2] > 0:
            n = (-n[0], -n[1], -n[2])       # the normal toward the eye
        try:
            tp = tpm.trace(scan, p, n)
        except Exception as exc:  # noqa: BLE001 - said, nothing made
            self._warn("Tube Path: the scan could not be read here (%s)" % exc)
            return
        if tp is None:
            self._warn("Tube Path: %s. Click on the tube itself (a handle, a hose, a bar)" % tpm.trace.why)
            return
        if dragged and not tp.closed:
            a, b = sorted((tp.nearest(pts[0][0]), tp.nearest(pts[-1][0])))
            if b - a > tp.radius():
                tp.start, tp.end = a, b
        cid = self.scene.create(self.export_tube(tp))
        self.tube_last = tp
        a, b = tp.span()
        self.message = ("Tube Path: %.3g %s long, radius %.3g %s, %d cuts%s  ·  Edit: drag its start / end cuts  "
                        "·  QUAD MESH > Fill makes its quads" % (
                            b - a, self.unit, tp.radius(), self.unit, len(tp.cuts),
                            " (closed loop)" if tp.closed else ""))
        self._auto_edit(cid)
        self._changed()

    def export_tube(self, tp):
        """Data of a Tube Path as a drawing: its cuts (centre, axis, wall profile),
        start / end / scale; its points are the centres of its end cuts, its line
        the centre line of the kept part."""
        lf = self.access.lifter
        if lf is not None and lf.surface is not None:
            to2 = lf.frame.to2d
        else:
            def to2(q):
                return (q[0], q[2])
        line = tp.centre_line()
        marks = [line[0]] if tp.closed else [line[0], line[-1]]
        return {
            "type": TUBE_PATH,
            "points": [[float(x) for x in to2(q)] for q in marks],
            "closed": bool(tp.closed),
            "refs": {},
            "tube_path": tp.to_dict(),
            "curve3d": [list(map(float, q)) for q in line],
            "points3d": [list(map(float, q)) for q in marks],
        }

    def _tube_edit(self, comp_id, data):
        if self.pending is not None:
            self._warn("%s in progress: W to validate or Esc to cancel before editing"
                       % LABELS[self.pending.kind])
            return False
        try:
            tp = tpm.TubePath.from_dict(data.get("tube_path") or {})
        except (KeyError, TypeError, ValueError):
            tp = None
        if tp is None or len(tp.cuts) < 2:
            self._warn("Unreadable Tube Path: click the tube again")
            return False
        self._before_edit = (self.tool, self.guide)
        lf = self.access.lifter
        self.tube_edit = {"tp": tp, "orig": tp.state(), "undo": [], "redo": [],
                          "grab": None, "hover": None,
                          "scan": None if lf is None else getattr(lf, "scan", None)}
        self.editing = comp_id
        self._edit_type = TUBE_PATH
        self.tool = TUBE_PATH
        self.guide = False
        self.gesture = None
        self.message = ("Tube Path: drag a white cut along the tube (start / end), the sand handle for "
                        "its radius. W saves, Esc leaves it")
        self._changed()
        return True

    def _tube_handle_pos(self):
        """3D handles of the tube being edited: [(ref, point)]."""
        ed = self.tube_edit
        tp = ed["tp"]
        a, b = tp.span()
        out = []
        if not tp.closed:
            out.append(("start", tp.at(a)[0]))
            out.append(("end", tp.at(b)[0]))
            for i, (x, _f) in enumerate(tp.joints):
                out.append((("joint", i), tp.at(x)[0]))
        out.append(("radius", self._tube_radius_point(tp)))
        return out

    def _tube_ring_under(self, ev, near=10.0):
        """The ring whose circle is under the cursor: "start", "end", ("joint",
        i) or None."""
        tp = self.tube_edit["tp"]
        if tp.closed:
            return None
        proj = self._p3(ev)
        best, found = near, None
        rings = [("start", tp.start), ("end", tp.end)] + [(("joint", i), x) for i, (x, _f) in enumerate(tp.joints)]
        for ref, x in rings:
            pts = [proj(q) for q in tp.ring(x, 32)]
            for p0, p1 in zip(pts, pts[1:]):
                if p0 is None or p1 is None:
                    continue
                dx, dy = p1[0] - p0[0], p1[1] - p0[1]
                l2 = dx * dx + dy * dy
                t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((ev.screen[0] - p0[0]) * dx
                                                              + (ev.screen[1] - p0[1]) * dy) / l2))
                d = math.hypot(p0[0] + dx * t - ev.screen[0], p0[1] + dy * t - ev.screen[1])
                if d < best:
                    best, found = d, ref
        return found

    def _tube_radius_point(self, tp):
        """The wall in the middle of the kept part, on the side seen from the eye
        (across the axis and the view): where the radius handle sits."""
        a, b = tp.span()
        x = 0.5 * (a + b)
        c, ax, _r = tp.at(x)
        view = getattr(self, "_tube_view", None)
        d = tpm._cross(ax, view) if view is not None else (0.0, 0.0, 0.0)
        if tpm._len(d) < 1e-6:
            d = tpm._basis(ax)[1]
        return tp.wall(x, tpm._unit(d))

    def _tube_handle_under(self, ev, radius=14.0):
        proj = self._p3(ev)
        best, ref = radius, None
        for r, q in self._tube_handle_pos():
            s = proj(q)
            if s is None:
                continue
            d = math.hypot(s[0] - ev.screen[0], s[1] - ev.screen[1])
            if d <= best:
                best, ref = d, r
        return ref

    def _tube_drag(self, ev, g):
        tp = self.tube_edit["tp"]
        proj = self._p3(ev)
        ref = g["ref"]
        if ref == "seg":
            dx = ev.screen[0] - g["s0"][0]
            dy = ev.screen[1] - g["s0"][1]
            tp.around = int(max(4, min(64, g["around0"] + 2 * int(round(dx / 25.0)))))
            tp.along = max(0.25, min(4.0, g["along0"] * 2.0 ** (dy / 120.0)))
            # v0.35.1 (PC test: up to 0.16 s per move): the ring places only,
            # once, shared with the preview (no mesh built while dragging)
            xs = self._tube_seg_places(tp)
            self.message = "Tube Path: segmentation %d around x %d rings (quads x%.2f along)" % (
                tp.around, len(xs) if not tp.closed else len(xs) - 1, tp.along)
            return
        if ref == "wall":
            ring = g["ring"]
            x = tp.start if ring == "start" else tp.end if ring == "end" else tp.joints[ring[1]][0]
            c, ax, _r = tp.at(x)
            c0 = proj(c)
            u, _v = tpm._basis(ax)
            # pixels of one unit of factor: the tube's radius (factor 1) on screen
            w = proj(tpm._add(c, tpm._mul(u, tp.radius())))
            view = getattr(self, "_tube_view", None)
            if view is not None:
                d = tpm._cross(ax, view)
                if tpm._len(d) > 1e-6:
                    w = proj(tpm._add(c, tpm._mul(tpm._unit(d), tp.radius())))
            if c0 is None or w is None:
                return
            full = math.hypot(w[0] - c0[0], w[1] - c0[1])
            if full < 1.0:
                return
            f = max(0.1, min(5.0, math.hypot(ev.screen[0] - c0[0], ev.screen[1] - c0[1]) / full))
            if ring == "start":
                tp.start_scale = f
            elif ring == "end":
                tp.end_scale = f
            else:
                tp.joints[ring[1]][1] = f
            self.message = "Tube Path: ring radius %s (x%.2f)" % (self._fmt(tp.radius() * f), f)
            return
        if isinstance(ref, tuple) and ref[0] == "joint":
            bx = self._tube_nearest_x(tp, proj, ev)
            if bx is None:
                return
            gap = 0.5 * tp.radius()
            others = sorted(x for k, (x, _f) in enumerate(tp.joints) if k != ref[1])
            lo = max([tp.start] + [x for x in others if x < tp.joints[ref[1]][0]]) + gap
            hi = min([tp.end] + [x for x in others if x > tp.joints[ref[1]][0]]) - gap
            if lo < hi:
                tp.joints[ref[1]][0] = max(lo, min(hi, bx))
            self.message = "Tube Path: joint ring moved"
            return
        if ref == "radius":
            x = 0.5 * sum(tp.span())
            c = proj(tp.at(x)[0])
            old = tp.scale
            tp.scale = 1.0
            w1 = proj(self._tube_radius_point(tp))
            tp.scale = old
            if c is None or w1 is None:
                return
            full = math.hypot(w1[0] - c[0], w1[1] - c[1])
            if full < 1.0:
                return
            tp.scale = max(0.3, min(3.0, math.hypot(ev.screen[0] - c[0], ev.screen[1] - c[1]) / full))
            self.message = "Tube Path: radius %s (x%.2f of the scan)" % (self._fmt(tp.radius()), tp.scale)
            return
        # start / end: the abscissa of the centre line nearest to the cursor, on
        # screen. v0.34.0 (Romain 18 h: « l'utilisateur [...] prend les anneaux
        # de départ et de fin et les fait tirer [...] ça puisse s'adapter au
        # scan »): pulled past what was read, the scan is read further that way
        # (a few cuts per move); where it is no longer a tube, straight on.
        ed = self.tube_edit
        bx = self._tube_nearest_x(tp, proj, ev)
        if bx is None:
            return
        scan = ed.get("scan")      # v0.37.0: Shift too follows the scan
        L = tp.length()
        r = tp.read_radius()
        # read further when the ring is pulled past the read part, or held near
        # its end with the cursor away from the tube (round an elbow)
        near_end = bx > L - 2.0 * r if ref == "end" else bx < 2.0 * r
        grew = False
        past_end = bx > L if ref == "end" else bx < 0.0
        if scan is not None and near_end and (past_end or self._tube_off_screen(tp, proj, ev, bx)):
            n0 = len(tp.cuts)
            try:
                if ref == "end":
                    tpm.extend(scan, tp, True, bx - L + tp.read_radius())
                else:
                    tpm.extend(scan, tp, False, -bx + tp.read_radius())
                    self._tube_shift(tp.length() - L)
            except Exception:  # noqa: BLE001 - the scan not read further: straight on
                pass
            grew = len(tp.cuts) > n0
            bx = self._tube_nearest_x(tp, proj, ev)
            if bx is None:
                return
            L = tp.length()
        if not grew and not g.get("shift") and self._tube_at_read_end(tp, proj, ref, bx):
            # only at the end of what was read: the scan cannot go where the
            # cursor is, the ring leaves it (inside the read part, it slides).
            # v0.35.1 (PC test of 0.35.0: pulled on into the void, the ring
            # jumped back to x -0.4, the read part cut again and again from
            # 19.5 to 5.2 cm): after the first turn-off of a drag, the ring may
            # only turn off again within two radii of that place
            L0 = tp.length()
            bx = self._tube_turn_off(tp, proj, ev, ref, bx, g.get("turn_limit"))
            L1 = tp.length()
            if abs(L1 - L0) > 1e-9:
                if "turn_limit" not in g:
                    g["turn_limit"] = (L1 - 2.0 * tp.read_radius()) if ref == "end" \
                        else 2.0 * tp.read_radius()
                elif ref == "start":
                    g["turn_limit"] += L1 - L0
        L = tp.length()
        gap = min(2.0 * tp.radius(), 0.25 * L)
        js = [x for x, _f in tp.joints]
        if ref == "start":
            tp.start = min(bx, tp.end - gap, (min(js) - 0.5 * tp.radius()) if js else bx)
        else:
            tp.end = max(bx, tp.start + gap, (max(js) + 0.5 * tp.radius()) if js else bx)
        past = max(0.0, -tp.start) + max(0.0, tp.end - L)
        self.message = "Tube Path: %s cut moved, %s long (%s read on the scan%s)" % (
            ref, self._fmt(tp.end - tp.start), self._fmt(L),
            ", %s carried on straight" % self._fmt(past) if past > 1e-6 else "")

    def _tube_at_read_end(self, tp, proj, ref, bx):
        """True when the read part left past the ring at bx is short on screen
        (two radii of the tube): at its end, or the rest goes toward the view."""
        L = tp.length()
        a, b = (bx, L) if ref == "end" else (0.0, bx)
        if b - a <= 1e-9:
            return True
        c, ax, r = tp.at(bx)
        c0 = proj(c)
        u, _v = tpm._basis(ax)
        w = proj(tpm._add(c, tpm._mul(u, r)))
        if c0 is None or w is None:
            return True
        r_px = max(4.0, math.hypot(w[0] - c0[0], w[1] - c0[1]))
        n = 12
        prev, run = None, 0.0
        for i in range(n + 1):
            q = proj(tp.at(a + (b - a) * i / float(n))[0])
            if q is not None and prev is not None:
                run += math.hypot(q[0] - prev[0], q[1] - prev[1])
            prev = q
        return run < 2.0 * r_px

    def _tube_off_screen(self, tp, proj, ev, bx, near=None):
        """(near, radius in pixels) when the cursor is farther from the ring at
        bx than near (default: 0.6 x the tube's radius on screen, 10 to 30 pixels),
        else None."""
        c, ax, r = tp.at(bx)
        c0 = proj(c)
        if c0 is None:
            return None
        u, _v = tpm._basis(ax)
        w = proj(tpm._add(c, tpm._mul(u, r)))
        r_px = math.hypot(w[0] - c0[0], w[1] - c0[1]) if w is not None else 20.0
        r_px = max(r_px, 4.0)
        if near is None:
            near = max(10.0, min(30.0, 0.6 * r_px))
        if math.hypot(c0[0] - ev.screen[0], c0[1] - ev.screen[1]) < near:
            return None
        return near, r_px

    def _tube_turn_off(self, tp, proj, ev, ref, bx, limit=None):
        """v0.34.1 (PC test of 0.34.0: the end ring stuck where the read part
        turned toward the back, the cursor going on to the right): when the cursor
        is far from the tube on screen, the ring leaves the read part where its
        tangent points at the cursor, and goes on straight from there (the read
        part past that point is dropped). Returns the abscissa of the ring."""
        L = tp.length()
        straight = bx > L if ref == "end" else bx < 0.0
        off = self._tube_off_screen(tp, proj, ev, bx, 6.0 if straight else None)
        if not off:
            return bx
        near, r_px = off
        per_unit = r_px / max(tp.radius(), 1e-9)
        ed = self.tube_edit
        # the read part near the dragged end only (8 radii): the tube turns off
        # there, not back at the other end
        reach = 8.0 * tp.read_radius()
        lo, hi = (max(tp.start, L - reach), L) if ref == "end" else (0.0, min(tp.end, reach))
        if limit is not None:
            lo, hi = (max(lo, limit), hi) if ref == "end" else (lo, min(hi, limit))
            if hi - lo < 1e-6:
                return bx
        count = max(8, min(400, 8 * len(tp.cuts)))
        best = None
        for i in range(count + 1):
            x = lo + (hi - lo) * i / float(count)
            c, ax, _r = tp.at(x)
            s0 = proj(c)
            s1 = proj(tpm._add(c, ax if ref == "end" else tpm._mul(ax, -1.0)))
            if s0 is None or s1 is None:
                continue
            tx, ty = s1[0] - s0[0], s1[1] - s0[1]
            unit = math.hypot(tx, ty)
            if unit < 0.4 * per_unit:
                continue                  # toward the view: no way to follow the cursor
            tx, ty = tx / unit, ty / unit
            u = (ev.screen[0] - s0[0]) * tx + (ev.screen[1] - s0[1]) * ty
            if u <= 0.0:
                continue
            d = abs((ev.screen[0] - s0[0]) * ty - (ev.screen[1] - s0[1]) * tx)
            # the point nearest to the dragged end whose tangent aims at the
            # cursor within a few pixels; else the best aimed one
            # (a tangent nearly in the screen plane first: one leaning toward
            # the view would send the tube where the eye cannot see it)
            flat = unit >= 0.97 * per_unit
            key = (0 if d <= 6.0 and flat else 1 if d <= 6.0 else 2, -x if ref == "end" else x, d)
            if best is None or key < best[3]:
                best = (d, x, u / unit, key)
        if best is None or best[0] > max(near, 30.0):
            return bx
        best = best[:3]
        # refined around the best sample
        step = (hi - lo) / float(count)
        for x in [best[1] + step * (k / 10.0 - 1.0) for k in range(21)]:
            if not lo <= x <= hi:
                continue
            c, ax, _r = tp.at(x)
            s0 = proj(c)
            s1 = proj(tpm._add(c, ax if ref == "end" else tpm._mul(ax, -1.0)))
            if s0 is None or s1 is None:
                continue
            tx, ty = s1[0] - s0[0], s1[1] - s0[1]
            unit = math.hypot(tx, ty)
            if unit < 0.4 * per_unit:
                continue
            tx, ty = tx / unit, ty / unit
            u = (ev.screen[0] - s0[0]) * tx + (ev.screen[1] - s0[1]) * ty
            d = abs((ev.screen[0] - s0[0]) * ty - (ev.screen[1] - s0[1]) * tx)
            if u > 0.0 and d < best[0]:
                best = (d, x, u / unit)
        _d, x, far = best
        if ref == "end":
            tp.cut_at(x, True)
            return tp.length() + far
        tp.cut_at(x, False)
        self._tube_shift(tp.length() - L)
        return -far

    def _tube_shift(self, shift):
        """The read part changed before the start: every abscissa of the edit
        moves by shift (the end side of the tube has not moved)."""
        if abs(shift) < 1e-12:
            return
        ed = self.tube_edit
        tp = ed["tp"]
        tp.start += shift
        tp.end += shift
        for j in tp.joints:
            j[0] += shift

        def moved(st):
            if "cuts" in st:
                return st     # v0.35.1: a state with its own cuts keeps its abscissas
            st = dict(st)
            st["start"] += shift
            st["end"] += shift
            st["joints"] = [[x + shift, f] for x, f in st["joints"]]
            return st
        ed["orig"] = moved(ed["orig"])
        for k in ("undo", "redo"):
            ed[k] = [moved(st) for st in ed[k]]

    def _tube_nearest_x(self, tp, proj, ev):
        """Abscissa of the centre line (and its straight continuation past both
        ends) nearest to the cursor on screen, or None."""
        L = tp.length()
        best, bx = None, None
        # v0.35.1 (PC test: a Shift extension of a short tube stuck at 1.75 x
        # its length): past both ends the tube goes straight, as far as the
        # cursor; each straight part is searched on its own (golden section)
        reach = max(4.0 * L, 60.0 * tp.read_radius(), 1.0)
        for x0, x1 in ((L, L + reach), (0.0, -reach)) if not tp.closed else ():
            def dist(x):
                q = proj(tp.at(x)[0])
                return float("inf") if q is None else math.hypot(q[0] - ev.screen[0], q[1] - ev.screen[1])
            # v0.35.2 (PC test of 0.35.1: the extension stuck 0.56 cm past its
            # joint): Maya gives no screen place for a point out of the view,
            # so the far end of the search is unknown. Coarse samples first
            # (finer near the end), then the golden section around the best
            n = 48
            xs = [x0 + (x1 - x0) * (k / float(n)) ** 2 for k in range(n + 1)]
            ds = [dist(x) for x in xs]
            k = min(range(n + 1), key=lambda i: ds[i])
            if ds[k] == float("inf"):
                continue
            g = 0.5 * (math.sqrt(5.0) - 1.0)
            a, b = xs[max(0, k - 1)], xs[min(n, k + 1)]
            c, d = b - g * (b - a), a + g * (b - a)
            fc, fd = dist(c), dist(d)
            for _ in range(48):
                if fc < fd:
                    b, d, fd = d, c, fc
                    c = b - g * (b - a)
                    fc = dist(c)
                else:
                    a, c, fc = c, d, fd
                    d = a + g * (b - a)
                    fd = dist(d)
            x = 0.5 * (a + b)
            dx = dist(x)
            if dx > ds[k]:
                x, dx = xs[k], ds[k]
            if best is None or dx < best:
                best, bx = dx, x
        lo, hi = 0.0, L
        count = max(2, min(600, 10 * len(tp.cuts)))
        prev = None
        for i in range(count):
            x = lo + (hi - lo) * i / float(count - 1)
            s = proj(tp.at(x)[0])
            if s is None:
                prev = None
                continue
            if prev is not None:
                (x0, s0), (x1, s1) = prev, (x, s)
                dx, dy = s1[0] - s0[0], s1[1] - s0[1]
                l2 = dx * dx + dy * dy
                t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((ev.screen[0] - s0[0]) * dx
                                                              + (ev.screen[1] - s0[1]) * dy) / l2))
                d = math.hypot(s0[0] + dx * t - ev.screen[0], s0[1] + dy * t - ev.screen[1])
                if best is None or d < best:
                    best, bx = d, x0 + (x1 - x0) * t
            prev = (x, s)
        return bx

    def _tube_key(self, action):
        ed = self.tube_edit
        if ed is None:
            if action == CANCEL and self.tube_stroke is not None:
                self.tube_stroke = None
                self.message = "Tube Path: drag dropped"
                self._changed()
                return True
            return False
        tp = ed["tp"]
        if action in (VALIDATE, ENTER):
            if tp.state() == ed["orig"]:
                self.message = "Tube Path unchanged"
            else:
                self.scene.update(self.editing, self.export_tube(tp))
                self.tube_last = tp
                self.message = "Tube Path modified: %s long, radius %s (Ctrl+Z to undo)%s" % (
                    self._fmt(tp.end - tp.start if not tp.closed else tp.length()), self._fmt(tp.radius()),
                    self._update_note())
            self._end_edit()
            self._changed()
            return True
        if action == CANCEL:
            self._end_edit()
            self.message = "Editing dropped: the Tube Path stays as it was"
            self._changed()
            return True
        if action in (UNDO, REDO):
            src, dst = (ed["undo"], ed["redo"]) if action == UNDO else (ed["redo"], ed["undo"])
            if not src:
                return False
            dst.append(tp.state())
            tp.set_state(src.pop())
            self.message = "Undo" if action == UNDO else "Redo"
            self._changed()
            return True
        return False

    def _tube_hint(self):
        ed = self.tube_edit
        if ed is not None:
            if ed.get("grab") is not None:
                return "Tube Path: the %s follows the cursor" % (
                    "radius" if ed["grab"]["ref"] == "radius" else "%s cut" % ed["grab"]["ref"])
            return "Editing Tube Path  ·  white cuts: start / end along the tube  ·  sand handle: radius  ·  W saves"
        if self.tube_stroke is not None:
            return "Tube Path: drag along the tube, release to keep the stretch between the two ends"
        return ("Tube Path: click a tube of the scan (handle, hose, bar), it is followed both ways  ·  "
                "drag along it: only that stretch")

    def _tube_seg_places(self, tp):
        """Abscissas of the rings of the future mesh (cached for the edit)."""
        ed = self.tube_edit
        around = int(tp.around or 16)
        a, b = tp.span()
        key = (around, tp.along, a, b, tp.scale, len(tp.cuts), tp.length())
        got = ed.get("seg_xs")
        if got is not None and got[0] == key:
            return got[1]
        size = 2.0 * math.pi * tp.radius() / around * tp.along
        xs = tpm._ring_places(tp, a, max(b - a, 1e-9), size)
        ed["seg_xs"] = (key, xs)
        return xs

    def _tube_overlay(self, ov):
        ed = self.tube_edit
        if ed is None:
            ov.keys = TUBE_PATH_KEYS
            st = self.tube_stroke
            if st is not None and len(st["pts"]) >= 2:
                ov.classic = {"curve": [q for q, _n in st["pts"]], "closed": False, "handles": []}
            return ov
        ov.keys = TUBE_EDIT_KEYS
        tp = ed["tp"]
        a, b = tp.span()
        L = tp.length()
        lines = []
        if not tp.closed:
            if a > 1e-6:
                lines.append((tp.centre_line(0.0, a, 12), "trace"))
            if b < L - 1e-6:
                lines.append((tp.centre_line(b, L, 12), "trace"))
            # v0.35.1 (Romain 18 h 38: « si on crée un nouvel anneau il faut que
            # l'ancien reste visible et editable la ou il était dans le tube »):
            # the rings are drawn whole, over the scan (x-ray), the joints in
            # their own colour; lifted a little off the wall the tube shares
            # with the scan
            lines.append((tp.ring(a, 32, 0.06), "ring"))
            lines.append((tp.ring(b, 32, 0.06), "ring"))
            for x, _f in tp.joints:
                lines.append((tp.ring(x, 32, 0.06), "joint"))
        g = ed.get("grab") or {}
        if tp.around or g.get("ref") == "seg":
            # v0.35.0: the segmentation as it will be filled (Ctrl + drag)
            around = int(tp.around or 16)
            for w in tp.wall_lines(around, count=60, lift=0.03):
                lines.append((w, "tube"))
            for x in self._tube_seg_places(tp)[1:-1]:
                lines.append((tp.ring(x, around, 0.03), "tube"))
        else:
            for w in tp.wall_lines(4, lift=0.03):
                lines.append((w, "tube"))
        ov.bevel3d = lines
        hot = (ed.get("grab") or {}).get("ref") or ed.get("hover")
        handles = []
        for ref, q in self._tube_handle_pos():
            handles.append({"p": q, "hot": ref == hot, "sharp": False, "first": False,
                            "sand": ref == "radius"})
        ov.classic = {"curve": tp.centre_line(), "closed": tp.closed, "handles": handles}
        return ov

    # ------------------------------------------------------------ Classic (v0.20)
    def _p3(self, ev):
        """3D -> screen for the Classic handles (the Maya layer gives it)."""
        f = getattr(ev, "project3", None)
        if f is not None:
            return f
        lf = self.access.lifter
        if lf is not None and lf.surface is not None:
            return lambda q: ev.project(lf.frame.to2d(q))
        return lambda q: ev.project((q[0], q[2]))

    def classic_busy(self):
        return self.tool == CLASSIC and not self.classic.empty()

    def set_classic_mode(self, mode):
        """Curve (smooth, through the points) or Linear (straight chords)."""
        if mode not in (cl.SMOOTH, cl.LINEAR):
            raise ValueError(mode)
        self.settings.classic_mode = mode
        self.classic.set_mode(mode)
        self._changed()

    def _classic_reset(self):
        self.classic.load([], [], [], False, self.settings.classic_mode)

    def _classic_press(self, ev):
        if ev.middle:
            return
        ed = self.classic
        proj = self._p3(ev)
        r = ed.press(ev, self.access, proj)
        if r == "closed_new":
            # After a closed loop, a click beside it validates it and starts the next one.
            if not self._classic_validate():
                return
            self.message = "Classic curve validated, next one started"
            r = ed.press(ev, self.access, proj)
        if r == "miss":
            self.message = ("Classic: click on the scan" if self.access.surface is not None
                            else "Classic: click on the ground")
        elif r == "sharp":
            i = ed.c.selected
            self.message = "Sharp corner" if i in ed.c.sharp else "Smooth point"
        self._changed()

    def _classic_move(self, ev):
        if ev.shift != self.shift_held:
            self.shift_held = ev.shift
        ed = self.classic
        if ed.gesture is not None:
            if ed.drag(ev, self.access):
                self._changed()
        elif ed.hover_at(ev.screen, self._p3(ev)):
            self._changed()

    def _classic_release(self, ev):
        r = self.classic.release(ev)
        if r == "closed":
            self.message = "Loop closed: W to validate, or click beside it for the next curve"
        self._changed()

    def _classic_key(self, action):
        ed = self.classic
        c = ed.c
        if action in (VALIDATE, ENTER):
            if action == ENTER and not c.closed and len(c.points) >= 3:
                ed.close()
                self.message = "Loop closed: W to validate, or click beside it for the next curve"
                self._changed()
                return True
            if ed.empty():
                self._warn("Nothing to validate: click on the %s to place points"
                           % ("scan" if self.access.surface is not None else "ground"))
                return False
            if not c.valid():
                self._warn("Classic: place at least 2 points (3 for a loop)")
                return False
            return self._classic_validate()
        if action == CANCEL:
            if ed.cancel_gesture():
                self._changed()
                return True
            if self.editing is not None:
                self._classic_reset()
                self._end_edit()
                self.message = "Editing dropped: the drawing stays as it was"
                self._changed()
                return True
            if ed.clear():
                self.message = "Classic contour cleared (Ctrl+Z brings it back)"
                self._changed()
                return True
            return False
        if action in (BACK, DELETE):
            if ed.gesture is None and ed.remove_point():
                self.message = "Point removed (Ctrl+Z brings it back)"
                self._changed()
                return True
            return False
        if action == UNDO:
            ok = ed.undo_step()
            if ok:
                self.message = "Undo"
                self._changed()
            return ok
        if action == REDO:
            ok = ed.redo_step()
            if ok:
                self.message = "Redo"
                self._changed()
            return ok
        return False

    def export_classic(self, editor=None):
        """Data of the Classic contour as a drawing: the 2D points of the current
        frame (fill, snapping), the 3D line shown, and the contour itself
        (points, normals, sharp corners, mode) to edit it again."""
        ed = editor or self.classic
        acc = self.access
        lf = acc.lifter
        pts3 = ed.drawing_points(acc)
        curve3 = ed.polyline(acc)
        if lf is not None and lf.surface is not None:
            to2 = lf.frame.to2d
        else:
            def to2(q):
                return (q[0], q[2])
        data = {
            "type": CLASSIC,
            "points": [[float(x) for x in to2(q)] for q in pts3],
            "closed": ed.c.closed,
            "refs": {},
            "classic": {"points": [list(map(float, q)) for q in ed.c.points],
                        "normals": [list(map(float, n)) for n in ed.c.normals],
                        "sharp": sorted(ed.c.sharp), "mode": ed.c.mode},
            "curve3d": [list(map(float, q)) for q in curve3],
            "points3d": [list(map(float, q)) for q in pts3],
        }
        if self.guide:
            data["role"] = "guide"
        return data

    def _classic_validate(self):
        ed = self.classic
        if not ed.c.valid():
            return False
        data = self.export_classic()
        if self.editing is not None:
            self.scene.update(self.editing, data)
            self._classic_reset()
            self._end_edit()
            self.message = "Classic curve modified (Ctrl+Z to undo)%s" % self._update_note()
            self._changed()
            return True
        self.scene.create(data)
        self._classic_reset()
        self.message = "Classic curve validated"
        self._changed()
        return True

    def _classic_edit(self, comp_id, data):
        if self.pending is not None:
            self._warn("%s in progress: W to validate or Esc to cancel before editing"
                       % LABELS[self.pending.kind])
            return False
        if self.tool == CLASSIC and not self.classic.empty():
            self._warn("Classic contour in progress: W to validate or Esc to clear it before editing")
            return False
        cd = data.get("classic") or {}
        pts = cd.get("points") or []
        if len(pts) < 2:
            self._warn("Unreadable drawing data: this drawing cannot be edited")
            return False
        self._before_edit = (self.tool, self.guide)
        self.classic.load(pts, cd.get("normals") or [], cd.get("sharp") or [], data.get("closed"),
                          cd.get("mode") or cl.SMOOTH)
        self.editing = comp_id
        self._edit_type = CLASSIC
        self.tool = CLASSIC
        self.guide = data.get("role") == "guide"
        self.gesture = None
        self.message = "Editing: drag the points, Ctrl+click inserts, W saves, Esc leaves it as it was"
        self._changed()
        return True

    def _classic_hint(self):
        ed = self.classic
        c = ed.c
        mode = "Curve" if c.mode == cl.SMOOTH else "Linear"
        if ed.gesture is not None:
            return "Classic: the point follows the %s" % ("scan" if self.access.surface is not None else "ground")
        if not c.points:
            return ("Classic (%s): click to place a point exactly under the cursor  ·  "
                    "nothing follows the mouse between clicks" % mode)
        state = "closed loop" if c.closed else "open curve"
        return ("Classic (%s), %d points, %s: click = point  ·  drag a point: move  ·  Ctrl+click: insert  ·  "
                "Shift+click: sharp corner  ·  first point or Enter: close  ·  W: validate"
                % (mode, len(c.points), state))

    def _classic_overlay(self):
        ed = self.classic
        c = ed.c
        acc = self.access
        off = acc.offset
        curve = ed.polyline(acc) if len(c.points) >= 2 else []
        g = ed.gesture
        active = g["index"] if g is not None else -1
        handles = []
        for i, (p, n) in enumerate(zip(c.points, c.normals)):
            q = (p[0] + n[0] * off, p[1] + n[1] * off, p[2] + n[2] * off) if off else p
            handles.append({"p": q, "hot": i in (ed.hover, c.selected, active), "sharp": i in c.sharp,
                            "first": i == 0 and not c.closed and len(c.points) >= 2})
        return {"curve": curve, "closed": c.closed, "handles": handles}

    def hint(self):
        text = self._hint()
        p = self.pending
        g = self.gesture
        if (p is not None and self.tool != FILLET and not (g and g.get("mode") == "fillet")
                and p.move_handle(self.editing is not None) is not None):
            text += "  ·  drag the center cross to move it"
        if self.editing is not None:
            text = "Editing  ·  " + text
        return "Guide line  ·  " + text if self.guide else text

    def _hint(self):
        if self.tool == CLASSIC:
            return self._classic_hint()
        if self.tool == TUBE_PATH:
            return self._tube_hint()
        if self.tool == BEVEL_PATH:
            if self.bevel_stroke is not None:
                return "Bevel Path: drag along the rounding, release to read it between the two ends"
            return ("Bevel Path: click a rounding of the scan, its two edges are read all along it  ·  "
                    "drag along it: only that stretch")
        p = self.pending
        g = self.gesture
        if g is not None and g["mode"] == "segments":
            return "%d segments  -  drag left: fewer, right: more" % p.segments
        if g is not None and g["mode"] == "stroke":
            if g.get("to_curve"):
                return "Draw Curve, Auto Path: release, the stroke becomes a clean curve"
            return ("Freehand: release to vectorize the stroke" if self.settings.freehand_auto
                    else "Freehand: release to keep the stroke")
        if g is not None and g["mode"] == "fillet":
            return "Bevel point: drag for the radius, release to save"
        if p is None and self.fit_active():
            if self.tool == CIRCLE:
                return "Circle: click a round shape of the scan (its flat top or its side)"
            if self.tool == ARC:
                return "Arc: click a curved side of the scan"
            return ("Bevel: click the second flat side" if self.fit_a is not None
                    else "Bevel: click the first flat side of the corner")
        if p is None:
            return {
                ARC: "Arc: click for the start",
                BEVEL: "Bevel: click for the start",
                FILLET: "Bevel point: press on a corner of a polyline, path or rectangle, then drag",
                SEGMENT: "Segment: click for the start (or click-drag)",
                FREEHAND: "Freehand: press and draw like a pencil",
                TRACE: "Polyline: click for the first point",
                CURVE: ("Draw Curve: click a point (click-drag: pull its handles)"
                        if self.settings.curve_mode == "points" else CURVE_MODE_HINTS[self.settings.curve_mode]),
                CIRCLE: {"edge": "Circle: click a point of its edge (or click-drag across)",
                         "corner": "Circle: click for a corner of its square (or click-drag), like a rectangle"
                         }.get(self.settings.circle_from, "Circle: click for the center (or click-drag)"),
                RECT: "Rectangle: click for a corner (or click-drag)",
            }[self.tool]
        if p.kind == SEGMENT and p.editable_curve() and self.editing is None:
            return ("Segment, %d segments: grab the curve to bend it, click further on to "
                    "chain the next one, W to finish" % p.segments)
        if p.kind == FREEHAND and p.editable_curve():
            return ("Freehand: drag a point to move it  ·  Ctrl+click a point: remove it  ·  "
                    "Shift + drag from a point: continue the stroke  ·  W to validate")
        if p.editable_curve():
            return ("%s, %d segments: grab the curve to bend it, Shift + middle drag "
                    "for the segments, W to validate" % (LABELS[p.kind], p.segments))
        if p.kind == SEGMENT:
            return "Segment: click for the end"
        if p.kind == RECT:
            if len(p.points) < 2:
                return "Rectangle: click for the opposite corner"
            if p.bevel_radius() > 0:
                return ("Rectangle, bevel %d segments: Shift + middle drag for the segments, "
                        "pull the sand handle for the radius, W to validate" % p.segments)
            return "Rectangle ready: pull the sand handle of the corner to round it (bevel), W to validate"
        if p.kind == CIRCLE:
            if len(p.points) < 2:
                return (("Circle: click the opposite corner" if p.corner else
                         "Circle: click the opposite side of the edge") if p.edge is not None
                        else "Circle: click for the radius")
            return "Circle %d segments: Shift + middle drag to adjust, W to validate" % p.segments
        if p.kind == ARC:
            if len(p.points) < 2:
                return "Arc: click for the end"
            if len(p.points) < 3:
                return "Arc: click a point it goes through to bend it"
            return ("Arc %d segments: drag a point to adjust, Shift + middle drag for the "
                    "segments, W to validate" % p.segments)
        if p.kind == BEVEL:
            if len(p.points) < 2:
                return "Bevel: click for the corner"
            if len(p.points) < 3:
                return "Bevel: click for the end"
            return ("Bevel %d segments: pull the sand handle for the radius, Shift + middle drag "
                    "for the segments, W to validate" % p.segments)
        if p.kind == CURVE:
            if g is not None and g["mode"] == "place" and g.get("dragging"):
                return "Draw Curve: drag to shape the curve through this point, release to keep it"
            if p.closed:
                return ("Closed curve: drag a point or a sand handle to correct it, Ctrl+click a point: "
                        "remove it, W to validate")
            if p.mode not in ("points", "lazy"):
                return CURVE_MODE_HINTS[p.mode] + "  ·  1st point: close  ·  W"
            return ("Draw Curve: click: next point (curved)  ·  Shift+click: straight  ·  click-drag: "
                    "pull the handles  ·  sand handles: correct  ·  Ctrl+click a point: remove  ·  "
                    "1st point: close  ·  W")
        if p.closed:
            return "Closed polyline: W to validate, Backspace to open it again"
        if len(p.points) >= 3:
            return "Polyline: click to continue, click the 1st point to close, W to validate"
        return "Polyline: click for the next point, W to validate"

    def _fmt(self, v):
        return "%.2f %s" % (v, self.unit)

    def overlay(self):
        ov = self._overlay()
        if self.assist is not None:
            # v0.36.0: Claude's proposals, over the scan, until W / Esc
            ov.bevel3d = list(ov.bevel3d or []) + [(ln, "assist") for it in self.assist["items"]
                                                   for ln in it["lines"]]
            ov.keys = ASSIST_KEYS
        return ov

    @staticmethod
    def _linear_tag(p, i):
        """v0.41.13 (Romain, 7 déc 17 h 13: « matérialise les points linear en carré
        plutôt que rond »): "_sq" for a Pen point with no handle and not rounded."""
        if p.kind != CURVE or p.mode != "pen" or i in (p.fillets or {}):
            return ""
        t = (p.tangents or {}).get(i, (0.0, 0.0))
        return "_sq" if abs(t[0]) + abs(t[1]) <= 1e-12 else ""

    def _overlay(self):
        ov = Overlay(active=True, tool_label=self.label() if self.guide else LABELS[self.tool],
                     hint=self.hint(), message=self.message, guide=self.guide)
        if self.tool == CLASSIC:
            ov.keys = CLASSIC_KEYS
            ov.classic = self._classic_overlay()
            return ov
        if self.tool == TUBE_PATH:
            return self._tube_overlay(ov)
        if self.tool == BEVEL_PATH:
            ov.keys = BEVEL_PATH_KEYS
            st = self.bevel_stroke
            if st is not None and len(st["pts"]) >= 2:
                ov.classic = {"curve": [q for q, _n in st["pts"]], "closed": False, "handles": []}
            return ov
        # v0.30.2 (PC test, Romain 15 h 44 « points volants »): the snap points are
        # drawn through the scan (x-ray), those of the far side too; only the ones
        # around the cursor are shown, where a snap can happen.
        # v0.39.5 (Romain, 7 déc 8 h 09: « il reste encore de petits points qui
        # apparaissent parfois »): the snap targets around the cursor are no longer
        # drawn (lifted along the axis, they fell beside the lines seen from 3/4);
        # a snap still shows, on the point it takes
        ov.scene_points = []
        p = self.pending
        g = self.gesture
        h = self.hover
        ov.cursor = h
        hot = h.ref if (h is not None and h.kind == "pending" and g is None) else None
        if g is not None and g["mode"] == "grab":
            hot = g["index"]

        if g is not None and g["mode"] == "stroke":
            ov.raw_stroke = (sp.polyline(g["keep"], 24) if g.get("keep") else []) + list(g["raw"])
            if g.get("rope") is not None:
                ov.control_lines.append(g["rope"])       # v0.39.0 Lazy Stroke: the rope to the mouse
        elif p is not None and p.editable_curve():
            line, closed = p.polyline()
            ov.pending_line, ov.pending_closed = line, closed
            if not (p.kind == FREEHAND and self._on_scan()):
                # v0.38.7: on a scan the line drawn is the one saved, no second
                # thin curve laid apart from it (the PC test measured one for the other)
                ov.smooth_curve = sp.polyline(p.ctrl, 24)
            last = len(line) - 1 if not closed else 0
            ov.handles = [(pt, "fixed" if i in (0, last) else "mobile") for i, pt in enumerate(line)]
            if p.controls_visible():
                for i in range(len(p.ctrl) - 1):
                    ov.control_lines.append((p.ctrl[i], p.ctrl[i + 1]))
                for i in range(1, len(p.ctrl) - 1):
                    ov.handles.append((p.ctrl[i], "tangent"))
            if isinstance(hot, tuple) and hot[0] != "move":
                hp = p.ref_pos(hot)
                if hp is not None:
                    ov.handles.append((hp, "grip" if hot[0] == "curve" else "hot"))
            ov.badges.append((_badge_anchor(p), str(p.segments)))
        elif p is not None:
            self._anchor_derived(p)
            self._float_handles(p)
            line, closed = p.polyline()
            ov.pending_line, ov.pending_closed = line, closed
            if p.kind == CIRCLE and len(p.points) == 2:
                ov.reference_circle = (p.points[0], p.radius())
                ov.center = p.points[0]
                ov.handles = [(pt, "fixed" if i == 0 else "mobile") for i, pt in enumerate(line)]
                if hot is not None:
                    ov.handles.append((p.points[hot], "hot"))
                ov.badges.append(((p.points[0][0], p.points[0][1]), str(p.segments)))
            elif p.kind == RECT and len(p.points) == 2:
                ov.handles = [(pt, "mobile") for pt in line if all(geo.dist(pt, q) > 1e-9 for q in rect_corners(*p.points))]
                ov.handles += [(pt, "hot" if i == hot else "point") for i, pt in enumerate(p.points)]
                grip = p.bevel_grip()
                ov.handles.append((grip, "hot" if hot == ("bevel", 0) else "tangent"))
                if p.bevel_radius() > 0:
                    ov.badges.append((p._rect_frame()[0], str(p.segments)))  # au coin, hors de l'arc
                if g is not None and g["mode"] == "grab" and g["index"] == ("bevel", 0) and g["dragging"]:
                    ov.cursor_label = "bevel " + self._fmt(p.bevel_radius())
                if g is not None and g["mode"] == "fillet":
                    ov.handles.append((self._fillet_corner_pos(g), "hot"))
                    ov.cursor_label = "corner radius " + self._fmt(self._fillet_radius(g))
            else:
                ov.handles = []
                if ((p.kind in (ARC, BEVEL) and len(p.points) == 3) or p.fillets) and p.bevel_edit is None:
                    # Sommets du futur maillage le long de l'arc / des bevels.
                    ov.handles = [(pt, "mobile") for pt in line
                                  if all(geo.dist(pt, q) > 1e-9 for q in p.points)]
                ov.handles += [(pt, ("hot" if i == hot else "point") + self._linear_tag(p, i))
                               for i, pt in enumerate(p.points)]
                if p.bevel_edit is not None:
                    for ref, pos in p.bevel_edit.get("handles") or ():
                        ov.handles.append((pos, "hot" if hot == ref else ("bevel_cut" if ref[0] == "cut" else "bevel_edge")))
                    ov.bevel3d = self._bevel_preview(p)
                if p.kind == CURVE:
                    for ref, pos in p.curve_handles():
                        ov.control_lines.append((p.points[ref[1]], pos))
                        ov.handles.append((pos, "hot" if hot == ref else "tangent"))
                    if p.mode == "rounded":
                        # v0.39.2: on the curve, the handle that moves a corner; away
                        # from it (the corner itself, sand), the one of its radius
                        ov.handles = [hd for hd in ov.handles if hd[1] == "mobile"]
                        grabs = p.grab_points()
                        for ref, pos in grabs:
                            kind = "tangent" if isinstance(ref, tuple) and ref[0] == "rad" else "point"
                            ov.handles.append((pos, "hot" if hot == ref else kind))
                            if isinstance(ref, tuple) and ref[0] == "rad":
                                mid = p.round_mid(ref[1])
                                if mid is not None:
                                    ov.control_lines.append((pos, mid))
                        if g is not None and g["mode"] == "grab" and g["dragging"] and isinstance(
                                g["index"], tuple) and g["index"][0] == "rad":
                            ov.cursor_label = "radius " + self._fmt(p.corner_radius(g["index"][1]))
                        elif g is not None and g["mode"] == "radius":
                            ov.cursor_label = "radius " + self._fmt(p.bevel_radius())
                    if p.mode == "pen":
                        # v0.40.1: a rounded point's handle (yellow, on its arc):
                        # drag = radius, Ctrl + drag = its segments (the badge)
                        for i in sorted(p.fillets):
                            gr = p.pen_round_grip(i)
                            if gr is None:
                                continue
                            ref = ("prad", i)
                            ov.handles.append((gr[0], "hot" if hot == ref else "tangent"))
                            ov.badges.append((gr[0], str(p.pen_round_segments(i))))
                        if g is not None and g["mode"] == "grab" and g["dragging"] and isinstance(
                                g["index"], tuple) and g["index"][0] == "prad":
                            ov.cursor_label = "radius " + self._fmt(g.get("prad_r", 0.0))
                        elif g is not None and g["mode"] == "prad_seg":
                            ov.cursor_label = "%d segments" % p.pen_round_segments(g["index"])
                    if p.span_count() and len(line) > 2:
                        ov.badges.append((line[len(line) // 2], str(p.segments)))
                if p.kind == CIRCLE and p.edge is None:
                    ov.center = p.points[0]
                if p.kind == ARC and len(p.points) == 3:
                    ov.badges.append((line[len(line) // 2], str(p.segments)))
                if p.kind == BEVEL and len(p.points) == 3:
                    ov.control_lines += [(p.points[0], p.points[1]), (p.points[1], p.points[2])]
                    ov.handles.append((p.bevel_grip(), "hot" if hot == ("bevel", 0) else "tangent"))
                    if p.bevel_radius() > 0:
                        ov.badges.append((p.points[1], str(p.segments)))
                    if g is not None and g["mode"] == "grab" and g["index"] == ("bevel", 0) and g["dragging"]:
                        ov.cursor_label = "bevel " + self._fmt(p.bevel_radius())
                if g is not None and g["mode"] == "fillet":
                    ov.handles.append((self._fillet_corner_pos(g), "hot"))
                    ov.cursor_label = "bevel " + self._fmt(self._fillet_radius(g))

            # v0.32.0 (PC test of 0.31.0): no line to the cursor while a Bevel Path is
            # edited (its corners are moved, not added to)
            ghost_target = (h.pos if (h is not None and g is None and p.needs_more() and p.bevel_edit is None
                                      and not self._edit_only())     # v0.40.3: edit mode, nothing to add
                            else None)
            if ghost_target is not None and p.points:
                last = p.points[-1]
                ov.ghost_lines.append((last, ghost_target))
                if p.kind == RECT:
                    c = rect_corners(last, ghost_target)
                    ov.ghost_lines = [(c[k], c[(k + 1) % 4]) for k in range(4)]
                    ov.cursor_label = "%s x %s" % (self._fmt(abs(ghost_target[0] - last[0])),
                                                   self._fmt(abs(ghost_target[1] - last[1])))
                elif p.kind == CIRCLE and p.edge is not None and p.corner:
                    c, rim = self.corner_circle(p.edge, ghost_target)
                    r = geo.dist(c, rim)
                    ov.ghost_circle = (c, r)
                    ov.cursor_label = "diameter " + self._fmt(2 * r)
                elif p.kind == CIRCLE and p.edge is not None:
                    a = p.edge
                    mid = ((a[0] + ghost_target[0]) * 0.5, (a[1] + ghost_target[1]) * 0.5)
                    ov.ghost_circle = (mid, geo.dist(a, ghost_target) * 0.5)
                    ov.cursor_label = "diameter " + self._fmt(geo.dist(a, ghost_target))
                elif p.kind == CIRCLE:
                    ov.ghost_circle = (p.points[0], geo.dist(p.points[0], ghost_target))
                    ov.cursor_label = "radius " + self._fmt(geo.dist(last, ghost_target))
                elif p.kind == CURVE and p.mode == "arcs" and len(p.points) >= 2:
                    # v0.39.0 Tangent Arcs: the next arc, tangent, to the cursor
                    d = p.arc_dir_at(len(p.points) - 1)
                    pts, _d = tangent_arc(last, d, ghost_target, max(p.segments, 6))
                    ov.ghost_lines = []
                    ov.ghost_strips.append([last] + pts)
                    ov.cursor_label = ""
                elif p.kind == ARC and len(p.points) == 2:
                    # L'arc fantôme passe par le curseur.
                    ov.ghost_lines = []
                    ov.ghost_strips.append(geo.arc_points(p.points[0], ghost_target, p.points[1],
                                                          max(p.segments, 12)))
                    ov.cursor_label = ""
                else:
                    ov.cursor_label = self._fmt(geo.dist(last, ghost_target))
            elif g is not None and g["mode"] in ("place", "grab") and g["dragging"] and len(p.points) >= 2:
                i = g["index"]
                if p.kind == CIRCLE:
                    ov.cursor_label = (("diameter " + self._fmt(2 * p.radius())) if p.edge is not None
                                       else "radius " + self._fmt(p.radius()))
                elif isinstance(i, int) and i > 0:
                    ov.cursor_label = self._fmt(geo.dist(p.points[i - 1], p.points[i]))
        if p is not None and not (g is not None and g["mode"] in ("stroke", "fillet")):
            mh = p.move_handle(self.editing is not None)
            if mh is not None:
                ov.handles.append((mh, "move_hot" if hot == ("move", 0) else "move"))
                if g is not None and g["mode"] == "grab" and g["index"] == ("move", 0) and g["dragging"]:
                    o = g["origin"][0]
                    ov.cursor_label = "move " + self._fmt(geo.dist(o, p.points[0]))
        if self.fitter is not None:
            ov.fit_region = self.fit_region()
        if p is None and self.tool == FILLET and self.fillet_hover is not None:
            ov.handles.append((self.fillet_hover, "hot"))
            ov.cursor_label = "drag to round this corner"
        ov.seg_dots = self.seg_dots_shown()
        ins = getattr(self, "_insert_hover", None)
        if ins is not None and g is None and self.shift_held and p is not None:
            ov.handles.append((ins[1], "insert"))
            ov.cursor_label = "+"
        if not ov.seg_dots:
            ov.handles = [hd for hd in ov.handles if hd[1] != "mobile"]
        # WZX: while Segments change, every point of the line is marked (on the laid line)
        ov.seg_marks = bool(self.settings.seg_dots_on_change and ov.seg_dots and p is not None
                            and p.kind in self.DRAW_KINDS)
        if self.settings.seg_dots_on_change and p is not None and p.kind == CURVE:
            ov.fillet_marks = p.fillet_marks()
        if g is not None and g["mode"] == "segments":
            ov.segment_gesture = True
            ov.cursor_label = "%d segments" % p.segments
        elif p is not None and p.segmentable() and g is None and self.shift_held and self._insert_hover is None:
            ov.cursor_label = "Shift + middle drag: %d segments" % p.segments
        gi = self._gizmo_point()
        if gi is None:
            self._gizmo_last = None
        elif self._project is not None:
            try:
                self._gizmo_axes(self._project, getattr(self, "_project3", None))
            except Exception:  # noqa: BLE001
                pass
        on_scan = False
        if gi is not None:
            hot = g["axis"] if (g is not None and g["mode"] == "axis") else self._gizmo_hover
            up = None
            if self.heights_on() or self.offset_on():
                try:
                    up = self._up_at(p.points[gi])
                except Exception:  # noqa: BLE001
                    up = None
            on_scan = self.offset_on()
        if gi is not None and not (on_scan and not self.settings.offset_arrow):
            ov.gizmo = {"at": p.points[gi], "axes": [] if on_scan else [(1.0, 0.0), (0.0, 1.0)], "hot": hot,
                        "px": self.GIZMO_PX, "up": up, "offset": on_scan}
        return ov
