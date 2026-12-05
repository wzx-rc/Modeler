"""Follow-up captures of the v0.19 changes, framed tight on each drawing
(Romain, 5 Dec 2026 19:15: "T'as fait des capture de suivi"; the bench frames
the whole scan and piles every test up, the new things were too small).

To run in a test Maya (nothing is saved), on a scene with the scan:

    import plasma_dessin.maya_tool.captures as k
    k.run(out_dir="C:/temp/plasma_captures")       # quit_after=True by default

The gestures are made in the drawing's own (u, v) coordinates on the scan,
through the session like the mouse (press / move / release): a spot of the
scan that is flat and sloped is looked for, and everything is drawn there.
Each capture is taken from a perspective camera placed around the drawing.
Writes out_dir/captures.json and NN_name.png + .jpg.
"""
import json
import math
import os
import time
import traceback

import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
from maya import cmds

from . import bench

REPORT = {"captures": {}, "erreurs": {}}


def _window_widget(name):
    """The Qt widget of a cmds.window. MQtUtil only exists in the old API
    (maya.OpenMayaUI), not in maya.api: try it, then look the window up by
    its object name among the top-level widgets."""
    from .qt import QtWidgets, wrapInstance
    try:
        import maya.OpenMayaUI as omui1
        ptr = omui1.MQtUtil.findWindow(name)
        if ptr:
            return wrapInstance(int(ptr), QtWidgets.QWidget)
    except Exception:  # noqa: BLE001
        pass
    short = name.split("|")[-1]
    for w in QtWidgets.QApplication.topLevelWidgets():
        if w.objectName() == short:
            return w
    raise RuntimeError("window not found: %s" % name)


def _settle(ms):
    """Let Qt (and Maya's UI) run for a moment so a new window paints its
    content before it is grabbed."""
    from .qt import QtCore
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(int(ms), loop.quit)
    loop.exec()


def _save(out_dir):
    try:
        with open(os.path.join(out_dir, "captures.json"), "w", encoding="utf-8") as f:
            json.dump(REPORT, f, indent=1, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        pass


def _unit(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return tuple(x / n for x in v)


def run(out_dir=None, scan=None, quit_after=True, only=None):
    import plasma_dessin
    from . import controller as ctl
    from . import scene as scene_mod
    from ..core import surface as S
    from ..core.session import (CANCEL, CIRCLE, CLASSIC, FREEHAND, RECT, SEGMENT, UNDO, VALIDATE, Pointer)
    from ..core import classic as classic_core

    out_dir = out_dir or os.path.join(os.environ.get("TEMP", "/tmp"), "plasma_captures")
    os.makedirs(out_dir, exist_ok=True)
    bench._OUT[0] = out_dir
    os.environ["PLASMA_EXIT_DIAG"] = os.path.join(out_dir, "sortie_qt.json")
    REPORT.update(version=plasma_dessin.__version__, maya=cmds.about(version=True),
                  scene=cmds.file(q=True, sceneName=True), date=time.strftime("%Y-%m-%d %H:%M:%S"))

    pal = plasma_dessin.show()
    c = ctl.get()
    s = c.session
    view = omui.M3dView.active3dView()
    cam_path = view.getCamera()
    cam = cam_path.partialPathName()
    if scan is None:
        best = bench._biggest_mesh()
        scan = best[1] if best else None
    if not scan:
        REPORT["erreurs"]["scan"] = "aucun maillage"
        _save(out_dir)
        return REPORT
    cmds.select(scan)
    cmds.viewFit()
    cmds.select(clear=True)
    c.set_source(scan)
    # Projection: the axis that looks most toward the camera (as the bench).
    d = om.MFnCamera(cam_path).viewDirection(om.MSpace.kWorld)
    comp = {"+X": -d.x, "-X": d.x, "+Y": -d.y, "-Y": d.y, "+Z": -d.z, "-Z": d.z}
    c.set_projection(max(comp, key=comp.get))
    c.activate()
    lifter = c.scene.lifter
    fr = lifter.frame
    surf = lifter.scan
    s.set_scan_fit(False)            # drawn by hand
    s.settings.grid_snap = False

    root = c._root_of(view)

    def project(p):
        ratio = view.portWidth() / float(max(1, root.width())) if root is not None else 1.0
        r = view.worldToView(om.MPoint(*lifter.to3d(p)))
        if len(r) > 2 and not r[2]:
            return None
        return (r[0] / ratio, (view.portHeight() - r[1]) / ratio)

    def P(uv):
        return Pointer(project(uv) or (0.0, 0.0), tuple(uv), project)

    def click(uv):
        s.on_move(P(uv))
        s.on_press(P(uv))
        s.on_release(P(uv))

    def drag(a, b, steps=12):
        s.on_move(P(a))
        s.on_press(P(a))
        for i in range(1, steps + 1):
            t = i / float(steps)
            s.on_move(P((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)))
        s.on_release(P(b))

    def stroke(pts):
        s.on_move(P(pts[0]))
        s.on_press(P(pts[0]))
        for q in pts[1:]:
            s.on_move(P(q))
        s.on_release(P(pts[-1]))

    # ------------------------------------------------------------ the spot
    size = max(surf.hi[i] - surf.lo[i] for i in range(3))
    lo, hi = (surf.lo[fr.iu], surf.lo[fr.iv]), (surf.hi[fr.iu], surf.hi[fr.iv])
    R = 0.045 * size

    def spot(tilt_lo, tilt_hi):
        """(centre, tilt, rms) of the flattest spot whose tilt is in range."""
        best = None
        for i in range(1, 12):
            for j in range(1, 12):
                cc = (lo[0] + (hi[0] - lo[0]) * i / 12.0, lo[1] + (hi[1] - lo[1]) * j / 12.0)
                plane, info = S.fit_plane(surf, fr, cc, R, 9)
                if plane is None or info.get("kept", 0) < 40 or info.get("rms") is None:
                    continue
                if not (tilt_lo <= info["tilt"] <= tilt_hi):
                    continue
                score = info["rms"] / R
                if best is None or score < best[0]:
                    best = (score, cc, info["tilt"], info["rms"])
        return best

    found = spot(20.0, 50.0) or spot(8.0, 70.0) or spot(0.0, 90.0)
    if found is None:
        REPORT["erreurs"]["endroit"] = "aucun endroit plat sur le scan"
        _save(out_dir)
        return REPORT
    C = found[1]
    REPORT["endroit"] = {"centre_uv": C, "pente_deg": round(found[2], 1), "rms": found[3], "R": R}

    def at(du, dv):
        return (C[0] + du * R, C[1] + dv * R)

    # ------------------------------------------------------------ camera
    w = fr.w()
    u3 = fr.to3d(1.0, 0.0, 0.0)
    v3 = fr.to3d(0.0, 1.0, 0.0)

    def look(pts3, mix=(1.0, 0.55, 0.45), spread=2.6, name=None):
        """Perspective camera on the points, from w + a bit of u and v (3/4)."""
        xs = [p[0] for p in pts3]
        ys = [p[1] for p in pts3]
        zs = [p[2] for p in pts3]
        ctr = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, (min(zs) + max(zs)) / 2.0)
        ext = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), R)
        dirv = _unit(tuple(w[i] * mix[0] + u3[i] * mix[1] + v3[i] * mix[2] for i in range(3)))
        dist = ext * spread
        eye = tuple(ctr[i] + dirv[i] * dist for i in range(3))
        up = (0.0, 1.0, 0.0) if abs(dirv[1]) < 0.95 else (0.0, 0.0, -1.0)
        cmds.viewPlace(cam, eye=eye, lookAt=ctr, up=up, perspective=True)
        cmds.refresh(force=True)
        if name:
            shot(name)

    def shot(name):
        t0 = time.perf_counter()
        path = bench._shot(name)
        REPORT["captures"][name] = {"fichier": os.path.basename(path) if path else None,
                                    "message": s.message, "aide": s.hint(),
                                    "ms": round((time.perf_counter() - t0) * 1000.0)}
        _save(out_dir)

    def pts3_of_pending():
        p = s.pending
        if p is None:
            return []
        line, _ = p.polyline()
        ov = ctl.current_overlay()
        f = getattr(ov, "prim_map", None)
        return f(line) if f else lifter.lift_all(line)

    def drawn3d(comp_ids):
        out = []
        for cid in comp_ids:
            found_ = c.scene.find(cid)
            if found_:
                out += [tuple(q) for q in found_[2].get("draw3d", [])]
        return out

    def ids():
        return {comp["id"] for comp in c.scene.components()}

    def show(comp_ids, on):
        """Drawings of an earlier step hidden, so each capture shows its own."""
        for cid in comp_ids:
            found_ = c.scene.find(cid)
            if found_:
                try:
                    cmds.setAttr(found_[0] + ".visibility", bool(on))
                except Exception:  # noqa: BLE001
                    pass

    def outliner_shot(name, select, extra=None, size=(360, 460)):
        """An Outliner window (DAG only) with the PLASMA group unfolded, the
        nodes `select` selected, grabbed as an image."""
        win = cmds.window(title="Outliner", widthHeight=size)
        form = cmds.formLayout()
        # A bare outlinerEditor lists nothing (0.19.5b capture: empty frame):
        # it needs the world list as its main connection.
        ed = cmds.outlinerEditor(mainListConnection="worldList", selectionConnection="modelList",
                                 showShapes=False, showDagOnly=True)
        cmds.formLayout(form, e=True, attachForm=[(ed, k, 0) for k in ("top", "left", "bottom", "right")])
        cmds.showWindow(win)
        # showSelected left PLASMA_lines folded (0.19.5c): select the group,
        # unfold its whole subtree, then select what the shot is about.
        group = cmds.ls(scene_mod.group_name(), long=True)
        for flag, nodes_ in (("expandAllSelectedItems", group), ("expandAllItems", None)):
            try:
                if nodes_:
                    cmds.select(nodes_, replace=True)
                cmds.outlinerEditor(ed, e=True, **{flag: True})
                break
            except Exception:  # noqa: BLE001 - flag missing in this Maya
                pass
        cmds.select([n for n in select if cmds.objExists(n)], replace=True)
        cmds.outlinerEditor(ed, e=True, showSelected=True)
        cmds.refresh(force=True)
        _settle(200)
        widget = _window_widget(win)
        try:
            # Last resort if the flags left the group folded: the Qt tree view.
            from .qt import QtWidgets
            for tv in widget.findChildren(QtWidgets.QTreeView):
                tv.expandAll()
        except Exception:  # noqa: BLE001
            pass
        _settle(200)
        try:
            bench._grab(widget, name)
            REPORT["captures"][name] = dict({"fichier": name + ".png"}, **(extra or {}))
        finally:
            cmds.deleteUI(win, window=True)
            cmds.select(clear=True)

    def step(name, fn):
        if only and name not in only:
            return
        try:
            fn()
        except Exception:  # noqa: BLE001
            REPORT["erreurs"][name] = traceback.format_exc()
            try:
                if s.pending is not None:
                    s.on_key(CANCEL)
            except Exception:  # noqa: BLE001
                pass
        _save(out_dir)

    # ------------------------------------------------------------ 1. bent segment
    def bent_segment():
        s.set_tool(SEGMENT)
        a, b = at(-1.6, -0.6), at(1.6, -0.6)
        click(a)
        click(b)
        mid = at(0.0, -0.6)
        drag(mid, at(0.0, 0.5))            # grab the middle of the line and pull
        p = s.pending
        REPORT["segment_courbe"] = {"bent": p.bent, "segments": p.segments,
                                    "points": len(p.polyline()[0])}
        look(pts3_of_pending(), name="01_segment_courbe_tangent")
        s.on_key(CANCEL)
    step("segment_courbe", bent_segment)

    # ------------------------------------------------------------ 2. chained segments
    def chained():
        before = ids()
        s.set_tool(SEGMENT)
        path = [at(-1.6, 0.9), at(-0.5, 1.5), at(0.6, 0.8), at(1.6, 1.4)]
        for q in path:
            click(q)
        s.on_key(VALIDATE)
        new = ids() - before
        REPORT["segments_enchaines"] = {"dessins": len(new), "message": s.message}
        look(drawn3d(new), name="02_segments_enchaines")
        show(new, False)
    step("segments_enchaines", chained)

    # ------------------------------------------------------------ 3. move cross
    def move_cross():
        s.set_tool(RECT)
        click(at(-1.0, -1.6))
        click(at(0.2, -0.9))
        p = s.pending
        start = list(p.points)
        pts = pts3_of_pending()
        look(pts, name="03_croix_deplacement_avant")
        mh = p.move_handle()
        s.on_move(P(mh))                    # hover: the cross grows
        shot("03b_croix_survolee")
        drag(mh, (mh[0] + 0.9 * R, mh[1] + 0.35 * R))
        REPORT["croix"] = {"avant": start, "apres": list(s.pending.points)}
        look(pts + pts3_of_pending(), name="03c_croix_apres_glisse")
        s.on_key(CANCEL)
    step("croix", move_cross)

    # ------------------------------------------------------------ 4. circle + rectangle kept flat
    prim_ids = []

    def primitives():
        before = ids()
        s.set_tool(RECT)
        click(at(-1.1, -0.8))
        click(at(1.1, 0.8))
        s.on_key(VALIDATE)
        s.set_tool(CIRCLE)
        click(at(0.0, 0.0))
        click(at(0.5, 0.0))
        s.on_key(VALIDATE)
        new = sorted(ids() - before)
        prim_ids.extend(new)
        info = []
        for cid in new:
            data = c.scene.find(cid)[2]
            prim = (data.get("surface") or {}).get("primitive")
            info.append({"type": data.get("type"), "plat": bool(prim),
                         "normale": prim and [round(x, 3) for x in prim["normal"]]})
        REPORT["primitives"] = info
        pts = drawn3d(new)
        look(pts, name="04_cercle_rectangle_plats_3_4")
        # Grazing view, along the plane of the rectangle: flat and straight.
        nrm = None
        for cid in new:
            prim = (c.scene.find(cid)[2].get("surface") or {}).get("primitive")
            if prim:
                nrm = _unit(prim["normal"])
                break
        if nrm is not None:
            side = _unit((nrm[1] * u3[2] - nrm[2] * u3[1], nrm[2] * u3[0] - nrm[0] * u3[2],
                          nrm[0] * u3[1] - nrm[1] * u3[0]))
            xs = [p[0] for p in pts]
            ctr = (sum(xs) / len(xs), sum(p[1] for p in pts) / len(pts), sum(p[2] for p in pts) / len(pts))
            ext = max(max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3))
            dirv = _unit(tuple(side[i] + nrm[i] * 0.12 for i in range(3)))
            eye = tuple(ctr[i] + dirv[i] * ext * 2.4 for i in range(3))
            cmds.viewPlace(cam, eye=eye, lookAt=ctr, up=nrm, perspective=True)
            cmds.refresh(force=True)
            shot("04b_cercle_rectangle_vue_rasante")
    step("primitives", primitives)

    # ------------------------------------------------------------ 5. freehand + tangents
    def freehand():
        show(prim_ids, False)
        before = ids()
        s.set_tool(FREEHAND)
        pts = [at(-1.8 + 3.6 * k / 30.0, 2.2 + 0.5 * math.sin(k / 30.0 * math.pi * 2.0)) for k in range(31)]
        stroke(pts)
        p = s.pending
        REPORT["main_levee"] = {"segments": p.segments if p else None,
                                "reglage": s.settings.circle_segments}
        look(pts3_of_pending(), name="05_main_levee_tangentes")
        s.on_key(VALIDATE)
        show(ids() - before, False)
        show(prim_ids, True)
    step("main_levee", freehand)

    # ------------------------------------------------------------ 6. Path Container + Fill
    def container():
        if not prim_ids:
            raise RuntimeError("pas de cercle / rectangle")
        show(prim_ids, True)
        cmds.select([c.scene.find(cid)[0] for cid in prim_ids], replace=True)
        cont = c.group_selected()
        # The drawings moved under the container: their long names changed.
        nodes = [c.scene.find(cid)[0] for cid in prim_ids]
        cmds.select(c.scene._node_of(cont), replace=True)
        mesh = c.fill_selected(0, True)
        REPORT["container"] = {"nom": c.scene.container_name(cont), "maillage": mesh, "message": s.message}
        cmds.select(clear=True)
        look(drawn3d(prim_ids), name="06_container_fill")
        # The Outliner, the container open on its drawings.
        outliner_shot("06b_outliner_container", nodes, {
            "container": c.scene.container_name(cont), "dessins": [n.split("|")[-1] for n in nodes]})
        bench._grab(pal, "06c_palette")
        REPORT["captures"]["06c_palette"] = {"fichier": "06c_palette.png", "message": s.message}
    step("container", container)

    # ------------------------------------------------------------ 7. Classic (v0.20)
    def classic():
        """Clicks through the real mouse path (controller._make_pointer: ray from
        the camera, 3D projection), like a hand in the view."""
        c.scene.invalidate()
        for cid in list(ids()):
            show([cid], False)
        s.set_tool(CLASSIC)
        s.set_classic_mode(classic_core.SMOOTH)
        targets = [at(-1.6, -0.9), at(-0.2, -1.3), at(1.4, -0.6), at(1.2, 0.9), at(-0.6, 1.1)]
        pts3 = [lifter.to3d(q) for q in targets]
        look(pts3, mix=(1.0, 0.35, 0.3), spread=2.2)
        vroot = c._root_of(view)

        def ptr_at(p3, **mods):
            r = view.worldToView(om.MPoint(*p3))
            ptr = c._make_pointer(view, vroot, r[0], r[1])
            ptr.shift = mods.get("shift", False)
            ptr.ctrl = mods.get("ctrl", False)
            return ptr

        timing = {"press_ms": [], "drag_ms": []}

        def press(p3, **mods):
            ptr = ptr_at(p3, **mods)
            t0 = time.perf_counter()
            s.on_move(ptr)
            s.on_press(ptr)
            s.on_release(ptr)
            timing["press_ms"].append(round((time.perf_counter() - t0) * 1000.0, 2))

        for p3 in pts3[:4]:
            press(p3)
        REPORT["classic_points_ecart"] = [
            round(max(abs(a - b) for a, b in zip(q, t)), 6) for q, t in zip(s.classic.c.points, pts3)]
        shot("07_classic_4_points")
        press(pts3[4])
        press(pts3[2], shift=True)                       # sharp corner
        mid = tuple((a + b) / 2.0 for a, b in zip(pts3[0], pts3[1]))
        press(lifter.to3d(lifter.to2d(mid)), ctrl=True)  # insert in the first span
        # drag the last point a bit along the scan
        a = ptr_at(pts3[3])
        s.on_move(a)
        s.on_press(a)
        for k in range(1, 11):
            q = lifter.to3d(at(1.2 + 0.04 * k, 0.9 + 0.03 * k))
            t0 = time.perf_counter()
            s.on_move(ptr_at(q))
            timing["drag_ms"].append(round((time.perf_counter() - t0) * 1000.0, 2))
        s.on_release(ptr_at(q))
        shot("07b_classic_coin_vif_insertion")
        press(s.classic.c.points[0])                     # click the first point: closes
        REPORT["classic"] = {"points": len(s.classic.c.points), "ferme": s.classic.c.closed,
                             "coins_vifs": sorted(s.classic.c.sharp), "message": s.message, "temps": timing}
        shot("07c_classic_boucle_fermee")
        s.on_key(UNDO)
        REPORT["classic"]["apres_ctrl_z_ferme"] = s.classic.c.closed
        press(s.classic.c.points[0])
        s.on_key(VALIDATE)
        REPORT["classic"]["valide"] = s.message
        cmds.refresh(force=True)
        shot("07d_classic_valide")
        # Linear mode, a second open curve, alone and inside the frame (v0.20.1:
        # it was drawn above the frame of 07).
        show(ids(), False)
        s.set_classic_mode(classic_core.LINEAR)
        for du, dv in ((-1.4, -0.6), (-0.5, 0.6), (0.4, -0.7), (1.2, 0.5)):
            press(lifter.to3d(at(du, dv)))
        shot("07e_classic_linear")
        s.on_key(VALIDATE)
        s.set_classic_mode(classic_core.SMOOTH)
        bench._grab(pal, "07f_palette_classic")
        REPORT["captures"]["07f_palette_classic"] = {"fichier": "07f_palette_classic.png"}
        keys_check(press, pts3, vroot)
        s.set_tool(SEGMENT)

    def keys_check(press, pts3, vroot):
        """Key events through PLASMA's application filter: Ctrl+Z and Delete go to
        the Classic contour while it has steps, and to Maya after that.

        No QtTest in Maya's PySide6 (0.20.0 run): the events are sent with
        QApplication.sendEvent like Qt does it, a ShortcutOverride first (accepted
        = the key is the tool's, Maya's hotkey does not run), then the KeyPress.
        The real cursor is not moved: "cursor over a view" is answered yes for
        the time of the check. Maya's own hotkey table is not reached this way:
        "ctrl_z_vers_maya" only says whether the filter let the key go."""
        from .qt import QtCore, QtGui, QtWidgets
        Q = QtCore.QEvent
        app = QtWidgets.QApplication.instance()
        out = {}

        def send(key, mods=QtCore.Qt.NoModifier):
            target = QtWidgets.QApplication.focusWidget() or vroot
            ov = QtGui.QKeyEvent(Q.ShortcutOverride, key, mods)
            ov.ignore()
            app.sendEvent(target, ov)
            took = ov.isAccepted()
            if took:
                app.sendEvent(target, QtGui.QKeyEvent(Q.KeyPress, key, mods))
                app.sendEvent(target, QtGui.QKeyEvent(Q.KeyRelease, key, mods))
            _settle(100)
            return took

        cube = cmds.polyCube(name="plasma_essai_touches")[0]     # one Maya undo step
        cmds.select(cube, replace=True)
        for p3 in pts3[:3]:
            press(p3)
        cmds.select(cube, replace=True)
        try:
            vroot.setFocus()
        except Exception:  # noqa: BLE001
            pass
        c._cursor_over_view = lambda: True
        try:
            out["focus"] = type(QtWidgets.QApplication.focusWidget()).__name__
            out["avant"] = len(s.classic.c.points)
            ctrl = QtCore.Qt.ControlModifier
            took = send(QtCore.Qt.Key_Z, ctrl)
            out["ctrl_z"] = {"pris": took, "points": len(s.classic.c.points), "cube": cmds.objExists(cube)}
            took = send(QtCore.Qt.Key_Z, ctrl | QtCore.Qt.ShiftModifier)
            out["ctrl_shift_z"] = {"pris": took, "points": len(s.classic.c.points), "cube": cmds.objExists(cube)}
            took = send(QtCore.Qt.Key_Delete)
            out["suppr"] = {"pris": took, "points": len(s.classic.c.points), "cube": cmds.objExists(cube)}
            took = send(QtCore.Qt.Key_Y, ctrl)
            out["ctrl_y_apres_suppr"] = {"pris": took, "points": len(s.classic.c.points)}
            s._classic_reset()                                     # no step left in the contour
            _settle(50)
            took = send(QtCore.Qt.Key_Z, ctrl)
            out["ctrl_z_vers_maya"] = {"pris": took, "points": len(s.classic.c.points)}
        finally:
            del c._cursor_over_view          # the class method again
        out["attendu"] = ("avant 3 ; ctrl_z pris, 2 points, cube ; ctrl_shift_z pris, 3 points, cube ; "
                          "suppr pris, 2 points, cube ; ctrl_y apres suppr pas pris (plus rien a refaire) ; "
                          "ctrl_z_vers_maya pas pris (la touche va a Maya)")
        REPORT["classic_touches"] = out
        if cmds.objExists(cube):
            cmds.delete(cube)
    step("classic", classic)

    # ------------------------------------------------------------ 8. Outliner (v0.20.1)
    def outliner_all():
        """Every drawing of the run shown again, the Outliner unfolded on
        PLASMA_lines: drawings, Path Container with its drawings, fill meshes."""
        show(ids(), True)
        nodes = [comp["name"] for comp in c.scene.components()]
        conts = [n for n in (cmds.ls("plasma_container_*", type="transform", long=True) or [])]
        meshes = sorted(set(cmds.ls("plasma_quads_*", type="transform", long=True) or [])
                        | set(cmds.ls("*.plasmaSource", objectsOnly=True, recursive=True, long=True) or []))
        picked = [n for n in nodes if n.split("|")[-1].startswith("plasma_classic")] + conts
        outliner_shot("08_outliner", picked, {
            "dessins": [n.split("|")[-1] for n in nodes],
            "containers": [n.split("|")[-1] for n in conts],
            "maillages": [n.split("|")[-1] for n in meshes],
            "chemins": nodes + conts + meshes}, size=(380, 640))
    step("outliner", outliner_all)

    REPORT["termine"] = True
    _save(out_dir)
    if quit_after:
        bench._quit()
    return REPORT
