"""PLASMA · Lignes de force : dessin de composants sur le sol XZ (Y = 0) dans Maya.

Utilisation dans Maya :
    import plasma_dessin
    plasma_dessin.show()
"""
__version__ = "0.41.10"
RETOPO_VERSION = "0.2.10"     # WZX Retopo, the simple palette (v0.40.0)


def show():
    """Ouvre la palette ancrable."""
    from .maya_tool import palette
    return palette.show()


def retopo():
    """Ouvre WZX Retopo, la palette simple (Pen, Circle, Rectangle ; Fill, Update)."""
    from .maya_tool import retopo_ui
    return retopo_ui.show()


def stop():
    """Désactive l'outil et retire l'aperçu."""
    from .maya_tool import controller
    controller.get().deactivate()


def diagnostic():
    """Vérifie l'installation (plug-in, outil, vues 3D) et copie le rapport
    dans le presse-papiers. À joindre si l'outil ne réagit pas."""
    from .maya_tool import diagnostic as diag
    return diag.run()


def reload():
    """Recharge le code après une mise à jour des fichiers (développement)."""
    import importlib
    import sys
    stop()
    for name in sorted([n for n in sys.modules if n.startswith(__name__ + ".")], reverse=True):
        del sys.modules[name]
    importlib.reload(sys.modules[__name__])
    from maya import cmds
    plugin = "plasma_dessin_preview"
    if cmds.pluginInfo(plugin, q=True, loaded=True):
        try:
            cmds.unloadPlugin(plugin)   # sans force : gardé s'il sert encore à l'annulation
        except RuntimeError:
            pass
    return sys.modules[__name__].show()
