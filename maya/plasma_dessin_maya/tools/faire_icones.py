"""Fabrique les PNG des icônes de l'Outliner (nœuds de dessin, groupe de
rangement) depuis les tracés de plasma_dessin/maya_tool/icones.py.

    QT_QPA_PLATFORM=offscreen python tools/faire_icones.py

Sortie : plasma_dessin/icons/ . Maya prend out_plasmaDessin.png pour tout nœud
plasmaDessin ; les autres sont posés nœud par nœud (MFnDependencyNode.setIcon).
Trois tailles par icône (20 px, _150, _200) pour les écrans 4K."""
import os
import sys
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
# icones.py n'a besoin que de Qt : on le charge sans Maya.
pkg = types.ModuleType("plasma_dessin")
pkg.__path__ = [os.path.join(ROOT, "plasma_dessin")]
sub = types.ModuleType("plasma_dessin.maya_tool")
sub.__path__ = [os.path.join(ROOT, "plasma_dessin", "maya_tool")]
sys.modules.setdefault("plasma_dessin", pkg)
sys.modules.setdefault("plasma_dessin.maya_tool", sub)
from plasma_dessin.maya_tool import icones  # noqa: E402

OUT = os.path.join(ROOT, "plasma_dessin", "icons")
SIZES = ((20, ""), (30, "_150"), (40, "_200"))


def save(name, kind, color):
    for px, suffix in SIZES:
        pm = QtGui.QPixmap(px, px)
        pm.fill(QtCore.Qt.transparent)
        g = QtGui.QPainter(pm)
        icones.paint(g, kind, px, px, color)
        g.end()
        pm.save(os.path.join(OUT, "%s%s.png" % (name, suffix)))


save("out_plasmaDessin", "trace", icones.GREEN)
save("plasma_groupe", "group", icones.GREEN)
save("plasma_container", "container", icones.GREEN)
save("plasma_mesh", "mesh", icones.BLUE)
save("plasma_logo", "logo", icones.GREEN)
for px in (64, 128):   # Attribute Editor header
    pm = icones.pixmap("logo", px, px)
    pm.save(os.path.join(OUT, "plasma_logo_%d.png" % px))
# Shelf button (the installed button points to plasma_dessin.png): the PLASMA mark.
for px, suffix in ((32, ""), (48, "_150"), (64, "_200"), (256, "_256")):
    icones.pixmap("logo", px, px).save(os.path.join(OUT, "plasma_dessin%s.png" % suffix))
# WZX Retopo shelf button (v0.40.0): the same mark, apple green.
for px, suffix in ((32, ""), (48, "_150"), (64, "_200"), (256, "_256")):
    icones.pixmap("logo_retopo", px, px).save(os.path.join(OUT, "wzx_retopo%s.png" % suffix))
for kind in icones.KINDS:
    if kind == "fillet":
        continue
    save("plasma_n_%s" % kind, kind, icones.GREEN)
    save("plasma_g_%s" % kind, kind, icones.VIOLET)
print("icônes écrites dans", OUT, ":", len(os.listdir(OUT)), "fichiers")
