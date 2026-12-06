"""Check of v0.23.0 in a test Maya (nothing is saved): lines drawn on planes in
the air (no scan) and the Fill between them, a 3D surface.

    import plasma_dessin.maya_tool.essai_air as e
    e.run(out_dir="C:/temp/plasma_air")      # quit_after=True by default

New empty scene, no scan:
  1. a 6 x 4 rectangle on the ground, a front profile on the plane Front Z = 2,
     a side profile on the plane Side X = 3 (both 2 high);
  2. the three selected, Fill: one mesh, its vertices up to the profiles;
  3. Ctrl+Z then Ctrl+Y of the Fill (same node);
  4. the front profile moved up by 0.5 (Maya's move + apply_moves): the mesh follows;
  5. editing the side profile brings its plane back (Side X = 3), then Esc.
Viewport captures air_1 .. air_3 (3/4 view) and out_dir/air.json written
after each step ("derniere_etape").
"""
import json
import math
import os
import time
import traceback

from maya import cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui

from . import bench
from . import controller as ctl

REPORT = {"etapes": {}, "erreurs": {}}


def _save(out_dir, last):
    REPORT["derniere_etape"] = last
    with open(os.path.join(out_dir, "air.json"), "w") as f:
        json.dump(REPORT, f, indent=1, default=str)
        f.flush()
        os.fsync(f.fileno())


def _profile(u0, u1, height, n=16):
    """Points (u, v) of an arch from u0 to u1, `height` high (v up)."""
    return [[u0 + (u1 - u0) * k / float(n), height * math.sin(math.pi * k / float(n))] for k in range(n + 1)]


def _mesh(node):
    if isinstance(node, (list, tuple)):
        node = node[0] if node else None
    if not node or not cmds.objExists(node):
        return {"existe": False}
    bb = cmds.exactWorldBoundingBox(node)
    return {"existe": True, "nom": node, "faces": cmds.polyEvaluate(node, face=True),
            "bbox": [round(x, 4) for x in bb],
            "parent": (cmds.listRelatives(node, parent=True, fullPath=True) or [None])[0],
            "uuid": (cmds.ls(node, uuid=True) or [None])[0]}


def _look(eye, at):
    view = omui.M3dView.active3dView()
    cam = view.getCamera().partialPathName()
    cmds.viewPlace(cam, eye=eye, lookAt=at, up=(0.0, 1.0, 0.0), perspective=True)
    cmds.refresh(force=True)


def _shot(name):
    path = bench._shot(name)
    REPORT.setdefault("captures", {})[name] = os.path.basename(path) if path else None


def run(out_dir=None, quit_after=True):
    import plasma_dessin
    out_dir = out_dir or os.path.join(os.environ.get("TEMP", "/tmp"), "plasma_air")
    os.makedirs(out_dir, exist_ok=True)
    bench._OUT[0] = out_dir
    REPORT.update(version=plasma_dessin.__version__, date=time.strftime("%Y-%m-%d %H:%M:%S"))
    try:
        cmds.file(new=True, force=True)
        plasma_dessin.show()
        c = ctl.get()
        if c.scene.lifter.scan is not None:
            c.clear_source()
        cmds.undoInfo(state=True, infinity=True)

        # 1. Lines: ground rectangle, front profile (Z = 2), side profile (X = 3).
        c.set_air_plane("+Y", 0.0)
        cs = [[0.0, 0.0], [6.0, 0.0], [6.0, 4.0], [0.0, 4.0]]
        rect = c.scene.create({"type": "rect", "points": cs, "closed": True, "corners": cs, "refs": {}})
        c.set_air_plane("+Z", 2.0)
        front = c.scene.create({"type": "freehand", "points": _profile(0.0, 6.0, 2.0), "closed": False,
                                "refs": {}})
        c.set_air_plane("+X", 3.0)
        side = c.scene.create({"type": "freehand", "points": _profile(0.0, 4.0, 2.0), "closed": False,
                               "refs": {}})
        c.set_air_plane("+Y", 0.0)
        datas = {k: c.scene.find(i)[2] for k, i in (("rect", rect), ("front", front), ("side", side))}
        REPORT["etapes"]["traits"] = {
            k: {"axis": (d.get("surface") or {}).get("axis"), "air": (d.get("surface") or {}).get("air"),
                "plane": (d.get("surface") or {}).get("plane"),
                "y_max": max(q[1] for q in d.get("draw3d") or [[0, 0, 0]])} for k, d in datas.items()}
        _look((13.0, 9.0, 13.0), (3.0, 0.6, 2.0))
        _shot("air_1_traits")
        _save(out_dir, "traits")

        # 2. Fill of the three.
        cmds.select([c.scene.find(i)[0] for i in (rect, front, side)], replace=True)
        mesh = c.fill_selected(0, True)
        mesh = mesh[0] if isinstance(mesh, (list, tuple)) and mesh else mesh
        REPORT["etapes"]["fill"] = {"message": c.session.message, "maillage": _mesh(mesh),
                                    "etats": c.mesh_states()}
        _save(out_dir, "fill")

        # 3. Ctrl+Z / Ctrl+Y of the Fill, right after it (v0.23.1: a selection
        # change in between is a step of Maya's undo too, it was undone first).
        cmds.undo()
        REPORT["etapes"]["fill_annule"] = {"maillage": _mesh(mesh)}
        _save(out_dir, "fill_annule")
        cmds.redo()
        REPORT["etapes"]["fill_refait"] = {"maillage": _mesh(mesh), "etats": c.mesh_states()}
        _save(out_dir, "fill_refait")
        cmds.select(clear=True)
        _shot("air_2_fill")
        # A material on the mesh: it must stay when the mesh is made again (v0.23.1).
        sh = cmds.shadingNode("lambert", asShader=True, name="essai_air_mat")
        sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="essai_air_matSG")
        cmds.connectAttr(sh + ".outColor", sg + ".surfaceShader", force=True)
        cmds.sets(mesh, edit=True, forceElement=sg)

        # 4. Front profile moved up by 0.5: written, the mesh follows.
        fxf = c.scene.find(front)[0]
        cmds.select(fxf, replace=True)
        cmds.move(0.0, 0.5, 0.0, fxf, relative=True)
        written = c.apply_moves(after_drag=True)
        d = c.scene.find(front)[2]
        REPORT["etapes"]["deplacer_profil"] = {
            "ecrits": written, "message": c.session.message, "translate": cmds.getAttr(fxf + ".translate")[0],
            "y_max_profil": max(q[1] for q in d.get("draw3d") or [[0, 0, 0]]),
            "plane": (d.get("surface") or {}).get("plane"), "maillage": _mesh(mesh), "etats": c.mesh_states(),
            "materiau": sorted(set(cmds.listConnections(cmds.listRelatives(mesh, shapes=True, fullPath=True) or [],
                                                        type="shadingEngine") or [])) if cmds.objExists(mesh) else None}
        cmds.select(clear=True)
        _shot("air_3_profil_monte")
        _save(out_dir, "deplacer_profil")

        # 5. Editing the side profile from the ground: its plane comes back.
        cmds.select(c.scene.find(side)[0], replace=True)
        ok = c.edit_selected()
        lf = c.scene.lifter
        REPORT["etapes"]["edition"] = {"ok": ok, "air": lf.air, "axe": lf.frame.name,
                                       "position": lf.plane.d if lf.plane is not None else None,
                                       "label": c.air_label()}
        from ..core.session import CANCEL
        c.session.on_key(CANCEL)
        c.deactivate()
        c.set_air_plane("+Y", 0.0)
        _save(out_dir, "edition")
        REPORT["termine"] = True
    except Exception:  # noqa: BLE001
        REPORT["erreurs"]["run"] = traceback.format_exc()
        REPORT["erreurs"]["apres_etape"] = REPORT.get("derniere_etape")
    _save(out_dir, "fin" if REPORT.get("termine") else "erreur")
    if quit_after:
        bench._quit()
    return REPORT
