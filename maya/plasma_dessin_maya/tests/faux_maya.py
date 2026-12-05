"""Faux modules Maya (cmds, API 2.0) + vrai PySide6 hors écran, partagés par
le test de fumée et les rendus de la palette. Les signatures suivent la doc
de l'API Python 2.0 de Maya. `from faux_maya import *` avant d'importer le paquet."""
import os, sys, types
from unittest import mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
__all__ = ["QtCore", "QtGui", "QtWidgets", "app", "H", "View", "M3dView", "MPoint", "MVector", "om", "omui",
           "cmds", "created", "ls", "plugin_state", "ctx_state", "view_widget", "child", "mock", "ROOT"]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import getCppPointer
app = QtWidgets.QApplication([])

H = 400
class MPoint:
    def __init__(s, x=0, y=0, z=0, w=1): s.x, s.y, s.z, s.w = x, y, z, w
    def __sub__(s, o): return MVector(s.x-o.x, s.y-o.y, s.z-o.z)
class MVector:
    def __init__(s, x=0, y=0, z=0):
        if not isinstance(x, (int, float)): x, y, z = x.x, x.y, x.z
        s.x, s.y, s.z = x, y, z
view_widget = QtWidgets.QWidget(); view_widget.resize(600, H); view_widget.show()
child = QtWidgets.QWidget(view_widget); child.setGeometry(0, 0, 600, H)
class View:
    def widget(s): return getCppPointer(view_widget)[0]
    def portWidth(s): return view_widget.width()
    def portHeight(s): return H
    # Signatures de la doc Python API 2.0 (M3dView) :
    # viewToWorld(x, y, worldPt, worldVector) -> self, les deux sorties sont remplies sur place ;
    # worldToView(worldPt) -> [int, int, bool], le bool vaut True si le point n'est PAS coupé.
    def viewToWorld(s, px, py, pt, vec):
        pt.x, pt.y, pt.z = px/20, 100, (H-py)/20
        vec.x, vec.y, vec.z = 0, -1, 0
        return s
    def worldToView(s, p): return [int(round(p.x*20)), int(round(H - p.z*20)), True]
    def getCamera(s): return "cam"
    refreshed = 0
    forced = 0
    def scheduleRefresh(s): View.refreshed += 1
    def refresh(s, all_views=False, force=False):   # M3dView.refresh(all, force)
        View.forced += 1 if force else 0
        View.refreshed += 1
class M3dView:
    @staticmethod
    def numberOf3dViews(): return 1
    @staticmethod
    def active3dView(): return View()
    @staticmethod
    def get3dView(i): return View()
class MFnCamera:
    def __init__(s, p): pass
    def isOrtho(s): return True
    farClippingPlane = 1e4

om = types.SimpleNamespace(MPoint=MPoint, MVector=MVector, MFnCamera=MFnCamera,
                           MSelectionList=lambda *a: mock.MagicMock(), MFnDependencyNode=lambda *a: mock.MagicMock(),
                           MFnNurbsCurve=lambda *a: mock.MagicMock(), MSpace=mock.MagicMock())
omui = types.SimpleNamespace(M3dView=M3dView)
created = []
def ls(*a, **k):
    if a and isinstance(a[0], str) and a[0].startswith("*."): return list(created)
    if k.get("uuid"): return ["UUID-" + str(a[0])]
    return []
cmds = mock.MagicMock()
cmds.ls.side_effect = ls
cmds.currentUnit.return_value = "cm"
plugin_state = {"loaded": False}
def plugin_info(name, **k):
    if k.get("path"): return plugin_state.get("path", "")
    return plugin_state["loaded"]
def load_plugin(path, **k): plugin_state.update(loaded=True, path=path)
cmds.pluginInfo.side_effect = plugin_info
cmds.loadPlugin.side_effect = load_plugin
cmds.internalVar.return_value = os.path.join(os.environ.get("TMPDIR", "/tmp"), "")
# Faux draggerContext : Maya y range le point du clic / du glisser (pixels du viewport,
# origine en bas à gauche) et le bouton ; les rappels sont mémorisés.
ctx_state = {"anchorPoint": [0, 0, 0], "dragPoint": [0, 0, 0], "button": 1, "cb": {}}
def dragger(*a, **k):
    if k.get("exists"): return bool(ctx_state["cb"])
    if k.get("q"):
        for f in ("anchorPoint", "dragPoint", "button"):
            if k.get(f): return ctx_state[f]
        return None
    for f in ("pressCommand", "dragCommand", "releaseCommand"):
        if f in k: ctx_state["cb"][f] = k[f]
    return a[0] if a else "ctx"
cmds.draggerContext.side_effect = dragger
cmds.undoInfo.return_value = True
cmds.objExists.return_value = False
def create_node(typ, name=None, parent=None, **k):
    """createNode : un transform de dessin PLASMA est noté dans `created`."""
    if typ == "transform" and name:
        created.append(name)
        return name
    if typ == "plasmaDessinPreview":
        return "plasmaDessinPreviewShape"
    return name or typ
cmds.createNode.side_effect = create_node
cmds.listRelatives.return_value = ["x"]
cmds.rename.return_value = "plasmaDessinPreview"
cmds.currentCtx.return_value = "plasmaDessinCtx"
cmds.scriptJob.return_value = 1
def curve(**k): return k["name"]
cmds.curve.side_effect = curve
def parent(c, g): created.append(c); return [c]
cmds.parent.side_effect = parent
cmds.workspaceControl.return_value = False
class Dockable:
    def show(self, **k): QtWidgets.QWidget.show(self)
maya = types.ModuleType("maya"); maya.cmds = cmds
api = types.ModuleType("maya.api"); api.OpenMaya = om; api.OpenMayaUI = omui
sys.modules.update({"maya": maya, "maya.cmds": cmds, "maya.api": api,
    "maya.api.OpenMaya": om, "maya.api.OpenMayaUI": omui,
    "maya.app": types.ModuleType("maya.app"), "maya.app.general": types.ModuleType("maya.app.general"),
    "maya.app.general.mayaMixin": types.SimpleNamespace(MayaQWidgetDockableMixin=Dockable)})

