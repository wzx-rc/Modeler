"""Adaptateur de scène Maya : lecture des points d'accroche et création
annulable des composants validés.

Depuis la v0.14, chaque composant est un nœud PLASMA `plasmaDessin` (plug-in
`plasma_dessin_noeuds`) qui garde toutes ses données de dessin et reste
éditable. Les anciennes courbes NURBS avec `plasmaData` sont toujours lues.
« Convertir en courbes Maya » crée des courbes simples pour l'export."""
import json
import os

import maya.api.OpenMaya as om
from maya import cmds

from ..core.session import LABELS, SnapPoint
from ..core.surface import Lifter

GROUP = "PLASMA_lignes"
BAKE_GROUP = "PLASMA_courbes"
DATA_ATTR = "plasmaData"
NODE_TYPE = "plasmaDessin"
NODES_PLUGIN = "plasma_dessin_noeuds"
NODES_PLUGIN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), NODES_PLUGIN + ".py")
COLOR = (0.39, 0.89, 0.69)  # vert des maquettes : lignes de bord
GUIDE_COLOR = (0.67, 0.55, 1.0)  # violet : lignes guides internes
LABELS = dict(LABELS, path="Chemin")


def ensure_nodes_plugin():
    """Charge le plug-in du nœud de dessin, et le marque en chargement
    automatique pour que les scènes avec des dessins PLASMA s'ouvrent bien."""
    if not cmds.pluginInfo(NODES_PLUGIN, q=True, loaded=True):
        cmds.loadPlugin(NODES_PLUGIN_PATH, quiet=True)
    try:
        cmds.pluginInfo(NODES_PLUGIN_PATH, edit=True, autoload=True)
    except Exception:  # noqa: BLE001 - confort seulement
        pass


class MayaScene:
    def __init__(self):
        self._cache = None
        # Mesh source (scan) : relève les points dessinés en (x, z) sur le mesh.
        self.lifter = Lifter(offset=0.1)

    def invalidate(self):
        self._cache = None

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
                for i, q in enumerate(self._drawn(node, data)[0]):
                    pts.append(SnapPoint(uuid, i, q))
            except Exception:  # courbe modifiée à la main, supprimée, etc.
                continue
        return pts

    def components(self):
        """Composants validés : type, fermeture et points 2D du repère courant."""
        out = []
        for node, holder in self._items():
            try:
                data = self._data(holder)
                pts, data2 = self._drawn(node, data)
                out.append({"id": cmds.ls(node, uuid=True)[0], "name": node,
                            "type": data.get("type"), "closed": bool(data.get("closed")),
                            "points": pts, "data": data2,
                            "axis": (data.get("surface") or {}).get("axis", "+Y"),
                            "node": holder != node})
            except Exception:
                continue
        return out

    def find(self, comp_id):
        """(transform, porteur, données) du composant d'identifiant comp_id, ou None."""
        for node, holder in self._items():
            try:
                if cmds.ls(node, uuid=True)[0] == comp_id:
                    return node, holder, self._data(holder)
            except Exception:  # noqa: BLE001
                continue
        return None

    # ----------------------------------------------------------- sélection
    def selection(self):
        """Ce que l'artiste a sélectionné, classé pour la palette :
        dessins PLASMA, maillages (remplissages, assemblages), courbes Maya.
        Le scan (mesh source) n'est jamais compté, ni lu."""
        sel = cmds.ls(selection=True, long=True) or []
        items = {t: h for t, h in self._items()}
        shapes = {h: t for t, h in items.items() if h != t}
        info = {"drawings": [], "open": 0, "closed": 0, "guides": 0, "meshes": [], "curves": [], "scans": [],
                "other": 0}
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
            kids = cmds.listRelatives(node, shapes=True, fullPath=True, noIntermediate=True) or []
            types = {cmds.objectType(k) for k in kids}
            if "mesh" in types:
                # Remplissage / assemblage PLASMA, ou un autre maillage (un scan à prendre comme support).
                ours = node.split("|")[-1].startswith(("plasma_quads", "plasma_assemblage"))
                try:
                    ours = ours or bool(cmds.attributeQuery("plasmaPlanes", node=node, exists=True))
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

    def create_mesh(self, vertices, faces, planes=None):
        """Maillage de quads via la commande annulable du plug-in.

        Avec un mesh source, les sommets sont relevés sur le scan et décalés.
        """
        existing = cmds.ls("plasma_quads_*", type="transform") or []
        name = "plasma_quads_%02d" % (len(existing) + 1)
        verts = self.lifter.lift_all(vertices) if self.lifter.active else \
            [(v[0], 0.0, v[1]) for v in vertices]
        data = {"name": name, "vertices": [list(v) for v in verts], "faces": [list(f) for f in faces]}
        if planes:
            data["planes"] = planes
        return cmds.plasmaQuadFill(json.dumps(data))

    def create_mesh3d(self, vertices, faces, prefix="plasma_assemblage", planes=None):
        """Maillage de quads à partir de sommets 3D (assemblage raccordé)."""
        existing = cmds.ls(prefix + "_*", type="transform") or []
        name = "%s_%02d" % (prefix, len(existing) + 1)
        data = {"name": name, "vertices": [list(v) for v in vertices], "faces": [list(f) for f in faces]}
        if planes:
            data["planes"] = planes
        return cmds.plasmaQuadFill(json.dumps(data))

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
            raise ValueError("%s a %d faces : ce n'est pas un remplissage PLASMA" % (node, fn.numPolygons))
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
        pts2 = [tuple(p) for p in data["points"]]
        if self.lifter.active:
            draw = self.lifter.drape(pts2, closed=data["closed"])
            surf = {"mesh": self.lifter.name, "offset": self.lifter.offset, "axis": self.lifter.frame.name,
                    "points3d": [list(q) for q in self.lifter.lift_all(pts2)]}
            if self.lifter.plane is not None:
                surf["plane"] = self.lifter.plane.to_dict()  # tracé sur le plan de dessin
            data["surface"] = surf
        else:
            draw = [(x, 0.0, z) for x, z in pts2]
        data["draw3d"] = [list(q) for q in draw]
        return data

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
        if not cmds.objExists(GROUP):
            cmds.group(empty=True, name=GROUP)
        xform = cmds.createNode("transform", name=name, parent=GROUP, skipSelect=True)
        shape = cmds.createNode(NODE_TYPE, name=name + "Shape", parent=xform, skipSelect=True)
        cmds.setAttr("%s.%s" % (shape, DATA_ATTR), json.dumps(data), type="string")
        for attr in ("translate", "rotate", "scale", "shear"):
            try:
                cmds.setAttr("%s.%s" % (xform, attr), lock=True)
            except Exception:  # noqa: BLE001
                pass
        return xform

    def create(self, data):
        """Crée le composant (nœud PLASMA) dans un seul bloc d'annulation."""
        kind = data["type"]
        guide = data.get("role") == "guide"
        data = self._with_surface(data)
        ensure_nodes_plugin()
        cmds.undoInfo(openChunk=True, chunkName="PLASMA : valider %s%s"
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
        data = self._with_surface(data)
        cmds.undoInfo(openChunk=True, chunkName="PLASMA : modifier %s" % LABELS.get(data["type"], data["type"]))
        try:
            if holder != node:
                cmds.setAttr("%s.%s" % (holder, DATA_ATTR), json.dumps(data), type="string")
                result = comp_id
            else:
                ensure_nodes_plugin()
                short = node.split("|")[-1]
                cmds.delete(node)
                result = cmds.ls(self._make_node(data, short), uuid=True)[0]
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

    def bake(self, comp_ids=None):
        """Courbes NURBS de degré 1 (groupe PLASMA_courbes) depuis les dessins :
        pour l'export ou d'autres outils. Les dessins PLASMA restent."""
        items = self._items()
        if comp_ids is not None:
            wanted = set(comp_ids)
            items = [(t, h) for t, h in items if cmds.ls(t, uuid=True)[0] in wanted]
        made = []
        cmds.undoInfo(openChunk=True, chunkName="PLASMA : convertir en courbes Maya")
        try:
            for node, holder in items:
                data = self._data(holder)
                pts = [tuple(q) for q in (data.get("draw3d") or
                       (data.get("surface") or {}).get("points3d") or
                       [[p[0], 0.0, p[1]] for p in data.get("points", [])])]
                if len(pts) < 2:
                    continue
                if not cmds.objExists(BAKE_GROUP):
                    cmds.group(empty=True, name=BAKE_GROUP)
                name = node.split("|")[-1] + "_courbe"
                if data.get("closed"):
                    curve = cmds.curve(degree=1, periodic=True, point=pts + [pts[0]],
                                       knot=list(range(len(pts) + 1)), name=name)
                else:
                    curve = cmds.curve(degree=1, point=pts, knot=list(range(len(pts))), name=name)
                curve = cmds.parent(curve, BAKE_GROUP)[0]
                guide = data.get("role") == "guide"
                for shape in cmds.listRelatives(curve, shapes=True, fullPath=True) or []:
                    cmds.setAttr(shape + ".overrideEnabled", 1)
                    cmds.setAttr(shape + ".overrideRGBColors", 1)
                    cmds.setAttr(shape + ".overrideColorRGB", *(GUIDE_COLOR if guide else COLOR))
                made.append(curve)
        finally:
            cmds.undoInfo(closeChunk=True)
        return made
