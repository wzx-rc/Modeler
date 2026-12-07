"""v0.41.9 (essai PC, 7 déc 2026 16 h 20): the WZX palette did not open since
0.41.6: refresh() reused `sel` (the selection, a dict) for the offset of the
selection (a float or None), then called sel.get(...). Each name read with
.get() in refresh() is bound once, to the selection."""
import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "plasma_dessin", "maya_tool", "retopo_ui.py")


class RefreshNames(unittest.TestCase):
    def test_selection_not_rebound(self):
        tree = ast.parse(open(SRC, encoding="utf-8").read())
        funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "refresh"]
        self.assertTrue(funcs)
        for fn in funcs:
            got = {n.func.value.id for n in ast.walk(fn)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                   and isinstance(n.func.value, ast.Name)}
            for name in got:
                binds = [n for n in ast.walk(fn) if isinstance(n, ast.Assign)
                         for t in n.targets if isinstance(t, ast.Name) and t.id == name]
                self.assertLessEqual(len(binds), 1, "%s rebound in refresh() line %s"
                                     % (name, [b.lineno for b in binds]))


if __name__ == "__main__":
    unittest.main()
