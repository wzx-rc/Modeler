# Essai jetable 0.27.0 : import avec un metal_jerrycan deja la, scan repris, cote Auto, onglets, palette.
import json, math, os, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui


def run(out_dir, log):
    import plasma_dessin
    import plasma_dessin.maya_tool.bench as b
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.maya_tool import palette as palmod
    from plasma_dessin.core import session as S
    b._OUT[0] = out_dir
    out = {"version": plasma_dessin.__version__, "etapes": [], "erreurs": []}
    path = os.path.join(out_dir, "essai.json")

    def save():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)

    def step(d):
        out["etapes"].append(d); save(); log("%s : %s" % (d["etape"], json.dumps(d, default=str, ensure_ascii=False)[:500]))

    def grab(w, name):
        try:
            w.grab().save(os.path.join(out_dir, name)); return True
        except Exception:
            out["erreurs"].append(traceback.format_exc()); return False

    try:
        cmds.file(new=True, force=True)
        panel = "modelPanel4"
        pal = palmod.show()
        c = ctl.get(); s = c.session
        if not c.active:
            c.activate()
        lf = c.scene.lifter
        # a
        d = {"etape": "a_import_avec_metal_jerrycan_deja_la"}
        try:
            cmds.polyCube(name="pCube1")
            cmds.polyCube(name="metal_jerrycan", width=3, height=3, depth=3)
            cmds.select("pCube1", replace=True)
            d["avant"] = cmds.ls(assemblies=True)
            node = c.import_scan_test()
            d["retour"] = node; d["message"] = s.message
            d["selection_apres"] = cmds.ls(selection=True, long=True)
            d["scan_lifter"] = getattr(lf, "name", None); d["frame"] = lf.frame.name if lf.active else None
            d["apres"] = cmds.ls(assemblies=True)
            if node:
                d["triangles"] = cmds.polyEvaluate(node, triangle=True)
                d["bbox"] = [round(v, 3) for v in cmds.exactWorldBoundingBox(node)]
            d["metal_jerrycan_triangles"] = cmds.polyEvaluate("metal_jerrycan", triangle=True) if cmds.objExists("metal_jerrycan") else None
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        scan = d.get("retour") or (cmds.ls("scan_jerrycan", long=True) or [None])[0]
        # b
        d = {"etape": "b_scan_memorise"}
        try:
            d["fileInfo"] = cmds.fileInfo("plasmaScan", q=True)
            c.deactivate(); d["actif_apres_deactivate"] = c.active
            lf.set_surface(None); d["scan_vide"] = lf.scan is None
            s.message = ""
            c.activate(); d["actif"] = c.active
            d["message"] = s.message; d["scan_repris"] = lf.scan is not None; d["scan_lifter"] = getattr(lf, "name", None)
            d["frame"] = lf.frame.name if lf.active else None
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # camera de face
        cam = cmds.camera(orthographic=True, name="essai_face")[0]
        cmds.xform(cam, ws=True, t=(0.5, 22.75, 150), ro=(0, 0, 0))
        cmds.modelPanel(panel, e=True, camera=cam)
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False)
        cmds.setFocus(panel)
        cmds.select(scan); cmds.viewFit(cam, f=0.9); cmds.select(clear=True); cmds.refresh(force=True)
        view = omui.M3dView.active3dView()

        def px(x, y, z=9.0):
            r = view.worldToView(om.MPoint(x, y, z)); return float(r[0]), float(r[1])
        def ptr(x, y): return c._make_pointer(view, c._root_of(view), x, y)
        def move(x, y):
            c._moving, c._move_view = True, view
            try: s.on_move(ptr(x, y))
            finally: c._moving = False
        def press(x, y): c.left_down = True; s.on_press(ptr(x, y))
        def release(x, y): s.on_release(ptr(x, y)); c.left_down = False; c._refresh_views(); c._notify()
        def click(a): move(*a); press(*a); release(*a)
        def names(): return {k["name"] for k in c.scene.components()}

        # c
        d = {"etape": "c_cote_auto_freehand"}
        try:
            i = pal.projection.findData("+Y")
            d["auto_avant"] = [pal.auto_side.isChecked(), c.auto_side]
            pal.projection.setCurrentIndex(i if pal.projection.currentIndex() != i else pal.projection.findData("+Z"))
            if pal.projection.currentData() != "+Y": pal.projection.setCurrentIndex(i)
            d["apres_side_top"] = {"case_auto": pal.auto_side.isChecked(), "ctrl_auto_side": c.auto_side, "frame": lf.frame.name, "combo": pal.projection.currentData(), "message": s.message}
            pal.auto_side.setChecked(True)
            d["apres_recoche"] = {"case_auto": pal.auto_side.isChecked(), "ctrl_auto_side": c.auto_side, "frame": lf.frame.name, "message": s.message}
            if s.pending is not None: s.on_key(S.CANCEL)
            c.select_tool(S.FREEHAND); d["outil"] = s.tool
            s.set_scan_fit(False)
            pts = [(-11 + k * 1.0, 31 + 1.5 * math.sin(k / 3.0)) for k in range(21)]
            a = px(*pts[0])
            # Le clic simule ne passe pas par le dragger de Maya : le point d'ancrage lu par _auto_side est fourni ici.
            real = ctl._view_ray
            ctl._view_ray = lambda v, x, y: real(view, a[0], a[1])
            try:
                c._auto_side()
            finally:
                ctl._view_ray = real
            d["frame_apres_auto"] = lf.frame.name; d["combo_apres_auto"] = pal.projection.currentData()
            n0 = names()
            move(*a); press(*a)
            for p in pts[1:]: move(*px(*p))
            release(*px(*pts[-1]))
            d["message_trace"] = s.message; d["pending"] = s.pending is not None
            if s.pending is not None: d["validate"] = bool(s.on_key(S.VALIDATE))
            d["message_valide"] = s.message
            new = sorted(names() - n0); d["dessins"] = new
            for k in c.scene.components():
                if k["name"] in new:
                    p3 = k.get("points3") or []
                    d["trait"] = {"type": k["type"], "axis": k.get("axis"), "n": len(p3),
                                  "x": [round(min(q[0] for q in p3), 3), round(max(q[0] for q in p3), 3)] if p3 else None,
                                  "y": [round(min(q[1] for q in p3), 3), round(max(q[1] for q in p3), 3)] if p3 else None,
                                  "z": [round(min(q[2] for q in p3), 3), round(max(q[2] for q in p3), 3)] if p3 else None}
                    sl = om.MSelectionList(); sl.add(scan); fn = om.MFnMesh(sl.getDagPath(0))
                    ds = [(om.MPoint(fn.getClosestPoint(om.MPoint(*q[:3]), om.MSpace.kWorld)[0]) - om.MPoint(*q[:3])).length() for q in p3]
                    d["trait"]["distance_au_scan_max"] = round(max(ds), 4) if ds else None
                    d["trait"]["ecart_z_a_la_face_max"] = round(max(abs(q[2] - 8.29) for q in p3), 3) if p3 else None
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        cmds.refresh(force=True)
        try:
            b._shot("c_trait_face")
            cmds.modelPanel(panel, e=True, camera="persp"); cmds.xform("persp", ws=True, t=(55, 40, 75), ro=(-12, 36, 0))
            cmds.select(scan); cmds.viewFit("persp", f=0.85); cmds.select(clear=True); cmds.refresh(force=True)
            b._shot("c_trait_3_4")
            cmds.modelPanel(panel, e=True, camera=cam); cmds.refresh(force=True)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
        # e (avant d : outil actif, page DRAW LINES)
        d = {"etape": "e_palette_draw_lines"}
        try:
            pal.show_step(0); pal.refresh()
            from PySide6 import QtWidgets
            QtWidgets.QApplication.processEvents()
            d["cases"] = [pal.grid.text(), pal.points.text()]
            d["boutons"] = sorted({(w.toolTip() or "").split("\n")[0][:60] for w in pal.findChildren(QtWidgets.QAbstractButton) if w.toolTip()})[:60]
            d["segment_dans_les_boutons"] = [t for t in d["boutons"] if "egment" in t]
            d["taille"] = [pal.width(), pal.height()]
            d["capture"] = grab(pal, "e_palette_draw_lines.png")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        # d
        d = {"etape": "d1_onglet_quad_mesh_sans_dessin"}
        try:
            if s.pending is not None: s.on_key(S.CANCEL)
            c.select_tool(S.TRACE)
            d["avant"] = {"actif": c.active, "page": pal.pages.currentIndex(), "pending": s.pending is not None}
            pal.step_buttons[1].click()
            d["apres"] = {"actif": c.active, "page": pal.pages.currentIndex(), "message": s.message}
            grab(pal, "d1_palette_quad_mesh.png")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        d = {"etape": "d2_onglet_quad_mesh_polyline_en_cours"}
        try:
            pal.step_buttons[0].click()
            if not c.active: c.activate()
            cmds.modelPanel(panel, e=True, camera=cam); cmds.setFocus(panel); cmds.refresh(force=True)
            view = omui.M3dView.active3dView()
            c.select_tool(S.TRACE)
            n0 = names()
            for p in ((-8, 8), (0, 10), (8, 8)): click(px(*p))
            d["avant"] = {"actif": c.active, "page": pal.pages.currentIndex(), "pending": s.pending is not None,
                          "points_en_cours": len(s.pending.points) if s.pending is not None else 0, "dessins": len(n0)}
            pal.step_buttons[1].click()
            new = sorted(names() - n0)
            d["apres"] = {"actif": c.active, "page": pal.pages.currentIndex(), "pending": s.pending is not None, "message": s.message,
                          "nouveaux_dessins": new,
                          "points": [len(k["points"]) for k in c.scene.components() if k["name"] in new]}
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
