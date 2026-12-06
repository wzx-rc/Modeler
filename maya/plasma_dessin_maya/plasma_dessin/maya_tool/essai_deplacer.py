"""Check of v0.21.1 in a test Maya (nothing is saved): lines moved with the
Move command, written in their data, mesh rebuilt, and ONE Ctrl+Z bringing
everything back.

    import plasma_dessin.maya_tool.essai_deplacer as e
    e.run(out_dir="C:/temp/plasma_deplacer")      # quit_after=True by default

Works in a new empty scene, on the ground: a rectangle and a circle inside it,
grouped and filled, then
  1. the circle moved (cmds.move, like the manipulator), then apply_moves as
     at a DragRelease: one undo step, Maya's own "move" step taken back;
  2. Ctrl+Z: circle, translate and mesh as before the move;
  3. the container moved: both lines and the mesh follow;
  4. state of the meshes (stamp) after each step.
Writes out_dir/deplacer.json.
"""
import json
import math
import os
import time
import traceback

from maya import cmds

from . import controller as ctl

REPORT = {"etapes": {}, "erreurs": {}}


def _circle(cx, cz, r, n=16):
    pts = [[cx + r * math.cos(2 * math.pi * k / n), cz + r * math.sin(2 * math.pi * k / n)] for k in range(n)]
    return {"type": "circle", "points": pts, "closed": True, "center": [cx, cz], "radius": r, "phase": 0.0,
            "segments": n, "refs": {}}


def _rect(x0, z0, x1, z1):
    cs = [[x0, z0], [x1, z0], [x1, z1], [x0, z1]]
    return {"type": "rect", "points": cs, "closed": True, "corners": cs, "refs": {}}


def _mesh_info(c):
    out = {}
    for node, src in c.scene.fills():
        try:
            bb = cmds.exactWorldBoundingBox(node)
            faces = cmds.polyEvaluate(node, face=True)
        except Exception:  # noqa: BLE001
            bb, faces = None, None
        out[node] = {"faces": faces, "bbox": [round(x, 4) for x in bb] if bb else None,
                     "stamp": src.get("stamp")}
    return out


def _center(c, cid):
    found = c.scene.find(cid)
    return found[2].get("center") if found else None


def run(out_dir=None, quit_after=True):
    out_dir = out_dir or os.path.join(os.environ.get("TEMP", "/tmp"), "plasma_deplacer")
    os.makedirs(out_dir, exist_ok=True)
    REPORT.update(version=__import__("plasma_dessin").__version__, date=time.strftime("%Y-%m-%d %H:%M:%S"))
    try:
        cmds.file(new=True, force=True)
        c = ctl.get()
        c.clear_source() if c.scene.lifter.active else None
        cmds.undoInfo(state=True, infinity=True)
        rect = c.scene.create(_rect(0.0, 0.0, 6.0, 4.0))
        circ = c.scene.create(_circle(3.0, 2.0, 1.0))
        cmds.select([c.scene.find(rect)[0], c.scene.find(circ)[0]], replace=True)
        mesh = c.fill_selected(0, True)
        REPORT["etapes"]["fill"] = {"mesh": mesh, "message": c.session.message, "maillages": _mesh_info(c),
                                    "etats": c.mesh_states()}

        # 1. Move the circle like the manipulator, then the DragRelease handling.
        cxf = c.scene.find(circ)[0]
        cmds.select(cxf, replace=True)
        cmds.move(0.5, 0.0, 0.25, cxf, relative=True)
        name = cmds.undoInfo(q=True, undoName=True)
        moved = c.scene.moved_drawings()
        ids = c.apply_moves(after_drag=True)
        REPORT["etapes"]["deplacer_cercle"] = {
            "undoName_maya": name, "deplaces": moved, "ecrits": ids, "message": c.session.message,
            "centre": _center(c, circ), "translate": cmds.getAttr(cxf + ".translate")[0],
            "undoName_apres": cmds.undoInfo(q=True, undoName=True), "maillages": _mesh_info(c),
            "etats": c.mesh_states()}

        # 2. One Ctrl+Z: everything as before the move?
        cmds.undo()
        REPORT["etapes"]["un_ctrl_z"] = {
            "centre": _center(c, circ), "translate": cmds.getAttr(cxf + ".translate")[0],
            "maillages": _mesh_info(c), "etats": c.mesh_states(),
            "undoName_suivant": cmds.undoInfo(q=True, undoName=True)}
        cmds.redo()
        REPORT["etapes"]["redo"] = {"centre": _center(c, circ), "translate": cmds.getAttr(cxf + ".translate")[0],
                                    "etats": c.mesh_states()}

        # 3. The container moved.
        cont = c.scene.container_of(circ)
        cnode = c.scene._node_of(cont)
        cmds.select(cnode, replace=True)
        cmds.move(-1.0, 0.0, 0.0, cnode, relative=True)
        ids = c.apply_moves(after_drag=True)
        REPORT["etapes"]["deplacer_container"] = {
            "ecrits": ids, "message": c.session.message, "centre": _center(c, circ),
            "rect": c.scene.find(rect)[2]["corners"], "translate": cmds.getAttr(cnode + ".translate")[0],
            "maillages": _mesh_info(c), "etats": c.mesh_states()}

        # 4. Bake of the container's mesh, then undo.
        cmds.select(cnode, replace=True)
        baked = c.bake_selected(True)
        REPORT["etapes"]["bake"] = {"bake": baked, "message": c.session.message,
                                    "attrs": cmds.listAttr(baked, userDefined=True) if baked else None,
                                    "faces": cmds.polyEvaluate(baked, face=True) if baked else None}
        cmds.undo()
        REPORT["etapes"]["bake_annule"] = {"existe": bool(baked and cmds.objExists(baked))}
        REPORT["termine"] = True
    except Exception:  # noqa: BLE001
        REPORT["erreurs"]["run"] = traceback.format_exc()
    with open(os.path.join(out_dir, "deplacer.json"), "w") as f:
        json.dump(REPORT, f, indent=1, default=str)
    if quit_after:
        from . import bench
        bench._quit()
    return REPORT
