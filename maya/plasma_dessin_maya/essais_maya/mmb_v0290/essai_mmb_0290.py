# Essai jetable 0.29.0 : Ctrl+Z pendant la pose, bouton du milieu (outil eteint, rayon du Bevel), traits fins, Draw Curve + Fill.
import dataclasses, json, math, os, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui


def run(out_dir, log):
    import plasma_dessin
    import plasma_dessin.maya_tool.bench as b
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.maya_tool import palette as palmod
    from plasma_dessin.core import session as S
    from PySide6 import QtWidgets, QtCore, QtGui
    b._OUT[0] = out_dir
    out = {"version": plasma_dessin.__version__, "etapes": [], "erreurs": []}
    path = os.path.join(out_dir, "essai.json")

    def save():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)

    def step(d):
        out["etapes"].append(d); save(); log("%s : %s" % (d["etape"], json.dumps(d, default=str, ensure_ascii=False)[:600]))

    def rnd(pts): return [[round(v, 3) for v in p] for p in pts]

    cmds.file(new=True, force=True)
    panel = "modelPanel4"
    pal = palmod.show()
    c = ctl.get(); s = c.session
    if not c.active:
        c.activate()
    lf = c.scene.lifter
    V = {}

    def set_cam(name, t, ro, width, ortho=True):
        cam = cmds.camera(orthographic=ortho, name=name)[0]
        cmds.xform(cam, ws=True, t=t, ro=ro)
        if ortho: cmds.setAttr(cam + ".orthographicWidth", width)
        cmds.modelPanel(panel, e=True, camera=cam)
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False)
        cmds.setFocus(panel); cmds.refresh(force=True)
        V["view"] = omui.M3dView.active3dView(); V["cam"] = cam
        return cam

    def wpx(P):
        r = V["view"].worldToView(om.MPoint(*P)); return float(r[0]), float(r[1])
    def qpx(q): return wpx(lf.to3d(tuple(q)))
    def ptr(x, y, shift=False, ctrl=False):
        return dataclasses.replace(c._make_pointer(V["view"], c._root_of(V["view"]), x, y), shift=shift, ctrl=ctrl)
    def move(a, **k):
        c._moving, c._move_view = True, V["view"]
        try: s.on_move(ptr(a[0], a[1], **k))
        finally: c._moving = False
    def press(a, **k): c.left_down = True; s.on_press(ptr(a[0], a[1], **k))
    def release(a, **k): s.on_release(ptr(a[0], a[1], **k)); c.left_down = False; c._refresh_views(); c._notify()
    def click(a, **k): move(a, **k); press(a, **k); release(a, **k)
    def drag(a, z, n=10, **k):
        move(a, **k); press(a, **k)
        for i in range(1, n + 1): move((a[0] + (z[0] - a[0]) * i / n, a[1] + (z[1] - a[1]) * i / n), **k)
        release(z, **k)
    def names(): return {k["name"] for k in c.scene.components()}
    def shot(tag):
        try:
            cmds.refresh(force=True); b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
    def node_data(node):
        got = {}
        for n in [node] + (cmds.listRelatives(node, allDescendents=True, fullPath=True) or []):
            if cmds.attributeQuery("plasmaData", node=n, exists=True):
                raw = cmds.getAttr(n + ".plasmaData")
                try: got[n] = json.loads(raw)
                except Exception: got[n] = raw
        return got

    def draw_curve(tag, W):
        """W : 6 points 3D (monde). 4 clics, cliquer-glisser sur le 5e, Maj + clic sur le 6e, clic sur le 1er."""
        d = {"etape": tag}
        try:
            if s.pending is not None: s.on_key(S.CANCEL)
            n0 = names()
            d["select_tool"] = repr(c.select_tool(S.CURVE)); d["outil"] = s.tool
            for P in W[:4]: click(wpx(P))
            d["apres_4_clics"] = {"points": len(s.pending.points) if s.pending is not None else 0, "message": s.message}
            a = wpx(W[4]); drag(a, (a[0] + 90, a[1] + 60))
            p = s.pending
            d["apres_cliquer_glisser"] = {"points": len(p.points), "tangents": {str(k): [round(x, 3) for x in v] for k, v in p.tangents.items()}, "message": s.message}
            click(wpx(W[5]), shift=True)
            p = s.pending
            d["apres_maj_clic"] = {"points": len(p.points), "straight": sorted(getattr(p, "straight", []) or []), "message": s.message}
            click(wpx(W[0]))
            p = s.pending
            d["apres_fermeture"] = {"pending": p is not None, "points": len(p.points) if p else None, "closed": p.closed if p else None, "message": s.message,
                                    "poignees": len(p.curve_handles()) if p else None}
            shot(tag + "_1_poignees")
            hs = p.curve_handles()
            ref, pos = hs[0]
            t0 = {str(k): [round(x, 3) for x in v] for k, v in p.tangents.items()}
            a = qpx(pos); drag(a, (a[0] + 70, a[1] - 50))
            p = s.pending
            d["poignee_glissee"] = {"ref": str(ref), "tangents_avant": t0, "tangents_apres": {str(k): [round(x, 3) for x in v] for k, v in p.tangents.items()}, "message": s.message}
            shot(tag + "_2_poignee_glissee")
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_valide"] = s.message
            new = sorted(names() - n0); d["noeuds"] = new
            if new:
                node = new[0]
                k = [k for k in c.scene.components() if k["name"] == node][0]
                d["composant"] = {"type": k["type"], "closed": k["closed"], "n_points_traces": len(k["points"]), "axis": k.get("axis")}
                d["plasmaData_curve"] = {n: {"type": v.get("type"), "curve": v.get("curve"), "n_points": len(v.get("points") or [])} for n, v in node_data(node).items() if isinstance(v, dict)}
                cmds.select(node, replace=True)
                d["edit_selected"] = bool(c.edit_selected()); p = s.pending
                d["edition"] = {"pending": p is not None, "kind": p.kind if p else None, "points": len(p.points) if p else None,
                                "poignees": len(p.curve_handles()) if p else None, "closed": p.closed if p else None, "message": s.message}
                shot(tag + "_3_edition")
                if s.pending is not None: s.on_key(S.CANCEL)
                d["apres_esc"] = {"pending": s.pending is not None, "noeud_existe": cmds.objExists(node)}
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        return d

    def fill_node(tag, node):
        d = {"etape": tag, "noeud": node}
        try:
            m0 = set(cmds.ls(type="mesh", long=True, noIntermediate=True))
            cmds.select(node, replace=True)
            d["retour"] = repr(c.fill_selected(0, True)); d["message"] = s.message
            for m in sorted(set(cmds.ls(type="mesh", long=True, noIntermediate=True)) - m0):
                l2 = om.MSelectionList(); l2.add(m); fn = om.MFnMesh(l2.getDagPath(0)); P = fn.getPoints(om.MSpace.kWorld)
                cn = [fn.polygonVertexCount(i) for i in range(fn.numPolygons)]; mn = 180.0
                for f in range(fn.numPolygons):
                    ids = list(fn.getPolygonVertices(f))
                    for i in range(len(ids)):
                        u = P[ids[i - 1]] - P[ids[i]]; w = P[ids[(i + 1) % len(ids)]] - P[ids[i]]
                        if u.length() > 1e-9 and w.length() > 1e-9: mn = min(mn, math.degrees(u.angle(w)))
                d.setdefault("maillages", {})[m] = {"faces": len(cn), "quads": cn.count(4), "tris": cn.count(3), "angle_min": round(mn, 1)}
            cmds.select(clear=True)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)


    def root(): return c._root_of(V["view"])
    def local(a):
        r = root(); ratio = V["view"].portWidth() / float(max(1, r.width()))
        return QtCore.QPointF(a[0] / ratio, (V["view"].portHeight() - a[1]) / ratio)
    def key_ctrl_z():
        r = root(); got = {}
        for nm, t in (("override", QtCore.QEvent.ShortcutOverride), ("press", QtCore.QEvent.KeyPress), ("release", QtCore.QEvent.KeyRelease)):
            ev = QtGui.QKeyEvent(t, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
            if nm == "override": ev.ignore()
            ret = QtWidgets.QApplication.sendEvent(r, ev)
            got[nm] = [bool(ret), bool(ev.isAccepted())]
        return got
    def mmb(kind, a):
        r = root(); lp = local(a); gp = QtCore.QPointF(r.mapToGlobal(lp.toPoint()))
        M = QtCore.Qt.MiddleButton; N = QtCore.Qt.NoButton
        t, bt, bts = {"press": (QtCore.QEvent.MouseButtonPress, M, M), "move": (QtCore.QEvent.MouseMove, N, M),
                      "release": (QtCore.QEvent.MouseButtonRelease, M, N)}[kind]
        ev = QtGui.QMouseEvent(t, lp, gp, bt, bts, QtCore.Qt.NoModifier)
        ret = QtWidgets.QApplication.sendEvent(r, ev)
        return [bool(ret), bool(ev.isAccepted())]
    def comp(node):
        k = [k for k in c.scene.components() if k["name"] == node]
        return k[0] if k else None

    try:
        set_cam("essai_dessus", (0, 150, 0), (-90, 0, 0), 34)
        cmds.modelEditor(panel, e=True, grid=True)
        s.set_scan_fit(False)
        # a : Polyline 4 points puis Ctrl+Z x2
        d = {"etape": "a_ctrl_z_pose"}
        poly = None
        try:
            n0 = names()
            c.select_tool(S.TRACE); d["outil"] = s.tool
            A = [(-14, 0, -12), (-9, 0, -12), (-9, 0, -8), (-14, 0, -8)]
            for P in A: click(wpx(P))
            d["points_poses"] = len(s.pending.points)
            d["undoName_maya_avant"] = cmds.undoInfo(q=True, undoName=True)
            d["ctrl_z_1"] = {"evenements": key_ctrl_z(), "points": len(s.pending.points) if s.pending is not None else None, "message": s.message}
            d["ctrl_z_2"] = {"evenements": key_ctrl_z(), "points": len(s.pending.points) if s.pending is not None else None, "message": s.message}
            shot("a_apres_2_ctrl_z")
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_valide"] = s.message
            new = sorted(names() - n0); d["noeuds"] = new
            if new:
                poly = new[0]; d["points_valides"] = rnd(comp(poly)["points"])
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # b : outil eteint, page QUAD MESH, clic du milieu
        d = {"etape": "b_milieu_outil_eteint"}
        try:
            pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents()
            d["page"] = pal.pages.currentIndex(); d["actif_avant"] = c.active; d["filtre_passif"] = c._mmb_filter is not None
            cmds.select(clear=True)
            q0 = comp(poly)["points"]; d["points_avant"] = rnd(q0)
            P = (q0[1][0], 0.0, q0[1][1]); a = wpx(P); z = (a[0] + 40, a[1])
            ev = [mmb("press", a)]
            d["apres_appui"] = {"passif": c._passive is not None, "middle_down": c.middle_down, "geste": (s.gesture or {}).get("mode"), "message": s.message, "actif": c.active}
            for i in range(1, 9): ev.append(mmb("move", (a[0] + 5 * i, a[1])))
            ev.append(mmb("release", z)); d["evenements"] = ev
            d["message"] = s.message; d["actif_apres"] = c.active
            d["points_apres"] = rnd(comp(poly)["points"]); d["undoName"] = cmds.undoInfo(q=True, undoName=True)
            cmds.undo()
            d["points_apres_ctrl_z_maya"] = rnd(comp(poly)["points"])
            cmds.redo()
            d["points_apres_redo"] = rnd(comp(poly)["points"])
            QtWidgets.QApplication.processEvents(); shot("b_point_deplace")
            # dans le vide
            e = wpx((12, 0, 12)); pts0 = rnd(comp(poly)["points"])
            v = [mmb("press", e)]
            d["vide"] = {"passif_apres_appui": c._passive is not None, "middle_down": c.middle_down}
            v.append(mmb("move", (e[0] + 20, e[1]))); v.append(mmb("release", (e[0] + 20, e[1])))
            d["vide"].update({"evenements": v, "points_inchanges": rnd(comp(poly)["points"]) == pts0, "actif": c.active, "message": s.message})
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # c : Bevel, 3 points a la main, milieu + glisser
        d = {"etape": "c_rayon_bevel_milieu"}
        try:
            pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
            if not c.active: c.activate()
            s.set_scan_fit(False)
            n0 = names()
            c.select_tool(S.BEVEL); d["outil"] = s.tool
            for P in [(4, 0, -8), (4, 0, -13), (11, 0, -13)]: click(wpx(P))
            p = s.pending; d["points"] = len(p.points); d["rayon_depart"] = round(p.bevel_radius(), 4)
            a = wpx((13, 0, -6))
            def mptr(x): return dataclasses.replace(c._make_pointer(V["view"], c._root_of(V["view"]), x, a[1]), shift=False, ctrl=False, middle=True)
            c.middle_down = True; s.on_press(mptr(a[0]))
            d["apres_appui"] = {"geste": (s.gesture or {}).get("mode"), "message": s.message}
            radii = []
            for dx in (30, 60, 90, 120):
                c._moving, c._move_view = True, V["view"]; s.on_move(mptr(a[0] + dx)); c._moving = False
                radii.append(round(s.pending.bevel_radius(), 4))
            d["rayons_vers_la_droite"] = radii; d["message_droite"] = s.message
            shot("c_rayon_max")
            radii = []
            for dx in (90, 60, 30, 0, -40, -200):
                c._moving, c._move_view = True, V["view"]; s.on_move(mptr(a[0] + dx)); c._moving = False
                radii.append(round(s.pending.bevel_radius(), 4))
            d["rayons_vers_la_gauche"] = radii
            c._moving, c._move_view = True, V["view"]; s.on_move(mptr(a[0] + 60)); c._moving = False
            s.on_release(mptr(a[0] + 60)); c.middle_down = False
            d["rayon_final"] = round(s.pending.bevel_radius(), 4); d["message_relache"] = s.message
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["noeuds"] = sorted(names() - n0)
        except Exception:
            d["erreur"] = traceback.format_exc()
            c.middle_down = False
        step(d)
        # e1 : Draw Curve au sol + Fill
        G = [(-8, 0, 5), (-9, 0, -3), (-3, 0, -7), (4, 0, -6), (8, 0, -1), (5, 0, 6)]
        d1 = draw_curve("e1_draw_curve_sol", G)
        # d : epaisseur des traits valides
        cmds.select(clear=True); c._refresh_views(); shot("d_traits_valides")
        if d1.get("noeuds"):
            fill_node("e1_fill_sol", d1["noeuds"][0])
            cmds.modelEditor(panel, e=True, wireframeOnShaded=True); shot("e1_fill_sol"); cmds.modelEditor(panel, e=True, wireframeOnShaded=False)
        # e2 : sur le scan
        d = {"etape": "import_scan"}
        try:
            d["import"] = c.import_scan_test(); d["message"] = s.message
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        set_cam("essai_face", (0.5, 24, 150), (0, 0, 0), 62)
        cmds.modelEditor(panel, e=True, grid=False); cmds.refresh(force=True)
        s.set_scan_fit(False)
        if lf.frame.name != "+Z": c.set_projection("+Z")
        Z = 8.3
        Fz = [(-9, 17, Z), (-10, 25, Z), (-3, 29, Z), (5, 28, Z), (10, 22, Z), (7, 15, Z)]
        d2 = draw_curve("e2_draw_curve_scan", Fz)
        if d2.get("noeuds"):
            fill_node("e2_fill_scan", d2["noeuds"][0])
            cmds.modelEditor(panel, e=True, wireframeOnShaded=True); shot("e2_fill_scan"); cmds.modelEditor(panel, e=True, wireframeOnShaded=False)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
