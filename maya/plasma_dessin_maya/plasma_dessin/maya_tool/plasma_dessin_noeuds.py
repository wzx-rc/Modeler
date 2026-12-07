"""Plug-in Maya (API 2.0) : le nœud de dessin PLASMA `plasmaDessin`.

Chaque composant validé (segment, main levée, tracé, rectangle, cercle,
chemin) est un nœud à nous, et plus une courbe Maya figée :
- l'attribut `plasmaData` garde toutes les données du dessin (points dessinés,
  polygone de contrôle, segments, bevel, rôle bord / guide, scan, plan...) ;
- le nœud se dessine lui-même dans le Viewport 2.0 (MUIDrawManager) : ligne,
  points de segmentation, couleur bord / guide, surbrillance à la sélection ;
- il est sélectionnable dans la vue et dans l'Outliner, sauvé avec la scène,
  et reste éditable (bouton « Éditer la sélection » de la palette).

Ce fichier ne contient que l'enveloppe du nœud : le dessin est fait par
`plasma_dessin.maya_tool.dessin_vue`, rechargé avec le paquet. Une mise à jour
de PLASMA n'a donc pas besoin de décharger ce plug-in quand la scène contient
des dessins. Sans le paquet, un tracé simple reste affiché.
"""
import json

import maya.api.OpenMaya as om
import maya.api.OpenMayaRender as omr
import maya.api.OpenMayaUI as omui


def maya_useNewAPI():
    pass


NODE_NAME = "plasmaDessin"
NODE_ID = om.MTypeId(0x0007F3A2)  # plage réservée aux plug-ins locaux
DB_CLASS = "drawdb/geometry/plasmaDessin"
REGISTRANT = "plasmaDessinOverride"
DATA_ATTR = "plasmaData"


def _vue():
    try:
        from plasma_dessin.maya_tool import dessin_vue
        return dessin_vue
    except Exception:
        return None


def _text_of(obj):
    try:
        return om.MFnDependencyNode(obj).findPlug(DATA_ATTR, False).asString()
    except Exception:
        return ""


def _fallback_points(text):
    try:
        d = json.loads(text or "{}")
    except ValueError:
        return [], False
    pts = d.get("draw3d") or (d.get("surface") or {}).get("points3d")
    if not pts:
        pts = [[p[0], 0.0, p[1]] for p in d.get("points", [])]
    return [tuple(p) for p in pts], bool(d.get("closed"))


class DessinNode(omui.MPxLocatorNode):
    data_attr = None

    def __init__(self):
        omui.MPxLocatorNode.__init__(self)

    @staticmethod
    def creator():
        return DessinNode()

    @staticmethod
    def initialize():
        tattr = om.MFnTypedAttribute()
        DessinNode.data_attr = tattr.create(DATA_ATTR, "pld", om.MFnData.kString,
                                            om.MFnStringData().create(""))
        tattr.storable = True
        tattr.keyable = False
        tattr.hidden = False
        om.MPxNode.addAttribute(DessinNode.data_attr)

    def isBounded(self):
        return True

    def boundingBox(self):
        return _bounds(_text_of(self.thisMObject()))

    def excludeAsLocator(self):
        # Comme l'aperçu : les dessins restent visibles même si l'affichage
        # des localisateurs est coupé dans la vue.
        return False


def _bounds(text):
    vue = _vue()
    if vue is not None:
        try:
            lo, hi = vue.bounds(text)
            return om.MBoundingBox(om.MPoint(*lo), om.MPoint(*hi))
        except Exception:
            pass
    pts, _ = _fallback_points(text)
    box = om.MBoundingBox()
    for p in pts:
        box.expand(om.MPoint(*p))
    return box


class DessinData(om.MUserData):
    def __init__(self):
        try:
            om.MUserData.__init__(self, False)
        except TypeError:
            om.MUserData.__init__(self)
        self.text = None
        self.prepared = None
        self.status = "dormant"
        self.hidden = False
        self.uuid = None


def _status(objPath):
    try:
        st = omr.MGeometryUtilities.displayStatus(objPath)
    except Exception:
        return "dormant"
    if st == omr.MGeometryUtilities.kLead:
        return "lead"
    if st == omr.MGeometryUtilities.kActive:
        return "active"
    if st == omr.MGeometryUtilities.kTemplate:
        return "template"
    return "dormant"


class DessinOverride(omr.MPxDrawOverride):
    def __init__(self, obj):
        omr.MPxDrawOverride.__init__(self, obj, None, True)

    @staticmethod
    def creator(obj):
        return DessinOverride(obj)

    def supportedDrawAPIs(self):
        return omr.MRenderer.kAllDevices

    def isBounded(self, objPath, cameraPath):
        return True

    def boundingBox(self, objPath, cameraPath):
        return _bounds(_text_of(objPath.node()))

    def hasUIDrawables(self):
        return True

    def prepareForDraw(self, objPath, cameraPath, frameContext, oldData):
        data = oldData if isinstance(oldData, DessinData) else DessinData()
        text = _text_of(objPath.node())
        vue = _vue()
        if text != data.text or data.prepared is None:
            data.text = text
            try:
                data.prepared = vue.prepare(text) if vue is not None else None
            except Exception:
                data.prepared = None
            if data.prepared is None:
                data.prepared = _fallback_points(text)
        data.status = _status(objPath)
        data.hidden = False
        if vue is not None:
            try:
                if data.uuid is None:   # lu une fois par dessin, pas à chaque image
                    data.uuid = om.MFnDependencyNode(objPath.transform()).uuid().asString()
                data.hidden = vue.is_edited(data.uuid)
            except Exception:
                data.hidden = False
        return data

    def addUIDrawables(self, objPath, dm, frameContext, data):
        if not isinstance(data, DessinData) or data.hidden or data.prepared is None:
            return
        vue = _vue()
        dm.beginDrawable()
        try:
            if vue is not None and isinstance(data.prepared, dict):
                vue.draw(dm, data.prepared, data.status, frameContext)
            else:
                pts, closed = data.prepared
                if len(pts) >= 2:
                    arr = om.MPointArray([om.MPoint(*p) for p in pts])
                    if closed:
                        arr.append(om.MPoint(*pts[0]))
                    dm.setColor(om.MColor((0.95, 0.27, 0.32, 1.0)))
                    dm.setLineWidth(2.8)  # v0.29.0: 30 % thinner
                    dm.lineStrip(arr, False)
        finally:
            dm.endDrawable()


def _icons_on_path():
    """Icône des nœuds de dessin dans l'Outliner : Maya cherche out_plasmaDessin.png
    dans XBMLANGPATH. Le dossier d'icônes du paquet y est ajouté dès le chargement
    du plug-in (au démarrage de Maya), avant même l'ouverture de la palette."""
    try:
        import os
        icons = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icons")
        cur = os.environ.get("XBMLANGPATH", "")
        if os.path.isdir(icons) and icons not in cur.split(os.pathsep):
            os.environ["XBMLANGPATH"] = icons + (os.pathsep + cur if cur else "")
    except Exception:
        pass


def _ae_template():
    """Attribute Editor header with the PLASMA mark (see plasma_dessin.maya_tool.ae)."""
    try:
        from plasma_dessin.maya_tool import ae
        ae.register()
    except Exception:
        pass


_SCENE_CALLBACKS = []


def _decorate(*_args):
    """Outliner icons of the PLASMA group and drawings. Maya does not keep an icon
    set by setIcon in the scene file: put them back after each scene open / import."""
    try:
        from maya import cmds
        cmds.evalDeferred("import plasma_dessin.maya_tool.controller as _c; _c.get().scene.decorate()",
                          lowestPriority=True)
    except Exception:  # noqa: BLE001 - comfort only
        pass


def initializePlugin(obj):
    _icons_on_path()
    _ae_template()
    plugin = om.MFnPlugin(obj, "PLASMA", "0.41.12", "Any")
    plugin.registerNode(NODE_NAME, NODE_ID, DessinNode.creator, DessinNode.initialize,
                        om.MPxNode.kLocatorNode, DB_CLASS)
    omr.MDrawRegistry.registerDrawOverrideCreator(DB_CLASS, REGISTRANT, DessinOverride.creator)
    try:
        for msg in (om.MSceneMessage.kAfterOpen, om.MSceneMessage.kAfterImport):
            _SCENE_CALLBACKS.append(om.MSceneMessage.addCallback(msg, _decorate))
    except Exception:  # noqa: BLE001 - comfort only
        pass
    _decorate()   # a scene opened before the plug-in loaded (autoload)


def uninitializePlugin(obj):
    plugin = om.MFnPlugin(obj)
    for cb in _SCENE_CALLBACKS:
        try:
            om.MMessage.removeCallback(cb)
        except Exception:  # noqa: BLE001
            pass
    del _SCENE_CALLBACKS[:]
    omr.MDrawRegistry.deregisterDrawOverrideCreator(DB_CLASS, REGISTRANT)
    plugin.deregisterNode(NODE_ID)
