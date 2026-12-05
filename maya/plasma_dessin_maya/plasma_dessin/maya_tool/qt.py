"""Import Qt : PySide6 (Maya 2025 et plus), repli PySide2."""
try:
    from PySide6 import QtCore, QtGui, QtWidgets
    import shiboken6 as shiboken
    from shiboken6 import delete as qt_delete, getCppPointer, wrapInstance
except ImportError:  # pragma: no cover
    from PySide2 import QtCore, QtGui, QtWidgets
    import shiboken2 as shiboken
    from shiboken2 import delete as qt_delete, getCppPointer, wrapInstance

__all__ = ["QtCore", "QtGui", "QtWidgets", "qt_delete", "wrapInstance", "widget_key", "shiboken",
           "wrappers_report"]


def wrappers_report(limit=60):
    """Python wrappers of Qt objects still known to shiboken (exit diagnostic,
    v0.19.4): count by type, and those made by Python (ours), with their
    shiboken dump (parent / children)."""
    out = {"total": None, "by_type": {}, "created_by_python": [], "maya_with_children": []}
    fn = getattr(shiboken, "getAllValidWrappers", None)
    if fn is None:
        out["note"] = "shiboken.getAllValidWrappers missing"
        return out
    try:
        objs = fn()
    except Exception as exc:  # noqa: BLE001
        out["note"] = "getAllValidWrappers: %s" % exc
        return out
    out["total"] = len(objs)
    for o in objs:
        name = "%s.%s" % (type(o).__module__, type(o).__name__)
        out["by_type"][name] = out["by_type"].get(name, 0) + 1
        try:
            mine = shiboken.createdByPython(o)
        except Exception:  # noqa: BLE001
            mine = None
        if not mine and isinstance(o, QtCore.QObject) and len(out["maya_with_children"]) < limit:
            # A wrapper of a Qt object made by Maya that shiboken thinks has
            # children: the kind of entry its end-of-process clean-up walks.
            try:
                dump = str(shiboken.dump(o))
            except Exception:  # noqa: BLE001
                dump = ""
            if "children" in dump or "parent...." in dump:
                out["maya_with_children"].append({"type": name, "dump": dump[:600]})
        if mine and len(out["created_by_python"]) < limit:
            try:
                dump = shiboken.dump(o)
            except Exception as exc:  # noqa: BLE001
                dump = "dump: %s" % exc
            try:
                oname = o.objectName() if hasattr(o, "objectName") else ""
            except Exception:  # noqa: BLE001
                oname = "?"
            out["created_by_python"].append({"type": name, "name": oname, "dump": str(dump)[:600]})
    del objs
    return out


def widget_key(w):
    """Identité stable d'un widget (adresse C++), quel que soit l'objet Python."""
    return int(getCppPointer(w)[0])
