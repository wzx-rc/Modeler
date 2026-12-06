"""v0.21.1 : déplacer des dessins (outil Move de Maya), données décalées."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import move  # noqa: E402
from plasma_dessin.core.surface import Frame  # noqa: E402


class _Lifter:
    def __init__(self, active=False, axis="+Y", name="", plane=None):
        self.active, self.frame, self.name, self.plane = active, Frame(axis), name, plane


class TestShift(unittest.TestCase):
    def test_ground_circle(self):
        d = {"type": "circle", "points": [[1, 0], [0, 1]], "center": [0, 0], "radius": 1.0, "closed": True,
             "draw3d": [[1, 0, 0], [0, 0, 1]], "refs": {"0": {"component": "X", "point": 2}}}
        out = move.shift_data(d, (2.0, 5.0, -3.0))
        self.assertEqual(out["center"], [2.0, -3.0])            # ground: (x, z), y ignored
        self.assertEqual(out["points"][0], [3.0, -3.0])
        self.assertNotIn("draw3d", {k: v for k, v in out.items() if v})  # laid again by the scene
        self.assertEqual(out["refs"], {})
        self.assertEqual(d["center"], [0, 0])                    # input untouched

    def test_rect_arc_bevel_path(self):
        rect = {"type": "rect", "points": [[0, 0], [2, 0], [2, 1], [0, 1]], "corners": [[0, 0], [2, 0], [2, 1], [0, 1]],
                "bevel": {"radius": 0.2, "segments": 3}}
        r = move.shift_data(rect, (1, 0, 1))
        self.assertEqual(r["corners"][2], [3.0, 2.0])
        arc = {"type": "arc", "points": [[0, 0]], "arc": {"start": [0, 0], "end": [2, 0], "through": [1, 1]}}
        a = move.shift_data(arc, (1, 0, 0))
        self.assertEqual(a["arc"]["through"], [2.0, 1.0])
        bev = {"type": "bevel", "points": [[0, 0]], "corner": {"points": [[0, 0], [1, 0], [1, 1]], "radius": 0.5}}
        b = move.shift_data(bev, (0, 0, 2))
        self.assertEqual(b["corner"]["points"][2], [1.0, 3.0])
        path = {"type": "path", "points": [[0, 0], [1, 0]], "base_points": [[0, 0], [1, 0]],
                "control_polygon": [[0, 0], [0.5, 0], [1, 0]]}
        pa = move.shift_data(path, (1, 0, 0))
        self.assertEqual(pa["base_points"][1], [2.0, 0.0])
        self.assertEqual(pa["control_polygon"][1], [1.5, 0.0])

    def test_scan_frame_and_rigid(self):
        d = {"type": "trace", "points": [[0, 0], [1, 0]], "closed": False,
             "surface": {"axis": "+Z", "mesh": "|scan", "points3d": [[0, 0, 5], [1, 0, 5]],
                         "primitive": {"point": [0, 0, 5], "normal": [0, 0, 1], "center": [0.5, 0, 5], "offset": 0.1}},
             "draw3d": [[0, 0, 5], [1, 0, 5]]}
        out = move.shift_data(d, (1.0, 2.0, 3.0), rigid=True)
        self.assertEqual(out["points"][0], [1.0, 2.0])           # +Z frame: (x, y)
        self.assertEqual(out["surface"]["points3d"][1], [2.0, 2.0, 8.0])
        self.assertEqual(out["surface"]["primitive"]["center"], [1.5, 2.0, 8.0])
        self.assertEqual(out["surface"]["primitive"]["normal"], [0, 0, 1])
        self.assertEqual(out["draw3d"][0], [1.0, 2.0, 8.0])

    def test_classic_keeps_3d(self):
        d = {"type": "classic", "points": [[0, 0], [1, 0]], "classic": {"points": [[0, 0, 0], [1, 0, 0]],
                                                                        "normals": [[0, 1, 0], [0, 1, 0]]},
             "draw3d": [[0, 0, 0], [1, 0, 0]], "surface": {"axis": "+Y", "mesh": "|scan", "points3d": [[0, 0, 0]]}}
        out = move.shift_data(d, (0, 0, 1))
        self.assertEqual(out["classic"]["points"][1], [1.0, 0.0, 1.0])
        self.assertEqual(out["curve3d"][1], [1.0, 0.0, 1.0])     # given to the scene as is
        self.assertEqual(out["points3d"][0], [0.0, 0.0, 1.0])
        self.assertEqual(out["classic"]["normals"][0], [0, 1, 0])

    def test_same_support(self):
        ground = {"type": "trace", "points": []}
        self.assertTrue(move.same_support(ground, _Lifter(False)))
        self.assertFalse(move.same_support(ground, _Lifter(True, name="|scan")))
        on_scan = {"surface": {"axis": "+Y", "mesh": "|grp|scan"}}
        self.assertTrue(move.same_support(on_scan, _Lifter(True, "+Y", "|scan")))
        self.assertFalse(move.same_support(on_scan, _Lifter(True, "+Z", "|scan")))
        self.assertFalse(move.same_support(on_scan, _Lifter(True, "+Y", "|other")))
        self.assertFalse(move.same_support(on_scan, _Lifter(True, "+Y", "|scan", plane=object())))


if __name__ == "__main__":
    unittest.main()
