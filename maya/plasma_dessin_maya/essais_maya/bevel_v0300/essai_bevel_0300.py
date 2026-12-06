# Essai jetable 0.30.0 : Bevel Path a points de force (lecture, Fill, edition, Bevel point), cercle sur scan, Flat plane, milieu sur grille.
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
        # g : milieu, outil eteint, 40 px, grille 1 cm (au sol, vue de dessus)
        set_cam("essai_dessus", (0, 150, 0), (-90, 0, 0), 34)
        cmds.modelEditor(panel, e=True, grid=True)
        d = {"etape": "g_milieu_meme_case"}
        try:
            d["grid_snap"] = s.settings.grid_snap
            n0 = names(); c.select_tool(S.TRACE)
            for P in [(2, 0, 2), (7, 0, 2), (7, 0, 6), (2, 0, 6)]: click(wpx(P))
            s.on_key(S.VALIDATE); poly = sorted(names() - n0)[0]
            pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents(); cmds.select(clear=True)
            d["actif_avant"] = c.active; d["points_avant"] = rnd(comp(poly)["points"]); d["undoName_avant"] = cmds.undoInfo(q=True, undoName=True)
            a = wpx((7, 0, 2))
            ev = [mmb("press", a)]; d["apres_appui"] = {"geste": (s.gesture or {}).get("mode"), "message": s.message, "actif": c.active}
            for i in range(1, 9): ev.append(mmb("move", (a[0] + 5 * i, a[1])))
            ev.append(mmb("release", (a[0] + 40, a[1])))
            d["message"] = s.message; d["actif_apres"] = c.active; d["points_apres"] = rnd(comp(poly)["points"]); d["undoName_apres"] = cmds.undoInfo(q=True, undoName=True)
            shot("g_polyline")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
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
            cmds.select(clear=True); c._refresh_views(); shot("a_bevel_path_face")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # b : Fill
        d = {"etape": "b_fill_bevel_path", "noeud": bp}
        try:
            pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents()
            cmds.select(bp, replace=True); d["retour"] = repr(c.fill_selected(0, True)); d["message"] = s.message
            d["maillages"] = {m: mstats(m) for m in pmeshes()}
            shot3("b_fill_3_4")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        bp = ([n for n in names() if n.split("|")[-1] == bp.split("|")[-1]] or [bp])[0]
        # c : edition, un coin +2 en Y
        d = {"etape": "c_edition_coin"}
        try:
            pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
            if not c.active: c.activate()
            f0 = bp_force(bp); d["force_avant"] = fsum(f0); d["maillage_avant"] = {m: mstats(m) for m in pmeshes()}
            cmds.select(bp, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["message_edit"] = s.message
            p = s.pending; d["points_edition"] = rnd(p.points) if p is not None else None
            j = max(range(len(p.points)), key=lambda i: p.points[i][0] + p.points[i][1]); q = p.points[j]; d["coin"] = {"indice": j, "avant": [round(v, 3) for v in q]}
            shot("c_1_points_de_force")
            drag(spx(q), spx((q[0], q[1] + 2.0)))
            d["coin"]["apres_glisser"] = [round(v, 3) for v in s.pending.points[j]]; d["message_glisser"] = s.message
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; d["undoName"] = cmds.undoInfo(q=True, undoName=True)
            d["existe"] = cmds.objExists(bp); d["force_apres"] = fsum(bp_force(bp)) if cmds.objExists(bp) else None
            d["maillage_apres"] = {m: mstats(m) for m in pmeshes()}; d["etats"] = repr(c.mesh_states())
            cmds.undo()
            d["force_apres_ctrl_z"] = fsum(bp_force(bp)) if cmds.objExists(bp) else None; d["maillage_apres_ctrl_z"] = {m: mstats(m) for m in pmeshes()}
            cmds.redo()
            d["force_apres_redo"] = fsum(bp_force(bp)) if cmds.objExists(bp) else None; d["maillage_apres_redo"] = {m: mstats(m) for m in pmeshes()}
            cmds.select(clear=True); c._refresh_views(); shot("c_2_coin_monte"); shot3("c_3_coin_monte_3_4")
        except Exception:
            d["erreur"] = traceback.format_exc()
            if s.pending is not None: s.on_key(S.CANCEL)
        step(d)
        # d : Bevel point sur un coin
        d = {"etape": "d_bevel_point_coin"}
        try:
            f0 = bp_force(bp); d["force_avant"] = fsum(f0)
            d["select_tool"] = repr(c.select_tool(S.FILLET)); d["outil"] = s.tool
            j = min(range(len(f0["corners"])), key=lambda i: f0["corners"][i][0] + f0["corners"][i][1]); C3 = f0["corners"][j]; d["coin"] = {"indice": j, "pos": [round(v, 3) for v in C3]}
            a = wpx(C3); z = (a[0] + 70, a[1] + 70)
            move(a); press(a); d["apres_appui"] = {"message": s.message, "geste": (s.gesture or {}).get("mode"), "pending": s.pending is not None, "editing": s.editing is not None}
            for i in range(1, 11): move((a[0] + 7 * i, a[1] + 7 * i))
            d["pendant"] = s.message
            release(z); d["message"] = s.message; d["pending_apres"] = s.pending is not None
            shot("d_1_bevel_point")
            if s.pending is not None:
                d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message
            d["force_apres"] = fsum(bp_force(bp)) if cmds.objExists(bp) else None; d["maillage_apres"] = {m: mstats(m) for m in pmeshes()}
            cmds.select(clear=True); c._refresh_views(); shot("d_2_apres")
        except Exception:
            d["erreur"] = traceback.format_exc()
            if s.pending is not None: s.on_key(S.CANCEL)
        step(d)
        # e : cercle sur le scan (Fit on), puis sur Flat plane
        def circle(tag, C, R):
            d = {"etape": tag}
            try:
                if s.pending is not None: s.on_key(S.CANCEL)
                n0 = names(); s.set_scan_fit(True); d["scan_fit"] = s.settings.scan_fit
                c.select_tool(S.CIRCLE); d["outil"] = s.tool
                click(wpx(C)); p = s.pending; d["clic_1"] = {"message": s.message, "pending": p is not None, "points": len(p.points) if p is not None else None}
                click(wpx(R)); p = s.pending; d["clic_2"] = {"message": s.message, "pending": p is not None, "points": len(p.points) if p is not None else None,
                                                              "rayon": round(p.radius(), 4) if p is not None and len(p.points) == 2 else None}
                shot(tag + "_1")
                if s.pending is not None:
                    d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message
                new = sorted(names() - n0); d["noeuds"] = new
                if new:
                    k = comp(new[0]); d["composant"] = {"type": k["type"], "closed": k["closed"], "n_points": len(k["points"]), "axis": k.get("axis")}
                    P3 = k.get("points3") or []
                    if P3: d["z_min_max"] = [round(min(q[2] for q in P3), 3), round(max(q[2] for q in P3), 3)]
            except Exception:
                d["erreur"] = traceback.format_exc()
            step(d)
        circle("e1_cercle_scan", (0.5, 33, 8.3), (4.5, 33, 8.3))
        d = {"etape": "f_flat_plane"}
        try:
            d["start_plane_pick"] = repr(c.start_plane_pick()); d["message_pick"] = s.message
            pl = c._pick_plane(xy=wpx((0.5, 33, 8.3))); d["plan"] = pl.to_dict() if pl is not None else None; d["message"] = s.message
            d["quad"] = rnd(c._quad) if c._quad else None; d["bbox_scan"] = [round(v, 3) for v in cmds.exactWorldBoundingBox("scan_jerrycan")]
            cmds.select(clear=True); c._refresh_views(); shot("f_flat_plane_face"); shot3("f_flat_plane_3_4", wire=False)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        circle("e2_cercle_flat_plane", (0.5, 7, 8.3), (3.5, 7, 8.3))
        cmds.select(clear=True); c._refresh_views(); shot("e_cercles_valides")
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
