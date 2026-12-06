# Essai jetable 0.30.4 (accroches affichees pres du curseur) : scene comme celle de Romain, accroches (points volants) en projection +X. : Bevel Path a points de force (lecture, Fill, edition, Bevel point), cercle sur scan, Flat plane, milieu sur grille.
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


    def made(n0): return sorted(names() - n0)
    def curve_open(W):
        n0 = names(); c.select_tool(S.CURVE)
        for P in W: click(wpx(P))
        s.on_key(S.VALIDATE); return made(n0), s.message
    def circle(C, R):
        n0 = names(); s.set_scan_fit(False); c.select_tool(S.CIRCLE); click(wpx(C)); click(wpx(R))
        if s.pending is not None: s.on_key(S.VALIDATE)
        return made(n0), s.message
    def snaps(tag):
        sl = om.MSelectionList(); sl.add("scan_jerrycan"); fn = om.MFnMesh(sl.getDagPath(0))
        ids = {k["id"]: k["name"].split("|")[-1] for k in c.scene.components()}
        c.scene.invalidate() if hasattr(c.scene, "invalidate") else None
        rows = {}; tot = far = 0
        for q in s._snaps():
            P3 = lf.to3d(tuple(q.pos)); dd = (om.MPoint(fn.getClosestPoint(om.MPoint(*P3), om.MSpace.kWorld)[0]) - om.MPoint(*P3)).length()
            r = rows.setdefault(ids.get(q.comp_id, str(q.comp_id)), {"n": 0, "loin_0.5": 0, "max": 0.0})
            r["n"] += 1; tot += 1; r["max"] = max(r["max"], round(dd, 2))
            if dd > 0.5: r["loin_0.5"] += 1; far += 1
        d = {"etape": tag, "frame": lf.frame.name, "outil": s.tool, "accroches": tot, "a_plus_de_0.5_cm": far, "par_dessin": rows, "selection": cmds.ls(sl=True)}
        step(d); return d
    def shot_persp(tag, t, ro, fit=None, wire=False):
        try:
            cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=t, ro=ro)
            if fit:
                sel0 = cmds.ls(sl=True, long=True); cmds.select(fit); cmds.viewFit("persp", f=0.6)
                cmds.select(sel0, replace=True) if sel0 else cmds.select(clear=True)
            cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=True); c._refresh_views(); cmds.refresh(force=True); b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())

    try:
        made_all = {}
        # Draw Curve au sol, loin a gauche (avant le scan)
        set_cam("essai_dessus", (-80, 150, 0), (-90, 0, 0), 150); cmds.modelEditor(panel, e=True, grid=True)
        made_all["curve_sol"] = curve_open([(-108, 0, 22), (-109, 0, -2), (-100, 0, -40), (-70, 0, -43), (-55, 0, 0), (-60, 0, 41)])
        d = {"etape": "import"}; d["import"] = c.import_scan_test(); d["message"] = s.message; step(d)
        set_cam("essai_face", (0.5, 23, 150), (0, 0, 0), 96); cmds.modelEditor(panel, e=True, grid=False); cmds.refresh(force=True)
        if c.plane_mode: c.set_plane_mode(False)
        if lf.frame.name != "+Z": c.set_projection("+Z")
        n0 = names(); c.select_tool(S.BEVEL_PATH); click(wpx((-16.5, 20, 8.3))); made_all["bevel_path_face"] = (made(n0), s.message)
        n0 = names(); c.select_tool(S.RECT); drag(wpx((-4, 20, 8.3)), wpx((1, 29, 8.3)))
        if s.pending is not None: s.on_key(S.VALIDATE)
        made_all["rect"] = (made(n0), s.message)
        made_all["cercle_z_1"] = circle((6, 33, 8.3), (15.3, 33, 8.3))
        made_all["cercle_z_2"] = circle((3, 10, 8.3), (10, 10, 8.3))
        c.set_projection("+X")
        set_cam("essai_cote", (150, 23, 0), (0, 90, 0), 96); cmds.modelEditor(panel, e=True, grid=False); cmds.refresh(force=True)
        n0 = names(); c.select_tool(S.BEVEL_PATH); click(wpx((18, 20, -0.9))); made_all["bevel_path_cote"] = (made(n0), s.message)
        made_all["cercle_x_1"] = circle((18, 31, 4), (18, 31, 11))
        made_all["cercle_x_2"] = circle((18, 40, -4), (18, 40, 0.4))
        step({"etape": "scene", "dessins": {k: {"noeuds": v[0], "message": v[1]} for k, v in made_all.items()}, "composants": [[k["name"].split("|")[-1], k["type"], k.get("axis"), len(k["points"])] for k in c.scene.components()]})
        def back(cam):
            cmds.modelPanel(panel, e=True, camera=cam); V["cam"] = cam; cmds.modelEditor(panel, e=True, grid=False); cmds.refresh(force=True)
        def hover_case(tag, P, cam, close=None):
            back(cam); move(wpx(P)); c._refresh_views()
            h = s.hover; pts = list(s.overlay().scene_points)
            d = {"etape": tag, "frame": lf.frame.name, "outil": s.tool, "curseur_monde": list(P),
                 "hover": [round(v, 3) for v in h.pos] if h is not None else None,
                 "cursor_world": repr(getattr(s, "cursor_world", "absent")), "accroches_total": len(s._snaps()), "accroches_affichees": len(pts),
                 "affichees_3d": rnd([lf.to3d(tuple(q)) for q in pts])}
            step(d)
            shot_persp(tag, (-75, 70, 95), (-28, -38, 0), fit="scan_jerrycan")
            if close:
                cmds.xform("persp", ws=True, t=close[0], ro=close[1]); c._refresh_views(); cmds.refresh(force=True); b._shot(tag + "_proche")
        cam_x = V["cam"]
        c.select_tool(S.CIRCLE); cmds.select(clear=True); c._refresh_views()
        snaps("accroches_X_sans_selection")
        hover_case("1_X_curseur_loin", (18, 62, 40), cam_x)
        hover_case("2_X_curseur_pres_cercle", (18, 40, 0.6), cam_x, close=((45, 50, 28), (-14, 58, 0)))
        c.set_projection("+Z")
        cam_z = [x for x in cmds.ls("essai_face*", type="transform")][0]
        back(cam_z); c.select_tool(S.CIRCLE); cmds.select(clear=True); c._refresh_views()
        snaps("accroches_Z_sans_selection")
        hover_case("3_Z_curseur_loin", (-45, 55, 8.3), cam_z)
        hover_case("4_Z_curseur_pres_coin_rectangle", (1.3, 29.3, 8.3), cam_z, close=((-14, 36, 40), (-12, -22, 0)))
        cmds.select(clear=True)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
