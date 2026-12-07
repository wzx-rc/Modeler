"""Essai de l'installateur SANS Maya : faux modules maya, dossiers temporaires.

Scénario : une ancienne version (0.10) installée à la main dans maya/2027/scripts,
chargée en mémoire, avec son bouton sur l'étagère « Custom ». On glisse
l'installateur : mise à jour propre attendue. Puis on le glisse une 2e fois.
Lancer : QT_QPA_PLATFORM=offscreen python tests/installateur_hors_maya.py .  (depuis plasma_dessin_maya)
"""
import os, shutil, sys, tempfile, types
from unittest import mock
os.environ["QT_QPA_PLATFORM"] = "offscreen"
root = os.path.abspath(sys.argv[1])
from PySide6 import QtWidgets
app = QtWidgets.QApplication([])

tmp = tempfile.mkdtemp()
app_dir = os.path.join(tmp, "maya") + os.sep
prefs_scripts = os.path.join(tmp, "maya", "2027", "prefs", "scripts") + os.sep
old_dir = os.path.join(tmp, "maya", "2027", "scripts")
os.makedirs(prefs_scripts); os.makedirs(old_dir)
# ancienne version installée à la main
shutil.copytree(os.path.join(root, "plasma_dessin"), os.path.join(old_dir, "plasma_dessin"))
init = os.path.join(old_dir, "plasma_dessin", "__init__.py")
txt = open(init, encoding="utf-8").read()
import re
open(init, "w", encoding="utf-8").write(re.sub(r'__version__ = "[^"]+"', '__version__ = "0.10.0"', txt))
# la zip décompressée ailleurs (Téléchargements)
dl = os.path.join(tmp, "Telechargements", "plasma_dessin_maya")
shutil.copytree(root, dl, ignore=shutil.ignore_patterns("__pycache__", "tests"))

# ---- faux Maya
shelves = {"General": [], "Custom": []}
buttons = {}
events = []
def tabLayout(name, **k):
    if k.get("exists"): return name == "ShelfLayout"
    if k.get("childArray"): return list(shelves)
    if k.get("selectTab"): return "General"
def shelfLayout(name, **k):
    if k.get("exists"): return name in shelves
    if "parent" in k:   # création d'une étagère
        shelves[name] = []; events.append(("nouvelle étagère", name)); return name
    return list(shelves[name])
_made = [0]
def shelfButton(name=None, **k):
    if k.get("q"):
        b = buttons[name]
        return b["docTag"] if k.get("docTag") else b["command"]
    _made[0] += 1
    n = "shelfButton%d" % _made[0]
    buttons[n] = dict(k); shelves[k["parent"]].append(n)
    return n
def deleteUI(name, **k):
    events.append(("deleteUI", name, tuple(k)))
    for s in shelves.values():
        if name in s: s.remove(name)
    buttons.pop(name, None)
loaded = {"plugin": True}
cmds = mock.MagicMock()
cmds.internalVar.side_effect = lambda **k: prefs_scripts if k.get("userScriptDir") else app_dir
cmds.about.return_value = "2027"
cmds.tabLayout.side_effect = tabLayout
cmds.shelfLayout.side_effect = shelfLayout
cmds.shelfButton.side_effect = shelfButton
cmds.objectTypeUI.return_value = "shelfButton"
cmds.deleteUI.side_effect = deleteUI
cmds.workspaceControl.return_value = False
cmds.pluginInfo.side_effect = lambda *a, **k: loaded["plugin"]
in_use = {"preview": False}
def unloadPlugin(*a, **k):
    assert not k.get("force"), "0.20.6 : plus de déchargement forcé"
    if in_use["preview"] and a and a[0] == "plasma_dessin_preview":
        raise RuntimeError("Plug-in still in use")
    loaded.update(plugin=False)
    events.append(("unload",))
cmds.unloadPlugin.side_effect = unloadPlugin
cmds.currentCtx.return_value = "selectSuperContext"
cmds.contextInfo.return_value = False
cmds.objExists.return_value = False
cmds.currentUnit.return_value = "cm"
cmds.ls.return_value = []
mel = mock.MagicMock()
mel.eval.side_effect = lambda s: "ShelfLayout" if "gShelfTopLevel" in s and "$plasmaTmp" in s else events.append(("mel", s))
class Dockable:
    def show(self, **k): events.append(("palette", self.__class__.__name__))
maya = types.ModuleType("maya"); maya.cmds = cmds; maya.mel = mel
api = types.ModuleType("maya.api"); api.OpenMaya = mock.MagicMock(); api.OpenMayaUI = mock.MagicMock()
sys.modules.update({"maya": maya, "maya.cmds": cmds, "maya.mel": mel, "maya.api": api,
    "maya.api.OpenMaya": api.OpenMaya, "maya.api.OpenMayaUI": api.OpenMayaUI,
    "maya.app": types.ModuleType("maya.app"), "maya.app.general": types.ModuleType("maya.app.general"),
    "maya.app.general.mayaMixin": types.SimpleNamespace(MayaQWidgetDockableMixin=Dockable)})

# état « déjà installé » : ancienne version importée, bouton sur Custom
sys.path[:0] = [old_dir, prefs_scripts.rstrip(os.sep)]
import plasma_dessin as old
assert old.__version__ == "0.10.0" and old.__file__.startswith(old_dir)
old.stop = lambda: events.append(("old stop",))
shelfButton(parent="Custom", command="import plasma_dessin\nplasma_dessin.show()", docTag="")
shelves["Custom"].insert(0, shelfButton(parent="Custom", command="print('autre outil')", docTag=""))
shelves["Custom"].pop()

def drop():
    ns = {"__file__": os.path.join(dl, "INSTALLER_glisser_dans_maya.py"), "__name__": "dropped"}
    exec(compile(open(ns["__file__"], encoding="utf-8").read(), ns["__file__"], "exec"), ns)
    ns["onMayaDroppedPythonFile"]("")

drop()
import plasma_dessin as new
target = os.path.join(prefs_scripts, "plasma_dessin")
assert ("old stop",) in events and ("unload",) in events, events
assert not os.path.exists(os.path.join(old_dir, "plasma_dessin")), "ancienne copie non retirée"
assert os.path.isfile(os.path.join(target, "icons", "plasma_dessin.png"))
assert os.path.abspath(new.__file__).startswith(target) and new.__version__ != "0.10.0", new.__file__
assert ("palette", "Palette") in events
mine = [b for b, v in buttons.items() if v.get("docTag") == "plasma_dessin"]
assert len(mine) == 1 and mine[0] in shelves["Custom"], (buttons, shelves)
green = [b for b, v in buttons.items() if v.get("docTag") == "wzx_retopo"]
assert len(green) == 1 and shelves["Custom"].index(green[0]) == shelves["Custom"].index(mine[0]) + 1, shelves
assert buttons[green[0]]["image"].endswith("icons/wzx_retopo.png")
assert len(shelves["Custom"]) == 3, shelves  # l'autre outil est resté
b = buttons[mine[0]]
assert b["image"].endswith("icons/plasma_dessin.png") and b["sourceType"] == "python"
# Règle du projet : les autres étagères ne sont jamais enregistrées par l'installateur.
assert not any(e[0] == "mel" and "saveAllShelves" in e[1] for e in events), events
assert "PLASMA" not in shelves, "bouton déjà en place : pas de nouvelle étagère"

# 2e glisser : mise à jour propre, toujours un seul bouton, même étagère
open(os.path.join(target, "fichier_perime.py"), "w").write("x = 1\n")
events.clear(); loaded["plugin"] = True
drop()
mine = [b for b, v in buttons.items() if v.get("docTag") == "plasma_dessin"]
assert len(mine) == 1 and mine[0] in shelves["Custom"] and not shelves["General"], shelves
assert len([b for b, v in buttons.items() if v.get("docTag") == "wzx_retopo"]) == 1, buttons
assert not os.path.exists(os.path.join(target, "fichier_perime.py")), "mise à jour pas propre"
assert ("unload",) in events
journal = open(os.path.join(app_dir, "plasma_dessin_journal.txt"), encoding="utf-8").read()
assert "installateur" in journal and "WZX Retopo buttons replaced" in journal, journal

# 2b : des Fill de la séance sont dans l'historique d'annulation : le plug-in
# de l'aperçu reste chargé (pas de « forced to unload »), l'installation passe.
events.clear(); loaded["plugin"] = True; in_use["preview"] = True
drop()
in_use["preview"] = False
journal = open(os.path.join(app_dir, "plasma_dessin_journal.txt"), encoding="utf-8").read()
assert "preview plug-in kept loaded" in journal, journal
assert ("palette", "Palette") in events, events

# 3e cas : première installation (aucun bouton PLASMA nulle part). Aucune étagère
# existante n'est modifiée : PLASMA crée sa propre étagère et y pose son bouton.
for b in [b for b, v in buttons.items() if v.get("docTag") in ("plasma_dessin", "wzx_retopo")]:
    deleteUI(b)
before = {k: list(v) for k, v in shelves.items()}
events.clear(); loaded["plugin"] = True
drop()
mine = [b for b, v in buttons.items() if v.get("docTag") == "plasma_dessin"]
green = [b for b, v in buttons.items() if v.get("docTag") == "wzx_retopo"]
assert ("nouvelle étagère", "PLASMA") in events and shelves["PLASMA"] == mine + green and len(mine) == 1, shelves
assert all(shelves[k] == before[k] for k in before), "une étagère existante a été modifiée"
assert not any(e[0] == "mel" and "saveAllShelves" in e[1] for e in events)
# 4e : mise à jour, le bouton reste sur l'étagère PLASMA, toujours un seul
events.clear(); loaded["plugin"] = True
drop()
mine = [b for b, v in buttons.items() if v.get("docTag") == "plasma_dessin"]
green = [b for b, v in buttons.items() if v.get("docTag") == "wzx_retopo"]
assert shelves["PLASMA"] == mine + green and len(mine) == 1 and all(shelves[k] == before[k] for k in before), shelves
shutil.rmtree(tmp)
print("INSTALLATEUR OK")
