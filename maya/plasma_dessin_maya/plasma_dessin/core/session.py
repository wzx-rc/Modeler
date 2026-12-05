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
import math
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from . import spline as sp
from . import geometry as geo

SEGMENT = "segment"
FREEHAND = "freehand"
TRACE = "trace"
CIRCLE = "circle"
RECT = "rect"
ARC = "arc"       # arc de cercle : départ, arrivée, point de passage
BEVEL = "bevel"   # angle arrondi : départ, coin, arrivée + rayon
KINDS = (SEGMENT, FREEHAND, TRACE, RECT, CIRCLE, ARC, BEVEL)
PATH = "path"   # chemin : courbes jointes bout à bout (pas un outil de dessin)
FILLET = "fillet"  # outil « Bevel point » : arrondit un coin d'un dessin déjà validé
LABELS = {SEGMENT: "Segment", FREEHAND: "Main levée", TRACE: "Tracé", RECT: "Rectangle",
          CIRCLE: "Cercle", ARC: "Arc", BEVEL: "Bevel", PATH: "Chemin", FILLET: "Bevel point"}


def rect_corners(a, b):
    """Rectangle aligné sur X et Z, défini par deux coins opposés."""
    return [a, (b[0], a[1]), b, (a[0], b[1])]
CURVES = (SEGMENT, FREEHAND)

VALIDATE = "validate"
CANCEL = "cancel"
BACK = "back"
GUIDE = "guide"   # bascule ligne de bord / ligne guide

KEYS_HELP = ("W valider   Échap annuler   Retour arrière : étape précédente   G : ligne guide   "
             "Maj + bouton milieu : segments   Ctrl : sans accroche")

Vec2 = Tuple[float, float]


@dataclass
class Settings:
    grid_snap: bool = True
    grid_step: float = 1.0
    point_snap: bool = True
    snap_px: float = 12.0
    drag_px: float = 4.0
    px_per_segment: float = 12.0
    circle_segments: int = 16
    circle_min: int = 3
    circle_max: int = 64
    curve_min: int = 1
    curve_max: int = 64
    freehand_px_per_segment: float = 40.0  # densité initiale d'un trait main levée
    freehand_tolerance_px: float = 5.0     # écart maximal toléré par la vectorisation
    stroke_step_px: float = 2.0
    arc_segments: int = 8
    fillet_segments: int = 6               # outil Bevel point
    min_length: float = 1e-4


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


def _copy(ctrl):
    return list(ctrl) if ctrl is not None else None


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

    # ------------------------------------------------------------ état
    def needs_more(self):
        if self.kind == TRACE:
            return not self.closed
        if self.kind == FREEHAND:
            return self.ctrl is None
        if self.kind in (ARC, BEVEL):
            return len(self.points) < 3
        return len(self.points) < 2

    def editable_curve(self):
        return self.kind in CURVES and self.ctrl is not None

    def segmentable(self):
        if self.kind == RECT:
            return len(self.points) == 2 and self.bevel > 0
        if self.kind == BEVEL:
            return len(self.points) == 3 and self.bevel > 0
        if self.kind == ARC:
            return len(self.points) == 3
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
        if self.kind == BEVEL:
            if len(self.points) < 3:
                return 0.0
            return max(0.0, min(self.bevel, self._corner_frame()[3]))
        if len(self.points) < 2:
            return 0.0
        return min(self.bevel, self._rect_frame()[2])

    def bevel_grip(self):
        """Poignée au milieu de l'arc du coin : la tirer vers l'intérieur arrondit."""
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

    def set_bevel_from(self, pos):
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

    def polyline(self):
        """Points de la ligne résultante et indicateur de fermeture."""
        if self.kind == CIRCLE:
            if len(self.points) < 2:
                return [], False
            pts = geo.circle_points(self.points[0], self.radius(), self.phase(), self.segments)
            pts[0] = self.points[1]  # le point de phase reste exactement fixe
            return pts, True
        if self.editable_curve():
            return sp.resample(self.ctrl, self.segments), False
        if self.kind == RECT:
            if len(self.points) < 2:
                return [], False
            corners = rect_corners(self.points[0], self.points[1])
            r = self.bevel_radius()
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
        if not self.editable_curve():
            return list(enumerate(self.points))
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
                return False, "Dessine d'abord le trait"
            return True, ""
        if self.kind == RECT:
            if len(self.points) < 2:
                return False, "Place le coin opposé du rectangle"
            a, b = self.points
            if abs(a[0] - b[0]) < min_length or abs(a[1] - b[1]) < min_length:
                return False, "Rectangle plat : écarte les deux coins sur X et sur Z"
            return True, ""
        if self.kind in (SEGMENT, CIRCLE):
            if len(self.points) < 2:
                return False, ("Place l'arrivée du segment" if self.kind == SEGMENT
                               else "Place le rayon du cercle")
            if geo.dist(self.points[0], self.points[1]) < min_length:
                return False, "Composant de taille nulle"
            return True, ""
        if self.kind == ARC:
            if len(self.points) < 3:
                return False, ("Place l'arrivée de l'arc" if len(self.points) < 2
                               else "Place un point de passage pour courber l'arc")
            if geo.dist(self.points[0], self.points[1]) < min_length:
                return False, "Arc de taille nulle"
            return True, ""
        if self.kind == BEVEL:
            if len(self.points) < 3:
                return False, ("Place le coin du bevel" if len(self.points) < 2
                               else "Place l'arrivée du bevel")
            if self._corner_frame()[2] is None:
                return False, "Bevel plat : les trois points sont alignés ou confondus"
            return True, ""
        need = 3 if self.closed else 2
        if len(self.points) < need:
            return False, "Un tracé a besoin d'au moins deux points"
        return True, ""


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
    guide: bool = False   # les lignes dessinées sont des lignes guides (autre couleur)
    lift: Optional[Callable] = None  # mesh source : (x, z) -> (x, y, z) relevé sur le scan
    drape: Optional[Callable] = None  # mesh source : polyligne (x, z) -> ligne 3D qui épouse le scan
    plane_grid: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = field(default_factory=list)
    plane_quad: List[Tuple[float, float, float]] = field(default_factory=list)  # 4 coins du plan net
    mode: str = ""   # « DESSIN LIBRE » ou « PLAN NET : ON », affiché en grand dans la vue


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
                    bevel=float(bevel.get("radius", 0.0)))
    elif kind in CURVES and data.get("control_polygon"):
        ctrl = [tuple(q) for q in data["control_polygon"]]
        p = Pending(kind, [ctrl[0], ctrl[-1]], segments=int(data.get("segments", max(1, len(pts) - 1))),
                    ctrl=ctrl)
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
    elif data.get("base_points"):
        p = Pending(TRACE, [tuple(q) for q in data["base_points"]], closed=bool(data.get("closed")),
                    fillets={int(k): float(v) for k, v in (data.get("fillets") or {}).items()},
                    fillet_segments=int(data.get("fillet_segments", 6)))
    else:
        p = Pending(TRACE, pts, closed=bool(data.get("closed")))
    p.refs = {k: v for k, v in refs.items() if k in ("start", "end") or (isinstance(k, int) and k < len(p.points))}
    return p, guide


class Session:
    def __init__(self, scene, settings=None, on_change=None):
        self.scene = scene
        self.settings = settings or Settings()
        self.on_change = on_change
        self.tool = SEGMENT
        self.pending: Optional[Pending] = None
        self.hover: Optional[Target] = None
        self.gesture: Optional[dict] = None
        self.message = ""
        self.shift_held = False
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

    # ------------------------------------------------------------ utilitaires
    def _changed(self):
        if self.on_change:
            self.on_change()

    def _warn(self, text):
        self.message = text
        self._changed()

    def _set_point(self, index, target):
        p = self.pending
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
        if self.pending is not None:
            self._warn("%s en cours : W pour valider ou Échap pour annuler avant d'éditer"
                       % LABELS[self.pending.kind])
            return False
        try:
            p, guide = pending_from_data(data)
        except (KeyError, IndexError, TypeError, ValueError):
            self._warn("Données de dessin illisibles : ce dessin ne peut pas être édité")
            return False
        self._before_edit = (self.tool, self.guide)
        self.pending = p
        self.editing = comp_id
        self._edit_type = data.get("type")
        self.tool = p.kind
        self.guide = guide
        self.gesture = None
        self.message = "Édition : déplace les points, W pour enregistrer, Échap pour laisser tel quel"
        self._changed()
        return True

    def _update_note(self):
        """Ce que la scène a refait après la modification (maillages liés)."""
        note = getattr(self.scene, "update_note", None)
        try:
            text = note() if callable(note) else ""
        except Exception:  # noqa: BLE001
            text = ""
        return " · " + text if text else ""

    def _end_edit(self):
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
            if s.grid_snap and s.grid_step > 0:
                return Target(geo.snap_to_grid(ev.world, s.grid_step), "grid")
        return Target(ev.world, "free")

    # ------------------------------------------------------------ commandes
    def set_tool(self, kind):
        if kind not in LABELS or kind == PATH:
            raise ValueError(kind)
        if self.pending is not None and self.pending.kind != kind:
            self._warn("%s en cours : W pour valider ou Échap pour annuler avant de changer"
                       % LABELS[self.pending.kind])
            return False
        self.tool = kind
        self.message = ""
        self._changed()
        return True

    def set_guide(self, on):
        """Les lignes suivantes (et celle en cours) sont des lignes guides."""
        self.guide = bool(on)
        self.message = ("Ligne guide : elle orientera le remplissage sans en être un bord"
                        if self.guide else "Ligne de bord")
        self._changed()

    def label(self, kind=None):
        text = LABELS[kind or self.tool]
        return text + " guide" if self.guide else text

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
            p.segments = geo.clamp(int(n), lo, hi)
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

    def set_shift(self, held):
        if held == self.shift_held:
            return
        self.shift_held = held
        if not held and self.gesture and self.gesture["mode"] == "segments":
            self.gesture = None
        self._changed()

    # ------------------------------------------------------------ souris
    def on_leave(self):
        if self.gesture is None:
            self.hover = None
            self._changed()

    def on_press(self, ev):
        self.message = ""
        self.gesture = None
        s = self.settings
        p = self.pending
        if ev.middle:
            # Bouton du milieu : seul Maj + milieu sert (segments). Sans Maj, rien
            # (Alt + milieu reste la caméra de Maya, qui ne nous parvient pas).
            if not ev.shift:
                return
            if p is not None and p.segmentable():
                self.gesture = {"mode": "segments", "x0": ev.screen[0], "n0": p.segments}
                self._changed()
            elif p is not None and p.kind == RECT and len(p.points) == 2:
                self._warn("Arrondis d'abord un coin (poignée sable), puis Maj + bouton milieu pour ses segments")
            elif p is not None and p.kind in (CIRCLE, SEGMENT):
                self._warn("Place d'abord le second point, puis Maj + bouton milieu pour les segments")
            else:
                self._warn("Maj + bouton milieu règle les segments d'un composant déjà tracé")
            return
        if ev.world is None:
            self._warn("Le curseur ne vise pas le sol")
            return
        if self.tool == FILLET and p is None:
            self._press_fillet(ev)
            return
        t = self.resolve(ev)
        if t is None:
            return
        self.hover = t
        if t.kind == "pending":
            self.gesture = {"mode": "grab", "index": t.ref, "press": ev.screen,
                            "dragging": False, "origin": list(p.points),
                            "ctrl": _copy(p.ctrl), "bent": p.bent,
                            "refs": dict(p.refs)}
            self._changed()
            return
        if p is None and self.tool == FREEHAND:
            start = self._snap_existing(ev) or Target(ev.world, "free")
            p = self.pending = Pending(FREEHAND, [start.pos])
            if start.kind == "point":
                p.refs["start"] = start.ref
            self.gesture = {"mode": "stroke", "raw": [start.pos], "screen": [ev.screen],
                            "press": ev.screen}
        elif p is None:
            p = self.pending = Pending(self.tool, [t.pos], segments=(
                s.circle_segments if self.tool == CIRCLE else 4 if self.tool in (RECT, BEVEL)
                else s.arc_segments if self.tool == ARC else s.curve_min))
            if t.kind == "point":
                p.refs[0] = t.ref
            self.gesture = {"mode": "place", "index": 0, "first": True,
                            "press": ev.screen, "dragging": False}
        elif p.needs_more() and p.kind != FREEHAND:
            p.points.append(t.pos)
            if t.kind == "point":
                p.refs[len(p.points) - 1] = t.ref
            p.sync()
            self.gesture = {"mode": "place", "index": len(p.points) - 1, "first": False,
                            "press": ev.screen, "dragging": False}
        else:
            self._warn("%s prêt : W pour valider, Échap pour annuler" % LABELS[p.kind])
            return
        self._changed()

    def on_move(self, ev):
        s = self.settings
        g = self.gesture
        p = self.pending
        if ev.shift != self.shift_held:
            self.shift_held = ev.shift
        if g is not None and g["mode"] == "segments":
            # Le compteur suit la souris (pas d'accroche pendant ce geste).
            self.hover = Target(ev.world, "free") if ev.world is not None else self.hover
            if not ev.shift:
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
        if g is not None and g["mode"] == "stroke":
            if ev.world is not None and geo.dist(ev.screen, g["screen"][-1]) >= s.stroke_step_px:
                g["raw"].append(ev.world)
                g["screen"].append(ev.screen)
            self.hover = Target(ev.world, "free") if ev.world is not None else None
            self._changed()
            return

        in_gesture = g is not None
        t = self.resolve(ev, include_pending=not in_gesture)
        if t is not None:
            self.hover = t
        if not in_gesture or t is None:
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
            elif g["mode"] == "grab":
                ref = g["index"]
                if isinstance(ref, tuple) and ref[0] == "bevel":
                    p.set_bevel_from(ev.world)
                elif isinstance(ref, tuple):
                    self._grab_curve(ref, t, ev, g)
                else:
                    if p.kind == CIRCLE and ref == 0:
                        # Saisir le centre déplace tout le cercle (rayon et phase gardés).
                        o = g["origin"]
                        d = (t.pos[0] - o[0][0], t.pos[1] - o[0][1])
                        p.points[1] = (o[1][0] + d[0], o[1][1] + d[1])
                        p.refs.pop(1, None)
                    self._set_point(ref, t)
        self._changed()

    # ------------------------------------------------------------ outil Bevel point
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
            self._warn("Bevel point : presse sur un coin d'un tracé, d'un chemin ou d'un rectangle, puis glisse")
            return
        snap = best[1]
        if self.begin_edit is None or not self.begin_edit(snap.comp_id):
            if self.pending is None and not self.message:
                self._warn("Ce dessin ne peut pas être édité ici")
            return
        p = self.pending
        index = None
        if p.kind in (RECT, BEVEL):
            index = "bevel"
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
                self._warn("Bevel point : ce point est un bout de ligne, pas un coin")
            elif kind == SEGMENT:
                self._warn("Bevel point : joins d'abord les segments avec « Créer un chemin », "
                           "puis arrondis le coin du chemin")
            else:
                self._warn("Bevel point : seulement sur un coin de tracé, de chemin, de bevel ou de rectangle")
            return
        # Après l'édition d'un clic, on revient à l'outil Bevel point.
        self._before_edit = (FILLET, self._before_edit[1] if self._before_edit else self.guide)
        if index != "bevel":
            p.fillet_segments = self.settings.fillet_segments
        elif p.bevel <= 0:
            p.segments = self.settings.fillet_segments
        self.gesture = {"mode": "fillet", "index": index, "press": ev.screen, "dragging": False,
                        "bevel": p.bevel, "fillets": dict(p.fillets)}
        self.message = ""
        self._changed()

    def _fillet_corner_pos(self, g):
        p = self.pending
        if g["index"] == "bevel":
            return p._rect_frame()[0] if p.kind == RECT else p.points[1]
        return p.points[g["index"]]

    def _drag_fillet(self, g, world):
        """Le retrait du bevel le long des côtés vaut la distance coin-curseur."""
        p = self.pending
        d = geo.dist(self._fillet_corner_pos(g), world)
        if g["index"] == "bevel":
            if p.kind == RECT:
                p.bevel = min(d, p._rect_frame()[2])           # coin droit : rayon = retrait
            else:
                theta = p._corner_frame()[2]
                p.bevel = 0.0 if theta is None else min(d * math.tan(theta / 2.0), p._corner_frame()[3])
            return
        i = g["index"]
        n = len(p.points)
        a, b, c = p.points[i - 1], p.points[i], p.points[(i + 1) % n]
        theta = geo.corner_angle(a, b, c)
        if theta is None or theta < 1e-3 or abs(theta - math.pi) < 1e-3:
            return
        retrait = min(d, min(geo.dist(a, b), geo.dist(b, c)) / 2.0)
        r = retrait * math.tan(theta / 2.0)
        if r <= 1e-9:
            p.fillets.pop(i, None)
        else:
            p.fillets[i] = r

    def _fillet_radius(self, g):
        p = self.pending
        if g["index"] == "bevel":
            return p.bevel_radius()
        return p.fillets.get(g["index"], 0.0)

    def _finish_fillet(self, g):
        p = self.pending
        if not g["dragging"]:
            self.pending = None
            self._end_edit()
            self._warn("Bevel point : presse sur le coin et glisse pour régler le rayon")
            return
        r = self._fillet_radius(g)
        if self.on_key(VALIDATE):
            note = self.message.split(")", 1)[1] if ")" in self.message else ""
            self.message = ("Coin arrondi, rayon %s (Ctrl+Z pour revenir)" % self._fmt(r) if r > 0
                            else "Coin remis vif (Ctrl+Z pour revenir)") + note
            self._changed()

    def _grab_curve(self, ref, t, ev, g):
        p = self.pending
        # Ancres : accroche normale ; poignées et milieux : libres (pas de saut de grille).
        pos = t.pos if ref[0] == "a" else ev.world
        p.bent = g["bent"]
        p.move_curve(ref, pos, g["ctrl"])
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
        end = self._snap_existing(ev)
        if end is not None:
            raw = raw + [end.pos]
            screen = screen + [ev.screen]
            p.refs["end"] = end.ref
        screen_len = sum(geo.dist(screen[i], screen[i + 1]) for i in range(len(screen) - 1))
        world_len = sum(geo.dist(raw[i], raw[i + 1]) for i in range(len(raw) - 1))
        ctrl = None
        if screen_len >= 3 * s.drag_px and world_len >= s.min_length:
            world_per_px = world_len / screen_len
            ctrl = sp.fit_stroke(raw, s.freehand_tolerance_px * world_per_px)
        if not ctrl:
            self.pending = None
            self._warn("Trait trop court : presse et glisse pour dessiner")
            return
        p.ctrl = ctrl
        p._points_from_ctrl()
        p.segments = geo.clamp(int(round(screen_len / s.freehand_px_per_segment)),
                               max(2, s.curve_min), s.curve_max)
        n = len(ctrl) - 2
        self.message = "Trait vectorisé : %d point%s de contrôle" % (n, "s" if n > 1 else "")

    def on_release(self, ev):
        g = self.gesture
        self.gesture = None
        p = self.pending
        if g is None or p is None:
            self._changed()
            return
        s = self.settings
        if g["mode"] == "fillet":
            self._finish_fillet(g)
            return
        if g["mode"] == "stroke":
            self._finish_stroke(g, ev)
        elif g["mode"] == "grab":
            i = g["index"]
            if not g["dragging"]:
                if p.kind == TRACE and i == 0 and len(p.points) >= 3 and not p.closed:
                    p.closed = True
                elif p.needs_more():
                    self._warn("Point confondu avec un point déjà posé")
                    return
            elif p.kind in (SEGMENT, CIRCLE) and len(p.points) == 2 and p.radius() < s.min_length:
                p.points, p.ctrl, p.bent = g["origin"], g["ctrl"], g["bent"]
                p.refs = g["refs"]
                self._warn("Les deux extrémités ne peuvent pas être confondues")
                return
        elif g["mode"] == "place":
            i = g["index"]
            if i > 0 and geo.dist(p.points[i], p.points[i - 1]) < s.min_length:
                p.points.pop(i)
                p.refs.pop(i, None)
                p.sync()
                self._warn("Point confondu avec le précédent")
                return
            p.default_bevel()
        self._changed()

    # ------------------------------------------------------------ clavier
    def on_key(self, action):
        self.gesture = None
        p = self.pending
        if action == VALIDATE:
            if p is None:
                self._warn("Rien à valider : dessine d'abord un composant")
                return False
            ok, reason = p.check(self.settings.min_length)
            if not ok:
                self._warn(reason)
                return False
            data = self.export(p)
            if self.editing is not None:
                if self._edit_type == "path":
                    data["type"] = "path"
                self.scene.update(self.editing, data)
                label = LABELS.get(data["type"], "Dessin")
                self.pending = None
                self._end_edit()
                self.message = "%s modifié (Ctrl+Z pour revenir)%s" % (label, self._update_note())
                self._changed()
                return True
            self.scene.create(data)
            self.pending = None
            self.message = "%s validé" % self.label(p.kind)
            self._changed()
            return True
        if action == GUIDE:
            self.set_guide(not self.guide)
            return True
        if action == CANCEL:
            if p is None:
                return False
            self.pending = None
            if self.editing is not None:
                self._end_edit()
                self.message = "Édition abandonnée : le dessin reste tel quel"
            else:
                self.message = "%s annulé" % LABELS[p.kind]
            self._changed()
            return True
        if action == BACK:
            if p is None:
                return False
            if p.kind == FREEHAND:
                self.pending = None  # on redessine le trait
            elif p.kind == SEGMENT and p.bent:
                p.straighten()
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
        if p.kind == RECT:
            data["corners"] = [list(q) for q in rect_corners(p.points[0], p.points[1])]
            if p.bevel_radius() > 0:
                data["bevel"] = {"radius": p.bevel_radius(), "segments": p.segments}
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
        if self.guide:
            data["role"] = "guide"
        if p.editable_curve():
            data.update({
                "segments": p.segments,
                "control_polygon": [list(q) for q in p.ctrl],
            })
        return data

    def hint(self):
        text = self._hint()
        if self.editing is not None:
            text = "Édition  ·  " + text
        return "Ligne guide  ·  " + text if self.guide else text

    def _hint(self):
        p = self.pending
        g = self.gesture
        if g is not None and g["mode"] == "segments":
            return "%d segments  -  glisser à gauche : moins, à droite : plus" % p.segments
        if g is not None and g["mode"] == "stroke":
            return "Main levée : relâche pour vectoriser le trait"
        if g is not None and g["mode"] == "fillet":
            return "Bevel point : glisse pour le rayon, relâche pour enregistrer"
        if p is None:
            return {
                ARC: "Arc : clic pour le départ",
                BEVEL: "Bevel : clic pour le départ",
                FILLET: "Bevel point : presse sur un coin d'un tracé, d'un chemin ou d'un rectangle, puis glisse",
                SEGMENT: "Segment : clic pour le départ (ou cliquer-glisser)",
                FREEHAND: "Main levée : presse et dessine au crayon",
                TRACE: "Tracé : clic pour le premier point",
                CIRCLE: "Cercle : clic pour le centre (ou cliquer-glisser)",
                RECT: "Rectangle : clic pour un coin (ou cliquer-glisser)",
            }[self.tool]
        if p.editable_curve():
            return ("%s, %d segments : saisir la courbe pour la cintrer, Maj + bouton milieu "
                    "pour les segments, W pour valider" % (LABELS[p.kind], p.segments))
        if p.kind == SEGMENT:
            return "Segment : clic pour l'arrivée"
        if p.kind == RECT:
            if len(p.points) < 2:
                return "Rectangle : clic pour le coin opposé"
            if p.bevel_radius() > 0:
                return ("Rectangle, bevel %d segments : Maj + bouton milieu pour les segments, "
                        "tirer la poignée sable pour le rayon, W pour valider" % p.segments)
            return "Rectangle prêt : tirer la poignée sable du coin pour arrondir (bevel), W pour valider"
        if p.kind == CIRCLE:
            if len(p.points) < 2:
                return "Cercle : clic pour le rayon"
            return "Cercle %d segments : Maj + bouton milieu pour régler, W pour valider" % p.segments
        if p.kind == ARC:
            if len(p.points) < 2:
                return "Arc : clic pour l'arrivée"
            if len(p.points) < 3:
                return "Arc : clic sur un point de passage pour le courber"
            return ("Arc %d segments : glisser un point pour ajuster, Maj + bouton milieu pour les "
                    "segments, W pour valider" % p.segments)
        if p.kind == BEVEL:
            if len(p.points) < 2:
                return "Bevel : clic pour le coin"
            if len(p.points) < 3:
                return "Bevel : clic pour l'arrivée"
            return ("Bevel %d segments : tirer la poignée sable pour le rayon, Maj + bouton milieu "
                    "pour les segments, W pour valider" % p.segments)
        if p.closed:
            return "Tracé fermé : W pour valider, Retour arrière pour rouvrir"
        if len(p.points) >= 3:
            return "Tracé : clic pour continuer, clic sur le 1er point pour fermer, W pour valider"
        return "Tracé : clic pour le point suivant, W pour valider"

    def _fmt(self, v):
        return "%.2f %s" % (v, self.unit)

    def overlay(self):
        ov = Overlay(active=True, tool_label=self.label() if self.guide else LABELS[self.tool],
                     hint=self.hint(), message=self.message, guide=self.guide)
        ov.scene_points = [sp.pos for sp in self._snaps()]
        p = self.pending
        g = self.gesture
        h = self.hover
        ov.cursor = h
        hot = h.ref if (h is not None and h.kind == "pending" and g is None) else None
        if g is not None and g["mode"] == "grab":
            hot = g["index"]

        if g is not None and g["mode"] == "stroke":
            ov.raw_stroke = list(g["raw"])
        elif p is not None and p.editable_curve():
            line, _ = p.polyline()
            ov.pending_line = line
            ov.smooth_curve = sp.polyline(p.ctrl, 24)
            last = len(line) - 1
            ov.handles = [(pt, "fixed" if i in (0, last) else "mobile") for i, pt in enumerate(line)]
            if p.controls_visible():
                for i in range(len(p.ctrl) - 1):
                    ov.control_lines.append((p.ctrl[i], p.ctrl[i + 1]))
                for i in range(1, len(p.ctrl) - 1):
                    ov.handles.append((p.ctrl[i], "tangent"))
            if isinstance(hot, tuple):
                hp = p.ref_pos(hot)
                if hp is not None:
                    ov.handles.append((hp, "grip" if hot[0] == "curve" else "hot"))
            ov.badges.append((_badge_anchor(p), str(p.segments)))
        elif p is not None:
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
            else:
                ov.handles = []
                if (p.kind in (ARC, BEVEL) and len(p.points) == 3) or p.fillets:
                    # Sommets du futur maillage le long de l'arc / des bevels.
                    ov.handles = [(pt, "mobile") for pt in line
                                  if all(geo.dist(pt, q) > 1e-9 for q in p.points)]
                ov.handles += [(pt, "hot" if i == hot else "point") for i, pt in enumerate(p.points)]
                if p.kind == CIRCLE:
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

            ghost_target = h.pos if (h is not None and g is None and p.needs_more()) else None
            if ghost_target is not None and p.points:
                last = p.points[-1]
                ov.ghost_lines.append((last, ghost_target))
                if p.kind == RECT:
                    c = rect_corners(last, ghost_target)
                    ov.ghost_lines = [(c[k], c[(k + 1) % 4]) for k in range(4)]
                    ov.cursor_label = "%s x %s" % (self._fmt(abs(ghost_target[0] - last[0])),
                                                   self._fmt(abs(ghost_target[1] - last[1])))
                elif p.kind == CIRCLE:
                    ov.ghost_circle = (p.points[0], geo.dist(p.points[0], ghost_target))
                    ov.cursor_label = "rayon " + self._fmt(geo.dist(last, ghost_target))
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
                    ov.cursor_label = "rayon " + self._fmt(p.radius())
                elif isinstance(i, int) and i > 0:
                    ov.cursor_label = self._fmt(geo.dist(p.points[i - 1], p.points[i]))
        if g is not None and g["mode"] == "segments":
            ov.segment_gesture = True
            ov.cursor_label = "%d segments" % p.segments
        elif p is not None and p.segmentable() and g is None and self.shift_held:
            ov.cursor_label = "Maj + bouton milieu : %d segments" % p.segments
        return ov
