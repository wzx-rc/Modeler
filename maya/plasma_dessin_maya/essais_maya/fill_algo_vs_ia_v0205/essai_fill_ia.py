# Essai jetable (Maya de test) : Fill sur des contours varies, sur le sol.
import json, math, os, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui


def run(out_dir, log):
    import plasma_dessin
    import plasma_dessin.maya_tool.bench as b
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.core import session as S

    b._OUT[0] = out_dir
    out = {"version": plasma_dessin.__version__, "cas": [], "erreurs": []}
    path = os.path.join(out_dir, "algo_contre_ia%s.json" % ("_bis" if os.environ.get("PLASMA_ESSAI_ONLY") else ""))

    def save():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)

    c = ctl.get()
    s = c.session
    try:
        for n in cmds.ls(type="mesh", long=True) or []:      # scene vide : on travaille sur le sol
            cmds.hide(cmds.listRelatives(n, parent=True, fullPath=True))
        if not c.active:
            c.activate()
        try:
            if c.plane_mode:
                c.set_plane_mode(False)
        except Exception:
            pass
        c.clear_source()
        c.set_projection("+Y")
        s.set_scan_fit(False)
    except Exception:
        out["erreurs"].append(traceback.format_exc())
        save()
        return

    state = {}

    def frame(cx, size):
        tmp = cmds.polyPlane(w=size, h=size, sx=1, sy=1, name="essai_cadre_tmp")[0]
        cmds.move(cx, 0, 0, tmp)
        cmds.select(tmp); cmds.viewFit(); cmds.delete(tmp); cmds.select(clear=True); cmds.refresh(force=True)
        state["view"] = omui.M3dView.active3dView()
        state["cx"], state["size"] = cx, size

    def px(x, z):
        r = state["view"].worldToView(om.MPoint(x, 0.0, z))
        return float(r[0]), float(r[1])

    def pointer(x, y):
        v = state["view"]
        return c._make_pointer(v, c._root_of(v), x, y)

    def move(x, y):
        c._moving, c._move_view = True, state["view"]
        try:
            s.on_move(pointer(x, y))
        finally:
            c._moving = False

    def press(x, y):
        c.left_down = True
        s.on_press(pointer(x, y))

    def release(x, y):
        s.on_release(pointer(x, y))
        c.left_down = False
        c._refresh_views()
        c._notify()

    def click(a):
        move(*a); press(*a); release(*a)

    def drag(a, b_, steps=12):
        move(*a); press(*a)
        for k in range(1, steps + 1):
            move(a[0] + (b_[0] - a[0]) * k / steps, a[1] + (b_[1] - a[1]) * k / steps)
        release(*b_)

    def items():
        return {t for t, _h in c.scene._items()}

    def validate():
        ok = s.on_key(S.VALIDATE) if s.pending is not None else None
        return ok, s.message

    def shape(kind, fn):
        before = items()
        if s.pending is not None:
            s.on_key(S.CANCEL)
        c.select_tool(kind)
        fn()
        cmds.refresh(force=True)
        ok, msg = validate()
        return sorted(items() - before), msg

    def rect(x0, z0, x1, z1):
        return shape(S.RECT, lambda: drag(px(x0, z0), px(x1, z1)))

    def circle(x, z, r):
        def fn():
            s.set_circle_from("center")
            drag(px(x, z), px(x + r, z))
        return shape(S.CIRCLE, fn)

    def polyline(pts):
        def fn():
            for p in pts:
                click(px(*p))
            click(px(*pts[0]))          # ferme sur le premier point
        return shape(S.TRACE, fn)

    notes_classic = []
    def classic(pts):
        def fn():
            for p in pts:
                click(px(*p))
            click(px(*pts[0]))          # ferme
            notes_classic.append("apres fermeture : %d points, ferme=%s, %s" % (len(s.classic.c.points), s.classic.c.closed, s.message))
            s.on_key(S.VALIDATE)
            notes_classic.append("apres validation : %s" % s.message)
        return shape(S.CLASSIC, fn)

    def shoelace(pts):
        a = 0.0
        for i in range(len(pts)):
            x0, z0 = pts[i]; x1, z1 = pts[(i + 1) % len(pts)]
            a += x0 * z1 - x1 * z0
        return abs(a) / 2.0

    def mesh_stats(m):
        sl = om.MSelectionList(); sl.add(m)
        fn = om.MFnMesh(sl.getDagPath(0))
        counts = [fn.polygonVertexCount(i) for i in range(fn.numPolygons)]
        area = cmds.polyEvaluate(m, worldArea=True)
        info = cmds.polyInfo(m, nonManifoldEdges=True) or []
        border = 0
        it = om.MItMeshEdge(sl.getDagPath(0))
        while not it.isDone():
            if it.onBoundary():
                border += 1
            it.next()
        return {"faces": len(counts), "quads": counts.count(4), "tris": counts.count(3),
                "ngons": sum(1 for k in counts if k > 4), "sommets": fn.numVertices,
                "aire": round(float(area), 3), "aretes_de_bord": border, "non_manifold": len(info)}

    import ia_fill
    def quality(m):
        sl = om.MSelectionList(); sl.add(m)
        fn = om.MFnMesh(sl.getDagPath(0))
        P = fn.getPoints(om.MSpace.kWorld)
        mn, mx, bad = 180.0, 0.0, 0
        for f in range(fn.numPolygons):
            ids = list(fn.getPolygonVertices(f))
            sg = []
            for k in range(len(ids)):
                p0, p1, p2 = P[ids[k - 1]], P[ids[k]], P[ids[(k + 1) % len(ids)]]
                u = (p0.x - p1.x, p0.z - p1.z); w = (p2.x - p1.x, p2.z - p1.z)
                lu = math.hypot(*u); lw = math.hypot(*w)
                if lu < 1e-9 or lw < 1e-9:
                    continue
                ang = math.degrees(math.acos(max(-1.0, min(1.0, (u[0] * w[0] + u[1] * w[1]) / (lu * lw)))))
                mn = min(mn, ang); mx = max(mx, ang)
                sg.append(u[0] * w[1] - u[1] * w[0] > 0)
            if len(set(sg)) > 1:
                bad += 1
        return {"angle_min": round(mn, 1), "angle_max": round(mx, 1), "quads_non_convexes": bad}

    def make_ia(name, v, q):
        fn = om.MFnMesh()
        pts = [om.MPoint(x, 0.0, z) for x, z in v]
        obj = fn.create(pts, [4] * len(q), [i for f in q for i in f])
        tr = om.MFnDagNode(obj).fullPathName()
        tr = cmds.rename(tr, "ia_%s" % name)
        cmds.sets(tr, e=True, forceElement="initialShadingGroup")
        return cmds.ls(tr, long=True)[0]

    def wire_shot(tag, wire=True):
        panel = "modelPanel4"
        for p in cmds.getPanel(visiblePanels=True) or []:
            if cmds.getPanel(typeOf=p) == "modelPanel" and "persp" in cmds.modelPanel(p, q=True, camera=True):
                panel = p
        cam0 = cmds.modelPanel(panel, q=True, camera=True)
        cmds.modelPanel(panel, e=True, camera="top")
        tmp = cmds.polyPlane(w=state["size"], h=state["size"] * 0.56, sx=1, sy=1, name="essai_cadre_tmp")[0]
        cmds.move(state["cx"], 0, 0, tmp)
        cmds.select(tmp); cmds.viewFit("top", f=0.95); cmds.delete(tmp)
        cmds.select(clear=True)
        cmds.modelEditor(panel, e=True, wireframeOnShaded=wire, grid=False)
        cmds.refresh(force=True)
        b._shot(tag)
        cmds.modelEditor(panel, e=True, wireframeOnShaded=False, grid=True)
        cmds.modelPanel(panel, e=True, camera=cam0)
        cmds.refresh(force=True)

    def dump(m):
        sl = om.MSelectionList(); sl.add(m)
        fn = om.MFnMesh(sl.getDagPath(0))
        P = fn.getPoints(om.MSpace.kWorld)
        return {"v": [[round(p.x, 4), round(p.z, 4)] for p in P],
                "f": [list(fn.getPolygonVertices(i)) for i in range(fn.numPolygons)]}

    only = [t for t in os.environ.get('PLASMA_ESSAI_ONLY', '').split(',') if t]
    def case(name, cx, size, build, ia, expected_area=None, rings=0):
        d = {"cas": name}
        if only and not any(name.startswith(t) for t in only):
            return
        try:
            frame(cx, size)
            made, notes = build()
            d["dessins"] = made
            d["messages_dessin"] = notes
            comps = {k["name"]: k for k in c.scene.components()}
            outl = [[(float(p[0]), float(p[1])) for p in comps[m]["points"]] for m in made if m in comps]
            d["contours"] = [{"type": comps[m]["type"], "points": len(comps[m]["points"]),
                              "aire": round(shoelace(comps[m]["points"]), 3)} for m in made if m in comps]
            d["contours_points"] = outl
            wire_shot("%s_a_dessin" % name, False)
            m0 = set(cmds.ls(type="mesh", long=True) or [])
            if made:
                cmds.select(made, replace=True)
                r = c.fill_selected(rings, True)
                d["retour"] = repr(r)
            d["message_algo"] = s.message
            new = sorted(set(cmds.ls(type="mesh", long=True) or []) - m0)
            d["algo"] = [dict(mesh_stats(m), **quality(m)) for m in new]
            d["algo_maillage"] = [dump(m) for m in new]
            if expected_area is not None:
                d["aire_attendue"] = round(expected_area, 3)
            wire_shot("%s_b_algo" % name)
            for m in new:
                cmds.hide(cmds.listRelatives(m, parent=True, fullPath=True))
            try:
                v, q, st = ia(outl)
                d["ia_hors_maya"] = st
                im = make_ia(name, v, q)
                d["ia"] = dict(mesh_stats(im), **quality(im))
                d["ia_maillage"] = dump(im)
            except Exception:
                d["erreur_ia"] = traceback.format_exc()
            wire_shot("%s_c_ia" % name)
        except Exception:
            d["erreur"] = traceback.format_exc()
        out["cas"].append(d)
        save()
        log("fill %s : %s" % (name, str(d.get("message_algo", d.get("erreur", "")))[:120]))

    # 1. rectangle avec un coin arrondi au Bevel point
    def c1():
        made, msg = rect(-14, -10, 14, 10)
        notes = [msg]
        try:
            c.select_tool(S.FILLET)
            x, y = px(-14, -10)
            move(x, y); press(x, y)
            tx, ty = px(-8, -4)
            for k in range(1, 9):
                move(x + (tx - x) * k / 8, y + (ty - y) * k / 8)
            release(tx, ty)
            cmds.refresh(force=True)
            notes.append("bevel point : " + s.message)
            comp = [cc for cc in c.scene.components() if cc["type"] == "rect"]
            notes.append("points du rectangle : %d" % len(comp[-1]["points"]) if comp else "pas de rectangle")
        except Exception:
            notes.append("bevel point ERREUR " + traceback.format_exc())
        return made, notes
    case("1_rect_bevel", 0, 50, c1, lambda o: ia_fill.rect_bevel(pts=o[0]), expected_area=28 * 20)

    # 2. etoile a 5 branches (polyligne fermee, 10 points)
    star = []
    for i in range(10):
        a = math.pi / 2 + i * math.pi / 5
        r = 14 if i % 2 == 0 else 6
        star.append((100 + r * math.cos(a), -r * math.sin(a)))
    def c2():
        made, msg = polyline(star)
        return made, [msg]
    case("2_etoile", 100, 50, c2, lambda o: ia_fill.star(rings=1, pts=o[0]), expected_area=shoelace(star))

    # 3. grand contour tordu (Classic, boucle fermee lisse, 14 points)
    blob = [(170, -20), (185, -26), (200, -16), (214, -24), (232, -18), (228, -2), (240, 10),
            (226, 22), (210, 14), (198, 26), (184, 18), (176, 28), (164, 14), (174, 0)]
    blob = [(x + 30, z) for x, z in blob]
    def c3():
        made, msg = classic(blob)
        return made, [msg] + notes_classic
    case("3_grand_tordu", 232, 110, c3, lambda o: ia_fill.blob(o[0] if o else ia_fill.catmull_closed(ia_fill.BLOB_CTRL)), expected_area=shoelace(blob))

    # 4. forme en L (concave, polyligne)
    ell = [(340, -14), (368, -14), (368, -2), (352, -2), (352, 14), (340, 14)]
    def c4():
        made, msg = polyline(ell)
        return made, [msg]
    case("4_L_concave", 354, 50, c4, lambda o: ia_fill.ell(), expected_area=shoelace(ell))

    # 5. etoile avec un trou rond
    star2 = [(x + 340, z) for x, z in star]
    def c5():
        m1, a = polyline(star2)
        m2, b_ = circle(440, 0, 3)
        return m1 + m2, [a, b_]
    case("5_etoile_trou", 440, 50, c5, lambda o: ia_fill.star_hole(440.0, 0.0, 3.0, pts=o[0]), expected_area=shoelace(star2) - math.pi * 9)

    # 6. rectangle avec deux trous ronds
    def c6():
        m1, a = rect(516, -10, 556, 10)
        m2, b_ = circle(526, 0, 5)
        m3, d_ = circle(546, 0, 5)
        return m1 + m2 + m3, [a, b_, d_]
    case("6_rect_2_trous", 536, 60, c6, lambda o: ia_fill.rect_two_holes(outline=o[0], circles=o[1:3]), expected_area=40 * 20 - 2 * math.pi * 25)

    # 7. etoile avec 2 anneaux demandes
    star3 = [(x + 540, z) for x, z in star]
    def c7():
        made, msg = polyline(star3)
        return made, [msg]
    case("7_etoile_2_anneaux", 640, 50, c7, lambda o: ia_fill.star(rings=2, pts=o[0]), expected_area=shoelace(star3), rings=2)

    try:
        c.deactivate()
    except Exception:
        pass
    save()
    log("fill varies : %d cas" % len(out["cas"]))
