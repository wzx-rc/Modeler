# Essai jetable 0.32.2 : prolonger la longueur du Tube Path (coupes tirees vers l exterieur, clics sur les coudes).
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
        pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
        if not c.active: c.activate()
        d = {"etape": "0_import"}; d["import"] = c.import_scan_test()
        cam0 = set_cam("essai_poignee", (1.5, 42.0, 150), (0, 0, 0), 30); cmds.modelEditor(panel, e=True, grid=False)
        def use(wire=False):
            cmds.modelPanel(panel, e=True, camera=cam0); V["cam"] = cam0
            cmds.modelEditor(panel, e=True, grid=False, wireframeOnShaded=wire); c._refresh_views(); cmds.refresh(force=True)
        def shotc(tag, wire=False):
            try:
                use(wire); b._shot(tag)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            use()
        def shotp(tag, t, ro, wire=True):
            try:
                cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=t, ro=ro)
                cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False); c._refresh_views(); cmds.refresh(force=True); b._shot(tag)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            use()
        use()
        if c.plane_mode: c.set_plane_mode(False)
        if lf.frame.name != "+Z": c.set_projection("+Z")
        step(d)
        def pdrag(a, z, n=12):
            g = {}
            move(a); press(a)
            for i in range(1, n + 1): move((a[0] + (z[0] - a[0]) * i / n, a[1] + (z[1] - a[1]) * i / n))
            g["message_pendant"] = s.message
            release(z); g["message"] = s.message
            return g
        def tinfo(tp):
            cs = [k.c for k in tp.cuts]
            return {"coupes": len(tp.cuts), "longueur_lue": round(tp.length(), 3), "start": round(tp.start, 3), "end": round(tp.end, 3), "rayon": round(tp.radius(), 3), "closed": tp.closed,
                    "premier_centre": [round(v, 2) for v in cs[0]], "dernier_centre": [round(v, 2) for v in cs[-1]],
                    "x": [round(min(q[0] for q in cs), 2), round(max(q[0] for q in cs), 2)], "y": [round(min(q[1] for q in cs), 2), round(max(q[1] for q in cs), 2)]}

        # 1 : clic au milieu, puis coupes tirees vers l'exterieur
        d = {"etape": "1_milieu_puis_coupes_vers_l_exterieur"}
        try:
            n0 = names(); c.select_tool(S.TUBE_PATH); click(wpx((0.0, 44.2, 8.0))); d["message"] = s.message
            tube = sorted(names() - n0)[0]; d["lu"] = tinfo(s.tube_last)
            cmds.select(clear=True); shotc("1a_tube_lu_au_clic")
            cmds.select(tube, replace=True); d["edit_selected"] = bool(c.edit_selected())
            tp = s.tube_edit["tp"]; move(wpx((0.0, 50.0, 8.0))); hp = dict(s._tube_handle_pos())
            e3 = hp["end"]; ax = tp.at(tp.end)[1]; s3 = hp["start"]; ax0 = tp.at(tp.start)[1]
            d["fin_vers_l_exterieur_3_cm"] = pdrag(wpx(e3), wpx((e3[0] + 3 * ax[0], e3[1] + 3 * ax[1], e3[2] + 3 * ax[2]))); d["apres_fin"] = {"start": round(tp.start, 3), "end": round(tp.end, 3)}
            d["debut_vers_l_exterieur_3_cm"] = pdrag(wpx(s3), wpx((s3[0] - 3 * ax0[0], s3[1] - 3 * ax0[1], s3[2] - 3 * ax0[2]))); d["apres_debut"] = {"start": round(tp.start, 3), "end": round(tp.end, 3)}
            d["fin_le_long_du_coude"] = pdrag(wpx(dict(s._tube_handle_pos())["end"]), wpx((10.5, 43.0, 6.0))); d["apres_fin_coude"] = {"start": round(tp.start, 3), "end": round(tp.end, 3)}
            d["debut_le_long_du_coude"] = pdrag(wpx(dict(s._tube_handle_pos())["start"]), wpx((-6.6, 41.0, 6.0))); d["apres_debut_coude"] = {"start": round(tp.start, 3), "end": round(tp.end, 3)}
            c._refresh_views(); shotc("1b_coupes_tirees_vers_l_exterieur")
            s.on_key(S.CANCEL); d["message_esc"] = s.message
        except Exception:
            d["erreur"] = traceback.format_exc()
            try:
                if s.tube_edit is not None: s.on_key(S.CANCEL)
            except Exception: pass
        step(d)

        # 2 : clics ailleurs sur la poignee (coudes, montant gauche, raccord droit)
        for tag, P in (("2a_clic_coude_gauche", (-5.6, 43.4, 8.0)), ("2b_clic_montant_gauche", (-6.6, 40.5, 8.0)), ("2c_clic_pres_du_bout_droit", (7.0, 44.2, 8.0)), ("2d_clic_raccord_droit", (10.0, 43.6, 8.0))):
            d = {"etape": tag, "clic_monde": list(P)}
            try:
                n0 = names(); c.select_tool(S.TUBE_PATH); s.tube_last = None; click(wpx(P)); d["message"] = s.message
                new = sorted(names() - n0); d["noeuds"] = new
                if new and s.tube_last is not None: d["lu"] = tinfo(s.tube_last)
                cmds.select(clear=True); c._refresh_views(); shotc(tag)
                for n in new:
                    if cmds.objExists(n): cmds.delete(n)
                c._refresh_views()
            except Exception:
                d["erreur"] = traceback.format_exc()
            step(d)

        # 3 : glisser le long du tube, d'un coude a l'autre
        d = {"etape": "3_glisser_le_long_du_tube"}
        try:
            n0 = names(); c.select_tool(S.TUBE_PATH); s.tube_last = None
            a = wpx((-6.6, 40.5, 8.0)); m1 = wpx((-5.6, 43.4, 8.0)); m2 = wpx((0.0, 44.2, 8.0)); z = wpx((9.5, 43.8, 8.0))
            move(a); press(a)
            for A, B in ((a, m1), (m1, m2), (m2, z)):
                for i in range(1, 11): move((A[0] + (B[0] - A[0]) * i / 10, A[1] + (B[1] - A[1]) * i / 10))
            release(z); d["message"] = s.message
            new = sorted(names() - n0); d["noeuds"] = new
            if new and s.tube_last is not None: d["lu"] = tinfo(s.tube_last)
            cmds.select(clear=True); c._refresh_views(); shotc("3_glisser_le_long_du_tube")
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
