# Essai jetable 0.37.0 : edition des dessins (bevel, edition auto, clic sur la ligne, Maj du tube, Auto Path de Draw Curve).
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
        cam0 = set_cam("essai_poignee", (1.5, 41.0, 150), (0, 0, 0), 32); cmds.modelEditor(panel, e=True, grid=False)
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
            cs = [k.c for k in tp.cuts]; a, bb = tp.span()
            return {"coupes": len(tp.cuts), "longueur_lue": round(tp.length(), 3), "start": round(tp.start, 3), "end": round(tp.end, 3), "rayon": round(tp.radius(), 3), "closed": tp.closed,
                    "axe_debut": [round(float(v), 2) for v in tp.at(a)[1]], "axe_fin": [round(float(v), 2) for v in tp.at(bb)[1]], "bout_debut": [round(v, 2) for v in tp.at(a)[0]], "bout_fin": [round(v, 2) for v in tp.at(bb)[0]],
                    "x": [round(min(q[0] for q in cs), 2), round(max(q[0] for q in cs), 2)], "y": [round(min(q[1] for q in cs), 2), round(max(q[1] for q in cs), 2)]}
        def hide_all():
            for n in ((cmds.listRelatives("|PLASMA_lines", children=True, fullPath=True) or []) if cmds.objExists("|PLASMA_lines") else []):
                try: cmds.setAttr(n + ".visibility", False)
                except Exception: pass
            c._refresh_views()
        def draw():
            pal.step_buttons[0].click(); QtWidgets.QApplication.processEvents()
            if not c.active: c.activate()
            use()
        def fill(node, d):
            pal.step_buttons[1].click(); QtWidgets.QApplication.processEvents()
            m0 = set(pmeshes()); cmds.select(node, replace=True); d["fill_retour"] = repr(c.fill_selected(0, True)); d["fill_message"] = s.message
            d["maillage"] = {m.split("|")[-1]: mstats(m) for m in pmeshes() if m not in m0}
            cmds.select(clear=True)

        import time, math
        def rings(mesh, around=16):
            p = cmds.xform(mesh + ".vtx[*]", q=True, ws=True, t=True); P = [p[i:i + 3] for i in range(0, len(p), 3)]
            rr = []; ec = 0.0
            for i in range(0, len(P) - around + 1, around):
                R = P[i:i + around]; cx = [sum(q[k] for q in R) / around for k in range(3)]
                ds = [math.sqrt(sum((q[k] - cx[k]) ** 2 for k in range(3))) for q in R]
                rr.append(round(sum(ds) / around, 4)); ec = max(ec, max(ds) - min(ds))
            return {"sommets": len(P), "anneaux": len(rr), "rayon_min": min(rr), "rayon_max": max(rr), "ecart_max_dans_un_anneau": round(ec, 4), "rayons": rr}
        def fill2(node, d):
            fill(node, d)
            for m in pmeshes():
                if m.split("|")[-1] in d["maillage"]: d["anneaux"] = rings(m)
        def tirer(ref, pts, d):
            hp = dict(s._tube_handle_pos()); tp = s.tube_edit["tp"]
            a = wpx(hp[ref]); move(a); press(a); L = []
            for q in pts:
                px = wpx(q); t0 = time.perf_counter(); move(px); dt = time.perf_counter() - t0
                h = dict(s._tube_handle_pos())[ref]
                L.append({"cible": [round(v, 2) for v in q[:2]], "on_move_s": round(dt, 4), "anneau": [round(float(v), 2) for v in h], "start": round(tp.start, 3), "end": round(tp.end, 3), "lu": round(tp.length(), 3), "coupes": len(tp.cuts)})
            d["message_pendant"] = s.message
            release(wpx(pts[-1])); d["message"] = s.message; d["mouvements"] = L
            d["on_move_max_s"] = max(k["on_move_s"] for k in L); d["on_move_moyen_s"] = round(sum(k["on_move_s"] for k in L) / len(L), 4)
            d["apres"] = tinfo(tp)
        def chemin(wps, n):
            segs = [math.dist(wps[i], wps[i + 1]) for i in range(len(wps) - 1)]; tot = sum(segs); out_ = []
            for j in range(1, n + 1):
                t = tot * j / n; i = 0
                while i < len(segs) - 1 and t > segs[i]: t -= segs[i]; i += 1
                f = min(1.0, t / segs[i]); out_.append(tuple(wps[i][k] + (wps[i + 1][k] - wps[i][k]) * f for k in range(3)))
            return out_
        def tube_node():
            return [k for k in cmds.ls("*plasma_tube_path*", long=True, type="transform")]

        def key_ctrl(k):
            r = root(); got = {}
            for nm, t in (("override", QtCore.QEvent.ShortcutOverride), ("press", QtCore.QEvent.KeyPress), ("release", QtCore.QEvent.KeyRelease)):
                ev = QtGui.QKeyEvent(t, k, QtCore.Qt.ControlModifier)
                if nm == "override": ev.ignore()
                ret = QtWidgets.QApplication.sendEvent(r, ev); got[nm] = [bool(ret), bool(ev.isAccepted())]
            QtWidgets.QApplication.processEvents(); return got
        def TP(): return s.tube_edit["tp"]
        def etat():
            tp = TP(); a, bb = tp.span()
            return {"start": round(tp.start, 3), "end": round(tp.end, 3), "lu": round(tp.length(), 3), "coupes": len(tp.cuts), "rayon": round(tp.radius(), 3),
                    "joints": [[round(x, 3), round(f, 3)] for x, f in tp.joints], "start_scale": round(tp.start_scale, 3), "end_scale": round(tp.end_scale, 3),
                    "around": tp.around, "along": round(tp.along, 3),
                    "bout_debut": [round(float(v), 2) for v in tp.at(a)[0]], "bout_fin": [round(float(v), 2) for v in tp.at(bb)[0]], "axe_fin": [round(float(v), 2) for v in tp.at(bb)[1]]}
        TEMPS = []
        def geste(a_px, pts_px, d, **k):
            move(a_px, **k); d["sous_le_curseur"] = {"poignee": repr(s._tube_handle_under(ptr(a_px[0], a_px[1], **k))), "anneau": repr(s._tube_ring_under(ptr(a_px[0], a_px[1], **k)))}; press(a_px, **k); d["message_a_l_appui"] = s.message; d["prise"] = repr({kk: vv for kk, vv in (s.tube_edit.get("grab") or {}).items()}); L = []
            for px in pts_px:
                t0 = time.perf_counter(); move(px, **k); dt = time.perf_counter() - t0; TEMPS.append(dt)
                e = etat(); L.append({"px": [round(px[0]), round(px[1])], "on_move_s": round(dt, 4), "bout_debut": e["bout_debut"], "bout_fin": e["bout_fin"], "start": e["start"], "end": e["end"], "lu": e["lu"], "coupes": e["coupes"]})
            d["message_pendant"] = s.message
            release(pts_px[-1] if pts_px else a_px, **k); d["message"] = s.message; d["mouvements"] = L
            if L: d["on_move_max_s"] = max(q["on_move_s"] for q in L)
            d["apres"] = etat(); d["piles"] = [len(s.tube_edit["undo"]), len(s.tube_edit["redo"])]
        def lpx(wps, n): return [wpx(q) for q in chemin(wps, n)]
        def undo_redo(d):
            e0 = etat(); g = {"avant": e0}
            g["ctrl_z_touche"] = key_ctrl(QtCore.Qt.Key_Z); e1 = etat(); g["message_ctrl_z"] = s.message; g["ctrl_z_change"] = e1 != e0
            g["apres_ctrl_z"] = {k: e1[k] for k in ("start", "end", "joints", "start_scale", "end_scale", "around", "along", "lu")}
            g["ctrl_y_touche"] = key_ctrl(QtCore.Qt.Key_Y); e2 = etat(); g["message_ctrl_y"] = s.message
            if e2 != e0 and e2 == e1:
                g["ctrl_y_touche_sans_effet"] = True; g["redo_par_la_session"] = bool(s.on_key(S.REDO)); e2 = etat()
            g["ctrl_y_remet"] = e2 == e0
            if e2 != e0: g["apres_ctrl_y"] = e2
            d["undo_redo"] = g
        def vue(tag): move(wpx((0.0, 52.0, 8.0))); c._refresh_views(); shotc(tag)
        def data_tube(node):
            for n, v in node_data(node).items():
                if isinstance(v, dict) and isinstance(v.get("tube_path"), dict):
                    t = v["tube_path"]; r = {k: t.get(k) for k in t if k != "cuts"}; r["cuts"] = len(t["cuts"]); return r

        import maya.utils
        POS = {"anchor": (0.0, 0.0), "drag": (0.0, 0.0)}
        real_cmds = ctl.cmds
        class Proxy(object):
            def __getattr__(self, n): return getattr(real_cmds, n)
            def draggerContext(self, *a, **k):
                if k.get("q") or k.get("query"):
                    if k.get("anchorPoint"): return [POS["anchor"][0], POS["anchor"][1], 0.0]
                    if k.get("dragPoint"): return [POS["drag"][0], POS["drag"][1], 0.0]
                    if k.get("button"): return 1
                return real_cmds.draggerContext(*a, **k)
        ctl.cmds = Proxy()
        c._cursor_over_view = lambda: True
        def pump(n=6):
            for _ in range(n):
                QtWidgets.QApplication.processEvents(); maya.utils.processIdleEvents()
        def cpress(a): move(a); POS["anchor"] = a; POS["drag"] = a; c._ctx_press()
        def cdrag(a): POS["drag"] = a; c._ctx_drag()
        def crelease(a): POS["drag"] = a; c._ctx_release()
        def cclick(a): cpress(a); crelease(a); pump(2)
        def cglisse(a, z, n=8):
            cpress(a)
            for i in range(1, n + 1): cdrag((a[0] + (z[0] - a[0]) * i / n, a[1] + (z[1] - a[1]) * i / n))
            crelease(z); pump(2)
        def touche(k):
            r = root(); got = {}
            for nm, t in (("override", QtCore.QEvent.ShortcutOverride), ("press", QtCore.QEvent.KeyPress), ("release", QtCore.QEvent.KeyRelease)):
                ev = QtGui.QKeyEvent(t, k, QtCore.Qt.NoModifier)
                if nm == "override": ev.ignore()
                ret = QtWidgets.QApplication.sendEvent(r, ev); got[nm] = [bool(ret), bool(ev.isAccepted())]
            pump(2); return got
        def spx(pos):
            return qpx(pos)
        def st():
            p = s.pending
            return {"outil": s.tool, "pending": None if p is None else p.kind, "points": None if p is None else len(p.points), "editing": s.editing, "tube_edit": s.tube_edit is not None,
                    "poignees": None if p is None else len(p.grab_points()), "message": s.message, "actif": bool(c.active)}
        def uid(node): return cmds.ls(node, uuid=True)[0]
        def chemin_de(nid): return cmds.ls(nid, long=True)[0]
        def bforce(nid):
            for v in node_data(chemin_de(nid)).values():
                if isinstance(v, dict) and isinstance(v.get("bevel_path"), dict):
                    f = v["bevel_path"].get("force") or {}
                    return {"corners": [[round(float(x), 4) for x in cc] for cc in f.get("corners") or []], "radii": [round(float(r), 4) for r in f.get("radii") or []], "sections": json.dumps(f.get("sections"), sort_keys=True)}
            return None
        def shot_(tag):
            try:
                c._refresh_views(); cmds.refresh(force=True); b._shot(tag)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
        def raz():
            for _ in range(3):
                try:
                    if s.pending is not None or s.editing is not None or s.tube_edit is not None: s.on_key(S.CANCEL)
                except Exception: pass
            cmds.select(clear=True); pump(2)
        def persp():
            cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=(45, 40, 80), ro=(-10, 28, 0)); cmds.select("scan_jerrycan"); cmds.viewFit("persp", f=0.9); cmds.select(clear=True)
            cmds.modelEditor(panel, e=True, grid=False, wireframeOnShaded=False); cmds.setFocus(panel); cmds.refresh(force=True); V["view"] = omui.M3dView.active3dView(); V["cam"] = "persp"
        FACE = (0.0, 22.0, 8.3)

        IDS = {}
        d = {"etape": "a_bevel_edition"}
        try:
            persp(); c.select_tool(S.BEVEL_PATH); n0 = names(); node = None; d["clics"] = []
            for th in (45, 30, 60, 20, 70):
                for (cx, cz, r) in ((16.0, 6.3, 2.0), (15.5, 5.8, 2.5), (16.5, 6.8, 1.5)):
                    P = (cx + r * math.cos(math.radians(th)), 20.0, cz + r * math.sin(math.radians(th))); cclick(wpx(P)); new = sorted(names() - n0)
                    d["clics"].append({"monde": [round(v, 2) for v in P], "message": s.message[:90], "cree": bool(new)})
                    if new: node = new[0]; break
                if node: break
            if s.editing is None:
                d["premier_non_editable"] = {"noeud": node, "message": s.message}; shot_("a0_premier_bevel_non_editable")
                for P in ((-16.96, 15.63, 6.95), (17.4, 30.0, 7.7), (-16.9, 25.0, 7.0), (0.0, 1.2, 7.6)):
                    n1 = names(); cclick(wpx(P)); new = sorted(names() - n1)
                    d["clics"].append({"monde": [round(v, 2) for v in P], "message": s.message[:160], "cree": bool(new), "edition": s.editing is not None})
                    if new and s.editing is not None: node = new[0]; break
            d["noeud"] = node; nid = uid(node); IDS["bevel"] = nid; d["apres_creation"] = st(); d["edition_auto"] = s.editing == nid
            if s.pending is not None: d["refs"] = [repr(r) for r, _ in s.pending.grab_points()][:40]
            move(wpx(FACE)); shot_("a0_bevel_cree_edition_auto"); d["force_au_depart"] = {k: v for k, v in bforce(nid).items() if k != "sections"}
            def entrer(g):
                if s.editing != nid:
                    raz(); cmds.select(chemin_de(nid), replace=True); pump(); g["edition_par_selection"] = s.editing == nid
                    if s.editing != nid: g["edit_selected"] = bool(c.edit_selected()); pump(2)
                    cmds.select(clear=True)
                g["en_edition"] = s.editing == nid
            def essai(tag, garde, delta, fin):
                g = {"fin": fin}; f0 = bforce(nid); entrer(g)
                p = s.pending; pw, ph = V["view"].portWidth(), V["view"].portHeight(); pick = None
                for r, pos in p.grab_points():
                    if not garde(r): continue
                    q = spx(pos)
                    if 200 < q[0] < pw - 200 and 200 < q[1] < ph - 200: pick = (r, q); break
                g["poignee"] = repr(pick[0]); a = pick[1]; z = (a[0] + delta[0], a[1] + delta[1]); g["px"] = [round(a[0]), round(a[1]), round(z[0]), round(z[1])]
                pts0 = [tuple(q) for q in p.points]; sec0 = json.dumps(p.bevel_edit["sections"], sort_keys=True)
                cglisse(a, z); g["message_apres_glisser"] = s.message; p2 = s.pending
                g["en_edition_apres_glisser"] = s.editing == nid
                if p2 is not None:
                    g["points_bouges_en_edition"] = round(max(math.dist(u, w) for u, w in zip(pts0, p2.points)), 4) if len(pts0) == len(p2.points) else "nombre change"
                    g["sections_changees_en_edition"] = (json.dumps(p2.bevel_edit["sections"], sort_keys=True) != sec0) if p2.bevel_edit else None
                move(wpx(FACE)); shot_(tag + "_glisse")
                if fin == "W":
                    g["touche"] = touche(QtCore.Qt.Key_W)
                    if s.editing is not None: g["touche_sans_effet"] = True; g["on_key"] = bool(s.on_key(S.VALIDATE))
                elif fin == "Esc":
                    g["touche"] = touche(QtCore.Qt.Key_Escape)
                    if s.editing is not None: g["touche_sans_effet"] = True; g["on_key"] = bool(s.on_key(S.CANCEL))
                else:
                    cclick(wpx(FACE))
                g["message"] = s.message; g["etat"] = st(); f1 = bforce(nid)
                g["coins_avant_apres"] = [len(f0["corners"]), len(f1["corners"])]
                g["coin_deplace_max_cm"] = round(max(math.dist(u, w) for u, w in zip(f0["corners"], f1["corners"])), 4) if len(f0["corners"]) == len(f1["corners"]) else "nombre change"
                g["sections_changees"] = f1["sections"] != f0["sections"]; g["radii_changes"] = f1["radii"] != f0["radii"]
                g["donnees_changees"] = f1 != f0
                raz(); move(wpx(FACE)); shot_(tag + "_fin"); return g
            coin = lambda r: isinstance(r, int)
            bleu = lambda r: isinstance(r, tuple) and r[0] == "edge"
            for tag, garde, delta, fin in (("a1_coin_W", coin, (45, 30), "W"), ("a2_poignee_bleue_W", bleu, (18, 12), "W"), ("a3_coin_Echap", coin, (45, 30), "Esc"), ("a4_coin_clic_ailleurs", coin, (-45, -30), "clic"), ("a5_poignee_bleue_clic_ailleurs", bleu, (-18, -12), "clic")):
                try: d[tag] = essai(tag, garde, delta, fin)
                except Exception: d[tag] = {"erreur": traceback.format_exc()}; raz()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "d_tube_maj_vers_le_coude"}
        try:
            raz(); hide_all(); c.scene.invalidate(); draw(); use(); V["view"] = omui.M3dView.active3dView(); V["cam"] = cam0
            c.select_tool(S.TUBE_PATH); s.tube_last = None; n0 = names()
            pts = [(-3.0 + 8.0 * i / 16, 44.2, 8.0) for i in range(17)]
            cpress(wpx(pts[0]))
            for q in pts[1:]: cdrag(wpx(q))
            crelease(wpx(pts[-1])); pump(2); d["message_creation"] = s.message; node = sorted(names() - n0)[0]; d["edition_auto"] = s.tube_edit is not None
            if s.tube_edit is None: cmds.select(node, replace=True); pump(); d["edition_par_selection"] = s.tube_edit is not None
            if s.tube_edit is None: d["edit_selected"] = bool(c.edit_selected())
            cmds.select(clear=True); d["avant"] = etat(); h0 = dict(s._tube_handle_pos())["start"]
            geste(wpx(h0), lpx([tuple(h0), (-5.6, 44.0, h0[2]), (-6.6, 42.9, h0[2]), (-6.7, 39.5, h0[2])], 20), d, shift=True)
            tp = TP(); a, bb = tp.span(); d["ligne_centrale"] = [[round(float(v), 2) for v in tp.at(a + (bb - a) * i / 12)[0]] for i in range(13)]
            vue("d1_maj_vers_le_coude"); shotp("d1_maj_vers_le_coude_3_4", (-11, 52, 26), (-20, -26, 0), wire=False)
            d["W"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; d["etat_apres_W"] = st(); d["data"] = data_tube(node)
            raz(); c._refresh_views(); shotc("d2_apres_W"); shotp("d2_apres_W_3_4", (-11, 52, 26), (-20, -26, 0), wire=False)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "c2_outliner"}
        try:
            raz(); hide_all(); c.scene.invalidate(); draw(); persp(); c.select_tool(S.TRACE); n0 = names()
            for P in ((-6.0, 14.0, 8.3), (0.0, 17.0, 8.3), (6.0, 14.0, 8.3)): cclick(wpx(P))
            s.on_key(S.VALIDATE); node = sorted(names() - n0)[0]; pid = uid(node); d["apres_W"] = st()
            d["touche_echap"] = touche(QtCore.Qt.Key_Escape)
            if s.editing is not None: d["echap_sans_effet"] = True; s.on_key(S.CANCEL)
            pump(10); d["apres_echap"] = st()
            for nom, outil_maya in (("outil_plasma", None), ("outil_select", "selectSuperContext")):
                g = {}
                try:
                    if outil_maya:
                        real_cmds.setToolTo(outil_maya); pump(20); time.sleep(0.3); pump(10)
                    g["avant"] = {"ctx": real_cmds.currentCtx(), "page": getattr(pal, "_step", None), "etat": st()}
                    real_cmds.select(node, replace=True); L = []
                    for k in range(6):
                        pump(10); time.sleep(0.2); L.append({"en_edition": s.editing == pid, "message": s.message[:80], "actif": bool(c.active), "ctx": real_cmds.currentCtx()})
                    g["suivi"] = L; g["etat"] = st(); shot_("c2_outliner_" + nom)
                    real_cmds.select(clear=True); pump(10); g["apres_deselection"] = st()
                    if s.editing is not None or s.pending is not None: s.on_key(S.CANCEL); pump(5)
                except Exception: g["erreur"] = traceback.format_exc()
                d[nom] = g
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.cmds = real_cmds; del c._cursor_over_view
    except Exception:
        pass
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
