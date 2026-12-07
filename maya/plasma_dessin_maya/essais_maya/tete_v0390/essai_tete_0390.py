# Essai 0.39.0 : modes de Draw Curve (Round, Pen, Arcs, Lazy) et Freehand autour de la plaque du viseur.
import dataclasses, json, math, os, time, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui

HEAD = r"C:\Users\wzx\Dropbox\UNIFORGE\01_PROJECTS\PLASMA-ORKS\NEONS BOSS\HEAD B\HEAD_GPT_Origin.obj"
SNAP = True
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

        # ---- 0.38.4 : 3 courbes fermees autour de la plaque du viseur, trace en edition contre draw3d enregistre
        REC = {"calls": []}
        vrai_drape = lf.drape_preview
        def espion(points, closed=False, moving=False):
            r = vrai_drape(points, closed, moving=moving)
            try:
                REC["calls"].append({"n_in": len(points), "closed": bool(closed), "moving": bool(moving), "t": time.perf_counter(),
                                     "line": [tuple(float(x) for x in q) for q in r]})
                del REC["calls"][:-40]
            except Exception:
                pass
            return r
        lf.drape_preview = espion
        out["espion_pose_sur"] = "lifter.drape_preview (instance, essai seulement)"

        def cam_plaque():
            cmds.modelPanel(panel, e=True, camera="persp"); cmds.setAttr("perspShape.focalLength", 35.0)
            cmds.viewPlace("persp", eye=(-21.3, 122.8, 61.0), lookAt=(-6.0, 118.5, 25.0), up=(0.0, 1.0, 0.0))
            V["M"] = cmds.xform("persp", q=True, ws=True, matrix=True); V["kind"] = "plaque"
            cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False, polymeshes=True, useDefaultMaterial=True, displayLights="default")
            cmds.setFocus(panel); cmds.refresh(force=True); V["view"] = omui.M3dView.active3dView()
            fn = om.MFnCamera(V["view"].getCamera()); e = fn.eyePoint(om.MSpace.kWorld); l = om.MVector(fn.viewDirection(om.MSpace.kWorld)).normal()
            V["eye"] = (e.x, e.y, e.z); V["look"] = (l.x, l.y, l.z)

        def y_haut(x):
            for i in range(len(ZONE) - 1):
                (x0, y0), (x1, y1) = ZONE[i], ZONE[i + 1]
                if x0 <= x <= x1: return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
            return ZONE[0][1] if x < ZONE[0][0] else ZONE[-1][1]
        def bas_de_plaque(x):
            yt = y_haut(x) - 0.4; P = front(x, yt)
            if P is None: return yt, yt - 2.0, None
            z = P[2]; y = yt
            while y > yt - 4.0:
                y -= 0.1; Q = front(x, y)
                if Q is None or abs(Q[2] - z) > 0.5: break
                z = Q[2]
            yb = y + 0.3
            if yt - yb < 1.0: yb = yt - 2.0
            return yt, yb, round(P[2], 2)
        XS = [-11.1, -9.9, -7.2, -5.0, -2.6, -1.8]
        BAS = {-11.1: 116.6, -9.9: 117.0, -7.2: 118.0, -5.0: 117.9, -2.6: 117.0, -1.8: 116.7}   # lancement 2 : bord bas de la plaque, au-dessus de la bague de la lentille
        B = {x: (y_haut(x) - 0.3, BAS[x], (front(x, BAS[x]) or (0, 0, None))[2]) for x in XS}
        out["plaque"] = {str(x): [round(B[x][0], 2), round(B[x][1], 2), B[x][2]] for x in XS}
        COINS = [front(x, B[x][0]) for x in XS] + [front(x, B[x][1]) for x in reversed(XS)]
        COINS = [P for P in COINS if P is not None]
        out["coins_boucle"] = [r3(P) for P in COINS]

        def boucle_px(ferme_a=0.92):
            cp = [wpx(P) for P in COINS]; cp = cp + [cp[0]]; tr = []
            for i in range(len(cp) - 1):
                for k in range(10): tr.append((cp[i][0] + (cp[i + 1][0] - cp[i][0]) * k / 10.0, cp[i][1] + (cp[i + 1][1] - cp[i][1]) * k / 10.0))
            tr = tr[:max(4, int(len(tr) * ferme_a))] if ferme_a < 1.0 else tr + [cp[0]]
            return [q for q in tr if getattr(ptr(q[0], q[1]).world, "p3", None) is not None]
        def affiche(apres_t):
            """Ligne dessinee par la vue au dernier rafraichissement (appels hors geste)."""
            L = [k for k in REC["calls"] if k["t"] >= apres_t and not k["moving"] and len(k["line"]) >= 8]
            if not L: return None, {"appels": len([k for k in REC["calls"] if k["t"] >= apres_t])}
            k = max(L, key=lambda q: len(q["line"]))
            return k["line"], {"appels": len(L), "points_entree": k["n_in"], "closed": k["closed"], "points_ligne": len(k["line"])}
        def ecart(A, Bb):
            if not A or not Bb: return None
            d = {"points": [len(A), len(Bb)]}
            if len(A) == len(Bb): d["max_point_a_point_cm"] = round(max(math.dist(u, w) for u, w in zip(A, Bb)), 4)
            def dseg(P, U, W):
                v = sub(W, U); L2 = dot(v, v); t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, dot(sub(P, U), v) / L2))
                return math.dist(P, (U[0] + v[0] * t, U[1] + v[1] * t, U[2] + v[2] * t))
            def vers(X, Y): return max(min(dseg(P, Y[i], Y[i + 1]) for i in range(len(Y) - 1)) for P in X)
            d["max_a_la_ligne_cm"] = round(max(vers(A, Bb), vers(Bb, A)), 4)
            return d
        def marges(L3):
            """Points a plus de 0,5 cm derriere / devant le scan, sur le rayon de la camera."""
            eye = V["eye"]; der, dev, pire_der, pire_dev = 0, 0, 0.0, 0.0
            for P in L3:
                v = sub(P, eye); dist = math.sqrt(dot(v, v)); h = lf.surface.ray_hit(eye, (v[0] / dist, v[1] / dist, v[2] / dist))
                if h is None: continue
                m = math.dist(eye, tuple(float(x) for x in h[0])) - dist
                if m < -0.5: der += 1
                if m > 0.5: dev += 1
                pire_der = min(pire_der, m); pire_dev = max(pire_dev, m)
            return {"points": len(L3), "derriere_plus_de_0_5_cm": der, "devant_plus_de_0_5_cm": dev, "pire_derriere_cm": round(-pire_der, 3), "pire_devant_cm": round(pire_dev, 3)}
        def cv_maya(node):
            try:
                L = []
                for sh in cmds.listRelatives(cmds.ls(node, long=True)[0], allDescendents=True, type="nurbsCurve", fullPath=True) or []:
                    n = cmds.getAttr(sh + ".spans") + cmds.getAttr(sh + ".degree")
                    L.append([tuple(cmds.pointPosition("%s.cv[%d]" % (sh, i), world=True)) for i in range(n)])
                return max(L, key=len) if L else None
            except Exception:
                return None
        def ailleurs():
            w_, h_ = V["view"].portWidth(), V["view"].portHeight()
            for fx, fy in ((0.30, 0.85), (0.25, 0.70), (0.80, 0.50)):
                a = (w_ * fx, h_ * fy)
                if getattr(ptr(a[0], a[1]).world, "p3", None) is not None: return a
            return None
        def suite(tag, n0, d):
            """Edition avant W, W (edition auto), sortie par un clic ailleurs ; ecarts entre trace affiche et draw3d."""
            p = s.pending; d["pending"] = st(); d["ferme_avant_W"] = None if p is None else bool(getattr(p, "closed", False))
            loin = ailleurs(); d["clic_ailleurs_px"] = None if loin is None else [round(loin[0]), round(loin[1])]
            t0 = time.perf_counter(); move(loin or (60, 60)); pump(4); shot_(tag + "1_en_dessin_avant_W"); D1, d["affiche_avant_W"] = affiche(t0)
            node = valider(n0, d)
            if not node: d["pas_de_noeud"] = True; return
            v1 = data_of(node); S1 = [tuple(q) for q in v1["draw3d"]]
            d["edition_auto_apres_W"] = s.editing is not None
            if s.editing is None:
                cmds.select(cmds.ls(node, long=True)[0], replace=True); pump(10)
                if s.editing is None: d["edit_selected"] = bool(c.edit_selected()); pump(2)
                cmds.select(clear=True); d["edition_forcee"] = s.editing is not None
            t0 = time.perf_counter(); move(loin or (60, 60)); pump(4); shot_(tag + "2_en_edition"); D2, d["affiche_en_edition"] = affiche(t0)
            d["etat_en_edition"] = st()
            if loin is not None:
                cclick(loin); d["apres_clic_ailleurs"] = st(); d["sorti_par_le_clic"] = s.editing is None
            if s.editing is not None: d["sortie_par_W"] = bool(s.on_key(S.VALIDATE))
            raz()
            v2 = data_of(node) if node in names() else None
            if v2 is None: d["noeud_disparu_apres_sortie"] = True; return
            S2 = [tuple(q) for q in v2["draw3d"]]
            shot_(tag + "3_apres_sortie")
            d["ecart_affiche_avant_W_vs_enregistre_a_W"] = ecart(D1, S1)
            d["ecart_affiche_en_edition_vs_enregistre_apres_sortie"] = ecart(D2, S2)
            d["ecart_affiche_avant_W_vs_enregistre_apres_sortie"] = ecart(D1, S2)
            d["ecart_enregistre_a_W_vs_apres_sortie"] = ecart(S1, S2)
            cv = cv_maya(node); d["ecart_courbe_maya_vs_draw3d"] = ecart(cv, S2) if cv else None
            su = v2.get("surface") or {}; an = su.get("anchors3d") or []
            d["ferme_enregistre"] = v2.get("closed"); d["type"] = v2.get("type"); d["points"] = len(v2.get("points") or []); d["points3d"] = len(su.get("points3d") or [])
            d["ancres_enregistrees"] = sum(1 for a in an if a); d["points_de_courbe"] = len((v2.get("curve") or {}).get("points") or []) or None
            d["marges_enregistre"] = marges(S2); d["marges_affiche_en_edition"] = marges(D2) if D2 else None
            d["mesure_apres_sortie"] = mesure(S2 + ([S2[0]] if v2.get("closed") and S2 else []))
            if D2: d["mesure_affiche_en_edition"] = mesure(D2)
            d["portee_8pct"] = {"taille_scan": getattr(lf.surface, "size", None)}

        # ---- 0.39.0 : rangee Mode de Draw Curve (Round, Pen, Arcs, Lazy)
        MODS = {"shift": False, "ctrl": False}
        vrai_pointer = c._make_pointer
        def pointer_mods(*a, **k):
            r = vrai_pointer(*a, **k)
            if MODS["shift"] or MODS["ctrl"]: r = dataclasses.replace(r, shift=bool(MODS["shift"] or r.shift), ctrl=bool(MODS["ctrl"] or r.ctrl))
            return r
        c._make_pointer = pointer_mods
        C5 = [COINS[i] for i in (1, 4, 7, 9, 10)]
        out["clics_5"] = [r3(P) for P in C5]
        NOMS = ("points", "pen", "rounded", "arcs", "lazy")
        def mode(nom, d):
            c.select_tool(S.CURVE); pump(); pal.auto_path.setChecked(False); pump()
            b_ = pal.curve_modes[NOMS.index(nom)]; d["bouton"] = b_.text(); b_.click(); pump(2)
            d["curve_mode"] = s.settings.curve_mode; d["message_mode"] = s.message; d["rangee_mode_visible"] = bool(pal.curve_mode_row.isVisible())
        def px_uv(q): return wpx(tuple(lf.to3d(q)))
        def angles2d(L, closed):
            A = []; n = len(L); rng = range(n) if closed else range(1, n - 1)
            for i in rng:
                u = (L[i][0] - L[i - 1][0], L[i][1] - L[i - 1][1]); w = (L[(i + 1) % n][0] - L[i][0], L[(i + 1) % n][1] - L[i][1])
                lu, lw = math.hypot(*u), math.hypot(*w)
                A.append((i, math.degrees(math.acos(max(-1.0, min(1.0, (u[0] * w[0] + u[1] * w[1]) / (lu * lw))))) if lu > 1e-9 and lw > 1e-9 else 0.0))
            return A

        d = {"etape": "p_palette_mode"}
        try:
            d["purge"] = purge(); cam_plaque(); c.select_tool(S.CURVE); pump(4)
            d["boutons_mode"] = [b_.text() for b_ in pal.curve_modes]; d["rangee_mode_visible"] = bool(pal.curve_mode_row.isVisible()); d["mode_au_depart"] = s.settings.curve_mode
            d["palette_png"] = bool(pal.grab().save(os.path.join(out_dir, "p_palette_mode.png"))); d["palette_taille"] = [pal.width(), pal.height()]
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "1_round"}
        try:
            d["purge"] = purge(); cam_plaque(); shot_("0_plaque_camera"); mode("rounded", d); n0 = names()
            px = [wpx(P) for P in C5]; A = clics_px(px, d); p = s.pending
            cclick(px[0]); p = s.pending; d["clic_sur_le_1er_point"] = {"ferme": bool(p.closed), "points": len(p.points), "message": s.message}
            d["rayon_par_defaut_cm"] = round(p.bevel_radius(), 4); d["mode_du_dessin"] = p.mode; d["points_de_ligne_2d"] = len(p.polyline()[0])
            move((60, 60)); pump(4); shot_("1a_round_rayon_par_defaut")
            g_ = p.bevel_grip(); d["poignee_sable"] = None if g_ is None else r3(g_)
            if g_ is not None:
                fr = p._round_frame(); a = px_uv(g_); co = px_uv(fr[0]); v = (a[0] - co[0], a[1] - co[1]); L = math.hypot(*v) or 1.0
                z = (a[0] + v[0] / L * 45.0, a[1] + v[1] / L * 45.0); d["glisser_poignee_px"] = [round(a[0]), round(a[1]), round(z[0]), round(z[1])]
                cglisse(a, z); p = s.pending; d["rayon_apres_poignee_cm"] = round(p.bevel_radius(), 4); d["message_apres_poignee"] = s.message; d["rayon_max_du_coin_cm"] = round(p._round_frame()[3], 4)
            suite("1b_round_", n0, d)
            v = data_of(d["cree"][0]) if d.get("cree") and d["cree"][0] in names() else None
            if v: d["courbe_enregistree"] = {k: v["curve"].get(k) for k in ("mode", "radius", "corners", "segments")}
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        d = {"etape": "2_pen"}
        try:
            d["purge"] = purge(); cam_plaque(); mode("pen", d); n0 = names()
            px = [wpx(P) for P in C5[:4]]
            cclick(px[0]); cclick(px[1])
            for i in (2, 3):
                nx = px[(i + 1) % 4]; v = (nx[0] - px[i][0], nx[1] - px[i][1]); L = math.hypot(*v) or 1.0
                cglisse(px[i], (px[i][0] + v[0] / L * 70.0, px[i][1] + v[1] / L * 70.0))
            p = s.pending; d["points"] = len(p.points); d["mode_du_dessin"] = p.mode; d["message"] = s.message
            d["tangentes"] = {str(k): r3(v) for k, v in sorted(p.tangents.items())}; d["coins"] = [i for i in range(len(p.points)) if p.tangents.get(i) == (0.0, 0.0)]
            H = dict(p.curve_handles()); d["poignees"] = [list(k) for k in H]
            move((60, 60)); pump(4); shot_("2a_pen_avant_cassure")
            k_out, k_in = ("t", 2, 1), ("t", 2, -1)
            if k_out in H and k_in in H:
                a = px_uv(H[k_out]); z = (a[0] + 35.0, a[1] + 55.0); avant = (H[k_out], H[k_in])
                MODS["ctrl"] = True
                try: cglisse(a, z)
                finally: MODS["ctrl"] = False
                p = s.pending; H2 = dict(p.curve_handles()); d["message_cassure"] = s.message; d["tin"] = {str(k): r3(v) for k, v in p.tin.items()}
                d["poignee_tiree_deplacee_cm"] = round(math.dist(avant[0], H2[k_out]), 4) if k_out in H2 else None
                d["autre_poignee_deplacee_cm"] = round(math.dist(avant[1], H2[k_in]), 4) if k_in in H2 else None
            else:
                d["poignees_du_point_2_absentes"] = True
            suite("2b_pen_", n0, d)
            v = data_of(d["cree"][0]) if d.get("cree") and d["cree"][0] in names() else None
            if v: d["courbe_enregistree"] = {k: v["curve"].get(k) for k in ("mode", "tin", "segments")}
        except Exception:
            d["erreur"] = traceback.format_exc()
        finally:
            MODS["ctrl"] = False
        step(d)

        d = {"etape": "3_arcs"}
        try:
            d["purge"] = purge(); cam_plaque(); mode("arcs", d); n0 = names()
            px = [wpx(P) for P in C5]
            for i, a in enumerate(px):
                MODS["shift"] = (i == 3)
                try: cclick(a)
                finally: MODS["shift"] = False
            p = s.pending; d["points"] = len(p.points); d["droits"] = sorted(p.straight); d["mode_du_dessin"] = p.mode; d["message"] = s.message; d["segments"] = p.segments
            L2, cl = p.polyline(); d["points_de_ligne_2d"] = len(L2); A2 = angles2d(L2, cl)
            idx = {}
            for k, q in enumerate(p.points):
                j = min(range(len(L2)), key=lambda t: math.dist(L2[t], q)); idx[k] = j
            d["indice_des_clics_sur_la_ligne"] = idx; amap = dict(A2)
            d["angle_2d_max_deg"] = round(max(a for _, a in A2), 2); d["angle_2d_aux_points_cliques_deg"] = {str(k): round(amap[j], 2) for k, j in idx.items() if j in amap}
            pieces = []; ks = sorted(idx.values())
            for a_, b_ in zip(ks[:-1], ks[1:]):
                seg = [math.dist(L2[t], L2[t + 1]) for t in range(a_, b_)]; ang = [amap[t] for t in range(a_ + 1, b_) if t in amap]
                pieces.append({"aretes": len(seg), "arete_min_cm": round(min(seg), 4), "arete_max_cm": round(max(seg), 4), "angle_min_deg": round(min(ang), 2) if ang else None, "angle_max_deg": round(max(ang), 2) if ang else None})
            d["pieces"] = pieces
            suite("3_arcs_", n0, d)
            v = data_of(d["cree"][0]) if d.get("cree") and d["cree"][0] in names() else None
            if v: d["courbe_enregistree"] = {k: v["curve"].get(k) for k in ("mode", "straight", "segments")}
        except Exception:
            d["erreur"] = traceback.format_exc()
        finally:
            MODS["shift"] = False
        step(d)

        d = {"etape": "4_lazy"}
        try:
            d["purge"] = purge(); cam_plaque(); mode("lazy", d); n0 = names()
            base = boucle_px(1.0); tr = []
            for i, q in enumerate(base):
                if 0 < i < len(base) - 1:
                    t = (base[i + 1][0] - base[i - 1][0], base[i + 1][1] - base[i - 1][1]); L = math.hypot(*t) or 1.0; sg = 5.0 if i % 2 else -5.0
                    q = (q[0] - t[1] / L * sg, q[1] + t[0] / L * sg)
                tr.append(q)
            tr = [q for q in tr if getattr(ptr(q[0], q[1]).world, "p3", None) is not None]
            d["trait_points"] = len(tr); d["zigzag_px"] = 5; d["ecart_fin_debut_du_trait_px"] = round(math.dist(tr[0], tr[-1]), 1)
            d["trait_ecran_px"] = round(sum(math.dist(tr[i], tr[i + 1]) for i in range(len(tr) - 1)), 1); d["trait_sans_zigzag_px"] = round(sum(math.dist(base[i], base[i + 1]) for i in range(len(base) - 1)), 1)
            cpress(tr[0])
            for k, q in enumerate(tr[1:]):
                cdrag(q)
                if k == len(tr) // 2: pump(2); shot_("4a_lazy_pendant_le_trait")
            crelease(tr[-1]); pump(2); d["apres_le_trait"] = st(); p = s.pending
            d["ferme_au_relache"] = None if p is None else bool(p.closed); d["message_au_relache"] = s.message; d["mode_du_dessin"] = None if p is None else p.mode
            suite("4b_lazy_", n0, d)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        try:
            del c._make_pointer
        except Exception:
            pass
        pal.curve_modes[0].click(); pump(2)

        d = {"etape": "5_freehand"}
        try:
            d["purge"] = purge(); cam_plaque(); c.select_tool(S.FREEHAND); pump(); d["freehand_auto"] = bool(s.settings.freehand_auto); n0 = names()
            tr = boucle_px(1.0); d["trait_points"] = len(tr); d["ecart_fin_debut_du_trait_px"] = round(math.dist(tr[0], tr[-1]), 1)
            BRUT = [tuple(float(x) for x in ptr(q[0], q[1]).world.p3) for q in tr]
            cpress(tr[0])
            for q in tr[1:]: cdrag(q)
            crelease(tr[-1]); pump(2); d["apres_le_trait"] = st(); p = s.pending
            d["ferme_au_relache"] = bool(getattr(p, "closed", False)); d["message_au_relache"] = s.message; d["points_de_controle"] = None if p.ctrl is None else len(p.ctrl); d["segments_au_relache"] = p.segments
            def fiche(Sx, v, D):
                su = v.get("surface") or {}; an = su.get("anchors3d") or []; f = {}
                f["ferme"] = v.get("closed"); f["points_enregistres"] = len(v.get("points") or []); f["points_de_ligne_draw3d"] = len(Sx); f["ancres"] = sum(1 for a in an if a); f["ancres_liste"] = len(an)
                f["ecart_au_trait_brut_sur_le_scan_cm"] = ecart(Sx + [Sx[0]], BRUT); f["offset"] = lf.offset
                px = [wpx(P) for P in Sx]; f["ecart_max_au_trait_a_l_ecran_px"] = round(max(min(seg_px(q, tr[i], tr[i + 1]) for i in range(len(tr) - 1)) for q in px), 1)
                f["ecart_affiche_vs_enregistre"] = ecart(D, Sx) if D else None
                f["mesure"] = mesure(Sx + ([Sx[0]] if v.get("closed") else [])); f["marges"] = marges(Sx)
                return f
            loin = ailleurs(); t0 = time.perf_counter(); move(loin or (60, 60)); pump(4); shot_("5a_freehand_avant_W"); D1, d["affiche_avant_W"] = affiche(t0)
            node = valider(n0, d); v1 = data_of(node); S1 = [tuple(q) for q in v1["draw3d"]]; d["edition_auto_apres_W"] = s.editing is not None
            t0 = time.perf_counter(); move(loin or (60, 60)); pump(4); shot_("5b_freehand_en_edition"); D2, d["affiche_en_edition"] = affiche(t0)
            d["enregistre_a_W"] = fiche(S1, v1, D2)
            p = s.pending; seg0 = pal.segments.value(); d["segments_avant"] = {"palette": seg0, "pending": None if p is None else p.segments, "actif": bool(pal.segments.isEnabled())}
            pal.segments.setValue(seg0 - 10); pump(4); p = s.pending; d["segments_apres"] = {"palette": pal.segments.value(), "pending": None if p is None else p.segments, "message": s.message}
            t0 = time.perf_counter(); move(loin or (60, 60)); pump(4); shot_("5c_freehand_segments_moins_10"); D3, d["affiche_apres_segments"] = affiche(t0)
            if loin is not None:
                cclick(loin); d["apres_clic_ailleurs"] = st(); d["sorti_par_le_clic"] = s.editing is None
            if s.editing is not None: d["sortie_par_W"] = bool(s.on_key(S.VALIDATE))
            raz(); v2 = data_of(node); S2 = [tuple(q) for q in v2["draw3d"]]; shot_("5d_freehand_apres_sortie")
            d["enregistre_apres_segments_moins_10"] = fiche(S2, v2, D3)
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)
        try:
            del lf.drape_preview
        except Exception:
            pass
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
