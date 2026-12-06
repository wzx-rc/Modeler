"""v0.35.0 (Romain, 6 déc 2026 18 h 25 : « Avec shift on peut faire une nouvelle
extension dans la continuité, avec un nouvel anneau qu'on peut scale radius avec
Shift + drag. CTRL + Drag change la segmentation de tout le mesh »)."""
import json
import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import assembly  # noqa: E402
from plasma_dessin.core import tube_path as tpm  # noqa: E402
from plasma_dessin.core.session import UNDO, VALIDATE  # noqa: E402
from test_v0320_tube import Pointer, S, session  # noqa: E402
from test_v0340_tube_edit import short_tube  # noqa: E402


def pe(x, y, shift=False, ctrl=False):
    return Pointer((x * S, -y * S), (x, y), lambda q: (q[0] * S, -q[1] * S), shift=shift, ctrl=ctrl,
                   ray=((x, y, 100.0), (0.0, 0.0, -1.0)), project3=lambda q: (q[0] * S, -q[1] * S))


def drag(s, a, b, steps=8, **mods):
    s.on_press(pe(a[0], a[1], **mods))
    for k in range(1, steps + 1):
        f = k / float(steps)
        s.on_move(pe(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, **mods))
    s.on_release(pe(b[0], b[1], **mods))


class TestExtension(unittest.TestCase):
    def test_shift_drag_end_ring_adds_an_extension_and_a_joint(self):
        s = session()
        tp = short_tube(s, 6.0)
        h = dict(s._tube_handle_pos())["end"]
        e0 = tp.end
        drag(s, (h[0], h[1]), (h[0] + 3.0, h[1]), shift=True)
        self.assertEqual(len(tp.joints), 1)
        self.assertAlmostEqual(tp.joints[0][0], e0, delta=1e-6)     # the old ring stays, as a joint
        self.assertAlmostEqual(tp.end, e0 + 3.0, delta=0.3)
        c = tp.at(tp.end)[0]
        self.assertAlmostEqual(c[1], 0.0, delta=0.05)               # in line with the tube
        self.assertTrue(s.on_key(UNDO))
        self.assertEqual(tp.joints, [])
        self.assertAlmostEqual(tp.end, e0)

    def test_shift_click_without_drag_leaves_no_joint(self):
        s = session()
        tp = short_tube(s, 6.0)
        h = dict(s._tube_handle_pos())["end"]
        s.on_press(pe(h[0], h[1], shift=True))
        s.on_release(pe(h[0], h[1], shift=True))
        self.assertEqual(tp.joints, [])

    def test_shift_drag_a_ring_circle_scales_its_radius(self):
        s = session()
        tp = short_tube(s, 6.0)
        h = dict(s._tube_handle_pos())["end"]
        drag(s, (h[0], h[1]), (h[0] + 3.0, h[1]), shift=True)       # extension: joint + new end
        r = tp.radius()
        c = tp.at(tp.end)[0]
        # the end ring's circle, seen from the front: its top at y + r
        drag(s, (c[0], c[1] + r), (c[0], c[1] + 2.0 * r), shift=True)
        self.assertAlmostEqual(tp.end_scale, 2.0, delta=0.15)
        self.assertAlmostEqual(tp.radius_at(tp.joints[0][0]), r, delta=1e-6)  # the joint keeps its radius
        self.assertAlmostEqual(tp.radius_at(tp.end), 2.0 * r, delta=0.2)
        v, f, info = tpm.tube_mesh(tp, around=8)
        ends = [q for q in v if abs(q[0] - c[0]) < 1e-3]
        self.assertTrue(ends)
        self.assertGreater(max(math.hypot(q[1], q[2]) for q in ends), 1.8 * r)
        # saved and read back
        self.assertTrue(s.on_key(VALIDATE))
        back = tpm.TubePath.from_dict(json.loads(json.dumps(s.scene.updated[-1][1]["tube_path"])))
        self.assertAlmostEqual(back.end_scale, tp.end_scale, delta=1e-4)
        self.assertEqual(len(back.joints), 1)


class TestSegmentation(unittest.TestCase):
    def test_ctrl_drag_changes_around_and_along(self):
        s = session()
        tp = short_tube(s, 8.0)
        v0, f0, i0 = tpm.tube_mesh(tp, around=16)
        drag(s, (4.0, 3.0), (4.0 + 100.0 / S, 3.0), ctrl=True)      # 100 px right
        self.assertEqual(tp.around, 24)
        drag(s, (4.0, 3.0), (4.0, 3.0 - 120.0 / S), ctrl=True)      # 120 px down: quads twice as long
        self.assertAlmostEqual(tp.along, 2.0, delta=0.05)
        v, f, info = tpm.tube_mesh(tp, around=8)                     # the tube's own count wins
        self.assertEqual(info["around"], 24)
        self.assertLess(info["rings"], i0["rings"])
        rep = assembly.mesh_report(v, f)
        self.assertGreater(rep["min_angle"], 80.0)
        self.assertIn("segmentation", s.message)
        self.assertTrue(s.on_key(UNDO))
        self.assertAlmostEqual(tp.along, 1.0)


if __name__ == "__main__":
    unittest.main()
