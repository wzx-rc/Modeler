# Essai jetable 0.28.0 : palette, scan repris, Freehand (Ctrl, Maj, Auto Path), Draw Curve (sol, scan), Fill.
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
    from PySide6 import QtWidgets, QtCore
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
                d["plasmaData"] = node_data(node)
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

    try:
        # d1 : Draw Curve sur le sol, sans scan
        set_cam("essai_dessus", (0, 150, 0), (-90, 0, 0), 34)
        cmds.modelEditor(panel, e=True, grid=True)
        out["support_sol"] = {"scan": lf.scan is not None, "frame": lf.frame.name if lf.active else None}
        G = [(-8, 0, 5), (-9, 0, -3), (-3, 0, -7), (4, 0, -6), (8, 0, -1), (5, 0, 6)]
        d1 = draw_curve("d1_draw_curve_sol", G)
        if d1.get("noeuds"):
            fill_node("e1_fill_draw_curve_sol", d1["noeuds"][0]); shot("e1_fill_sol")
        # a : scan de test, palette
        d = {"etape": "a_palette_270"}
        try:
            d["import"] = c.import_scan_test(); d["message_import"] = s.message
            pal.show_step(0); pal.refresh(); QtWidgets.QApplication.processEvents(); cmds.refresh(force=True); QtWidgets.QApplication.processEvents()
            W_, H_ = QtWidgets.QWidget.width(pal), QtWidgets.QWidget.height(pal)
            d["largeur"] = W_; d["hauteur"] = H_; d["fenetre"] = [QtWidgets.QWidget.width(pal.window()), QtWidgets.QWidget.height(pal.window())]
            over = []
            for w in pal.findChildren(QtWidgets.QWidget):
                if not w.isVisible() or isinstance(w, QtWidgets.QScrollBar): continue
                r = QtCore.QRect(w.mapTo(pal, QtCore.QPoint(0, 0)), w.size())
                if r.right() > W_ and isinstance(w, (QtWidgets.QAbstractButton, QtWidgets.QComboBox, QtWidgets.QAbstractSpinBox, QtWidgets.QSlider, QtWidgets.QLabel)):
                    txt = w.text() if hasattr(w, "text") and callable(w.text) else ""
                    over.append([type(w).__name__, str(txt)[:30], (w.toolTip() or "").split("\n")[0][:40], r.right() - W_ + 1])
            d["depassent_a_droite"] = over
            d["capture"] = pal.grab().save(os.path.join(out_dir, "a_palette_draw_lines.png"))
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        scan = (cmds.ls("scan_jerrycan", long=True) or [None])[0]
        # b
        d = {"etape": "b_scan_repris"}
        try:
            d["fileInfo"] = cmds.fileInfo("plasmaScan", q=True)
            c.deactivate(); lf.set_surface(None); d["scan_vide"] = lf.scan is None
            c.activate(); d["message"] = s.message; d["scan_repris"] = lf.scan is not None; d["frame"] = lf.frame.name if lf.active else None
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        set_cam("essai_face", (0.5, 24, 150), (0, 0, 0), 62)
        cmds.modelEditor(panel, e=True, grid=False); cmds.refresh(force=True)
        s.set_scan_fit(False)
        if lf.frame.name != "+Z": c.set_projection("+Z")
        Z = 8.3
        # c : Freehand
        d = {"etape": "c_freehand"}
        try:
            d["auto_path_defaut"] = [pal.auto_path.isChecked(), s.settings.freehand_auto]
            if s.settings.freehand_auto: pal.auto_path.setChecked(False)
            n0 = names()
            c.select_tool(S.FREEHAND); d["outil"] = s.tool
            pts = [(-11 + 22 * k / 40.0, 33 + 3.0 * math.sin(2 * math.pi * k / 40.0)) for k in range(41)]
            a = wpx((pts[0][0], pts[0][1], Z)); move(a); press(a)
            for q in pts[1:]: move(wpx((q[0], q[1], Z)))
            release(wpx((pts[-1][0], pts[-1][1], Z)))
            p = s.pending
            d["trait_en_S"] = {"points_ctrl": len(p.ctrl) if p is not None and p.ctrl is not None else None, "message": s.message}
            shot("c_1_freehand_S")
            mid = len(p.ctrl) // 2
            click(qpx(p.ctrl[mid]), ctrl=True)
            p = s.pending
            d["apres_ctrl_clic"] = {"indice": mid, "points_ctrl": len(p.ctrl) if p is not None and p.ctrl is not None else None, "message": s.message}
            end = p.ctrl[-1]; e3 = lf.to3d(tuple(end))
            a = wpx(e3); n1 = len(p.ctrl)
            move(a, shift=True); press(a, shift=True)
            d["apres_maj_appui"] = {"message": s.message, "gesture": (s.gesture or {}).get("mode")}
            for k in range(1, 13): move(wpx((e3[0] + 0.4 * k, e3[1] - 0.5 * k + 1.2 * math.sin(k / 2.0), Z)), shift=True)
            release(wpx((e3[0] + 4.8, e3[1] - 6.0 + 1.2 * math.sin(6.0), Z)), shift=True)
            p = s.pending
            d["apres_maj_glisser"] = {"points_ctrl_avant": n1, "points_ctrl": len(p.ctrl) if p is not None and p.ctrl is not None else None, "message": s.message,
                                      "bout_avant": [round(v, 3) for v in end], "bout_apres": [round(v, 3) for v in p.ctrl[-1]] if p is not None and p.ctrl else None}
            shot("c_2_freehand_continue")
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["noeuds"] = sorted(names() - n0)
            # Auto Path
            pal.auto_path.setChecked(True); d["auto_path_coche"] = [pal.auto_path.isChecked(), s.settings.freehand_auto]
            n0 = names(); c.select_tool(S.FREEHAND)
            pts = [(-11 + 22 * k / 40.0, 9 + 3.0 * math.sin(2 * math.pi * k / 40.0)) for k in range(41)]
            a = wpx((pts[0][0], pts[0][1], Z)); move(a); press(a)
            for q in pts[1:]: move(wpx((q[0], q[1], Z)))
            release(wpx((pts[-1][0], pts[-1][1], Z)))
            p = s.pending
            d["auto_path"] = {"points_ctrl": len(p.ctrl) if p is not None and p.ctrl is not None else None, "message": s.message}
            shot("c_3_freehand_auto_path")
            if s.pending is not None: s.on_key(S.VALIDATE)
            d["noeuds_auto"] = sorted(names() - n0)
            pal.auto_path.setChecked(False)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # d2 : Draw Curve sur la face avant du scan
        Fz = [(-9, 17, Z), (-10, 25, Z), (-3, 29, Z), (5, 28, Z), (10, 22, Z), (7, 15, Z)]
        d2 = draw_curve("d2_draw_curve_scan", Fz)
        if d2.get("noeuds"):
            fill_node("e2_fill_draw_curve_scan", d2["noeuds"][0])
            cmds.modelEditor(panel, e=True, wireframeOnShaded=True); shot("e2_fill_scan"); cmds.modelEditor(panel, e=True, wireframeOnShaded=False)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
