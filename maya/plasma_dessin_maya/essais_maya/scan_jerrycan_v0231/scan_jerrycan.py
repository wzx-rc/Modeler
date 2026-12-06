# Essai jetable : retopo de la face avant du jerrycan avec PLASMA, traits choisis par l'IA.
import json, math, os, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui

MB = os.path.abspath(os.path.join(os.environ["PLASMA_ESSAI_APP"], "..", "scan_jerrycan", "scan_jerrycan.mb"))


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
        cmds.file(MB, open=True, force=True, prompt=False)
        scan = cmds.ls("scan_jerrycan", long=True)[0]
        panel = "modelPanel4"
        cam = cmds.camera(orthographic=True, name="essai_face")[0]
        cmds.xform(cam, ws=True, t=(0.5, 22.75, 150), ro=(0, 0, 0))
        cmds.modelPanel(panel, e=True, camera=cam)
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False)
        cmds.setFocus(panel)
        cmds.select(scan); cmds.viewFit(cam, f=0.9); cmds.select(clear=True); cmds.refresh(force=True)
        view = omui.M3dView.active3dView()
        c = ctl.get(); s = c.session
        if not c.active:
            c.activate()
        if c.plane_mode:
            c.set_plane_mode(False)
        out["source"] = c.set_source(scan) or s.message
        out["projection"] = c.set_projection("+Z")
        s.set_scan_fit(False)
        out["offset"] = c.scene.lifter.offset
        cmds.refresh(force=True)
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
    def rect(x0, y0, x1, y1): return shape(S.RECT, lambda: drag(px(x0, y0), px(x1, y1)))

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

    def fill(name, nodes, rings=0):
        cur = {n.split("|")[-1]: n for n in items()}
        nodes = [cur.get(n.split("|")[-1], n) for n in nodes]
        d = {"etape": name, "dessins": nodes, "containers_avant": cmds.ls("plasma_container_*", type="transform")}
        try:
            m0 = set(cmds.ls(type="mesh", long=True))
            cmds.select(nodes, replace=True)
            d["retour"] = repr(c.fill_selected(rings, True))
            d["message"] = s.message
            new = sorted(set(cmds.ls(type="mesh", long=True)) - m0)
            d["maillages"] = {m: stats(m) for m in new}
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

    try:
        # Les traits : contour de la face avant, bord exterieur du cadre en relief, carre central.
        outline, m1 = poly([(-15, 2), (16, 2), (16, 43), (13, 43), (6, 38.5), (-5, 38.5), (-9, 37), (-15, 33)])
        rim, m2 = rect(-6, 14, 7, 27)
        square, m3 = rect(-4, 16, 5, 25)
        out["traits"] = {"contour": [outline, m1], "cadre": [rim, m2], "carre": [square, m3]}
        out["contour_ferme"] = [k["closed"] for k in c.scene.components() if k["name"] in outline]
        comps = {k["name"]: k for k in c.scene.components()}
        out["traits_points"] = {n: {"type": comps[n]["type"], "points": [[round(q, 3) for q in p] for p in comps[n]["points"]],
                                    "z_scan": [round(p[2], 3) for p in (comps[n].get("points3") or [])]}
                                for n in outline + rim + square if n in comps}
        save()
        cmds.refresh(force=True)
        shot("retopo_1_traits", wire=False)
        fill("A_face_autour_du_cadre", outline + rim)
        fill("B_cadre_autour_du_carre", rim + square)
        fill("C_carre_central", square)
        shot("retopo_2_fill_face")
        shot("retopo_3_fill_3_4", persp=True)
        shot("retopo_4_fill_seul_3_4", persp=True, hide_scan=True)
        # Variante : 4 lignes guides le long des nervures en X, puis Fill refait sur la grande face.
        guides = []
        for a, b_ in (((-12, 32), (-6, 27)), ((14, 37), (7, 27)), ((-13, 4), (-6, 14)), ((14, 7), (7, 14))):
            g, msg = poly([a, b_], closed=False, guide=True)
            guides += g
        out["guides"] = guides
        fill("D_face_avec_4_guides", outline + rim + guides)
        shot("retopo_5_guides_face")
        shot("retopo_6_guides_seul_3_4", persp=True, hide_scan=True)
    except Exception:
        out["erreurs"].append(traceback.format_exc())
    try:
        c.deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
