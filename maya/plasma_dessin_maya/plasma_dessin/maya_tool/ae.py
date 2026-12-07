"""Attribute Editor of a PLASMA drawing (plasmaDessin shape).

Maya looks for a MEL procedure AEplasmaDessinTemplate when it shows the node.
`register()` defines it (called when the nodes plug-in loads). The template shows
a header with the PLASMA mark, what the drawing is (type, edge / guide, points,
segments, linked quad meshes) and two buttons; the raw JSON and the locator
attributes that mean nothing here are hidden."""
import json
import os

from maya import cmds, mel

ICONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icons")
DATA_ATTR = "plasmaData"
NAMES = {"segment": "Segment", "freehand": "Freehand", "trace": "Polyline", "rect": "Rectangle",
         "circle": "Circle", "arc": "Arc", "bevel": "Bevel", "path": "Path", "classic": "Classic curve",
         "curve": "Draw Curve", "bevel_path": "Bevel Path", "tube_path": "Tube Path"}

_MEL = r'''
global proc AEplasmaDessinTemplate(string $nodeName)
{
    editorTemplate -beginScrollLayout;
    editorTemplate -callCustom "plasmaAEHeaderNew" "plasmaAEHeaderReplace" "plasmaData";
    editorTemplate -suppress "plasmaData";
    editorTemplate -suppress "localPosition";
    editorTemplate -suppress "localScale";
    editorTemplate -suppress "localPositionX";
    editorTemplate -suppress "localPositionY";
    editorTemplate -suppress "localPositionZ";
    editorTemplate -suppress "localScaleX";
    editorTemplate -suppress "localScaleY";
    editorTemplate -suppress "localScaleZ";
    editorTemplate -beginLayout "Display" -collapse 1;
        AEshapeTemplate $nodeName;
    editorTemplate -endLayout;
    editorTemplate -addExtraControls;
    editorTemplate -endScrollLayout;
}
global proc plasmaAEHeaderNew(string $attr)
{
    python("import plasma_dessin.maya_tool.ae as _plasma_ae; _plasma_ae.header_new('" + $attr + "')");
}
global proc plasmaAEHeaderReplace(string $attr)
{
    python("import plasma_dessin.maya_tool.ae as _plasma_ae; _plasma_ae.header_replace('" + $attr + "')");
}
'''

_UI = {}   # control names of the header now on screen


def register():
    """Defines the MEL template procedures (idempotent)."""
    mel.eval(_MEL)


def describe(text):
    """(title, lines) shown in the header, from the plasmaData JSON."""
    try:
        d = json.loads(text or "{}")
    except ValueError:
        return "PLASMA drawing", ["Unreadable drawing data"]
    kind = NAMES.get(d.get("type"), str(d.get("type") or "Drawing"))
    role = "Guide line" if d.get("role") == "guide" else "Edge line"
    pts = d.get("points") or []
    lines = ["%s  ·  %d points  ·  %s" % (role, len(pts), "closed" if d.get("closed") else "open")]
    extra = []
    if d.get("segments"):
        extra.append("%s segments" % d["segments"])
    if d.get("type") == "circle" and d.get("radius"):
        extra.append("radius %.3g" % d["radius"])
    if (d.get("bevel") or {}).get("radius"):
        extra.append("bevel %.3g" % d["bevel"]["radius"])
    if d.get("fillets"):
        extra.append("%d rounded corner%s" % (len(d["fillets"]), "s" if len(d["fillets"]) > 1 else ""))
    surf = d.get("surface") or {}
    if surf.get("source"):
        extra.append(("on %s %s" % (surf["source"].split("|")[-1], "" if str(surf.get("axis", "")).startswith("@")
                                    else surf.get("axis", ""))).strip())
    elif surf.get("plane"):
        extra.append("on a flat plane")
    if extra:
        lines.append("  ·  ".join(extra))
    return "PLASMA  ·  " + kind, lines


def _node(attr):
    return attr.split(".")[0]


def header_new(attr):
    parent = cmds.setParent(q=True)
    form = cmds.rowLayout(numberOfColumns=2, adjustableColumn=2, columnAttach2=("left", "left"),
                          columnOffset2=(8, 10), parent=parent)
    logo = os.path.join(ICONS_DIR, "plasma_logo_64.png").replace("\\", "/")
    cmds.image(image=logo, width=64, height=64)
    col = cmds.columnLayout(adjustableColumn=True, rowSpacing=3)
    title = cmds.text(label="PLASMA", font="boldLabelFont", align="left")
    info1 = cmds.text(label="", align="left")
    info2 = cmds.text(label="", align="left")
    cmds.rowLayout(numberOfColumns=2)
    edit = cmds.button(label="Edit in PLASMA", width=110)
    pal = cmds.button(label="Open palette", width=100, command=lambda *_: _open_palette())
    cmds.setParent(form)
    cmds.setParent(parent)
    _UI.update(title=title, info1=info1, info2=info2, edit=edit)
    header_replace(attr)


def header_replace(attr):
    if not _UI or not cmds.text(_UI["title"], exists=True):
        return
    try:
        text = cmds.getAttr(attr) or ""
    except Exception:  # noqa: BLE001
        text = ""
    title, lines = describe(text)
    lines = (lines + ["", ""])[:2]
    cmds.text(_UI["title"], e=True, label=title)
    cmds.text(_UI["info1"], e=True, label=lines[0])
    cmds.text(_UI["info2"], e=True, label=lines[1])
    node = _node(attr)
    cmds.button(_UI["edit"], e=True, command=lambda *_: _edit(node))


def _open_palette():
    from . import palette
    palette.show()


def _edit(shape):
    """Selects the drawing and opens it for editing in the PLASMA tool."""
    parent = (cmds.listRelatives(shape, parent=True, fullPath=True) or [shape])[0]
    cmds.select(parent, replace=True)
    from . import controller
    c = controller.get()
    if not c.active:
        c.activate()
    c.edit_selected()
