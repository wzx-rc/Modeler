"""v0.19 (Romain, 5 Dec 2026 18:16): a bent segment is drawn along its curve,
a freehand stroke takes the Segments value, segments chain, another tool
validates the drawing in progress, and a rectangle with one rounded corner
around a circle fills."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import fill, geometry as geo, spline  # noqa: E402
from plasma_dessin.core.session import (  # noqa: E402
    CIRCLE, FREEHAND, SEGMENT, VALIDATE, CANCEL, Session, Settings, rect_corners,
)
from tests.test_core import FakeScene, click, drag, ev  # noqa: E402


def session(**kw):
    scene = FakeScene()
    st = Settings(grid_snap=False, **kw)
    return Session(scene, st), scene


class BentSegment(unittest.TestCase):
    def test_bent_segment_takes_the_segments_value(self):
        s, scene = session(circle_segments=12)
        click(s, 20, 20)
        click(s, 220, 20)
        self.assertEqual(s.pending.segments, 1)
        # Drag the middle of the line: the segment bends.
        drag(s, 120, 20, 120, 100)
        p = s.pending
        self.assertTrue(p.bent)
        self.assertEqual(p.segments, 12)
        pts, _ = p.polyline()
        self.assertEqual(len(pts), 13)
        mid = pts[6]
        self.assertGreater(mid[1], 2.0)          # the drawn line follows the curve
        s.on_key(VALIDATE)
        self.assertEqual(len(scene.created[0]["points"]), 13)

    def test_backspace_straightens_back_to_one_segment(self):
        from plasma_dessin.core.session import BACK
        s, _ = session(circle_segments=10)
        click(s, 20, 20)
        click(s, 220, 20)
        drag(s, 120, 20, 120, 100)
        s.on_key(BACK)
        self.assertFalse(s.pending.bent)
        self.assertEqual(s.pending.segments, 1)


class Freehand(unittest.TestCase):
    def test_freehand_takes_the_segments_value(self):
        s, _ = session(circle_segments=9)
        s.set_tool(FREEHAND)
        drag(s, 20, 20, 160, 60, steps=30)     # a short stroke: 2 segments before
        self.assertIsNotNone(s.pending.ctrl)
        # v0.38.6: at least the Segments value, two per span of the kept stroke
        self.assertGreaterEqual(s.pending.segments, 9)
        self.assertEqual(s.pending.segments, max(9, 2 * (len(s.pending.ctrl) - 1)))


class Chain(unittest.TestCase):
    def test_segments_chain(self):
        s, scene = session()
        click(s, 20, 20)
        click(s, 120, 20)
        click(s, 120, 120)          # the first one is validated, the second starts at its end
        self.assertEqual(len(scene.created), 1)
        p = s.pending
        self.assertEqual(p.kind, SEGMENT)
        self.assertEqual(p.points[0], (6.0, 1.0))
        self.assertEqual(p.points[1], (6.0, 6.0))
        self.assertEqual(p.refs[0], ("c0", len(scene.created[0]["points"]) - 1))
        click(s, 20, 120)
        self.assertEqual(len(scene.created), 2)
        s.on_key(VALIDATE)
        self.assertEqual(len(scene.created), 3)
        self.assertIsNone(s.pending)

    def test_escape_drops_only_the_last(self):
        s, scene = session()
        click(s, 20, 20)
        click(s, 120, 20)
        click(s, 120, 120)
        s.on_key(CANCEL)
        self.assertEqual(len(scene.created), 1)
        self.assertIsNone(s.pending)

    def test_clicking_the_end_again_does_not_chain(self):
        s, scene = session()
        click(s, 20, 20)
        click(s, 120, 20)
        click(s, 120, 20)            # on the pending end: a grab, nothing validated
        self.assertEqual(len(scene.created), 0)


class RoundedRectangleFill(unittest.TestCase):
    def comps(self, corner, r, c, cr, n=12):
        corners = rect_corners((0, 0), (12, 9))
        outer = {"id": "rect", "type": "rect", "closed": True,
                 "points": geo.fillet_polyline(corners, {corner: r}, 6, closed=True),
                 "data": {"corners": [list(q) for q in corners],
                          "bevel": {"radius": 0.0, "segments": 6, "corners": {str(corner): r}}}}
        inner = {"id": "circ", "type": "circle", "closed": True,
                 "points": geo.circle_points(c, cr, 0.3, n),
                 "data": {"center": list(c), "radius": cr, "phase": 0.3, "segments": n}}
        return [outer, inner]

    def test_one_rounded_corner_around_a_circle(self):
        # v0.18.6: "No clean fill found (1 flipped quads)" on 48 of these 108.
        for corner in range(4):
            for r in (1.0, 1.5, 2.5):
                for c in ((4.5, 4.5), (5.5, 4.0), (6, 4.5)):
                    for cr in (2.0, 2.4, 2.9):
                        res = fill.fill_components(self.comps(corner, r, c, cr))
                        self.assertEqual(res.info["flipped"] + res.info["outside"], 0)
                        self.assertTrue(all(len(f) == 4 for f in res.faces))

    def test_fine_outline_keeps_the_rounded_corner(self):
        outer = self.comps(0, 2.0, (6, 4.5), 2.0)[0]
        fine = fill._curve_of(outer)
        corner = tuple(outer["data"]["corners"][0])
        self.assertGreater(min(geo.dist(corner, q) for q in fine), 0.5)


if __name__ == "__main__":
    unittest.main()
