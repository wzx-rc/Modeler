# Essai jetable 0.36.0 : bouton Assist (capture, rayons, sans cle, faux resultat).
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

        import shutil, maya.utils
        from plasma_dessin.core import assist as acore
        d = {"etape": "a_captures"}; CAP = {}
        try:
            d["ASSIST_FLIP"] = ctl.ASSIST_FLIP; d["vendor"] = acore.VENDOR; d["cle_dans_l_environnement"] = bool(os.environ.get("ANTHROPIC_API_KEY"))
            def capture(tag):
                view = omui.M3dView.active3dView(); V["view"] = view
                png, size, unproject, centre = c._assist_capture(view)
                with open(os.path.join(out_dir, "assist_capture_%s.png" % tag), "wb") as f: f.write(png)
                CAP[tag] = {"view": view, "size": size, "unproject": unproject, "centre": centre, "port": (view.portWidth(), view.portHeight())}
                d[tag] = {"taille": list(size), "port": [view.portWidth(), view.portHeight()], "octets": len(png), "centre": [round(v, 4) for v in centre], "contexte": c._assist_context(centre)}
            def rayons(tag):
                k = CAP[tag]; view = k["view"]; (w, h) = k["size"]; (pw, ph) = k["port"]; L = []
                for (u, v) in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, h // 2)]:
                    o, dd = k["unproject"](u, v); px = (u + 0.5) * pw / w; py = ph - (v + 0.5) * ph / h
                    P = om.MPoint(); D = om.MVector(); view.viewToWorld(int(round(px)), int(round(py)), P, D)
                    a = om.MVector(*dd).normal(); bb = om.MVector(D).normal()
                    ang = math.degrees(math.acos(max(-1.0, min(1.0, a * bb))))
                    r = om.MVector(o[0] - P.x, o[1] - P.y, o[2] - P.z); dist = (r - bb * (r * bb)).length()
                    L.append({"uv": [u, v], "px_py": [round(px, 2), round(py, 2)], "ecart_angle_deg": round(ang, 5), "distance_origine_au_rayon_maya_cm": round(dist, 5), "origine_unproject": [round(x, 3) for x in o], "origine_maya": [round(P.x, 3), round(P.y, 3), round(P.z, 3)]})
                # convention z : un point sur l'axe de la camera, au plan proche
                dag = view.getCamera(); fc = om.MFnCamera(dag); eye = fc.eyePoint(om.MSpace.kWorld); dirv = fc.viewDirection(om.MSpace.kWorld)
                m = view.modelViewMatrix() * view.projectionMatrix(); zz = {}
                for nm, dist in (("proche", fc.nearClippingPlane), ("loin", fc.farClippingPlane)):
                    q = om.MPoint(eye + dirv * dist) * m; zz[nm] = round(q.z / q.w, 5)
                return {"pixels": L, "z_ndc_plan_proche_et_loin": zz, "convention_opengl": abs(zz["proche"] + 1.0) < 1e-3 and abs(zz["loin"] - 1.0) < 1e-3}
            use(); capture("face"); d["rayons_face"] = rayons("face"); shotc("a_vue_face")
            cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=(16, 52, 24), ro=(-22, 28, 0)); cmds.modelEditor(panel, e=True, grid=False); c._refresh_views(); cmds.refresh(force=True)
            capture("3_4"); d["rayons_3_4"] = rayons("3_4"); b._shot("a_vue_3_4")
            use(); V["view"] = omui.M3dView.active3dView()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        def attendre(sec):
            t0 = time.time()
            while c._assist_job is not None and time.time() - t0 < sec:
                QtWidgets.QApplication.processEvents(); maya.utils.processIdleEvents(); time.sleep(0.05)
            return round(time.time() - t0, 2)
        def textes_palette():
            return [w.text() for w in pal.findChildren(QtWidgets.QLabel) if "ssist" in (w.text() or "")]

        d = {"etape": "c_sans_cle"}
        try:
            n0 = names(); d["retour"] = repr(c.assist("")); d["message_au_depart"] = s.message
            d["attente_s"] = attendre(40); d["job_fini"] = c._assist_job is None; d["message"] = s.message; d["palette"] = textes_palette()
            d["assist_session"] = repr(s.assist); d["composants_inchanges"] = names() == n0
            d["outil_actif"] = bool(c.active); d["maya_repond"] = cmds.about(version=True); shotc("c_sans_cle")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        step({"etape": "d_vraie_demande", "sautee": True, "raison": "pas de cle ANTHROPIC_API_KEY dans l'environnement"} if not os.environ.get("ANTHROPIC_API_KEY") else {"etape": "d_vraie_demande", "sautee": True, "raison": "non lancee par ce script"})

        def uv(tag, P):
            k = CAP[tag]; (w, h) = k["size"]; (pw, ph) = k["port"]; r = k["view"].worldToView(om.MPoint(*P))
            return (round(float(r[0]) * w / pw - 0.5, 1), round((ph - float(r[1])) * h / ph - 0.5, 1))
        def faux(props, d):
            k = CAP["face"]
            c._assist_job = {"t0": time.time(), "size": k["size"], "unproject": k["unproject"], "view": k["centre"], "result": (props, "test"), "error": None, "instruction": ""}
            c._assist_finish(); d["message"] = s.message
            a = s.assist; d["propositions"] = None if a is None else {"gardees": [{"label": it["label"], "why": it.get("why"), "lignes": [len(ln) for ln in it["lines"]]} for it in a["items"]], "ratees": a["failed"], "mots": a["words"]}
        d = {"etape": "e_faux_resultat"}
        try:
            use(); V["view"] = omui.M3dView.active3dView()
            t_uv = uv("face", (0.0, 44.2, 8.0)); cands = [(14.5, 43.6, 8.0), (15.5, 42.5, 8.0), (13.2, 44.5, 8.0), (16.5, 41.0, 8.0), (6.0, 37.6, 8.0), (-3.0, 36.5, 8.0)]
            d["pixel_tube"] = list(t_uv); d["essais_bevel_seul"] = []
            for P in cands:
                g = {"monde_xy": list(P[:2]), "pixel": list(uv("face", P))}
                faux([{"kind": "bevel", "px": [uv("face", P)], "closed": False, "why": "arrondi"}], g); g["lu"] = s.assist is not None
                if s.assist is not None: s.on_key(S.CANCEL); g["message_esc"] = s.message
                d["essais_bevel_seul"].append(g)
            bon = [g for g in d["essais_bevel_seul"] if g["lu"]]; b_uv = tuple((bon[0] if bon else d["essais_bevel_seul"][0])["pixel"]); d["pixel_bevel"] = list(b_uv)
            n0 = names()
            faux([{"kind": "tube", "px": [t_uv], "closed": False, "why": "poignée"}, {"kind": "bevel", "px": [b_uv], "closed": False, "why": "arrondi"}], d)
            d["composants_avant_W"] = len(names() - n0); move(wpx((0.0, 52.0, 8.0))); c._refresh_views(); shotc("e1_propositions"); shotp("e1_propositions_3_4", (16, 52, 24), (-22, 28, 0), wire=False)
            d["W"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; faits = sorted(names() - n0); d["faits"] = faits
            d["undo_name_juste_apres_W"] = cmds.undoInfo(q=True, undoName=True); cmds.undo(); c.scene.invalidate(); d["existent_apres_un_cmds_undo"] = [cmds.objExists(n) for n in faits]; d["composants_apres_un_cmds_undo"] = sorted(names() - n0); c._on_change(); c._refresh_views(); shotc("e2b_apres_un_undo")
            cmds.redo(); c.scene.invalidate(); d["existent_apres_redo"] = [cmds.objExists(n) for n in faits]; d["composants_apres_redo"] = sorted(names() - n0); c._on_change()
            cmds.select(clear=True); c._refresh_views(); shotc("e2_apres_W"); shotp("e2_apres_W_3_4", (16, 52, 24), (-22, 28, 0), wire=False)
            d["ctrl_z"] = key_ctrl(QtCore.Qt.Key_Z); d["message_ctrl_z"] = s.message; reste = sorted(names() - n0); d["reste_apres_un_ctrl_z"] = reste; d["tout_retire_d_un_coup"] = bool(faits) and not reste
            c._refresh_views(); shotc("e3_apres_ctrl_z")
            if reste:
                d["ctrl_z_2"] = key_ctrl(QtCore.Qt.Key_Z); d["reste_apres_deux_ctrl_z"] = sorted(names() - n0)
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
