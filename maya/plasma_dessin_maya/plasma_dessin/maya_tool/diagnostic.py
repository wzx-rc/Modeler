"""Diagnostic de l'installation dans Maya.

Vérifie une à une les briques dont l'outil a besoin (plug-in, contexte d'outil,
vues 3D, nœud d'aperçu) sans toucher à la scène de travail : le nœud d'aperçu
de test est créé puis supprimé hors de la pile d'annulation, et l'outil Maya
courant est remis comme avant.

Le rapport est affiché dans le Script Editor, écrit dans
<dossier maya>/plasma_dessin_diagnostic.txt et copié dans le presse-papiers.
"""
import os
import sys
import traceback

from maya import cmds


def _check(lines, label, fn):
    try:
        value = fn()
        lines.append("[OK]     %s%s" % (label, (" : %s" % value) if value not in (None, "") else ""))
        return True
    except Exception as exc:  # noqa: BLE001 - tout est rapporté
        lines.append("[ÉCHEC]  %s : %s" % (label, exc))
        lines.append("         " + traceback.format_exc().strip().replace("\n", "\n         "))
        return False


def report_path():
    try:
        return os.path.join(cmds.internalVar(userAppDir=True), "plasma_dessin_diagnostic.txt")
    except Exception:  # noqa: BLE001
        return os.path.join(os.path.expanduser("~"), "plasma_dessin_diagnostic.txt")


def run(copy=True):
    import plasma_dessin
    from . import controller as ctl
    from .qt import QtCore, QtWidgets, wrapInstance

    c = ctl.get()
    lines = ["PLASMA · diagnostic", "=" * 60]
    lines.append("PLASMA %s  ·  %s" % (plasma_dessin.__version__, os.path.dirname(plasma_dessin.__file__)))
    _check(lines, "Maya", lambda: "%s (API %s, %s)" % (cmds.about(version=True), cmds.about(apiVersion=True),
                                                     cmds.about(operatingSystem=True)))
    lines.append("[INFO]   Python %s" % sys.version.split()[0])
    lines.append("[INFO]   Qt %s" % QtCore.qVersion())
    lines.append("[INFO]   outil actif : %s  ·  outil Maya courant : %s" % (c.active, cmds.currentCtx()))
    if c.last_error:
        lines.append("[INFO]   dernière erreur : %s" % c.last_error)

    lines.append("")
    lines.append("-- plug-in d'aperçu")
    lines.append("[INFO]   fichier attendu : %s (%s)" % (ctl.PLUGIN_PATH,
                                                         "présent" if os.path.isfile(ctl.PLUGIN_PATH)
                                                         else "ABSENT"))
    if _check(lines, "chargement", lambda: (c._load_plugin(), cmds.pluginInfo(ctl.PLUGIN, q=True, path=True))[1]):
        _check(lines, "type de nœud plasmaDessinPreview",
               lambda: _need("plasmaDessinPreview" in (cmds.allNodeTypes() or []), "non enregistré"))
        _check(lines, "commande plasmaQuadFill", lambda: _need(cmds.exists("plasmaQuadFill"), "absente"))

    lines.append("")
    lines.append("-- plug-in des dessins (nœud plasmaDessin)")
    from . import scene as _scene
    lines.append("[INFO]   fichier attendu : %s (%s)" % (_scene.NODES_PLUGIN_PATH,
                                                         "présent" if os.path.isfile(_scene.NODES_PLUGIN_PATH)
                                                         else "ABSENT"))
    if _check(lines, "chargement", lambda: (_scene.ensure_nodes_plugin(),
                                            cmds.pluginInfo(_scene.NODES_PLUGIN, q=True, path=True))[1]):
        _check(lines, "type de nœud plasmaDessin",
               lambda: _need(_scene.NODE_TYPE in (cmds.allNodeTypes() or []), "non enregistré"))
        lines.append("[INFO]   dessins dans la scène : %d" % len(cmds.ls(type=_scene.NODE_TYPE) or []))

    lines.append("")
    lines.append("-- contexte d'outil")
    before = cmds.currentCtx()
    _check(lines, "création des rappels clic / glisser / relâche", c._ensure_context)
    if not c.active:
        def try_ctx():
            cmds.setToolTo(ctl.CTX)
            now = cmds.currentCtx()
            try:
                cmds.setToolTo(before)
            except Exception:  # noqa: BLE001
                cmds.setToolTo("selectSuperContext")
            return _need(now == ctl.CTX, "Maya garde l'outil %s" % now)
        _check(lines, "Maya accepte l'outil", try_ctx)

    lines.append("")
    lines.append("-- vues 3D")
    import maya.api.OpenMayaUI as omui
    n = omui.M3dView.numberOf3dViews()
    lines.append("[INFO]   %d vue(s) 3D" % n)
    for i in range(n):
        def one(i=i):
            v = omui.M3dView.get3dView(i)
            w = wrapInstance(int(v.widget()), QtWidgets.QWidget)
            return "port %dx%d, widget %s %dx%d, visible %s, ratio écran %.2f" % (
                v.portWidth(), v.portHeight(), type(w).__name__, w.width(), w.height(),
                w.isVisible(), w.devicePixelRatioF())
        _check(lines, "vue %d" % i, one)
    _check(lines, "vue active", lambda: "port %dx%d" % (omui.M3dView.active3dView().portWidth(),
                                                       omui.M3dView.active3dView().portHeight()))

    lines.append("")
    lines.append("-- nœud d'aperçu")
    if not c.active:
        def node():
            c._ensure_preview_node()
            ok = cmds.objExists(ctl.PREVIEW_NODE)
            c._delete_preview_node()
            return _need(ok, "non créé")
        _check(lines, "création puis suppression (hors annulation)", node)
    else:
        lines.append("[INFO]   présent : %s" % cmds.objExists(ctl.PREVIEW_NODE))

    lines.append("")
    lines.append("-- fluidité (depuis l'ouverture de la palette)")
    try:
        from . import perf
        lines.extend("   " + t for t in perf.report().splitlines())
    except Exception as exc:  # noqa: BLE001
        lines.append("   mesures indisponibles : %s" % exc)

    lines.append("")
    lines.append("-- journal : %s" % ctl.log_path())
    try:
        with open(ctl.log_path(), encoding="utf-8") as f:
            tail = f.read().splitlines()[-40:]
        lines.extend("   " + t for t in tail)
    except OSError:
        lines.append("   (vide)")

    text = "\n".join(lines)
    print(text)
    path = report_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        path = None
    if copy:
        try:
            QtWidgets.QApplication.clipboard().setText(text)
        except Exception:  # noqa: BLE001
            pass
    fails = sum(1 for t in lines if t.startswith("[ÉCHEC]"))
    c.session._warn(("Diagnostic : %d échec(s)" % fails if fails else "Diagnostic : tout est OK")
                    + "  ·  rapport copié dans le presse-papiers" + (" et dans %s" % path if path else ""))
    return text


def _need(cond, why):
    if not cond:
        raise RuntimeError(why)
    return None
