# Essai jetable : retopo de la face avant du jerrycan avec PLASMA, traits choisis par l'IA.
import json, math, os, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui

# MB = os.path.abspath(os.path.join(os.environ["PLASMA_ESSAI_APP"], "..", "scan_jerrycan", "scan_jerrycan.mb"))


def run(out_dir, log):
    import plasma_dessin
    import plasma_dessin.maya_tool.bench as b
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.core import session as S
    b._OUT[0] = out_dir
    out = {"version": plasma_dessin.__version__, "etapes": [], "erreurs": []}
    path = os.path.join(out_dir, "retopo.json")

    def save():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)

    try:
        cmds.file(new=True, force=True)
        panel = "modelPanel4"
        c = ctl.get(); s = c.session
        if not c.active:
            c.activate()
        node = c.import_scan_test()
        out["import"] = {"retour": node, "message": s.message, "scan_lifter": getattr(c.scene.lifter, "name", None),
                         "frame": c.scene.lifter.frame.name if c.scene.lifter.active else None}
        scan = cmds.ls("scan_jerrycan", long=True)[0]
        out["import"]["triangles"] = cmds.polyEvaluate(scan, triangle=True)
        out["import"]["faces"] = cmds.polyEvaluate(scan, face=True)
        out["import"]["bbox"] = [round(v, 3) for v in cmds.exactWorldBoundingBox(scan)]
        cam = cmds.camera(orthographic=True, name="essai_face")[0]
        cmds.xform(cam, ws=True, t=(0.5, 22.75, 150), ro=(0, 0, 0))
        cmds.modelPanel(panel, e=True, camera=cam)
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False)
        cmds.setFocus(panel)
        cmds.select(scan); cmds.viewFit(cam, f=0.9); cmds.select(clear=True); cmds.refresh(force=True)
        view = omui.M3dView.active3dView()
        if c.plane_mode:
            c.set_plane_mode(False)
        s.set_scan_fit(False)
        out["offset"] = c.scene.lifter.offset
        cmds.refresh(force=True)
        save()
    except Exception:
        out["erreurs"].append(traceback.format_exc()); save(); return

    side = {'z': 1.0, 'view': view, 'cam': cam}
    def px(x, y):
        r = side['view'].worldToView(om.MPoint(x, y, 9.0 * side['z'])); return float(r[0]), float(r[1])
    def ptr(x, y): return c._make_pointer(side['view'], c._root_of(side['view']), x, y)
    def move(x, y):
        c._moving, c._move_view = True, side['view']
        try: s.on_move(ptr(x, y))
        finally: c._moving = False
    def press(x, y): c.left_down = True; s.on_press(ptr(x, y))
    def release(x, y): s.on_release(ptr(x, y)); c.left_down = False; c._refresh_views(); c._notify()
    def click(a): move(*a); press(*a); release(*a)
    def drag(a, b_, n=12):
        move(*a); press(*a)
        for k in range(1, n + 1): move(a[0] + (b_[0] - a[0]) * k / n, a[1] + (b_[1] - a[1]) * k / n)
        release(*b_)
    def items(): return {t for t, _h in c.scene._items()}
    def shape(kind, fn, guide=False):
        b0 = items()
        if s.pending is not None: s.on_key(S.CANCEL)
        c.select_tool(kind); s.set_guide(guide); fn()
        if s.pending is not None: s.on_key(S.VALIDATE)
        s.set_guide(False)
        return sorted(items() - b0), s.message
    def poly(pts, closed=True, guide=False):
        def fn():
            for p in pts:
                hit = scan_fn.closestIntersection(om.MFloatPoint(p[0], p[1], 60.0 * side['z']), om.MFloatVector(0, 0, -side['z']), om.MSpace.kWorld, 200.0, False)
                n0 = len(s.pending.points) if s.pending is not None else 0
                click(px(*p))
                n1 = len(s.pending.points) if s.pending is not None else 0
                clicks.append({"point": list(p), "touche_le_scan": bool(hit and hit[2] >= 0), "z": round(hit[0].z, 3) if hit and hit[2] >= 0 else None,
                               "points_avant": n0, "points_apres": n1, "message": s.message})
            if closed: click(px(*pts[0]))
        return shape(S.TRACE, fn, guide)
    clicks = []
    out['clics'] = clicks
    def rect(x0, y0, x1, y1, guide=False): return shape(S.RECT, lambda: drag(px(x0, y0), px(x1, y1)), guide)

    sl = om.MSelectionList(); sl.add(scan)
    scan_fn = om.MFnMesh(sl.getDagPath(0))

    def stats(m):
        l2 = om.MSelectionList(); l2.add(m); fn = om.MFnMesh(l2.getDagPath(0))
        P = fn.getPoints(om.MSpace.kWorld)
        cn = [fn.polygonVertexCount(i) for i in range(fn.numPolygons)]
        mn, mx = 180.0, 0.0
        for f in range(fn.numPolygons):
            ids = list(fn.getPolygonVertices(f))
            for k in range(len(ids)):
                u = P[ids[k - 1]] - P[ids[k]]; w = P[ids[(k + 1) % len(ids)]] - P[ids[k]]
                if u.length() > 1e-9 and w.length() > 1e-9:
                    a = math.degrees(u.angle(w)); mn = min(mn, a); mx = max(mx, a)
        d = sorted((om.MPoint(scan_fn.getClosestPoint(p, om.MSpace.kWorld)[0]) - p).length() for p in P)
        bb = cmds.exactWorldBoundingBox(m)
        return {"faces": len(cn), "quads": cn.count(4), "tris": cn.count(3), "ngons": sum(1 for k in cn if k > 4),
                "sommets": fn.numVertices, "angle_min": round(mn, 1), "angle_max": round(mx, 1),
                "ecart_scan_median": round(d[len(d) // 2], 4), "ecart_scan_p95": round(d[int(len(d) * 0.95)], 4),
                "ecart_scan_max": round(d[-1], 4), "bbox": [round(v, 3) for v in bb]}

    def fill(name, nodes, rings=0, pre=None):
        cur = {n.split("|")[-1]: n for n in items()}
        nodes = [cur.get(n.split("|")[-1], n) for n in nodes]
        d = {"etape": name, "dessins": nodes, "containers_avant": cmds.ls("plasma_container_*", type="transform")}
        if pre: pre()
        try:
            m0 = set(cmds.ls(type="mesh", long=True))
            cmds.select(nodes, replace=True)
            d["retour"] = repr(c.fill_selected(rings, True))
            d["message"] = s.message
            new = sorted(set(cmds.ls(type="mesh", long=True)) - m0)
            allm = [m for m in cmds.ls(type="mesh", long=True, noIntermediate=True) if "plasma_container" in m]
            d["maillages"] = {m: dict(stats(m), uuid=cmds.ls(m, uuid=True)[0], nouveau=m in new) for m in allm}
            d["etats"] = c.mesh_states()
            d["containers_apres"] = cmds.ls("plasma_container_*", type="transform")
        except Exception:
            d["erreur"] = traceback.format_exc()
        cmds.select(clear=True)
        out["etapes"].append(d); save()
        log("%s : %s" % (name, str(d.get("message", d.get("erreur")))[:150]))
        return d

    def shot(tag, wire=True, hide_scan=False, persp=False, back=False):
        try:
            if hide_scan: cmds.hide(scan)
            if persp:
                cmds.modelPanel(panel, e=True, camera="persp")
                cmds.xform("persp", ws=True, t=(55, 40, -75) if back else (55, 40, 75), ro=(-12, 144, 0) if back else (-12, 36, 0))
                cmds.select(scan if not hide_scan else (cmds.ls("PLASMA_lines") + cmds.ls("plasma_assemblage_*", type="transform"))); cmds.viewFit("persp", f=0.85)
            cmds.select(clear=True)
            cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False)
            cmds.refresh(force=True)
            b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
        finally:
            cmds.modelEditor(panel, e=True, wireframeOnShaded=False)
            cmds.modelPanel(panel, e=True, camera=side['cam'])
            if hide_scan: cmds.showHidden(scan)
            cmds.refresh(force=True)

    import importlib.util, time
    def meshes():
        return {m: cmds.ls(m, uuid=True)[0] for m in cmds.ls(type="mesh", long=True, noIntermediate=True) if "plasma_" in m}
    def lines_info(names):
        short = {n.split("|")[-1] for n in names}
        return {n: {"type": k["type"], "role": (k.get("data") or {}).get("role"), "closed": k["closed"], "axis": k.get("axis"),
                    "n_points": len(k["points"]), "points": [[round(q, 3) for q in p] for p in k["points"]]}
                for n, k in ((k["name"], k) for k in c.scene.components()) if n.split("|")[-1] in short}
    def pts_of(m):
        l2 = om.MSelectionList(); l2.add(m); return om.MFnMesh(l2.getDagPath(0)).getPoints(om.MSpace.kWorld)
    def view_shot(tag, eye, look, ortho=False, fit=None, hide_scan=False, wire=True, width=None):
        cmds.undoInfo(stateWithoutFlush=False)
        try:
            cm = cmds.camera(orthographic=ortho, name="essai_vue")[0]
            cmds.viewPlace(cm, eye=eye, lookAt=look)
            if hide_scan: cmds.hide(scan)
            cmds.modelPanel(panel, e=True, camera=cm)
            if fit:
                cmds.select(fit); cmds.viewFit(cm, f=0.85); cmds.select(clear=True)
            if width: cmds.setAttr(cm + ".orthographicWidth", width)
            cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False)
            cmds.refresh(force=True); b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
        finally:
            cmds.modelEditor(panel, e=True, wireframeOnShaded=False)
            cmds.modelPanel(panel, e=True, camera=side['cam'])
            if hide_scan: cmds.showHidden(scan)
            try: cmds.delete(cm)
            except Exception: pass
            cmds.refresh(force=True)
            cmds.undoInfo(stateWithoutFlush=True)

    def step(d):
        out["etapes"].append(d); save(); log("%s : %s" % (d["etape"], str(d.get("message", d.get("erreur", "")))[:300]))
    def bp_nodes():
        return {n: cmds.ls(n, uuid=True)[0] for n in cmds.ls("plasma_bevel_path_*", type="transform", long=True)}
    def far_stats(m, n=8):
        P = pts_of(m); rows = []
        for q in P:
            cp = om.MPoint(scan_fn.getClosestPoint(q, om.MSpace.kWorld)[0]); rows.append(((cp - q).length(), q.x, q.y, q.z))
        rows.sort()
        return {"sommets": len(rows), "mediane": round(rows[len(rows) // 2][0], 4), "p95": round(rows[int(len(rows) * 0.95)][0], 4),
                "max": round(rows[-1][0], 4), "min": round(rows[0][0], 4), "pires": [[round(v, 3) for v in r] for r in rows[-n:][::-1]],
                "au_dessus_de_0.2": sum(1 for r in rows if r[0] > 0.2)}
    try:
        from plasma_dessin.core.session import Pointer
        s.settings.grid_snap = False
        # b : un clic sur l'arrondi du flanc gauche
        d = {"etape": "b_clic_bevel_path"}
        try:
            d["select_tool"] = repr(c.select_tool("bevel_path")); d["outil"] = s.tool
            ev = Pointer((0.0, 0.0), (0.0, 0.0), lambda q: None, ray=((-16.5, 20.0, 60.0), (0.0, 0.0, -1.0)))
            t0 = time.perf_counter(); s.on_press(ev); s.on_release(ev); d["secondes"] = round(time.perf_counter() - t0, 2)
            d["message"] = s.message; d["noeuds"] = bp_nodes()
            d["composants"] = [{"name": k["name"], "type": k["type"], "closed": k["closed"], "n_points": len(k["points"])} for k in c.scene.components()]
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # c : undo / redo
        d = {"etape": "c_undo_redo", "avant": bp_nodes(), "undo_name": cmds.undoInfo(q=True, undoName=True)}
        try:
            cmds.undo(); d["apres_undo"] = bp_nodes(); cmds.redo(); d["apres_redo"] = bp_nodes()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        cmds.refresh(force=True)
        view_shot("g_1_bevel_path_avant_fill", (-60, 42, 80), (0.5, 22, 0), fit=[scan], wire=False)
        # d : Fill du Bevel Path seul
        d = {"etape": "d_fill_bevel_path"}
        try:
            node = list(bp_nodes())[0]
            m0 = set(cmds.ls(type="mesh", long=True, noIntermediate=True))
            c.set_join_rounding(4); cmds.select(node, replace=True)
            t0 = time.perf_counter(); d["retour"] = repr(c.fill_selected()); d["secondes"] = round(time.perf_counter() - t0, 2)
            d["message"] = s.message
            new = sorted(set(cmds.ls(type="mesh", long=True, noIntermediate=True)) - m0)
            d["maillages"] = {m: stats(m) for m in new}
            d["e_distance_au_scan"] = {m: far_stats(m) for m in new}
            d["containers"] = cmds.ls("plasma_container_*", type="transform")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        bpm = [cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in (d.get("maillages") or {})]
        cmds.undoInfo(stateWithoutFlush=False); cmds.select(clear=True); cmds.undoInfo(stateWithoutFlush=True)
        view_shot("g_2_bevel_path_apres_fill", (-60, 42, 80), (0.5, 22, 0), fit=[scan])
        if bpm:
            view_shot("g_2b_bevel_path_seul", (-60, 42, 80), (0.5, 22, 0), fit=bpm, hide_scan=True)
        view_shot("g_3_coin_bas_gauche", (-34, -3, 30), (-14.5, 3, 6))
        view_shot("g_3b_coin_bas_gauche_seul", (-34, -3, 30), (-14.5, 3, 6), hide_scan=True)
        view_shot("g_4_dessus_haut", (0.5, 150, 0), (0.5, 0, 0), ortho=True, fit=[scan])
        view_shot("g_4b_haut_3_4", (-30, 75, 45), (0, 40, 0))
        view_shot("g_4c_haut_3_4_seul", (-30, 75, 45), (0, 40, 0), hide_scan=True)
        # f : un glisse
        d = {"etape": "f_glisse", "avant": bp_nodes()}
        try:
            c.select_tool("bevel_path"); d["outil"] = s.tool
            def P(y): return Pointer((0.0, 0.0), (0.0, 0.0), lambda q: None, ray=((-16.5, float(y), 60.0), (0.0, 0.0, -1.0)))
            t0 = time.perf_counter(); s.on_press(P(8))
            for y in (10, 14, 18, 22, 26, 30): s.on_move(P(y))
            s.on_release(P(30)); d["secondes"] = round(time.perf_counter() - t0, 2)
            d["message"] = s.message; d["apres"] = bp_nodes()
            d["composants"] = [{"name": k["name"], "type": k["type"], "closed": k["closed"], "n_points": len(k["points"])} for k in c.scene.components()]
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        cmds.refresh(force=True)
        view_shot("g_5_glisse", (-60, 42, 80), (0.5, 22, 0), fit=[scan], wire=False)
        # palette
        try:
            from PySide6 import QtWidgets
            from plasma_dessin.maya_tool import palette as pal
            name = getattr(pal.Palette, "OBJECT_NAME", None) if hasattr(pal, "Palette") else None
            ws = [w for w in QtWidgets.QApplication.allWidgets() if w.objectName() in (name, "plasmaRoot")]
            out["palette"] = {"objet": name, "trouves": [w.objectName() + " %dx%d visible=%s" % (w.width(), w.height(), w.isVisible()) for w in ws]}
            for w in ws:
                if w.objectName() == "plasmaRoot" or len(ws) == 1:
                    w.grab().save(os.path.join(out_dir, "g_6_palette.png")); break
        except Exception:
            out["erreurs"].append(traceback.format_exc())
        save()
        # h : face + dos + Thickness Rounding 4 (comme l'essai 0.25.0)
        if s.pending is not None: s.on_key(S.CANCEL)
        banc = os.environ["PLASMA_BANC_JERRYCAN"]
        spec = importlib.util.spec_from_file_location("banc_jerrycan", banc)
        bj = importlib.util.module_from_spec(spec); spec.loader.exec_module(bj)
        LINES = bj.lines()
        def draw_side(tag):
            d = {"etape": tag + "_traits", "messages": {}}
            names = []
            for k in LINES:
                pts = [tuple(p) for p in k["points"]]
                if k["type"] == "rect":
                    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
                    n, msg = rect(min(xs), min(ys), max(xs), max(ys), guide=bool((k.get("data") or {}).get("role")))
                else:
                    n, msg = poly(pts, closed=k["closed"], guide=bool((k.get("data") or {}).get("role")))
                d["messages"][k["id"]] = [n, msg]; names += n
            d["stockes"] = lines_info(names)
            out["etapes"].append(d); save(); cmds.refresh(force=True)
            return names


        front = draw_side("h_face")
        c.set_fill_support(0.6)
        d1 = fill("h_face_fill", front)
        out["projection_dos"] = [c.set_projection("-Z"), s.message]
        cam2 = cmds.camera(orthographic=True, name="essai_dos")[0]
        cmds.xform(cam2, ws=True, t=(0.5, 22.75, -150), ro=(0, 180, 0))
        cmds.setAttr(cam2 + ".orthographicWidth", cmds.getAttr(cam + ".orthographicWidth"))
        cmds.modelPanel(panel, e=True, camera=cam2); cmds.setFocus(panel); cmds.refresh(force=True)
        side.update(z=-1.0, view=omui.M3dView.active3dView(), cam=cam2)
        back = draw_side("h_dos")
        d2 = fill("h_dos_fill", back)
        ms = [cmds.listRelatives(m, parent=True, fullPath=True)[0] for dd in (d1, d2) for m, st in (dd.get("maillages") or {}).items() if st.get("nouveau")]
        known = set()
        for m in ms:
            for q in pts_of(m): known.add((round(q.x, 3), round(q.y, 3), round(q.z, 3)))
        def band_stats(node):
            P = pts_of(node)
            rows = []
            for q in P:
                if (round(q.x, 3), round(q.y, 3), round(q.z, 3)) in known: continue
                cp = om.MPoint(scan_fn.getClosestPoint(q, om.MSpace.kWorld)[0])
                rows.append(((cp - q).length(), q.x, q.y, q.z))
            rows.sort()
            if not rows: return {"sommets_bande": 0}
            return {"sommets_bande": len(rows), "mediane": round(rows[len(rows) // 2][0], 4), "p95": round(rows[int(len(rows) * 0.95)][0], 4),
                    "max": round(rows[-1][0], 4), "pires": [[round(v, 3) for v in r] for r in rows[-8:][::-1]],
                    "au_dessus_de_0.2": sum(1 for r in rows if r[0] > 0.2)}

        def thickness(tag, rounding):
            k = {"etape": tag, "maillages": ms, "rounding": rounding}
            try:
                c.set_join_rounding(rounding)
                cmds.select(ms, replace=True)
                t0 = time.perf_counter()
                r = c.connect_selected(0)
                k["secondes"] = round(time.perf_counter() - t0, 2)
                k["retour"] = repr(r); k["message"] = s.message
                node = cmds.ls("plasma_assemblage_*", type="transform", long=True)
                k["noeuds"] = node
                if node:
                    k["stats"] = stats(node[0]); k["bande"] = band_stats(node[0])
            except Exception:
                k["erreur"] = traceback.format_exc()
            out["etapes"].append(k); save(); log("%s : %s" % (tag, str(k.get("message", k.get("erreur")))[:300]))
            return k


        k = thickness("h_thickness_rounding_4", 4)
        asm = cmds.ls("plasma_assemblage_*", type="transform", long=True)
        if asm:
            view_shot("h_3_4_face_seul", (60, 42, 80), (0.5, 22, 0), fit=[asm[0]], hide_scan=True)
            view_shot("h_dessus", (0.5, 150, 0), (0.5, 0, 0), ortho=True, fit=[asm[0]], hide_scan=True)
            view_shot("h_haut_3_4", (-30, 75, 45), (0, 40, 0), hide_scan=True)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        c.deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
