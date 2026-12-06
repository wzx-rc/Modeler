# Essai jetable 0.32.1 : virages du Bevel Path apres lignes de plan rentrees, vraie touche Ctrl+Z du Tube Path.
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
        cam_serre = set_cam("essai_face", (0.5, 24, 150), (0, 0, 0), 62)
        cams = {"serre": cam_serre}
        for nm, t, w in (("full", (0.5, 23, 150), 96), ("poignee", (1.5, 44.3, 150), 24), ("hg", (-12.5, 35.5, 150), 17), ("bg", (-12.5, 4.0, 150), 17), ("gauche", (-15.5, 17, 150), 13)):
            cm = cmds.camera(orthographic=True, name="essai_" + nm)[0]; cmds.xform(cm, ws=True, t=t, ro=(0, 0, 0)); cmds.setAttr(cm + ".orthographicWidth", w); cams[nm] = cm
        def use(nm, wire=False):
            cmds.modelPanel(panel, e=True, camera=cams[nm]); V["cam"] = cams[nm]
            cmds.modelEditor(panel, e=True, grid=False, wireframeOnShaded=wire); c._refresh_views(); cmds.refresh(force=True)
        def shotc(tag, nm, wire=False, back="serre"):
            try:
                use(nm, wire); b._shot(tag)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            use(back)
        def shotp(tag, t, ro, wire=True, back="serre"):
            try:
                cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=t, ro=ro)
                cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False); c._refresh_views(); cmds.refresh(force=True); b._shot(tag)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            use(back)
        use("serre")
        if c.plane_mode: c.set_plane_mode(False)
        if lf.frame.name != "+Z": c.set_projection("+Z")
        step(d)
        def pdrag(a, z, shift=False, n=12):
            g = {}
            move(a, shift=shift); press(a, shift=shift)
            g["geste"] = dict((k, repr(v)) for k, v in (s.gesture or {}).items() if k in ("mode", "index"))
            for i in range(1, n + 1): move((a[0] + (z[0] - a[0]) * i / n, a[1] + (z[1] - a[1]) * i / n), shift=shift)
            g["message_pendant"] = s.message
            release(z, shift=shift); g["message"] = s.message
            return g
        def find(sub): return ([n for n in sorted(names()) if sub in n.split("|")[-1]] or [None])[0]
        def s2(q): return wpx((q[0], q[1], 8.3))
        def bstate():
            p = s.pending
            return {"points": rnd(p.points), "closed": bool(p.closed), "rayons": {str(k): round(v, 4) for k, v in sorted(p.fillets.items())},
                    "sections": [{sd: [round(x, 4) for x in sec[sd]] for sd in ("a", "b")} for sec in p.bevel_edit["sections"]]}
        def H(): return {r: tuple(q) for r, q in s.pending.grab_points() if isinstance(r, tuple)}

        # ---- a : Bevel Path, lignes de plan rentrees de 1.2 cm avec Maj
        d = {"etape": "a0_bevel_path_clic"}; bp = None
        try:
            n0 = names(); c.select_tool(S.BEVEL_PATH); click(wpx((-16.5, 20, 8.3))); d["message"] = s.message
            if s.pending is not None: s.on_key(S.VALIDATE)
            bp = sorted(names() - n0)[0]; d["noeud"] = bp; d["force"] = fsum(bp_force(bp))
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "a1_lignes_de_plan_maj_1_2"}
        try:
            cmds.select(bp, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["message_edit"] = s.message
            h = H(); d["etat_avant"] = bstate(); move(s2((0.0, 20.0)))
            shotc("a0_edition_coin_bas_gauche_avant", "bg"); shotc("a0_edition_coin_haut_gauche_avant", "hg")
            k = min([r for r in h if r[0] == "edge" and r[2] == "a"], key=lambda r: h[r][0])[1]; ra = ("edge", k, "a"); qa = h[ra]; d["morceau"] = k; d["a_avant"] = [round(v, 3) for v in qa]
            d["glisser_maj"] = pdrag(s2(qa), s2((qa[0] + 1.2, qa[1])), shift=True); st = bstate(); d["a_apres"] = [round(v, 3) for v in H()[ra]]
            d["morceaux_changes"] = [i for i in range(len(st["sections"])) if st["sections"][i] != d["etat_avant"]["sections"][i]]; d["etat_apres"] = st
            move(s2((0.0, 20.0)))
            shotc("a1_lignes_rentrees_coin_bas_gauche", "bg"); shotc("a1_lignes_rentrees_coin_haut_gauche", "hg"); shotc("a1_lignes_rentrees_bidon_entier", "full")
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; d["force_apres_W"] = fsum(bp_force(find("bevel_path")))
        except Exception:
            d["erreur"] = traceback.format_exc()
            if s.pending is not None: s.on_key(S.CANCEL)
        step(d)
        d = {"etape": "a2_bevel_fill"}
        try:
            pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents()
            cmds.select(find("bevel_path"), replace=True); d["retour"] = repr(c.fill_selected(0, True)); d["message"] = s.message
            d["maillages"] = {m: mstats(m) for m in pmeshes()}
            # part des sommets de la bande sous la surface du scan (vus de face : z plus petit que le scan au meme x, y)
            sl = om.MSelectionList(); sl.add("scan_jerrycan"); scan = om.MFnMesh(sl.getDagPath(0)); acc = scan.autoUniformGridParams()
            for m in pmeshes():
                l2 = om.MSelectionList(); l2.add(m); fn = om.MFnMesh(l2.getDagPath(0)); P = fn.getPoints(om.MSpace.kWorld); sous = 0; prof = []
                for q in P:
                    hit = scan.closestIntersection(om.MFloatPoint(q.x, q.y, 200.0), om.MFloatVector(0, 0, -1), om.MSpace.kWorld, 400.0, False, accelParams=acc)
                    if hit and hit[3] >= 0:
                        dz = hit[0].z - q.z
                        if dz > 0.02: sous += 1; prof.append(dz)
                d["sous_le_scan"] = {"sommets": len(P), "sous_le_scan_de_plus_de_0.02": sous, "profondeur_max": round(max(prof), 3) if prof else 0.0}
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d); cmds.select(clear=True)
        shotc("a2_bande_coin_bas_gauche", "bg", wire=True); shotc("a2_bande_coin_haut_gauche", "hg", wire=True); shotc("a2_bande_bidon_entier", "full", wire=True)
        shotp("a2_bande_coin_bas_gauche_3_4", (-30, 10, 28), (-12, -38, 0))

        # ---- b : Tube Path, fin glissee, vraie touche Ctrl+Z
        pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
        if not c.active: c.activate()
        use("poignee")
        d = {"etape": "b_tube_ctrl_z"}
        try:
            n0 = names(); c.select_tool(S.TUBE_PATH); click(wpx((0.0, 44.2, 8.0))); d["message"] = s.message
            tube = sorted(names() - n0)[0]; cmds.select(tube, replace=True); d["edit_selected"] = bool(c.edit_selected())
            tp = s.tube_edit["tp"]; move(wpx((0.0, 50.0, 8.0)))
            d["avant"] = {"start": round(tp.start, 3), "end": round(tp.end, 3), "scale": tp.scale}
            a0, b0 = tp.span(); hp = dict(s._tube_handle_pos())
            d["glisser_fin"] = pdrag(wpx(hp["end"]), wpx(tp.at(b0 - 2.0)[0])); d["apres_glisser"] = {"start": round(tp.start, 3), "end": round(tp.end, 3)}
            c._refresh_views(); shotc("b1_tube_fin_glissee", "poignee", back="poignee")
            d["ctrl_z_touche"] = key_ctrl_z(); QtWidgets.QApplication.processEvents()
            d["tube_edit_encore"] = s.tube_edit is not None
            d["apres_ctrl_z"] = {"start": round(tp.start, 3), "end": round(tp.end, 3), "message": s.message}; d["noeud_existe"] = cmds.objExists(tube)
            c._refresh_views(); shotc("b2_tube_apres_ctrl_z", "poignee", back="poignee")
            if s.tube_edit is not None: s.on_key(S.CANCEL); d["message_esc"] = s.message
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
