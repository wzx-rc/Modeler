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

    try:
        s.settings.grid_snap = False
        banc = os.environ["PLASMA_BANC_JERRYCAN"]
        spec = importlib.util.spec_from_file_location("banc_jerrycan", banc)
        bj = importlib.util.module_from_spec(spec); spec.loader.exec_module(bj)
        LINES = bj.lines()
        out["traits_du_banc"] = [{"id": k["id"], "type": k["type"], "closed": k["closed"], "guide": bool((k.get("data") or {}).get("role")),
                                  "points": [list(p) for p in k["points"]]} for k in LINES]
        CONTOUR = [k for k in LINES if k["id"] == "contour"][0]["points"]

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

        front = draw_side("face")
        shot("b_traits_face", wire=False)
        c.set_fill_support(0.6)
        d = fill("b_face_fill", front)
        fm = [m for m in meshes() if "container_01" in m][0]
        P = pts_of(fm)
        ec = []
        for p in CONTOUR:
            ec.append(min(math.hypot(q.x - p[0], q.y - p[1]) for q in P))
        d["contour_dans_le_maillage"] = {"ecart_max": round(max(ec), 5), "ecarts": [round(e, 5) for e in ec]}
        save()
        shot("b_fill_face")
        if s.pending is not None: s.on_key(S.CANCEL)
        out["projection_dos"] = [c.set_projection("-Z"), s.message]
        cam2 = cmds.camera(orthographic=True, name="essai_dos")[0]
        cmds.xform(cam2, ws=True, t=(0.5, 22.75, -150), ro=(0, 180, 0))
        cmds.setAttr(cam2 + ".orthographicWidth", cmds.getAttr(cam + ".orthographicWidth"))
        cmds.modelPanel(panel, e=True, camera=cam2); cmds.setFocus(panel); cmds.refresh(force=True)
        side.update(z=-1.0, view=omui.M3dView.active3dView(), cam=cam2)
        back = draw_side("dos")
        d2 = fill("c_dos_fill", back)
        shot("c_fill_dos")
        # d / e : Thickness, puis undo / redo sans rien entre.
        ms = [cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in meshes()]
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

        k = thickness("d_thickness_rounding_4", 4)
        ur = {"etape": "e_undo_redo", "avant": {n: cmds.ls(n, uuid=True) for n in cmds.ls("plasma_assemblage_*", type="transform", long=True)},
              "undo_name": cmds.undoInfo(q=True, undoName=True)}
        try:
            cmds.undo()
            ur["apres_undo"] = {"assemblages": cmds.ls("plasma_assemblage_*", type="transform"), "maillages": list(meshes())}
            cmds.redo()
            ur["apres_redo"] = {n: cmds.ls(n, uuid=True) for n in cmds.ls("plasma_assemblage_*", type="transform", long=True)}
            ur["maillages_apres_redo"] = list(meshes())
        except Exception:
            ur["erreur"] = traceback.format_exc()
        out["etapes"].append(ur); save(); log("e : %s" % json.dumps(ur)[:400])
        side.update(z=1.0)
        asm = cmds.ls("plasma_assemblage_*", type="transform", long=True)
        if asm:
            a = asm[0]
            view_shot("g_3_4_face_scan", (60, 42, 80), (0.5, 22, 0), fit=[scan])
            view_shot("g_3_4_face_seul", (60, 42, 80), (0.5, 22, 0), fit=[a], hide_scan=True)
            view_shot("g_3_4_dos_seul", (60, 42, -80), (0.5, 22, 0), fit=[a], hide_scan=True)
            view_shot("g_flanc_droit", (150, 22.75, 0), (0, 22.75, 0), ortho=True, fit=[a], hide_scan=True)
            view_shot("g_flanc_droit_scan", (150, 22.75, 0), (0, 22.75, 0), ortho=True, fit=[a])
            view_shot("g_dessus", (0.5, 150, 0), (0.5, 0, 0), ortho=True, fit=[a], hide_scan=True)
            view_shot("g_dessus_scan", (0.5, 150, 0), (0.5, 0, 0), ortho=True, fit=[a])
            view_shot("g_coin_bas_droit", (34, -3, 30), (15.5, 3, 6), hide_scan=True)
            view_shot("g_coin_bas_droit_face", (15, 3, 150), (15, 3, 0), ortho=True, hide_scan=True, width=12)
            view_shot("g_coin_bas_droit_scan", (34, -3, 30), (15.5, 3, 6))
        # h : meme raccord, Rounding 0.
        h0 = {"etape": "h_retour", "undo_name": cmds.undoInfo(q=True, undoName=True)}
        try:
            cmds.undo(); h0["maillages_apres_undo"] = list(meshes()); h0["assemblages"] = cmds.ls("plasma_assemblage_*", type="transform")
        except Exception:
            h0["erreur"] = traceback.format_exc()
        out["etapes"].append(h0); save()
        if not h0.get("assemblages") and len(h0.get("maillages_apres_undo", [])) >= 2:
            ms = [cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in meshes()]
            k0 = thickness("h_thickness_rounding_0", 0)
            asm = cmds.ls("plasma_assemblage_*", type="transform", long=True)
            if asm:
                view_shot("h_flanc_droit_rounding_0", (150, 22.75, 0), (0, 22.75, 0), ortho=True, fit=[asm[0]], hide_scan=True)
                view_shot("h_coin_bas_droit_rounding_0", (34, -3, 30), (15.5, 3, 6), hide_scan=True)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        c.deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
