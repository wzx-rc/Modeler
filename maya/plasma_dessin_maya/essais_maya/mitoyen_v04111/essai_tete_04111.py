# Essai 0.41.8 / WZX Retopo 0.2.8 : arete partagee (forme A + traits voisins) sur la tete.
import dataclasses, json, math, os, time, traceback
from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui

HEAD = r"C:\Users\wzx\Dropbox\UNIFORGE\01_PROJECTS\PLASMA-ORKS\NEONS BOSS\HEAD B\HEAD_GPT_Origin.obj"
# camera de Romain (releve etat_maya_scan_1448.json), plaque de la machoire
CAM_M = [0.4289351334031424, 0.0, 0.9033352928633025, 0.0, -0.013584369696783375, 0.9998869226589764, 0.006450332976162292, 0.0,
         -0.9032331461103327, -0.015038015014032045, 0.4288866305587855, 0.0, -109.54939392171644, 78.82790633953682, 79.72124973757431, 1.0]
CENTRE = (-23.6, 92.0, 3.0)


def run(out_dir, log):
    import plasma_dessin
    import plasma_dessin.maya_tool.bench as b
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.maya_tool import retopo_ui
    from plasma_dessin.core import session as S
    from PySide6 import QtWidgets, QtCore, QtGui
    import maya.utils
    b._OUT[0] = out_dir
    out = {"version": [plasma_dessin.__version__, plasma_dessin.RETOPO_VERSION], "etapes": [], "erreurs": []}
    path = os.path.join(out_dir, "essai.json")

    def save():
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False, default=str)

    def step(d):
        out["etapes"].append(d); save(); log("%s : %s" % (d["etape"], json.dumps(d, default=str, ensure_ascii=False)[:700]))

    def r3(p): return [round(float(v), 3) for v in p]

    cmds.file(new=True, force=True)
    panel = "modelPanel4"
    pal = retopo_ui.show()
    c = ctl.get(); s = c.session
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
    def ptr(x, y): return c._make_pointer(V["view"], root(), x, y)
    def move(a):
        c._moving, c._move_view = True, V["view"]
        try: s.on_move(ptr(a[0], a[1]))
        finally: c._moving = False
    def pump(n=6):
        for _ in range(n):
            QtWidgets.QApplication.processEvents(); maya.utils.processIdleEvents()
    def cpress(a): move(a); POS["anchor"] = a; POS["drag"] = a; c._ctx_press()
    def crelease(a): POS["drag"] = a; c._ctx_release()
    def cclick(a): cpress(a); crelease(a); pump(2)
    def touche(k):
        r = root(); got = {}
        for nm, t in (("override", QtCore.QEvent.ShortcutOverride), ("press", QtCore.QEvent.KeyPress), ("release", QtCore.QEvent.KeyRelease)):
            ev = QtGui.QKeyEvent(t, k, QtCore.Qt.NoModifier)
            if nm == "override": ev.ignore()
            ret = QtWidgets.QApplication.sendEvent(r, ev); got[nm] = [bool(ret), bool(ev.isAccepted())]
        pump(2); return got
    def comps(): return {k["name"]: k for k in c.scene.components()}
    def st():
        p = s.pending
        return {"outil": s.tool, "drawing": bool(s.drawing), "pending": None if p is None else p.kind, "points": None if p is None else len(p.points),
                "editing": s.editing, "message": (s.message or "")[:140], "actif": bool(c.active)}
    def raz():
        for _ in range(3):
            try:
                if s.pending is not None or s.editing is not None: s.on_key(S.CANCEL)
            except Exception: pass
        cmds.select(clear=True); pump(2)
    def data_of(name):
        node = cmds.ls(name, long=True)[0]
        for n in [node] + (cmds.listRelatives(node, allDescendents=True, fullPath=True) or []):
            if cmds.attributeQuery("plasmaData", node=n, exists=True):
                try:
                    v = json.loads(cmds.getAttr(n + ".plasmaData"))
                    if isinstance(v, dict) and v.get("draw3d"): return v
                except Exception: pass
        return None
    def shot_(tag):
        try:
            c._refresh_views(); cmds.refresh(force=True); b._shot(tag)
        except Exception:
            out["erreurs"].append(traceback.format_exc())
    def cam():
        cmds.modelPanel(panel, e=True, camera="persp"); cmds.setAttr("perspShape.focalLength", 35.0)
        cmds.xform("persp", ws=True, matrix=CAM_M)
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False, polymeshes=True, useDefaultMaterial=True, displayLights="default")
        cmds.setFocus(panel); cmds.refresh(force=True); V["view"] = omui.M3dView.active3dView()
        V["M"] = cmds.xform("persp", q=True, ws=True, matrix=True)
    def avancer(dist):
        M = list(V["M"]); l = (0.9032331461103327, 0.015038015014032045, -0.4288866305587855)
        M[12] += l[0] * dist; M[13] += l[1] * dist; M[14] += l[2] * dist
        cmds.xform("persp", ws=True, matrix=M); cmds.refresh(force=True); V["view"] = omui.M3dView.active3dView()
    def gros_plan(tag):
        tr = [cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in meshes_fill()]
        if not tr: return
        cmds.select(tr, replace=True); cmds.viewFit("persp", fitFactor=0.85); cmds.refresh(force=True); V["view"] = omui.M3dView.active3dView(); pump(2)
        shot_(tag); cmds.select(clear=True); pump(2); shot_(tag + "_sans_selection")
    def meshes_fill():
        r = []
        for m in cmds.ls(type="mesh", long=True, noIntermediate=True) or []:
            if "|PLASMA_lines" in m and cmds.nodeType(m) == "mesh": r.append(m)
        return sorted(r)

    def lire(m):
        sel = om.MSelectionList(); sel.add(m); dp = sel.getDagPath(0); fn = om.MFnMesh(dp)
        P = [(p.x, p.y, p.z) for p in fn.getPoints(om.MSpace.kWorld)]
        F = [list(fn.getPolygonVertices(i)) for i in range(fn.numPolygons)]
        return P, F
    def mesure_maillages(ms):
        """Soudure, sommets en T, sommets communs entre maillages."""
        R = {"maillages": len(ms), "detail": []}
        allB = []   # (mesh index, a, b) aretes de bord en positions
        allV = []
        for k, m in enumerate(ms):
            P, F = lire(m)
            ec = {}
            for f in F:
                for i in range(len(f)):
                    e = tuple(sorted((f[i], f[(i + 1) % len(f)]))); ec[e] = ec.get(e, 0) + 1
            bord = [e for e, n in ec.items() if n == 1]
            d = {"nom": m.split("|")[-2], "sommets": len(P), "faces": len(F), "tout_en_quads": all(len(f) == 4 for f in F),
                 "faces_non_quads": sum(1 for f in F if len(f) != 4), "aretes_de_bord": len(bord), "aretes_a_plus_de_2_faces": sum(1 for n in ec.values() if n > 2)}
            try: d["coques"] = cmds.polyEvaluate(m, shell=True)
            except Exception: pass
            # sommets en double (non soudes) dans le meme maillage
            seen = {}; dup = 0
            for p in P:
                key = (round(p[0], 3), round(p[1], 3), round(p[2], 3))
                dup += key in seen; seen[key] = 1
            d["sommets_en_double_a_0_001cm"] = dup
            look = (0.9032331461103327, 0.015038015014032045, -0.4288866305587855); dos = 0; nul = 0
            for f in F:
                nx = ny = nz = 0.0
                for i in range(len(f)):
                    a, bb = P[f[i]], P[f[(i + 1) % len(f)]]
                    nx += (a[1] - bb[1]) * (a[2] + bb[2]); ny += (a[2] - bb[2]) * (a[0] + bb[0]); nz += (a[0] - bb[0]) * (a[1] + bb[1])
                L = math.sqrt(nx * nx + ny * ny + nz * nz)
                if L < 1e-9: nul += 1; continue
                if (nx * look[0] + ny * look[1] + nz * look[2]) / L > 0.0: dos += 1
            d["faces_dos_a_la_camera"] = dos; d["faces_face_a_la_camera"] = len(F) - dos - nul; d["faces_retournees"] = min(dos, len(F) - dos - nul); d["faces_d_aire_nulle"] = nul
            try:
                tr_ = cmds.listRelatives(m, parent=True, fullPath=True)[0]
                d["conteneur"] = tr_.split("|")[-2] if tr_.count("|") > 2 else None
            except Exception: pass
            R["detail"].append(d)
            for a, bb in bord: allB.append((k, P[a], P[bb]))
            bv = set(i for e in bord for i in e)
            for i in bv: allV.append((k, P[i]))
        # sommets de bord en T : sur l'interieur d'une arete de bord (du meme maillage ou d'un autre)
        tj = 0; tj_list = []
        for kv, p in allV:
            for ke, a, bb in allB:
                L2 = sum((bb[i] - a[i]) ** 2 for i in range(3))
                if L2 < 1e-12: continue
                t = sum((p[i] - a[i]) * (bb[i] - a[i]) for i in range(3)) / L2
                if not (0.03 < t < 0.97): continue
                q = [a[i] + t * (bb[i] - a[i]) for i in range(3)]
                if math.dist(p, q) < 0.02:
                    tj += 1; tj_list.append({"sommet_de": kv, "arete_de": ke, "p": r3(p)}); break
        R["sommets_de_bord_en_T"] = tj; R["exemples_T"] = tj_list[:6]
        if len(ms) > 1:
            pairs = {}
            for i in range(len(allV)):
                for j in range(i + 1, len(allV)):
                    if allV[i][0] != allV[j][0] and math.dist(allV[i][1], allV[j][1]) < 0.002:
                        key = "%d-%d" % (allV[i][0], allV[j][0]); pairs[key] = pairs.get(key, 0) + 1
            R["sommets_de_bord_confondus_entre_maillages"] = pairs
            # sommets de bord d'un maillage proches (0,5 cm) du bord d'un autre mais sans jumeau
            orphelins = 0
            for kv, p in allV:
                pres = False; jumeau = False
                for kw, q in allV:
                    if kw == kv: continue
                    dd = math.dist(p, q)
                    if dd < 0.002: jumeau = True; break
                if jumeau: continue
                for ke, a, bb in allB:
                    if ke == kv: continue
                    L2 = sum((bb[i] - a[i]) ** 2 for i in range(3))
                    if L2 < 1e-12: continue
                    t = max(0.0, min(1.0, sum((p[i] - a[i]) * (bb[i] - a[i]) for i in range(3)) / L2))
                    q = [a[i] + t * (bb[i] - a[i]) for i in range(3)]
                    if math.dist(p, q) < 0.05: pres = True; break
                orphelins += pres
            R["sommets_sur_le_bord_d_un_voisin_sans_jumeau"] = orphelins
            ecarts = {}
            for i in range(len(ms)):
                for j in range(len(ms)):
                    if i == j: continue
                    Vi = [p for k, p in allV if k == i]; Vj = [p for k, p in allV if k == j]
                    Ei = [(a, bb) for k, a, bb in allB if k == i]
                    dv = []; de = []
                    for p in Vj:
                        best = 1e9
                        for a, bb in Ei:
                            L2 = sum((bb[x] - a[x]) ** 2 for x in range(3))
                            if L2 < 1e-12: continue
                            t = max(0.0, min(1.0, sum((p[x] - a[x]) * (bb[x] - a[x]) for x in range(3)) / L2))
                            q = [a[x] + t * (bb[x] - a[x]) for x in range(3)]; best = min(best, math.dist(p, q))
                        if best < 1.5:
                            de.append(best); dv.append(min(math.dist(p, q) for q in Vi))
                    if de:
                        de2 = sorted(de); dv2 = sorted(dv)
                        ecarts["%s -> %s" % (R["detail"][j]["nom"], R["detail"][i]["nom"])] = {"sommets_proches": len(de), "a_l_arete_cm_min_med_max": [round(de2[0], 4), round(de2[len(de2) // 2], 4), round(de2[-1], 4)],
                            "au_sommet_cm_min_med_max": [round(dv2[0], 4), round(dv2[len(dv2) // 2], 4), round(dv2[-1], 4)], "sommets_avec_jumeau_a_0_002": sum(1 for x in dv if x < 0.002), "sommets_avec_jumeau_a_0_05": sum(1 for x in dv if x < 0.05)}
            R["ecarts_entre_bords"] = ecarts
        return R

    try:
        ctl.cmds = Proxy(); c._cursor_over_view = lambda: True

        d = {"etape": "0_scan"}
        try:
            t0 = time.time(); cmds.loadPlugin("objExport", quiet=True); avant = set(cmds.ls(assemblies=True, long=True))
            real_cmds.file(HEAD, i=True, type="OBJ", ignoreVersion=True, options="mo=1")
            neufs = [n for n in cmds.ls(assemblies=True, long=True) if n not in avant]; d["import_s"] = round(time.time() - t0, 1)
            ms = cmds.listRelatives(neufs, allDescendents=True, type="mesh", fullPath=True) or []
            tete = cmds.listRelatives(ms[0], parent=True, fullPath=True)[0]; d["tete"] = tete; d["sommets"] = cmds.polyEvaluate(tete, vertex=True)
            if not (cmds.listConnections(ms[0], type="shadingEngine") or []):
                cmds.sets(ms[0], e=True, forceElement="initialShadingGroup")
            cmds.select(tete, replace=True); pump(4); pal.refresh_selection(); pump(2)
            t0 = time.time(); pal.sup_scan.click(); pump(4); d["scan_s"] = round(time.time() - t0, 1)
            cmds.select(clear=True); pump(2)
            d["source"] = pal.source.text(); d["lifter"] = {"nom": lf.name, "actif": bool(lf.active), "offset": lf.offset, "follow_scan": getattr(lf, "follow_scan", None)}
            d["titre_palette"] = retopo_ui.TITLE if hasattr(retopo_ui, "TITLE") else None
            cam(); d["port"] = [V["view"].portWidth(), V["view"].portHeight()]
            d["etat"] = st()
            shot_("0_tete_camera")
        except Exception:
            d["erreur"] = traceback.format_exc()
        step(d)

        H = V["view"].portHeight(); u = H / 12.0
        cx, cy = 0.4094 * V["view"].portWidth(), 0.5584 * H
        def P(dx, dy): return (cx + dx * u, cy + dy * u)
        A_PX = [P(-0.7, 0.7), P(0.7, 0.7), P(0.7, -0.7), P(-0.7, -0.7)]
        out["u_px"] = round(u, 1); out["centre_px"] = [round(cx), round(cy)]

        def outil_pen(d):
            pal.show_mode(0); pump(2)
            pal.tool_buttons[S.CURVE].click(); pump(3)
            if not c.active: c.activate(); pump(2)
            if not s.drawing or s.tool != S.CURVE:
                pal.tool_buttons[S.CURVE].click(); pump(3)
            d["avant_dessin"] = st()
        def clic_note(a, L):
            w = ptr(a[0], a[1]).world; p3 = getattr(w, "p3", None)
            n_avant = len(comps()); cclick(a)
            L.append({"px": [round(a[0]), round(a[1])], "sur_le_scan": p3 is not None, "ancre": None if p3 is None else r3(p3), "apres": st(), "dessins": len(comps()), "dessins_avant": n_avant})
        def valider(n0, d):
            d["touche_W"] = touche(QtCore.Qt.Key_W)
            if not (set(comps()) - n0):
                d["touche_sans_effet"] = True
                try: d["on_key"] = bool(s.on_key(S.VALIDATE))
                except Exception: d["on_key_erreur"] = traceback.format_exc()
                pump(2)
            new = sorted(set(comps()) - n0); d["cree"] = new; d["apres_W"] = st()
            return new[0] if new else None
        def dessiner_ferme(pxs, d):
            outil_pen(d); n0 = set(comps()); L = []
            for a in pxs: clic_note(a, L)
            if s.pending is not None and len(s.pending.points) >= 3:
                clic_note(pxs[0], L); d["ferme_en_cours"] = None if s.pending is None else bool(s.pending.closed)
            d["clics"] = L
            node = valider(n0, d)
            if node:
                v = data_of(node); d["enregistre"] = {"ferme": bool(v.get("closed")), "points_de_force": len((v.get("curve") or {}).get("points") or []), "points_de_ligne": len(v.get("draw3d") or []), "refs": v.get("refs")}
            raz(); return node
        def dessiner_ouvert(pxs, d):
            """Trait ouvert : premier et dernier clics sur une forme existante."""
            outil_pen(d); n0 = set(comps()); L = []
            for a in pxs: clic_note(a, L)
            d["clics"] = L
            d["premier_clic_commence_un_dessin"] = bool(L and L[0]["apres"]["pending"] is not None and L[0]["apres"]["editing"] is None and L[0]["apres"]["points"] == 1)
            node = valider(n0, d)
            if node:
                v = data_of(node); d["enregistre"] = {"ferme": bool(v.get("closed")), "points_de_force": len((v.get("curve") or {}).get("points") or []), "points_de_ligne": len(v.get("draw3d") or []), "refs": v.get("refs"),
                                                      "cles": sorted(v.keys())}
                try:
                    p3 = [tuple(q[:3]) for q in (v.get("surface") or {}).get("points3d") or []]; d3 = [tuple(q[:3]) for q in v.get("draw3d") or []]
                    d["points_2d"] = len(v.get("points") or []); d["points_3d"] = len(p3); d["meme_nombre_2d_3d"] = len(v.get("points") or []) == len(p3)
                    kk = comps().get(node) or {}; d["composant_points_2d_3d"] = [len(kk.get("points") or []), len(kk.get("points3") or [])]
                    autres = [tuple(q[:3]) for nm, k2 in comps().items() if nm != node for q in (k2.get("points3") or [])]
                    if p3 and autres:
                        d["bout_1_au_point_voisin_le_plus_proche_cm"] = round(min(math.dist(p3[0], q) for q in autres), 4)
                        d["bout_2_au_point_voisin_le_plus_proche_cm"] = round(min(math.dist(p3[-1], q) for q in autres), 4)
                    if d3 and autres:
                        d["ligne_bout_1_au_point_voisin_cm"] = round(min(math.dist(d3[0], q) for q in autres), 4); d["ligne_bout_2_au_point_voisin_cm"] = round(min(math.dist(d3[-1], q) for q in autres), 4)
                    # crochet : angle max de la ligne dans ses 12 premiers et 12 derniers points
                    def ang(L):
                        mx = 0.0
                        for i in range(1, len(L) - 1):
                            u_ = [L[i][x] - L[i - 1][x] for x in range(3)]; w_ = [L[i + 1][x] - L[i][x] for x in range(3)]
                            lu = math.sqrt(sum(x * x for x in u_)); lw = math.sqrt(sum(x * x for x in w_))
                            if lu > 1e-9 and lw > 1e-9: mx = max(mx, math.degrees(math.acos(max(-1.0, min(1.0, sum(a * b_ for a, b_ in zip(u_, w_)) / (lu * lw))))))
                        return round(mx, 1)
                    if len(d3) > 26: d["angle_max_debut_fin_de_ligne_deg"] = [ang(d3[:12]), ang(d3[-12:])]
                except Exception: d["verif_erreur"] = traceback.format_exc()
            raz(); return node
        def purge():
            raz()
            try:
                ch = (cmds.listRelatives("|PLASMA_lines", children=True, fullPath=True) or []) if cmds.objExists("|PLASMA_lines") else []
                if ch: cmds.delete(ch)
                c.scene.invalidate(); pump(2)
            except Exception:
                out["erreurs"].append(traceback.format_exc())
            return sorted(comps())
        def lignes_dans(ms):
            """Pour chaque dessin : ses points de segmentation 3D tombent-ils sur un sommet du maillage, et ce sommet est-il interieur (arete partagee soudee) ou de bord ?"""
            Vt = []; bset = []
            for k, m in enumerate(ms):
                P_, F_ = lire(m); ec = {}
                for f in F_:
                    for i in range(len(f)):
                        e = tuple(sorted((f[i], f[(i + 1) % len(f)]))); ec[e] = ec.get(e, 0) + 1
                bv = set(i for e, n in ec.items() if n == 1 for i in e)
                for i, q in enumerate(P_): Vt.append((k, q, i in bv))
            R_ = {}
            for nom, k in comps().items():
                p3 = [tuple(q[:3]) for q in (k.get("points3") or [])]
                sur = interieur = bord = 0; dmax = 0.0
                for q in p3:
                    best = None
                    for km, v, isb in Vt:
                        dd = math.dist(q, v)
                        if best is None or dd < best[0]: best = (dd, isb, km)
                    if best is None: continue
                    dmax = max(dmax, best[0])
                    if best[0] < 0.05:
                        sur += 1; interieur += (not best[1]); bord += bool(best[1])
                R_[nom.split("|")[-1]] = {"points": len(p3), "sur_un_sommet_a_0_05cm": sur, "dont_interieurs": interieur, "dont_au_bord": bord, "ecart_max_cm": round(dmax, 3)}
            return R_
        def fill(noms, d, tag, gros=False):
            """PATCH, selection des dessins, bouton Fill."""
            raz(); pal.mode_buttons[1].click(); pump(3)
            avant = set(meshes_fill())
            if noms: cmds.select(noms, replace=True)
            else: cmds.select(clear=True)
            pump(4); pal.refresh_selection(); pump(2)
            d["selection"] = {k: (len(v) if isinstance(v, list) else v) for k, v in c.selection_info().items()}
            d["reglages"] = {"rings": pal.rings.value(), "keep": bool(pal.respect.isChecked()), "relax": bool(pal.relax.isChecked()), "auto_update": bool(pal.auto_update.isChecked())}
            t0 = time.time(); pal.fill_btn.click(); pump(6); d["fill_s"] = round(time.time() - t0, 2)
            d["message"] = (s.message or "")[:300]
            apres = meshes_fill(); d["maillages_crees"] = [m.split("|")[-2] for m in apres if m not in avant]; d["maillages_en_tout"] = [m.split("|")[-2] for m in apres]
            d["conteneurs"] = [n for n in (cmds.listRelatives("|PLASMA_lines", children=True) or [])]
            d["nb_conteneurs"] = sum(1 for n in d["conteneurs"] if "container" in n); d["nb_maillages"] = len(apres)
            import re as _re
            mm = _re.search(r"(\d+) not found on the scan", s.message or ""); d["sommets_non_trouves_sur_le_scan"] = int(mm.group(1)) if mm else 0
            d["dessins_par_conteneur"] = {n: [x for x in (cmds.listRelatives("|PLASMA_lines|" + n, children=True) or [])] for n in d["conteneurs"] if "container" in n}
            # les lignes des dessins sont-elles a l'interieur du maillage (aretes soudees) ou sur son bord ?
            try: d["lignes_dans_le_maillage"] = lignes_dans(apres)
            except Exception: d["lignes_erreur"] = traceback.format_exc()
            try: d["mesure"] = mesure_maillages(apres)
            except Exception: d["mesure_erreur"] = traceback.format_exc()
            cmds.select([cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in apres], replace=True); pump(2)
            shot_(tag)
            cmds.select(clear=True); pump(2)
            if gros: 
                try: gros_plan(tag + "_gros_plan")
                except Exception: out["erreurs"].append(traceback.format_exc())
                finally: cam()
            return [m for m in apres if m not in avant]

        def tracer_tout(tag):
            """A fermee + 3 voisines. Retourne les noms."""
            N = {}
            d = {"etape": tag + "_A_fermee"}
            try:
                N["A"] = dessiner_ferme(A_PX, d)
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
            if not N.get("A"): return N
            cp = list(A_PX)   # haut gauche, haut droite, bas droite, bas gauche
            V1_PX = [cp[1], (cp[1][0] + 1.0 * u, cp[1][1] - 0.1 * u), (cp[2][0] + 1.0 * u, cp[2][1] + 0.1 * u), cp[2]]
            d = {"etape": tag + "_V1_voisine_a_droite_de_coin_a_coin"}
            try:
                N["V1"] = dessiner_ouvert(V1_PX, d)
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
            d = {"etape": tag + "_V2_voisine_en_bas_bouts_au_milieu_de_l_arete"}
            try:
                a = (cp[3][0] + (cp[2][0] - cp[3][0]) * 0.25, cp[3][1]); z = (cp[3][0] + (cp[2][0] - cp[3][0]) * 0.75, cp[3][1])
                N["V2"] = dessiner_ouvert([a, (a[0] - 0.05 * u, a[1] - 0.9 * u), (z[0] + 0.05 * u, z[1] - 0.9 * u), z], d)
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
            d = {"etape": tag + "_V3_voisine_de_la_voisine_V1"}
            try:
                if N.get("V1"):
                    a = V1_PX[1]; z = V1_PX[2]
                    N["V3"] = dessiner_ouvert([a, ((a[0] + z[0]) / 2 + 0.6 * u, (a[1] + z[1]) / 2), z], d)
                else: d["saute"] = "pas de V1"
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
            raz(); move((40, 40)); pump(4); shot_(tag + "_dessins")
            return N

        # ---------------- cas 1 : tout selectionne, un seul Fill
        d = {"etape": "1_purge"}; d["reste"] = purge(); step(d)
        N = tracer_tout("1")
        out["1_noms"] = N
        if os.environ.get("PLASMA_ESSAI_DONNEES"):
            d = {"etape": "donnees"}
            try:
                def js(o, dd=0):
                    if dd > 10: return str(o)[:120]
                    if o is None or isinstance(o, (bool, int, float, str)): return o
                    if isinstance(o, dict): return {str(k): js(x, dd + 1) for k, x in o.items()}
                    if isinstance(o, (list, tuple, set, frozenset)): return [js(x, dd + 1) for x in o]
                    if dataclasses.is_dataclass(o) and not isinstance(o, type): return {f.name: js(getattr(o, f.name), dd + 1) for f in dataclasses.fields(o)}
                    return str(o)[:200]
                raz(); c.scene.invalidate(); pump(2)
                comps_ = list(c.scene.components())
                D = {"note": "Maya de test, WZX Retopo %s, tete HEAD_GPT_Origin, 4 dessins du script essai_tete_0419.py (A, V1, V2, V3), aucun Fill." % plasma_dessin.RETOPO_VERSION,
                     "version": out["version"], "noms": N, "clics_px": {"A": A_PX, "u_px": u, "centre_px": [cx, cy], "port": [V["view"].portWidth(), V["view"].portHeight()]}, "camera_matrice": V["M"]}
                D["composants"] = js(comps_)
                brut = {}
                for n in [n for n in cmds.ls(long=True) if cmds.attributeQuery("plasmaData", node=n, exists=True)]:
                    try: brut[n] = json.loads(cmds.getAttr(n + ".plasmaData"))
                    except Exception as e: brut[n] = {"erreur": str(e)}
                D["data_brute_des_noeuds"] = brut
                try: D["uuid_des_noeuds"] = {n: cmds.ls(n, uuid=True)[0] for n in N.values() if n}
                except Exception: D["uuid_erreur"] = traceback.format_exc()
                D["lifter"] = js({"name": lf.name, "frame_name": getattr(lf.frame, "name", None), "offset": lf.offset, "lift_offset": getattr(lf, "lift_offset", None) if not callable(getattr(lf, "lift_offset", None)) else "methode", "view": lf.view,
                                  "follow_scan": getattr(lf, "follow_scan", None), "plane": lf.plane, "active": bool(lf.active)})
                D["settings_own_plane"] = getattr(s.settings, "own_plane", None); D["controller_side_free"] = getattr(c, "side_free", None); D["controller_auto_side"] = getattr(c, "auto_side", None)
                D["settings"] = js(s.settings); D["fill_support"] = getattr(c, "fill_support", None); D["fill_size"] = getattr(c, "fill_size", None)
                D["palette"] = {"rings": pal.rings.value(), "keep": bool(pal.respect.isChecked()), "relax": bool(pal.relax.isChecked())}
                try: D["comps3"] = js(c._comps3(comps_))
                except Exception: D["comps3_erreur"] = traceback.format_exc()
                # centre de A et rognage du scan
                A3 = None
                for k in comps_:
                    if k.get("closed") and k.get("points3"): A3 = [tuple(q) for q in k["points3"]]
                allp = [tuple(q) for k in comps_ for q in (k.get("points3") or [])]
                ctr = [sum(q[i] for q in A3) / len(A3) for i in range(3)]; D["centre_de_A"] = ctr
                far = max(math.dist(q, ctr) for q in allp); D["dessin_le_plus_loin_du_centre_cm"] = far
                sel = om.MSelectionList(); sel.add(lf.name); dp = sel.getDagPath(0); dp.extendToShape(); fn = om.MFnMesh(dp)
                P = fn.getPoints(om.MSpace.kWorld); tc, tv = fn.getTriangles()
                def rogner(R):
                    R2 = R * R; ok = bytearray(len(P))
                    for i in range(len(P)):
                        q = P[i]
                        if (q.x - ctr[0]) ** 2 + (q.y - ctr[1]) ** 2 + (q.z - ctr[2]) ** 2 <= R2: ok[i] = 1
                    tris = [(tv[i], tv[i + 1], tv[i + 2]) for i in range(0, len(tv), 3) if ok[tv[i]] and ok[tv[i + 1]] and ok[tv[i + 2]]]
                    return tris
                R = 30.0; tris = rogner(R); D["rognage"] = {"rayon_demande_cm": 30.0, "triangles_a_30cm": len(tris)}
                if len(tris) > 400000:
                    R = far + 6.0; tris = rogner(R); D["rognage"]["rayon_reduit_cm"] = R; D["rognage"]["raison"] = "30 cm prend presque toute la tete (fichier trop lourd pour le depot) : rayon reduit au dessin le plus loin + 6 cm"
                D["rognage"]["rayon_cm"] = R; D["rognage"]["triangles"] = len(tris)
                idx = {}; lines = []
                for tr in tris:
                    for i in tr:
                        if i not in idx:
                            idx[i] = len(idx) + 1; q = P[i]; lines.append("v %.4f %.4f %.4f" % (q.x, q.y, q.z))
                for tr in tris: lines.append("f %d %d %d" % (idx[tr[0]], idx[tr[1]], idx[tr[2]]))
                with open(os.path.join(out_dir, "crop_scan.obj"), "w") as f: f.write("\n".join(lines) + "\n")
                D["rognage"]["sommets"] = len(idx)
                with open(os.path.join(out_dir, "donnees.json"), "w", encoding="utf-8") as f: json.dump(D, f, indent=1, ensure_ascii=False, default=str)
                d["rognage"] = D["rognage"]; d["composants"] = len(comps_); d["cles_composant"] = sorted(comps_[0].keys()) if comps_ else None
            except Exception: d["erreur"] = traceback.format_exc()
            step(d); out["termine"] = "donnees"; return
        d = {"etape": "1_fill_tout_ensemble"}
        try:
            fill([n for n in N.values() if n], d, "1_fill_tout_ensemble")
        except Exception: d["erreur"] = traceback.format_exc()
        step(d)
        try:
            gros_plan("1_fill_tout_ensemble_de_pres")
        except Exception: out["erreurs"].append(traceback.format_exc())
        finally:
            cam()

        # ---------------- cas 2 : pas a pas, A d'abord, puis chaque voisine seule
        d = {"etape": "2_purge"}; d["reste"] = purge(); step(d)
        N = tracer_tout("2")
        out["2_noms"] = N
        for k in ("A", "V1", "V2", "V3"):
            d = {"etape": "2_fill_%s_seul" % k}
            try:
                if N.get(k): fill([N[k]], d, "2_fill_%s_seul" % k, gros=True)
                else: d["saute"] = "pas de dessin"
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
        # ---------------- cas C : comme B, sans rien selectionner avant chaque Fill
        d = {"etape": "3_purge"}; d["reste"] = purge(); step(d)
        N = {}
        for k in ("A", "V1", "V2", "V3"):
            d = {"etape": "3_dessin_%s" % k}
            try:
                cp = list(A_PX); V1_PX = [cp[1], (cp[1][0] + 1.0 * u, cp[1][1] - 0.1 * u), (cp[2][0] + 1.0 * u, cp[2][1] + 0.1 * u), cp[2]]
                if k == "A": N[k] = dessiner_ferme(A_PX, d)
                elif k == "V1": N[k] = dessiner_ouvert(V1_PX, d)
                elif k == "V2":
                    a = (cp[3][0] + (cp[2][0] - cp[3][0]) * 0.25, cp[3][1]); z = (cp[3][0] + (cp[2][0] - cp[3][0]) * 0.75, cp[3][1])
                    N[k] = dessiner_ouvert([a, (a[0] - 0.05 * u, a[1] - 0.9 * u), (z[0] + 0.05 * u, z[1] - 0.9 * u), z], d)
                else:
                    a = V1_PX[1]; z = V1_PX[2]; N[k] = dessiner_ouvert([a, ((a[0] + z[0]) / 2 + 0.6 * u, (a[1] + z[1]) / 2), z], d)
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
            d = {"etape": "3_fill_sans_selection_apres_%s" % k}
            try: fill([], d, "3_fill_sans_selection_apres_%s" % k)
            except Exception: d["erreur"] = traceback.format_exc()
            step(d)
        out["3_noms"] = N
        out["termine"] = True
    except Exception:
        out["erreurs"].append(traceback.format_exc())
    finally:
        try: ctl.cmds = real_cmds
        except Exception: pass
        save()
