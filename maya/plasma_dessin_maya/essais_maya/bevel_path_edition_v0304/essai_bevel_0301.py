# Essai jetable 0.30.1 : Bevel Path a points de force (lecture, Fill, edition, Bevel point), cercle sur scan, Flat plane, milieu sur grille.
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


    def spx(q):
        r = c._make_pointer(V["view"], root(), 0, 0).project(tuple(q)); return (float(r[0]), float(r[1]))
    def bp_force(node):
        for n, v in node_data(node).items():
            if isinstance(v, dict) and isinstance(v.get("bevel_path"), dict):
                f = v["bevel_path"].get("force")
                if f: return f
        return None
    def fsum(f):
        if not f: return None
        return {"coins": len(f["corners"]), "closed": f.get("closed"), "corners": rnd(f["corners"]), "radii": [round(x, 4) for x in (f.get("radii") or [])],
                "sections": len(f.get("sections") or [])}
    def mstats(m):
        l2 = om.MSelectionList(); l2.add(m); fn = om.MFnMesh(l2.getDagPath(0)); P = fn.getPoints(om.MSpace.kWorld)
        cn = [fn.polygonVertexCount(i) for i in range(fn.numPolygons)]; mn, mx = 180.0, 0.0
        for f in range(fn.numPolygons):
            ids = list(fn.getPolygonVertices(f))
            for i in range(len(ids)):
                u = P[ids[i - 1]] - P[ids[i]]; w = P[ids[(i + 1) % len(ids)]] - P[ids[i]]
                if u.length() > 1e-9 and w.length() > 1e-9:
                    a = math.degrees(u.angle(w)); mn = min(mn, a); mx = max(mx, a)
        return {"faces": len(cn), "quads": cn.count(4), "tris": cn.count(3), "sommets": fn.numVertices, "angle_min": round(mn, 1), "angle_max": round(mx, 1),
                "bbox": [round(v, 3) for v in cmds.exactWorldBoundingBox(m)]}
    def pmeshes(): return [m for m in cmds.ls(type="mesh", long=True, noIntermediate=True) if "plasma_container" in m]
    def shot3(tag, wire=True):
        try:
            cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=(-55, 40, 75), ro=(-12, -36, 0))
            cmds.select("scan_jerrycan"); cmds.viewFit("persp", f=0.85); cmds.select(clear=True)
            cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False); cmds.refresh(force=True); b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
        finally:
            cmds.modelEditor(panel, e=True, wireframeOnShaded=False); cmds.modelPanel(panel, e=True, camera=V["cam"]); cmds.refresh(force=True)

    try:
        # a : scan, Bevel Path
        pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
        if not c.active: c.activate()
        d = {"etape": "a_bevel_path"}; bp = None
        try:
            d["import"] = c.import_scan_test(); d["message_import"] = s.message
            set_cam("essai_face", (0.5, 24, 150), (0, 0, 0), 62)
            cmds.modelEditor(panel, e=True, grid=False); cmds.refresh(force=True)
            if c.plane_mode: c.set_plane_mode(False)
            if lf.frame.name != "+Z": c.set_projection("+Z")
            n0 = names(); d["select_tool"] = repr(c.select_tool(S.BEVEL_PATH)); d["outil"] = s.tool
            click(wpx((-16.5, 20, 8.3))); d["message"] = s.message; d["pending"] = s.pending is not None
            if s.pending is not None:
                d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_valide"] = s.message
            new = sorted(names() - n0); d["noeuds"] = new
            if new:
                bp = new[0]; d["force"] = fsum(bp_force(bp)); k = comp(bp); d["composant"] = {"type": k["type"], "closed": k["closed"], "n_points": len(k["points"])}
            cmds.select(clear=True); c._refresh_views(); pass
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # b : Fill
        d = {"etape": "b_fill_bevel_path", "noeud": bp}
        try:
            pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents()
            cmds.select(bp, replace=True); d["retour"] = repr(c.fill_selected(0, True)); d["message"] = s.message
            d["maillages"] = {m: mstats(m) for m in pmeshes()}
            pass
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        bp = ([n for n in names() if n.split("|")[-1] == bp.split("|")[-1]] or [bp])[0]
        pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
        if not c.active: c.activate()
        def s2(q): return wpx((q[0], q[1], 8.3))
        def edit_move(tag, near, dx=0.0, dy=0.0, do_drag=True):
            d = {"etape": tag}
            try:
                bpn = ([n for n in names() if "bevel_path" in n] or [bp])[0]
                d["force_avant"] = fsum(bp_force(bpn)); d["maillage_avant"] = {m: mstats(m) for m in pmeshes()}
                cmds.select(bpn, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["message_edit"] = s.message
                p = s.pending; j = min(range(len(p.points)), key=lambda i: (p.points[i][0] - near[0]) ** 2 + (p.points[i][1] - near[1]) ** 2); q = p.points[j]; d["undoName_avant"] = cmds.undoInfo(q=True, undoName=True); d["coin"] = {"indice": j, "avant": [round(v, 3) for v in q]}
                shot(tag + "_1_points_de_force")
                if do_drag:
                    a = s2(q); z = s2((q[0] + dx, q[1] + dy))
                    move(a); press(a); d["apres_appui"] = {"message": s.message, "geste": (s.gesture or {}).get("mode")}
                    for i in range(1, 11): move((a[0] + (z[0] - a[0]) * i / 10, a[1] + (z[1] - a[1]) * i / 10))
                    release(z)
                d["coin"]["apres_glisser"] = [round(v, 3) for v in s.pending.points[j]] if s.pending is not None else None; d["message_glisser"] = s.message
                d["points_apres_glisser"] = rnd(s.pending.points) if s.pending is not None else None
                d["validate"] = bool(s.on_key(S.VALIDATE)) if s.pending is not None else None; d["message_W"] = s.message; d["undoName"] = cmds.undoInfo(q=True, undoName=True)
                bpn = ([n for n in names() if "bevel_path" in n] or [None])[0]; d["noeud_apres"] = bpn
                d["force_apres"] = fsum(bp_force(bpn)) if bpn else None
                d["maillage_apres"] = {m: mstats(m) for m in pmeshes()}; d["etats"] = repr(c.mesh_states())
                cmds.undo()
                bpn2 = ([n for n in names() if "bevel_path" in n] or [None])[0]
                d["force_apres_ctrl_z"] = fsum(bp_force(bpn2)) if bpn2 else None; d["maillage_apres_ctrl_z"] = {m: mstats(m) for m in pmeshes()}
                cmds.redo()
                bpn2 = ([n for n in names() if "bevel_path" in n] or [None])[0]
                d["force_apres_redo"] = fsum(bp_force(bpn2)) if bpn2 else None; d["maillage_apres_redo"] = {m: mstats(m) for m in pmeshes()}
                cmds.select(clear=True); c._refresh_views(); shot(tag + "_2_apres"); shot3(tag + "_3_apres_3_4")
            except Exception:
                d["erreur"] = traceback.format_exc()
                if s.pending is not None: s.on_key(S.CANCEL)
            step(d)
        def bevel_point(tag, near):
            d = {"etape": tag}
            try:
                bpn = ([n for n in names() if "bevel_path" in n] or [bp])[0]
                f0 = bp_force(bpn); d["force_avant"] = fsum(f0)
                d["select_tool"] = repr(c.select_tool(S.FILLET)); d["outil"] = s.tool
                j = min(range(len(f0["corners"])), key=lambda i: (f0["corners"][i][0] - near[0]) ** 2 + (f0["corners"][i][1] - near[1]) ** 2); C3 = f0["corners"][j]; d["coin"] = {"indice": j, "pos": [round(v, 3) for v in C3]}
                a = wpx(C3); sx = -1 if C3[0] > 0 else 1; sy = -1 if C3[1] > 20 else 1
                move(a); press(a); d["apres_appui"] = {"message": s.message, "geste": (s.gesture or {}).get("mode"), "pending": s.pending is not None, "editing": s.editing is not None}
                for i in range(1, 11): move((a[0] + sx * 7 * i, a[1] + sy * 7 * i))
                d["pendant"] = s.message
                release((a[0] + sx * 70, a[1] + sy * 70)); d["message"] = s.message; d["pending_apres"] = s.pending is not None
                shot(tag + "_1")
                if s.pending is not None:
                    d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message
                bpn = ([n for n in names() if "bevel_path" in n] or [None])[0]
                d["force_apres"] = fsum(bp_force(bpn)) if bpn else None; d["maillage_apres"] = {m: mstats(m) for m in pmeshes()}
                cmds.select(clear=True); c._refresh_views(); shot(tag + "_2_apres")
            except Exception:
                d["erreur"] = traceback.format_exc()
                if s.pending is not None: s.on_key(S.CANCEL)
            step(d)
        # f : captures de face (bidon entier, puis zoom sur le coin haut gauche)
        cmds.select(clear=True); c._refresh_views()
        set_cam("essai_face_large", (0.5, 23, 150), (0, 0, 0), 96); cmds.modelEditor(panel, e=True, grid=False); c._refresh_views(); shot("f_1_face_bidon_entier")
        set_cam("essai_face_zoom", (-9, 37, 150), (0, 0, 0), 30); cmds.modelEditor(panel, e=True, grid=False); c._refresh_views(); shot("f_2_zoom_haut_gauche")
        set_cam("essai_face2", (0.5, 24, 150), (0, 0, 0), 96); cmds.modelEditor(panel, e=True, grid=False); c._refresh_views()
        k = [k for k in c.scene.components() if "bevel_path" in k["name"]][0]
        step({"etape": "d_closed", "closed_composant": k["closed"], "closed_force": (bp_force(k["name"]) or {}).get("closed"), "axis": k.get("axis")})
        edit_move("a_coin_haut_droit_moins_2_x", (17.56, 48.73), dx=-2.0)
        bevel_point("b_bevel_point_bas_gauche", (-16.78, 0.57))
        edit_move("c_edit_sans_changement", (17.56, 48.73), do_drag=False)
        d = {"etape": "e_cercle_main"}
        try:
            n0 = names(); s.set_scan_fit(True); c.select_tool(S.CIRCLE)
            click(wpx((0.5, 33, 8.3))); d["clic_1"] = s.message
            click(wpx((4.5, 33, 8.3))); d["clic_2"] = s.message
            if s.pending is not None: d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message
            d["noeuds"] = sorted(names() - n0)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
