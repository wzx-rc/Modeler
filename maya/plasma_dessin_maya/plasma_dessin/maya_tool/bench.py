"""Banc d'essai DANS Maya (avec interface) : fluidité du dessin sur un scan, et
essai de bout en bout de chaque outil (v0.15 à v0.18 : dessin à la main, fits
Circle / Arc / Bevel de plasma_retopo et leurs réglages, plan net, Bevel point,
scan déplacé, redresser, annuler), chronométré. Rien n'est sauvegardé : à
lancer dans un Maya de test, sur une copie ou une scène qu'on ne sauve pas.

    import plasma_dessin.maya_tool.bench as b
    b.run(out_dir="C:/temp/plasma_bench")          # scan = le plus gros maillage de la scène

Écrit out_dir/rapport.json (au fur et à mesure) et des captures PNG.
Chaque étape est isolée : une étape qui casse est notée et les suivantes tournent.
"""
import json
import math
import os
import random
import time
import traceback

import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
from maya import cmds

REPORT = {"etapes": {}, "erreurs": {}}
_OUT = [None]


def _save():
    if _OUT[0]:
        try:
            with open(os.path.join(_OUT[0], "rapport.json"), "w", encoding="utf-8") as f:
                json.dump(REPORT, f, indent=1, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            pass


def _step(name, fn):
    t0 = time.perf_counter()
    try:
        REPORT["etapes"][name] = fn()
    except Exception:  # noqa: BLE001
        REPORT["erreurs"][name] = traceback.format_exc()
    REPORT.setdefault("durees_s", {})[name] = round(time.perf_counter() - t0, 3)
    _save()


def _stats(values):
    v = sorted(values)
    if not v:
        return {}
    return {"n": len(v), "moyenne_ms": round(1000 * sum(v) / len(v), 3),
            "mediane_ms": round(1000 * v[len(v) // 2], 3), "p95_ms": round(1000 * v[int(len(v) * 0.95) - 1], 3),
            "max_ms": round(1000 * v[-1], 3)}


def _biggest_mesh():
    best = None
    for shape in cmds.ls(type="mesh", long=True, noIntermediate=True) or []:
        try:
            n = cmds.polyEvaluate(shape, face=True)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(n, int) and (best is None or n > best[0]):
            best = (n, cmds.listRelatives(shape, parent=True, fullPath=True)[0])
    return best


def _light(path, width=1600):
    """Copie JPG allégée (largeur 1600 au plus) à côté du PNG, pour l'envoyer."""
    try:
        from .qt import QtCore, QtGui
        img = QtGui.QImage(path)
        if img.isNull():
            return
        if img.width() > width:
            img = img.scaledToWidth(width, QtCore.Qt.SmoothTransformation)
        img.convertToFormat(QtGui.QImage.Format_RGB888).save(os.path.splitext(path)[0] + ".jpg", "JPG", 88)
    except Exception:  # noqa: BLE001
        pass


def _shot(view_name):
    """Capture de la vue 3D active (image de la vue, sans l'interface)."""
    if not _OUT[0]:
        return None
    path = os.path.join(_OUT[0], view_name + ".png")
    try:
        cmds.refresh(force=True)
        img = om.MImage()
        omui.M3dView.active3dView().readColorBuffer(img, True)
        img.writeToFile(path, "png")
        _light(path)
        return path
    except Exception:  # noqa: BLE001
        REPORT["erreurs"]["capture " + view_name] = traceback.format_exc()
        return None


def _grab(widget, name):
    if not _OUT[0] or widget is None:
        return None
    path = os.path.join(_OUT[0], name + ".png")
    try:
        from .qt import QtWidgets
        QtWidgets.QApplication.processEvents()
        widget.grab().save(path)
        _light(path)
        return path
    except Exception:  # noqa: BLE001
        REPORT["erreurs"]["capture " + name] = traceback.format_exc()
        return None


def run(scan=None, out_dir=None, moves=240, quit_after=False):
    import plasma_dessin
    from . import controller as ctl
    from . import perf
    from .qt import QtCore, QtWidgets
    from ..core import session as S
    from ..core.session import Pointer

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        _OUT[0] = out_dir
    REPORT.update(version=plasma_dessin.__version__, maya=cmds.about(version=True),
                  scene=cmds.file(q=True, sceneName=True), date=time.strftime("%Y-%m-%d %H:%M:%S"))
    pal = plasma_dessin.show()
    c = ctl.get()
    s = c.session
    view = omui.M3dView.active3dView()
    W, H = view.portWidth(), view.portHeight()
    REPORT["vue"] = "%dx%d" % (W, H)

    def pointer(x, y):
        return c._make_pointer(view, c._root_of(view), x, y)

    def press(x, y):
        c.left_down = True
        s.on_press(pointer(x, y))

    def move(x, y):
        c._moving, c._move_view = True, view
        try:
            s.on_move(pointer(x, y))
        finally:
            c._moving = False

    def release(x, y):
        s.on_release(pointer(x, y))
        c.left_down = False
        c._refresh_views()
        c._notify()

    def click(x, y):
        move(x, y)
        press(x, y)
        release(x, y)

    # ------------------------------------------------------------ le scan
    def find_scan():
        nonlocal scan
        if scan is None:
            best = _biggest_mesh()
            if best is None:
                raise RuntimeError("aucun maillage dans la scène")
            scan = best[1]
        faces = cmds.polyEvaluate(scan, face=True)
        tris = cmds.polyEvaluate(scan, triangle=True)
        cmds.select(scan)
        cmds.viewFit()
        cmds.select(clear=True)
        cmds.refresh(force=True)
        return {"scan": scan, "faces": faces, "triangles": tris,
                "boite": [round(v, 3) for v in cmds.exactWorldBoundingBox(scan)]}
    _step("scan", find_scan)
    if scan is None:
        return REPORT

    def idle_refresh():
        ts = []
        for _ in range(12):
            t0 = time.perf_counter()
            cmds.refresh(force=True)
            ts.append(time.perf_counter() - t0)
        return _stats(ts[2:])
    _step("image_vue_scan_seul", idle_refresh)

    # ------------------------------------------------------------ support
    def take_source():
        t0 = time.perf_counter()
        node = c.set_source(scan)
        if not node:
            raise RuntimeError(s.message)
        # Axe de projection : celui qui regarde le plus vers la caméra.
        cam = om.MFnCamera(view.getCamera())
        d = cam.viewDirection(om.MSpace.kWorld)
        comp = {"+X": -d.x, "-X": d.x, "+Y": -d.y, "-Y": d.y, "+Z": -d.z, "-Z": d.z}
        axis = max(comp, key=comp.get)
        c.set_projection(axis)
        surf = c.scene.lifter.scan
        t1 = time.perf_counter()
        surf.ray((1e5, 1e5, 1e5), (-1.0, -1.0, -1.0))     # 1er rayon : Maya construit sa grille
        return {"axe": axis, "prise_s": round(t1 - t0, 3), "premier_rayon_s": round(time.perf_counter() - t1, 3)}
    _step("support", take_source)
    lifter = c.scene.lifter
    surf = lifter.scan

    # ------------------------------------------------------------ rayons : avant / après
    def rays():
        fr = lifter.frame
        lo, hi = surf.lo, surf.hi
        rnd = random.Random(7)
        uvs = [(lo[fr.iu] + (hi[fr.iu] - lo[fr.iu]) * (0.3 + 0.4 * rnd.random()),
                lo[fr.iv] + (hi[fr.iv] - lo[fr.iv]) * (0.3 + 0.4 * rnd.random())) for _ in range(1500)]
        new = []
        hits = 0
        for u, v in uvs:
            t0 = time.perf_counter()
            h = surf.lift(fr, u, v)
            new.append(time.perf_counter() - t0)
            hits += h is not None
        # Ancienne méthode (v0.14) : même rayon + getClosestNormal sur le scan.
        old = []
        w = fr.w()
        k = fr.k
        start = surf.hi[k] + surf.margin if fr.sign > 0 else surf.lo[k] - surf.margin
        for u, v in uvs[:60]:
            t0 = time.perf_counter()
            hit = surf._hit(fr.to3d(u, v, start), (-w[0], -w[1], -w[2]), surf.hi[k] - surf.lo[k] + 2 * surf.margin)
            if hit is not None:
                p = hit[0]
                surf.fn.getClosestNormal(om.MPoint(p.x, p.y, p.z), om.MSpace.kWorld)
            old.append(time.perf_counter() - t0)
        return {"touches": hits, "v015_rayon": _stats(new), "v014_rayon_et_normale": _stats(old)}
    _step("rayons", rays)

    # ------------------------------------------------------------ main levée sur le scan
    def path_px(n):
        pts = []
        for i in range(n):
            t = i / float(n - 1)
            x = W * (0.32 + 0.36 * t)
            y = H * (0.5 + 0.16 * math.sin(t * 9.0) + 0.05 * math.sin(t * 31.0))
            pts.append((x, y))
        return pts

    def freehand(label):
        c.select_tool(S.FREEHAND)
        if s.pending is not None:
            s.on_key(S.CANCEL)
        pts = path_px(moves)
        perf.reset()
        t_ptr, t_frame = [], []
        move(*pts[0])
        press(*pts[0])
        for x, y in pts[1:]:
            t0 = time.perf_counter()
            move(x, y)
            t1 = time.perf_counter()
            cmds.refresh(force=True)
            t2 = time.perf_counter()
            t_ptr.append(t1 - t0)
            t_frame.append(t2 - t1)
        raw = list(s.gesture["raw"]) if s.gesture else []
        # Ce que la v0.14 refaisait à chaque image avec ce trait : redécoupe + lissage.
        old = []
        for _ in range(5):
            t0 = time.perf_counter()
            lifter.drape(raw, False)
            old.append(time.perf_counter() - t0)
        _shot("trait_%s_en_cours" % label)
        t0 = time.perf_counter()
        release(*pts[-1])
        vector = time.perf_counter() - t0
        cmds.refresh(force=True)
        _shot("trait_%s_vectorise" % label)
        t0 = time.perf_counter()
        ok = s.on_key(S.VALIDATE) if s.pending is not None else False
        valid = time.perf_counter() - t0
        return {"points_du_trait": len(raw), "souris_par_mouvement": _stats(t_ptr),
                "image_par_mouvement": _stats(t_frame),
                "v014_relief_refait_par_image": _stats(old),
                "vectorisation_s": round(vector, 3), "validation_s": round(valid, 3), "valide": bool(ok),
                "message": s.message, "detail": perf.snapshot()}
    _step("main_levee_libre", lambda: freehand("libre"))

    # ------------------------------------------------------------ survol (accroche) avec des dessins
    def hover():
        c.select_tool(S.SEGMENT)
        ts = []
        for x, y in path_px(120):
            t0 = time.perf_counter()
            move(x, y + 30)
            cmds.refresh(force=True)
            ts.append(time.perf_counter() - t0)
        return {"points_d_accroche": len(c.scene.snap_points()), "survol_et_image": _stats(ts)}
    _step("survol", hover)

    def P(fx, fy):
        return W * fx, H * fy

    def drag(a, b, steps=12):
        def g():
            move(*a)
            press(*a)
            for k in range(1, steps + 1):
                move(a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps)
            release(*b)
        return g

    # ------------------------------------------------------------ chaque outil à la main, chronométré
    def tools():
        out = {}

        def timed(name, kind, gestures):
            if s.pending is not None:
                s.on_key(S.CANCEL)
            c.select_tool(kind)
            t, t0 = [], time.perf_counter()
            for g in gestures:
                g0 = time.perf_counter()
                g()
                t.append(time.perf_counter() - g0)
            cmds.refresh(force=True)
            v0 = time.perf_counter()
            ok = s.on_key(S.VALIDATE) if s.pending is not None else False
            out[name] = {"valide": bool(ok), "message": s.message, "geste": _stats(t),
                         "validation_ms": round(1000 * (time.perf_counter() - v0), 1),
                         "total_s": round(time.perf_counter() - t0, 3)}
        fit_was = s.settings.scan_fit
        s.set_scan_fit(False)
        n0 = len(c.scene.components())
        timed("segment", S.SEGMENT, [lambda: click(*P(.30, .30)), lambda: click(*P(.40, .34))])
        timed("polyligne", S.TRACE, [lambda p=p: click(*P(*p))
                                     for p in ((.30, .45), (.40, .45), (.40, .55), (.30, .55), (.30, .45))])
        timed("rectangle", S.RECT, [drag(P(.50, .30), P(.60, .40))])
        s.set_circle_from("center")
        timed("cercle_centre", S.CIRCLE, [drag(P(.70, .35), P(.74, .35))])
        s.set_circle_from("edge")
        timed("cercle_bord", S.CIRCLE, [lambda: click(*P(.66, .55)), lambda: click(*P(.72, .55))])
        s.set_circle_from("center")
        timed("arc_main", S.ARC, [lambda p=p: click(*P(*p)) for p in ((.30, .65), (.40, .65), (.35, .70))])
        timed("bevel_main", S.BEVEL, [lambda p=p: click(*P(*p)) for p in ((.50, .62), (.60, .62), (.60, .72))])
        s.set_scan_fit(fit_was)
        cmds.refresh(force=True)
        _shot("outils_a_la_main")
        out["dessins_ajoutes"] = len(c.scene.components()) - n0
        return out
    _step("outils_a_la_main", tools)

    # ------------------------------------------------------------ fits de plasma_retopo sur le scan
    def fits():
        out, rows = {}, []
        s.set_scan_fit(True)
        grid = [(fx, fy) for fy in (0.35, 0.5, 0.65) for fx in (0.35, 0.5, 0.65)]
        for kind in (S.CIRCLE, S.ARC):
            if s.pending is not None:
                s.on_key(S.CANCEL)
            c.select_tool(kind)
            for fx, fy in grid:
                if s.pending is not None:
                    s.on_key(S.CANCEL)
                t0 = time.perf_counter()
                click(*P(fx, fy))
                dt = time.perf_counter() - t0
                ctx = s._fit_live()
                rows.append({"outil": kind, "px": [fx, fy], "ms": round(1000 * dt), "ok": s.pending is not None,
                             "faces": ctx["res"]["faces"] if ctx else None,
                             "calcul_ms": round(ctx["res"]["ms"]) if ctx else None, "message": s.message})
                if ctx is not None and ("capture_" + kind) not in out:
                    cmds.refresh(force=True)
                    _shot("fit_" + kind)
                    out["capture_" + kind] = rows[-1]["px"]
                    times = {}
                    for key, val in (("angle", 30.0), ("tolerance", 0.05), ("phase", 45.0),
                                     ("angle", 18.0), ("tolerance", 0.0), ("phase", 0.0)):
                        t1 = time.perf_counter()
                        s.set_fit_option(key, val)
                        times["%s=%g" % (key, val)] = round(1000 * (time.perf_counter() - t1))
                    out["reglages_ms_" + kind] = times
                    if kind == S.CIRCLE:
                        out["cercle_valide"] = bool(s.on_key(S.VALIDATE))
            if s.pending is not None:
                s.on_key(S.CANCEL)
        if s.pending is not None:
            s.on_key(S.CANCEL)
        c.select_tool(S.BEVEL)
        for a, b in (((.45, .5), (.55, .5)), ((.5, .42), (.5, .58)), ((.40, .40), (.60, .60))):
            if s.pending is not None:
                s.on_key(S.CANCEL)
            t0 = time.perf_counter()
            click(*P(*a))
            side_a = s.message
            click(*P(*b))
            rows.append({"outil": "bevel", "px": [a, b], "ms": round(1000 * (time.perf_counter() - t0)),
                         "ok": s.pending is not None, "cote_a": side_a, "message": s.message})
            if s.pending is not None and "capture_bevel" not in out:
                cmds.refresh(force=True)
                _shot("fit_bevel")
                out["capture_bevel"] = [a, b]
        if s.pending is not None:
            s.on_key(S.CANCEL)
        s.fit_a = None
        out["essais"] = rows
        ok = [r for r in rows if r["ok"]]
        out["reussis"] = "%d / %d" % (len(ok), len(rows))
        if ok:
            out["clic_ms"] = _stats([r["ms"] / 1000.0 for r in ok])
        return out
    _step("fits_scan", fits)

    # ------------------------------------------------------------ plan net
    def plane():
        if not c.set_plane_mode(True) and not c.picking_plane:
            raise RuntimeError(s.message)
        if c.picking_plane:
            c._pick_plane((W * 0.5, H * 0.5))
        if lifter.plane is None:
            raise RuntimeError("plan non posé : " + s.message)
        cmds.refresh(force=True)
        ov = ctl.current_overlay()
        _shot("plan_net_on")
        _grab(pal, "palette_plan_net_on")
        out = {"message": s.message, "mode": ov.mode, "coins": len(ov.plane_quad)}
        # un rectangle et un cercle sur le plan, remplis
        c.select_tool(S.RECT)
        move(W * 0.40, H * 0.40); press(W * 0.40, H * 0.40); move(W * 0.60, H * 0.60); release(W * 0.60, H * 0.60)
        s.on_key(S.VALIDATE)
        c.select_tool(S.CIRCLE)
        move(W * 0.50, H * 0.50); press(W * 0.50, H * 0.50); move(W * 0.54, H * 0.50); release(W * 0.54, H * 0.50)
        s.on_key(S.VALIDATE)
        cmds.select(clear=True)
        t0 = time.perf_counter()
        mesh = c.fill_quads()
        out.update(remplissage=mesh, remplissage_s=round(time.perf_counter() - t0, 3), message_remplissage=s.message)
        if mesh:
            out["source"] = cmds.getAttr(mesh + ".plasmaSource")
        cmds.refresh(force=True)
        _shot("plan_net_rect_cercle_rempli")
        # OFF : dessin libre, le plan disparaît ; ON : il revient
        c.set_plane_mode(False)
        cmds.refresh(force=True)
        out["mode_off"] = ctl.current_overlay().mode
        _shot("dessin_libre")
        _grab(pal, "palette_dessin_libre")
        c.set_plane_mode(True)
        out["plan_remis"] = lifter.plane is not None
        return out
    _step("plan_net", plane)

    # ------------------------------------------------------------ bevel point + maillage lié
    def fillet():
        c.select_tool(S.FILLET)
        rect = [cc for cc in c.scene.components() if cc["type"] == "rect"]
        if not rect:
            raise RuntimeError("pas de rectangle")
        corner = rect[-1]["points"][0]
        p3 = lifter.to3d(corner)
        r = view.worldToView(om.MPoint(*p3))
        x, y = r[0], r[1]
        before = len(rect[-1]["points"])
        move(x, y)
        press(x, y)
        for k in range(1, 9):
            move(x + 6 * k, y + 2 * k)
            cmds.refresh(force=True)
        _shot("bevel_point_en_cours")
        release(x + 48, y + 16)
        cmds.refresh(force=True)
        _shot("bevel_point_fait")
        rect2 = [cc for cc in c.scene.components() if cc["type"] == "rect"][-1]
        return {"points_avant": before, "points_apres": len(rect2["points"]), "message": s.message,
                "maillages": cmds.ls("plasma_quads_*", type="transform")}
    _step("bevel_point", fillet)

    # ------------------------------------------------------------ arc, bevel (composants)
    def arc_bevel():
        c.select_tool(S.ARC)
        for fx, fy in ((0.30, 0.30), (0.42, 0.30), (0.36, 0.36)):
            click(W * fx, H * fy)
        a = s.on_key(S.VALIDATE)
        c.select_tool(S.BEVEL)
        for fx, fy in ((0.62, 0.30), (0.72, 0.30), (0.72, 0.42)):
            click(W * fx, H * fy)
        cmds.refresh(force=True)
        _shot("bevel_en_cours")
        b = s.on_key(S.VALIDATE)
        cmds.refresh(force=True)
        _shot("arc_et_bevel")
        return {"arc": bool(a), "bevel": bool(b), "message": s.message,
                "types": sorted(cc["type"] for cc in c.scene.components())}
    _step("arc_bevel", arc_bevel)

    # ------------------------------------------------------------ scan déplacé (sans Freeze)
    def moved_scan():
        fr = lifter.frame
        w = fr.w()
        bb = cmds.exactWorldBoundingBox(scan)
        center = [(bb[i] + bb[i + 3]) * 0.5 for i in range(3)]
        reach = 2.0 * max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])

        def shoot(shift):
            o = [center[i] + shift[i] + w[i] * reach for i in range(3)]
            return surf.ray(tuple(o), (-w[0], -w[1], -w[2]))
        before = shoot((0, 0, 0))
        cmds.move(5.0, 0.0, 0.0, scan, relative=True, worldSpace=True)
        ctl.current_overlay()          # the controller sees the move (bounds, lifted lines)
        moved = shoot((5.0, 0.0, 0.0))
        cmds.move(-5.0, 0.0, 0.0, scan, relative=True, worldSpace=True)
        ctl.current_overlay()
        back = shoot((0, 0, 0))
        gap = None
        if before is not None and moved is not None:
            gap = [round(moved[i] - before[i], 4) for i in range(3)]
        return {"avant": before, "deplace_de_5_en_x": moved, "ecart": gap, "revenu": back,
                "ok": gap is not None and abs(gap[0] - 5.0) < 1e-3 and abs(gap[1]) < 1e-3 and abs(gap[2]) < 1e-3}
    _step("scan_deplace", moved_scan)

    # ------------------------------------------------------------ redresser le remplissage
    def straighten():
        meshes = cmds.ls("plasma_quads_*", type="transform", long=True) or []
        if not meshes:
            raise RuntimeError("pas de remplissage à redresser")
        cmds.select(meshes[-1])
        t0 = time.perf_counter()
        done = c.straighten_selected(5.0)
        dt = time.perf_counter() - t0
        cmds.select(clear=True)
        return {"maillage": meshes[-1], "fait": bool(done), "s": round(dt, 3), "message": s.message}
    _step("redresser", straighten)

    # ------------------------------------------------------------ annuler / refaire
    def undo_redo():
        if s.pending is not None:
            s.on_key(S.CANCEL)
        c.select_tool(S.SEGMENT)
        n0 = len(c.scene.components())
        click(*P(.80, .80))
        click(*P(.86, .84))
        s.on_key(S.VALIDATE)
        n1 = len(c.scene.components())
        c.scene.invalidate()
        cmds.undo()
        c.scene.invalidate()
        n2 = len(c.scene.components())
        cmds.redo()
        c.scene.invalidate()
        n3 = len(c.scene.components())
        return {"avant": n0, "apres_W": n1, "apres_ctrl_z": n2, "apres_refaire": n3,
                "ok": n1 == n0 + 1 and n2 == n0 and n3 == n1}
    _step("annuler_refaire", undo_redo)

    # ------------------------------------------------------------ icônes de l'Outliner
    def icons():
        out = {}
        from .scene import group_name, icon_of
        _g = group_name()
        for node in [_g] + (cmds.listRelatives(_g, children=True, fullPath=True) or [])[:4]:
            out[node.split("|")[-1]] = icon_of(node)
        out["XBMLANGPATH_contient_icons"] = "plasma_dessin" in os.environ.get("XBMLANGPATH", "")
        try:
            cmds.OutlinerWindow()
            QtWidgets.QApplication.processEvents()
            cmds.refresh(force=True)
            for w in QtWidgets.QApplication.topLevelWidgets():
                if w.isVisible() and "utliner" in (w.windowTitle() or ""):
                    _grab(w, "outliner")
                    break
        except Exception:  # noqa: BLE001
            out["outliner"] = traceback.format_exc()
        return out
    _step("icones", icons)

    # ------------------------------------------------------------ fin
    def finish():
        _grab(pal, "palette_fin")
        tips = [w.text() for w in pal.findChildren(QtWidgets.QAbstractButton) if not w.toolTip()]
        tips += ["slider %d" % i for i, w in enumerate(pal.findChildren(QtWidgets.QAbstractSlider))
                 if not isinstance(w, QtWidgets.QScrollBar) and not w.toolTip()]
        return {"boutons_sans_infobulle": tips, "journal": ctl.log_path(), "fluidite": perf.snapshot()}
    _step("fin", finish)
    c.deactivate()
    REPORT["termine"] = True
    _save()
    print("[PLASMA banc] terminé : %s" % (out_dir or "(pas de dossier)"))
    if quit_after:
        cmds.evalDeferred("from maya import cmds; cmds.quit(force=True)")
    return REPORT
