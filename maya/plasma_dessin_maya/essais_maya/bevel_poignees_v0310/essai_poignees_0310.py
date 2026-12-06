# Essai jetable 0.31.0 : poignees du Bevel Path en edition (coupes, lignes de plan, coins).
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
        d = {"etape": "0_bevel_path_et_fill"}
        d["import"] = c.import_scan_test()
        cam_full = set_cam("essai_face", (0.5, 24, 150), (0, 0, 0), 96)
        cams = {"full": cam_full}
        for nm, t, w in (("hg", (-12.5, 35.5, 150), 17), ("gauche", (-15.5, 17, 150), 13), ("hd", (14.5, 45.5, 150), 17)):
            cm = cmds.camera(orthographic=True, name="essai_" + nm)[0]; cmds.xform(cm, ws=True, t=t, ro=(0, 0, 0)); cmds.setAttr(cm + ".orthographicWidth", w); cams[nm] = cm
        def use(nm, wire=False):
            cmds.modelPanel(panel, e=True, camera=cams[nm]); V["cam"] = cams[nm]
            cmds.modelEditor(panel, e=True, grid=False, wireframeOnShaded=wire); c._refresh_views(); cmds.refresh(force=True)
        def shotc(tag, nm, wire=False):
            try:
                use(nm, wire); b._shot(tag)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            use("full")
        use("full")
        if c.plane_mode: c.set_plane_mode(False)
        if lf.frame.name != "+Z": c.set_projection("+Z")
        n0 = names(); c.select_tool(S.BEVEL_PATH); click(wpx((-16.5, 20, 8.3))); d["message"] = s.message
        if s.pending is not None: s.on_key(S.VALIDATE)
        bp = sorted(names() - n0)[0]; d["noeud"] = bp; d["force"] = fsum(bp_force(bp))
        pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents()
        cmds.select(bp, replace=True); d["fill"] = repr(c.fill_selected(0, True)); d["message_fill"] = s.message
        d["maillage"] = {m: mstats(m) for m in pmeshes()}
        step(d)
        pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
        if not c.active: c.activate()
        def bpn(): return ([n for n in names() if "bevel_path" in n] or [None])[0]
        def s2(q): return wpx((q[0], q[1], 8.3))
        def state():
            p = s.pending
            return {"points": rnd(p.points), "rayons": {str(k): round(v, 4) for k, v in sorted(p.fillets.items())},
                    "sections": [{sd: [round(x, 4) for x in sec[sd]] for sd in ("a", "b")} for sec in p.bevel_edit["sections"]]}
        def H(): return {r: tuple(q) for r, q in s.pending.grab_points() if isinstance(r, tuple)}
        def hdrag(tag, a2, z2, shift=False):
            a = s2(a2); z = s2(z2); g = {}
            move(a, shift=shift); press(a, shift=shift)
            g["geste"] = dict((k, repr(v)) for k, v in (s.gesture or {}).items() if k in ("mode", "index"))
            for i in range(1, 13): move((a[0] + (z[0] - a[0]) * i / 12, a[1] + (z[1] - a[1]) * i / 12), shift=shift)
            g["message_pendant"] = s.message
            release(z, shift=shift); g["message"] = s.message
            return g

        cmds.select(bpn(), replace=True)
        d = {"etape": "1_edit", "edit_selected": bool(c.edit_selected()), "message": s.message, "grid_snap": s.settings.grid_snap, "grid_step": s.settings.grid_step}
        p = s.pending; h = H()
        d["poignees"] = {"coins": len(p.points), "cut": len([r for r in h if r[0] == "cut"]), "edge": len([r for r in h if r[0] == "edge"]),
                         "liste": [[repr(r), [round(v, 3) for v in q]] for r, q in h.items()]}
        d["etat"] = state(); step(d)
        shotc("1_edition_bidon_entier", "full"); shotc("1_edition_coin_haut_gauche", "hg"); shotc("1_edition_gauche", "gauche"); shotc("1_edition_coin_haut_droit", "hd")

        # a : coupe du virage haut gauche vers son coin, moitie du chemin
        d = {"etape": "a_coupe_vers_coin"}
        try:
            p = s.pending; j0 = min(range(len(p.points)), key=lambda i: (p.points[i][0] + 16.6) ** 2 + (p.points[i][1] - 34.1) ** 2)
            h = H(); ref = ("cut", j0, 0) if ("cut", j0, 0) in h else ("cut", j0, 1); q = h[ref]; P = p.points[j0]
            d.update({"coin": j0, "coin_pos": [round(v, 3) for v in P], "poignee": repr(ref), "poignee_avant": [round(v, 3) for v in q], "rayon_avant": round(p.fillets.get(j0, 0.0), 4), "etat_avant": state()})
            d.update(hdrag("a", q, ((q[0] + P[0]) / 2, (q[1] + P[1]) / 2)))
            d["rayon_apres"] = round(s.pending.fillets.get(j0, 0.0), 4); d["poignee_apres"] = [round(v, 3) for v in H()[ref]]; d["etat_apres"] = state()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d); shotc("a_coupe_coin_haut_gauche_apres", "hg")

        def edge_test(tag, shift):
            d = {"etape": tag}
            try:
                h = H(); k = min([r for r in h if r[0] == "edge" and r[2] == "a"], key=lambda r: h[r][0])[1]
                ra, rb = ("edge", k, "a"), ("edge", k, "b"); qa, qb = h[ra], h[rb]
                d.update({"morceau": k, "a_avant": [round(v, 3) for v in qa], "b_avant": [round(v, 3) for v in qb], "etat_avant": state()})
                d.update(hdrag(tag, qa, (qa[0] + 0.5, qa[1]), shift=shift))
                d["a_apres"] = [round(v, 3) for v in H()[ra]]; d["etat_apres"] = state()
                s0, s1 = d["etat_avant"]["sections"], d["etat_apres"]["sections"]
                d["morceaux_changes"] = [i for i in range(len(s0)) if s0[i] != s1[i]]
            except Exception:
                d["erreur"] = traceback.format_exc()
            step(d)
        edge_test("b_ligne_de_plan_gauche", False); shotc("b_ligne_de_plan_gauche_apres", "gauche")
        edge_test("c_ligne_de_plan_maj", True); shotc("c_ligne_de_plan_maj_apres_gauche", "gauche"); shotc("c_ligne_de_plan_maj_apres_bidon", "full")

        # d : coin haut droit, libre (sans aimant de grille)
        d = {"etape": "d_coin_libre"}
        try:
            p = s.pending; j3 = min(range(len(p.points)), key=lambda i: (p.points[i][0] - 17.56) ** 2 + (p.points[i][1] - 48.73) ** 2); q = tuple(p.points[j3])
            d.update({"coin": j3, "avant": [round(v, 3) for v in q]})
            d.update(hdrag("d", q, (q[0] - 1.3, q[1] + 0.4)))
            d["apres"] = [round(v, 3) for v in s.pending.points[j3]]; d["etat_apres"] = state()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d); shotc("d_coin_haut_droit_apres", "hd")

        # e : W, maillage, Ctrl+Z de Maya
        d = {"etape": "e_W_et_ctrl_z"}
        try:
            d["force_avant_W"] = fsum(bp_force(bpn())); d["maillage_avant"] = {m: mstats(m) for m in pmeshes()}
            d["validate"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; d["undoName"] = cmds.undoInfo(q=True, undoName=True)
            f = bp_force(bpn()); d["force_apres_W"] = fsum(f); d["sections_apres_W"] = f.get("sections") if f else None
            d["maillage_apres"] = {m: mstats(m) for m in pmeshes()}; d["etats"] = repr(c.mesh_states())
            cmds.undo(); d["force_apres_ctrl_z"] = fsum(bp_force(bpn())); d["maillage_apres_ctrl_z"] = {m: mstats(m) for m in pmeshes()}
            cmds.redo(); d["force_apres_redo"] = fsum(bp_force(bpn())); d["maillage_apres_redo"] = {m: mstats(m) for m in pmeshes()}
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        cmds.select(clear=True); c._refresh_views()
        shotc("e_maillage_bidon_entier", "full", wire=True); shotc("e_maillage_coin_haut_gauche", "hg", wire=True); shotc("e_maillage_gauche", "gauche", wire=True); shotc("e_maillage_coin_haut_droit", "hd", wire=True)
        shot3("e_maillage_3_4")
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
