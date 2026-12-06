"""Test de fumée de la couche Maya SANS Maya : faux modules maya + vrai PySide6 hors écran.
Lancer : QT_QPA_PLATFORM=offscreen python tests/smoke_couche_maya_hors_maya.py .  (depuis plasma_dessin_maya)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from faux_maya import (QtCore, QtGui, QtWidgets, H, View, ctx_state, created, cmds,  # noqa: E402
                       plugin_state, view_widget, child, mock, ls)
import plasma_dessin
pal = plasma_dessin.show()
from plasma_dessin.maya_tool import controller as ctl
c = ctl.get()
c._cursor_over_view = lambda: True
assert not c.active
pal.tool_buttons["trace"].click()
assert c.active, "tool should activate from palette"
assert ctl.current_overlay() is not None
assert set(ctx_state["cb"]) == {"pressCommand", "dragCommand", "releaseCommand"}, ctx_state["cb"]
# bouton droit : ignoré (menus de Maya). Bouton du milieu sans Maj : rien.
ctx_state["button"] = 3; ctx_state["anchorPoint"] = [20, H - 20, 0]
ctx_state["cb"]["pressCommand"](); assert not c.left_down and not c.middle_down
ctx_state["button"] = 2
ctx_state["cb"]["pressCommand"](); assert not c.left_down and c.middle_down and c.session.gesture is None
ctx_state["cb"]["releaseCommand"](); assert not c.middle_down
ctx_state["button"] = 1
# Rayon et reprojection (doc API 2.0) : un point visible doit se reprojeter sous le curseur,
# sinon l'accroche aux points existants (rayon de 12 px à l'écran) ne trouve jamais rien.
ptr = c._make_pointer(View(), view_widget, 200, H - 100)
assert ptr.world is not None and abs(ptr.world[0] - 10) < 1e-6 and abs(ptr.world[1] - 5) < 1e-6, ptr.world
back = ptr.project(ptr.world)
assert back is not None, "point visible considéré comme coupé par worldToView"
assert abs(back[0] - 200) < 1 and abs(back[1] - 100) < 1, back

mods_now = [QtCore.Qt.NoModifier]
QtWidgets.QApplication.queryKeyboardModifiers = staticmethod(lambda: mods_now[0])
def mouse(w, typ, x, y, btn=QtCore.Qt.LeftButton, mods=QtCore.Qt.NoModifier):
    """Simule Maya : clic / glisser / relâche passent par les rappels du contexte,
    le survol par le suivi du curseur. Alt : Maya garde la souris pour la caméra."""
    mods_now[0] = mods
    if mods & QtCore.Qt.AltModifier:
        return
    cb = ctx_state["cb"]
    pt = [x, H - y, 0]
    if typ == QtCore.QEvent.MouseButtonPress:
        ctx_state["anchorPoint"] = ctx_state["dragPoint"] = pt
        ctx_state["button"] = 2 if btn == QtCore.Qt.MiddleButton else 1
        cb["pressCommand"]()
    elif typ == QtCore.QEvent.MouseMove and btn != QtCore.Qt.NoButton:
        ctx_state["dragPoint"] = pt; cb["dragCommand"]()
    elif typ == QtCore.QEvent.MouseMove:
        c._hover((View(), view_widget, QtCore.QPoint(int(x), int(y))))
    else:
        ctx_state["dragPoint"] = pt; cb["releaseCommand"]()
    mods_now[0] = QtCore.Qt.NoModifier
def key(k, mods=QtCore.Qt.NoModifier):
    for t in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
        QtWidgets.QApplication.sendEvent(child, QtGui.QKeyEvent(t, k, mods))

M, P, R = QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease
s = c.session
mouse(child, M, 20, 20, QtCore.Qt.NoButton)
assert s.hover is not None and s.hover.pos == (1.0, 1.0), s.hover
forced0 = View.forced
mouse(child, P, 20, 20); mouse(child, M, 60, 20); mouse(child, M, 100, 60)
# v0.17.1: during a drag the view is redrawn at once (Maya runs no idle work while
# a dragger context drags: a scheduled refresh would only show the line at the release).
assert View.forced - forced0 == 2 and c.drag_redraws >= 2, (View.forced, forced0)
assert len(s.overlay().pending_line) >= 2       # the line exists while the button is down
mouse(child, R, 100, 60)
assert s.pending.points == [(1.0, 1.0), (5.0, 3.0)], s.pending.points
assert pal.validate.isEnabled()
key(QtCore.Qt.Key_W)
assert s.pending is None and created == ["plasma_trace_01"], (s.pending, created)
# Alt+drag goes to Maya (camera), not consumed
consumed_before = s.pending
mouse(child, P, 50, 50, mods=QtCore.Qt.AltModifier)
assert s.pending is None
# v0.20 Classic (SplitIt V2 feel), on the ground here: a click = a point under the
# cursor, Ctrl+Z / Ctrl+Shift+Z / Delete through the key filter, Enter closes, W saves.
pal.tool_buttons["classic"].click()
assert s.tool == "classic" and not pal.classic_row.isHidden() and pal.seg_row.isHidden() and pal.snap_row.isHidden()
for x, y in ((40, 40), (140, 40), (140, 140)):
    mouse(child, M, x, y, QtCore.Qt.NoButton); mouse(child, P, x, y); mouse(child, R, x, y)
assert s.classic.c.points == [(2.0, 0.0, 2.0), (7.0, 0.0, 2.0), (7.0, 0.0, 7.0)], s.classic.c.points
ov = ctl.current_overlay()
assert ov.classic and len(ov.classic["handles"]) == 3 and len(ov.classic["curve"]) > 3
CT = QtCore.Qt.ControlModifier
key(QtCore.Qt.Key_Z, CT); assert len(s.classic.c.points) == 2
key(QtCore.Qt.Key_Z, CT | QtCore.Qt.ShiftModifier); assert len(s.classic.c.points) == 3
key(QtCore.Qt.Key_Delete); assert len(s.classic.c.points) == 2
key(QtCore.Qt.Key_Z, CT); assert len(s.classic.c.points) == 3
key(QtCore.Qt.Key_Y, CT); assert len(s.classic.c.points) == 2
key(QtCore.Qt.Key_Z, CT); assert len(s.classic.c.points) == 3
assert pal.validate.isEnabled() and pal.cancel.isEnabled()
key(QtCore.Qt.Key_Return); assert s.classic.c.closed and not created[-1].startswith("plasma_classic")
key(QtCore.Qt.Key_W)
assert s.classic.empty() and created[-1].startswith("plasma_classic"), created
key(QtCore.Qt.Key_Z, CT)     # nothing left in the contour: the key goes to Maya, not to the tool
assert s.classic.empty()
# v0.20.1: what captures.keys_check reads in Maya (no QtTest there): the
# ShortcutOverride is accepted only while the contour has a step to undo.
def override(k, mods=QtCore.Qt.NoModifier):
    ev = QtGui.QKeyEvent(QtCore.QEvent.ShortcutOverride, k, mods)
    ev.ignore()
    QtWidgets.QApplication.sendEvent(child, ev)
    return ev.isAccepted()
assert not override(QtCore.Qt.Key_Z, CT)
mouse(child, M, 40, 40, QtCore.Qt.NoButton); mouse(child, P, 40, 40); mouse(child, R, 40, 40)
assert override(QtCore.Qt.Key_Z, CT) and override(QtCore.Qt.Key_Delete)
assert not override(QtCore.Qt.Key_Y, CT)
key(QtCore.Qt.Key_Escape)
pal.tool_buttons["trace"].click()
assert s.tool == "trace"
# circle + shift drag
pal.tool_buttons["circle"].click()
assert s.tool == "circle"
mouse(child, P, 200, 200); mouse(child, M, 230, 200); mouse(child, M, 260, 200); mouse(child, R, 260, 200)
assert len(s.pending.points) == 2
SH = QtCore.Qt.ShiftModifier
MB = QtCore.Qt.MiddleButton
# Maj + clic gauche : plus de réglage des segments (c'est Maj + bouton milieu).
seg0 = s.pending.segments
mouse(child, P, 300, 300, mods=SH); mouse(child, M, 348, 300, mods=SH); mouse(child, R, 348, 300, mods=SH)
assert s.pending.segments == seg0, s.pending.segments
key(QtCore.Qt.Key_Escape); assert s.pending is None
mouse(child, P, 200, 200); mouse(child, M, 230, 200); mouse(child, M, 260, 200); mouse(child, R, 260, 200)
mouse(child, P, 300, 300, btn=MB, mods=SH)
mouse(child, M, 348, 300, btn=MB, mods=SH); mouse(child, R, 348, 300, btn=MB, mods=SH)
assert s.pending.segments == 20, s.pending.segments
assert not c.middle_down and not c.left_down
assert pal.segments.value() == 20
# v0.19: another tool validates the drawing in progress (as W)
n_before = len(c.scene.created) if hasattr(c.scene, "created") else None
pal.tool_buttons["trace"].click()
assert s.tool == "trace" and s.pending is None and "Circle validated" in pal.message.text(), pal.message.text()
pal.tool_buttons["circle"].click()
key(QtCore.Qt.Key_Escape)
assert s.pending is None
# freehand: pencil stroke -> vectorized -> edit -> W
import math
pal.tool_buttons["freehand"].click()
assert s.tool == "freehand" and pal.stroke_row.isVisibleTo(pal) and not pal.auto_path.isChecked()
pal.auto_path.setChecked(True)          # v0.28: Auto Path vectorizes, as before
assert s.settings.freehand_auto
pts = [(100 + 200 * math.cos(math.pi * i / 60) * -1 + 200, 300 - 150 * math.sin(math.pi * i / 60)) for i in range(61)]
mouse(child, P, *pts[0])
for q in pts[1:]:
    mouse(child, M, *q)
mouse(child, R, *pts[-1])
assert s.pending is not None and s.pending.ctrl, s.message
assert len(s.pending.ctrl) - 2 <= 4, len(s.pending.ctrl)
ov = ctl.current_overlay()
assert ov.badges and ov.control_lines
mouse(child, P, 300, 50, btn=MB, mods=SH); mouse(child, M, 336, 50, btn=MB, mods=SH); mouse(child, R, 336, 50, btn=MB, mods=SH)
n = s.pending.segments
assert pal.segments.value() == n
key(QtCore.Qt.Key_W)
assert s.pending is None and created[-1].startswith("plasma_freehand"), created
pal.auto_path.setChecked(False)
# v0.28: Draw Curve, three clicks then W
pal.tool_buttons["curve"].click()
assert s.tool == "curve" and pal.stroke_row.isVisibleTo(pal)   # v0.37.0: Auto Path for Draw Curve too
for q in ((100, 300), (200, 200), (300, 300)):
    mouse(child, M, *q); mouse(child, P, *q); mouse(child, R, *q)
assert s.pending is not None and len(s.pending.points) == 3, s.pending
ov = ctl.current_overlay()
assert ov.control_lines and any(r == "tangent" for _p, r in ov.handles)
key(QtCore.Qt.Key_W)
assert s.pending is None and created[-1].startswith("plasma_curve"), created
# v0.29.0: Ctrl+Z while drawing, then a middle drag on a validated line with the tool off.
pal.tool_buttons["trace"].click()
for q in ((120, 120), (220, 120), (220, 200)):
    mouse(child, M, *q); mouse(child, P, *q); mouse(child, R, *q)
assert s.pending is not None and len(s.pending.points) == 3, (s.pending, s.message, s.tool, c.active, c.scene.lifter.active)
CT = QtCore.Qt.ControlModifier
key(QtCore.Qt.Key_Z, CT)
assert s.pending is not None and len(s.pending.points) == 2, s.pending
key(QtCore.Qt.Key_W)
assert s.pending is None and created[-1].startswith("plasma_trace"), created

c.activate()
# rectangle + circle -> fill in quads via the palette button
import json as _json
recorded = []
_orig_create = c.scene.create
def _rec(data):
    recorded.append(data); return _orig_create(data)
c.scene.create = _rec
c.session.scene = c.scene
c.scene.components = lambda: [dict(d, id=str(i)) for i, d in enumerate(recorded)]
# v0.19.3: Path Containers kept in memory (this fake Maya has no node graph).
_conts = {}
def _make_container(ids):
    k = "K%d" % len(_conts)
    for v in _conts.values():
        v[:] = [i for i in v if i not in ids]
    _conts[k] = list(ids)
    return k
c.scene.make_container = _make_container
c.scene.container_of = lambda cid: next((k for k, v in _conts.items() if cid in v), None)
c.scene.container_members = lambda k: list(_conts.get(k, []))
c.scene.container_name = lambda k: "plasma_container_" + k
c.scene.container_meshes = lambda k: []
c.scene.add_to_container = lambda k, ids: _conts[k].extend(i for i in ids if i not in _conts[k])
_sel0 = c.scene.selection
def _select(drawings=(), containers=()):
    """Fake Maya selection for the palette buttons (None: back to the real one)."""
    c.scene.selection = lambda: {"drawings": list(drawings), "open": 0, "closed": 0, "guides": 0, "meshes": [],
                                 "curves": [], "scans": [], "other": 0, "containers": list(containers)}
pal.tool_buttons["rect"].click()
mouse(child, P, 100, 60); mouse(child, M, 200, 160); mouse(child, M, 300, 260); mouse(child, R, 300, 260)
key(QtCore.Qt.Key_W)
pal.tool_buttons["circle"].click()
mouse(child, P, 200, 160); mouse(child, M, 230, 160); mouse(child, M, 250, 160); mouse(child, R, 250, 160)
pal.segments.setValue(20)
key(QtCore.Qt.Key_W)
assert [d["type"] for d in recorded] == ["rect", "circle"], recorded
pal.fill_btn.click()
call = cmds.plasmaQuadFill.call_args
assert call, s.message
payload = _json.loads(call[0][0])
# v0.20.6 : rectangle + cercle = grille de blocs, le cercle dans le bloc du milieu
assert len(payload["faces"]) > 20 and all(len(f) == 4 for f in payload["faces"]), len(payload["faces"])
assert "quads created" in pal.message.text() and "blocks" in pal.message.text(), pal.message.text()
assert _conts == {"K0": ["0", "1"]}, _conts      # v0.19.3: Fill grouped the loose drawings
n_fill = cmds.plasmaQuadFill.call_count
pal.respect.setChecked(False); pal.fill_btn.click()
assert cmds.plasmaQuadFill.call_count == n_fill and "Path Container" in pal.message.text(), pal.message.text()
_select(containers=["K0"]); pal.refresh_selection()
pal.fill_btn.click()
payload2 = _json.loads(cmds.plasmaQuadFill.call_args[0][0])
assert len(payload2["faces"]) > 0 and "quads created" in pal.message.text()
# G -> guide line; segment from the right edge to the circle, then fill follows it
key(QtCore.Qt.Key_G)
assert s.guide and pal.guide.isChecked() and ctl.current_overlay().guide
pal.tool_buttons["trace"].click()
mouse(child, P, 300, 160); mouse(child, R, 300, 160)
mouse(child, M, 250, 160, QtCore.Qt.NoButton); mouse(child, P, 250, 160); mouse(child, R, 250, 160)
key(QtCore.Qt.Key_W)
assert recorded[-1].get("role") == "guide" and created[-1].startswith("plasma_guide_trace"), created
pal.border.click()                 # either/or: Border takes the line back
assert not s.guide and not pal.guide.isChecked()
# the guide joins the container (selected with it), then Fill
_select(drawings=["2"], containers=["K0"]); pal.refresh_selection()
pal.group_btn.click()
assert _conts["K0"] == ["0", "1", "2"] and "added to" in pal.message.text(), (_conts, pal.message.text())
_select(containers=["K0"]); pal.refresh_selection()
pal.respect.setChecked(True); pal.fill_btn.click()
assert "1 guide line" in pal.message.text(), pal.message.text()
c.scene.selection = _sel0; pal.refresh_selection()
# Mesh source (scan): select, offset, draw on it, fill lifted above it
from plasma_dessin.maya_tool import surface as msurf
from plasma_dessin.core.surface import heightfield
scan = heightfield(lambda x, z: 0.5 * x + 1.0, -5, 30, -5, 30, 7, 7)
msurf.mesh_from_selection = lambda: "|scan"
msurf.MayaMeshSurface = lambda node: scan
pal.source_btn.click()
assert c.scene.lifter.active and "scan" in pal.source.text(), pal.source.text()
pal.offset.setValue(0.5)
assert abs(c.scene.lifter.offset - 0.5) < 1e-12
assert ctl.current_overlay().lift is not None and "on scan" in ctl.current_overlay().tool_label
mouse(child, M, 100, 100, QtCore.Qt.NoButton)
assert s.hover is not None and abs(s.hover.pos[0] - 5.0) < 1e-6 and abs(s.hover.pos[1] - 5.0) < 1e-6, s.hover
pal.tool_buttons["trace"].click()
mouse(child, P, 100, 100); mouse(child, R, 100, 100)
mouse(child, M, 200, 100, QtCore.Qt.NoButton); mouse(child, P, 200, 100); mouse(child, R, 200, 100)
key(QtCore.Qt.Key_W)
def last_data():
    """Données écrites sur le dernier nœud de dessin PLASMA (attribut plasmaData)."""
    for call in reversed(cmds.setAttr.call_args_list):
        if call[0] and str(call[0][0]).endswith(".plasmaData"):
            return _json.loads(call[0][1])
    raise AssertionError("aucun plasmaData écrit")
pts3 = last_data()["draw3d"]
import math as _m
nrm = (-0.5 / _m.sqrt(1.25), 1 / _m.sqrt(1.25))
assert len(pts3) > len(recorded[-1]["points"])  # la courbe épouse le scan (redécoupée)
for x, y, z in pts3:
    # v0.38.0: pressed along the line of sight, still 0.5 off the scan (along its normal)
    assert abs((y - (0.5 * x + 1.0)) * nrm[1] - 0.5) < 1e-6, (x, y, z)
a0 = recorded[-1]["points"][0]
assert abs(pts3[0][2] - a0[1]) < 1e-6
_select(containers=["K0"]); pal.refresh_selection()
pal.fill_btn.click()
c.scene.selection = _sel0; pal.refresh_selection()
payload3 = _json.loads(cmds.plasmaQuadFill.call_args[0][0])
assert all(len(v) == 3 for v in payload3["vertices"]) and any(v[1] > 1 for v in payload3["vertices"])
# v0.19.1: a circle on the scan stays a flat circle turned onto the scan's
# plane (26.6 degrees here), not draped; the preview uses the same plane.
pal.tool_buttons["circle"].click()
_fit = s.settings.scan_fit
c.session.set_scan_fit(False)      # drawn by hand, not fitted on a round face
mouse(child, P, 150, 150); mouse(child, M, 180, 150); mouse(child, M, 200, 150); mouse(child, R, 200, 150)
ov = ctl.current_overlay()
assert ov.prim_map is not None
key(QtCore.Qt.Key_W)
d = last_data()
assert d["type"] == "circle" and "primitive" in d["surface"], d.get("surface")
cen = ov.prim_map([tuple(d["center"])])[0]
rr = [_m.sqrt(sum((q[i] - cen[i]) ** 2 for i in range(3))) for q in d["draw3d"]]
assert max(rr) - min(rr) < 1e-9 and abs(rr[0] - d["radius"]) < 1e-9, (min(rr), max(rr), d["radius"])
c.session.set_scan_fit(_fit)
pal.tool_buttons["trace"].click()
# projection axis: combo switches frame; refused while drawing
assert pal.projection.isEnabled()
pal.projection.setCurrentIndex(pal.projection.findData("+Z"))
assert c.scene.lifter.frame.name == "+Z" and "Front" in pal.source.text(), pal.source.text()
pal.tool_buttons["trace"].click()
mouse(child, P, 100, 100); mouse(child, R, 100, 100)
pal.projection.setCurrentIndex(pal.projection.findData("+X"))
assert c.scene.lifter.frame.name == "+Z" and pal.projection.currentData() == "+Z"
key(QtCore.Qt.Key_Escape)
pal.projection.setCurrentIndex(pal.projection.findData("+Y"))
assert c.scene.lifter.frame.name == "+Y"
pal.source_clear.click()
assert not c.scene.lifter.active and "Y = 0" in pal.source.text()
# W outside of active tool not intercepted
c.deactivate()
assert not c.active and ctl.current_overlay() is None
s.on_key = mock.MagicMock()
key(QtCore.Qt.Key_W)
assert not s.on_key.called
del s.on_key
# survol réel : la vue est repérée sous le curseur, pas quand la palette la couvre
c.activate()
pal.window().move(0, 0); QtWidgets.QApplication.processEvents()
assert c._view_under(view_widget.mapToGlobal(QtCore.QPoint(30, 30))) is None
pal.window().move(1200, 0); QtWidgets.QApplication.processEvents()
found = c._view_under(view_widget.mapToGlobal(QtCore.QPoint(30, 30)))
assert found is not None and found[1] is view_widget and found[2] == QtCore.QPoint(30, 30), found
assert c._view_under(view_widget.mapToGlobal(QtCore.QPoint(900, 30))) is None
c.deactivate()
# échec d'activation : l'outil reste inactif, l'erreur est dans la palette
cmds.setToolTo.side_effect = lambda *a: None
cmds.currentCtx.return_value = "selectSuperContext"
pal.tool_buttons["rect"].click()
assert not c.active and "Cannot activate" in pal.message.text(), pal.message.text()
assert not pal.tool_buttons["rect"].isChecked() and pal.power.text() == "Off" and not pal.power.isChecked()
assert "selectSuperContext" in c.last_error, c.last_error
cmds.currentCtx.return_value = "plasmaDessinCtx"
# plug-in d'une ancienne installation : déchargé puis rechargé depuis la bonne copie
plugin_state.update(loaded=True, path="/ancien/plasma_dessin_preview.py")
cmds.unloadPlugin.side_effect = lambda *a, **k: plugin_state.update(loaded=False)
c._load_plugin()
assert plugin_state["path"] == ctl.PLUGIN_PATH, plugin_state
# diagnostic : rapport complet sans exception
cmds.allNodeTypes.return_value = ["transform", "plasmaDessinPreview"]
cmds.exists.return_value = True
cmds.about.return_value = "2027"
rep = plasma_dessin.diagnostic()
assert "PLASMA · diagnostic" in rep and "[OK]     loading" in rep, rep
assert "view 0" in rep and "Diagnostic" in pal.message.text(), pal.message.text()
print(rep.split("-- journal")[0])
# Remplissage en plusieurs parties (dents > moyeu > trou) puis raccord de l'épaisseur
import json
from plasma_dessin.core import geometry as geo, fill as fillmod
sys.path.insert(0, os.path.join(sys.argv[1], "tests"))
from banc_formes import gear_pts
def circ(i, r, n):
    return {"id": i, "type": "circle", "closed": True, "points": geo.circle_points((0, 0), r, 0.0, n),
            "data": {"center": [0, 0], "radius": r, "phase": 0.0, "segments": n}, "axis": "+Y"}
nested = [{"id": "g", "type": "trace", "closed": True, "points": gear_pts(12, 5.2, 6.6), "data": {}, "axis": "+Y"},
          circ("m", 3.4, 60), circ("t", 2.2, 30)]
c.scene.components = lambda: nested
cmds.plasmaQuadFill.reset_mock()
c.fill_quads()
assert "2 welded parts" in pal.message.text(), pal.message.text()
payload = json.loads(cmds.plasmaQuadFill.call_args[0][0])
assert len(payload["faces"]) > 300
res = __import__("plasma_dessin.core.assembly", fromlist=["x"]).fill_regions(nested)
top = ([(x, 1.0, z) for x, z in res.vertices], fillmod.faces_y_up(res))
bot = ([(x, 0.0, z) for x, z in res.vertices], [tuple(reversed(f)) for f in fillmod.faces_y_up(res)])
meshes = {"|plasma_quads_01": top, "|plasma_quads_02": bot}
c.scene.read_mesh = lambda node: meshes[node]
def ls_sel(*a, **k):
    if k.get("selection"): return list(meshes)
    return ls(*a, **k)
cmds.ls.side_effect = ls_sel
cmds.delete.reset_mock(); cmds.plasmaQuadFill.reset_mock()
c.connect_selected()
assert "watertight" in pal.message.text() and "2 joins" in pal.message.text(), pal.message.text()
cmds.delete.assert_called_with(list(meshes))
payload = json.loads(cmds.plasmaQuadFill.call_args[0][0])
assert payload["name"].startswith("plasma_assemblage") and len(payload["vertices"][0]) == 3
print("assemblage :", pal.message.text())
cmds.ls.side_effect = ls
# Plan de dessin : clic sur un « scan » en pente douce, grille, dessin sur le plan, remplissage
from plasma_dessin.core.surface import heightfield
scan = heightfield(lambda x, z: 1.0 + 0.05 * x + 0.003 * math.sin(9 * z), 0, 30, 0, 20, 30, 20)
c.scene.lifter.set_surface(scan, "|scan")
assert c.start_plane_pick() and c.active and c.picking_plane
ctx_state["anchorPoint"] = [200, H - 200, 0]
ctx_state["cb"]["pressCommand"]()
assert not c.picking_plane and c.scene.lifter.plane is not None, pal.message.text()
assert "Flat plane placed" in pal.message.text() and "Flat plane" in pal.plane_label.text()
ov = ctl.current_overlay()
assert len(ov.plane_grid) == 4 and len(ov.plane_quad) == 4 and "flat plane" in ov.tool_label
# v0.18.2: blue plane with its grid (10 cells per side: 9 + 9 inner lines), Plane > Grid / Cells
assert len(ov.plane_cells) == 18, len(ov.plane_cells)
pal.refresh()
assert pal.plane_grid_row.isVisibleTo(pal) and pal.plane_grid.isChecked() and pal.plane_cells.value() == 10
pal.plane_cells.setValue(4)
assert len(ctl.current_overlay().plane_cells) == 6
pal.plane_grid.click()
assert not ctl.current_overlay().plane_cells and len(ctl.current_overlay().plane_grid) == 4
pal.plane_grid.click()
pal.plane_cells.setValue(10)
assert len(ctl.current_overlay().plane_cells) == 18
assert pal.sup_plane.property("tone") == "blue"
assert ov.mode.startswith("FLAT PLANE") and pal.sup_plane.isChecked() and not pal.sup_scan.isChecked()
assert pal.sec_support.summary.text().startswith("Flat plane") and pal.plane_row.isVisibleTo(pal)
# le rectangle du plan net est bien dans le plan (décalé du décalage), côtés égaux
_n, _pl = c.scene.lifter.plane.n, c.scene.lifter.plane
_d = [sum(a * b for a, b in zip(q, _n)) - _pl.d for q in ov.plane_quad]
assert max(abs(v - c.scene.lifter.offset) for v in _d) < 1e-9, _d
n = c.scene.lifter.plane.n
assert abs(math.degrees(math.atan2(-n[0], n[1])) - math.degrees(math.atan(0.05))) < 0.3, n
cmds.plasmaQuadFill.reset_mock()
c.scene.components = lambda: nested
c.fill_quads()
payload = json.loads(cmds.plasmaQuadFill.call_args[0][0])
assert payload["planes"]["groups"][0]["exact"] is True, payload["planes"]
ds = [sum(a * b for a, b in zip(v, n)) for v in payload["vertices"]]
assert max(ds) - min(ds) < 1e-9, (min(ds), max(ds))  # tous exactement sur le plan de dessin
# Échap annule une pose de plan en cours
c.start_plane_pick(); key(QtCore.Qt.Key_Escape)
assert not c.picking_plane and "cancelled" in pal.message.text()
# Support Scan / Flat plane: Scan = free draw (the plane is kept), Flat plane = the same plane is back
kept = c.scene.lifter.plane
pal.sup_scan.click()
assert c.scene.lifter.plane is None and not ctl.current_overlay().plane_grid and not pal.sup_plane.isChecked()
assert ctl.current_overlay().mode.startswith("FREE DRAW") and pal.sup_scan.isChecked()
assert not pal.plane_row.isVisibleTo(pal)
pal.sup_plane.click()
assert c.scene.lifter.plane is kept and pal.sup_plane.isChecked() and len(ctl.current_overlay().plane_quad) == 4
pal.replane.click()
assert c.picking_plane and ctl.current_overlay().mode.startswith("FLAT PLANE: click")
key(QtCore.Qt.Key_Escape)
assert not c.picking_plane and c.scene.lifter.plane is kept
pal.sup_scan.click()
assert c.scene.lifter.plane is None and not ctl.current_overlay().plane_grid
# v0.18: plasma_retopo's parameters (Angle, Tolerance, Phase) come with Fit on a scan
c.session.set_tool("circle")
pal.refresh()
assert not pal.fit_angle_row.isHidden() and not pal.fit_tol_row.isHidden() and not pal.fit_phase_row.isHidden()
assert pal.fit_tol.text() == "Auto" and pal.fit_angle.value() == 18.0
pal.fit_angle.setValue(30.0)
assert c.session.settings.fit_angle == 18.0          # refit 240 ms after the last change
pal.refresh()
assert pal.fit_angle.value() == 30.0                 # not put back while it waits
pal._fit_apply()
assert c.session.settings.fit_angle == 30.0
pal.fit_phase.setValue(45.0)
assert c.session.settings.fit_phase == 45.0
c.session.set_tool("bevel")
pal.refresh()
assert pal.fit_phase_row.isHidden() and not pal.fit_angle_row.isHidden()
c.session.set_scan_fit(False)
pal.refresh()
assert pal.fit_angle_row.isHidden() and pal.fit_tol_row.isHidden()
c.session.set_scan_fit(True)
c.session.set_fit_option("angle", 18.0)
c.session.set_fit_option("phase", 0.0)
c.session.set_tool("segment")
pal.refresh()
assert pal.fit_angle.value() == 18.0 and pal.fit_angle_row.isHidden()
# Redresser la sélection : un remplissage bruité devient plat
import random
rnd = random.Random(2)
noisy = ([(x * 0.5, rnd.uniform(-0.03, 0.03), z * 0.5) for z in range(5) for x in range(5)],
         [(z * 5 + x, z * 5 + x + 1, (z + 1) * 5 + x + 1, (z + 1) * 5 + x) for z in range(4) for x in range(4)])
c.scene.read_mesh = lambda node: noisy
c.scene.read_planes = lambda node, n: [(list(range(n)), False)]
cmds.ls.side_effect = lambda *a, **k: ["|plasma_quads_09"] if k.get("selection") else ls(*a, **k)
cmds.objectType.side_effect = lambda n, **k: "transform" if str(n).startswith("|plasma_quads") else "mesh"
assert not pal.straighten_btn.isEnabled()   # rien de sélectionné : bouton grisé, l'infobulle dit quoi faire
assert "Select" in pal.straighten_btn.toolTip()
pal.refresh_selection()                      # comme le scriptJob « sélection changée »
assert pal.straighten_btn.isEnabled()
was = c.active; c.active = False             # outil coupé : la carte « à faire » propose l'étape 4
assert pal.next_step()[0] == "4", pal.next_step()
pal.refresh_selection()
assert pal.pages.currentIndex() == 2, pal.pages.currentIndex()   # v0.21.0: a mesh selected shows BAKE
c.active = was
assert "1 mesh" in pal.sec_bake.summary.text(), pal.sec_bake.summary.text()
cmds.plasmaSetPoints.reset_mock()
pal.straighten_btn.click()
sent = json.loads(cmds.plasmaSetPoints.call_args[0][0])
assert sent["mesh"] == "|plasma_quads_09" and len(sent["points"]) == 25
P = sent["points"]
d1 = [P[24][i] - P[0][i] for i in range(3)]; d2 = [P[20][i] - P[4][i] for i in range(3)]
nn = (d1[1] * d2[2] - d1[2] * d2[1], d1[2] * d2[0] - d1[0] * d2[2], d1[0] * d2[1] - d1[1] * d2[0])
ds = [sum(a * b for a, b in zip(q, nn)) / math.sqrt(sum(x * x for x in nn)) for q in P]
assert max(ds) - min(ds) < 1e-6, (min(ds), max(ds))  # plaque bruitée devenue plane
assert "Straightened at 5 %" in pal.message.text(), pal.message.text()
print("redressement :", pal.message.text())
cmds.ls.side_effect = ls

# v0.18.6 : Maya qui quitte avec l'outil actif (kMayaExiting) : rien ne reste
# accroché à Qt ni au scan, et l'outil repart si Maya ne quittait pas.
c.activate()
assert c.active and c._hover_timer is not None
import os as _os, tempfile as _tf
_diag = _os.path.join(_tf.mkdtemp(), "sortie_qt.json")
_os.environ["PLASMA_EXIT_DIAG"] = _diag
ctl._on_maya_exit()
assert not c.active and c._hover_timer is None and c._app_filter is None and c._ui_timer is None
assert c.scene.lifter.scan is None and c._jobs == []
# v0.19.4: the palette is deleted while Qt is there; the wrappers left are written down.
from plasma_dessin.maya_tool import palette as _palmod, qt as _qt
assert _palmod._PALETTE[0] is None and not _qt.shiboken.isValid(pal)
_d = _json.load(open(_diag))
assert _d["palette_supprimee"] is True and _d["avant"]["total"] > _d["apres"]["total"], (_d["avant"]["total"], _d["apres"]["total"])
assert not any(e["type"].startswith("plasma") for e in _d["apres"]["created_by_python"]), _d["apres"]["created_by_python"]
del _os.environ["PLASMA_EXIT_DIAG"]
ctl._EXITING[0] = False
c.activate()
assert c.active and c._app_filter is not None
c.deactivate()
print("SMOKE OK; refreshes:", View.refreshed)
