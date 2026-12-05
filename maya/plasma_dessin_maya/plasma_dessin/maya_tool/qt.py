"""Import Qt : PySide6 (Maya 2025 et plus), repli PySide2."""
try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from shiboken6 import getCppPointer, wrapInstance
except ImportError:  # pragma: no cover
    from PySide2 import QtCore, QtGui, QtWidgets
    from shiboken2 import getCppPointer, wrapInstance

__all__ = ["QtCore", "QtGui", "QtWidgets", "wrapInstance", "widget_key"]


def widget_key(w):
    """Identité stable d'un widget (adresse C++), quel que soit l'objet Python."""
    return int(getCppPointer(w)[0])
