"""v0.18.3: the bench's test piece (known radii, a 90 deg corner, a lying pipe)
gives the expected fits off Maya, with the same clicks as in Maya; each scan
face is read once per fit, in one call when the surface offers face_info."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from plasma_dessin.core import fit, piece_essai as pe                  # noqa: E402
from plasma_dessin.core.session import ARC, BEVEL, CANCEL, CIRCLE        # noqa: E402
from plasma_dessin.core.surface import TriangleSurface                  # noqa: E402
from test_v016_fit import press_ray, session_on                         # noqa: E402

TOOLS = {"circle": CIRCLE, "arc": ARC, "bevel": BEVEL}


class CountingSurface(TriangleSurface):
    """TriangleSurface with Maya's one-call face read, counted."""

    def __init__(self, v, t):
        super().__init__(v, t)
        self.reads = {}

    def face_info(self, f):
        self.reads[f] = self.reads.get(f, 0) + 1
        return self.face_neighbours(f), self.face_points(f), self.face_normal(f)


def run_clicks(surface):
    s, _ = session_on(surface)
    out = {}
    for name, tool, rays, expect in pe.CLICKS:
        if s.pending is not None:
            s.on_key(CANCEL)
        s.set_tool(TOOLS[tool])
        for o, d in rays:
            press_ray(s, o, d)
        ctx = s._fit_live()
        radius = ctx["res"]["fit"]["radius"] if ctx and "res" in ctx else None
        out[name] = pe.check(name, expect, s.pending is not None, s.message, radius)
    return out


class TestPiece(unittest.TestCase):
    def test_every_click_gives_its_known_answer(self):
        v, t = pe.build(n=128)
        for name, (ok, detail) in run_clicks(TriangleSurface(v, t)).items():
            self.assertTrue(ok, "%s: %s" % (name, detail))

    def test_lying_pipe_names_the_projection(self):
        v, t = pe.build(n=96)
        s, _ = session_on(TriangleSurface(v, t))
        s.set_tool(CIRCLE)
        o, d = pe.CLICKS[-1][2][0]
        press_ray(s, o, d)
        self.assertIn("by hand", s.message)
        self.assertIn("set Projection to Front (+Z)", s.message)
        self.assertNotIn("flat face", s.message)

    def test_each_face_is_read_once_and_kept_for_the_refit(self):
        v, t = pe.build(n=96)
        surf = CountingSurface(v, t)
        s, _ = session_on(surf)
        s.set_tool(CIRCLE)
        o, d = pe.CLICKS[2][2][0]          # boss side
        press_ray(s, o, d)
        self.assertIsNotNone(s.pending, s.message)
        self.assertTrue(surf.reads)
        self.assertEqual(max(surf.reads.values()), 1)
        s.set_fit_option("angle", 30.0)    # live refit: faces already read are not read again
        self.assertIsNotNone(s.pending, s.message)
        self.assertEqual(max(surf.reads.values()), 1)

    def test_cached_view_passes_everything_else_through(self):
        v, t = pe.build(n=64)
        surf = TriangleSurface(v, t)
        c = fit.cached(surf)
        self.assertIs(fit.cached(c), c)
        self.assertEqual(c.face_points(0), [tuple(q) for q in surf.face_points(0)])
        self.assertEqual(c.size, surf.size)


if __name__ == "__main__":
    unittest.main()
