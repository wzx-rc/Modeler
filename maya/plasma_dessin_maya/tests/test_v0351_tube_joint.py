"""v0.35.1 (Romain, 6 déc 2026 18 h 38 : « si on crée un nouvel anneau il faut
que l'ancien reste visible et editable la ou il était dans le tube » ; essai PC
de la 0.35.0 : anneau tiré dans le vide qui reculait, Ctrl+Z qui ne rendait pas
la partie lue, extension Maj bornée et partie en profondeur)."""
import json
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import tube_path as tpm  # noqa: E402
from plasma_dessin.core.session import REDO, UNDO, VALIDATE  # noqa: E402
from plasma_dessin.maya_tool import dessin_vue  # noqa: E402
from test_v0320_tube import session  # noqa: E402
from test_v0340_tube_edit import short_tube  # noqa: E402
from test_v0350_tube_rings import drag  # noqa: E402


def extended(s, tp, by=3.0):
    h = dict(s._tube_handle_pos())["end"]
    drag(s, (h[0], h[1]), (h[0] + by, h[1]), shift=True)
    return h


class TestJointRing(unittest.TestCase):
    def test_joint_ring_drawn_whole_and_kept_after_save(self):
        s = session()
        tp = short_tube(s, 6.0)
        extended(s, tp)
        self.assertEqual(len(tp.joints), 1)
        kinds = [k for _l, k in s.overlay().bevel3d]
        self.assertEqual(kinds.count("joint"), 1)      # its own ring, drawn over the scan
        self.assertEqual(kinds.count("ring"), 2)
        ring = [l for l, k in s.overlay().bevel3d if k == "joint"][0]
        c, _ax, r = tp.at(tp.joints[0][0])
        self.assertGreater(tpm._len(tpm._sub(ring[0], c)), r)   # lifted off the wall
        # still a handle: dragged along the tube
        x0 = tp.joints[0][0]
        j = tp.at(x0)[0]
        drag(s, (j[0], j[1]), (j[0] - 1.0, j[1]))
        self.assertLess(tp.joints[0][0], x0 - 0.5)
        # saved: shown with its ring and its dot
        self.assertTrue(s.on_key(VALIDATE))
        data = json.loads(json.dumps(s.scene.updated[-1][1]))
        look = dessin_vue.prepare(json.dumps(dict(data, surface={"mesh": "tube", "offset": 0.0, "axis": "+Z"})))
        self.assertEqual(len(look["extra"]), 4 + 3)     # four wall lines, three rings
        self.assertEqual(look["extra"][-1][2:], ((0.30, 0.86, 0.84), True))   # joint colour, over the scan


class TestUndoReadPart(unittest.TestCase):
    def test_undo_gives_the_read_part_back(self):
        from test_v0340_tube_edit import TestTurnOff
        t = TestTurnOff()
        s, tp = t.full_u()
        L0, n0 = tp.length(), len(tp.cuts)
        h = dict(s._tube_handle_pos())["end"]
        drag(s, (h[0], h[1]), (16.0, -9.0), steps=10)
        self.assertLess(tp.length(), L0 - 0.5)          # the ring turned off: read part cut
        self.assertTrue(s.on_key(UNDO))
        self.assertAlmostEqual(tp.length(), L0, places=6)
        self.assertEqual(len(tp.cuts), n0)
        self.assertTrue(s.on_key(REDO))
        self.assertLess(tp.length(), L0 - 0.5)

    def test_pulled_on_into_the_void_the_ring_does_not_run_back(self):
        from test_v0340_tube_edit import TestTurnOff
        s, tp = TestTurnOff().full_u()
        L0 = tp.length()
        h = dict(s._tube_handle_pos())["end"]
        # out to the right, then on and up into the void, in many small moves
        drag(s, (h[0], h[1]), (16.0, -9.0), steps=10)
        L1 = tp.length()
        h = dict(s._tube_handle_pos())["end"]
        drag(s, (h[0], h[1]), (22.0, -6.0), steps=30)
        self.assertGreater(tp.length(), L1 - 2.5 * tp.read_radius())   # cut once, not again and again
        self.assertGreater(tp.at(tp.end)[0][0], 18.0)
        self.assertLess(L1, L0)


class TestShiftExtension(unittest.TestCase):
    def test_extension_goes_as_far_as_the_cursor(self):
        s = session()
        tp = short_tube(s, 2.0)                         # a short read part
        L = tp.length()
        h = dict(s._tube_handle_pos())["end"]
        drag(s, (h[0], h[1]), (h[0] + 4.0 * L, h[1]), steps=15, shift=True)
        self.assertAlmostEqual(tp.at(tp.end)[0][0], h[0] + 4.0 * L, delta=0.3)

    def test_extension_from_inside_the_read_part_follows_the_scan(self):
        # v0.37.0 (Romain, 21 h 32: « pour tube shift perd la trajectoire du
        # scan »): the extension goes on along the scan, down the bend
        from test_v0340_tube_edit import TestTurnOff
        s, tp = TestTurnOff().full_u()
        h = dict(s._tube_handle_pos())["end"]
        drag(s, (h[0], h[1]), (8.0, 0.0), steps=10)
        h = dict(s._tube_handle_pos())["end"]
        drag(s, (h[0], h[1]), (13.0, -5.0), steps=12, shift=True)
        c = tp.at(tp.end)[0]
        self.assertAlmostEqual(c[0], 13.0, delta=0.4)   # down the leg, on the scan
        self.assertLess(c[1], -3.5)
        self.assertEqual(len(tp.joints), 1)
        self.assertAlmostEqual(tp.at(tp.joints[0][0])[0][0], 8.0, delta=0.5)
        self.assertIsNone(tp.dirs[1])
        back = tpm.TubePath.from_dict(json.loads(json.dumps(tp.to_dict())))
        self.assertLess(tpm._len(tpm._sub(back.at(back.end)[0], c)), 1e-3)
        self.assertTrue(s.on_key(UNDO))
        self.assertEqual(tp.joints, [])


class TestClippedView(unittest.TestCase):
    """v0.35.2 (PC test of 0.35.1): Maya gives no screen place for a point out
    of the view; the straight part past the end was then never found (the
    extension stuck 0.56 cm past its joint, the ring pulled into the void
    stayed at the read end)."""

    def test_extension_follows_the_cursor_in_a_clipped_view(self):
        from test_v0320_tube import Pointer, S

        def clip(q):
            if not (-3.0 <= q[0] <= 14.0 and -12.0 <= q[1] <= 4.0):
                return None
            return (q[0] * S, -q[1] * S)

        def pc(x, y, shift=False):
            return Pointer((x * S, -y * S), (x, y), lambda q: (q[0] * S, -q[1] * S), shift=shift,
                           ray=((x, y, 100.0), (0.0, 0.0, -1.0)), project3=clip)
        s = session()
        tp = short_tube(s, 6.0)
        h = dict(s._tube_handle_pos())["end"]
        s.on_press(pc(h[0], h[1], True))
        for k in range(1, 11):
            s.on_move(pc(h[0] + 0.6 * k, h[1], True))
        s.on_release(pc(h[0] + 6.0, h[1], True))
        self.assertEqual(len(tp.joints), 1)
        # v0.37.0: the extension reads the scan (the bar, then the bend down)
        self.assertGreater(tp.at(tp.end)[0][0], h[0] + 4.0)


if __name__ == "__main__":
    unittest.main()
