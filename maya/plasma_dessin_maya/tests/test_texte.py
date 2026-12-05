"""Textes du viewport : ASCII pur (MUIDrawManager ne dessine pas les accents)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core.texte import ascii_text  # noqa: E402
from plasma_dessin.core import session as S  # noqa: E402


class AsciiText(unittest.TestCase):
    def test_accents_and_signs(self):
        self.assertEqual(ascii_text("Segment validé"), "Segment valide")
        self.assertEqual(ascii_text("Échap · « là » 30° …"), 'Echap - " la " 30 deg ...')
        self.assertEqual(ascii_text("cœur"), "coeur")
        self.assertEqual(ascii_text(None), "")
        self.assertEqual(ascii_text("W valider"), "W valider")

    def test_every_message_becomes_readable_ascii(self):
        # Tous les textes du noyau et de la couche Maya (aides, messages) :
        # ASCII pur, et aucun caractère inconnu remplacé par « ? ».
        import ast
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        files = [os.path.join(root, "plasma_dessin", "core", "session.py"),
                 os.path.join(root, "plasma_dessin", "maya_tool", "controller.py")]
        seen = 0
        for f in files:
            with open(f, encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and not node.value.isascii():
                    out = ascii_text(node.value)
                    self.assertTrue(out.isascii(), out)
                    self.assertEqual(out.count("?"), node.value.count("?"), (node.value, out))
                    seen += 1
        self.assertGreater(seen, 20)
        self.assertTrue(ascii_text(S.KEYS_HELP).isascii())

    def test_preview_plugin_cleans_every_text(self):
        # Le plug-in d'aperçu passe chaque texte du viewport par _t (ASCII).
        import ast
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "plasma_dessin", "maya_tool", "plasma_dessin_preview.py")
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        tree = ast.parse(src)
        fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_t"][0]
        ns = {}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), path, "exec"), ns)
        self.assertEqual(ns["_t"]("PLASMA  -  Segment validé"), "PLASMA  -  Segment valide")
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr in ("text", "text2d")]
        self.assertGreaterEqual(len(calls), 6)
        for call in calls:
            arg = call.args[1]
            self.assertTrue(isinstance(arg, ast.Call) and getattr(arg.func, "id", "") == "_t",
                            "texte non nettoyé ligne %d" % call.lineno)


if __name__ == "__main__":
    unittest.main()
