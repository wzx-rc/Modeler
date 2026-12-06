# Essai jetable 0.27.0 : capture de la palette, page DRAW LINES, outil actif sur le scan de test.
import json, os, traceback
from maya import cmds


def run(out_dir, log):
    import plasma_dessin
    from plasma_dessin.maya_tool import controller as ctl
    from plasma_dessin.maya_tool import palette as palmod
    from PySide6 import QtWidgets
    out = {"version": plasma_dessin.__version__, "erreurs": []}
    try:
        cmds.file(new=True, force=True)
        pal = palmod.show()
        c = ctl.get()
        if not c.active:
            c.activate()
        out["import"] = c.import_scan_test()
        pal.show_step(0); pal.refresh()
        QtWidgets.QApplication.processEvents(); cmds.refresh(force=True); QtWidgets.QApplication.processEvents()
        out["cases"] = [pal.grid.text(), pal.points.text()]
        out["taille"] = [QtWidgets.QWidget.width(pal), QtWidgets.QWidget.height(pal)]
        out["capture"] = pal.grab().save(os.path.join(out_dir, "e_palette_draw_lines.png"))
        win = pal.window()
        out["capture_fenetre"] = win.grab().save(os.path.join(out_dir, "e_palette_fenetre.png"))
    except Exception:
        out["erreurs"].append(traceback.format_exc()); log(out["erreurs"][-1])
    try:
        ctl.get().deactivate()
    except Exception:
        pass
    with open(os.path.join(out_dir, "palette.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False, default=str)
    log("palette : %s" % json.dumps(out, default=str)[:300])
