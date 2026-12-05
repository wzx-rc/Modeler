"""v0.18.6: the freehand fit fully in numpy (dense samples, least squares, the
nearest-sample walk by windows), the same curve as the plain loops; and Maya's
idle queue only ever gets command strings (a Python function still queued
when Maya quits is released once Python is gone)."""
import ast
import math
import os
import random
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from plasma_dessin.core import spline as sp      # noqa: E402


def folded(n=241, seed=2):
    """A stroke drawn in a 3/4 view, seen along the projection axis: it runs
    out and comes back over itself (v0.18.5 bench: 40 curves tried, 0.9 s)."""
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        s = i / (n - 1)
        out.append((20 * math.sin(math.pi * s * 1.3) + rnd.gauss(0, 0.04),
                    97 + 4 * s + 0.5 * math.sin(17 * s) + rnd.gauss(0, 0.04)))
    return out


def plain(fn, *args):
    keep = sp._np
    sp._np = lambda: None
    try:
        return fn(*args)
    finally:
        sp._np = keep


class NumpyFit(unittest.TestCase):
    def setUp(self):
        if sp._np() is None:
            self.skipTest("numpy absent")

    def test_dense_samples_are_the_same_to_the_bit(self):
        np = sp._np()
        rnd = random.Random(4)
        for n in (1, 2, 7, 40):
            ctrl = [(rnd.uniform(-9, 9), rnd.uniform(-9, 9)) for _ in range(n + 2)]
            pts, js, ts = sp._dense_np(np, ctrl, 32)
            ref = sp.sample(ctrl, 32)
            self.assertEqual(len(ref), len(pts))
            for k, (p, j, t) in enumerate(ref):
                self.assertEqual((pts[k, 0], pts[k, 1], js[k], ts[k]), (p[0], p[1], j, t))

    def test_window_walk_is_the_sample_by_sample_walk(self):
        d = sp.smooth_stroke(sp.clean_stroke(folded(), 0.005))
        for n in (1, 3, 12, 40):
            ctrl = plain(sp._fit_n, d, n, sp._params(d, n), 1e-3 * len(d) / n)
            self.assertEqual(sp._reparam(ctrl, d), plain(sp._reparam, ctrl, d))

    def test_least_squares_match_the_plain_solver(self):
        d = sp.smooth_stroke(sp.clean_stroke(folded(), 0.005))
        for n in (1, 2, 9, 40):
            params = sp._params(d, n)
            a = sp._fit_n(d, n, params, 1e-3 * len(d) / n)
            b = plain(sp._fit_n, d, n, params, 1e-3 * len(d) / n)
            self.assertEqual(len(a), len(b))
            for p, q in zip(a, b):
                self.assertAlmostEqual(p[0], q[0], places=9)
                self.assertAlmostEqual(p[1], q[1], places=9)

    def test_folded_stroke_same_curve_and_quicker(self):
        pts = folded()
        t0 = time.perf_counter()
        fast = sp.fit_stroke(pts, 0.02)          # tolerance never met: 40 curves tried
        dt = time.perf_counter() - t0
        slow = plain(sp.fit_stroke, pts, 0.02)
        self.assertEqual(len(fast), len(slow))
        for p, q in zip(fast, slow):
            self.assertAlmostEqual(p[0], q[0], places=9)
            self.assertAlmostEqual(p[1], q[1], places=9)
        # v0.18.5: 1.2 s here (0.94 s in Maya, 3/4 view on HEAD_BOSS); v0.18.6: ~0.3 s
        self.assertLess(dt, 0.7)


class IdleQueue(unittest.TestCase):
    def test_eval_deferred_gets_strings_only(self):
        """No Python function or lambda handed to cmds.evalDeferred: a string
        (literal, % formatting or f-string) only."""
        bad = []
        for name in ("controller.py", "bench.py", "palette.py", "plasma_dessin_noeuds.py",
                     "plasma_dessin_preview.py", "scene.py"):
            path = os.path.join(ROOT, "plasma_dessin", "maya_tool", name)
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "evalDeferred" and node.args):
                    arg = node.args[0]
                    text = (isinstance(arg, ast.Constant) and isinstance(arg.value, str)) \
                        or isinstance(arg, ast.JoinedStr) \
                        or (isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Mod)
                            and isinstance(arg.left, ast.Constant) and isinstance(arg.left.value, str))
                    if not text:
                        bad.append("%s:%d" % (name, node.lineno))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
