"""Adaptateur de scène Maya : lecture des points d'accroche et création
annulable des composants validés.

Depuis la v0.14, chaque composant est un nœud PLASMA `plasmaDessin` (plug-in
`plasma_dessin_noeuds`) qui garde toutes ses données de dessin et reste
éditable. Les anciennes courbes NURBS avec `plasmaData` sont toujours lues."""
import hashlib
import json
import os
import time

import maya.api.OpenMaya as om
from maya import cmds

from ..core.session import LABELS, SnapPoint
from ..core import surface as surf_core
from ..core import hauteurs
from ..core.surface import Lifter

GROUP = "PLASMA_lines"
OLD_GROUPS = ("PLASMA_lignes",)   # name used before v0.16: still found and used
DATA_ATTR = "plasmaData"
SOURCE_ATTR = "plasmaSource"   # sur un remplissage : ses dessins et ses réglages
CONTAINER_ATTR = "plasmaContainer"   # Path Container: the drawings a fill takes (v0.19.3)
CONTAINER_ICON = "plasma_container.png"   # sand box, unlike the PLASMA_lines folder (v0.20.2)
MESH_ICON = "plasma_mesh.png"   # blue quads: polygonal, unlike the green lines (v0.20.4)
MESH_COLOR = (0.0, 0.67, 0.93)  # Outliner name + wireframe of the meshes PLASMA makes
NODE_TYPE = "plasmaDessin"
# Transforms of drawings and containers: rotate / scale / shear locked; translate
# free since v0.21.1 (Maya's Move tool; the move is then written in the data).
LOCKED = ("rotate", "scale", "shear")
NODES_PLUGIN = "plasma_dessin_noeuds"
NODES_PLUGIN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), NODES_PLUGIN + ".py")
COLOR = (0.95, 0.27, 0.32)  # v0.38.0 : rouge des lignes de bord (vert avant)
GUIDE_COLOR = (0.67, 0.55, 1.0)  # violet : lignes guides internes
LABELS = dict(LABELS, path="Path")
ICONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icons")
ICON_KINDS = ("segment", "freehand", "trace", "rect", "circle", "arc", "bevel", "path", "classic", "bevel_path", "curve",
              "tube_path")


def _icons_on_path():
    """Le dossier d'icônes de PLASMA est ajouté à XBMLANGPATH : Maya y trouve
    out_plasmaDessin.png, l'icône de tout nœud de dessin dans l'Outliner."""
    try:
        cur = os.environ.get("XBMLANGPATH", "")
        if ICONS_DIR not in cur.split(os.pathsep):
            os.environ["XBMLANGPATH"] = ICONS_DIR + (os.pathsep + cur if cur else "")
    except Exception:  # noqa: BLE001 - confort seulement
        pass


_icons_on_path()


def _fn_api1(node):
    """MFnDependencyNode of the old Python API (maya.OpenMaya): in Maya 2027,
    setIcon / icon exist there only, not in API 2.0."""
    import maya.OpenMaya as om1   # noqa: N813 - Maya's own module name
    sel = om1.MSelectionList()
    sel.add(node)
    obj = om1.MObject()
    sel.getDependNode(0, obj)
    return om1.MFnDependencyNode(obj)


def set_icon(node, file_name):
    """Icône d'un nœud dans l'Outliner (MFnDependencyNode.setIcon). API 2.0 if
    this Maya has it, else the old API (Maya 2027: old API only). Comfort only:
    False when neither works, and the reason goes to the log."""
    path = os.path.join(ICONS_DIR, file_name).replace("\\", "/")
    try:
        sel = om.MSelectionList()
        sel.add(node)
        fn = om.MFnDependencyNode(sel.getDependNode(0))
        if hasattr(fn, "setIcon"):
            fn.setIcon(path)
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        _fn_api1(node).setIcon(path)
        return True
    except Exception as exc:  # noqa: BLE001
        _log_icon_failure(node, exc)
        return False


def icon_of(node):
    """Icon file set on a node ("" when none): API 2.0 if present, else the old API."""
    try:
        sel = om.MSelectionList()
        sel.add(node)
        fn = om.MFnDependencyNode(sel.getDependNode(0))
        if hasattr(fn, "icon"):
            return fn.icon() or ""
    except Exception:  # noqa: BLE001
        pass
    try:
        return _fn_api1(node).icon() or ""
    except Exception:  # noqa: BLE001
        return ""


def _log_icon_failure(node, exc):
    try:
        from .controller import log
        log("icon not set on %s: %s" % (node, exc))
    except Exception:  # noqa: BLE001
        pass


def group_name():
    """The storage group of this scene: an existing one (any version), else the new name."""
    for name in (GROUP,) + OLD_GROUPS:
        if cmds.objExists(name):
            return name
    return GROUP


def set_node_icons(xform, shape, file_name):
    """Icon on the transform AND its shape: the Outliner shows the shape's icon
    for a transform that holds one shape."""
    ok = set_icon(xform, file_name)
    if shape:
        ok = set_icon(shape, file_name) or ok
    return ok


def style_mesh(mesh):
    """v0.20.4 (Romain: « une icône et couleur bleu pour les path car c'est du
    polygonal pour différencier des traits »): a mesh PLASMA made (Fill,
    Thickness) gets the blue quads icon, its name in blue in the Outliner and
    a blue wireframe. `mesh` as plasmaQuadFill gives it (a list in Maya).
    Comfort only: never raises."""
    node = mesh[0] if isinstance(mesh, (list, tuple)) else mesh
    if not node:
        return False
    try:
        if not cmds.objExists(node):
            return False
        shapes = cmds.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True) or []
        set_node_icons(node, shapes[0] if shapes else None, MESH_ICON)
        cmds.setAttr(node + ".useOutlinerColor", True)
        cmds.setAttr(node + ".outlinerColor", *MESH_COLOR)
        for sh in shapes:
            cmds.setAttr(sh + ".overrideEnabled", True)
            cmds.setAttr(sh + ".overrideRGBColors", True)
            cmds.setAttr(sh + ".overrideColorRGB", *MESH_COLOR)
        return True
    except Exception as exc:  # noqa: BLE001
        _log_icon_failure(node, exc)
        return False


def icon_for(data):
    """Fichier d'icône d'un dessin : sa forme, en vert (bord) ou violet (guide)."""
    kind = data.get("type")
    return "plasma_%s_%s.png" % ("g" if data.get("role") == "guide" else "n",
                                 kind if kind in ICON_KINDS else "trace")


def ensure_nodes_plugin():
    """Charge le plug-in du nœud de dessin, et le marque en chargement
    automatique pour que les scènes avec des dessins PLASMA s'ouvrent bien."""
    if not cmds.pluginInfo(NODES_PLUGIN, q=True, loaded=True):
        cmds.loadPlugin(NODES_PLUGIN_PATH, quiet=True)
    try:
        cmds.pluginInfo(NODES_PLUGIN_PATH, edit=True, autoload=True)
    except Exception:  # noqa: BLE001 - confort seulement
        pass



def _stamp_edit(data, old=None):
    """v0.23.1: time of the drawing's last change, kept in its data ("edited").
    Where lines no longer agree, the Fill in the air follows the newest one.
    Rewritten unchanged (Edit then W without a move): the old time stays."""
    if old is not None:
        a = {k: v for k, v in data.items() if k != "edited"}
        b = {k: v for k, v in old.items() if k != "edited"}
        if json.dumps(a, sort_keys=True, default=list) == json.dumps(b, sort_keys=True, default=list) \
                and "edited" in old:
            data["edited"] = old["edited"]
            return data
    data["edited"] = round(time.time(), 3)
    return data

def _visible(node):
    """The node and its parents shown (a hidden drawing is not picked)."""
    path = node
    while path:
        try:
            if not cmds.getAttr(path + ".visibility"):
                return False
        except Exception:  # noqa: BLE001
            return True
        path = path.rsplit("|", 1)[0] if "|" in path.strip("|") else ""
    return True


class MayaScene:
    def __init__(self):
        self._cache = None
        self._pick = None
        # Mesh source (scan) : relève les points dessinés en (x, z) sur le mesh.
        self.lifter = Lifter(offset=0.3)    # v0.40.6: less stuck to the scan (Romain, 7 déc 10 h 58)
        # Appelé après la réécriture d'un dessin, dans le même pas d'annulation :
        # la couche outil y refait les remplissages liés à ce dessin.
        self.after_update = None

    def invalidate(self):
        self._cache = None
        self._pick = None

    def pick_lines(self):
        """v0.37.0 (Romain, 21 h 32: « Les draw doivent être selectionnable en
        click dessus »): [(id, 3D line shown, 3D points)] of the visible drawings,
        read once until the scene changes."""
        if getattr(self, "_pick", None) is not None:
            return self._pick
        out = []
        for node, holder in self._items():
            try:
                if not _visible(node):
                    continue
                data = self._data(holder)
                surf = data.get("surface") or {}
                line = data.get("draw3d") or data.get("curve3d") or surf.get("points3d") or []
                pts = surf.get("points3d") or data.get("points3d") or []
                if not line:
                    pts2 = data.get("points") or []
                    line = pts = [(float(q[0]), 0.0, float(q[1])) for q in pts2]
                line = [tuple(map(float, q[:3])) for q in line]
                if data.get("closed") and len(line) > 2:
                    line = line + [line[0]]
                out.append((cmds.ls(node, uuid=True)[0], line, [tuple(map(float, q[:3])) for q in pts]))
            except Exception:  # noqa: BLE001 - an unreadable node is not pickable
                continue
        self._pick = out
        return out

    def unit_label(self):
        return cmds.currentUnit(q=True, linear=True)

    # ----------------------------------------------------------- lecture
    def _items(self):
        """[(transform, porteur des données)] : nœuds PLASMA (données sur la forme)
        puis anciennes courbes (données sur le transform)."""
        out = []
        for shape in cmds.ls(type=NODE_TYPE, long=True) or []:
            parent = cmds.listRelatives(shape, parent=True, fullPath=True) or []
            if parent:
                out.append((parent[0], shape))
        legacy = cmds.ls("*.%s" % DATA_ATTR, objectsOnly=True, recursive=True, long=True) or []
        out += [(n, n) for n in legacy if cmds.objectType(n) == "transform"]
        return out

    def _curves(self):
        return [t for t, _ in self._items()]

    @staticmethod
    def _data(holder):
        return json.loads(cmds.getAttr("%s.%s" % (holder, DATA_ATTR)) or "{}")

    def snap_points(self):
        if self._cache is None:
            self._cache = self._read_points()
        return self._cache

    def _drawn(self, node, data):
        """Points 2D du composant dans le repère de dessin courant, et ses données.

        Même repère qu'à la création : les points dessinés exacts. Sinon (autre
        axe de projection, ou courbe du sol vue depuis un scan de côté), les
        points 3D sont reprojetés ; les données géométriques (centre, coins...)
        de l'ancien repère sont alors retirées."""
        lf = self.lifter
        surf = data.get("surface") or {}
        current = lf.frame.name if lf.active else "+Y"
        if data.get("points") and (surf.get("axis", "+Y") if surf else "+Y") == current:
            return [(q[0], q[1]) for q in data["points"]], data
        if surf.get("points3d"):
            p3 = [tuple(q) for q in surf["points3d"]]
        elif not surf and data.get("points"):
            # A drawing of the ground seen from another plane (v0.23.0: planes in the air).
            p3 = [(float(q[0]), 0.0, float(q[1])) for q in data["points"]]
        else:
            sel = om.MSelectionList()
            sel.add(node)
            path = sel.getDagPath(0)
            path.extendToShape()
            p3 = [(p.x, p.y, p.z) for p in om.MFnNurbsCurve(path).cvPositions(om.MSpace.kWorld)]
        pts = []
        for q in p3:
            q2 = lf.to2d(q)
            # Une courbe périodique répète ses premiers CV : on dédoublonne.
            if not any(abs(q2[0] - s[0]) < 1e-6 and abs(q2[1] - s[1]) < 1e-6 for s in pts):
                pts.append(q2)
        if data.get("points") or surf:
            data = {k: data[k] for k in ("type", "closed", "role", "segments") if k in data}
        return pts, data

    def _read_points(self):
        pts = []
        for node, holder in self._items():
            try:
                uuid = cmds.ls(node, uuid=True)[0]
                data = self._data(holder)
                self.lifter.remember_data(data)     # v0.38.0: snaps keep their place on the scan
                keep = self._seen_here(data)
                drawn = self._drawn(node, data)[0]
                try:
                    drawn = self.lifter.anchored(data, drawn)   # v0.41.10: their place on the scan
                except Exception:  # noqa: BLE001 - plain points, as before
                    pass
                for i, q in enumerate(drawn):
                    if keep is None or keep(q):
                        pts.append(SnapPoint(uuid, i, q))
            except Exception:  # courbe modifiée à la main, supprimée, etc.
                continue
        return pts

    def _seen_here(self, data):
        """v0.30.2 (Romain, 15 h 44: « Il y a encore plein de points volants »): the
        points of a drawing made on another support (another side of the scan, the
        ground) are put back in the current view along its axis, where they are not:
        a curve of the ground became a row of points across the jerrycan. Only those
        that land back where they are (an edge seen from both sides) stay as snaps
        and dots. None: every point stays (same side, or no scan)."""
        lf = self.lifter
        if not lf.active:
            return None
        surf = data.get("surface") or {}
        if surf and surf.get("axis", "+Y") == lf.frame.name and not surf.get("air"):
            same_plane = (not surf.get("plane")) == (lf.plane is None)
            if same_plane:
                return None
        p3 = [tuple(q) for q in surf.get("points3d") or ()]
        if not p3:
            return lambda q: False
        size = getattr(lf.scan, "size", 1.0) or 1.0
        tol = max(3.0 * lf.offset, 0.01 * size)

        def keep(q):
            r = lf.to3d(q)
            return min(sum((r[k] - t[k]) ** 2 for k in range(3)) for t in p3) <= tol * tol
        return keep

    def components(self):
        """Composants validés : type, fermeture et points 2D du repère courant."""
        out = []
        for node, holder in self._items():
            try:
                data = self._data(holder)
                pts, data2 = self._drawn(node, data)
                if "edited" in data and isinstance(data2, dict) and "edited" not in data2:
                    data2 = dict(data2, edited=data["edited"])
                p3, normal = self.points3(data)
                out.append({"id": cmds.ls(node, uuid=True)[0], "name": node,
                            "type": data.get("type"), "closed": bool(data.get("closed")),
                            "points": pts, "data": data2,
                            "axis": (data.get("surface") or {}).get("axis", "+Y"),
                            "node": holder != node, "points3": p3, "support_normal": normal})
            except Exception:
                continue
        return out

    @staticmethod
    def points3(data):
        """(3D points matching the drawing's own points, normal of the plane it
        was drawn on) — for the Fill between lines on several planes (v0.23.0).
        Ground: (x, 0, z) and +Y. On a scan or a plane: its lifted points."""
        surf = data.get("surface") or {}
        pts = data.get("points") or []
        p3 = surf.get("points3d") or []
        if surf and len(p3) == len(pts) and p3:
            pts3 = [tuple(map(float, q[:3])) for q in p3]
        elif data.get("heights") and len(data.get("draw3d") or ()) == len(pts) and pts:
            pts3 = [tuple(map(float, q[:3])) for q in data["draw3d"]]     # v0.40.3: raised on the ground
        elif surf and data.get("draw3d"):
            pts3 = [tuple(map(float, q[:3])) for q in data["draw3d"]]
        else:
            pts3 = [(float(q[0]), 0.0, float(q[1])) for q in pts]
        if surf.get("plane"):
            normal = tuple(surf["plane"].get("normal") or (0.0, 1.0, 0.0))
        elif surf:
            normal = surf_core.Frame(surf.get("axis", "+Y")).w()
        else:
            normal = (0.0, 1.0, 0.0)
        return pts3, normal

    def find(self, comp_id):
        """(transform, porteur, données) du composant d'identifiant comp_id, ou None."""
        for node, holder in self._items():
            try:
                if cmds.ls(node, uuid=True)[0] == comp_id:
                    return node, holder, self._data(holder)
            except Exception:  # noqa: BLE001
                continue
        return None

    def decorate(self):
        """Remet les icônes de l'Outliner : le groupe de rangement et chaque
        dessin (forme, bord ou guide). Appelé à l'ouverture de la palette et à
        l'activation de l'outil, au cas où la scène ne les aurait pas gardées."""
        count = 0
        try:
            group = group_name()
            if cmds.objExists(group):
                count += bool(set_icon(group, "plasma_groupe.png"))
                for node in cmds.listRelatives(group, children=True, type="transform", fullPath=True) or []:
                    if self.is_container(node):
                        count += bool(set_icon(node, CONTAINER_ICON))
            # Meshes PLASMA made (v0.20.4): blue, wherever they are.
            made = set(cmds.ls("*.%s" % SOURCE_ATTR, "*.plasmaPlanes", objectsOnly=True,
                               recursive=True, long=True) or [])
            for node in sorted(made):
                if cmds.objectType(node) == "transform":
                    count += bool(style_mesh(node))
            for node, holder in self._items():
                if holder == node:
                    continue   # ancienne courbe Maya : son icône de courbe reste
                try:
                    count += bool(set_node_icons(node, holder, icon_for(self._data(holder))))
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
        self.free_translate()
        return count

    def free_translate(self):
        """Drawings and containers made before v0.21.1 had their translate
        locked: unlocked, so Maya's Move tool moves them."""
        nodes = [n for n, h in self._items() if h != n]
        try:
            group = group_name()
            if cmds.objExists(group):
                nodes += [n for n in cmds.listRelatives(group, children=True, type="transform", fullPath=True) or []
                          if self.is_container(n)]
        except Exception:  # noqa: BLE001
            pass
        for node in nodes:
            try:
                cmds.setAttr(node + ".translate", lock=False)
            except Exception:  # noqa: BLE001
                pass

    # ----------------------------------------------------------- déplacement (v0.21.1)
    def _plasma_chain(self, node):
        """The drawing's transform, then its PLASMA parents (container, the
        PLASMA group): the nodes whose translate moves it. A group of the
        artist above the PLASMA group is never touched."""
        chain, path = [], node
        group = group_name()
        while path:
            chain.append(path)
            if path.split("|")[-1] == group:
                break
            parent = (cmds.listRelatives(path, parent=True, fullPath=True) or [None])[0]
            if not parent or not (self.is_container(parent) or parent.split("|")[-1] == group):
                break
            path = parent
        return chain

    @staticmethod
    def _translate(node):
        try:
            t = cmds.getAttr(node + ".translate")
        except Exception:  # noqa: BLE001
            return (0.0, 0.0, 0.0)
        if t and isinstance(t[0], (list, tuple)):
            t = t[0]
        try:
            return (float(t[0]), float(t[1]), float(t[2]))
        except (TypeError, IndexError, ValueError):
            return (0.0, 0.0, 0.0)

    def moved_drawings(self, eps=1e-6):
        """[(uuid, (tx, ty, tz))]: drawings moved with Maya's Move tool, or whose
        container or PLASMA group was moved. Their data are in world
        coordinates: the sum of these translates is the move."""
        out = []
        for node, holder in self._items():
            if holder == node:
                continue   # ancienne courbe Maya : pas de données monde à décaler
            t = [0.0, 0.0, 0.0]
            for path in self._plasma_chain(node):
                for i, x in enumerate(self._translate(path)):
                    t[i] += x
            if max(abs(x) for x in t) > eps:
                try:
                    out.append((cmds.ls(node, uuid=True)[0], tuple(t)))
                except Exception:  # noqa: BLE001
                    continue
        return out

    def reset_moves(self, comp_ids):
        """Translate back to zero on the moved drawings and their PLASMA parents,
        once the move is written in their data."""
        done = set()
        for cid in comp_ids:
            found = self.find(cid)
            if found is None:
                continue
            for path in self._plasma_chain(found[0]):
                if path in done:
                    continue
                done.add(path)
                if max(abs(x) for x in self._translate(path)) > 0.0:
                    try:
                        cmds.setAttr(path + ".translate", 0.0, 0.0, 0.0)
                    except Exception:  # noqa: BLE001
                        pass

    def write_raw(self, comp_id, data):
        """Writes a drawing's data as given (a rigid move off its support):
        nothing laid again on the scan. Linked meshes follow (after_update)."""
        found = self.find(comp_id)
        if found is None or found[1] == found[0]:
            return None
        node, holder, _old = found
        data = _stamp_edit(dict(data))
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: move %s" % LABELS.get(data.get("type"), "drawing"))
        try:
            cmds.setAttr("%s.%s" % (holder, DATA_ATTR), json.dumps(data), type="string")
            self.invalidate()
            if self.after_update is not None:
                self.after_update(comp_id)
        finally:
            cmds.undoInfo(closeChunk=True)
        self.invalidate()
        return comp_id

    # ----------------------------------------------------------- sélection
    def selection(self):
        """Ce que l'artiste a sélectionné, classé pour la palette :
        dessins PLASMA, maillages (remplissages, assemblages), courbes Maya.
        Le scan (mesh source) n'est jamais compté, ni lu."""
        sel = cmds.ls(selection=True, long=True) or []
        items = {t: h for t, h in self._items()}
        shapes = {h: t for t, h in items.items() if h != t}
        info = {"drawings": [], "open": 0, "closed": 0, "guides": 0, "meshes": [], "curves": [], "scans": [],
                "other": 0, "containers": []}
        src = set(cmds.ls(self.lifter.name, long=True) or []) if self.lifter.active else set()
        seen = set()
        for n in sel:
            node = shapes.get(n, n)
            if node in seen:
                continue
            seen.add(node)
            if node in items:
                try:
                    d = self._data(items[node])
                except Exception:  # noqa: BLE001
                    continue
                info["drawings"].append(cmds.ls(node, uuid=True)[0])
                info["closed" if d.get("closed") else "open"] += 1
                info["guides"] += d.get("role") == "guide"
                continue
            if cmds.objectType(node) != "transform" or node in src:
                info["other"] += 1
                continue
            if self.is_container(node):
                info["containers"].append(cmds.ls(node, uuid=True)[0])
                continue
            kids = cmds.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True) or []
            types = {cmds.objectType(k) for k in kids}
            if "mesh" in types:
                # Remplissage / assemblage PLASMA, ou un autre maillage (un scan à prendre comme support).
                ours = node.split("|")[-1].startswith(("plasma_quads", "plasma_assemblage"))
                try:
                    # plasmaSource: a container's fill is named after it (v0.20.2).
                    ours = ours or any(cmds.attributeQuery(a, node=node, exists=True)
                                       for a in ("plasmaPlanes", SOURCE_ATTR))
                except Exception:  # noqa: BLE001
                    pass
                info["meshes" if ours else "scans"].append(node)
            elif "nurbsCurve" in types:
                info["curves"].append(node)
            else:
                info["other"] += 1
        return info

    def read_maya_curve(self, node):
        """Courbe Maya (pas PLASMA) -> (points 2D du repère courant, fermée).
        Degré 1 : ses CV ; sinon 4 points par travée (au moins 8)."""
        sel = om.MSelectionList()
        sel.add(node)
        path = sel.getDagPath(0)
        path.extendToShape()
        fn = om.MFnNurbsCurve(path)
        closed = fn.form != om.MFnNurbsCurve.kOpen
        if fn.degree == 1:
            p3 = [(p.x, p.y, p.z) for p in fn.cvPositions(om.MSpace.kWorld)]
        else:
            t0, t1 = fn.knotDomain
            n = max(8, 4 * fn.numSpans)
            count = n if closed else n + 1
            p3 = []
            for k in range(count):
                q = fn.getPointAtParam(t0 + (t1 - t0) * k / float(n), om.MSpace.kWorld)
                p3.append((q.x, q.y, q.z))
        pts = []
        for q in p3:
            q2 = self.lifter.to2d(q)
            if not pts or abs(q2[0] - pts[-1][0]) > 1e-9 or abs(q2[1] - pts[-1][1]) > 1e-9:
                pts.append(q2)
        if closed and len(pts) > 2 and abs(pts[0][0] - pts[-1][0]) < 1e-9 and abs(pts[0][1] - pts[-1][1]) < 1e-9:
            pts.pop()
        return pts, closed

    def create_mesh(self, vertices, faces, planes=None, source=None, name=None, fixed=None, verts3d=None):
        """Maillage de quads via la commande annulable du plug-in.

        Avec un mesh source, les sommets sont relevés sur le scan et décalés.
        source : dessins et réglages du remplissage, gardés sur le maillage
        (attribut plasmaSource) pour le refaire quand un dessin change.
        """
        if not name:
            count = len(cmds.ls("plasma_quads_*", type="transform") or []) + 1
            name = "plasma_quads_%02d" % count
            while cmds.objExists(name):
                count += 1
                name = "plasma_quads_%02d" % count
        if verts3d is not None:
            verts = [tuple(v) for v in verts3d]     # v0.23.0: already in 3D (lines on several planes)
        else:
            verts = self.lifter.lift_all(vertices) if self.lifter.active else \
                [(v[0], 0.0, v[1]) for v in vertices]
        for i, q in (fixed or {}).items():
            verts[i] = q   # on the outline of a flat circle / rectangle
        data = {"name": name, "vertices": [list(v) for v in verts], "faces": [list(f) for f in faces]}
        if planes:
            data["planes"] = planes
        if source:
            data["attrs"] = {SOURCE_ATTR: json.dumps(source)}
        made = cmds.plasmaQuadFill(json.dumps(data))
        style_mesh(made)
        return made

    # ---------------------------------------------------------- suivi des maillages (v0.21.0)
    def _data_by_id(self):
        """{uuid: (transform, données brutes)} of every drawing, read once."""
        out = {}
        for node, holder in self._items():
            try:
                out[cmds.ls(node, uuid=True)[0]] = (node, cmds.getAttr("%s.%s" % (holder, DATA_ATTR)) or "")
            except Exception:  # noqa: BLE001
                continue
        return out

    def drawings_stamp(self, ids, index=None):
        """Fingerprint of the drawings a fill is made of: their ids and their
        data. Kept on the mesh (plasmaSource "stamp"): when it no longer matches
        its drawings, the mesh is out of date (QUAD MESH > Update)."""
        index = self._data_by_id() if index is None else index
        h = hashlib.sha1()
        for cid in sorted(set(ids)):
            h.update(cid.encode("utf-8"))
            h.update(b"\0")
            h.update(index.get(cid, (None, "missing"))[1].encode("utf-8"))
            h.update(b"\1")
        return h.hexdigest()[:16]

    def fills(self):
        """[(mesh, source)] of every fill still linked to its drawings."""
        out = []
        for node in cmds.ls("*.%s" % SOURCE_ATTR, objectsOnly=True, recursive=True, long=True) or []:
            try:
                src = json.loads(cmds.getAttr("%s.%s" % (node, SOURCE_ATTR)) or "{}")
            except Exception:  # noqa: BLE001
                continue
            out.append((node, src))
        return out

    def fill_ids(self, src, index=None):
        """The drawings a fill follows now: its container's members, else the
        drawings it was made from that still exist."""
        index = self._data_by_id() if index is None else index
        cont = src.get("container")
        node = self._node_of(cont) if cont else None
        if node is not None:
            return [i for i, (n, _raw) in index.items() if n.startswith(node + "|")]
        return [i for i in src.get("ids", []) if i in index]

    def mesh_states(self, only=None):
        """{mesh: state} of the fills: "ok" (follows its lines), "stale" (a line
        changed since its last fill), "unknown" (made before v0.21: no stamp),
        "orphan" (its lines are gone). only: the meshes to look at."""
        index = self._data_by_id()
        out = {}
        for node, src in self.fills():
            if only is not None and node not in only:
                continue
            ids = self.fill_ids(src, index)
            if not ids:
                out[node] = "orphan"
            elif not src.get("stamp"):
                out[node] = "unknown"
            else:
                out[node] = "ok" if src["stamp"] == self.drawings_stamp(ids, index) else "stale"
        return out

    def linked_meshes(self, comp_id):
        """[(maillage, source)] des remplissages faits avec le dessin comp_id.
        Seuls les attributs plasmaSource sont lus : jamais les sommets."""
        out = []
        for node in cmds.ls("*.%s" % SOURCE_ATTR, objectsOnly=True, recursive=True, long=True) or []:
            try:
                src = json.loads(cmds.getAttr("%s.%s" % (node, SOURCE_ATTR)) or "{}")
            except Exception:  # noqa: BLE001
                continue
            if comp_id in (src.get("ids") or []):
                out.append((node, src))
        return out

    # ---------------------------------------------------------- Path Containers
    @staticmethod
    def is_container(node):
        try:
            return cmds.attributeQuery(CONTAINER_ATTR, node=node, exists=True) is True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _node_of(uuid):
        found = cmds.ls(uuid, long=True) or []
        return found[0] if found else None

    def make_container(self, comp_ids):
        """Path Container (v0.19.3, Romain: "grouper dans un path container un
        ensemble de Draw pour savoir ce qui doit etre pris en compte dans un
        Fill"): a transform under the PLASMA group, the drawings comp_ids moved
        under it (a drawing already in another container leaves it). Returns
        its uuid. Its transform is locked like the drawings' (world data)."""
        group = group_name()
        if not cmds.objExists(group):
            group = cmds.group(empty=True, name=group)
            set_icon(group, "plasma_groupe.png")
        count = 1
        name = "plasma_container_%02d" % count
        while cmds.objExists(name):
            count += 1
            name = "plasma_container_%02d" % count
        xform = cmds.createNode("transform", name=name, parent=group, skipSelect=True)
        cmds.addAttr(xform, longName=CONTAINER_ATTR, dataType="string")
        cmds.setAttr("%s.%s" % (xform, CONTAINER_ATTR), json.dumps({"version": 1}), type="string")
        set_icon(xform, CONTAINER_ICON)
        for attr in LOCKED:
            try:
                cmds.setAttr("%s.%s" % (xform, attr), lock=True)
            except Exception:  # noqa: BLE001
                pass
        uuid = cmds.ls(xform, uuid=True)[0]
        self.add_to_container(uuid, comp_ids)
        return uuid

    def drop_container(self, cont_uuid, former=None):
        """v0.24.0: a container made for a Fill that was refused is taken back:
        its drawings return where they were (former: {drawing uuid: parent}),
        the container is removed."""
        cont = self._node_of(cont_uuid)
        if cont is None:
            return False
        group = group_name()
        for cid in self.container_members(cont_uuid):
            found = self.find(cid)
            if found is None:
                continue
            dest = (former or {}).get(cid) or group
            try:
                if dest and cmds.objExists(dest):
                    cmds.parent(found[0], dest, relative=True)
                else:
                    cmds.parent(found[0], world=True, relative=True)
            except Exception:  # noqa: BLE001 - the drawing stays in the container, which then stays too
                return False
            self.invalidate()
        try:
            cmds.delete(cont)
        except Exception:  # noqa: BLE001
            return False
        self.invalidate()
        return True

    def add_to_container(self, cont_uuid, comp_ids):
        cont = self._node_of(cont_uuid)
        if cont is None:
            return 0
        moved = 0
        for cid in comp_ids:
            found = self.find(cid)
            if found is None:
                continue
            node = found[0]
            parent = (cmds.listRelatives(node, parent=True, fullPath=True) or [None])[0]
            if parent == cont:
                continue
            # Relative: nothing to compensate (every PLASMA transform is identity).
            cmds.parent(node, cont, relative=True)
            moved += 1
        self.invalidate()
        return moved

    def container_of(self, comp_id):
        """uuid of the Path Container holding the drawing comp_id, or None."""
        found = self.find(comp_id)
        if found is None:
            return None
        parent = (cmds.listRelatives(found[0], parent=True, fullPath=True) or [None])[0]
        if parent and self.is_container(parent):
            return cmds.ls(parent, uuid=True)[0]
        return None

    def container_members(self, cont_uuid):
        """Drawings (uuids) under the Path Container."""
        cont = self._node_of(cont_uuid)
        if cont is None:
            return []
        out = []
        for node, _holder in self._items():
            if node.startswith(cont + "|"):
                out.append(cmds.ls(node, uuid=True)[0])
        return out

    def container_name(self, cont_uuid):
        node = self._node_of(cont_uuid)
        return node.split("|")[-1] if node else "?"

    def put_in_container(self, mesh, cont_uuid):
        """A container's fill goes under it in the Outliner (v0.20.2, Romain's
        choice « Dans son container »): hiding the container hides its mesh.
        Absolute parenting, so the mesh does not move. `mesh` as plasmaQuadFill
        gives it (in Maya a list: ['|plasma_quads_01'], 0.20.2 failed on it);
        returns its new full path, in the same form."""
        as_list = isinstance(mesh, (list, tuple))
        node = (mesh[0] if mesh else None) if as_list else mesh
        cont = self._node_of(cont_uuid)
        if cont is None or not node or not cmds.objExists(node):
            return mesh
        uuid = cmds.ls(node, uuid=True) or []        # before: the path changes
        parent = (cmds.listRelatives(node, parent=True, fullPath=True) or [None])[0]
        if parent != cont:
            cmds.parent(node, cont)
        found = cmds.ls(uuid[0], long=True) if uuid else []
        moved = found[0] if found else cont + "|" + node.split("|")[-1]
        return [moved] if as_list else moved

    def container_mesh_name(self, cont_uuid):
        """Name of a container's first fill (v0.20.2, Outliner): the container's
        name + "_mesh" (plasma_container_01_mesh), under the container. A
        rebuild keeps the mesh's current name."""
        base = self.container_name(cont_uuid)
        if base == "?":
            return None
        name, count = base + "_mesh", 2
        while cmds.objExists(name):
            name = "%s_mesh%d" % (base, count)
            count += 1
        return name

    def container_meshes(self, cont_uuid):
        """[(mesh, source)] of the fills made from the Path Container."""
        out = []
        for node in cmds.ls("*.%s" % SOURCE_ATTR, objectsOnly=True, recursive=True, long=True) or []:
            try:
                src = json.loads(cmds.getAttr("%s.%s" % (node, SOURCE_ATTR)) or "{}")
            except Exception:  # noqa: BLE001
                continue
            if src.get("container") == cont_uuid:
                out.append((node, src))
        return out

    @staticmethod
    def carry_look(old, new):
        """v0.23.1: a mesh made again (Update, Auto update) is a new node with
        the same name; it keeps the material given to the old one."""
        try:
            new = new[0] if isinstance(new, (list, tuple)) else new
            shapes = cmds.listRelatives(old, shapes=True, fullPath=True) or [old]
            groups = []
            for g in cmds.listConnections(shapes, type="shadingEngine") or []:
                if g != "initialShadingGroup" and g not in groups:
                    groups.append(g)
            if not groups or not new:
                return None
            cmds.sets(new, edit=True, forceElement=groups[0])
            return groups[0]
        except Exception:  # noqa: BLE001 - the new mesh keeps the default material
            return None

    @staticmethod
    def delete_nodes(nodes):
        nodes = [n for n in nodes if cmds.objExists(n)]
        if nodes:
            cmds.delete(nodes)

    def create_mesh3d(self, vertices, faces, prefix="plasma_assemblage", planes=None):
        """Maillage de quads à partir de sommets 3D (assemblage raccordé)."""
        existing = cmds.ls(prefix + "_*", type="transform") or []
        name = "%s_%02d" % (prefix, len(existing) + 1)
        data = {"name": name, "vertices": [list(v) for v in vertices], "faces": [list(f) for f in faces]}
        if planes:
            data["planes"] = planes
        made = cmds.plasmaQuadFill(json.dumps(data))
        style_mesh(made)
        return made

    @staticmethod
    def read_planes(node, nverts):
        """Données du dessin stockées sur un remplissage : [(indices, exact)].
        Ignorées si le nombre de sommets a changé (maillage modifié à la main)."""
        try:
            if not cmds.attributeQuery("plasmaPlanes", node=node, exists=True):
                return []
            data = json.loads(cmds.getAttr(node + ".plasmaPlanes") or "{}")
        except Exception:  # noqa: BLE001
            return []
        if data.get("vertices") != nverts:
            return []
        out = []
        for g in data.get("groups", []):
            idx = list(range(g["start"], g["end"])) if "start" in g else list(g["verts"])
            out.append((idx, bool(g.get("exact"))))
        return out

    @staticmethod
    def read_mesh(node):
        """Sommets (monde) et faces d'un remplissage. Réservé aux maillages
        légers de l'outil : jamais appelé sur le scan."""
        sel = om.MSelectionList()
        sel.add(node)
        path = sel.getDagPath(0)
        path.extendToShape()
        fn = om.MFnMesh(path)
        if fn.numPolygons > 20000:
            raise ValueError("%s has %d faces: this is not a PLASMA fill" % (node, fn.numPolygons))
        pts = [(p.x, p.y, p.z) for p in fn.getPoints(om.MSpace.kWorld)]
        counts, ids = fn.getVertices()
        faces, k = [], 0
        for c in counts:
            faces.append(tuple(ids[k:k + c]))
            k += c
        return pts, faces

    # ----------------------------------------------------------- création
    def _with_surface(self, data):
        """Données complétées : surface (scan, plan, axe, points 3D) et ligne
        affichée `draw3d` (qui épouse le scan si le dessin y est posé)."""
        data = {k: v for k, v in data.items() if k not in ("surface", "draw3d")}
        rise = hauteurs.rise_from_data(data)      # v0.40.6: on the scan too (offsets of force points)
        if rise is not None:
            # v0.40.3: points raised above the ground: the saved line is raised
            # like the one drawn (the Lifter adds the heights)
            old = (self.lifter.rise, self.lifter.rise_key)
            self.lifter.rise = rise
            try:
                return self._with_surface_flat(data)
            finally:
                self.lifter.rise, self.lifter.rise_key = old
        return self._with_surface_flat(data)

    def _with_surface_flat(self, data):
        if data.get("type") in ("classic", "bevel_path", "tube_path") and data.get("curve3d"):
            # Classic tool (v0.20): the line is already on the support, glued
            # point by point in 3D (camera rays): kept as it is, never draped.
            draw = [tuple(q) for q in data.pop("curve3d")]
            pts3 = [tuple(q) for q in data.pop("points3d", None) or []] or draw
            if self.lifter.active:
                surf = {"mesh": self.lifter.name, "offset": self.lifter.offset, "axis": self.lifter.frame.name,
                        "points3d": [list(q) for q in pts3]}
                if self.lifter.plane is not None:
                    surf["plane"] = self.lifter.plane.to_dict()
                data["surface"] = surf
            data["draw3d"] = [list(q) for q in draw]
            return data
        pts2 = [tuple(p) for p in data["points"]]
        if self.lifter.active:
            prim = self.primitive(data["type"], pts2, data)
            if prim is not None:
                # Circle / rectangle on the scan: flat, turned onto the scan's
                # plane under it (v0.19), not draped over each bump.
                pts3 = prim.map(pts2)
                # v0.38.1: pressed onto a curved scan along the line of sight (a
                # circle on the skull floated 2-4 cm in front of it)
                draw = self.lifter.press_line(pts3, closed=data["closed"])
                at = getattr(draw, "at", None)
                if at is not None and len(at) == len(pts3) and all(0 <= i < len(draw) for i in at):
                    pts3 = [draw[i] for i in at]     # v0.39.5: its vertices on its line
                surf = {"mesh": self.lifter.name, "offset": self.lifter.offset, "axis": self.lifter.frame.name,
                        "points3d": [list(q) for q in pts3], "primitive": prim.to_dict()}
            else:
                # v0.38.4 (Romain, 7 déc 5 h 01: « Il faut bien garder le tracé qu'on
                # voit en edit mode »): the line shown while drawing / editing is the
                # one saved (same cache), not laid again
                draw = self.lifter.drape_preview(pts2, closed=data["closed"])
                at = getattr(draw, "at", None)
                if at is not None and len(at) == len(pts2) and all(0 <= i < len(draw) for i in at):
                    # v0.39.4: the vertices are the points of the line laid
                    p3 = [draw[i] for i in at]
                else:
                    p3 = self.lifter.lift_all(pts2)
                surf = {"mesh": self.lifter.name, "offset": self.lifter.offset, "axis": self.lifter.frame.name,
                        "points3d": [list(q) for q in p3]}
                # v0.38.0: where each point was taken on the scan (front or back)
                an = [self.lifter.anchor(q) for q in pts2]
                if any(a is not None for a in an):
                    surf["anchors3d"] = [list(a[0]) + list(a[1]) if a is not None else None for a in an]
            if self.lifter.plane is not None:
                surf["plane"] = self.lifter.plane.to_dict()  # tracé sur le plan de dessin
            if self.lifter.air:
                surf["air"] = True        # v0.23.0: plane in the air (Top / Front / Side), no scan
                surf["offset"] = 0.0
            data["surface"] = surf
        else:
            draw = [(x, 0.0, z) for x, z in pts2]
            if self.lifter.rise is not None:
                draw = self.lifter.lift_all(pts2)      # v0.40.3: raised points
        data["draw3d"] = [list(q) for q in draw]
        return data

    def primitive(self, kind, pts2, data=None):
        """Primitive (flat circle / rectangle on the scan) or None: on the
        ground, on a flat plane, or for another kind, the drawing is draped."""
        lf = self.lifter
        if kind not in surf_core.PRIMITIVE_KINDS or not lf.active or lf.plane is not None or len(pts2) < 3:
            return None
        ext = surf_core.primitive_extent(kind, pts2, data)
        if ext is None:
            return None
        if data and data.get("fit_plane"):
            try:
                return surf_core.Primitive.from_fit(data["fit_plane"], lf.frame, ext[0], lf.offset)
            except (KeyError, TypeError, ValueError):
                pass
        key = (kind, lf.frame.name, lf.offset, tuple((round(p[0], 6), round(p[1], 6)) for p in pts2))
        cache = lf._prims   # emptied with the lifter's own caches (scan moved, offset...)
        hit = cache.get(key, False)
        if hit is False:
            if len(cache) > 64:
                cache.clear()
            try:
                hit = surf_core.primitive_on(lf, ext[0], ext[1], pts2)
            except Exception:  # noqa: BLE001 - draped as before
                hit = None
            cache[key] = hit
        return hit

    def _name(self, kind, guide):
        count = len(self._items()) + 1
        base = ("plasma_guide_%s_%02d" if guide else "plasma_%s_%02d") % (kind, count)
        while cmds.objExists(base):
            count += 1
            base = ("plasma_guide_%s_%02d" if guide else "plasma_%s_%02d") % (kind, count)
        return base

    def _make_node(self, data, name):
        """Transform + forme plasmaDessin sous le groupe PLASMA_lignes. Le
        transform est verrouillé : les données sont en coordonnées monde."""
        group = group_name()
        if not cmds.objExists(group):
            group = cmds.group(empty=True, name=group)
            set_icon(group, "plasma_groupe.png")
        xform = cmds.createNode("transform", name=name, parent=group, skipSelect=True)
        shape = cmds.createNode(NODE_TYPE, name=name + "Shape", parent=xform, skipSelect=True)
        cmds.setAttr("%s.%s" % (shape, DATA_ATTR), json.dumps(data), type="string")
        set_node_icons(xform, shape, icon_for(data))
        for attr in LOCKED:
            try:
                cmds.setAttr("%s.%s" % (xform, attr), lock=True)
            except Exception:  # noqa: BLE001
                pass
        return xform

    def undo_chunk(self, name):
        """v0.36.0: several creates as one Ctrl+Z (Assist's proposals kept on W)."""
        scene = self

        class _Chunk:
            def __enter__(self):
                cmds.undoInfo(openChunk=True, chunkName=name)
                return scene

            def __exit__(self, *_):
                cmds.undoInfo(closeChunk=True)
                return False
        return _Chunk()

    def create(self, data):
        """Crée le composant (nœud PLASMA) dans un seul bloc d'annulation."""
        kind = data["type"]
        guide = data.get("role") == "guide"
        data = _stamp_edit(self._with_surface(data))
        ensure_nodes_plugin()
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: validate %s%s"
                      % (LABELS.get(kind, kind), " guide" if guide else ""))
        try:
            xform = self._make_node(data, self._name(kind, guide))
            cmds.select(clear=True)
        finally:
            cmds.undoInfo(closeChunk=True)
        self.invalidate()
        return cmds.ls(xform, uuid=True)[0]

    def update(self, comp_id, data):
        """Réécrit un dessin édité (Ctrl+Z remet l'ancien). Une ancienne courbe
        Maya est remplacée par un nœud PLASMA."""
        found = self.find(comp_id)
        if found is None:
            return self.create(data)
        node, holder, _old = found
        data = _stamp_edit(self._with_surface(data), _old if isinstance(_old, dict) else None)
        cmds.undoInfo(openChunk=True, chunkName="PLASMA: modify %s" % LABELS.get(data["type"], data["type"]))
        try:
            if holder != node:
                cmds.setAttr("%s.%s" % (holder, DATA_ATTR), json.dumps(data), type="string")
                set_node_icons(node, holder, icon_for(data))
                result = comp_id
            else:
                ensure_nodes_plugin()
                short = node.split("|")[-1]
                cmds.delete(node)
                result = cmds.ls(self._make_node(data, short), uuid=True)[0]
            self.invalidate()
            if self.after_update is not None:
                self.after_update(result)   # remplissages liés refaits, même annulation
        finally:
            cmds.undoInfo(closeChunk=True)
        self.invalidate()
        return result

    def delete(self, comp_ids):
        nodes = [f[0] for f in (self.find(i) for i in comp_ids) if f is not None]
        if nodes:
            cmds.delete(nodes)
        self.invalidate()
        return len(nodes)
