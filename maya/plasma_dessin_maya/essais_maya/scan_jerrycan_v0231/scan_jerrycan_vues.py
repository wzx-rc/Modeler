# Essai jetable : importe le FBX du jerrycan, le triangule, le sauve en .mb, 6 vues.
import json, os, traceback
from maya import cmds
import maya.api.OpenMaya as om

SRC = os.path.join(os.environ["PLASMA_ESSAI_APP"], "..", "scan_jerrycan", "metal_jerrycan_1k.fbx")


def run(out_dir, log):
    import plasma_dessin.maya_tool.bench as b
    b._OUT[0] = out_dir
    info = {}
    try:
        cmds.file(new=True, force=True)
        cmds.loadPlugin("fbxmaya", quiet=True)
        before = set(cmds.ls(assemblies=True))
        cmds.file(os.path.abspath(SRC), i=True, type="FBX", ignoreVersion=True, mergeNamespacesOnClash=False, options="fbx")
        new = [n for n in cmds.ls(assemblies=True) if n not in before]
        meshes = cmds.ls(type="mesh", long=True, noIntermediate=True)
        info["racines"] = new
        info["maillages"] = {m: {"faces": cmds.polyEvaluate(m, face=True), "tris": cmds.polyEvaluate(m, triangle=True),
                                 "bbox": [round(v, 3) for v in cmds.exactWorldBoundingBox(m)]} for m in meshes}
        trs = list({cmds.listRelatives(m, parent=True, fullPath=True)[0] for m in meshes})
        scan = cmds.polyUnite(trs, ch=False, name="scan_jerrycan")[0] if len(trs) > 1 else cmds.rename(trs[0], "scan_jerrycan")
        try:
            cmds.parent(scan, world=True)
        except Exception:
            pass
        scan = cmds.ls("scan_jerrycan", long=True)[0]
        cmds.polyTriangulate(scan, ch=False)
        cmds.delete(scan, ch=True)
        cmds.makeIdentity(scan, apply=True, t=True, r=True, s=True)
        cmds.sets(scan, e=True, forceElement="initialShadingGroup")
        bb = cmds.exactWorldBoundingBox(scan)
        info["scan"] = {"tris": cmds.polyEvaluate(scan, triangle=True), "bbox": [round(v, 3) for v in bb],
                        "unite": cmds.currentUnit(q=True, linear=True)}
        mb = os.path.join(os.environ["PLASMA_ESSAI_APP"], "..", "scan_jerrycan", "scan_jerrycan.mb")
        for n in [x for x in cmds.ls(assemblies=True) if x not in ("persp", "top", "front", "side", "scan_jerrycan")]:
            try:
                cmds.delete(n)
            except Exception:
                pass
        cmds.file(rename=os.path.abspath(mb)); cmds.file(save=True, type="mayaBinary", force=True)
        panel = "modelPanel4"
        cmds.modelEditor(panel, e=True, displayAppearance="smoothShaded", wireframeOnShaded=False, grid=False)
        cx, cy, cz = (bb[0] + bb[3]) / 2, (bb[1] + bb[4]) / 2, (bb[2] + bb[5]) / 2
        d = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]) * 3
        views = {"face_+Z": (cx, cy, cz + d, 0, 0, 0), "dos_-Z": (cx, cy, cz - d, 0, 180, 0), "droite_+X": (cx + d, cy, cz, 0, 90, 0),
                 "gauche_-X": (cx - d, cy, cz, 0, -90, 0), "dessus_+Y": (cx, cy + d, cz, -90, 0, 0), "dessous_-Y": (cx, cy - d, cz, 90, 0, 0)}
        cam = cmds.camera(orthographic=True, name="essai_cam")[0]
        cmds.modelPanel(panel, e=True, camera=cam)
        for name, (x, y, z, rx, ry, rz) in views.items():
            cmds.xform(cam, ws=True, t=(x, y, z), ro=(rx, ry, rz))
            cmds.select(scan); cmds.viewFit(cam, f=0.9); cmds.select(clear=True); cmds.refresh(force=True)
            b._shot("vue_%s" % name)
        cmds.modelEditor(panel, e=True, wireframeOnShaded=True)
        cmds.xform(cam, ws=True, t=views["face_+Z"][:3], ro=views["face_+Z"][3:])
        cmds.select(scan); cmds.viewFit(cam, f=0.9); cmds.select(clear=True); cmds.refresh(force=True)
        b._shot("vue_face_fil")
    except Exception:
        info["erreur"] = traceback.format_exc()
    with open(os.path.join(out_dir, "scan.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1, default=str)
    log("scan : %s" % str(info.get("scan", info.get("erreur")))[:200])
