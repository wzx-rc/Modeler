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

    def px(x, y):
        r = view.worldToView(om.MPoint(x, y, 9.0)); return float(r[0]), float(r[1])
    def ptr(x, y): return c._make_pointer(view, c._root_of(view), x, y)
    def move(x, y):
        c._moving, c._move_view = True, view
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
                hit = scan_fn.closestIntersection(om.MFloatPoint(p[0], p[1], 60.0), om.MFloatVector(0, 0, -1), om.MSpace.kWorld, 200.0, False)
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

    def shot(tag, wire=True, hide_scan=False, persp=False):
        try:
            if hide_scan: cmds.hide(scan)
            if persp:
                cmds.modelPanel(panel, e=True, camera="persp")
                cmds.xform("persp", ws=True, t=(55, 40, 75), ro=(-12, 36, 0))
                cmds.select(scan if not hide_scan else cmds.ls("PLASMA_lines")); cmds.viewFit("persp", f=0.85)
            cmds.select(clear=True)
            cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False)
            cmds.refresh(force=True)
            b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
        finally:
            cmds.modelEditor(panel, e=True, wireframeOnShaded=False)
            cmds.modelPanel(panel, e=True, camera=cam)
            if hide_scan: cmds.showHidden(scan)
            cmds.refresh(force=True)

    def meshes():
        return {m: cmds.ls(m, uuid=True)[0] for m in cmds.ls(type="mesh", long=True, noIntermediate=True) if "plasma_container" in m}
    def lines_info(names):
        comps = {k["name"]: k for k in c.scene.components()}
        return {n: {"type": comps[n]["type"], "role": (comps[n].get("data") or {}).get("role"), "closed": comps[n]["closed"],
                    "points": [[round(q, 3) for q in p] for p in comps[n]["points"]]} for n in names if n in comps}
    try:
        outline, m1 = poly([(-15, 2), (16, 2), (16, 43), (13, 43), (6, 38.5), (-5, 38.5), (-9, 37), (-15, 33)])
        frame, m2 = rect(-5.0, 14.65, 6.1, 25.9, guide=True)
        arms = []; marms = []
        for pts in ([(6.1, 25.9), (14.3, 36.3), (16, 43)], [(-5.0, 25.9), (-12.1, 32.4), (-15, 33)],
                    [(-5.0, 14.65), (-13.1, 4.1), (-15, 2)], [(6.1, 14.65), (14.5, 7.4), (16, 2)]):
            g, msg = poly(pts, closed=False); arms += g; marms.append(msg)
        allz = outline + frame + arms
        out["traits"] = {"contour": [outline, m1], "cadre_guide": [frame, m2], "bras": [arms, marms]}
        out["traits_stockes"] = lines_info(allz)
        save(); cmds.refresh(force=True)
        shot("b_traits_face", wire=False)
        # c
        fill("c_fill_support_0.6", allz, pre=lambda: c.set_fill_support(0.6))
        shot("c_fill_face"); shot("c_fill_3_4", persp=True); shot("c_fill_seul_3_4", persp=True, hide_scan=True)
        # d
        d = {"etape": "d_undo_redo", "avant": meshes()}
        try:
            cmds.undo(); d["apres_undo"] = meshes(); d["containers_apres_undo"] = cmds.ls("plasma_container_*", type="transform")
            cmds.redo(); d["apres_redo"] = meshes(); d["containers_apres_redo"] = cmds.ls("plasma_container_*", type="transform")
        except Exception:
            d["erreur"] = traceback.format_exc()
        out["etapes"].append(d); save(); log("d : %s" % json.dumps(d)[:200])
        # e
        conts = cmds.ls("plasma_container_*", type="transform", long=True)
        conts = [k for k in conts if not k.endswith("_mesh")]
        e = {"etape": "e_fill_size_2", "containers": conts, "avant": meshes()}
        try:
            c.set_fill_size(2.0)
            cmds.select(conts[0], replace=True)
            e["retour"] = repr(c.fill_selected(0, True)); e["message"] = s.message
            e["maillages"] = {m: dict(stats(m), uuid=u) for m, u in meshes().items()}
            e["etats"] = c.mesh_states()
        except Exception:
            e["erreur"] = traceback.format_exc()
        cmds.select(clear=True)
        out["etapes"].append(e); save(); log("e : %s" % str(e.get("message", e.get("erreur")))[:200])
        shot("e_fill_face"); shot("e_fill_3_4", persp=True); shot("e_fill_seul_3_4", persp=True, hide_scan=True)
        # f
        lone, ml = poly([(-10, 20), (-8, 22)], closed=False)
        f = {"etape": "f_fill_refuse", "trait": lone, "message_trait": ml, "containers_avant": cmds.ls("plasma_container_*", type="transform")}
        try:
            cmds.select([n for n in items() if n.split("|")[-1] in [x.split("|")[-1] for x in lone]], replace=True)
            f["selection"] = cmds.ls(selection=True, long=True)
            f["retour"] = repr(c.fill_selected(0, True)); f["message"] = s.message
            f["containers_apres"] = cmds.ls("plasma_container_*", type="transform")
            f["parent_du_trait"] = [cmds.listRelatives(n, parent=True, fullPath=True) for n in f["selection"]]
        except Exception:
            f["erreur"] = traceback.format_exc()
        cmds.select(clear=True)
        out["etapes"].append(f); save(); log("f : %s" % str(f.get("message", f.get("erreur")))[:200])
    except Exception:
        out["erreurs"].append(traceback.format_exc())
    try:
        c.deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
