"""PLASMA · Lignes de force : installateur.

Glisser ce fichier dans une vue 3D de Maya (depuis l'Explorateur Windows).

Ce qu'il fait :
  * première installation : copie le dossier plasma_dessin dans le dossier de
    scripts Maya de l'utilisateur, crée une étagère « PLASMA » avec son bouton
    (aucune étagère existante n'est modifiée) et ouvre la palette ;
  * déjà installé : mise à jour propre. L'outil est arrêté, la palette fermée,
    le plug-in d'aperçu déchargé, l'ancien code retiré de la mémoire de Maya et
    du disque, puis la nouvelle version est copiée. L'ancien bouton d'étagère
    est remplacé au même endroit. Pas besoin de redémarrer Maya.

La scène ouverte n'est pas modifiée (seul le nœud d'aperçu temporaire de
l'outil, jamais sauvegardé, est retiré s'il existe).
"""
import os
import shutil
import stat
import sys
import time

PACKAGE = "plasma_dessin"
PLUGIN = "plasma_dessin_preview"
NODES_PLUGIN = "plasma_dessin_noeuds"   # nœud de dessin plasmaDessin (sauvé avec les scènes)
NODE_TYPE = "plasmaDessin"
CTX = "plasmaDessinCtx"
PREVIEW_NODE = "plasmaDessinPreview"
WORKSPACE = "plasmaDessinPaletteWorkspaceControl"
DOC_TAG = "plasma_dessin"
SHELF_COMMAND = "import plasma_dessin\nplasma_dessin.show()"
# WZX Retopo (v0.40.0): the simple palette, a green button right of the PLASMA one.
RETOPO_WORKSPACE = "wzxRetopoPaletteWorkspaceControl"
RETOPO_TAG = "wzx_retopo"
RETOPO_COMMAND = "import plasma_dessin\nplasma_dessin.retopo()"
OWN_SHELF = "PLASMA"   # étagère de PLASMA (jamais un bouton ajouté à une étagère existante)


def _here():
    try:
        return os.path.dirname(os.path.abspath(__file__))
    except NameError:  # certains glisser-déposer n'ont pas __file__
        import inspect
        return os.path.dirname(os.path.abspath(inspect.getsourcefile(_here)))


def _log(lines, text):
    lines.append(text)
    print("[PLASMA installateur] " + text)


def _is_ours(folder):
    init = os.path.join(folder, "__init__.py")
    if not os.path.isfile(init):
        return False
    try:
        with open(init, encoding="utf-8", errors="replace") as f:
            head = f.read(2000)
    except OSError:
        return False
    return "PLASMA" in head and os.path.isdir(os.path.join(folder, "maya_tool"))


def _version_of(folder):
    try:
        with open(os.path.join(folder, "__init__.py"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("__version__"):
                    return line.split("=")[1].strip().strip("\"'")
    except OSError:
        pass
    return "?"


def _rmtree(path):
    def unlock(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)  # fichiers en lecture seule sous Windows
        func(p)
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=unlock)
        else:
            shutil.rmtree(path, onerror=unlock)
    except OSError:
        # Fichier bloqué : on écarte le dossier plutôt que d'échouer.
        trash = "%s_ancien_%d" % (path, int(time.time()))
        os.rename(path, trash)
        shutil.rmtree(trash, ignore_errors=True)


# ---------------------------------------------------------------- arrêt propre
def _stop_running(cmds, lines):
    mod = sys.modules.get(PACKAGE)
    if mod is not None:
        try:
            mod.stop()
            _log(lines, "tool stopped")
        except Exception as exc:  # noqa: BLE001 - on continue le nettoyage
            _log(lines, "stopping the tool: %s" % exc)
    for ws in (WORKSPACE, RETOPO_WORKSPACE):
        try:
            if cmds.workspaceControl(ws, exists=True):
                cmds.workspaceControl(ws, e=True, close=True)
                cmds.deleteUI(ws, control=True)
                _log(lines, "palette closed (%s)" % ws)
        except Exception as exc:  # noqa: BLE001
            _log(lines, "closing the palette: %s" % exc)
    try:
        if cmds.currentCtx() == CTX:
            cmds.setToolTo("selectSuperContext")
        if cmds.contextInfo(CTX, exists=True):
            cmds.deleteUI(CTX, toolContext=True)
    except Exception as exc:  # noqa: BLE001
        _log(lines, "tool context: %s" % exc)
    try:
        if cmds.objExists(PREVIEW_NODE):
            state = cmds.undoInfo(q=True, state=True)
            cmds.undoInfo(stateWithoutFlush=False)
            try:
                cmds.delete(PREVIEW_NODE)
            finally:
                cmds.undoInfo(stateWithoutFlush=state)
    except Exception as exc:  # noqa: BLE001
        _log(lines, "preview node: %s" % exc)
    kept = False
    try:
        if cmds.pluginInfo(PLUGIN, q=True, loaded=True):
            # Sans force (0.20.6) : les Fill de la séance restent dans l'historique
            # d'annulation (commandes du plug-in). Le forcer affichait « forced to
            # unload even though it still has services in use » et un Ctrl+Z sur
            # ces Fill aurait appelé un plug-in déchargé. On le garde alors chargé.
            try:
                cmds.unloadPlugin(PLUGIN)
                _log(lines, "preview plug-in unloaded")
            except RuntimeError:
                kept = True
                _log(lines, "preview plug-in kept loaded: Fills of this session are still in the undo "
                     "history. Its new viewport drawing comes at the next Maya start")
    except Exception as exc:  # noqa: BLE001
        _log(lines, "unloading the plug-in: %s" % exc)
    # Plug-in des dessins : jamais déchargé de force si la scène contient des
    # dessins PLASMA (ils deviendraient inconnus). Son enveloppe ne change pas ;
    # l'aspect des dessins vient du paquet, qui est bien mis à jour.
    try:
        if cmds.pluginInfo(NODES_PLUGIN, q=True, loaded=True):
            drawings = cmds.ls(type=NODE_TYPE) or []
            if drawings:
                _log(lines, "drawings plug-in kept loaded (%d drawings in the scene)" % len(drawings))
            else:
                cmds.unloadPlugin(NODES_PLUGIN)
                _log(lines, "drawings plug-in unloaded")
    except Exception as exc:  # noqa: BLE001
        _log(lines, "drawings plug-in: %s" % exc)
    gone = [n for n in list(sys.modules) if n == PACKAGE or n.startswith(PACKAGE + ".")
            or (n == PLUGIN and not kept) or n == NODES_PLUGIN]
    for n in gone:
        del sys.modules[n]
    if gone:
        _log(lines, "old code removed from memory (%d modules)" % len(gone))


# ---------------------------------------------------------------- fichiers
def _candidate_dirs(cmds):
    app = cmds.internalVar(userAppDir=True)
    ver = cmds.about(version=True).split()[0]
    dirs = [cmds.internalVar(userScriptDir=True),
            os.path.join(app, ver, "scripts"),
            os.path.join(app, "scripts")]
    return [os.path.normpath(d) for d in dirs]


def _install_files(cmds, src, lines):
    target_root = _candidate_dirs(cmds)[0]
    target = os.path.join(target_root, PACKAGE)
    src_norm = os.path.normcase(os.path.normpath(src))
    # Copies installées dans les dossiers Maya de l'utilisateur : retirées.
    for d in _candidate_dirs(cmds):
        old = os.path.join(d, PACKAGE)
        if os.path.normcase(old) == src_norm or not _is_ours(old):
            continue
        _log(lines, "old version %s removed: %s" % (_version_of(old), old))
        _rmtree(old)
    # Autres copies visibles par Python (dossier ajouté à la main) : on ne
    # touche pas aux fichiers, mais elles ne masquent plus la nouvelle version.
    maya_dirs = set(os.path.normcase(d) for d in _candidate_dirs(cmds))
    for p in list(sys.path):
        if not p:
            continue
        pn = os.path.normcase(os.path.normpath(p))
        if pn in maya_dirs or os.path.normcase(os.path.join(pn, PACKAGE)) == src_norm:
            continue
        if _is_ours(os.path.join(p, PACKAGE)):
            sys.path.remove(p)
            _log(lines, "WARNING: other copy ignored for this session: %s. "
                        "Delete it (or remove that path from userSetup.py) to avoid a conflict "
                        "at the next start." % os.path.join(p, PACKAGE))
    if os.path.normcase(os.path.normpath(target)) == src_norm:
        _log(lines, "the zip was unpacked in the scripts folder: nothing to copy")
    else:
        if os.path.isdir(target):
            if _is_ours(target):
                _rmtree(target)  # copie partielle
            else:  # dossier homonyme qui n'est pas PLASMA : mis de côté, pas supprimé
                backup = "%s_sauvegarde_%d" % (target, int(time.time()))
                os.rename(target, backup)
                _log(lines, "folder with the same name set aside: %s" % backup)
        if not os.path.isdir(target_root):
            os.makedirs(target_root)
        shutil.copytree(src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if target_root not in sys.path:
        sys.path.insert(0, target_root)
    _log(lines, "version %s copied to %s" % (_version_of(target), target))
    return target


# ---------------------------------------------------------------- étagère
def _shelf_button(cmds, mel, target, lines):
    try:
        top = mel.eval("$plasmaTmp = $gShelfTopLevel")
    except Exception:  # noqa: BLE001
        top = None
    if not top or not cmds.tabLayout(top, exists=True):
        _log(lines, "shelf not found: no button (the palette opens anyway)")
        return None
    shelves = cmds.tabLayout(top, q=True, childArray=True) or []
    home = None
    removed = 0
    for shelf in shelves:
        for b in cmds.shelfLayout(shelf, q=True, childArray=True) or []:
            try:
                if cmds.objectTypeUI(b) != "shelfButton":
                    continue
                tag = cmds.shelfButton(b, q=True, docTag=True) or ""
                cmd = cmds.shelfButton(b, q=True, command=True) or ""
            except Exception:  # noqa: BLE001
                continue
            if tag in (DOC_TAG, RETOPO_TAG) or (PACKAGE in cmd and ("show()" in cmd or "retopo()" in cmd)):
                home = home or shelf
                cmds.deleteUI(b)
                removed += 1
    # Jamais de bouton ajouté à une étagère existante : Maya ne charge le contenu
    # d'un onglet d'étagère que quand on l'ouvre, et un bouton ajouté à un onglet
    # pas encore chargé le ferait enregistrer « vide + 1 bouton » à la fermeture.
    # Un bouton PLASMA déjà en place est remplacé au même endroit (son onglet est
    # chargé, puisqu'on vient d'y lire le bouton) ; sinon PLASMA a son étagère.
    shelf = home
    if shelf is None:
        shelf = OWN_SHELF
        for name in shelves:
            if name.split("|")[-1] == OWN_SHELF:
                shelf = name
                break
        else:
            shelf = cmds.shelfLayout(OWN_SHELF, parent=top)
            _log(lines, "shelf \"%s\" created" % OWN_SHELF)
    icons = os.path.join(target, "icons")
    icon = os.path.join(icons, "plasma_dessin.png").replace("\\", "/")
    cmds.shelfButton(
        parent=shelf, label="PLASMA", docTag=DOC_TAG, image=icon, image1=icon,
        annotation="PLASMA · Force Lines: open the palette",
        command=SHELF_COMMAND, sourceType="python",
        menuItem=[("Open the palette", SHELF_COMMAND),
                  ("Diagnostic", "import plasma_dessin\nplasma_dessin.diagnostic()"),
                  ("Stop the tool", "import plasma_dessin\nplasma_dessin.stop()")],
        menuItemPython=[0, 1, 2])
    # WZX Retopo right after it: the same mark, apple green.
    green = os.path.join(icons, "wzx_retopo.png").replace("\\", "/")
    cmds.shelfButton(
        parent=shelf, label="WZX Retopo", docTag=RETOPO_TAG, image=green, image1=green,
        annotation="WZX Retopo: the simple palette (Pen, Circle, Rectangle; Fill, Update)",
        command=RETOPO_COMMAND, sourceType="python",
        menuItem=[("Open WZX Retopo", RETOPO_COMMAND),
                  ("Stop the tool", "import plasma_dessin\nplasma_dessin.stop()")],
        menuItemPython=[0, 1])
    # Les autres étagères ne sont ni touchées ni enregistrées ici (pas de
    # saveAllShelves) : Maya enregistre les étagères à sa fermeture.
    _log(lines, "PLASMA + WZX Retopo buttons %s on the shelf \"%s\"" % ("replaced" if removed else "added",
                                                           shelf.split("|")[-1]))
    return shelf.split("|")[-1]


# ---------------------------------------------------------------- entrée
def install():
    from maya import cmds, mel

    lines = []
    src = os.path.join(_here(), PACKAGE)
    if not _is_ours(src):
        msg = ("Folder %s not found next to the installer. Unpack the whole zip, "
               "then drag INSTALLER_glisser_dans_maya.py from the unpacked folder." % PACKAGE)
        cmds.confirmDialog(title="PLASMA", message=msg, button=["OK"])
        raise RuntimeError(msg)
    new_version = _version_of(src)
    _log(lines, "installation de PLASMA %s depuis %s" % (new_version, src))
    _stop_running(cmds, lines)
    target = _install_files(cmds, src, lines)
    shelf = _shelf_button(cmds, mel, target, lines)

    import plasma_dessin  # la copie qui vient d'être installée
    if os.path.normcase(os.path.dirname(os.path.abspath(plasma_dessin.__file__))) != os.path.normcase(target):
        _log(lines, "WARNING: Python loads %s instead of %s" % (plasma_dessin.__file__, target))
    # Plug-in des dessins : chargé et marqué en chargement automatique, pour que
    # les scènes qui contiennent des dessins PLASMA s'ouvrent toujours bien.
    nodes_path = os.path.join(target, "maya_tool", NODES_PLUGIN + ".py")
    try:
        if not cmds.pluginInfo(NODES_PLUGIN, q=True, loaded=True):
            cmds.loadPlugin(nodes_path, quiet=True)
        cmds.pluginInfo(nodes_path, edit=True, autoload=True)
        _log(lines, "drawings plug-in loaded, auto-loaded when Maya starts")
    except Exception as exc:  # noqa: BLE001
        _log(lines, "drawings plug-in: %s" % exc)
    _write_log(cmds, lines)
    plasma_dessin.show()
    text = "PLASMA %s installed%s" % (new_version, (" · button on the shelf %s" % shelf) if shelf else "")
    try:
        cmds.inViewMessage(amg="<hl>%s</hl>" % text, pos="topCenter", fade=True, fadeStayTime=4000)
    except Exception:  # noqa: BLE001
        pass
    print("[PLASMA installateur] " + text)
    return target


def _write_log(cmds, lines):
    try:
        path = os.path.join(cmds.internalVar(userAppDir=True), "plasma_dessin_journal.txt")
        with open(path, "a", encoding="utf-8") as f:
            for t in lines:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "installateur : " + t + "\n")
    except OSError:
        pass


def onMayaDroppedPythonFile(*_args):
    """Appelé par Maya quand ce fichier est glissé dans une vue."""
    install()


if __name__ == "__main__":
    import importlib.util
    if importlib.util.find_spec("maya") is not None:
        install()
    else:
        print("Drag this file into a Maya 3D view.")
