"""Contexte interactif Maya : capte souris et clavier dans les vues 3D,
les traduit pour la session, rafraîchit l'aperçu et gère le cycle de vie
(activation, changement d'outil, nouvelle scène).

Entrée souris (v0.11) :
  * clics et glisser : rappels du contexte Maya (draggerContext), en
    coordonnées du viewport. C'est la voie officielle de Maya : elle ne dépend
    pas de la structure des widgets Qt du viewport ;
  * survol (fantôme, accroche avant le clic) : suivi du curseur par une
    minuterie Qt, sans filtre sur les widgets du viewport ;
  * clavier (W, Échap, G...) : filtre d'application Qt, seulement quand le
    curseur est au-dessus d'une vue 3D.
"""
import json
import os
import time
import traceback

import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
from maya import cmds

from ..core import air as air_core
from ..core import assembly, assist as assist_core, bevel_path, chemin, fill, tube_path
from ..core import move as move_core
from ..core import straighten as st
from ..core import geometry as geo
from ..core.session import (TUBE_PATH, BACK, BEVEL_PATH, CANCEL, CLASSIC, DELETE, ENTER, FILLET, GUIDE, REDO, UNDO,  # noqa: F401
                            TRACE, VALIDATE, LABELS,
                            LifterFitter, Pointer, Session)
from ..core import surface as surf_core
from ..core.surface import fit_plane, mouse_ground
from . import surface as msurf
from . import perf
from .qt import QtCore, QtGui, QtWidgets, qt_delete, wrapInstance
from .scene import NODES_PLUGIN, NODES_PLUGIN_PATH, MayaScene, ensure_nodes_plugin, set_icon

CTX = "plasmaDessinCtx"
PLUGIN = "plasma_dessin_preview"
PLUGIN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), PLUGIN + ".py")
PREVIEW_NODE = "plasmaDessinPreview"

Q = QtCore.QEvent
KEY_ACTIONS = {
    QtCore.Qt.Key_W: VALIDATE,
    QtCore.Qt.Key_Q: VALIDATE,      # v0.39.2 (Romain, 7 déc 6 h 03): W, Q, Enter validate
    QtCore.Qt.Key_Return: ENTER,
    QtCore.Qt.Key_Enter: ENTER,
    QtCore.Qt.Key_Escape: CANCEL,
    QtCore.Qt.Key_Backspace: BACK,
    QtCore.Qt.Key_G: GUIDE,
}
_controller = None


def get():
    global _controller
    if _controller is None:
        _controller = Controller()
        _watch_exit()
    return _controller


def _deferred(code, lowest=False):
    """Runs `code` (a call on this module) when Maya is idle. Maya's idle queue
    gets a command string, not a Python object: a Python callable still queued
    when Maya quits is released once Python is gone (v0.18.4 and v0.18.5
    queued their warm-ups as Python functions)."""
    cmds.evalDeferred("import %s as _pdc; _pdc.%s" % (__name__, code), lowestPriority=lowest)


_EXIT_CALLBACK = []
_EXITING = [False]     # Maya is quitting: no more overlay for the preview


def _watch_exit():
    if _EXIT_CALLBACK:
        return
    try:
        _EXIT_CALLBACK.append(om.MSceneMessage.addCallback(om.MSceneMessage.kMayaExiting, _on_maya_exit))
    except Exception:  # noqa: BLE001 - comfort only
        pass


def _on_maya_exit(*_):
    """Maya is quitting: the tool lets go of what ties it to Maya and Qt while
    both still exist (event filter, timers, scriptJobs, the palette, the
    scan's API objects), rather than leaving them to Python's or shiboken's
    own teardown at the end of the process.

    PLASMA_EXIT_DIAG=<file.json> (test Maya): the Qt wrappers still alive
    before and after are written there."""
    diag_path = os.environ.get("PLASMA_EXIT_DIAG")
    diag = {}
    if diag_path:
        try:
            from .qt import wrappers_report
            diag["avant"] = wrappers_report()
        except Exception:  # noqa: BLE001
            diag["avant"] = traceback.format_exc()
    _EXITING[0] = True
    if _controller is not None:
        try:
            _controller.shutdown()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    try:
        from . import palette
        diag["palette_supprimee"] = palette.release_at_exit()
    except Exception:  # noqa: BLE001
        diag["palette_supprimee"] = traceback.format_exc()
    try:
        from . import retopo_ui
        diag["retopo_supprimee"] = retopo_ui.release_at_exit()
    except Exception:  # noqa: BLE001
        diag["retopo_supprimee"] = traceback.format_exc()
    # Cycles that still hold Maya API objects (the scan's MFnMesh, paths...)
    # or Qt wrappers are freed now, while Maya is there.
    try:
        import gc
        diag["gc"] = gc.collect()
    except Exception:  # noqa: BLE001
        pass
    if diag_path:
        try:
            from .qt import wrappers_report
            diag["apres"] = wrappers_report()
        except Exception:  # noqa: BLE001
            diag["apres"] = traceback.format_exc()
        try:
            import json
            with open(diag_path, "w", encoding="utf-8") as f:
                json.dump(diag, f, indent=1, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            pass


def _warm_up_source():
    c = _controller
    surf = c.scene.lifter.scan if c is not None else None
    if surf is not None:
        _warm_up(surf)


def _deferred_deactivate():
    if _controller is not None:
        _controller.deactivate()


# v0.36.0: M3dView.readColorBuffer gives the rows bottom first; MImage keeps them
# that way and writes the file the right way up (to be confirmed in Maya: True
# flips the capture before it is sent).
ASSIST_FLIP = False


def _assist_dir():
    """Where the last capture sent to Claude is kept (beside the vendored SDK,
    outside Maya's preferences)."""
    d = os.path.dirname(assist_core.VENDOR)
    if not os.path.isdir(d):
        os.makedirs(d)
    return d


def _assist_pixels(prop, size):
    """v0.36.1 (PC test of 0.36.0: a Bevel Path was read on 1 click in 6, the
    others a few pixels off the rounding): a one-click proposal is tried at its
    pixel first, then around it (6, 12, 18 px of the capture), nearest first."""
    if prop["kind"] == "line":
        return prop["px"]
    import math
    u0, v0 = prop["px"][0]
    w, h = size
    out = [(u0, v0)]
    for r in (6.0, 12.0, 18.0):
        for k in range(8):
            a = math.pi * 2.0 * (k + 0.5 * (r == 12.0)) / 8.0
            u, v = u0 + r * math.cos(a), v0 + r * math.sin(a)
            if 0 <= u < w and 0 <= v < h:
                out.append((u, v))
    return out


def _assist_done():
    """v0.36.0: Claude's answer is back (the request ran in a thread)."""
    if _controller is not None:
        _controller._assist_finish()


def _deferred_check_tool():
    if _controller is not None:
        _controller._check_tool()


def _warm_up(surf):
    """When Maya is idle after the scan is taken: what the first click would
    otherwise pay (Maya's acceleration grid for the first ray, ~0.35 s on a
    4.7 M face scan; numpy and the fits loaded, ~0.5 s the first time)."""
    try:
        surf.ray((1e7, 1e7, 1e7), (-1.0, -1.0, -1.0))
        surf._poly_iter()
    except Exception:  # noqa: BLE001
        pass
    try:
        import numpy  # noqa: F401
        from ..core import retopo_fit  # noqa: F401
    except Exception:  # noqa: BLE001 - no numpy: the fits say so when clicked
        pass


def _warm_nodes():
    """When Maya is idle after the tool starts: what the first W paid in the
    v0.18.4 bench. The drawing nodes' plug-in is loaded (not marked autoload:
    that stays for the first W, as before), and an icon is set once on the
    hidden preview node: the first setIcon of a Maya session took ~2 s."""
    try:
        if not cmds.pluginInfo(NODES_PLUGIN, q=True, loaded=True):
            cmds.loadPlugin(NODES_PLUGIN_PATH, quiet=True)
    except Exception:  # noqa: BLE001 - loaded again (with its message) at the first W
        pass
    try:
        if cmds.objExists(PREVIEW_NODE):
            set_icon(PREVIEW_NODE, "plasma_groupe.png")
    except Exception:  # noqa: BLE001
        pass


def scan_footprint(scan, most=4000):
    """Points that give the scan's footprint on a flat plane: its vertices (one
    in k past `most`), or the 8 corners of its box."""
    if scan is None:
        return []
    v = getattr(scan, "v", None)
    if v:
        step = max(1, len(v) // most)
        return v[::step]
    lo, hi = getattr(scan, "lo", None), getattr(scan, "hi", None)
    if lo is None or hi is None:
        return []
    return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]


def plane_cells(quad, n):
    """Grid lines inside the flat plane's rectangle (corners q0 q1 q2 q3):
    n cells along each side, the border itself left out."""
    q0, q1, q2, q3 = quad
    out = []
    for k in range(1, int(n)):
        t = k / float(n)
        a = tuple(q0[i] + (q1[i] - q0[i]) * t for i in range(3))
        b = tuple(q3[i] + (q2[i] - q3[i]) * t for i in range(3))
        out.append((a, b))
        a = tuple(q0[i] + (q3[i] - q0[i]) * t for i in range(3))
        b = tuple(q1[i] + (q2[i] - q1[i]) * t for i in range(3))
        out.append((a, b))
    return out


def current_overlay():
    """Appelé par le plug-in d'aperçu à chaque rafraîchissement."""
    c = _controller
    if c is None or not c.active or _EXITING[0]:
        return None
    if c._assist_capturing:
        # v0.36.1 (PC test of 0.36.0: the capture showed FREE DRAW, messages, help):
        # Claude sees the scan and the drawings, not the tool's texts
        return None
    t0 = time.perf_counter()
    c._check_source()
    ov = c.session.overlay()
    ov.active = True
    lifter = c.scene.lifter
    ov.mode = ""
    if not lifter.active and getattr(lifter, "rise", None) is not None:
        # v0.40.3: on the ground, a drawing whose points are raised
        ov.lift = lifter.to3d
        ov.lift_many = lambda pts: lifter.lift_all(pts, near=False)
        ov.drape = lambda pts, closed: lifter.lift_all(pts, near=False)
    if lifter.active:
        ov.lift = lifter.to3d
        # Several points lifted together: one off the scan (a curve's control
        # point beside a rounded edge) takes the depth of its neighbour in the
        # list, not the ground's (v0.18.6 drew it far below the scan).
        ov.lift_many = lambda pts: lifter.lift_all(pts, near=False)
        # Pendant un geste, la ligne change à chaque image : version légère.
        moving = c.left_down or c.middle_down or c.session.gesture is not None
        ov.drape = lambda pts, closed, _m=moving: lifter.drape_preview(pts, closed, moving=_m)
        if lifter.air:
            ov.tool_label += "  ·  on the %s" % c.air_label()
        else:
            ov.tool_label += "  ·  on %s" % lifter.name.split("|")[-1] + \
                ("" if c.side_free else ", %s" % lifter.frame.label)
        if lifter.air:
            ov.plane_grid = c._grid
            ov.plane_quad = c._quad
            ov.plane_cells = c._cells
            ov.mode = (c.air_label() or "PLANE").upper()
        elif lifter.plane is not None:
            ov.tool_label += ", flat plane"
            ov.plane_grid = c._grid
            ov.plane_quad = c._quad
            ov.plane_cells = c._cells
            ov.mode = "FLAT PLANE: ON"
        else:
            ov.mode = "FREE DRAW (follows the scan)"
            ov.prim_map = c._pending_primitive()
            if ov.prim_map is not None:
                # v0.39.5: the line drawn is the one saved (corners on the scan, a
                # pure line between them), not the flat shape
                ov.prim_line = lambda pts3, closed: lifter.press_line(pts3, closed=closed)
    if c.picking_plane:
        ov.mode = "FLAT PLANE: click a flat face"
        ov.hint = "Click a flat face of the scan: the drawing plane fits it (Esc: cancel)"
    perf.add("apercu.preparer", time.perf_counter() - t0)
    return ov


def _shown(node):
    """True when the node and all its parents are visible."""
    path = node
    while path:
        try:
            if not cmds.getAttr(path + ".visibility"):
                return False
        except Exception:  # noqa: BLE001
            return True
        path = path.rsplit("|", 1)[0] if "|" in path.strip("|") else ""
    return True


def _weld_tolerance(mesh):
    """Bake: two fills that touch share their border points exactly; welded
    within a millionth of the mesh size, nothing else moves."""
    try:
        bb = cmds.exactWorldBoundingBox(mesh)
        size = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
        return max(size * 1e-6, 1e-7)
    except Exception:  # noqa: BLE001
        return 1e-5


def _plain_mesh(mesh):
    """Bake output: a plain Maya mesh, no PLASMA link, attributes or colour."""
    nodes = [mesh] + (cmds.listRelatives(mesh, shapes=True, fullPath=True) or [])
    for node in nodes:
        for attr in cmds.listAttr(node, userDefined=True) or []:
            if attr.startswith("plasma"):
                try:
                    cmds.deleteAttr(node, attribute=attr)
                except Exception:  # noqa: BLE001
                    pass
        for attr, value in (("useOutlinerColor", False), ("overrideEnabled", False)):
            try:
                cmds.setAttr("%s.%s" % (node, attr), value)
            except Exception:  # noqa: BLE001
                pass
        try:   # Maya's own mesh icon again, not PLASMA's blue quads
            from .scene import _fn_api1
            _fn_api1(node).setIcon("")
        except Exception:  # noqa: BLE001
            pass


def log_path():
    try:
        return os.path.join(cmds.internalVar(userAppDir=True), "plasma_dessin_journal.txt")
    except Exception:  # noqa: BLE001
        return os.path.join(os.path.expanduser("~"), "plasma_dessin_journal.txt")


def log(text):
    """Écrit dans le Script Editor et dans le journal (dossier maya de l'utilisateur)."""
    import time
    print("[PLASMA] " + text)
    try:
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except Exception:  # noqa: BLE001
        pass


def _has(mods, flag):
    return bool(mods & flag)


def _key_down(vk):
    """Windows: is the key physically held right now? (False elsewhere)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:  # noqa: BLE001
        return False


def _typing_widget():
    """True when the keyboard focus is in a text field (W must stay a letter there)."""
    w = QtWidgets.QApplication.focusWidget()
    return isinstance(w, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit,
                          QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox))


SCAN_INFO = "plasmaScan"     # v0.27.0: fileInfo key of the scan picked last


def _view_ray(view, x, y):
    """API 2.0 : viewToWorld renseigne ses deux arguments de sortie."""
    origin, direction = om.MPoint(), om.MVector()
    view.viewToWorld(int(x), int(y), origin, direction)
    return origin, direction


class _Filter(QtCore.QObject):
    def __init__(self, handler):
        QtCore.QObject.__init__(self)
        self._handler = handler

    def eventFilter(self, obj, event):
        try:
            return self._handler(obj, event)
        except Exception:
            traceback.print_exc()
            return False


class Controller:
    def __init__(self):
        self.scene = MayaScene()
        self.session = Session(self.scene, on_change=self._on_change)
        self.session.tool = TRACE   # 0.27: no Segment button any more, Polyline does it
        self.active = False
        self.views = []       # [(M3dView, widget racine)] des vues 3D
        self.left_down = False
        self.middle_down = False   # Maj + bouton milieu : segments
        self.listeners = []
        self._jobs = []
        self._app_filter = _Filter(self._app_event)
        self._hover_timer = None
        self._last_cursor = None
        self._hover_view = None
        self.last_error = ""
        self.picking_plane = False   # prochain clic : poser le plan de dessin
        self.plane_zone = 0.0        # rayon d'ajustement du plan (0 = auto)
        self._grid = []              # bord du plan net affiché (4 segments 3D)
        self._quad = []              # ses 4 coins
        self._cells = []             # its grid lines (3D segments), drawn inside the border
        self.plane_cells_on = True   # Flat plane > Grid
        self.plane_cells = 10        # cells along each side
        self._last_plane = None      # (plan, demi-côté, scan) : remis par l'interrupteur Plan net
        # Fluidité : pendant un mouvement de souris, seule la vue du geste est
        # redessinée et la palette est rafraîchie à part, au plus 15 fois par seconde.
        self._moving = False
        self.drag_redraws = 0   # immediate redraws during drags (tests, diagnostic)
        self._move_view = None
        self._ui_timer = None
        self._proj_key = None
        self._proj_memo = {}
        self.session.begin_edit = self._begin_edit
        self.session.fitter = LifterFitter(self.scene.lifter)   # Circle / Arc / Bevel on the scan
        self.scene.after_update = self._refill_linked
        self.auto_update = True   # v0.21.0: linked meshes rebuilt when a line is saved
        # v0.24.0, QUAD MESH: holding loops on both sides of the lines drawn inside a
        # shape (0 = none), and wanted length of a quad's side (0 = auto).
        self.auto_side = True       # v0.27.0: a new drawing on a scan takes the side under the cursor
        # v0.40.9 (Romain, 7 déc 12 h 37 : « Enlève le fait qu'il y ait un côté auto ou un
        # plan -X etc, on n'a pas besoin de ça ») : WZX Retopo, no side shown nor limiting.
        self.side_free = False
        self.join_rounding = 4      # v0.25.0, Thickness on a scan: segments of a 90 degree rounding
        self.fill_support = 0.0
        self.fill_size = 0.0
        self.fill_relax = False      # v0.41.2: Relax after the Fill (WZX Retopo: on)
        self.scene.update_note = self.refill_note
        self._last_refill = ([], [])
        self._validate_key_at = 0.0   # last W / Enter handled by the tool (time.time())
        # v0.29.0: middle drag on a point of a line while the tool is off (QUAD MESH,
        # BAKE...): (view, root, was_active) during the gesture.
        self._passive = None
        self._mmb_filter = None
        self._assist_job = None       # v0.36.0: the request running (dict), None when idle
        self._assist_capturing = False   # v0.36.1: no overlay while the view is captured

    # ---------------------------------------------------------- écouteurs UI
    def add_listener(self, fn):
        if fn not in self.listeners:
            self.listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self.listeners:
            self.listeners.remove(fn)

    def _on_change(self):
        if self._moving:
            # Mouvement de souris : la vue du geste tout de suite, la palette un peu après.
            view = self._move_view
            try:
                if view is not None and (self.left_down or self.middle_down):
                    # During a drag Maya runs no idle work: a scheduled refresh would only
                    # happen at the release, so the line would appear only then. Redraw now.
                    view.refresh(False, True)
                    self.drag_redraws += 1
                elif view is not None:
                    view.scheduleRefresh()
                else:
                    self._refresh_views()
            except Exception:  # noqa: BLE001
                self._refresh_views()
            self._schedule_ui()
            return
        self._refresh_views()
        self._notify()

    def _notify(self):
        t0 = time.perf_counter()
        if self._ui_timer is not None:
            self._ui_timer.stop()
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:
                traceback.print_exc()
        perf.add("palette.rafraichir", time.perf_counter() - t0)

    def _schedule_ui(self):
        if not self.listeners:
            return
        if self._ui_timer is None:
            self._ui_timer = QtCore.QTimer()
            self._ui_timer.setSingleShot(True)
            self._ui_timer.setInterval(66)
            self._ui_timer.timeout.connect(self._notify)
        if not self._ui_timer.isActive():
            self._ui_timer.start()

    def flush_ui(self):
        """Palette à jour tout de suite (tests, fin de geste)."""
        if self._ui_timer is not None and self._ui_timer.isActive():
            self._notify()

    # ---------------------------------------------------------- cycle de vie
    def activate(self, kind=None):
        """Active l'outil. Chaque étape est vérifiée : en cas d'échec, l'outil
        reste inactif, l'erreur s'affiche dans la palette et le détail est
        écrit dans le Script Editor et dans le journal (voir diagnostic())."""
        accepted = True
        if kind is not None:
            accepted = self.session.set_tool(kind)
        if self.active:
            return accepted
        steps = [
            ("loading the preview plug-in", self._load_plugin),
            ("creating the tool context", self._ensure_context),
            ("reading the scene", self._read_scene),
            ("creating the preview node", self._ensure_preview_node),
            ("finding the 3D views", self._collect_views),
            ("activating the context", self._set_context),
        ]
        for label, fn in steps:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - l'erreur est montrée à l'artiste
                self._fail(label, exc)
                return False
        self.active = True
        self.last_error = ""
        self._start_input()
        for event, fn in (("ToolChanged", self._on_tool_changed),
                          ("NewSceneOpened", self._deferred_deactivate),
                          ("SceneOpened", self._deferred_deactivate),
                          ("Undo", self._on_undo_redo),
                          ("Redo", self._on_undo_redo)):
            try:
                self._jobs.append(cmds.scriptJob(event=[event, fn]))
            except Exception as exc:  # noqa: BLE001 - non bloquant
                log("scriptJob %s indisponible : %s" % (event, exc))
        recalled, self._recalled = getattr(self, "_recalled", None), None
        self.session.message = ("Drawing in progress resumed" if self.session.pending is not None
                                else "Tool active: scan %s taken again (picked last in this scene)"
                                % recalled if recalled
                                else "Tool active: click in a 3D view")
        self._on_change()
        try:
            # The drawing nodes' plug-in, loaded when Maya is idle rather than at the
            # first W (the bench measured 1.3 s for the first validation).
            _deferred("_warm_nodes()", lowest=True)
        except Exception:  # noqa: BLE001
            pass
        return accepted

    def _fail(self, label, exc):
        detail = traceback.format_exc()
        self.last_error = "Cannot activate (%s): %s" % (label, exc)
        log(self.last_error + "\n" + detail)
        try:
            self._stop_input()
            self._delete_preview_node()
        except Exception:  # noqa: BLE001
            pass
        self.session.message = self.last_error + "  ·  details: Diagnostic button"
        self._on_change()

    def _load_plugin(self):
        if cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            # Plug-in d'une ancienne installation encore chargé : on prend celui-ci.
            try:
                path = cmds.pluginInfo(PLUGIN, q=True, path=True) or ""
                if os.path.normcase(os.path.abspath(path)) != os.path.normcase(PLUGIN_PATH):
                    self._delete_preview_node()
                    cmds.unloadPlugin(PLUGIN)   # sans force : refusé s'il sert encore à l'annulation
                    log("old plug-in unloaded: %s" % path)
            except Exception as exc:  # noqa: BLE001 - on garde l'ancien plutôt que rien
                log("old plug-in kept: %s" % exc)
        if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            cmds.loadPlugin(PLUGIN_PATH, quiet=True)
        if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            raise RuntimeError("the plug-in %s did not load" % PLUGIN_PATH)
        ensure_nodes_plugin()

    def _ensure_context(self):
        if not cmds.draggerContext(CTX, exists=True):
            cmds.draggerContext(CTX)
        # Toujours ré-associer les rappels (après un rechargement du code).
        cmds.draggerContext(CTX, e=True, space="screen", pressCommand=self._ctx_press,
                            dragCommand=self._ctx_drag, releaseCommand=self._ctx_release)
        for flags in ({"cursor": "crossHair"}, {"undoMode": "step"},
                      {"helpString": "PLASMA: draw force lines"}):
            try:  # confort seulement : une option refusée ne bloque pas l'outil
                cmds.draggerContext(CTX, e=True, **flags)
            except Exception as exc:  # noqa: BLE001
                log("context option %s refused: %s" % (flags, exc))

    def _read_scene(self):
        self.scene.invalidate()
        self.scene.decorate()
        self.session.unit = self.scene.unit_label()
        self._recall_scan()

    def _recall_scan(self):
        """v0.27.0: the scan picked last in this scene (kept in the file) is
        taken again when the tool starts without one."""
        if self.scene.lifter.scan is not None:
            return
        try:
            got = cmds.fileInfo(SCAN_INFO, q=True)
            name = got[0] if isinstance(got, (list, tuple)) and got else got
            if not isinstance(name, str) or not name:
                return
            # fileInfo keeps strings escaped by Maya: a plain node name has nothing to undo
            if not (cmds.objExists(name) and cmds.ls(name, dag=True, type="mesh")):
                return
        except Exception:  # noqa: BLE001 - a scene that cannot tell keeps working without
            return
        msg = self.session.message
        if self.set_source(name) is not None:
            self._recalled = name     # said by activate(), whose message comes last
            self.session.message = msg or "Scan %s taken again (picked last in this scene)" % name

    def _set_context(self):
        cmds.setToolTo(CTX)
        if cmds.currentCtx() != CTX:
            raise RuntimeError("Maya refused the tool (current tool: %s)" % cmds.currentCtx())

    def deactivate(self, *_):
        if not self.active:
            return
        self.active = False
        self.left_down = False
        self.middle_down = False
        self.session.gesture = None
        self.session.hover = None
        for job in self._jobs:
            if cmds.scriptJob(exists=job):
                cmds.scriptJob(kill=job, force=True)
        self._jobs = []
        self._stop_input()
        self._delete_preview_node()
        if cmds.currentCtx() == CTX:
            cmds.setToolTo("selectSuperContext")
        # Le composant en cours n'est pas perdu : il réapparaît à la réactivation.
        self._on_change()

    def _pending_primitive(self):
        """The circle / rectangle being drawn on the scan, kept flat: the
        function that places its 2D points (None for the other drawings)."""
        p = self.session.pending
        if p is None or p.kind not in surf_core.PRIMITIVE_KINDS:
            return None
        try:
            data = self.session.export(p)
            prim = self.scene.primitive(p.kind, [tuple(q) for q in data["points"]], data)
        except Exception:  # noqa: BLE001
            return None
        return prim.map if prim is not None else None

    def shutdown(self):
        """Maya is quitting (kMayaExiting): no scene change, no tool switch;
        scriptJobs killed, the Qt objects this tool made deleted while Qt is
        still there, and the scan let go (API objects on Maya's mesh)."""
        self.active = False
        for job in self._jobs:
            try:
                if cmds.scriptJob(exists=job):
                    cmds.scriptJob(kill=job, force=True)
            except Exception:  # noqa: BLE001
                pass
        self._jobs = []
        try:
            self._stop_input()
        except Exception:  # noqa: BLE001
            pass
        self.listeners = []
        try:
            app = QtWidgets.QApplication.instance()
            if app is not None and self._mmb_filter is not None:
                app.removeEventFilter(self._mmb_filter)
        except Exception:  # noqa: BLE001
            pass
        self._passive = None
        for name in ("_hover_timer", "_ui_timer", "_app_filter", "_mmb_filter"):
            obj = getattr(self, name, None)
            setattr(self, name, None)
            if obj is None:
                continue
            try:
                if isinstance(obj, QtCore.QTimer):
                    obj.stop()
                qt_delete(obj)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.scene.lifter.set_plane(None)
            self.scene.lifter.set_surface(None)
            self.scene.invalidate()
        except Exception:  # noqa: BLE001
            pass

    # Les scriptJobs ne doivent pas se tuer eux-mêmes : on diffère.
    def _deferred_deactivate(self):
        # Nouvelle scène : le mesh source n'existe plus, on l'oublie.
        self.scene.lifter.set_surface(None)
        _deferred("_deferred_deactivate()")

    def _on_tool_changed(self):
        _deferred("_deferred_check_tool()")

    def _check_tool(self):
        if not self.active or cmds.currentCtx() == CTX:
            return
        # W is also Maya's Move tool hotkey. Maya can process its hotkeys before Qt
        # filters see the key: when the tool changes right after W, W meant
        # "validate" for us, so validate (if the filter missed it) and come back.
        recent = time.time() - self._validate_key_at < 0.8
        if recent or _key_down(0x57):
            if not recent:
                self._validate_key_at = time.time()
                self.session.on_key(VALIDATE)
            try:
                cmds.setToolTo(CTX)
                return
            except Exception as exc:  # noqa: BLE001
                log("return to the tool after W refused: %s" % exc)
        self.deactivate()

    def _on_undo_redo(self):
        self.scene.invalidate()
        self._on_change()

    # ---------------------------------------------------------- nœud d'aperçu
    def _without_undo(self, fn):
        state = cmds.undoInfo(q=True, state=True)
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            return fn()
        finally:
            cmds.undoInfo(stateWithoutFlush=state)

    def _ensure_preview_node(self):
        def make():
            if cmds.objExists(PREVIEW_NODE):
                return
            shape = cmds.createNode("plasmaDessinPreview", name=PREVIEW_NODE + "Shape", skipSelect=True)
            xform = cmds.listRelatives(shape, parent=True)[0]
            xform = cmds.rename(xform, PREVIEW_NODE)
            cmds.setAttr(xform + ".hiddenInOutliner", True)
            sel = om.MSelectionList()
            sel.add(xform)
            sel.add(cmds.listRelatives(xform, shapes=True, fullPath=True)[0])
            for i in range(sel.length()):
                om.MFnDependencyNode(sel.getDependNode(i)).setDoNotWrite(True)
        self._without_undo(make)

    def _delete_preview_node(self):
        def kill():
            if cmds.objExists(PREVIEW_NODE):
                cmds.delete(PREVIEW_NODE)
        self._without_undo(kill)

    # ---------------------------------------------------------- vues
    def _collect_views(self):
        self.views = []
        for i in range(omui.M3dView.numberOf3dViews()):
            view = omui.M3dView.get3dView(i)
            root = None
            try:
                root = wrapInstance(int(view.widget()), QtWidgets.QWidget)
            except Exception:  # noqa: BLE001 - vue sans widget accessible : clics seulement
                pass
            self.views.append((view, root))

    def _start_input(self):
        app = QtWidgets.QApplication.instance()
        if self._app_filter is None:
            self._app_filter = _Filter(self._app_event)
        if app is not None:
            app.installEventFilter(self._app_filter)
        if self._hover_timer is None:
            self._hover_timer = QtCore.QTimer()
            self._hover_timer.setInterval(16)
            self._hover_timer.timeout.connect(self._poll_hover)
        self._last_cursor = None
        self._hover_timer.start()

    def _stop_input(self):
        if self._hover_timer is not None:
            self._hover_timer.stop()
        app = QtWidgets.QApplication.instance()
        if app is not None and self._app_filter is not None:
            app.removeEventFilter(self._app_filter)
        self.views = []
        self._hover_view = None

    def _refresh_views(self):
        for i in range(omui.M3dView.numberOf3dViews()):
            try:
                omui.M3dView.get3dView(i).scheduleRefresh()
            except Exception:
                pass

    # ---------------------------------------------------------- pointeur
    def _root_of(self, view):
        for v, root in self.views:
            try:
                if root is not None and int(v.widget()) == int(view.widget()):
                    return root
            except Exception:  # noqa: BLE001
                continue
        try:
            return wrapInstance(int(view.widget()), QtWidgets.QWidget)
        except Exception:  # noqa: BLE001
            return None

    def _make_pointer(self, view, root, px, py):
        """Pointeur depuis des coordonnées du viewport (pixels, origine en bas à gauche)."""
        port_h = view.portHeight()
        ratio = view.portWidth() / float(max(1, root.width())) if root is not None else 1.0
        origin, direction = _view_ray(view, px, py)
        cam = om.MFnCamera(view.getCamera())
        ortho = cam.isOrtho()
        lifter = self.scene.lifter
        try:
            # v0.38.0: lines are pressed on the scan along the line of sight
            eye = cam.eyePoint(om.MSpace.kWorld)
            look = cam.viewDirection(om.MSpace.kWorld)
            lifter.view = ((eye.x, eye.y, eye.z), tuple(om.MVector(look).normal()), bool(ortho))
        except Exception:  # noqa: BLE001
            lifter.view = None
        world = mouse_ground(
            lifter, (origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z),
            lambda o, d: geo.ray_plane_y0(o, d, max_distance=None if ortho else cam.farClippingPlane,
                                          allow_behind=ortho))

        memo = self._projection_memo(view, port_h)

        def project(p):
            if memo is not None:
                try:
                    got = memo.get(p, 0)
                except TypeError:  # point non hachable (liste) : pas de mémoire
                    got = 0
                if got != 0:
                    return got
            r = view.worldToView(om.MPoint(*lifter.to3d(p)))
            out = None if (len(r) > 2 and not r[2]) else (r[0] / ratio, (port_h - r[1]) / ratio)
            if memo is not None:
                try:
                    if len(memo) > 20000:
                        memo.clear()
                    memo[p] = out
                except TypeError:
                    pass
            return out

        def project3(q):
            # Classic tool: its points are 3D (on the scan, under the mouse ray).
            r = view.worldToView(om.MPoint(*q))
            return None if (len(r) > 2 and not r[2]) else (r[0] / ratio, (port_h - r[1]) / ratio)

        mods = QtWidgets.QApplication.queryKeyboardModifiers()
        return Pointer((px / ratio, (port_h - py) / ratio), world, project, project3=project3,
                       shift=_has(mods, QtCore.Qt.ShiftModifier),
                       ctrl=_has(mods, QtCore.Qt.ControlModifier),
                       ray=((origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z)))

    def _projection_memo(self, view, port_h):
        """Positions écran déjà calculées, valables tant que la caméra, la vue et
        le support ne bougent pas : l'accroche compare alors des distances sans
        reprojeter tous les points de la scène à chaque mouvement de souris."""
        lifter = self.scene.lifter
        try:
            key = (tuple(view.modelViewMatrix()), tuple(view.projectionMatrix()), view.portWidth(), port_h,
                   id(lifter.surface), lifter.offset, lifter.frame.name,
                   len(getattr(lifter, "_anchors", ())), lifter.view,   # v0.38.6: handles on their anchors
                   len(getattr(lifter, "_floats", ())),                  # v0.39.4: handles in the air
                   getattr(lifter, "rise_key", 0))                       # v0.40.3: points raised
        except Exception:  # noqa: BLE001 - vue sans matrices lisibles : pas de mémoire
            return None
        if key != self._proj_key:
            self._proj_key = key
            self._proj_memo = {}
        return self._proj_memo

    # ---------------------------------------------------------- rappels du contexte Maya
    def _ctx_pointer(self, which):
        view = omui.M3dView.active3dView()
        self._move_view = view
        x, y = cmds.draggerContext(CTX, q=True, **{which: True})[:2]
        t0 = time.perf_counter()
        ptr = self._make_pointer(view, self._root_of(view), x, y)
        perf.add("souris.rayon", time.perf_counter() - t0)
        ptr.middle = self.middle_down
        return ptr

    def _ctx_button(self):
        try:
            return int(cmds.draggerContext(CTX, q=True, button=True) or 1)
        except Exception:  # noqa: BLE001
            return 1

    def _ctx_press(self, *_):
        if not self.active:
            return
        button = self._ctx_button()
        if button == 2:
            # Bouton du milieu : Maj + glisser règle les segments (Alt + milieu,
            # la caméra, est gardé par Maya et n'arrive pas ici).
            try:
                self.middle_down = True
                self.left_down = False
                self.session.on_press(self._ctx_pointer("anchorPoint"))
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            return
        if button != 1:
            return
        self.middle_down = False
        if self.picking_plane:
            try:
                self._pick_plane()
            except Exception as exc:  # noqa: BLE001
                log(traceback.format_exc())
                self.session._warn("Cannot place the flat plane: %s" % exc)
            return
        try:
            self._auto_side()
        except Exception:  # noqa: BLE001 - the side stays as it was
            log(traceback.format_exc())
        try:
            self.left_down = True
            self.session.on_press(self._ctx_pointer("anchorPoint"))
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())

    def _auto_side(self):
        """v0.27.0 (Romain, 13 h 48: « Les tools fonctionnent bien sur le Ground,
        ils doivent faire pareil sur un scan »): a new drawing on the scan takes
        the side of the surface under the cursor (front face: Front, top: Top...),
        so the line lands where it is drawn, whatever the side picked before."""
        s, lf = self.session, self.scene.lifter
        if (not self.auto_side or lf.scan is None or lf.plane is not None or s.pending is not None
                or s.editing is not None or s.tool in (CLASSIC, BEVEL_PATH, FILLET, TUBE_PATH)):
            return
        view = omui.M3dView.active3dView()
        x, y = cmds.draggerContext(CTX, q=True, anchorPoint=True)[:2]
        origin, direction = _view_ray(view, x, y)
        o, d = (origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z)
        hit = lf.scan.ray_hit(o, d)
        if hit is None:
            return
        n = hit[1]
        if n[0] * d[0] + n[1] * d[1] + n[2] * d[2] > 0:
            n = (-n[0], -n[1], -n[2])
        if self.side_free:
            # v0.41.0 (Romain, 7 déc 12 h 44: « dessin tout en 3D, sans aucun axe »):
            # no axis of the world: the new drawing is kept flat as seen from the
            # view of its first click (then in its own plane when saved, see
            # session._refit_frame). In edit mode a click changes nothing.
            if not s.drawing:
                return
            side = surf_core.Frame.free_name((-d[0], -d[1], -d[2]))
        else:
            side = surf_core.side_facing(n)
        if side != lf.frame.name:
            lf.set_frame(side)
            self.scene.invalidate()
            self._on_change()

    def set_auto_side(self, on):
        self.auto_side = bool(on)
        self.session._warn("Side: %s" % ("picked by the surface under the cursor at each new drawing" if on
                                         else "fixed, as chosen"))

    # ---------------------------------------------------------- plan de dessin
    def start_plane_pick(self):
        """Le prochain clic dans une vue pose le plan de dessin sur le scan."""
        if self.scene.lifter.scan is None:
            self.session._warn("Flat plane: pick the source mesh (scan) first")
            return False
        if self.session.pending is not None:
            self.session._warn("Drawing in progress: W or Esc before placing a plane")
            return False
        if not self.active and not self.activate():
            return False
        self.picking_plane = True
        self.session._warn("Click a flat face of the scan, in the %s view" % self.scene.lifter.frame.label)
        return True

    def _pick_plane(self, xy=None):
        """Pose le plan net sous le clic (xy : pixels du viewport, pour les essais)."""
        lifter = self.scene.lifter
        scan = lifter.scan
        view = omui.M3dView.active3dView()
        x, y = xy if xy is not None else cmds.draggerContext(CTX, q=True, anchorPoint=True)[:2]
        origin, direction = _view_ray(view, x, y)
        hit = scan.ray((origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z))
        if hit is None:
            self.session._warn("The click misses the scan: click a flat face")
            return None
        if self.side_free:
            # v0.41.17 (Romain, 8 déc 6 h 19: « Le FastPlane le veut pas, quel est la
            # cause ? », « almost parallel to the projection axis (87 deg) ») then
            # v0.41.18 (6 h 22: « l'axe défini on s'en fout, moi je veux juste click
            # et il me fait un plan »): WZX has no projection side; the plane is
            # taken in the axis of the clicked face itself (its normal, toward the
            # eye), so a click always gives a plane, whatever the view or the last
            # drawing. The mouse is read on the plane under it, any axis works.
            n = None
            if getattr(scan, "ray_hit", None) is not None:
                got = scan.ray_hit((origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z))
                n = got[1] if got else None
            d = (direction.x, direction.y, direction.z)
            if n is None:
                n = (-d[0], -d[1], -d[2])
            elif n[0] * d[0] + n[1] * d[1] + n[2] * d[2] > 0:
                n = (-n[0], -n[1], -n[2])
            side = surf_core.Frame.free_name(n)
            if side != lifter.frame.name:
                lifter.set_frame(side)
        frame = lifter.frame
        radius = self.plane_zone or getattr(scan, "size", 10.0) * 0.04
        plane, info = fit_plane(scan, frame, frame.to2d(hit), radius)
        self.picking_plane = False
        if plane is None:
            self.session._warn("Not enough scan around the click to fit a plane: enlarge the area")
            return None
        if info["tilt"] > 70 and self.side_free:
            # the fitted plane turned away from the clicked face: its own axis
            lifter.set_frame(surf_core.Frame.free_name(plane.n))
            plane, info = fit_plane(scan, lifter.frame, lifter.frame.to2d(hit), radius)
            if plane is None:
                self.session._warn("Not enough scan around the click to fit a plane: enlarge the area")
                return None
        if info["tilt"] > 70:
            self.session._warn("This plane is almost parallel to the projection axis (%.0f deg): switch "
                               "projection to draw on it" % info["tilt"])
            return None
        lifter.set_plane(plane)
        self.scene.invalidate()
        self._show_plane(plane, max(4.0 * radius, plane.size * 0.15))
        self.session._warn("Flat plane placed (%d scan points, gap %.3g, tilted %.1f deg from the axis): "
                           "drawings now lie on this flat plane" % (info["kept"], info["rms"], info["tilt"]))
        log("flat plane: %s · %s" % (plane.to_dict(), info))
        return plane

    def _show_plane(self, plane, half=None):
        """Plan net affiché dans la vue : un plan bleu translucide, sa grille fine
        et un bord cyan lumineux, aligné sur la vue de dessin et posé là où le
        dessin se pose."""
        lifter = self.scene.lifter
        if plane is None:
            self._grid, self._quad, self._cells = [], [], []
            return
        half = half or plane.size * 0.15
        along = list(lifter.frame.u_vector())
        pts = scan_footprint(lifter.scan)
        if pts:
            # v0.30.0: the plane covers the whole scan, not a patch around the click.
            q = plane.quad_cover(pts, along=tuple(along), lift=lifter.lift_offset)
        else:
            q = plane.quad(half=half, along=tuple(along), lift=lifter.lift_offset)
        self._quad = q
        self._grid = [(q[k], q[(k + 1) % 4]) for k in range(4)]
        self._cells = plane_cells(q, self.plane_cells) if self.plane_cells_on else []
        self._last_plane = (plane, half, lifter.scan)

    def set_plane_grid(self, on=None, cells=None):
        """Flat plane > Grid: grid shown or not, and its cells along each side."""
        if on is not None:
            self.plane_cells_on = bool(on)
        if cells is not None:
            self.plane_cells = max(1, int(cells))
        if self.scene.lifter.plane is not None and self._last_plane is not None:
            self._show_plane(self._last_plane[0], self._last_plane[1])
        self._on_change()

    @property
    def plane_mode(self):
        """Interrupteur « Plan net » : vrai si un plan est posé ou attend son clic."""
        lf = self.scene.lifter
        return (lf.plane is not None and lf.scan is not None) or self.picking_plane

    def set_plane_mode(self, on):
        """Interrupteur de la palette. ON : le dessin se pose sur un plan net
        (le dernier plan de ce scan est remis ; sinon le prochain clic le pose).
        OFF : dessin libre, il suit le scan. Le plan est gardé pour y revenir."""
        lifter = self.scene.lifter
        if not on:
            self.picking_plane = False
            if lifter.plane is not None:
                lifter.set_plane(None)
                self._grid, self._quad, self._cells = [], [], []
                self.scene.invalidate()
            self.session._warn("Free draw: drawings follow the scan" if lifter.active
                               else "Free draw on the ground Y = 0")
            return False
        if lifter.plane is not None:
            return True
        if lifter.scan is None:
            self.session._warn("Flat plane: pick a scan first (Support). On the ground Y = 0, "
                               "drawings are already exactly flat")
            return False
        if self.session.pending is not None:
            self.session._warn("Drawing in progress: W or Esc before switching to the flat plane")
            return False
        last = self._last_plane
        if last is not None and last[2] is lifter.scan and abs(
                sum(a * b for a, b in zip(last[0].n, lifter.frame.w()))) >= 0.34:
            lifter.set_plane(last[0])
            self.scene.invalidate()
            self._show_plane(last[0], last[1])
            self.session._warn("Flat plane back: drawings lie on it (\"Re-pick\" to choose another)")
            return True
        return self.start_plane_pick()

    def clear_plane(self):
        self.picking_plane = False
        self.scene.lifter.set_plane(None)
        self._grid, self._quad, self._cells = [], [], []
        self.scene.invalidate()
        self.session._warn("No flat plane: drawings follow the scan again" if self.scene.lifter.active
                           else "No flat plane")

    # ---------------------------------------------------------- redressement
    def straighten_selected(self, tolerance_pct=5.0):
        """Redresse les maillages sélectionnés : faces presque coplanaires
        aplaties, arêtes presque alignées redressées (Ctrl+Z annule)."""
        lifter = self.scene.lifter
        nodes = [n for n in (cmds.ls(selection=True, long=True, transforms=True) or [])
                 if cmds.listRelatives(n, shapes=True, type="mesh", fullPath=True, noIntermediate=True)]
        if lifter.scan is not None:
            src = cmds.ls(lifter.name, long=True) or []
            nodes = [n for n in nodes if n not in src]
        if not nodes:
            self.session._warn("Select the mesh(es) to straighten (fill or assembly)")
            return None
        if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            cmds.loadPlugin(PLUGIN_PATH, quiet=True)
        tol = max(0.1, float(tolerance_pct)) / 100.0
        done = []
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: straighten")
        try:
            for node in nodes:
                try:
                    verts, faces = self.scene.read_mesh(node)
                except ValueError as exc:
                    self.session._warn(str(exc))
                    continue
                groups = self.scene.read_planes(node, len(verts))
                new, info = st.straighten(verts, faces, tol, groups=groups)
                cmds.plasmaSetPoints(json.dumps({"mesh": node, "points": [list(p) for p in new]}))
                done.append(info)
                log("redressement %s : %s" % (node, info))
        finally:
            cmds.undoInfo(closeChunk=True)
        if not done:
            return None
        planes = sum(i["planes"] for i in done)
        drawn = sum(i["drawn_planes"] for i in done)
        self.session._warn("Straightened at %g %%: %d planes (%d from the drawing), %d straight edges, %d sharp corners, "
                           "mean move %.3g, max %.3g. Ctrl+Z to undo"
                           % (tolerance_pct, planes, drawn, sum(i["lines"] for i in done),
                              sum(i["corners"] for i in done), max(i["mean_move"] for i in done),
                              max(i["max_move"] for i in done)))
        return done

    def _ctx_drag(self, *_):
        if not self.active or not (self.left_down or self.middle_down):
            return
        t0 = time.perf_counter()
        self._moving = True
        try:
            self.session.on_move(self._ctx_pointer("dragPoint"))
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
        finally:
            self._moving = False
        perf.add("souris.glisser", time.perf_counter() - t0)

    def _ctx_release(self, *_):
        if not self.active or not (self.left_down or self.middle_down):
            return
        try:
            self.session.on_release(self._ctx_pointer("dragPoint"))
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
        finally:
            self.left_down = False
            self.middle_down = False
        # Fin de geste : la ligne exacte remplace la version légère, palette à jour.
        self._refresh_views()
        self._notify()

    # ---------------------------------------------------------- survol
    def _view_under(self, gpos):
        """(vue, widget racine, position locale) sous le point écran gpos, ou None."""
        hit = QtWidgets.QApplication.widgetAt(gpos)
        for view, root in self.views:
            if root is None or not root.isVisible():
                continue
            local = root.mapFromGlobal(gpos)
            if not root.rect().contains(local):
                continue
            if hit is not None and hit is not root and not root.isAncestorOf(hit):
                continue  # une fenêtre (la palette...) est au-dessus de la vue
            return view, root, local
        return None

    def _cursor_over_view(self):
        return self._view_under(QtGui.QCursor.pos()) is not None

    def _poll_hover(self):
        if not self.active:
            return
        try:
            if QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton:
                return  # pendant un clic, le contexte Maya pilote
            gpos = QtGui.QCursor.pos()
            key = (gpos.x(), gpos.y())
            if key == self._last_cursor:
                return
            self._last_cursor = key
            self._hover(self._view_under(gpos))
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())

    def _hover(self, found):
        if found is None:
            if self._hover_view is not None:
                self._hover_view = None
                self.session.on_leave()
            return
        view, root, local = found
        self._hover_view = view
        ratio = view.portWidth() / float(max(1, root.width()))
        t0 = time.perf_counter()
        self._moving = True
        self._move_view = view
        try:
            self.session.on_move(self._make_pointer(view, root, local.x() * ratio,
                                                    view.portHeight() - local.y() * ratio))
        finally:
            self._moving = False
        perf.add("souris.survol", time.perf_counter() - t0)

    def _app_event(self, obj, event):
        t = event.type()
        if t not in (Q.ShortcutOverride, Q.KeyPress, Q.KeyRelease):
            return False
        if not self.active:
            return False
        key = event.key()
        if key == QtCore.Qt.Key_Shift:
            if t != Q.ShortcutOverride:
                self.session.set_shift(t == Q.KeyPress)
            return False
        if self.session.tool == CLASSIC and self._classic_key_event(t, event, key):
            return True
        if self.session.tool != CLASSIC and self._pose_undo_key(t, event, key):
            return True
        action = KEY_ACTIONS.get(key)
        if action is None or _typing_widget():
            return False
        if key == QtCore.Qt.Key_Q and self.session.pending is None and self.session.editing is None:
            return False        # nothing to validate: Q stays Maya's Select tool
        # W / Enter validate wherever the cursor is (over the palette too): the
        # other keys only act over a 3D view.
        if action not in (VALIDATE, ENTER) and not self._cursor_over_view():
            return False
        mods = event.modifiers()
        if _has(mods, QtCore.Qt.ControlModifier) or _has(mods, QtCore.Qt.AltModifier) \
                or _has(mods, QtCore.Qt.MetaModifier):
            return False
        if t == Q.ShortcutOverride:
            event.accept()  # W n'active pas l'outil Déplacer de Maya
            return True
        if t == Q.KeyPress and not event.isAutoRepeat():
            if self.picking_plane and action == CANCEL:
                self.picking_plane = False
                self.session._warn("Flat plane placing cancelled")
                return True
            if action in (VALIDATE, ENTER):
                self._validate_key_at = time.time()
            self.session.on_key(action)
        return True

    def _pose_undo_key(self, t, event, key):
        """v0.29.0 (Romain: « Le Ctrl+Z doit annuler la pose de point pendant le
        draw »): while a drawing is in progress, Ctrl+Z undoes its last step
        (point placed or moved, stroke...) instead of Maya's undo."""
        if key not in (QtCore.Qt.Key_Z, QtCore.Qt.Key_Y) or _typing_widget():
            return False
        mods = event.modifiers()
        if not _has(mods, QtCore.Qt.ControlModifier) or _has(mods, QtCore.Qt.AltModifier):
            return False
        s = self.session
        redo = key == QtCore.Qt.Key_Y or _has(mods, QtCore.Qt.ShiftModifier)
        if redo:
            # v0.35.1 (PC test of 0.35.0: the Ctrl+Y key did nothing on a Tube
            # Path being edited): redo of the tube's own steps
            if s.tube_edit is None or not s.tube_edit.get("redo"):
                return False
        else:
            tube = s.tube_edit is not None and bool(s.tube_edit.get("undo"))   # v0.32.1: Tube Path being edited
            if s.pending is None and not s.pose_undo and not tube:
                return False
        if t == Q.ShortcutOverride:
            event.accept()   # Maya's undo / redo does not run
            return True
        if t == Q.KeyPress:
            s.on_key(REDO if redo else UNDO)
        return True

    # ---------------------------------------------------------- milieu, outil éteint (v0.29.0)
    def start_passive(self):
        """Middle drag on the points of the lines works with the tool off too
        (Romain: « même en QUAD MESH »). An application filter that only looks at
        middle presses; everything else goes on to Maya."""
        app = QtWidgets.QApplication.instance()
        if app is None or self._mmb_filter is not None:
            return
        self._mmb_filter = _Filter(self._mmb_event)
        app.installEventFilter(self._mmb_filter)

    def stop_passive(self):
        app = QtWidgets.QApplication.instance()
        if app is not None and self._mmb_filter is not None:
            app.removeEventFilter(self._mmb_filter)
        self._mmb_filter = None
        self._passive = None

    def _mmb_pointer(self, view, root, event):
        gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        local = root.mapFromGlobal(gp)
        ratio = view.portWidth() / float(max(1, root.width()))
        ptr = self._make_pointer(view, root, local.x() * ratio, view.portHeight() - local.y() * ratio)
        ptr.middle = True
        return ptr

    def _mmb_event(self, obj, event):
        t = event.type()
        if t not in (Q.MouseButtonPress, Q.MouseMove, Q.MouseButtonRelease):
            return False
        g = self._passive
        if g is None:
            if self.active or t != Q.MouseButtonPress or event.button() != QtCore.Qt.MiddleButton:
                return False
            if event.modifiers() != QtCore.Qt.NoModifier:
                return False   # Alt + middle: Maya's camera; Shift + middle: Maya's own use
            return self._mmb_press(event)
        view, root, was_active = g
        try:
            if t == Q.MouseMove:
                self._moving = True
                self._move_view = view
                try:
                    self.session.on_move(self._mmb_pointer(view, root, event))
                finally:
                    self._moving = False
                return True
            if t == Q.MouseButtonRelease and event.button() == QtCore.Qt.MiddleButton:
                self._passive = None
                try:
                    self.session.on_release(self._mmb_pointer(view, root, event))
                finally:
                    self.middle_down = False
                    if not was_active and self.active and self.session.pending is None:
                        self.deactivate()
                    self._refresh_views()
                    self._notify()
                return True
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            self._passive = None
        return t != Q.MouseButtonPress

    def _mmb_press(self, event):
        gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        if not self.views:
            try:
                self._collect_views()
            except Exception:  # noqa: BLE001
                return False
        found = self._view_under(gp)
        if found is None:
            return False
        view, root, _local = found
        if self.session.pending is not None or self.picking_plane:
            return False
        try:
            ptr = self._mmb_pointer(view, root, event)
            s = self.session
            near = False
            for snap in s._snaps():
                sc = ptr.project(snap.pos) if ptr.project else None
                if sc is not None and geo.dist(sc, ptr.screen) <= 1.5 * s.settings.snap_px:
                    near = True
                    break
            if not near:
                return False      # not on a line: Maya's middle button as usual
            was_active = self.active
            self._passive = (view, root, was_active)
            self.middle_down = True
            s.on_press(ptr)
            if s.gesture is None or not s.gesture.get("autosave"):
                self._passive = None
                self.middle_down = False
                if not was_active and self.active and s.pending is None:
                    self.deactivate()
            self._notify()
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            self._passive = None
            return False
        return True

    def _classic_key_event(self, t, event, key):
        """Classic tool (v0.20), like SplitIt V2: Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y undo
        and redo the contour point by point while it has steps (then Maya's own
        undo takes over), Delete removes the selected point (over a 3D view)."""
        if _typing_widget():
            return False
        mods = event.modifiers()
        ed = self.session.classic
        ctrl = _has(mods, QtCore.Qt.ControlModifier)
        if ctrl and not _has(mods, QtCore.Qt.AltModifier) and key in (QtCore.Qt.Key_Z, QtCore.Qt.Key_Y):
            redo = key == QtCore.Qt.Key_Y or _has(mods, QtCore.Qt.ShiftModifier)
            if not (ed.can_redo() if redo else ed.can_undo()):
                return False
            action = REDO if redo else UNDO
        elif key == QtCore.Qt.Key_Delete and not ctrl and not ed.empty() and self._cursor_over_view():
            action = DELETE
        else:
            return False
        if t == Q.ShortcutOverride:
            event.accept()   # Maya's own undo / delete hotkeys do not run
            return True
        if t == Q.KeyPress:
            self.session.on_key(action)
        return True

    # ---------------------------------------------------------- remplissage
    def group_selected(self):
        """« Container » : the selected drawings go into a new Path Container
        (v0.19.3). Fill on the container then takes exactly them."""
        self.apply_moves()   # lines moved with Maya's Move tool: written first (v0.21.1)
        sel = self.selection_info()
        ids = list(sel["drawings"])
        conts = list(sel.get("containers") or [])
        if not ids:
            self.session._warn("Select the drawings to group into a Path Container")
            return None
        if len(conts) > 1:
            self.session._warn("Select a single Path Container to add the drawings to")
            return None
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: Path Container")
        try:
            if conts:
                # A container and drawings selected: they join it.
                cont = conts[0]
                self.scene.add_to_container(cont, ids)
            else:
                cont = self.scene.make_container(ids)
        finally:
            cmds.undoInfo(closeChunk=True)
        name = self.scene.container_name(cont)
        if conts:
            self.session._warn("%d drawing%s added to %s. Fill with it selected updates its mesh. Ctrl+Z to undo"
                               % (len(ids), "s" * (len(ids) > 1), name))
            return cont
        try:
            cmds.select(self.scene._node_of(cont), replace=True)
        except Exception:  # noqa: BLE001
            pass
        self.session._warn("%s: %d drawing%s. Fill with it selected makes (or updates) its mesh. Ctrl+Z to undo"
                           % (name, len(ids), "s" * (len(ids) > 1)))
        return cont

    def fill_selected(self, rings=0, respect_segments=True):
        """Fill button (v0.19.3, Romain: "il faut selectionner ce Path Container
        pour pouvoir faire un fill (si deja un path ca l'update)").

        - A Path Container selected: its drawings are filled; if it already has
          a fill, that mesh is rebuilt (same name) with the current settings.
        - Drawings selected (no container): they are put in a new container,
          then filled.
        - Nothing selected: the drawings of the current side that are in no
          container yet are grouped and filled; if there are none, ask for a
          container."""
        self.apply_moves()   # lines moved with Maya's Move tool: written first (v0.21.1)
        sel = self.selection_info()
        conts = list(sel.get("containers") or [])
        if len(conts) > 1:
            self.session._warn("Select a single Path Container to fill")
            return None
        lifter = self.scene.lifter
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: fill")
        try:
            note = ""
            created, former = None, {}
            if not conts and sel["drawings"]:
                # Drawings of one container (v0.24.0: with free drawings too, which
                # then join it): that container, its mesh is made again. Before,
                # one free line selected with them made a second container and a
                # second mesh over the first.
                owners = {self.scene.container_of(i) for i in sel["drawings"]} - {None}
                if len(owners) == 1:
                    conts = list(owners)
                elif len(owners) > 1:
                    self.session._warn("The selected drawings are in %d Path Containers: select one "
                                       "container, or drawings of a single one" % len(owners))
                    return None
            joined = None
            if not conts:
                # v0.41.11 (Romain, 7 déc 16 h 32: « on doit pouvoir ajouter plusieurs
                # paths au maillage facilement »): free lines that close on a shape
                # already in a Path Container join it: its mesh is made again with
                # them, one welded mesh (not a second mesh beside it).
                free = list(sel["drawings"])
                if not free:
                    axis = lifter.frame.name if lifter.active else "+Y"
                    free = [c["id"] for c in self.scene.components()
                            if (c.get("axis", "+Y") == axis or not lifter.active or self.side_free)
                            and self.scene.container_of(c["id"]) is None]
                joined = self._neighbour_container(free)
                if joined is not None:
                    conts = [joined]
                    sel = dict(sel, drawings=free)
            if conts:
                cont = conts[0]
                extra = [i for i in sel["drawings"] if self.scene.container_of(i) != cont]
                if extra:
                    # Drawings selected with the container: they join it first.
                    self.scene.add_to_container(cont, extra)
                    note = "%d drawing%s added to %s. " % (len(extra), "s" * (len(extra) > 1),
                                                           self.scene.container_name(cont))
            else:
                ids = list(sel["drawings"])
                if not ids:
                    axis = lifter.frame.name if lifter.active else "+Y"
                    ids = [c["id"] for c in self.scene.components()
                           if (c.get("axis", "+Y") == axis or not lifter.active or self.side_free)
                           and self.scene.container_of(c["id"]) is None]
                if not ids:
                    self.session._warn("Select a Path Container to fill it (or update its mesh), "
                                       "or the drawings to group into one")
                    return None
                # v0.41.11: the shapes these lines close on, not filled yet, come with them
                ids += [i for i in self._neighbour_free(ids) if i not in ids]
                for i in ids:
                    found = self.scene.find(i)
                    if found is not None:
                        former[i] = (cmds.listRelatives(found[0], parent=True, fullPath=True) or [None])[0]
                cont = created = self.scene.make_container(ids)
                note = "%s made with %d drawing%s. " % (self.scene.container_name(cont), len(ids),
                                                         "s" * (len(ids) > 1))
            ids = self.scene.container_members(cont)
            if not ids:
                self.session._warn("%s is empty: put drawings in it first" % self.scene.container_name(cont))
                return None
            linked = self.scene.container_meshes(cont)
            if not linked:
                made = self.fill_quads(rings, respect_segments, only=ids, container=cont,
                                       name=self.scene.container_mesh_name(cont))
                if made and note:
                    self.session._warn(note + self.session.message)
                elif not made and created:
                    # v0.24.0: Fill refused, the container made for it is taken back.
                    why = self.session.message
                    if self.scene.drop_container(created, former):
                        self.session._warn(why)
                return made
            done = self._rebuild(linked, ids, rings, respect_segments, cont)
        finally:
            cmds.undoInfo(closeChunk=True)
        if done:
            self.session._warn("%s%s updated (%s). %s" % (note, ", ".join(done), self.scene.container_name(cont),
                                                           self.session.message))
        return done[0] if done else None

    def _neighbour_container(self, ids):
        """The one Path Container whose drawings the free lines `ids` close on
        (core/mitoyen.hosts_of), or None."""
        try:
            from ..core import mitoyen
            comps = self.scene.components()
            chosen = set(ids)
            mine = [c for c in comps if c["id"] in chosen and self.scene.container_of(c["id"]) is None]
            lines = [c for c in mine if not c.get("closed")]
            if not lines or len(mine) != len(chosen):
                return None
            rest = [c for c in comps if c["id"] not in chosen
                    and c.get("type") not in ("tube_path", "bevel_path")]
            owners = {self.scene.container_of(h["id"]) for h in mitoyen.hosts_of(lines, rest)} - {None}
            return owners.pop() if len(owners) == 1 else None
        except Exception:  # noqa: BLE001 - filled as before
            log(traceback.format_exc())
            return None

    def _neighbour_free(self, ids):
        """Ids of the drawings in no container that the lines `ids` close on."""
        try:
            from ..core import mitoyen
            comps = self.scene.components()
            chosen = set(ids)
            lines = [c for c in comps if c["id"] in chosen and not c.get("closed")]
            rest = [c for c in comps if c["id"] not in chosen
                    and c.get("type") not in ("tube_path", "bevel_path")
                    and self.scene.container_of(c["id"]) is None]
            return [h["id"] for h in mitoyen.hosts_of(lines, rest)] if lines else []
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            return []

    def _rebuild(self, linked, ids, rings, respect, cont):
        """Fills rebuilt with the same name; the old mesh stays if it fails."""
        done = []
        for node, _src in linked:
            short = node.split("|")[-1]
            made, old = None, None
            try:
                old = cmds.rename(node, short + "_ancien")
                made = self.fill_quads(rings=rings, respect_segments=respect, only=ids, name=short,
                                       container=cont)
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            try:
                if made and old:
                    self.scene.carry_look(old, made)
                    self.scene.delete_nodes([old])
                elif old:
                    cmds.rename(old, short)
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            if made:
                done.append(short)
        return done

    def set_fill_support(self, value):
        self.fill_support = max(0.0, float(value))

    def set_fill_size(self, value):
        self.fill_size = max(0.0, float(value))

    def set_fill_relax(self, on):
        self.fill_relax = bool(on)

    def fill_quads(self, rings=0, respect_segments=True, only=None, name=None, container=None,
                   support=None, size=None):
        """Fill (see _fill_quads); the open lines closed by the fill are told."""
        self._closing = None
        self._lines_note = None
        self._fill_opts = (self.fill_support if support is None else float(support),
                           self.fill_size if size is None else float(size))
        made = self._fill_quads(rings, respect_segments, only=only, name=name, container=container)
        if made and self._lines_note:
            # v0.24.0: interior lines that could not be made edges of the mesh, and why.
            self.session.message = "%s · interior lines not followed: %s" % (self.session.message or "",
                                                                           self._lines_note)
        cl = self._closing
        if made and cl:
            note = "%d open line%s closed by the fill" % (cl["open"], "s" * (cl["open"] > 1))
            extra = []
            if cl.get("gaps_closed"):
                extra.append("%d gap%s bridged" % (cl["gaps_closed"], "s" * (cl["gaps_closed"] > 1)))
            if cl.get("trimmed"):
                extra.append("%d overshoot%s cut" % (cl["trimmed"], "s" * (cl["trimmed"] > 1)))
            if extra:
                note += " (%s)" % ", ".join(extra)
            self.session.message = (self.session.message or "") + " · " + note
        return made

    def _fill_quads(self, rings=0, respect_segments=True, only=None, name=None, container=None):
        """Remplit en quads entre les composants validés (Ctrl+Z annule).

        Le maillage garde la liste de ses dessins (attribut plasmaSource) : quand
        l'un d'eux est modifié (édition, Bevel point), il est refait tout seul.
        only / name : dessins et nom imposés, pour cette mise à jour."""
        if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            cmds.loadPlugin(PLUGIN_PATH, quiet=True)
        comps = self.scene.components()
        lifter = self.scene.lifter
        if only is not None:
            chosen = set(only)
        else:
            try:
                chosen = set(self.scene.selection()["drawings"])
            except Exception:  # noqa: BLE001
                chosen = set()
        if chosen:
            # Des dessins sont sélectionnés : on ne remplit qu'entre eux.
            every = comps
            comps = [c for c in comps if c["id"] in chosen]
            # v0.41.8 (Romain, 7 déc 15 h 45: « gérer les edge draw partagés »): a
            # selected open line that closes on a shape not selected takes it as
            # its neighbour: only the line's side is filled, with the neighbour's
            # points on the shared edge.
            try:
                from ..core import mitoyen
                rest = [c for c in every if c["id"] not in chosen
                        and c.get("type") not in ("tube_path", "bevel_path")]
                for h in mitoyen.hosts_of([c for c in comps if not c.get("closed")], rest):
                    ghost = dict(h)
                    ghost["data"] = dict(h.get("data") or {}, context=True)
                    comps.append(ghost)
            except Exception:  # noqa: BLE001 - filled as before
                log(traceback.format_exc())
        tubes = [c for c in comps if c.get("type") == "tube_path"]
        if tubes:
            # v0.32.0: Tube Paths are filled on their own, a tube of quads each.
            if len(tubes) < len(comps):
                self.session._warn("A Tube Path is filled on its own: select only Tube Paths, or only the "
                                   "other lines (Ctrl+click in the Outliner)")
                return None
            return self._fill_tubes(tubes, only, name, container)
        bevels = [c for c in comps if c.get("type") == "bevel_path"]
        if bevels:
            # v0.26.0: Bevel Paths are filled on their own, a strip of quads each.
            if len(bevels) < len(comps):
                self.session._warn("A Bevel Path is filled on its own: select only Bevel Paths, or only the "
                                   "other lines (Ctrl+click in the Outliner)")
                return None
            return self._fill_bevels(bevels, only, name, container)
        if lifter.scan is None and (lifter.air or self._lines_in_air(comps)):
            # v0.23.0: lines on several planes (no scan): a 3D surface between them.
            return self._fill_air(comps, rings, respect_segments, only, name, container)
        on_scan = lifter.scan is not None and lifter.plane is None and lifter.active
        if on_scan and self.side_free and comps:
            # v0.40.9: WZX Retopo, every line whatever the side it was kept from:
            # filled on their own plane, laid on the scan.
            # v0.41.16 (Romain, 7 déc 18 h 27, relevé 1830: « scène ouverte ça ne
            # fonctionne pas », 38 of 80 border vertices over 0.5 cm off the line,
            # up to 3.56 cm): also when the lines are of the current view. Filled
            # in the view's 2D, each vertex was dropped on the scan along the view,
            # the border too, while the line runs between its force points: only
            # this fill keeps the border on the lines. The view's fill if it fails.
            same = all(c.get("axis", "+Y") == lifter.frame.name for c in comps)
            made = self._fill_scan_plane(comps, rings, respect_segments, only, name, container, quiet=same)
            if made or not same:
                return made
        if lifter.active:
            # Seule la face de l'axe courant : le dessus et le dessous d'une pièce
            # se superposent vus dans l'axe, ils se remplissent séparément.
            comps = [c for c in comps if c.get("axis", "+Y") == lifter.frame.name]
        support, size = getattr(self, "_fill_opts", (self.fill_support, self.fill_size))
        if on_scan and air_core.side_on(comps, self._comps3(comps)):
            # v0.40.8: drawn round the scan, the shape folds seen in its axis.
            return self._fill_scan_plane(comps, rings, respect_segments, only, name, container)
        try:
            res = assembly.fill_regions(comps, rings=rings, respect_segments=respect_segments,
                                        support=support, size=size or None, relax=self.fill_relax)
        except fill.FillError as exc:
            if on_scan:
                # v0.40.8: on the shape's own plane before giving up.
                made = self._fill_scan_plane(comps, rings, respect_segments, only, name, container,
                                             quiet=True)
                if made:
                    return made
            self.session._warn(str(exc))
            return None
        self._closing = res.info.get("closing")
        self._lines_note = res.info.get("lines_note")
        missing = lifter.missing(res.vertices)
        faces = fill.faces_y_up(res)  # normales vers +Y vu de dessus
        if lifter.active and lifter.frame.uv_cross_w() > 0:
            faces = [tuple(reversed(f)) for f in faces]  # normales vers l'observateur de l'axe
        # Données du dessin : les sommets de cette face viennent de formes tracées
        # ensemble ; exacts sur un plan de dessin (ou le sol), à vérifier sur un scan.
        exact = lifter.plane is not None or not lifter.active
        planes = {"vertices": len(res.vertices),
                  "groups": [{"start": 0, "end": len(res.vertices), "exact": exact}]}
        source = {"ids": [c["id"] for c in comps if not (c.get("data") or {}).get("context")], "rings": int(rings), "respect": bool(respect_segments),
                  "axis": lifter.frame.name if lifter.active else "+Y", "vertices": len(res.vertices),
                  "support": support, "size": size}
        if container:
            source["container"] = container
        try:
            # v0.21.0: fingerprint of the lines, to tell when the mesh is out of date.
            source["stamp"] = self.scene.drawings_stamp(list(only) if only is not None else source["ids"])
        except Exception:  # noqa: BLE001 - the mesh is made anyway, its state is "unknown"
            log(traceback.format_exc())
        fixed = {}
        if lifter.active and lifter.plane is None:
            try:
                fixed = surf_core.primitive_vertices(comps, res.vertices, lifter.frame,
                                                       lift=lifter.lift_all)
            except Exception:  # noqa: BLE001 - lifted on the scan as before
                log(traceback.format_exc())
        name = self.scene.create_mesh(res.vertices, faces, planes=planes, source=source, name=name,
                                      fixed=fixed)
        if container:
            try:
                name = self.scene.put_in_container(name, container)   # v0.20.2: under its container
            except Exception:  # noqa: BLE001 - the mesh stays at the root
                log(traceback.format_exc())
        q = res.info
        parts = q.get("regions", 1)
        if missing:
            self.session._warn("%d quads created, but %d vertices are off the source mesh: they take "
                               "the height of their neighbour. Ctrl+Z to undo" % (q["quads"], missing))
            return name
        if lifter.active:
            # Contrôle toujours fait contre le scan, même dessiné sur un plan net.
            scan_lf = lifter if lifter.plane is None else surf_core.Lifter(
                lifter.scan, lifter.offset, lifter.name, lifter.frame)
            gap, crossed = surf_core.clearance(scan_lf, res.vertices, lifter.lift_all(res.vertices),
                                               surf_core.mesh_edges(res.faces))
            if crossed:
                self.session._warn("%d quads created on the scan%s, but the scan pokes %.3g above "
                                   "%d edges (bumps between two vertices): raise the offset or the "
                                   "segments. Ctrl+Z to undo"
                                   % (q["quads"], self._lines_text(q) if q.get("lines") else "", -gap, crossed))
                return name
        guides = len(q.get("guides") or [])
        guide_txt = (", %d guide line%s" % (guides, "s" * (guides > 1))) if guides else ""
        if q.get("lines"):
            self.session._warn("%d quads created%s: Ctrl+Z to undo" % (q["quads"], self._lines_text(q)))
            return name
        if parts > 1:
            self.session._warn("%d quads created in %d welded parts%s, min angle %d deg: Ctrl+Z to undo"
                               % (q["quads"], parts, guide_txt, round(q["min_angle"])))
            return name
        if q.get("blocks"):
            holes = q.get("holes", 0)
            cells = q.get("cells", 0)
            self.session._warn("%d quads created (grid of %d block%s%s, min angle %d deg): Ctrl+Z to undo"
                               % (q["quads"], cells, "s" * (cells > 1),
                                  (", %d hole%s" % (holes, "s" * (holes > 1))) if holes else "",
                                  round(q["min_angle"])))
            return name
        if q.get("single") and q.get("core"):
            self.session._warn("%d quads created (%d points, %d rings around a %dx%d core, min angle %d deg): "
                               "Ctrl+Z to undo" % (q["quads"], res.loop_points, res.rings, q["core"][0],
                                                   q["core"][1], round(q["min_angle"])))
            return name
        self.session._warn("%d quads created (%d points x %d rings%s, min angle %d deg): Ctrl+Z to undo"
                           % (q["quads"], res.loop_points, res.rings, guide_txt, round(q["min_angle"])))
        return name

    @staticmethod
    def _lines_text(q):
        """' in 9 patches along the lines (...)' for a fill that follows the
        interior lines (v0.24.0)."""
        ln = q.get("lines") or {}
        bits = []
        if ln.get("added"):
            bits.append("%d corner line%s added" % (ln["added"], "s" * (ln["added"] > 1)))
        if ln.get("extended"):
            bits.append("%d end%s carried on" % (ln["extended"], "s" * (ln["extended"] > 1)))
        if ln.get("loose"):
            bits.append("%d line%s left out, reaching nothing" % (len(ln["loose"]), "s" * (len(ln["loose"]) > 1)))
        return " in %d patch%s along the lines%s, min angle %d deg" % (
            ln.get("patches", 0), "es" * (ln.get("patches", 0) > 1),
            (" (%s)" % ", ".join(bits)) if bits else "", round(q.get("min_angle", 0.0)))

    # ---------------------------------------------------------- Assist (v0.36.0)
    # Romain, 6 déc 2026 19 h 04 (crédit API de l'abonnement Max) et carte de
    # 20 h 13 : « Bouton Assist ». The active view is captured with what it
    # shows and sent to Claude in a thread (Maya keeps working); the answer comes
    # back on Maya's main thread, each pixel Claude chose becomes a ray of the
    # view AS IT WAS at the capture (the camera may move meanwhile), the session
    # reads the scan there and shows the proposals in purple: W keeps them.
    ASSIST_LONG_SIDE = 1568          # pixels: Claude reads the image at this size or less
    ASSIST_AREA = 1150000            # and about this many pixels (no resize by the API)

    def assist(self, instruction=""):
        ses = self.session
        if self._assist_job is not None:
            ses._warn("Assist: Claude is still answering (%d s)" % (time.time() - self._assist_job["t0"]))
            return False
        if ses.pending is not None or ses.editing is not None:
            ses._warn("Drawing in progress: W or Esc before asking Assist")
            return False
        if self.scene.lifter.scan is None:
            ses._warn("Assist reads a scan: pick the input mesh first (Support > Input mesh: Pick)")
            return False
        if not self.active and not self.activate():
            return False
        try:
            view = omui.M3dView.active3dView()
            png, size, unproject, centre = self._assist_capture(view)
        except Exception as exc:  # noqa: BLE001 - said, nothing sent
            log("Assist capture: %s\n%s" % (exc, traceback.format_exc()))
            ses._warn("Assist: the view could not be captured (%s)" % exc)
            return False
        ctx = self._assist_context(centre)
        job = {"t0": time.time(), "size": size, "unproject": unproject, "view": centre,
               "result": None, "error": None, "instruction": instruction}
        self._assist_job = job

        def run():
            try:
                job["result"] = assist_core.ask(png, size, ctx, instruction)
            except assist_core.AssistError as exc:
                job["error"] = str(exc)
            except Exception as exc:  # noqa: BLE001 - every failure comes back as a message
                job["error"] = "Assist: %s" % exc
                log("Assist request: %s\n%s" % (exc, traceback.format_exc()))
            try:
                import maya.utils
                maya.utils.executeDeferred("import %s as _pdc; _pdc._assist_done()" % __name__)
            except Exception:  # noqa: BLE001
                pass

        import threading
        threading.Thread(target=run, name="plasma_assist", daemon=True).start()
        ses.message = "Assist: Claude looks at the view (%d x %d)... about 20 to 60 s, keep working" % size
        self._on_change()
        return True

    def _assist_finish(self):
        job, self._assist_job = self._assist_job, None
        ses = self.session
        if job is None:
            return
        took = time.time() - job["t0"]
        if job["error"]:
            ses._warn(job["error"])
            self._on_change()
            return
        props, words = job["result"]
        log("Assist: %d proposals in %.1f s (%s)" % (len(props), took, words[:200]))
        if not props:
            ses._warn("Assist: no proposal%s" % ((" · " + words) if words else ""))
            self._on_change()
            return
        if ses.pending is not None or ses.editing is not None:
            ses._warn("Assist: answer dropped, a drawing was in progress (ask again)")
            return
        rays = [[job["unproject"](u, v) for (u, v) in _assist_pixels(p, job["size"])] for p in props]
        if self.scene.lifter.scan is None:
            ses._warn("Assist: the scan was put away meanwhile")
            return
        if not self.active:
            self.activate()
        ses.assist_build(props, rays, view=job["view"], words=words)
        self._on_change()

    def _assist_capture(self, view):
        """(png bytes, (w, h), unproject(u, v) -> ray, centre direction) of a 3D
        view. The rays come from the view's matrices at the capture."""
        pw, ph = view.portWidth(), view.portHeight()
        img = om.MImage()
        self._assist_capturing = True
        try:
            view.refresh(False, True)
            view.readColorBuffer(img, True)
        finally:
            self._assist_capturing = False
            view.scheduleRefresh()
        k = min(1.0, self.ASSIST_LONG_SIDE / float(max(pw, ph)),
                (self.ASSIST_AREA / float(max(1, pw * ph))) ** 0.5)
        w, h = max(1, int(round(pw * k))), max(1, int(round(ph * k)))
        if (w, h) != (pw, ph):
            img.resize(w, h, False)
        if ASSIST_FLIP:
            img.verticalFlip()
        path = os.path.join(_assist_dir(), "assist_capture.png")
        img.writeToFile(path, "png")
        with open(path, "rb") as f:
            png = f.read()
        inv = (view.modelViewMatrix() * view.projectionMatrix()).inverse()

        def point(x, y, z):
            q = om.MPoint(x, y, z, 1.0) * inv
            return (q.x / q.w, q.y / q.w, q.z / q.w)

        def unproject(u, v):
            # capture pixel (origin top left) -> normalised device coordinates
            x = 2.0 * (u + 0.5) / w - 1.0
            y = 1.0 - 2.0 * (v + 0.5) / h
            a, b = point(x, y, -1.0), point(x, y, 1.0)
            return a, (b[0] - a[0], b[1] - a[1], b[2] - a[2])

        o, d = unproject(w / 2.0 - 0.5, h / 2.0 - 0.5)
        return png, (w, h), unproject, d

    def _assist_context(self, centre):
        lf = self.scene.lifter
        ctx = {"scan": (lf.name or "").split("|")[-1], "unit": self.session.unit or "cm"}
        try:
            b = cmds.exactWorldBoundingBox(lf.name)
            ctx["bbox"] = ((b[0], b[1], b[2]), (b[3], b[4], b[5]))
        except Exception:  # noqa: BLE001 - the bbox only helps
            pass
        n = (sum(c * c for c in centre) ** 0.5) or 1.0
        d = [c / n for c in centre]
        i = max(range(3), key=lambda j: abs(d[j]))
        words = {(2, -1): "front", (2, 1): "back", (1, -1): "top", (1, 1): "bottom",
                 (0, -1): "right side", (0, 1): "left side"}[(i, 1 if d[i] > 0 else -1)]
        ctx["view"] = "%s, looking along (%.2f, %.2f, %.2f)%s" % (
            words, d[0], d[1], d[2], "" if abs(d[i]) > 0.95 else " (three-quarter view)")
        counts = {}
        try:
            for c in self.scene.components():
                k = LABELS.get(c["type"], c["type"])
                counts[k] = counts.get(k, 0) + 1
        except Exception:  # noqa: BLE001
            pass
        ctx["drawings"] = counts
        return ctx

    # ---------------------------------------------------------- scan de test (v0.24.0)
    SCAN_TEST_FILE = "metal_jerrycan_1k.fbx"
    SCAN_TEST_NAME = "scan_jerrycan"

    def import_scan_test(self):
        """Romain, 6 déc 2026 : « Tu mettras un bouton dans le script "Import
        ScanTest" qui l'importe directement ». The jerrycan shipped with the
        tool (Poly Haven, CC0) is imported, triangulated, named scan_jerrycan and
        taken as the scan, seen from the front (+Z). Already in the scene: it is
        taken as the scan again, nothing is imported twice."""
        if self.session.pending is not None or self.session.editing is not None:
            self.session._warn("Drawing in progress: W or Esc before importing the test scan")
            return None
        here = cmds.ls(self.SCAN_TEST_NAME, type="transform", long=True) or []
        node = here[0] if here else None
        if node is None:
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scans",
                                self.SCAN_TEST_FILE).replace("\\", "/")
            if not os.path.isfile(path):
                self.session._warn("Test scan not found in the tool's folder: %s" % path)
                return None
            try:
                if not cmds.pluginInfo("fbxmaya", q=True, loaded=True):
                    cmds.loadPlugin("fbxmaya", quiet=True)
            except Exception:  # noqa: BLE001
                self.session._warn("Maya's FBX plug-in (fbxmaya) could not be loaded: the test scan is an FBX file")
                return None
            cmds.undoInfo(openChunk=True, chunkName="PLASMA: import the test scan")
            try:
                before = set(cmds.ls(assemblies=True, long=True) or [])
                m0 = set(cmds.ls(type="mesh", long=True, noIntermediate=True) or [])
                # v0.27.0 (Romain, 13 h 48): with a "metal_jerrycan" already in the scene,
                # Maya's FBX import updated it instead of adding one ("holds no mesh").
                # Always a new one: add mode, in a namespace of its own, merged back after.
                try:
                    import maya.mel as mel
                    mel.eval("FBXImportMode -v add")
                except Exception:  # noqa: BLE001 - older FBX plug-in: the namespace is enough
                    pass
                ns = "plasmaScanTest"
                while cmds.namespace(exists=ns):
                    ns += "_"
                cmds.file(path, i=True, type="FBX", ignoreVersion=True, namespace=ns,
                          mergeNamespacesOnClash=False, options="fbx")
                meshes = [m for m in (cmds.ls(type="mesh", long=True, noIntermediate=True) or []) if m not in m0]
                if not meshes:
                    self.session._warn("The test scan was imported but holds no mesh")
                    return None
                trs = []
                for m in meshes:
                    t = cmds.listRelatives(m, parent=True, fullPath=True)[0]
                    if t not in trs:
                        trs.append(t)
                if len(trs) > 1:
                    node = cmds.polyUnite(trs, constructionHistory=False, name=self.SCAN_TEST_NAME)[0]
                else:
                    node = cmds.rename(trs[0], self.SCAN_TEST_NAME)
                node = (cmds.ls(node, long=True) or [node])[0]
                if cmds.listRelatives(node, parent=True):
                    node = cmds.parent(node, world=True)[0]
                    node = (cmds.ls(node, long=True) or [node])[0]
                cmds.polyTriangulate(node, constructionHistory=False)
                cmds.delete(node, constructionHistory=True)
                cmds.makeIdentity(node, apply=True, translate=True, rotate=True, scale=True)
                cmds.sets(node, edit=True, forceElement="initialShadingGroup")
                if cmds.namespace(exists=ns):
                    cmds.namespace(removeNamespace=ns, mergeNamespaceWithRoot=True)
                    node = (cmds.ls(self.SCAN_TEST_NAME, long=True) or cmds.ls("*" + self.SCAN_TEST_NAME,
                                                                               long=True) or [node])[0]
                # What came with the file besides the mesh (empty groups) goes away.
                for extra in set(cmds.ls(assemblies=True, long=True) or []) - before:
                    if extra != node and cmds.objExists(extra) and \
                            not cmds.listRelatives(extra, allDescendents=True, type="mesh"):
                        try:
                            cmds.delete(extra)
                        except Exception:  # noqa: BLE001
                            pass
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
                self.session._warn("The test scan could not be imported (see the Script Editor)")
                return None
            finally:
                cmds.undoInfo(closeChunk=True)
        if self.set_source(node) is None:
            return None
        self.set_projection("+Z")
        try:
            cmds.select(node, replace=True)
            cmds.viewFit(animate=False)
            cmds.select(clear=True)
        except Exception:  # noqa: BLE001
            pass
        self.session._warn("Test scan %s: %s as the scan, seen from the front (+Z). Jerrycan, Poly Haven, CC0"
                           % ("taken again" if here else "imported", self.SCAN_TEST_NAME))
        return node

    # ---------------------------------------------------------- traits dans l'air (v0.23.0)
    @staticmethod
    def _lines_in_air(comps):
        """True when the lines are not all flat on the ground Y = 0: drawn on
        planes in the air (Top / Front / Side), or once on a scan."""
        pts = [p for c in comps if not fill.is_guide(c) for p in (c.get("points3") or ())]
        if not pts:
            return False
        size = max(max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3)) or 1.0
        return any(abs(p[1]) > 1e-6 * size for p in pts)

    def _fill_air(self, comps, rings, respect_segments, only, name, container):
        """Fill between lines on several planes (Romain, 6 déc : « Traits dans
        l'air, sans scan ») : the lines are filled on the plane where they
        enclose the most, then each vertex is raised onto a smooth surface that
        goes through every line (outline and profiles). One mesh, linked to its
        lines like any fill."""
        comps3 = [{"id": c["id"], "type": c.get("type"), "closed": c.get("closed"),
                   "points3": c.get("points3") or [], "data": c.get("data") or {},
                   **({"role": "guide"} if fill.is_guide(c) else {})} for c in comps]
        normals = [tuple(c.get("support_normal") or (0.0, 1.0, 0.0)) for c in comps]
        try:
            verts3, faces, info, res = air_core.fill_3d(comps3, rings=rings, respect_segments=respect_segments,
                                                        normals=normals, relax=self.fill_relax)
        except fill.FillError as exc:
            self.session._warn(str(exc))
            return None
        self._closing = info.get("closing")
        n = len(verts3)
        planes = {"vertices": n, "groups": [{"start": 0, "end": n, "exact": False}]}
        source = {"ids": [c["id"] for c in comps if not (c.get("data") or {}).get("context")], "rings": int(rings), "respect": bool(respect_segments),
                  "axis": "3d", "vertices": n}
        if container:
            source["container"] = container
        try:
            source["stamp"] = self.scene.drawings_stamp(list(only) if only is not None else source["ids"])
        except Exception:  # noqa: BLE001 - the mesh is made anyway, its state is "unknown"
            log(traceback.format_exc())
        made = self.scene.create_mesh(res.vertices, faces, planes=planes, source=source, name=name,
                                      verts3d=verts3)
        if container:
            try:
                made = self.scene.put_in_container(made, container)
            except Exception:  # noqa: BLE001 - the mesh stays at the root
                log(traceback.format_exc())
        a = info.get("air") or {}
        rise = a.get("rise", 0.0)
        shape = ("flat" if a.get("flat") else "curved, %.3g high" % rise)
        apart = ""
        if a.get("conflicts"):
            # v0.23.1: lines that no longer meet (a profile moved up...).
            n = len(a["conflicts"])
            apart = (". %d place%s where lines do not meet (up to %.3g apart): the surface follows the outline, "
                     "then the line changed last" % (n, "s" if n > 1 else "", a.get("max_gap", 0.0)))
        self.session._warn("%d quads created between the lines (3D surface, %s, min angle %d deg seen "
                           "from the base plane)%s: Ctrl+Z to undo"
                           % (info.get("quads", len(faces)), shape, round(info.get("min_angle", 0.0)), apart))
        return made

    @staticmethod
    def _comps3(comps):
        return [{"id": c["id"], "type": c.get("type"), "closed": c.get("closed"),
                 "points3": c.get("points3") or [], "data": c.get("data") or {},
                 **({"role": "guide"} if fill.is_guide(c) else {})} for c in comps]

    def _fill_scan_plane(self, comps, rings, respect_segments, only, name, container, quiet=False):
        """v0.40.8 (Romain, 7 déc 12 h 22 : « il ne veut pas prendre le path
        alors que c'est une forme assez simple ») : lines on a scan filled on
        their own mean plane, the vertices inside pressed onto the scan at the
        offset (core/air.fill_on_scan). None when it does not fill either."""
        lifter = self.scene.lifter
        scan = lifter.scan
        near = getattr(scan, "ray_hit_near", None)
        if near is None:
            return None
        try:
            verts3, faces, info, res = air_core.fill_on_scan(self._comps3(comps), near, lifter.lift_offset,
                                                             rings=rings, respect_segments=respect_segments,
                                                             relax=self.fill_relax)
        except fill.FillError as exc:
            if not quiet:
                self.session._warn(str(exc))
            return None
        self._closing = info.get("closing")
        self._lines_note = info.get("lines_note")
        n = len(verts3)
        planes = {"vertices": n, "groups": [{"start": 0, "end": n, "exact": False}]}
        source = {"ids": [c["id"] for c in comps if not (c.get("data") or {}).get("context")], "rings": int(rings), "respect": bool(respect_segments),
                  "axis": "3d", "vertices": n}
        if container:
            source["container"] = container
        try:
            source["stamp"] = self.scene.drawings_stamp(list(only) if only is not None else source["ids"])
        except Exception:  # noqa: BLE001 - the mesh is made anyway, its state is "unknown"
            log(traceback.format_exc())
        made = self.scene.create_mesh(res.vertices, faces, planes=planes, source=source, name=name,
                                      verts3d=verts3)
        if container:
            try:
                made = self.scene.put_in_container(made, container)
            except Exception:  # noqa: BLE001 - the mesh stays at the root
                log(traceback.format_exc())
        sc = info.get("scan") or {}
        miss = (", %d not found on the scan" % sc["missed"]) if sc.get("missed") else ""
        self.session._warn("%d quads created on the scan (filled on the shape's own plane, min angle %d deg%s): "
                           "Ctrl+Z to undo" % (info.get("quads", len(faces)), round(info.get("min_angle", 0.0)),
                                               miss))
        return made

    def _fill_bevels(self, bevels, only, name, container):
        """Fill of Bevel Paths (Romain, 6 déc 13 h 23) : the quads of each
        rounding, like a bevel modifier: Rounding segments for 90 degrees
        across (BAKE page), quads about square along (or the Size of QUAD
        MESH), a column on every corner mark. Laid on the scan, at the offset."""
        lifter = self.scene.lifter
        scan = lifter.scan
        if scan is None:
            self.session._warn("A Bevel Path is filled on its scan: pick the source mesh first (Support)")
            return None
        _support, size = getattr(self, "_fill_opts", (self.fill_support, self.fill_size))
        rounding = self.join_rounding or 4
        verts, faces, notes = [], [], []
        for c in bevels:
            found = self.scene.find(c["id"])
            data = found[2] if found is not None else {}
            try:
                bp = bevel_path.BevelPath.from_dict(data.get("bevel_path") or {})
            except (KeyError, TypeError, ValueError):
                bp = None
            if bp is None or len(bp.stations) < 2:
                self.session._warn("Unreadable Bevel Path: click the rounding again")
                return None
            off = float((data.get("surface") or {}).get("offset", lifter.offset) or 0.0)
            v, f, info = bevel_path.strip(scan, bp, rounding=rounding, size=size or 0.0, offset=off)
            k = len(verts)
            verts += v
            faces += [tuple(i + k for i in q) for q in f]
            notes.append(info)
        if not faces:
            self.session._warn("Nothing to fill on these Bevel Paths")
            return None
        n = len(verts)
        planes = {"vertices": n, "groups": [{"start": 0, "end": n, "exact": False}]}
        source = {"ids": [c["id"] for c in bevels], "rings": 0, "respect": True, "axis": "3d", "vertices": n,
                  "size": size, "rounding": rounding, "bevel": True}
        if container:
            source["container"] = container
        try:
            source["stamp"] = self.scene.drawings_stamp(list(only) if only is not None else source["ids"])
        except Exception:  # noqa: BLE001 - the mesh is made anyway, its state is "unknown"
            log(traceback.format_exc())
        made = self.scene.create_mesh([(q[0], q[2]) for q in verts], faces, planes=planes, source=source,
                                      name=name, verts3d=verts)
        if container:
            try:
                made = self.scene.put_in_container(made, container)
            except Exception:  # noqa: BLE001 - the mesh stays at the root
                log(traceback.format_exc())
        rep = assembly.mesh_report(verts, faces)
        cut = sum(i.get("scan_cut", 0) for i in notes)
        self.session._warn("%d quads on the rounding%s (%s, %d segments across, min angle %d deg)%s: "
                           "Ctrl+Z to undo" % (
                               len(faces), "s" * (len(notes) > 1),
                               ", ".join("%d columns%s" % (i["columns"], ", closed loop" if i["closed"] else "")
                                         for i in notes),
                               notes[0]["segments"], round(rep["min_angle"]),
                               (", %d columns follow the cut of the scan" % cut) if cut else ""))
        return made

    def _fill_tubes(self, tubes, only, name, container):
        """Fill of Tube Paths (v0.32.0): the quads of each tube between its start and
        end cuts, the wall of the scan's cuts (round or oval). Around: 4 x the
        Rounding of the BAKE page (segments for 90 degrees); along: about square
        quads, or the Size of QUAD MESH. Open at both ends (welded to a part later)."""
        lifter = self.scene.lifter
        _support, size = getattr(self, "_fill_opts", (self.fill_support, self.fill_size))
        rounding = self.join_rounding or 2
        around = max(6, 4 * int(rounding))
        verts, faces, notes = [], [], []
        for c in tubes:
            found = self.scene.find(c["id"])
            data = found[2] if found is not None else {}
            try:
                tp = tube_path.TubePath.from_dict(data.get("tube_path") or {})
            except (KeyError, TypeError, ValueError):
                tp = None
            if tp is None or len(tp.cuts) < 2:
                self.session._warn("Unreadable Tube Path: click the tube again")
                return None
            off = float((data.get("surface") or {}).get("offset", lifter.offset) or 0.0)
            v, f, info = tube_path.tube_mesh(tp, around=around, size=size or 0.0, offset=off)
            k = len(verts)
            verts += v
            faces += [tuple(i + k for i in q) for q in f]
            notes.append(info)
        if not faces:
            self.session._warn("Nothing to fill on these Tube Paths")
            return None
        n = len(verts)
        planes = {"vertices": n, "groups": [{"start": 0, "end": n, "exact": False}]}
        source = {"ids": [c["id"] for c in tubes], "rings": 0, "respect": True, "axis": "3d", "vertices": n,
                  "size": size, "rounding": rounding, "tube": True}
        if container:
            source["container"] = container
        try:
            source["stamp"] = self.scene.drawings_stamp(list(only) if only is not None else source["ids"])
        except Exception:  # noqa: BLE001 - the mesh is made anyway, its state is "unknown"
            log(traceback.format_exc())
        made = self.scene.create_mesh([(q[0], q[2]) for q in verts], faces, planes=planes, source=source,
                                      name=name, verts3d=verts)
        if container:
            try:
                made = self.scene.put_in_container(made, container)
            except Exception:  # noqa: BLE001 - the mesh stays at the root
                log(traceback.format_exc())
        rep = assembly.mesh_report(verts, faces)
        # v0.35.1: the count around of each tube (its own segmentation, Ctrl + drag)
        self.session._warn("%d quads on the tube%s (%s, min angle %d deg): Ctrl+Z to undo" % (
            len(faces), "s" * (len(notes) > 1),
            ", ".join("%d rings x %d around%s" % (i["rings"], i.get("around", around),
                                                  ", closed loop" if i.get("closed") else "") for i in notes),
            round(rep["min_angle"])))
        return made

    AIR_AXES = (("+Y", "Top", "Y"), ("+Z", "Front", "Z"), ("+X", "Side", "X"))

    def air_label(self):
        """'Front plane Z = 2' for the current plane in the air, or None."""
        lf = self.scene.lifter
        if not lf.air:
            return None
        for key, word, letter in self.AIR_AXES:
            if key == lf.frame.name:
                return "%s plane %s = %g" % (word, letter, round(lf.plane.d, 6))
        return "Plane"

    def _air_extent(self):
        """Size of the drawings (for the plane shown in the view)."""
        pts = [p for c in self.scene.components() for p in (c.get("points3") or ())]
        if not pts:
            return 10.0
        return max(max(max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3)), 1.0)

    def set_air_plane(self, axis="+Y", at=0.0):
        """Support Ground, no scan (v0.23.0): lines are drawn on the plane Top
        (Y = at), Front (Z = at) or Side (X = at). Top at 0 is the ground as before."""
        lf = self.scene.lifter
        if lf.scan is not None:
            self.session._warn("Planes in the air are for drawing without a scan: Support > Ground first")
            return False
        if self.session.pending is not None or self.session.editing is not None:
            self.session._warn("Drawing in progress: W or Esc before changing the plane")
            return False
        axis = axis if axis in ("+Y", "+Z", "+X") else "+Y"
        at = float(at)
        if axis == "+Y" and abs(at) < 1e-12:
            lf.set_plane(None)
            lf.set_frame("+Y")
            self._grid, self._quad, self._cells = [], [], []
            self.scene.invalidate()
            self.session._warn("Drawing on the ground Y = 0")
            self._on_change()
            return True
        w = surf_core.Frame(axis).w()
        ext = self._air_extent()
        plane = surf_core.PlaneSurface(tuple(c * at for c in w), w, size=ext * 3.0)
        lf.set_frame(axis)
        lf.set_plane(plane)
        self.scene.invalidate()
        self._show_plane(plane, ext * 0.75)
        self.session._warn("Drawing on the %s: draw in a view that sees it (the %s view is best). "
                           "Fill lines on several planes: a 3D surface between them"
                           % (self.air_label(), {"+Y": "top", "+Z": "front", "+X": "side"}[axis]))
        self._on_change()
        return True

    def air_through_selection(self, axis):
        """Position of a plane (axis) through the middle of the selected
        drawings (all drawings when none is selected), for the At field."""
        k = {"+Y": 1, "+Z": 2, "+X": 0}.get(axis, 1)
        sel = set(self.selection_info().get("drawings") or [])
        comps = [c for c in self.scene.components() if not sel or c["id"] in sel]
        vals = [p[k] for c in comps for p in (c.get("points3") or ())]
        if not vals:
            return None
        return 0.5 * (min(vals) + max(vals))

    def _refill_linked(self, comp_id):
        """Un dessin vient d'être modifié : les remplissages qui l'utilisent sont
        refaits (même nom, mêmes réglages), dans le même pas d'annulation. Si
        le nouveau remplissage est refusé, l'ancien maillage reste.
        Un remplissage redressé ou retouché à la main est refait aussi : c'est
        le dessin qui commande. Un assemblage raccordé n'est plus lié."""
        try:
            linked = self.scene.linked_meshes(comp_id)
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            return []
        if not self.auto_update:
            # v0.21.0: Auto update off, the meshes wait for QUAD MESH > Update.
            self._last_refill = ([], [])
            self._last_stale = [node.split("|")[-1] for node, _src in linked]
            return []
        done, failed = [], []
        for node, src in linked:
            short = node.split("|")[-1]
            self.session.message = ""
            made, old = None, None
            try:
                cont = src.get("container")
                if cont and self.scene._node_of(cont) is not None:
                    ids = self.scene.container_members(cont)
                else:
                    cont = None
                    ids = [i for i in src.get("ids", []) if self.scene.find(i) is not None]
                old = cmds.rename(node, short + "_ancien")   # l'ancien reste si le nouveau échoue
                made = self.fill_quads(rings=src.get("rings", 0), respect_segments=src.get("respect", True),
                                       only=ids, name=short, container=cont,
                                       support=src.get("support", 0.0), size=src.get("size", 0.0))
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            try:
                if made and old:
                    self.scene.carry_look(old, made)
                    self.scene.delete_nodes([old])
                elif old:
                    cmds.rename(old, short)
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
            if made:
                done.append(short)
            else:
                failed.append((short, self.session.message))
        self._last_refill = (done, failed)
        return done

    def refill_note(self):
        """Phrase à ajouter au message après une modification de dessin."""
        done, failed = getattr(self, "_last_refill", ([], []))
        self._last_refill = ([], [])
        stale, self._last_stale = getattr(self, "_last_stale", []), []
        parts = []
        if stale:
            parts.append("mesh %s out of date (QUAD MESH > Update)" % ", ".join(stale))
        if done:
            parts.append("mesh %s updated" % ", ".join(done))
        for short, why in failed:
            parts.append("mesh %s kept as it was (%s)" % (short, why or "remplissage impossible"))
        return " · ".join(parts)

    # ---------------------------------------------------------- QUAD MESH > Update (v0.21.0)
    def _meshes_of_selection(self, sel):
        """PLASMA fills of the selection: selected meshes, the meshes of the
        selected containers, the meshes made with the selected drawings."""
        out = []
        for node in sel.get("meshes") or []:
            out.append(node)
        for cont in sel.get("containers") or []:
            out += [n for n, _src in self.scene.container_meshes(cont)]
        for cid in sel.get("drawings") or []:
            out += [n for n, _src in self.scene.linked_meshes(cid)]
            cont = self.scene.container_of(cid)
            if cont:
                out += [n for n, _src in self.scene.container_meshes(cont)]
        seen, res = set(), []
        for n in out:
            if n not in seen and cmds.objExists(n):
                seen.add(n)
                res.append(n)
        return res

    def update_meshes(self, nodes=None):
        """Rebuilds fills from their lines, each with its own settings (Rings,
        Keep curve segments), same name, one undo step. nodes None: the
        selection's meshes, or, with none, every out of date mesh of the scene."""
        self.apply_moves()   # lines moved with Maya's Move tool: written first (v0.21.1)
        if nodes is None:
            sel = self.selection_info()
            nodes = self._meshes_of_selection(sel)
            if not nodes:
                states = self.scene.mesh_states()
                nodes = [n for n, st in states.items() if st == "stale"]
                if not nodes:
                    self.session._warn("Every mesh follows its lines: nothing to update"
                                       if states else "No quad mesh yet: Fill first")
                    return []
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: update meshes")
        try:
            done, failed = self._update_nodes(nodes)
        finally:
            cmds.undoInfo(closeChunk=True)
        parts = []
        if done:
            parts.append("%d mesh%s updated (%s)" % (len(done), "es" * (len(done) > 1), ", ".join(done)))
        for short, why in failed:
            parts.append("%s kept as it was: %s" % (short, why))
        self.session._warn(" · ".join(parts) + (": Ctrl+Z to undo" if done else ""))
        self._notify()
        return done

    def _update_nodes(self, nodes):
        """(done, failed): the fills rebuilt from their lines (no undo chunk)."""
        sources = dict(self.scene.fills())
        done, failed = [], []
        for node in nodes:
            src = sources.get(node)
            if src is None:
                failed.append((node.split("|")[-1], "not linked to lines (Thickness or Bake output)"))
                continue
            cont = src.get("container")
            if cont and self.scene._node_of(cont) is None:
                cont = None
            ids = self.scene.fill_ids(src)
            if not ids:
                failed.append((node.split("|")[-1], "its lines are gone"))
                continue
            self.session.message = ""
            got = self._rebuild([(node, src)], ids, src.get("rings", 0), src.get("respect", True), cont)
            if got:
                done += got
            else:
                failed.append((node.split("|")[-1], self.session.message or "fill refused"))
        return done, failed

    # ---------------------------------------------------------- déplacer les traits (v0.21.1)
    def apply_moves(self, after_drag=False):
        """Lines moved with Maya's Move tool (Romain, 6 déc : « Possibilité de
        déplacer les Draw Curve »): the move of each drawing (its translate, its
        container's, the PLASMA group's) is written in its data, the translates
        go back to zero, the line is laid again on its support (ground, scan,
        flat plane), and the linked meshes are rebuilt once (Auto update).

        after_drag: called at the end of a manipulator drag. When the selection
        holds only PLASMA lines / containers and Maya's last undo step is that
        move, the move is undone first and done again here, so that the whole
        thing is ONE Ctrl+Z. Otherwise two steps (Maya's move, then this)."""
        if getattr(self, "_applying_moves", False) or _EXITING[0]:
            return []
        if self.session.editing is not None or self.session.pending is not None:
            return []   # a drawing is being edited: written after its W / Esc
        try:
            moved = self.scene.moved_drawings()
        except Exception:  # noqa: BLE001
            log(traceback.format_exc())
            return []
        if not moved:
            return []
        one_step = False
        if after_drag:
            try:
                sel = self.scene.selection()
                only_lines = not (sel["meshes"] or sel["curves"] or sel["scans"] or sel["other"])
                name = cmds.undoInfo(q=True, undoName=True)
                if only_lines and isinstance(name, str) and name.lstrip().lower().startswith(("move", "xform")):
                    cmds.undo()
                    again = dict(self.scene.moved_drawings())
                    one_step = not any(i in again for i, _t in moved)
                    if not one_step:
                        log("apply_moves: Maya's undo did not bring the lines back; two undo steps")
            except Exception:  # noqa: BLE001 - written as two undo steps then
                log(traceback.format_exc())
        lifter = self.scene.lifter
        ids = [i for i, _t in moved]
        rigid_n = 0
        saved_auto = self.auto_update
        self._applying_moves = True
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: move lines")
        try:
            self.auto_update = False          # each mesh rebuilt once, below
            for cid, t3 in moved:
                found = self.scene.find(cid)
                if found is None:
                    continue
                data = found[2]
                rigid = not move_core.same_support(data, lifter)
                new = move_core.shift_data(data, t3, rigid=rigid)
                if rigid:
                    if not (data.get("surface") or {}).get("air"):
                        rigid_n += 1        # off the current support: said in the message
                    self.scene.write_raw(cid, new)
                else:
                    self.scene.update(cid, new)
            if not one_step:
                self.scene.reset_moves(ids)
            self.auto_update = saved_auto
            self._last_stale = []
            meshes = []
            for node, src in self.scene.fills():
                if set(self.scene.fill_ids(src)) & set(ids):
                    meshes.append(node)
            done, failed = (self._update_nodes(meshes) if (saved_auto and meshes) else ([], []))
        finally:
            self.auto_update = saved_auto
            self._applying_moves = False
            cmds.undoInfo(closeChunk=True)
        n = len(ids)
        parts = ["%d line%s moved" % (n, "s" * (n > 1))]
        if rigid_n:
            parts.append("%d moved as %s (not on the current support: pick its scan to lay it again)"
                         % (rigid_n, "they are" if rigid_n > 1 else "it is"))
        if done:
            parts.append("mesh %s updated" % ", ".join(done))
        for short, why in failed:
            parts.append("mesh %s kept as it was (%s)" % (short, why))
        if meshes and not saved_auto:
            parts.append("%d mesh%s out of date (QUAD MESH > Update)" % (len(meshes), "es" * (len(meshes) > 1)))
        self.session._warn(" · ".join(parts) + ". Ctrl+Z to undo")
        self._notify()
        return ids

    def mesh_states(self):
        """{mesh: "ok" | "stale" | "unknown" | "orphan"}; {} if the scene cannot be read."""
        try:
            return self.scene.mesh_states()
        except Exception:  # noqa: BLE001 - the palette stays usable
            log(traceback.format_exc())
            return {}

    def meshes_of_selection(self, sel=None):
        return self._meshes_of_selection(self.selection_info() if sel is None else sel)

    def set_auto_update(self, on):
        self.auto_update = bool(on)

    # ---------------------------------------------------------- BAKE (v0.21.0)
    def bake_selected(self, hide_sources=True):
        """Bake: the selected quad meshes (or, with nothing selected, every
        PLASMA mesh that is shown) copied into ONE final Maya mesh, welded where
        two fills touch, no longer linked to the lines (no plasmaSource), named
        plasma_bake_NN at the root. The lines and the live meshes stay; the
        baked meshes are hidden (hide_sources). One undo step."""
        self.apply_moves()   # lines moved with Maya's Move tool: written first (v0.21.1)
        sel = self.selection_info()
        nodes = self._meshes_of_selection(sel)
        if not nodes and not (sel.get("drawings") or sel.get("containers") or sel.get("meshes")):
            nodes = [n for n, _src in self.scene.fills()]
            nodes += [n for n in (cmds.ls("plasma_assemblage_*", type="transform", long=True) or [])
                      if n not in nodes]
            nodes = [n for n in nodes if _shown(n)]
        if not nodes:
            self.session._warn("Nothing to bake: make a quad mesh first (QUAD MESH > Fill), then select it")
            return None
        count = 1
        name = "plasma_bake_%02d" % count
        while cmds.objExists(name):
            count += 1
            name = "plasma_bake_%02d" % count
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: bake")
        try:
            copies = []
            for node in nodes:
                dup = cmds.duplicate(node, name=name + "_part", returnRootsOnly=True)[0]
                if cmds.listRelatives(dup, parent=True):
                    dup = cmds.parent(dup, world=True)[0]
                copies.append(dup)
            if len(copies) > 1:
                made = cmds.polyUnite(copies, name=name, mergeUVSets=1)[0]
                cmds.delete(made, constructionHistory=True)
                self.scene.delete_nodes(copies)
            else:
                made = cmds.rename(copies[0], name)
            tol = _weld_tolerance(made)
            cmds.polyMergeVertex(made, distance=tol)
            cmds.delete(made, constructionHistory=True)
            _plain_mesh(made)
            if hide_sources:
                for node in nodes:
                    try:
                        cmds.setAttr(node + ".visibility", False)
                    except Exception:  # noqa: BLE001 - locked or connected: stays shown
                        pass
            cmds.select(made, replace=True)
        finally:
            cmds.undoInfo(closeChunk=True)
        faces = 0
        try:
            faces = cmds.polyEvaluate(made, face=True)
        except Exception:  # noqa: BLE001
            pass
        self.session._warn("%s baked: %d mesh%s, %s quads, no longer linked to the lines%s. Ctrl+Z to undo"
                           % (made.split("|")[-1], len(nodes), "es" * (len(nodes) > 1), faces,
                              " (the live meshes are hidden)" if hide_sources else ""))
        self._notify()
        return made

    # ---------------------------------------------------------- raccord (épaisseur)
    def set_join_rounding(self, value):
        """Thickness on a scan (v0.25.0): segments of a 90 degree rounding of the
        join; 0 = rows at equal distance, as before."""
        self.join_rounding = max(0, int(value))

    def connect_selected(self, segments=0, rounding=None):
        """Raccorde les remplissages sélectionnés (ex. dessus et dessous d'un
        engrenage) par des bandes de quads entre leurs bords qui se font face :
        flanc des dents, alésage... Un seul maillage en sort ; les remplissages
        d'origine sont remplacés (Ctrl+Z annule le tout)."""
        lifter = self.scene.lifter
        nodes = []
        for node in cmds.ls(selection=True, long=True, transforms=True) or []:
            if cmds.listRelatives(node, shapes=True, type="mesh", fullPath=True, noIntermediate=True):
                nodes.append(node)
        if lifter.scan is not None:
            src = cmds.ls(lifter.name, long=True) or []
            if any(n in src for n in nodes):
                self.session._warn("The scan is selected: select only the fills "
                                   "(plasma_quads_...) to connect")
                return None
        if not nodes:
            self.session._warn("Select the fills to connect (e.g. top and bottom), "
                               "then \"Thickness\"")
            return None
        if not cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            cmds.loadPlugin(PLUGIN_PATH, quiet=True)
        verts, faces, groups = [], [], []
        try:
            for node in nodes:
                v, f = self.scene.read_mesh(node)
                k = len(verts)
                groups += [([i + k for i in idx], exact) for idx, exact in self.scene.read_planes(node, len(v))]
                verts += v
                faces += [tuple(i + k for i in face) for face in f]
        except ValueError as exc:
            self.session._warn(str(exc))
            return None
        verts, faces, remap = assembly.weld(verts, faces, with_map=True)
        groups = [(sorted(set(remap[i] for i in idx)), exact) for idx, exact in groups]
        try:
            # the bands lie on the scan; v0.25.0: their rows follow its section
            # (start and end of every rounding, sharp edges)
            verts, faces, info = assembly.connect_loops(
                verts, faces, segments=segments,
                surface=lifter.scan, offset=lifter.offset,
                rounding=self.join_rounding if rounding is None else int(rounding))
        except fill.FillError as exc:
            self.session._warn(str(exc))
            return None
        rep = assembly.mesh_report(verts, faces)
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: thickness")
        try:
            planes = {"vertices": len(verts),
                      "groups": [{"verts": idx, "exact": exact} for idx, exact in groups]} if groups else None
            name = self.scene.create_mesh3d(verts, faces, planes=planes)
            cmds.delete(nodes)
        finally:
            cmds.undoInfo(closeChunk=True)
        bands = info["bands"]
        state = ("closed, watertight mesh" if rep["watertight"]
                 else "%d border edges still open" % rep["border_edges"])
        extra = ""
        if info["missing"]:
            extra += ", %d joining vertices off the scan" % info["missing"]
        if rep["inconsistent_edges"]:
            extra += ", %d edges with opposite orientation" % rep["inconsistent_edges"]
        shaped = [b["shape"] for b in bands if b.get("shape")]
        if shaped:
            rounds = sum(1 for sh in shaped for f in sh["features"] if f[3] == "round")
            sharp = sum(1 for sh in shaped for f in sh["features"] if f[3] == "edge")
            extra += ", rows on the scan's shape (%d rounding%s, %d sharp edge%s)" % (
                rounds, "s" * (rounds != 1), sharp, "s" * (sharp != 1))
            # v0.25.1: columns whose cut ran over something else (a handle's foot, a spout)
            bridged = sum(len(sh.get("bridged") or ()) for sh in shaped)
            if bridged:
                extra += ", %d column%s laid between their neighbours (the cut ran over something else)" % (
                    bridged, "s" * (bridged != 1))
        self.session._warn("%d join%s (%s): %d quads in all, %s%s. Ctrl+Z to undo"
                           % (len(bands), "s" * (len(bands) > 1),
                              ", ".join("%d x %d" % (b["points"], b["segments"]) for b in bands),
                              rep["quads"], state, extra))
        log("raccord : %s · %s" % (info, rep))
        return name

    # ---------------------------------------------------------- mesh source
    def set_source(self, node=None):
        """Mesh source (scan) : la sélection courante si node est None.

        Seuls des lancers de rayon sont faits sur ce mesh (grille d'accélération
        de Maya) : il n'est ni modifié, ni parcouru sommet par sommet."""
        node = node or msurf.mesh_from_selection()
        if not node:
            self.session._warn("Select the input mesh in the view or the Outliner first, then Pick")
            return None
        try:
            surf = msurf.MayaMeshSurface(node)
        except Exception as exc:  # noqa: BLE001 - message clair plutôt qu'une trace
            self.session._warn("Source mesh refused: %s" % exc)
            return None
        self.scene.lifter.set_plane(None)
        self._grid, self._quad, self._cells = [], [], []
        self._last_plane = None
        self.scene.lifter.set_surface(surf, node)
        self.scene.invalidate()
        # v0.27.0 (Romain): the scan is remembered with the scene, and let go of in
        # the selection (a click in the view draws, it does not pick it again).
        try:
            cmds.fileInfo(SCAN_INFO, node.split("|")[-1])
        except Exception:  # noqa: BLE001
            pass
        try:
            if node in (cmds.ls(selection=True, long=True) or []) or \
                    node.split("|")[-1] in (cmds.ls(selection=True) or []):
                cmds.select(clear=True)
        except Exception:  # noqa: BLE001
            pass
        self.session._warn("Source mesh: %s. Drawings lie on it, offset by %g"
                           % (node.split("|")[-1], self.scene.lifter.offset))
        try:
            _deferred("_warm_up_source()", lowest=True)
        except Exception:  # noqa: BLE001
            pass
        return node

    def clear_source(self):
        self._grid, self._quad, self._cells = [], [], []
        self._last_plane = None
        self.picking_plane = False
        self.scene.lifter.set_surface(None)
        self.scene.invalidate()
        self.session._warn("No source mesh: drawing on the ground Y = 0")

    def set_projection(self, name):
        """Axe de projection sur le mesh source (dessus, côté, face...)."""
        if self.session.pending is not None:
            self.session._warn("Drawing in progress: W or Esc before changing the projection axis")
            return False
        if self.scene.lifter.plane is not None:
            self.scene.lifter.set_plane(None)  # plan posé pour l'ancien axe
            self._grid, self._quad, self._cells = [], [], []
        self.scene.lifter.set_frame(name)
        self.session.cursor_world = None     # its (u, v) belonged to the old axis
        self.scene.invalidate()
        self.session._warn("Projection: %s. Draw in a view looking along this axis"
                           % self.scene.lifter.frame.label)
        return True

    def set_offset(self, value):
        self.scene.lifter.set_offset(value)
        self._on_change()

    def _check_source(self):
        surf = self.scene.lifter.scan
        exists = getattr(surf, "exists", None)
        if exists is not None and not exists():
            self._grid, self._quad, self._cells = [], [], []
            self._last_plane = None
            self.scene.lifter.set_surface(None)
            self.session.message = "The source mesh was deleted: back to the ground Y = 0"
            return
        moved = getattr(surf, "moved", None)
        if moved is not None and moved():
            # The scan's transform moved: lines are lifted again where it is now.
            self.scene.lifter.forget()
            self.scene.invalidate()

    # ---------------------------------------------------------- palette
    # ---------------------------------------------------------- dessins : éditer, chemin, courbes
    def selection_info(self):
        try:
            return self.scene.selection()
        except Exception:  # noqa: BLE001 - la palette reste utilisable
            log(traceback.format_exc())
            return {"drawings": [], "open": 0, "closed": 0, "guides": 0, "meshes": [], "curves": [], "scans": [],
                    "other": 0, "containers": []}

    def edit_selected(self):
        """Reprend le dessin PLASMA sélectionné : ses points, sa courbe, ses
        segments redeviennent éditables. W enregistre, Échap le laisse tel quel."""
        self.apply_moves()   # lines moved with Maya's Move tool: written first (v0.21.1)
        sel = self.selection_info()
        if len(sel["drawings"]) != 1:
            self.session._warn("Select a single PLASMA drawing (red or purple) to edit")
            return False
        if not self._begin_edit(sel["drawings"][0]):
            return False
        cmds.select(clear=True)
        return True

    def _begin_edit(self, comp_id):
        """Met le dessin comp_id en édition, sur le même support qu'à sa création.
        Sert au bouton « Éditer » et à l'outil Bevel point (édition d'un geste)."""
        found = self.scene.find(comp_id)
        if found is None:
            self.session._warn("This drawing no longer exists")
            return False
        data = found[2]
        surf = data.get("surface") or {}
        lifter = self.scene.lifter
        if lifter.scan is None:
            # v0.23.0: without a scan, the drawing's own plane comes back (Top /
            # Front / Side in the air, or the ground).
            if surf.get("air") and surf.get("plane"):
                plane = surf_core.PlaneSurface.from_dict(surf["plane"])
                if not (lifter.air and plane.same(lifter.plane) and lifter.frame.name == surf.get("axis")):
                    lifter.set_frame(surf.get("axis", "+Y"))
                    lifter.set_plane(plane)
                    self._show_plane(plane, self._air_extent() * 0.75)
                    self.scene.invalidate()
            elif not surf and lifter.air:
                lifter.set_plane(None)
                lifter.set_frame("+Y")
                self._grid, self._quad, self._cells = [], [], []
                self.scene.invalidate()
        if surf and not lifter.active:
            self.session._warn("This drawing lies on \"%s\": pick that scan as source mesh again to "
                               "edit it" % (surf.get("mesh") or "a scan").split("|")[-1])
            return False
        if not surf and lifter.active:
            self.session._warn("This drawing is on the ground Y = 0: remove the source mesh to edit it")
            return False
        if surf and surf.get("axis", "+Y") != lifter.frame.name:
            if self.auto_side and lifter.plane is None:
                # v0.29.0: Side on Auto: the drawing's own side comes back.
                lifter.set_frame(surf.get("axis", "+Y"))
                self.scene.invalidate()
            else:
                self.session._warn("This drawing was made in the %s projection: choose that projection to "
                                   "edit it" % surf.get("axis"))
                return False
        if not self.active and not self.activate():
            return False
        if lifter.active:
            # Même support qu'à la création : plan de dessin d'origine, ou le scan.
            plane = surf_core.PlaneSurface.from_dict(surf["plane"]) if surf.get("plane") else None
            same = (plane is None and lifter.plane is None) or (plane is not None and plane.same(lifter.plane))
            if not same:
                lifter.set_plane(plane)
                self._show_plane(plane)
                self.scene.invalidate()
            lifter.remember_data(data)      # v0.38.0: its points keep their place on the scan
        return bool(self.session.edit(comp_id, data))

    def make_path_selected(self, close=False):
        """« Créer un chemin » : les courbes sélectionnées (dessins PLASMA ouverts
        ou courbes Maya) sont jointes bout à bout. Fermé, le chemin sert de
        contour au remplissage. Les dessins PLASMA joints sont remplacés par le
        chemin ; les courbes Maya restent intactes. Ctrl+Z annule."""
        self.apply_moves()   # lines moved with Maya's Move tool: written first (v0.21.1)
        if self.session.pending is not None:
            self.session._warn("Drawing in progress: W or Esc before making a path")
            return None
        sel = self.selection_info()
        pieces, roles = [], {}
        comps = {c["id"]: c for c in self.scene.components()}
        for cid in sel["drawings"]:
            c = comps.get(cid)
            if c is None:
                continue
            pieces.append({"id": cid, "points": c["points"], "closed": c["closed"]})
            roles[cid] = (c.get("data") or {}).get("role") == "guide"
        for node in sel["curves"]:
            try:
                pts, closed = self.scene.read_maya_curve(node)
            except Exception:  # noqa: BLE001
                log(traceback.format_exc())
                continue
            pieces.append({"id": "maya:" + node, "points": pts, "closed": closed})
        if not pieces:
            self.session._warn("Select curves (PLASMA drawings or Maya curves) to join, "
                               "then \"Path\"")
            return None
        paths, info = chemin.join(pieces, close=close)
        if not paths:
            self.session._warn(chemin.describe(paths, info))
            return None
        made = []
        used = [i for p in paths for i in p["ids"] if not str(i).startswith("maya:")]
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: make path")
        try:
            for pth in paths:
                guide = bool(pth["ids"]) and all(roles.get(i, False) for i in pth["ids"])
                data = {"type": "path", "points": [list(q) for q in pth["points"]],
                        "closed": pth["closed"], "refs": {}, "segments": len(pth["points"]),
                        "sources": len(pth["ids"])}
                if guide:
                    data["role"] = "guide"
                made.append(self.scene.create(data))
            self.scene.delete(used)
        finally:
            cmds.undoInfo(closeChunk=True)
        self.scene.invalidate()
        self.session._warn(chemin.describe(paths, info) + " · Ctrl+Z to undo")
        return made

    def select_tool(self, kind):
        if not self.active:
            return self.activate(kind)
        return self.session.set_tool(kind)
