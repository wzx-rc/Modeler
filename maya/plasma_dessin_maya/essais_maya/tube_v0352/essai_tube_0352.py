# Essai jetable 0.35.2 : anneau de jonction visible et editable, vide, undo redo, extension droite, segmentation.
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

        node = None; data_tube_last = None
        d = {"etape": "0_morceau_sur_la_barre"}
        try:
            n0 = names(); c.select_tool(S.TUBE_PATH); s.tube_last = None
            pts = [(-3.0 + 8.0 * i / 16, 44.2, 8.0) for i in range(17)]
            move(wpx(pts[0])); press(wpx(pts[0]))
            for q in pts[1:]: move(wpx(q))
            release(wpx(pts[-1])); d["message"] = s.message
            node = sorted(names() - n0)[0]; d["noeud"] = node; d["lu"] = tinfo(s.tube_last)
            cmds.select(node, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["message_edit"] = s.message; d["etat"] = etat()
            vue("0_edition")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        def cercle(d, x, facteur, **k):
            tp = TP(); cc = wpx(tp.at(x)[0]); R = [wpx(q) for q in tp.ring(x, 32)]
            far = max(R, key=lambda q: math.hypot(q[0] - cc[0], q[1] - cc[1])); d["rayon_px"] = round(math.hypot(far[0] - cc[0], far[1] - cc[1]), 1); d["avant"] = etat()
            cible = (cc[0] + facteur * (far[0] - cc[0]), cc[1] + facteur * (far[1] - cc[1]))
            geste(far, [(far[0] + (cible[0] - far[0]) * i / 12, far[1] + (cible[1] - far[1]) * i / 12) for i in range(1, 13)], d, **k)
        def ligne():
            tp = TP(); a, bb = tp.span(); return [[round(float(v), 2) for v in tp.at(a + (bb - a) * i / 8)[0]] for i in range(9)]
        def vues(tag):
            vue(tag); shotp(tag + "_3_4", (16, 52, 24), (-22, 28, 0), wire=False)

        d = {"etape": "1_debut_montant_fin_x_7_5"}
        try:
            h0 = dict(s._tube_handle_pos())["start"]; g = {}
            geste(wpx(h0), lpx([tuple(h0), (-5.6, 44.0, h0[2]), (-6.6, 42.9, h0[2]), (-6.7, 39.5, h0[2])], 20), g); d["debut"] = g["apres"]
            h0 = dict(s._tube_handle_pos())["end"]; g = {}
            geste(wpx(h0), lpx([tuple(h0), (7.5, 44.2, h0[2])], 10), g); d["fin"] = g["apres"]; vues("1_tube_de_depart")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "2_maj_extension_depuis_x_7_5"}
        try:
            tp = TP(); h0 = dict(s._tube_handle_pos())["end"]; ax = tp.at(tp.end)[1]; d["avant"] = etat(); d["axe_au_bout"] = [round(float(v), 2) for v in ax]
            geste(wpx(h0), lpx([tuple(h0), (10.5, 44.2, h0[2])], 15), d, shift=True); vues("2_extension_maj"); undo_redo(d)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "3_joint_glisse_le_long_du_tube"}
        try:
            hp = dict(s._tube_handle_pos()); d["poignees"] = [repr(k) for k in hp]; j = [k for k in hp if isinstance(k, tuple)][0]; h0 = hp[j]; d["avant"] = etat()
            geste(wpx(h0), lpx([tuple(h0), (5.0, 44.2, h0[2])], 12), d); vues("3_joint_glisse"); undo_redo(d)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "4_maj_cercle_du_joint"}
        try:
            cercle(d, TP().joints[0][0], 0.6, shift=True); vues("4_joint_rayon_reduit"); undo_redo(d)
            d["W"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; d["data"] = data_tube(node); data_tube_last = d["data"]
            cmds.select(clear=True); c._refresh_views(); shotc("4_apres_W"); shotp("4_apres_W_3_4", (16, 52, 24), (-22, 28, 0), wire=False)
            cmds.select(node, replace=True); c._refresh_views(); shotc("4_apres_W_selectionne"); shotp("4_apres_W_selectionne_3_4", (16, 52, 24), (-22, 28, 0), wire=False); cmds.select(clear=True)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "5_ctrl_segmentation"}
        try:
            cmds.select(node, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["avant"] = etat()
            a = wpx((2.0, 47.5, 8.0))
            g = {}; geste(a, [(a[0] + 10 * i, a[1]) for i in range(1, 11)], g, ctrl=True); undo_redo(g); d["droite_100_px"] = g; vue("5a_plus_autour")
            g = {}; geste(a, [(a[0], a[1] - 12 * i) for i in range(1, 11)], g, ctrl=True); undo_redo(g); d["bas_120_px"] = g; vue("5b_quads_plus_longs")
            d["W"] = bool(s.on_key(S.VALIDATE)); d["message_W"] = s.message; d["data"] = data_tube(node); data_tube_last = d["data"]
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "6_fill"}
        try:
            fill(node, d)
            for m in pmeshes():
                if m.split("|")[-1] in d["maillage"]: d["anneaux"] = rings(m, int((data_tube_last or {}).get("around") or 16))
            shotc("6a_maillage", wire=True); shotp("6b_maillage_3_4", (-11, 52, 26), (-20, -26, 0)); shotp("6c_maillage_bout_droit", (16, 52, 24), (-22, 28, 0))
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "7_vide_puis_ctrl_z_ctrl_y"}
        try:
            hide_all(); draw(); n0 = names(); c.select_tool(S.TUBE_PATH); s.tube_last = None; click(wpx((0.0, 44.2, 8.0)))
            node2 = sorted(names() - n0)[0]; cmds.select(node2, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["avant"] = etat(); d["ligne_avant"] = ligne()
            h0 = dict(s._tube_handle_pos())["end"]
            geste(wpx(h0), lpx([tuple(h0), (12.0, 44.1, h0[2]), (16.5, 49.0, h0[2])], 30), d); d["ligne_apres_geste"] = ligne(); vues("7a_vide")
            d["ctrl_z"] = key_ctrl(QtCore.Qt.Key_Z); d["message_ctrl_z"] = s.message; d["apres_ctrl_z"] = etat(); d["ligne_apres_ctrl_z"] = ligne()
            d["ecart_max_ctrl_z_cm"] = round(max(math.dist(p, q) for p, q in zip(d["ligne_avant"], d["ligne_apres_ctrl_z"])), 2); vue("7b_apres_ctrl_z")
            d["ctrl_y"] = key_ctrl(QtCore.Qt.Key_Y); d["message_ctrl_y"] = s.message; d["apres_ctrl_y"] = etat(); d["ligne_apres_ctrl_y"] = ligne()
            d["ecart_max_ctrl_y_cm"] = round(max(math.dist(p, q) for p, q in zip(d["ligne_apres_geste"], d["ligne_apres_ctrl_y"])), 2); vue("7c_apres_ctrl_y")
            s.on_key(S.CANCEL)
        except Exception:
            d["erreur"] = traceback.format_exc()
            try:
                if s.tube_edit is not None: s.on_key(S.CANCEL)
            except Exception: pass
        step(d)
        d = {"etape": "8_tube_court_maj_loin_x_20"}
        try:
            hide_all(); draw(); n0 = names(); c.select_tool(S.TUBE_PATH); s.tube_last = None
            pts = [(-1.0 + 3.0 * i / 12, 44.2, 8.0) for i in range(13)]
            move(wpx(pts[0])); press(wpx(pts[0]))
            for q in pts[1:]: move(wpx(q))
            release(wpx(pts[-1])); d["message"] = s.message
            node3 = sorted(names() - n0)[0]; cmds.select(node3, replace=True); d["edit_selected"] = bool(c.edit_selected()); d["avant"] = etat()
            h0 = dict(s._tube_handle_pos())["end"]
            geste(wpx(h0), lpx([tuple(h0), (20.0, 44.2, h0[2])], 24), d, shift=True); vues("8_tube_court_extension_loin"); undo_redo(d)
            s.on_key(S.CANCEL)
            d["on_move_pire_s_tous_gestes"] = round(max(TEMPS), 4); d["on_move_moyen_s"] = round(sum(TEMPS) / len(TEMPS), 4); d["mouvements_mesures"] = len(TEMPS)
        except Exception:
            d["erreur"] = traceback.format_exc()
            try:
                if s.tube_edit is not None: s.on_key(S.CANCEL)
            except Exception: pass
        step(d)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()

