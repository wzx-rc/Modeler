# Essai jetable 0.38.0 : traits poses en 3D sur la tete, Input mesh, cercle Start, rouge.
import dataclasses, json, math, os, time, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui

HEAD = r"C:\Users\wzx\Dropbox\UNIFORGE\01_PROJECTS\PLASMA-ORKS\NEONS BOSS\HEAD B\HEAD_GPT_Origin.obj"
SNAP = False
CAM_M = [0.2722802470493684, 0.0, 0.9622179935267969, 0.0, 0.35012688556353133, 0.9314478652506725, -0.09907592202723584, 0.0,
         -0.8962558959763205, 0.3638748058329473, 0.2536148548640599, 0.0, -101.91278319120896, 156.9663951606866, 48.40130195085777, 1.0]
ZONE = [(-11.3, 117.4), (-9.7, 120.7), (-7.2, 119.9), (-2.7, 119.6), (-1.6, 117.3)]


def run(out_dir, log):
    import plasma_dessin
    import plasma_dessin.maya_tool.bench as b
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.maya_tool import palette as palmod
    from plasma_dessin.maya_tool import scene as scmod
    from plasma_dessin.maya_tool import dessin_vue as dv
    from plasma_dessin.core import session as S
    from PySide6 import QtWidgets, QtCore, QtGui
    import maya.utils
    b._OUT[0] = out_dir
    out = {"version": plasma_dessin.__version__, "etapes": [], "erreurs": []}
    path = os.path.join(out_dir, "essai.json")

    def save():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)

    def step(d):
        out["etapes"].append(d); save(); log("%s : %s" % (d["etape"], json.dumps(d, default=str, ensure_ascii=False)[:500]))

    def r3(p): return [round(float(v), 3) for v in p]

    cmds.file(new=True, force=True)
    panel = "modelPanel4"
    pal = palmod.show()
    c = ctl.get(); s = c.session
    if not c.active:
        c.activate()
    lf = c.scene.lifter
    V = {}
    real_cmds = ctl.cmds
    POS = {"anchor": (0.0, 0.0), "drag": (0.0, 0.0)}

    class Proxy(object):
        def __getattr__(self, n): return getattr(real_cmds, n)
        def draggerContext(self, *a, **k):
            if k.get("q") or k.get("query"):
                if k.get("anchorPoint"): return [POS["anchor"][0], POS["anchor"][1], 0.0]
                if k.get("dragPoint"): return [POS["drag"][0], POS["drag"][1], 0.0]
                if k.get("button"): return 1
            return real_cmds.draggerContext(*a, **k)

    def wpx(P):
        r = V["view"].worldToView(om.MPoint(*P)); return float(r[0]), float(r[1])
    def root(): return c._root_of(V["view"])
    def ptr(x, y, shift=False, ctrl=False):
        return dataclasses.replace(c._make_pointer(V["view"], root(), x, y), shift=shift, ctrl=ctrl)
    def move(a, **k):
        c._moving, c._move_view = True, V["view"]
        try: s.on_move(ptr(a[0], a[1], **k))
        finally: c._moving = False
    def pump(n=6):
        for _ in range(n):
            QtWidgets.QApplication.processEvents(); maya.utils.processIdleEvents()
    def cpress(a): move(a); POS["anchor"] = a; POS["drag"] = a; c._ctx_press()
    def cdrag(a): POS["drag"] = a; c._ctx_drag()
    def crelease(a): POS["drag"] = a; c._ctx_release()
    def cclick(a): cpress(a); crelease(a); pump(2)
    def cglisse(a, z, n=8):
        cpress(a)
        for i in range(1, n + 1): cdrag((a[0] + (z[0] - a[0]) * i / n, a[1] + (z[1] - a[1]) * i / n))
        crelease(z); pump(2)
    def touche(k):
        r = root(); got = {}
        for nm, t in (("override", QtCore.QEvent.ShortcutOverride), ("press", QtCore.QEvent.KeyPress), ("release", QtCore.QEvent.KeyRelease)):
            ev = QtGui.QKeyEvent(t, k, QtCore.Qt.NoModifier)
            if nm == "override": ev.ignore()
            ret = QtWidgets.QApplication.sendEvent(r, ev); got[nm] = [bool(ret), bool(ev.isAccepted())]
        pump(2); return got
    def names(): return {k["name"] for k in c.scene.components()}
    def st():
        p = s.pending
        return {"outil": s.tool, "pending": None if p is None else p.kind, "points": None if p is None else len(p.points), "editing": s.editing,
                "message": s.message, "actif": bool(c.active)}
    def raz():
        for _ in range(3):
            try:
                if s.pending is not None or s.editing is not None or s.tube_edit is not None: s.on_key(S.CANCEL)
            except Exception: pass
        cmds.select(clear=True); pump(2)
    def node_data(node):
        got = {}
        for n in [node] + (cmds.listRelatives(node, allDescendents=True, fullPath=True) or []):
            if cmds.attributeQuery("plasmaData", node=n, exists=True):
                try: got[n] = json.loads(cmds.getAttr(n + ".plasmaData"))
                except Exception: pass
        return got
    def data_of(name):
        for v in node_data(cmds.ls(name, long=True)[0]).values():
            if isinstance(v, dict) and (v.get("draw3d") or v.get("surface")): return v
        return None
    def shot_(tag):
        try:
            c._refresh_views(); cmds.refresh(force=True); b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
    def cam_romain(kind="romain"):
        cmds.modelPanel(panel, e=True, camera="persp"); cmds.setAttr("perspShape.focalLength", 35.0)
        if kind == "romain": cmds.xform("persp", ws=True, matrix=CAM_M)
        else: cmds.viewPlace("persp", eye=(-40.0, 128.0, 105.0), lookAt=(-6.0, 118.5, 25.0), up=(0.0, 1.0, 0.0))
        V["M"] = cmds.xform("persp", q=True, ws=True, matrix=True); V["kind"] = kind
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False, polymeshes=True, useDefaultMaterial=True, displayLights="default")
        cmds.setFocus(panel); cmds.refresh(force=True); V["view"] = omui.M3dView.active3dView()
        fn = om.MFnCamera(V["view"].getCamera()); e = fn.eyePoint(om.MSpace.kWorld); l = om.MVector(fn.viewDirection(om.MSpace.kWorld)).normal()
        V["eye"] = (e.x, e.y, e.z); V["look"] = (l.x, l.y, l.z)
    def zoom(tag, avance=58.0):
        """Meme orientation, camera avancee le long du regard : capture de pres (apres validation seulement)."""
        try:
            M = list(V["M"]); l = V["look"]; M[12] += l[0] * avance; M[13] += l[1] * avance; M[14] += l[2] * avance
            cmds.xform("persp", ws=True, matrix=M); shot_(tag)
        finally:
            cmds.xform("persp", ws=True, matrix=V["M"]); cmds.refresh(force=True)
    def front(x, y):
        h = lf.surface.ray_hit((x, y, 300.0), (0.0, 0.0, -1.0)); return None if h is None else tuple(float(v) for v in h[0])
    def side(y, z):
        h = lf.surface.ray_hit((-300.0, y, z), (1.0, 0.0, 0.0)); return None if h is None else tuple(float(v) for v in h[0])
    def sub(a, bb): return (a[0] - bb[0], a[1] - bb[1], a[2] - bb[2])
    def dot(a, bb): return a[0] * bb[0] + a[1] * bb[1] + a[2] * bb[2]
    def seg_px(p, a, bb):
        vx, vy = bb[0] - a[0], bb[1] - a[1]; L2 = vx * vx + vy * vy
        t = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / L2))
        return math.hypot(p[0] - a[0] - vx * t, p[1] - a[1] - vy * t)
    def mesure(L3, clics3=None, droite=True):
        """Mesures d'une ligne 3D vue de la camera de l'essai."""
        m = {"points": len(L3)}
        if len(L3) < 2: return m
        eye, look = V["eye"], V["look"]
        dep = [dot(sub(P, eye), look) for P in L3]
        pas = [math.dist(L3[i], L3[i + 1]) for i in range(len(L3) - 1)]
        m["longueur_3d_cm"] = round(sum(pas), 3); m["pas_3d_max_cm"] = round(max(pas), 3)
        m["saut_profondeur_max_cm"] = round(max(abs(dep[i + 1] - dep[i]) for i in range(len(dep) - 1)), 3)
        m["profondeur_min_max"] = [round(min(dep), 2), round(max(dep), 2)]; m["z_min_max"] = [round(min(P[2] for P in L3), 2), round(max(P[2] for P in L3), 2)]
        caches, marge, hors = 0, [], 0
        for P in L3:
            v = sub(P, eye); dist = math.sqrt(dot(v, v)); u = (v[0] / dist, v[1] / dist, v[2] / dist)
            h = lf.surface.ray_hit(eye, u)
            if h is None: hors += 1; continue
            dh = math.dist(eye, tuple(float(x) for x in h[0])); marge.append(dh - dist)
            if dh < dist - 0.02: caches += 1
        m["points_caches_derriere_le_scan"] = caches; m["points_hors_du_scan_a_l_ecran"] = hors
        if marge: m["devant_le_scan_cm_min_median_max"] = [round(min(marge), 3), round(sorted(marge)[len(marge) // 2], 3), round(max(marge), 3)]
        ang = []
        for i in range(1, len(L3) - 1):
            u, w = sub(L3[i], L3[i - 1]), sub(L3[i + 1], L3[i]); lu, lw = math.sqrt(dot(u, u)), math.sqrt(dot(w, w))
            if lu > 1e-6 and lw > 1e-6: ang.append(math.degrees(math.acos(max(-1.0, min(1.0, dot(u, w) / (lu * lw))))))
        if ang: m["angle_max_entre_segments_deg"] = round(max(ang), 1); m["angles_de_plus_de_45_deg"] = sum(1 for a in ang if a > 45.0)
        if clics3:
            ch = [math.dist(clics3[i], clics3[i + 1]) for i in range(len(clics3) - 1)]
            m["somme_des_segments_entre_clics_cm"] = round(sum(ch), 3); m["rapport_longueur_sur_segments"] = round(sum(pas) / max(sum(ch), 1e-9), 3)
            if droite:
                cp = [wpx(P) for P in clics3]; ec = []
                for P in L3:
                    q = wpx(P); ec.append(min(seg_px(q, cp[i], cp[i + 1]) for i in range(len(cp) - 1)))
                m["ecart_max_a_la_droite_a_l_ecran_px"] = round(max(ec), 1); m["ecart_moyen_px"] = round(sum(ec) / len(ec), 2)
        return m
    def supprimer(name, d):
        try:
            raz(); cmds.delete(cmds.ls(name, long=True)[0]); c.scene.invalidate(); pump(2); d["supprime_apres_mesure"] = name not in names()
        except Exception:
            d["suppression_erreur"] = traceback.format_exc()
    def valider(n0, d):
        d["touche_W"] = touche(QtCore.Qt.Key_W)
        if not (names() - n0): d["touche_sans_effet"] = True; d["on_key"] = bool(s.on_key(S.VALIDATE))
        new = sorted(names() - n0); d["cree"] = new; d["apres_W"] = st()
        return new[0] if new else None
    def clics(pts3, d, tmax=None):
        """Clics du contexte sur les pixels des points 3D ; note l'ancre reellement prise."""
        L = []; A = []
        for P in pts3:
            a = wpx(P); w = ptr(a[0], a[1]).world; p3 = getattr(w, "p3", None)
            t0 = time.perf_counter(); cclick(a); dt = time.perf_counter() - t0
            L.append({"vise": r3(P), "px": [round(a[0]), round(a[1])], "ancre": None if p3 is None else r3(p3), "uv": None if w is None else r3(w), "clic_s": round(dt, 3),
                      "points": None if s.pending is None else len(s.pending.points), "message": s.message[:110]})
            if p3 is not None: A.append(tuple(float(v) for v in p3))
        d["clics"] = L; return A

    try:
        ctl.cmds = Proxy(); c._cursor_over_view = lambda: True
        pal.step_buttons[0].click(); pump()
        if not c.active: c.activate()

        d = {"etape": "a_input_mesh"}
        try:
            d["bouton_import_scantest"] = [w.text() for w in pal.findChildren(QtWidgets.QPushButton) if "scantest" in w.text().lower().replace(" ", "")]
            d["attribut_scan_test"] = hasattr(pal, "scan_test"); d["slot_au_depart"] = {"texte": pal.input_mesh.text(), "placeholder": pal.input_mesh.placeholderText(), "bouton": pal.input_pick.text(), "visible": bool(pal.input_pick.isVisible())}
            cmds.select(clear=True); pal.input_pick.click(); pump(); d["pick_sans_selection"] = {"texte": pal.input_mesh.text(), "message": s.message}
            t0 = time.time(); cmds.loadPlugin("objExport", quiet=True); avant = set(cmds.ls(assemblies=True, long=True))
            real_cmds.file(HEAD, i=True, type="OBJ", ignoreVersion=True, options="mo=1")
            neufs = [n for n in cmds.ls(assemblies=True, long=True) if n not in avant]; d["import_s"] = round(time.time() - t0, 1)
            ms = cmds.listRelatives(neufs, allDescendents=True, type="mesh", fullPath=True) or []
            tete = cmds.listRelatives(ms[0], parent=True, fullPath=True)[0]; d["tete"] = tete; d["sommets"] = cmds.polyEvaluate(tete, vertex=True)
            d["shading_avant"] = cmds.listConnections(ms[0], type="shadingEngine") or []
            if not d["shading_avant"]:
                cmds.sets(ms[0], e=True, forceElement="initialShadingGroup"); d["shading_force"] = True
            d["visible"] = bool(cmds.getAttr(tete + ".visibility"))
            cmds.select(tete, replace=True); t0 = time.time(); pal.input_pick.click(); pump(); d["pick_s"] = round(time.time() - t0, 1)
            d["slot_apres_pick"] = pal.input_mesh.text(); d["message"] = s.message; d["lifter"] = {"nom": lf.name, "actif": bool(lf.active), "cote": lf.frame.name}
            cmds.select(clear=True)
            pal.offset.setValue(0.24); pump(); d["offset"] = lf.offset
            if c.plane_mode: c.set_plane_mode(False)
            d["auto_side_au_depart"] = bool(c.auto_side); pal.auto_side.setChecked(False); pump(); d["auto_side"] = bool(c.auto_side)
            d["snap_au_depart"] = {"grid": bool(s.settings.grid_snap), "lines": bool(s.settings.point_snap), "pas": s.settings.grid_step}
            pal.grid.setChecked(SNAP); pal.points.setChecked(SNAP); pump(); d["snap"] = {"grid": bool(s.settings.grid_snap), "lines": bool(s.settings.point_snap)}
            if lf.frame.name != "+Z": d["set_projection"] = repr(c.set_projection("+Z"))
            d["cote"] = lf.frame.name; d["bbox"] = [round(v, 1) for v in cmds.exactWorldBoundingBox(tete)]
            cam_romain(); d["port"] = [V["view"].portWidth(), V["view"].portHeight()]; shot_("a_tete_camera_romain")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        T = [front(x, y) for x, y in ZONE]
        out["cibles_zone"] = [None if P is None else r3(P) for P in T]; T = [P for P in T if P is not None]

        def purge():
            raz()
            try:
                ch = (cmds.listRelatives("|PLASMA_lines", children=True, fullPath=True) or []) if cmds.objExists("|PLASMA_lines") else []
                if ch: cmds.delete(ch)
                c.scene.invalidate(); pump(2)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            return sorted(names())
        def clics_px(pxs, d):
            L = []; A = []
            for a in pxs:
                w = ptr(a[0], a[1]).world; p3 = getattr(w, "p3", None)
                if p3 is None: L.append({"px": [round(a[0]), round(a[1])], "hors_du_scan": True}); continue
                t0 = time.perf_counter(); cclick(a); dt = time.perf_counter() - t0
                L.append({"px": [round(a[0]), round(a[1])], "ancre": r3(p3), "uv": r3(w), "clic_s": round(dt, 3), "points": None if s.pending is None else len(s.pending.points), "message": s.message[:110]})
                A.append(tuple(float(v) for v in p3))
            d["clics"] = L; return A
        def cibles_px(kind):
            if kind == "face": return [wpx(P) for P in T]
            cx, cy = wpx(front(-6.0, 118.5)); return [(cx - 260, cy - 40), (cx - 120, cy + 50), (cx, cy - 30), (cx + 130, cy + 60), (cx + 250, cy - 20)]
        def fin_trace(tag, n0, A, d, droite):
            node = valider(n0, d); v = data_of(node); L3 = [tuple(q) for q in v["draw3d"]]; P3 = [tuple(q) for q in (v.get("surface") or {}).get("points3d") or []]
            d["cote"] = lf.frame.name; d["ancres_enregistrees"] = sum(1 for a in ((v.get("surface") or {}).get("anchors3d") or []) if a)
            d["points_de_courbe"] = len((v.get("curve") or {}).get("points") or []) or None
            if droite and len(P3) == len(A): d["ecart_points_enregistres_aux_ancres_cm"] = [round(math.dist(u, w), 3) for u, w in zip(P3, A)]
            d["mesure"] = mesure(L3, P3 if (droite and len(P3) > 1) else A, droite=droite); d["edition_auto"] = s.editing is not None
            return node, v

        T = [front(x, y) for x, y in ZONE]
        out["cibles_zone"] = [None if P is None else r3(P) for P in T]; T = [P for P in T if P is not None]
        POLY = {}
        for kind in ("romain", "face"):
            d = {"etape": "b_polyline_" + kind}
            try:
                d["purge"] = purge(); cam_romain(kind); shot_("b0_tete_camera_" + kind); c.select_tool(S.TRACE); pump(); n0 = names(); px = cibles_px(kind); A = clics_px(px, d); d["avant_W"] = st()
                move((px[2][0], px[2][1] + 220)); shot_("b1_polyline_%s_avant_W" % kind)
                node, v = fin_trace("b", n0, A, d, True); POLY[kind] = node
                shot_("b2_polyline_%s_apres_W" % kind)
                if kind == "romain": raz(); zoom("b3_polyline_romain_de_pres", 45.0)
            except Exception:
                d["erreur"] = traceback.format_exc()
            step(d)

        d = {"etape": "e_edition_un_point"}
        try:
            poly = POLY["face"]; v0 = data_of(poly); P0 = [tuple(q) for q in v0["surface"]["points3d"]]; D0 = [tuple(q) for q in v0["draw3d"]]
            if s.editing is None:
                cmds.select(cmds.ls(poly, long=True)[0], replace=True); pump(10); d["edition_par_selection"] = s.editing is not None
                if s.editing is None: d["edit_selected"] = bool(c.edit_selected()); pump(2)
                cmds.select(clear=True)
            d["avant"] = st(); k = min(2, len(P0) - 1); a = wpx(P0[k]); z = (a[0] + 70, a[1] + 110); d["point"] = k; d["px"] = [round(a[0]), round(a[1]), round(z[0]), round(z[1])]
            cglisse(a, z); d["message_apres_glisser"] = s.message; d["en_edition"] = s.editing is not None
            move((a[0], a[1] + 260)); shot_("e1_point_glisse")
            d["touche_W"] = touche(QtCore.Qt.Key_W)
            if s.editing is not None: d["touche_sans_effet"] = True; d["on_key"] = bool(s.on_key(S.VALIDATE))
            d["message"] = s.message; v1 = data_of(poly); P1 = [tuple(q) for q in v1["surface"]["points3d"]]; D1 = [tuple(q) for q in v1["draw3d"]]
            d["deplacement_par_point_cm"] = [round(math.dist(u, w), 4) for u, w in zip(P0, P1)] if len(P0) == len(P1) else "nombre change : %d -> %d" % (len(P0), len(P1))
            d["points_de_ligne"] = [len(D0), len(D1)]
            def tron(D, a3, b3):
                ia = min(range(len(D)), key=lambda i: math.dist(D[i], a3)); ib = min(range(len(D)), key=lambda i: math.dist(D[i], b3)); return D[min(ia, ib):max(ia, ib) + 1]
            if len(P0) == len(P1) and len(P0) >= 5:
                for nom, (i, j) in (("troncon_0_1", (0, 1)), ("troncon_3_4", (3, 4))):
                    t0_, t1_ = tron(D0, P0[i], P0[j]), tron(D1, P1[i], P1[j])
                    d[nom] = {"points": [len(t0_), len(t1_)], "ecart_max_cm": round(max(min(math.dist(q, w) for w in t0_) for q in t1_), 4) if t0_ and t1_ else None}
            d["mesure_apres"] = mesure(D1, P1); raz(); shot_("e2_apres_W"); zoom("e2_apres_W_de_pres", 40.0)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        for kind in ("romain", "face"):
            d = {"etape": "c1_draw_curve_5_clics_" + kind}
            try:
                d["purge"] = purge(); cam_romain(kind); c.select_tool(S.CURVE); pump(); pal.auto_path.setChecked(False); pump(); n0 = names(); px = cibles_px(kind); A = clics_px(px, d); d["avant_W"] = st()
                move((px[2][0], px[2][1] + 220)); shot_("c1_curve_%s_avant_W" % kind)
                node, v = fin_trace("c1", n0, A, d, False); raz(); shot_("c1_curve_%s_apres_W" % kind); zoom("c1_curve_%s_de_pres" % kind, 45.0 if kind == "romain" else 40.0)
            except Exception:
                d["erreur"] = traceback.format_exc()
            step(d)
            d = {"etape": "c2_draw_curve_auto_path_" + kind}
            try:
                d["purge"] = purge(); cam_romain(kind); c.select_tool(S.CURVE); pump(); pal.auto_path.setChecked(True); pump(); d["curve_auto"] = bool(s.settings.curve_auto); n0 = names()
                px = cibles_px(kind); trajet = []
                for i in range(len(px) - 1):
                    for k in range(12): trajet.append((px[i][0] + (px[i + 1][0] - px[i][0]) * k / 12.0, px[i][1] + (px[i + 1][1] - px[i][1]) * k / 12.0))
                trajet.append(px[-1]); trajet = [q for q in trajet if getattr(ptr(q[0], q[1]).world, "p3", None) is not None]
                A = [tuple(float(x) for x in ptr(q[0], q[1]).world.p3) for q in trajet]
                d["trait_ecran_px"] = round(sum(math.dist(trajet[i], trajet[i + 1]) for i in range(len(trajet) - 1)), 1)
                d["trait_3d_sous_le_curseur_cm"] = round(sum(math.dist(A[i], A[i + 1]) for i in range(len(A) - 1)), 2)
                d["trait_saut_max_sous_le_curseur_cm"] = round(max(math.dist(A[i], A[i + 1]) for i in range(len(A) - 1)), 2)
                d["trait_corde_cm"] = round(math.dist(A[0], A[-1]), 2)
                t0 = time.perf_counter(); cpress(trajet[0])
                for q in trajet[1:]: cdrag(q)
                d["message_pendant"] = s.message; crelease(trajet[-1]); pump(2); d["trait_s"] = round(time.perf_counter() - t0, 2); d["apres_le_trait"] = st()
                move((px[2][0], px[2][1] + 220)); shot_("c2_auto_path_%s_avant_W" % kind)
                node, v = fin_trace("c2", n0, A, d, False); d["reference_0370"] = "trait de 18 cm : ligne de 62,08 cm, saut 10,21 cm"
                raz(); shot_("c2_auto_path_%s_apres_W" % kind); zoom("c2_auto_path_%s_de_pres" % kind, 45.0 if kind == "romain" else 40.0); pal.auto_path.setChecked(False); pump()
            except Exception:
                d["erreur"] = traceback.format_exc()
            step(d)

        d = {"etape": "d_polyline_face_vers_cote"}
        try:
            d["purge"] = purge(); cam_romain("romain"); c.select_tool(S.TRACE); pump(); n0 = names(); d["cote_avant"] = lf.frame.name
            cib = [front(-8.0, 112.0)] + [side(112.0, z) for z in (16.0, 6.0, -4.0, -9.0)]
            d["cibles"] = [None if P is None else r3(P) for P in cib]; cib = [P for P in cib if P is not None]
            A = clics_px([wpx(P) for P in cib], d); d["avant_W"] = st(); d["ancres_z"] = [round(P[2], 2) for P in A]; d["points_de_l_autre_cote_z_negatif"] = sum(1 for P in A if P[2] < 0)
            d["ecart_ancre_cible_cm"] = [round(math.dist(u, w), 3) for u, w in zip(A, cib)] if len(A) == len(cib) else None
            move((wpx(cib[2])[0], wpx(cib[2])[1] + 260)); shot_("d1_face_vers_cote_avant_W")
            node, v = fin_trace("d", n0, A, d, True); d["cote_apres"] = lf.frame.name; raz(); shot_("d2_face_vers_cote_apres_W")
            try:
                cmds.viewPlace("persp", eye=(-150.0, 118.0, 5.0), lookAt=(-20.0, 112.0, 5.0), up=(0.0, 1.0, 0.0)); shot_("d3_face_vers_cote_vue_de_cote")
            finally:
                cmds.xform("persp", ws=True, matrix=V["M"]); cmds.refresh(force=True)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "f_cercle_start"}
        try:
            d["purge"] = purge(); cam_romain("face"); d["boutons"] = [pal.circle_center.text(), pal.circle_edge.text(), pal.circle_corner.text()]
            c.select_tool(S.CIRCLE); pump(); pal.fit.setChecked(True); pump(); d["ligne_From_active"] = bool(pal.from_row.isEnabled()); d["fit_scan_coche"] = bool(pal.fit.isChecked()); d["scan_fit"] = bool(s.settings.scan_fit)
            pal.circle_corner.click(); pump(); d["circle_from_avec_fit"] = s.settings.circle_from; d["fit_coche_apres_clic_Start"] = bool(pal.fit.isChecked()); d["scan_fit_apres_clic_Start"] = bool(s.settings.scan_fit)
            if s.settings.circle_from != "corner":
                pal.fit.setChecked(False); pump(); d["fit_decoche_pour_l_essai"] = True; d["ligne_From_active_sans_fit"] = bool(pal.from_row.isEnabled())
                pal.circle_corner.click(); pump()
            d["circle_from"] = s.settings.circle_from; d["message_mode"] = s.message; n0 = names()
            Pa = front(-14.0, 124.0); a = wpx(Pa); z = (a[0] + 260.0, a[1] + 170.0)
            ua = ptr(a[0], a[1]).world; ub = ptr(z[0], z[1]).world; d["depart_uv"] = r3(ua); d["arrivee_uv"] = r3(ub)
            cpress(a)
            for i in range(1, 9): cdrag((a[0] + (z[0] - a[0]) * i / 8.0, a[1] + (z[1] - a[1]) * i / 8.0))
            d["message_pendant"] = s.message; shot_("f1_cercle_start_pendant"); crelease(z); pump(2); p = s.pending; d["apres"] = st()
            if p is not None and len(p.points) >= 2:
                ce, rim = p.points[0], p.points[1]; r = math.hypot(rim[0] - ce[0], rim[1] - ce[1]); dx, dy = ub[0] - ua[0], ub[1] - ua[1]; cote = max(abs(dx), abs(dy))
                d["centre_uv"] = r3(ce); d["rayon"] = round(r, 3); d["cote_du_carre"] = round(cote, 3); d["rayon_attendu"] = round(cote / 2.0, 3)
                att = (ua[0] + math.copysign(cote / 2.0, dx), ua[1] + math.copysign(cote / 2.0, dy)); d["centre_attendu_uv"] = r3(att)
                d["ecart_centre"] = round(math.hypot(ce[0] - att[0], ce[1] - att[1]), 4)
                d["depart_sur_le_coin_du_carre"] = bool(abs(abs(ce[0] - ua[0]) - r) < 0.02 and abs(abs(ce[1] - ua[1]) - r) < 0.02)
            move((a[0] - 200, a[1] - 200)); shot_("f2_cercle_start_pose")
            ci = valider(n0, d)
            if ci:
                v = data_of(ci); d["mesure"] = mesure([tuple(q) for q in v["draw3d"]]) if v and v.get("draw3d") else None
            raz(); shot_("f3_cercle_apres_W"); zoom("f3_cercle_apres_W_de_pres", 35.0)
            pal.circle_center.click(); pump()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "f_cercle_zone_plate"}
        try:
            d["purge"] = purge(); cam_romain("face"); d["boutons"] = [pal.circle_center.text(), pal.circle_edge.text(), pal.circle_corner.text()]
            c.select_tool(S.CIRCLE); pump(); d["ligne_From_active"] = bool(pal.from_row.isEnabled()); d["fit_scan_coche"] = bool(pal.fit.isChecked()); d["scan_fit"] = bool(s.settings.scan_fit)
            pal.circle_corner.click(); pump(); d["circle_from_avec_fit"] = s.settings.circle_from
            if s.settings.circle_from != "corner":
                pal.fit.setChecked(False); pump(); d["fit_decoche_pour_l_essai"] = True; d["ligne_From_active_sans_fit"] = bool(pal.from_row.isEnabled())
                pal.circle_corner.click(); pump()
            d["circle_from"] = s.settings.circle_from; d["message_mode"] = s.message; n0 = names()
            Pa = front(-9.6, 118.3); a = wpx(Pa); z = (a[0] + 100.0, a[1] + 75.0)
            ua = ptr(a[0], a[1]).world; ub = ptr(z[0], z[1]).world; d["depart_uv"] = r3(ua); d["arrivee_uv"] = r3(ub)
            cpress(a)
            for i in range(1, 9): cdrag((a[0] + (z[0] - a[0]) * i / 8.0, a[1] + (z[1] - a[1]) * i / 8.0))
            d["message_pendant"] = s.message; shot_("plat_f1_cercle_start_pendant"); crelease(z); pump(2); p = s.pending; d["apres"] = st()
            if p is not None and len(p.points) >= 2:
                ce, rim = p.points[0], p.points[1]; r = math.hypot(rim[0] - ce[0], rim[1] - ce[1]); dx, dy = ub[0] - ua[0], ub[1] - ua[1]; cote = max(abs(dx), abs(dy))
                d["centre_uv"] = r3(ce); d["rayon"] = round(r, 3); d["cote_du_carre"] = round(cote, 3); d["rayon_attendu"] = round(cote / 2.0, 3)
                att = (ua[0] + math.copysign(cote / 2.0, dx), ua[1] + math.copysign(cote / 2.0, dy)); d["centre_attendu_uv"] = r3(att)
                d["ecart_centre"] = round(math.hypot(ce[0] - att[0], ce[1] - att[1]), 4)
                d["depart_sur_le_coin_du_carre"] = bool(abs(abs(ce[0] - ua[0]) - r) < 0.02 and abs(abs(ce[1] - ua[1]) - r) < 0.02)
            move((a[0] - 200, a[1] - 200)); shot_("plat_f2_cercle_start_pose")
            ci = valider(n0, d)
            if ci:
                v = data_of(ci); d["mesure"] = mesure([tuple(q) for q in v["draw3d"]]) if v and v.get("draw3d") else None
            raz(); shot_("plat_f3_cercle_apres_W"); zoom("plat_f3_cercle_apres_W_de_pres", 35.0)
            pal.circle_center.click(); pump()
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "g_couleurs"}
        try:
            d["palette_accent"] = palmod.GREEN; d["scene_COLOR"] = list(scmod.COLOR); d["vue_BORD"] = list(dv.BORD); d["vue_ACTIVE"] = list(dv.ACTIVE)
            c.select_tool(S.CURVE); pump(); d["palette_png"] = bool(pal.grab().save(os.path.join(out_dir, "g_palette.png")))
            d["palette_taille"] = [pal.width(), pal.height()]
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.cmds = real_cmds; del c._cursor_over_view
    except Exception:
        pass
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    out["termine"] = True
    save()
