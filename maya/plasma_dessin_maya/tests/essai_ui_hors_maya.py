"""Essai de bout en bout de la v0.14, SANS Maya : nœuds de dessin PLASMA,
« Créer un chemin », « Éditer », « Remplir la sélection », « Convertir en
courbes Maya », et la nouvelle palette (carte « à faire », boutons selon la
sélection). La scène Maya est simulée par un petit magasin de nœuds en
mémoire ; les signatures suivent la doc de cmds et de l'API 2.0.

Lancer : QT_QPA_PLATFORM=offscreen python tests/essai_ui_hors_maya.py [dossier_des_rendus]
Le rendu de la palette (avant / après) est un RENDU HORS MAYA.
"""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from faux_maya import QtCore, QtGui, QtWidgets, cmds, created  # noqa: E402

# ------------------------------------------------------------------ magasin de nœuds
NODES = {}        # nom long -> {"type", "parent", "attrs", "uuid"}
SELECTION = []
_count = [0]


def _long(name):
    if name in NODES:
        return name
    for n in NODES:
        if n.endswith("|" + name):
            return n
    for n, d in NODES.items():
        if d["uuid"] == name:
            return n
    return None


def create_node(typ, name=None, parent=None, **k):
    if typ == "plasmaDessinPreview" and parent is None:
        xf = create_node("transform", name="transform_apercu")
        return create_node(typ, name=name, parent=xf)
    _count[0] += 1
    name = name or "%s%d" % (typ, _count[0])
    par = _long(parent) if parent else None
    long = (par or "") + "|" + name
    NODES[long] = {"type": typ, "parent": par, "attrs": {}, "uuid": "UUID-%04d" % _count[0]}
    if typ == "transform":
        created.append(name)
    return name


def group(*a, **k):
    return create_node("transform", name=k.get("name"))


def obj_exists(name):
    return _long(name) is not None


def set_attr(plug, *values, **k):
    node, attr = plug.rsplit(".", 1)
    n = _long(node)
    if n is None or "lock" in k:
        return
    NODES[n]["attrs"][attr] = values[0] if len(values) == 1 else values


def get_attr(plug, **k):
    node, attr = plug.rsplit(".", 1)
    return NODES[_long(node)]["attrs"].get(attr)


def children(n):
    return [c for c, d in NODES.items() if d["parent"] == n]


def ls(*a, **k):
    if k.get("selection"):
        out = list(SELECTION)
        if k.get("transforms"):
            out = [n for n in out if NODES[n]["type"] == "transform"]
        return out
    if k.get("type"):
        return [n for n, d in NODES.items() if d["type"] == k["type"]]
    if a and isinstance(a[0], str) and a[0].startswith("*."):
        attr = a[0][2:]
        return [n for n, d in NODES.items() if attr in d["attrs"]]
    if a and isinstance(a[0], str) and a[0].endswith("_*"):
        return []
    if a:
        n = _long(a[0])
        if n is None:
            return []
        return [NODES[n]["uuid"]] if k.get("uuid") else [n]
    return []


def list_relatives(node, **k):
    n = _long(node)
    if n is None:
        return []
    if k.get("parent"):
        return [NODES[n]["parent"]] if NODES[n]["parent"] else []
    kids = [c for c in children(n) if NODES[c]["type"] != "transform"]
    if k.get("type"):
        kids = [c for c in kids if NODES[c]["type"] == k["type"]]
    return kids


def object_type(node, **k):
    return NODES[_long(node)]["type"]


def delete(nodes, **k):
    if k.get("constructionHistory"):
        return                      # « delete history » keeps the node
    for node in ([nodes] if isinstance(nodes, str) else nodes):
        n = _long(node)
        if n is None:
            continue
        for c in children(n):
            delete(c)
        NODES.pop(n, None)
        if n in SELECTION:
            SELECTION.remove(n)


def select(*nodes, **k):
    SELECTION.clear()
    if k.get("clear"):
        return
    for node in (nodes[0] if nodes and isinstance(nodes[0], list) else nodes):
        SELECTION.append(_long(node))


def rename(old, new, **k):
    n = _long(old)
    par = NODES[n]["parent"]
    target = (par or "") + "|" + new
    for key in [key for key in list(NODES) if key == n or key.startswith(n + "|")]:
        NODES[target + key[len(n):]] = NODES.pop(key)
    for d in NODES.values():
        if d["parent"] and (d["parent"] == n or d["parent"].startswith(n + "|")):
            d["parent"] = target + d["parent"][len(n):]
    return new


def curve(**k):
    name = create_node("transform", name=k["name"])
    shape = create_node("nurbsCurve", name=k["name"] + "Shape", parent=name)
    NODES[_long(shape)]["attrs"]["_points"] = k["point"]
    return name


def parent(child, grp, **k):
    n, g = _long(child), _long(grp)
    new = g + "|" + n.split("|")[-1]
    for c in [c for c in NODES if c == n or c.startswith(n + "|")]:
        d = NODES.pop(c)
        if d["parent"] == NODES.get(n, {}).get("parent", d["parent"]) and c == n:
            d["parent"] = g
        NODES[new + c[len(n):]] = d
    for d in NODES.values():
        if d["parent"] == n:
            d["parent"] = new
    SELECTION[:] = [new + x[len(n):] if (x == n or x.startswith(n + "|")) else x for x in SELECTION]
    return [new]


def duplicate(node, name=None, returnRootsOnly=False, **k):
    """Copy of a node and its shapes, at the root (v0.21.0 Bake)."""
    import copy
    n = _long(node)
    base = name or n.split("|")[-1] + "1"
    new, i = base, 1
    while _long(new) is not None:
        i += 1
        new = "%s%d" % (base, i)
    _count[0] += 1
    NODES["|" + new] = {"type": NODES[n]["type"], "parent": None, "attrs": copy.deepcopy(NODES[n]["attrs"]),
                        "uuid": "UUID-%04d" % _count[0]}
    for c in children(n):
        _count[0] += 1
        NODES["|" + new + "|" + c.split("|")[-1]] = {"type": NODES[c]["type"], "parent": "|" + new,
                                                    "attrs": copy.deepcopy(NODES[c]["attrs"]),
                                                    "uuid": "UUID-%04d" % _count[0]}
    return [new]


def list_attr(node, userDefined=False, **k):
    return [a for a in NODES[_long(node)]["attrs"] if not a.startswith("_")]


def delete_attr(node, attribute=None, **k):
    NODES[_long(node)]["attrs"].pop(attribute, None)


for fn, impl in (("duplicate", duplicate), ("listAttr", list_attr), ("deleteAttr", delete_attr)):
    getattr(cmds, fn).side_effect = impl
cmds.polyEvaluate.return_value = 42

for fn, impl in (("createNode", create_node), ("group", group), ("objExists", obj_exists),
                 ("setAttr", set_attr), ("getAttr", get_attr), ("ls", ls), ("listRelatives", list_relatives),
                 ("objectType", object_type), ("delete", delete), ("select", select), ("curve", curve),
                 ("parent", parent), ("rename", rename)):
    getattr(cmds, fn).side_effect = impl
cmds.objExists.return_value = None


def add_attr(node, longName=None, **k):
    n = _long(node)
    if n is not None:
        NODES[n]["attrs"].setdefault(longName, None)


def attribute_query(attr, node=None, exists=False, **k):
    n = _long(node)
    return n is not None and attr in NODES[n]["attrs"]


cmds.addAttr.side_effect = add_attr
cmds.attributeQuery.side_effect = attribute_query

# Commande du plug-in simulée : le remplissage devient un vrai nœud du magasin,
# avec ses attributs (plasmaSource : les dessins dont il dépend).
FILLS = []


def quad_fill(payload):
    d = json.loads(payload)
    FILLS.append(d)
    t = create_node("transform", name=d["name"])
    create_node("mesh", name=d["name"] + "Shape", parent=t)
    NODES[_long(t)]["attrs"].update(d.get("attrs") or {})
    return ["|" + d["name"]]      # like Maya: a list (0.20.2 broke on a plain name)


cmds.plasmaQuadFill.side_effect = quad_fill


# Courbe Maya (pas PLASMA) : un arc de degré 3 sur le sol, lu par l'API 2.0 simulée.
class FakeCurveFn:
    kOpen, kClosed, kPeriodic = 1, 2, 3

    def __init__(self, path):
        self.pts = path.points
        self.degree = 3
        self.form = 1
        self.numSpans = 4
        self.knotDomain = (0.0, 1.0)

    def getPointAtParam(self, t, space):
        import math
        ang = math.pi * t                     # demi-cercle de rayon 3 autour de (8, 0)
        return types_ns(x=8 + 3 * math.cos(ang), y=0.0, z=3 * math.sin(ang))


def types_ns(**k):
    import types
    return types.SimpleNamespace(**k)


class FakeSel:
    def add(self, node):
        self.node = node

    def getDagPath(self, i):
        return types_ns(extendToShape=lambda: None, points=None)


# ------------------------------------------------------------------ le paquet
import plasma_dessin  # noqa: E402
from plasma_dessin.maya_tool import controller as ctl  # noqa: E402
from plasma_dessin.maya_tool import scene as scene_mod  # noqa: E402
from plasma_dessin.maya_tool import dessin_vue  # noqa: E402

# API 2.0 simulée pour la lecture des courbes Maya, dans le module scène seulement.
scene_mod.om = types_ns(**dict(vars(scene_mod.om), MSelectionList=FakeSel, MFnNurbsCurve=FakeCurveFn))
OUT = sys.argv[1] if len(sys.argv) > 1 else None
shots = {}


def shot(pal, key, size=(270, 640)):
    QtWidgets.QApplication.processEvents()
    pal.resize(*size)
    for _ in range(3):     # rows shown / hidden: let every layout settle, as Maya's event loop does
        QtWidgets.QApplication.processEvents()
    shots[key] = pal.grab()


# Palette d'avant (v0.13.2), pour la comparaison.
old_path = os.environ.get("PLASMA_PALETTE_AVANT")
if old_path and os.path.exists(old_path):
    spec = importlib.util.spec_from_file_location("plasma_dessin.maya_tool.palette_avant", old_path)
    old = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = old
    spec.loader.exec_module(old)
    old_pal = old.Palette()
    old_pal.resize(340, 860)
    old_pal.show()
    shot(old_pal, "avant", (340, 860))
    old_pal.close()
    c0 = ctl.get()
    c0.listeners = [f for f in c0.listeners if getattr(f, "__self__", None) is not old_pal]

pal = plasma_dessin.show()
c = ctl.get()
s = c.session
c._cursor_over_view = lambda: True
shot(pal, "repos")
assert pal.next_step()[0] == "2" and not pal.path_btn.isEnabled()
assert "Select" in pal.path_btn.toolTip()

# 0. Un maillage qui n'est pas à PLASMA (un scan) sélectionné : la carte propose de le prendre comme support.
scan_t = create_node("transform", name="scan_brut")
create_node("mesh", name="scan_brutShape", parent=scan_t)
select([scan_t])
pal.refresh_selection()
step, todo, advised = pal.next_step()
assert step == "1" and advised == "source" and "scan" in todo, (step, todo)
assert pal.sec_support.header.isChecked() and pal.source_btn.property("next") == "true"
assert not pal.straighten_btn.isEnabled()       # pas un remplissage PLASMA : rien à redresser
delete(scan_t)
select([])
pal.refresh_selection()
assert pal.sec_support.header.isChecked()      # reste ouverte tant que l'artiste ne la replie pas
pal.sec_support.set_open(False)

# 1. Quatre segments bout à bout (accroche aux points) -> 4 nœuds PLASMA.
assert c.activate("segment")
for a, b in (((0, 0), (6, 0)), ((6, 0), (6, 4)), ((6, 4), (0, 4)), ((0, 4), (0, 0))):
    s.pending = None
    from plasma_dessin.core.session import Pending
    from plasma_dessin.core import spline as sp
    s.pending = Pending("segment", [a, b], segments=2, ctrl=sp.straight(a, b))
    assert s.on_key("validate")
segs = ls(type="plasmaDessin")
assert len(segs) == 4, segs
d0 = json.loads(get_attr(segs[0] + ".plasmaData"))
assert d0["type"] == "segment" and d0["draw3d"][0] == [0, 0.0, 0] and len(d0["points"]) == 3, d0
assert all(NODES[n]["parent"].startswith("|PLASMA_lines|plasma_segment_") for n in segs)
pr = dessin_vue.prepare(get_attr(segs[0] + ".plasmaData"))
assert pr["line"][0] == (0, 0.0, 0) and len(pr["dots"]) == 3 and not pr["guide"]
lo, hi = dessin_vue.bounds(get_attr(segs[0] + ".plasmaData"))
assert lo[0] < 0 < 6 < hi[0]
assert dessin_vue.style(pr, "lead")["width"] > dessin_vue.style(pr, "dormant")["width"]
c.deactivate()

# 2. Sélection des 4 segments : depuis la v0.22.0 la palette propose le Fill (les
#    traits ouverts sont fermés par le calcul) ; le chemin reste possible.
select([NODES[n]["parent"] for n in segs])
pal.refresh_selection()
step, todo, advised = pal.next_step()
assert step == "3" and "4 selected lines" in todo and advised == "fill", (step, todo)
assert pal.fill_btn.property("next") == "true" and pal.path_btn.property("next") == "false"
assert "Open lines need not touch" in pal.fill_btn.toolTip()
assert pal.path_btn.isEnabled() and pal.sec_lines.summary.text() == "4 drawings", pal.sec_lines.summary.text()
shot(pal, "selection")
pal.path_btn.click()
paths = ls(type="plasmaDessin")
assert len(paths) == 1, paths            # les 4 segments sont remplacés par le chemin
dp = json.loads(get_attr(paths[0] + ".plasmaData"))
assert dp["type"] == "path" and dp["closed"] and len(dp["points"]) == 8, dp
assert "Closed path: 4 curves, 8 points" in s.message, s.message

# 3. Un cercle dedans, puis Remplir la sélection (chemin + cercle).
c.activate("circle")
from plasma_dessin.core.session import Pending as P2
s.pending = P2("circle", [(3, 2), (4, 2)], segments=8)
s.on_key("validate")
c.deactivate()
select([NODES[n]["parent"] for n in ls(type="plasmaDessin")])
pal.refresh_selection()
assert pal.next_step()[0] == "3" and "2 selected closed shapes" in pal.next_step()[1], pal.next_step()
assert pal.fill_btn.toolTip().startswith("Group the selected drawings"), pal.fill_btn.toolTip()
pal.fill_btn.click()
fill = json.loads(cmds.plasmaQuadFill.call_args[0][0])
assert all(len(f) == 4 for f in fill["faces"]) and len(fill["faces"]) >= 8, s.message
src = json.loads(fill["attrs"]["plasmaSource"])     # v0.15 : le maillage garde ses dessins
assert len(src["ids"]) == 2 and src["respect"] is True, src
# v0.19.3: the two drawings went into a Path Container, the fill is tied to it.
conts = [n for n, d in NODES.items() if "plasmaContainer" in d["attrs"]]
assert len(conts) == 1 and conts[0].endswith("|plasma_container_01"), conts
assert src["container"] == NODES[conts[0]]["uuid"], src
assert all(NODES[NODES[n]["parent"]]["parent"] == conts[0] for n in ls(type="plasmaDessin")), NODES
assert "plasma_container_01 made with 2 drawings" in s.message, s.message
# v0.20.2: the container's fill is named after it and goes under it (Outliner).
assert fill["name"] == "plasma_container_01_mesh", fill["name"]
mesh_nodes = [n for n in NODES if n.split("|")[-1] == "plasma_container_01_mesh"]
assert len(mesh_nodes) == 1 and NODES[mesh_nodes[0]]["parent"] == conts[0], (mesh_nodes, conts)
# Fill again with the container selected: same mesh, rebuilt (updated), 8 -> rings 2.
select([conts[0]])
pal.refresh_selection()
assert pal.sec_build.summary.text() == "1 container, 1 mesh" and pal.next_step()[2] is None, pal.next_step()
assert "follows its lines" in pal.mesh_state.text() and pal.pages.currentIndex() == 1, pal.mesh_state.text()
assert pal.fill_btn.toolTip().startswith("Fill the selected Path Container")
pal.rings.setValue(2)
pal.fill_btn.click()
assert len(FILLS) == 2 and FILLS[1]["name"] == FILLS[0]["name"], [f["name"] for f in FILLS]
assert "updated (plasma_container_01)" in s.message, s.message
assert not obj_exists(FILLS[0]["name"] + "_ancien")
pal.rings.setValue(0)
FILLS.pop(0)
fill_name = fill["name"]
assert obj_exists(fill_name) and len(FILLS) == 1
corners = {(0, 0), (6, 0), (6, 4), (0, 4)}
verts2 = {(round(v[0], 9), round(v[2], 9)) for v in fill["vertices"]}  # sol : (x, 0, z)
assert corners <= verts2, "les coins du chemin sont gardés"

# 4. Éditer le cercle : 8 -> 12 segments, W réécrit le même nœud.
circle = [n for n in ls(type="plasmaDessin") if json.loads(get_attr(n + ".plasmaData"))["type"] == "circle"][0]
uuid_before = NODES[NODES[circle]["parent"]]["uuid"]
select([NODES[circle]["parent"]])
pal.refresh_selection()
assert pal.edit_btn.isEnabled()
pal.edit_btn.click()
assert c.active and s.editing == uuid_before and s.pending.kind == "circle", (c.active, s.editing, uuid_before, s.pending and s.pending.kind, s.message)
assert dessin_vue.is_edited(uuid_before)       # le nœud se cache, l'aperçu le remplace
pal.segments.setValue(12)
assert pal.validate.text().startswith("Save")
shot(pal, "edition")
pal.validate.click()
dc = json.loads(get_attr(circle + ".plasmaData"))
assert dc["segments"] == 12 and len(dc["points"]) == 12 and dc["radius"] == 1.0, dc
assert NODES[NODES[circle]["parent"]]["uuid"] == uuid_before and not dessin_vue.is_edited(uuid_before)
assert "Circle modified" in s.message, s.message
# v0.15 : le remplissage lié au cercle a été refait tout seul, sous le même nom.
assert len(FILLS) == 2 and FILLS[1]["name"] == fill_name, [f["name"] for f in FILLS]
assert "mesh %s updated" % fill_name in s.message, s.message
assert len(FILLS[1]["vertices"]) != len(FILLS[0]["vertices"])       # 12 segments au lieu de 8
# v0.20.2: rebuilt under its container (transform + shape), the old one gone.
under = conts[0] + "|" + fill_name
assert len([n for n in NODES if n.startswith(under)]) == 2 and not obj_exists(fill_name + "_ancien"), \
    [n for n in NODES if fill_name in n]
c.deactivate()

# 4 bis. Bevel point (fillet de sommet) sur un coin du chemin : presser le coin, glisser, relâcher.
from plasma_dessin.core.session import Pointer  # noqa: E402
pal.tool_buttons["fillet"].click()
assert c.active and s.tool == "fillet" and pal.tool_buttons["fillet"].isChecked()
pal.segments.setValue(4)
assert s.settings.fillet_segments == 4
proj = lambda q: (q[0] * 20.0, q[1] * 20.0)  # noqa: E731
ptr = lambda x, z: Pointer((x * 20.0, z * 20.0), (x, z), proj)  # noqa: E731
s.on_move(ptr(6, 4)); s.on_press(ptr(6, 4))
assert s.editing is not None and s.gesture["mode"] == "fillet", s.message
for k in range(1, 6):
    s.on_move(ptr(6 - 0.2 * k, 4))
shot(pal, "bevel")
s.on_release(ptr(5, 4))
assert s.pending is None and s.editing is None and s.tool == "fillet"
paths = [n for n in ls(type="plasmaDessin") if json.loads(get_attr(n + ".plasmaData"))["type"] == "path"]
dpath = json.loads(get_attr(paths[0] + ".plasmaData"))
assert dpath["type"] == "path" and dpath["closed"] and "base_points" in dpath, dpath.keys()
assert len(dpath["base_points"]) == 8 and len(dpath["fillets"]) == 1 and len(dpath["points"]) == 8 + 4
assert abs(list(dpath["fillets"].values())[0] - 1.0) < 1e-9
assert "Corner rounded" in s.message and fill_name in s.message, s.message   # maillage refait ou gardé, mais dit
assert len(FILLS) >= 2
c.deactivate()

# 4 ter. Arc et Bevel : deux nouveaux composants, validés en nœuds PLASMA.
pal.tool_buttons["arc"].click()
for x, z in ((20, 0), (24, 0), (22, 2)):
    s.on_move(ptr(x, z)); s.on_press(ptr(x, z)); s.on_release(ptr(x, z))
assert s.pending.kind == "arc" and pal.validate.isEnabled()
pal.validate.click()
pal.tool_buttons["bevel"].click()
for x, z in ((30, 0), (34, 0), (34, 4)):
    s.on_move(ptr(x, z)); s.on_press(ptr(x, z)); s.on_release(ptr(x, z))
assert s.pending.kind == "bevel" and s.pending.bevel > 0
pal.validate.click()
kinds = sorted(json.loads(get_attr(n + ".plasmaData"))["type"] for n in ls(type="plasmaDessin"))
assert kinds == ["arc", "bevel", "circle", "path"], kinds
for n in ls(type="plasmaDessin"):
    d = json.loads(get_attr(n + ".plasmaData"))
    if d["type"] in ("arc", "bevel"):
        delete(NODES[n]["parent"])
c.deactivate()

# 4 quater. v0.21.0 : 3 étapes ; Auto update coupé -> maillage périmé -> Update ; Bake.
assert [b.text() for b in pal.step_buttons] == ["1  DRAW LINES", "2  QUAD MESH", "3  BAKE"]
mesh_long = [n for n in NODES if n.split("|")[-1] == fill_name and NODES[n]["type"] == "transform"][0]
assert c.mesh_states() == {mesh_long: "ok"}, c.mesh_states()
pal.auto_update.click()
assert c.auto_update is False
circle = [n for n in ls(type="plasmaDessin") if json.loads(get_attr(n + ".plasmaData"))["type"] == "circle"][0]
select([NODES[circle]["parent"]])
pal.refresh_selection()
pal.edit_btn.click()
assert pal.pages.currentIndex() == 0 and pal.step_buttons[0].isChecked()   # editing: DRAW LINES
n_fills = len(FILLS)
pal.segments.setValue(16)
pal.validate.click()
assert len(FILLS) == n_fills and "out of date" in s.message, s.message
c.deactivate()
select([])
pal.refresh_selection()
assert c.mesh_states()[mesh_long] == "stale"
assert pal.step_buttons[1].text() == "2  QUAD MESH \u00b7 1" and pal.step_buttons[1].property("stale") == "true"
select([conts[0]])
pal.refresh_selection()
assert pal.next_step()[2] == "update" and pal.pages.currentIndex() == 1 and pal.update_btn.isEnabled()
assert pal.update_btn.property("next") == "true" and "OUT OF DATE" in pal.mesh_state.text()
shot(pal, "update")
for b in pal.step_buttons:   # no step title cut at the palette's 270 px
    assert b.fontMetrics().horizontalAdvance(b.text()) + 4 <= b.width(), (b.text(), b.width())
pal.update_btn.click()
assert len(FILLS) == n_fills + 1 and "1 mesh updated" in s.message, s.message
assert len(FILLS[-1]["vertices"]) > len(FILLS[-2]["vertices"])          # 16 segments
assert c.mesh_states()[mesh_long] == "ok" and pal.step_buttons[1].text() == "2  QUAD MESH"
pal.auto_update.click()
assert c.auto_update is True
# Nothing selected, nothing out of date: Update says so.
select([])
pal.refresh_selection()
assert not pal.update_btn.isEnabled()
c.update_meshes()
assert "nothing to update" in s.message, s.message
# Bake: the mesh selected -> one plain Maya mesh at the root, the live mesh hidden.
select([mesh_long])
pal.refresh_selection()
assert pal.pages.currentIndex() == 2 and pal.bake_btn.isEnabled() and pal.next_step()[2] == "bake", pal.next_step()
shot(pal, "bake")
pal.bake_btn.click()
baked = _long("plasma_bake_01")
assert baked == "|plasma_bake_01" and not any(a.startswith("plasma") for a in NODES[baked]["attrs"]), NODES[baked]
assert get_attr(mesh_long + ".visibility") is False and c.mesh_states()[mesh_long] == "ok"
assert "plasma_bake_01 baked: 1 mesh" in s.message, s.message
assert SELECTION == ["|plasma_bake_01"]
set_attr(mesh_long + ".visibility", True)
delete("plasma_bake_01")
select([])
pal.refresh_selection()

# 4 quinquies. v0.21.1 : traits déplacés à l'outil Move de Maya (translate), le maillage suit.
circle = [n for n in ls(type="plasmaDessin") if json.loads(get_attr(n + ".plasmaData"))["type"] == "circle"][0]
cxf = NODES[circle]["parent"]
c0 = json.loads(get_attr(circle + ".plasmaData"))["center"]
n_fills = len(FILLS)
set_attr(cxf + ".translate", 0.5, 0.0, 0.25)
assert c.scene.moved_drawings() == [(NODES[cxf]["uuid"], (0.5, 0.0, 0.25))], c.scene.moved_drawings()
c.apply_moves()
dc = json.loads(get_attr(circle + ".plasmaData"))
assert abs(dc["center"][0] - c0[0] - 0.5) < 1e-9 and abs(dc["center"][1] - c0[1] - 0.25) < 1e-9, (c0, dc["center"])
assert dc["draw3d"][0][1] == 0.0 and get_attr(cxf + ".translate") == (0.0, 0.0, 0.0)
assert len(FILLS) == n_fills + 1 and "1 line moved" in s.message and "updated" in s.message, s.message
assert c.mesh_states()[mesh_long] == "ok" and c.scene.moved_drawings() == []
# The container moved: both lines follow, the mesh is rebuilt once.
paths_ = [n for n in ls(type="plasmaDessin") if json.loads(get_attr(n + ".plasmaData"))["type"] == "path"]
p0 = json.loads(get_attr(paths_[0] + ".plasmaData"))["points"][0]
set_attr(conts[0] + ".translate", 1.0, 0.0, 0.0)
assert len(c.scene.moved_drawings()) == 2
c.apply_moves()
p1 = json.loads(get_attr(paths_[0] + ".plasmaData"))["points"][0]
assert abs(p1[0] - p0[0] - 1.0) < 1e-9 and abs(p1[1] - p0[1]) < 1e-9, (p0, p1)
assert get_attr(conts[0] + ".translate") == (0.0, 0.0, 0.0) and len(FILLS) == n_fills + 2, len(FILLS)
assert "2 lines moved" in s.message, s.message
# After a manipulator drag: Maya's move undone then done again here (one Ctrl+Z).
undone = []
def _undo_info(*a, **k):
    if k.get("q") and k.get("undoName"):
        return "move -r -os -wd 0.5 0 0"
    return None
def _undo():
    undone.append(1)
    set_attr(cxf + ".translate", 0.0, 0.0, 0.0)
cmds.undoInfo.side_effect = _undo_info
cmds.undo.side_effect = _undo
select([cxf])
set_attr(cxf + ".translate", -0.5, 0.0, 0.0)
c.apply_moves(after_drag=True)
cmds.undoInfo.side_effect = None
cmds.undo.side_effect = None
assert undone == [1] and get_attr(cxf + ".translate") == (0.0, 0.0, 0.0)
dc2 = json.loads(get_attr(circle + ".plasmaData"))
assert abs(dc2["center"][0] - dc["center"][0] - 0.5) < 1e-9, (dc["center"], dc2["center"])   # +1 container -0.5 own
select([])
pal.refresh_selection()
assert "Move lines" in pal.move_note.text()

# 4 sexies. v0.22.0 : quatre traits ouverts qui se croisent (#), sans chemin : le Fill ferme.
before = set(ls(type="plasmaDessin"))
assert c.activate("segment")
for a, b in (((19, 0), (27, 0)), ((19, 6), (27, 6)), ((20, -1), (20, 7)), ((26, -1), (26, 7))):
    s.pending = Pending("segment", [a, b], segments=2, ctrl=sp.straight(a, b))
    assert s.on_key("validate")
c.deactivate()
diese = [n for n in ls(type="plasmaDessin") if n not in before]
assert len(diese) == 4, diese
select([NODES[n]["parent"] for n in diese])
pal.refresh_selection()
step, todo, advised = pal.next_step()
assert step == "3" and advised == "fill" and "4 selected lines" in todo, (step, todo)
n_fills = len(FILLS)
pal.fill_btn.click()
assert len(FILLS) == n_fills + 1, s.message
assert "4 open lines closed by the fill" in s.message and "8 overshoots cut" in s.message, s.message
diese = [n for n in ls(type="plasmaDessin") if "|plasma_segment_" in n]   # now in their container
conts_d = {"|".join(n.split("|")[:3]) for n in diese}
assert len(diese) == 4 and len(conts_d) == 1 and "|plasma_container_" in list(conts_d)[0], diese
delete(list(conts_d))              # container, its 4 lines and its mesh: the next steps start clean
c.scene.invalidate()
assert not [n for n in ls(type="plasmaDessin") if "|plasma_segment_" in n]
select([])
pal.refresh_selection()

# 4 septies. v0.23.0 : traits dans l'air, sans scan. Contour au sol + un trait sur le plan
#    Front (Z = 2) à 1 de haut : le Fill tend une surface 3D entre eux.
before = set(ls(type="plasmaDessin"))
assert c.activate("segment")
for a, b in (((30, 0), (36, 0)), ((36, 0), (36, 4)), ((36, 4), (30, 4)), ((30, 4), (30, 0))):
    s.pending = Pending("segment", [a, b], segments=2, ctrl=sp.straight(a, b))
    assert s.on_key("validate")
assert c.set_air_plane("+Z", 2.0) and c.scene.lifter.air and c.air_label() == "Front plane Z = 2"
pal.refresh()
assert pal.air_row.isVisible() and not pal.side_row.isVisible() and pal.sup_ground.isChecked()
assert pal.sec_support.summary.text() == "Front plane Z = 2", pal.sec_support.summary.text()
assert pal.air_axis.currentData() == "+Z" and abs(pal.air_at.value() - 2.0) < 1e-9
pal.show_step(0)
shot(pal, "plan-air")
s.pending = Pending("segment", [(30, 1), (36, 1)], segments=4, ctrl=sp.straight((30, 1), (36, 1)))
assert s.on_key("validate")
c.deactivate()
made = [n for n in ls(type="plasmaDessin") if n not in before]
assert len(made) == 5, made
ridge = [n for n in made if json.loads(get_attr(n + ".plasmaData")).get("surface", {}).get("air")]
assert len(ridge) == 1, made
dr = json.loads(get_attr(ridge[0] + ".plasmaData"))
assert dr["surface"]["axis"] == "+Z" and dr["surface"]["plane"]["point"] == [0.0, 0.0, 2.0], dr["surface"]
assert all(abs(q[2] - 2.0) < 1e-9 and abs(q[1] - 1.0) < 1e-9 for q in dr["surface"]["points3d"]), dr
select([NODES[n]["parent"] for n in made])
pal.refresh_selection()
n_fills = len(FILLS)
pal.fill_btn.click()
assert len(FILLS) == n_fills + 1, s.message
assert "3D surface" in s.message, s.message
fz = FILLS[-1]
ys = [v[1] for v in fz["vertices"]]
assert max(ys) > 0.9 and min(ys) > -0.05 and all(len(v) == 3 for v in fz["vertices"]), (min(ys), max(ys))
assert json.loads(fz["attrs"]["plasmaSource"])["axis"] == "3d"
# The ridge moved along Z with Maya's Move tool: its plane goes with it, the mesh follows.
ridge = [n for n in ls(type="plasmaDessin")
         if json.loads(get_attr(n + ".plasmaData")).get("surface", {}).get("air")]   # now in its container
rxf = NODES[ridge[0]]["parent"]
set_attr(rxf + ".translate", 0.0, 0.0, 0.5)
c.apply_moves()
dr2 = json.loads(get_attr(ridge[0] + ".plasmaData"))
assert dr2["surface"]["plane"]["point"] == [0.0, 0.0, 2.5], dr2["surface"]["plane"]
assert all(abs(q[2] - 2.5) < 1e-9 for q in dr2["surface"]["points3d"]), dr2["surface"]["points3d"]
assert len(FILLS) == n_fills + 2 and "moved as" not in s.message, s.message
# Back on the ground; editing the ridge brings its own plane back (Front, Z = 2.5).
assert c.set_air_plane("+Y", 0.0) and not c.scene.lifter.active
select([rxf])
pal.refresh_selection()
pal.edit_btn.click()
assert c.scene.lifter.air and c.scene.lifter.frame.name == "+Z" and abs(c.scene.lifter.plane.d - 2.5) < 1e-9
s.on_key("cancel")
c.deactivate()
assert c.set_air_plane("+Y", 0.0)
cont_air = {"|".join(n.split("|")[:3]) for n in ls(type="plasmaDessin") if "|plasma_container_" in n
            and n.split("|")[2] == rxf.split("|")[2]}
delete(list(cont_air))
c.scene.invalidate()
select([])
pal.refresh_selection()

# 5. Une courbe Maya (degré 3) + Créer un chemin : chemin ouvert, la courbe Maya reste.
curve(degree=3, point=[[5, 0, 0], [8, 0, 3], [11, 0, 0]], knot=[0, 0, 0, 1, 1, 1], name="arc_maya")
select(["arc_maya"])
pal.refresh_selection()
assert "1 Maya curve" in pal.sec_lines.summary.text() and pal.path_btn.isEnabled()
pal.path_btn.click()
assert obj_exists("arc_maya")
arcs = [n for n in ls(type="plasmaDessin") if json.loads(get_attr(n + ".plasmaData"))["type"] == "path"
        and not json.loads(get_attr(n + ".plasmaData"))["closed"]]
assert len(arcs) == 1 and len(json.loads(get_attr(arcs[0] + ".plasmaData"))["points"]) == 17
assert "Open" in s.message and "Close" in s.message, s.message

# 6. « Convertir en courbes Maya » n'existe plus (v0.15) ; Straighten et Bake (v0.21.0) sont à l'étape BAKE.
assert pal.straighten_btn.text() == "Straighten" and pal.bake_btn.text() == "Bake"
pal.show_step(0)
# v0.17 compact: the 8 tools on one row, 26 px high, icon only (name in the tooltip).
_ys = {b.geometry().y() for b in pal.tool_buttons.values()}
assert len(_ys) == 1 and all(b.height() <= 26 and not b.text() for b in pal.tool_buttons.values()), _ys
# Circle: From Center / Edge only with the Circle tool.
pal.tool_buttons["circle"].click()
assert pal.from_row.isVisibleTo(pal)
pal.circle_edge.click()
assert s.settings.circle_from == "edge" and "edge" in pal.sec_draw.summary.text()
pal.circle_center.click()
assert s.settings.circle_from == "center"
pal.tool_buttons["trace"].click()
assert not pal.from_row.isVisibleTo(pal)
# Tous les boutons, cases, champs et curseurs de la palette ont une infobulle.
missing = [w.text() if hasattr(w, "text") else type(w).__name__
           for w in pal.findChildren(QtWidgets.QAbstractButton) + pal.findChildren(QtWidgets.QAbstractSpinBox)
           + pal.findChildren(QtWidgets.QComboBox)
           + [x for x in pal.findChildren(QtWidgets.QAbstractSlider) if not isinstance(x, QtWidgets.QScrollBar)]
           if not w.toolTip() and w.objectName() not in ("qt_spinbox_lineedit",)
           and not isinstance(w.parent(), (QtWidgets.QAbstractSpinBox, QtWidgets.QScrollBar))]
assert not missing, "sans infobulle : %s" % missing

# 7. Ancienne courbe PLASMA (v0.13) toujours lue, et remplacée par un nœud à l'édition.
legacy = curve(degree=1, point=[[0, 0, 10], [4, 0, 10]], knot=[0, 1], name="plasma_segment_ancien")
set_attr(legacy + ".plasmaData", json.dumps({"type": "segment", "points": [[0, 10], [4, 10]], "closed": False,
                                              "control_polygon": [[0, 10], [2, 10], [4, 10]], "segments": 1}))
comps = {cc["name"]: cc for cc in c.scene.components()}
assert "|" + legacy in comps and comps["|" + legacy]["points"] == [(0, 10), (4, 10)]
select([legacy])
pal.refresh_selection()
pal.edit_btn.click()
assert s.pending is not None and s.pending.kind == "segment"
s.on_key("validate")
assert len(ls(type="plasmaDessin")) == 4, (ls(type="plasmaDessin"), s.message, [n for n in NODES if "ancien" in n])
assert not [n for n in NODES if "ancien" in n and NODES[n]["type"] == "nurbsCurve"]
# 8. v0.17: on a scan, flat plane, Circle from its edge (Support rows, white Flat plane, From row).
from plasma_dessin.core.surface import fit_plane, heightfield   # noqa: E402
_scan = heightfield(lambda x, z: 1.0 + 0.05 * x, 0, 30, 0, 20, 30, 20)
c.scene.lifter.set_surface(_scan, "|HEAD_BOSS_scan")
_plane, _info = fit_plane(_scan, c.scene.lifter.frame, (10.0, 10.0), 2.0)
c.scene.lifter.set_plane(_plane)
s.set_scan_fit(False)
pal.tool_buttons["circle"].click()
pal.circle_edge.click()
select([])
pal.sec_support.set_open(True)      # folded earlier in this test
pal.refresh_selection()
assert pal.sup_plane.isChecked() and pal.side_row.isVisibleTo(pal) and pal.offset_row.isVisibleTo(pal), (pal.sup_plane.isChecked(), pal.side_row.isVisibleTo(pal), pal.offset_row.isVisibleTo(pal), c.scene.lifter.active, c.plane_mode, _info)
assert pal.plane_row.isVisibleTo(pal) and pal.from_row.isVisibleTo(pal) and pal.from_row.isEnabled()
assert pal.fit_row.isVisibleTo(pal) and pal.fit.isEnabled() and not pal.fit.isChecked()   # Fit off: by hand
shot(pal, "scan")
# 9. v0.18: Circle on the scan with Fit on: plasma_retopo's Angle / Tolerance / Phase rows.
pal.sup_scan.click()
s.set_scan_fit(True)
pal.refresh_selection()
assert pal.fit.isChecked() and pal.fit_angle_row.isVisibleTo(pal) and pal.fit_tol_row.isVisibleTo(pal)
assert pal.fit_phase_row.isVisibleTo(pal) and pal.fit_tol.text() == "Auto" and not pal.from_row.isEnabled()
shot(pal, "fit")
# 10. v0.27.0: no Segment button; leaving DRAW LINES for QUAD MESH turns the draw tool off.
assert "segment" not in pal.tool_buttons and pal.grid.text() == "Grid" and pal.points.text() == "Lines"
assert c.active and s.pending is None
pal.step_buttons[1].click()
assert not c.active and pal.pages.currentIndex() == 1 and pal.step_buttons[1].isChecked()
pal.step_buttons[0].click()
assert pal.pages.currentIndex() == 0
c.deactivate()
# 11. v0.29.0: middle drag on a point of a validated line with the tool off (QUAD MESH page):
#     the point moves, the drawing is saved at the release, the tool goes back off.
from plasma_dessin.core.session import Pointer as _Ptr
pal.step_buttons[1].click()
assert not c.active and c._mmb_filter is not None
_sn = [q for q in s._snaps()]
c.clear_source()                    # the drawings of this test lie on the ground
c.scene.lifter.set_plane(None)
c.scene.lifter.set_frame("+Y")
c.scene.invalidate()
_sn = [q for q in s._snaps()]
_on_ground = [q for q in _sn if not (c.scene.find(q.comp_id) or (0, 0, {}))[2].get("surface")
              and (c.scene.find(q.comp_id) or (0, 0, {}))[2].get("type") in ("trace", "path", "rect", "segment")]
assert _on_ground, ("a line on the ground", sorted({(c.scene.find(q.comp_id) or (0, 0, {}))[2].get("type") for q in _sn}))
_target = _on_ground[0]
_sn = [q for q in _sn if q.comp_id == _target.comp_id]
_cid = _target.comp_id
_before = json.dumps(c.scene.find(_cid)[2].get("points"))
_proj = lambda p: (p[0] * 20.0, p[1] * 20.0)
def _fake_ptr(view, root, event):
    lp = event.position()
    return _Ptr((lp.x(), lp.y()), (lp.x() / 20.0, lp.y() / 20.0), _proj, middle=True)
c._mmb_pointer = _fake_ptr
c._view_under = lambda gp: ("view", "root", None)
s._snaps = lambda: _sn
def _mev(t, x, y):
    held = QtCore.Qt.NoButton if t == QtCore.QEvent.MouseButtonRelease else QtCore.Qt.MiddleButton
    return QtGui.QMouseEvent(t, QtCore.QPointF(x, y), QtCore.QPointF(x, y), QtCore.Qt.MiddleButton, held,
                             QtCore.Qt.NoModifier)
x0, y0 = _proj(_target.pos)
assert not c._mmb_event(None, _mev(QtCore.QEvent.MouseButtonPress, x0 + 500, y0 + 500))   # off the lines
assert c._mmb_event(None, _mev(QtCore.QEvent.MouseButtonPress, x0, y0)), s.message
assert c._passive is not None and s.editing == _cid and s.gesture.get("autosave"), (s.message, s.gesture)
for k in range(1, 5):
    assert c._mmb_event(None, _mev(QtCore.QEvent.MouseMove, x0 + 6 * k, y0 + 4 * k))
assert c._mmb_event(None, _mev(QtCore.QEvent.MouseButtonRelease, x0 + 24, y0 + 16))
assert c._passive is None and s.pending is None and s.editing is None and not c.active, (s.message, c.active)
assert "Point moved" in s.message, s.message
assert json.dumps(c.scene.find(_cid)[2].get("points")) != _before
del c._mmb_pointer, c._view_under, s._snaps
pal.step_buttons[0].click()

print("ESSAI UI OK : nœuds, chemin, remplissage lié, édition, Bevel point, Arc, Bevel, infobulles, ancienne courbe")

# ------------------------------------------------------------------ planche (rendu hors Maya)
if OUT:
    os.makedirs(OUT, exist_ok=True)
    keys = [k for k in ("avant", "repos", "selection", "edition", "update", "bake", "plan-air", "scan", "fit")
            if k in shots]
    vtag = "v" + pal.windowTitle().rsplit("v", 1)[-1].strip()
    titles = {"avant": "Avant (v0.16)", "repos": vtag + " : au repos",
              "selection": vtag + " : 4 courbes sélectionnées", "edition": vtag + " : édition d'un cercle",
              "bevel": vtag + " : Bevel point en cours",
              "update": vtag + " : QUAD MESH, maillage périmé",
              "bake": vtag + " : BAKE, maillage sélectionné",
              "plan-air": vtag + " : plan Front dans l'air (sans scan)",
              "scan": vtag + " : plan net, cercle par le bord",
              "fit": vtag + " : Circle sur le scan, réglages du script"}
    widths = [shots[k].width() / max(shots[k].devicePixelRatio(), 1.0) for k in keys]
    heights = [shots[k].height() / max(shots[k].devicePixelRatio(), 1.0) for k in keys]
    W = int(20 + sum(w + 24 for w in widths))
    H = int(max(heights) + 112)
    img = QtGui.QImage(W, H, QtGui.QImage.Format_ARGB32)
    img.fill(QtGui.QColor(14, 17, 21))
    g = QtGui.QPainter(img)
    g.setRenderHint(QtGui.QPainter.Antialiasing)
    f = g.font()
    f.setPointSize(13)
    g.setFont(f)
    g.setPen(QtGui.QColor(235, 235, 235))
    g.drawText(20, 30, "Palette PLASMA %s · taille réelle · RENDU HORS MAYA (Qt hors écran, faux Maya)" % vtag)
    f.setPointSize(10)
    g.setFont(f)
    x = 20
    for k, w in zip(keys, widths):
        g.setPen(QtGui.QColor(160, 170, 180))
        g.drawText(int(x), 62, titles[k])
        # Window title bar, as Maya shows it (the version is in the title).
        g.fillRect(int(x), 72, int(w), 22, QtGui.QColor(43, 47, 54))
        g.drawPixmap(int(x) + 5, 75, pal.windowIcon().pixmap(16, 16))
        g.setPen(QtGui.QColor(220, 225, 230))
        g.drawText(int(x) + 27, 88, pal.windowTitle() if k != "avant" else "PLASMA · Force Lines   v0.16.0")
        g.drawPixmap(int(x), 94, shots[k])
        x += w + 24
    g.end()
    path = os.path.join(OUT, "30-palette-%s.png" % vtag.replace(".", ""))
    img.save(path)
    print(path)
