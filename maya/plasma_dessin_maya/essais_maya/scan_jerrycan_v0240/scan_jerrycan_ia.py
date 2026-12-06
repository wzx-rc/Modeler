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

    def meshes():
        return {m: cmds.ls(m, uuid=True)[0] for m in cmds.ls(type="mesh", long=True, noIntermediate=True) if "plasma_" in m}
    def lines_info(names):
        comps = {k["name"]: k for k in c.scene.components()}
        short = {n.split("|")[-1] for n in names}
        return {n: {"type": k["type"], "role": (k.get("data") or {}).get("role"), "closed": k["closed"], "axis": k.get("axis"),
                    "n_points": len(k["points"]), "points": [[round(q, 3) for q in p] for p in k["points"]]}
                for n, k in comps.items() if n.split("|")[-1] in short}
    def arc(cx, cy, r, a0, a1, n=4):
        return [(round(cx + r * math.cos(math.radians(a0 + (a1 - a0) * k / n)), 3), round(cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / n)), 3)) for k in range(n + 1)]
    # Contour lu sur la carte de hauteur : bord de la zone plate, coins arrondis points par points
    # (le coin vif tombe hors du scan : impossible de le cliquer pour un Bevel point), sauf le coin G.
    G = (-15.75, 33.75)
    OUTLINE = [(-13.0, 1.0)] + arc(14, 4, 3, -90, 0) + arc(14.25, 41.5, 2.75, 0, 90) + [(12.5, 44.25), (5.5, 38.5), (-4.5, 38.5), G] + arc(-13, 3.75, 2.75, 180, 270)[:-1]
    MID = {"BR": arc(14, 4, 3, -90, 0)[2], "TR": arc(14.25, 41.5, 2.75, 0, 90)[2], "BL": arc(-13, 3.75, 2.75, 180, 270)[2], "G": (-15.42, 33.53)}
    ARMS = [[(6.1, 25.9), (14.5, 36.5), MID["TR"]], [(-5.0, 25.9), (-12.25, 32.5), MID["G"]],
            [(-5.0, 14.65), (-13.25, 3.75), MID["BL"]], [(6.1, 14.65), (14.5, 7.25), MID["BR"]]]
    out["plan_ia"] = {"contour": OUTLINE, "bras": ARMS, "cadre_guide": [(-5.0, 14.65), (6.1, 25.9)], "bevel_point": {"coin": G, "rayon_vise": 2.0, "retrait": 1.33}}

    def draw_side(tag):
        d = {"etape": tag + "_traits"}
        outline, m1 = poly(OUTLINE)
        d["contour"] = [outline, m1]
        # Bevel point sur le coin G (le seul coin vif qui est sur le scan).
        try:
            if s.pending is not None: s.on_key(S.CANCEL)
            c.select_tool(S.FILLET); s.set_segments(2)
            a = px(*G); b_ = px(G[0], G[1] - 1.33)
            move(*a); press(*a)
            d["bevel_apres_press"] = {"message": s.message, "pending": s.pending is not None, "gesture": (s.gesture or {}).get("mode")}
            for k in range(1, 9): move(a[0] + (b_[0] - a[0]) * k / 8, a[1] + (b_[1] - a[1]) * k / 8)
            release(*b_)
            d["bevel_message"] = s.message
            if s.pending is not None: s.on_key(S.VALIDATE)
        except Exception:
            d["bevel_erreur"] = traceback.format_exc()
        frame, m2 = rect(-5.0, 14.65, 6.1, 25.9, guide=True)
        arms = []; marms = []
        for pts in ARMS:
            g, msg = poly(pts, closed=False); arms += g; marms.append(msg)
        allz = outline + frame + arms
        d["cadre"] = [frame, m2]; d["bras"] = [arms, marms]
        d["stockes"] = lines_info(allz)
        out["etapes"].append(d); save(); cmds.refresh(force=True)
        return allz

    try:
        s.settings.grid_snap = False
        out["grille"] = "accrochage a la grille coupe (grid_snap False) pour poser les points lus sur la carte"
        front = draw_side("face")
        shot("ia_1_traits_face", wire=False)
        c.set_fill_support(0.6); c.set_fill_size(2.0)
        d = fill("face_fill", front)
        u0 = meshes()
        ur = {"etape": "undo_redo_juste_apres_fill", "avant": u0}
        try:
            cmds.undo(); ur["apres_undo"] = meshes(); ur["containers_apres_undo"] = cmds.ls("plasma_container_*", type="transform")
            cmds.redo(); ur["apres_redo"] = meshes(); ur["containers_apres_redo"] = cmds.ls("plasma_container_*", type="transform")
        except Exception:
            ur["erreur"] = traceback.format_exc()
        out["etapes"].append(ur); save(); log("undo/redo : %s" % json.dumps(ur)[:300])
        shot("ia_2_fill_face"); shot("ia_3_fill_3_4", persp=True); shot("ia_4_fill_seul_3_4", persp=True, hide_scan=True)
        # Dos : memes traits, projection -Z, vue de dos.
        if s.pending is not None: s.on_key(S.CANCEL)
        out["projection_dos"] = [c.set_projection("-Z"), s.message]
        cam2 = cmds.camera(orthographic=True, name="essai_dos")[0]
        cmds.xform(cam2, ws=True, t=(0.5, 22.75, -150), ro=(0, 180, 0))
        cmds.setAttr(cam2 + ".orthographicWidth", cmds.getAttr(cam + ".orthographicWidth"))
        cmds.modelPanel(panel, e=True, camera=cam2); cmds.setFocus(panel); cmds.refresh(force=True)
        side.update(z=-1.0, view=omui.M3dView.active3dView(), cam=cam2)
        back = draw_side("dos")
        shot("ia_5_traits_dos", wire=False)
        d2 = fill("dos_fill", back)
        shot("ia_6_fill_dos")
        # Raccord face / dos par-dessus le grand arrondi (bouton Thickness).
        ms = [cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in meshes()]
        k = {"etape": "raccord_face_dos", "maillages": ms}
        try:
            cmds.select(ms, replace=True)
            k["retour"] = repr(c.connect_selected(0)); k["message"] = s.message
            after = [m for m in cmds.ls(type="mesh", long=True, noIntermediate=True) if m.split("|")[1] != "scan_jerrycan"]
            k["apres"] = {m: stats(m) for m in after}
        except Exception:
            k["erreur"] = traceback.format_exc()
        cmds.select(clear=True)
        out["etapes"].append(k); save(); log("raccord : %s" % str(k.get("message", k.get("erreur")))[:300])
        shot("ia_7_raccord_3_4_dos", persp=True, back=True); shot("ia_8_raccord_seul_3_4_dos", persp=True, hide_scan=True, back=True)
        side.update(z=1.0)
        shot("ia_9_raccord_3_4_face", persp=True); shot("ia_10_raccord_seul_3_4_face", persp=True, hide_scan=True)
    except Exception:
        out["erreurs"].append(traceback.format_exc())
    try:
        c.deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
