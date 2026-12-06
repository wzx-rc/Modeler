"""v0.30.0 (Romain, 6 déc 2026 15 h 09) : cercle à la main quand rien de rond sous
le clic (scan / Flat plane), plan affiché à l'échelle du scan, plus de points dans
le vide sur un plan penché ; défauts de l'essai 0.29.0 (MMB sans déplacement réel,
message à la fermeture d'une Draw Curve)."""
import json
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from test_core import SCALE, click, ev, new_session  # noqa: E402
from test_v016_fit import press_ray, prism, session_on  # noqa: E402
from test_v0290 import mdrag  # noqa: E402
from plasma_dessin.core.session import CIRCLE, CURVE, TRACE, VALIDATE  # noqa: E402
from plasma_dessin.core.surface import Frame, Lifter, PlaneSurface, fit_plane  # noqa: E402


class CircleByHand(unittest.TestCase):
    def test_circle_on_a_flat_plane_is_drawn_by_hand(self):
        box = prism([(0, 0), (8, 0), (8, 8), (0, 8)])
        s, sc = session_on(box)
        s.fitter.lifter.set_plane(PlaneSurface((4.0, 0.0, 4.0), (0.0, 1.0, 0.0), 8.0))
        s.set_tool(CIRCLE)
        press_ray(s, (4.0, 10.0, 4.0), (0.0, -1.0, 0.0))     # flat top: nothing round
        self.assertIsNotNone(s.pending, s.message)
        self.assertIn("Circle by hand", s.message)
        press_ray(s, (6.0, 10.0, 4.0), (0.0, -1.0, 0.0))
        self.assertAlmostEqual(s.pending.radius(), 2.0, delta=1e-6)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(len(sc.created), 1)


class PlaneOnScan(unittest.TestCase):
    def box(self):
        return prism([(0, 0), (20, 0), (20, 30), (0, 30)])     # x 0..20, y 0..h, z 0..30

    def test_plane_covers_the_scan(self):
        scan = self.box()
        plane = PlaneSurface((10.0, 5.0, 15.0), (0.0, 1.0, 0.0), 2.0)
        q = plane.quad_cover(scan.v, along=(1.0, 0.0, 0.0))
        xs, zs = [p[0] for p in q], [p[2] for p in q]
        self.assertLess(min(xs), 0.0)
        self.assertGreater(max(xs), 20.0)
        self.assertLess(min(zs), 0.0)
        self.assertGreater(max(zs), 30.0)
        for p in q:
            self.assertAlmostEqual(p[1], 5.0, places=9)

    def test_tilted_plane_does_not_send_points_into_the_void(self):
        scan = self.box()
        lf = Lifter(scan)
        lf.set_frame("+Y")
        # A plane tilted 60 deg from the axis: a click far along X lands far below.
        n = (math.sin(math.radians(60)), math.cos(math.radians(60)), 0.0)
        lf.set_plane(PlaneSurface((10.0, 2.0, 15.0), n, 10.0))
        self.assertIsNotNone(lf.sample((11.0, 15.0)))
        # Above the scan (x = 19), the plane is 15 below the top, 9 past the box: off.
        self.assertIsNone(lf.sample((19.0, 15.0)))
        lo, hi = lf.plane.clip
        for p in lf.lift_all([(10.0, 15.0), (19.0, 15.0), (19.5, 15.0)]):
            self.assertGreaterEqual(p[1], lo[1])               # the neighbour's depth, not the void

    def test_plane_in_the_air_has_no_end(self):
        lf = Lifter(None)
        lf.set_plane(PlaneSurface((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 10.0))
        self.assertIsNone(lf.plane.clip)


class Fixes0290(unittest.TestCase):
    def test_middle_drag_back_to_the_same_cell_saves_nothing(self):
        s, scene = new_session()
        saved = []

        def begin(cid):
            return s.edit(cid, scene.created[int(cid[1:])])
        s.begin_edit = begin
        s.settings.auto_edit = False   # v0.37.0: these test the edit itself
        s.set_tool(TRACE)
        click(s, 100, 100); click(s, 200, 100)
        self.assertTrue(s.on_key(VALIDATE))
        update = scene.update
        scene.update = lambda cid, data: saved.append(cid) or update(cid, data)
        mdrag(s, 200, 100, 200 + 0.4 * SCALE, 100)           # 0.4 cm: grid sends it back
        self.assertIsNone(s.pending)
        self.assertEqual(saved, [])
        self.assertIn("not moved", s.message)
        mdrag(s, 200, 100, 200 + 2 * SCALE, 100)
        self.assertEqual(len(saved), 1)
        self.assertIn("Point moved", s.message)

    def test_closing_a_curve_says_so(self):
        s, _ = new_session()
        s.set_tool(CURVE)
        for x, y in ((100, 100), (200, 100), (200, 200), (100, 100)):
            click(s, x, y)
        self.assertTrue(s.pending.closed)
        self.assertIn("closed", s.message)


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------ Bevel Path droit et éditable
from plasma_dessin.core import bevel_path as bpm  # noqa: E402
from plasma_dessin.core.session import BEVEL_PATH, FILLET, _mid  # noqa: E402
from test_v0260_bevel_path import on_rounding, session as bp_session, slab, traced  # noqa: E402
from test_v0260_bevel_path import ev as bp_ev  # noqa: E402


def _line_gap(pts):
    """Largest distance of pts to the chord of their ends."""
    a, b = pts[0], pts[-1]
    ab = [b[k] - a[k] for k in range(3)]
    L = math.sqrt(sum(x * x for x in ab)) or 1.0
    worst = 0.0
    for p in pts:
        ap = [p[k] - a[k] for k in range(3)]
        c = (ap[1] * ab[2] - ap[2] * ab[1], ap[2] * ab[0] - ap[0] * ab[2], ap[0] * ab[1] - ap[1] * ab[0])
        worst = max(worst, math.sqrt(sum(x * x for x in c)) / L)
    return worst


class BevelPathStraight(unittest.TestCase):
    def test_slab_is_four_runs_and_four_turns(self):
        bp = traced()
        nb = bpm.straighten(bp)
        self.assertIsNotNone(nb.force)
        self.assertEqual(len(nb.force["corners"]), 4)
        self.assertEqual(bpm.counts(nb), (4, 4))
        for r in nb.force["radii"]:
            # the centre line of the rounding: face corner 4 + about R sin 45 out of it
            self.assertAlmostEqual(r, 4.0 + 1.5 * math.sqrt(0.5), delta=0.6)
        n = len(nb.stations)
        for i0, i1, kind in nb.pieces:
            if kind != "line":
                continue
            for side in ("a", "b"):
                pts = [getattr(nb.stations[i % n], side) for i in range(i0, i1 + 1)]
                self.assertLess(_line_gap(pts), 1e-6)       # exactly straight
        # still on the rounding: both edges near the true one
        worst = max(abs(on_rounding(getattr(s, side))) for s in nb.stations for side in ("a", "b"))
        self.assertLess(worst, 0.25)
        # and its strip is all quads
        v, f, info = bpm.strip(slab(), nb, rounding=4)
        self.assertTrue(f)
        self.assertTrue(all(len(q) == 4 for q in f))

    def test_edge_moved_in_stays_on_the_face_in_the_turns(self):
        # v0.32.1 (PC test of 0.32.0): the face edge slid 1 in on every run, its
        # turns stay on the face (z = 8), not under it
        import copy
        from plasma_dessin.core.session import Session as _S
        nb = bpm.straighten(traced())
        f2 = copy.deepcopy(nb.force)
        for sec in f2["sections"]:
            side = "a" if abs(sec["na"][1]) > abs(sec["nb"][1]) and False else None
            # the face edge: its normal points to +Z once in 3D; pick the side whose
            # stations lie on z ~ 8
            st0 = nb.stations[0]
            side = "a" if abs(st0.a[2] - 8.0) < abs(st0.b[2] - 8.0) else "b"
            t = _S._edge_slide(sec, side)
            sec[side] = [sec[side][0] + t[0], sec[side][1] + t[1]]
        moved = bpm.rebuild(f2)
        worst = max(abs(getattr(st, side)[2] - 8.0) for st in moved.stations)
        self.assertLess(worst, 0.1)
        # v0.32.2: its strip is not under the slab (rows pushed out where the
        # wider arc cuts into the rounding)
        v, f, info = bpm.strip(slab(), moved, rounding=4)
        deep = 0.0
        for q in v:
            h = slab().ray_hit((q[0], q[1], 60.0), (0.0, 0.0, -1.0))
            if h is not None and abs(q[0]) < 14.0 and abs(q[1]) < 19.0:
                deep = max(deep, h[0][2] - q[2])
        self.assertLess(deep, 0.05)

    def test_round_all_along_is_kept_as_read(self):
        bp = traced()
        part = bpm.trim(bp, bp.stations[0].c, bp.stations[3].c)
        self.assertIs(bpm.straighten(part), part)


class _Scene:
    def __init__(self, lf):
        self.lifter = lf
        self.created = []
        self.updated = []

    def snap_points(self):
        from plasma_dessin.core.session import SnapPoint
        return [SnapPoint("c%d" % i, k, tuple(p)) for i, d in enumerate(self.created)
                for k, p in enumerate(d["points"])]

    def create(self, data):
        self.created.append(data)
        return "c%d" % (len(self.created) - 1)

    def update(self, cid, data):
        self.created[int(cid[1:])] = data
        self.updated.append(cid)
        return cid


def bevel_session():
    s = bp_session()
    s.scene = _Scene(s.scene.lifter)
    s.begin_edit = lambda cid: s.edit(cid, s.scene.created[int(cid[1:])])
    s.settings.auto_edit = False   # v0.37.0: these test the edit itself
    s.on_move(bp_ev(15.9, 0.0))
    s.on_press(bp_ev(15.9, 0.0))
    s.on_release(bp_ev(15.9, 0.0))
    return s


class BevelPathEdit(unittest.TestCase):
    def test_edit_moves_a_force_point_and_rebuilds(self):
        s = bevel_session()
        self.assertEqual(len(s.scene.created), 1, s.message)
        self.assertIn("4 straight runs, 4 turns", s.message)
        data = s.scene.created[0]
        self.assertTrue(s.edit("c0", data))
        p = s.pending
        self.assertEqual(len(p.points), 4)
        self.assertTrue(p.closed)
        self.assertEqual(len(p.fillets), 4)
        # move the top right corner 3 up, round it more
        j = max(range(4), key=lambda k: p.points[k][0] + p.points[k][1])
        p.points[j] = (p.points[j][0], p.points[j][1] + 3.0)
        p.fillets[j] = 6.0
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(s.scene.updated, ["c0"])
        self.assertIn("Bevel Path modified", s.message)
        new = s.scene.created[0]["bevel_path"]
        self.assertAlmostEqual(max(c[1] for c in new["force"]["corners"]),
                               max(c[1] for c in data["bevel_path"]["force"]["corners"]) + 3.0, places=6)
        self.assertAlmostEqual(new["force"]["radii"][j], 6.0, places=6)
        self.assertIsNone(s.pending)
        self.assertEqual(s.tool, BEVEL_PATH)

    def test_middle_drag_on_a_force_point_saves(self):
        s = bevel_session()
        data = s.scene.created[0]
        c = data["points"][0]
        sx, sy = c[0] * 20.0, c[1] * 20.0
        mdrag(s, sx, sy, sx + 40.0, sy)     # 2 units right (grid off by the slab session? 1 cm grid: lands on a node)
        self.assertEqual(s.scene.updated, ["c0"], s.message)
        moved = s.scene.created[0]["bevel_path"]["force"]["corners"][0]
        self.assertGreater(moved[0], data["bevel_path"]["force"]["corners"][0][0] + 1.0)

    def test_bevel_point_sets_a_corner_radius(self):
        s = bevel_session()
        data = s.scene.created[0]
        s.set_tool(FILLET)
        c = data["points"][1]
        s.on_move(bp_ev(c[0], c[1]))
        s.on_press(bp_ev(c[0], c[1]))
        for k in range(1, 6):
            s.on_move(bp_ev(c[0] - 0.4 * k, c[1] - 0.4 * k))
        s.on_release(bp_ev(c[0] - 2.0, c[1] - 2.0))
        self.assertEqual(s.scene.updated, ["c0"], s.message)
        self.assertNotAlmostEqual(s.scene.created[0]["bevel_path"]["force"]["radii"][1],
                                  data["bevel_path"]["force"]["radii"][1], places=3)

    def test_old_bevel_path_says_click_again(self):
        s = bevel_session()
        data = json.loads(json.dumps(s.scene.created[0]))
        del data["bevel_path"]["force"]
        self.assertFalse(s.edit("c0", data))
        self.assertIn("before 0.30", s.message)


class Fixes0300(unittest.TestCase):
    """v0.30.1, from the PC test of 0.30.0."""

    def test_cursor_beside_the_scan_still_points(self):
        from plasma_dessin.core.surface import mouse_ground
        lf = Lifter(prism([(0, 0), (20, 0), (20, 30), (0, 30)]))
        lf.set_frame("+Y")
        miss = mouse_ground(lf, (21.0, 50.0, 31.0), (0.0, -1.0, 0.0), None)
        self.assertEqual(miss, (21.0, 31.0))                 # beside the box: kept
        self.assertIsNone(mouse_ground(lf, (60.0, 50.0, 15.0), (0.0, -1.0, 0.0), None))   # far: no

    def test_edit_without_change_saves_nothing(self):
        s = bevel_session()
        self.assertTrue(s.edit("c0", s.scene.created[0]))
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(s.scene.updated, [])
        self.assertIn("unchanged", s.message)
        self.assertTrue(s.scene.created[0]["closed"])

    def test_circle_second_click_says_ready(self):
        s, _ = new_session()
        s.set_tool(CIRCLE)
        click(s, 100, 100)
        click(s, 160, 100)
        self.assertIn("Circle ready", s.message)


class FlyingPoints0302(unittest.TestCase):
    def test_a_stroke_beside_the_scan_stays_at_its_depth(self):
        lf = Lifter(prism([(0, 0), (20, 0), (20, 30), (0, 30)]))   # y 0..h
        lf.set_frame("+Y")
        h = lf.scan.hi[1]
        for p in lf.lift_all([(-3.0, 5.0), (-4.0, 6.0)]):            # nothing under them
            self.assertAlmostEqual(p[1], 0.5 * h, places=9)            # not on the floor y = 0
        self.assertAlmostEqual(lf.to3d((-3.0, 5.0))[1], 0.5 * h, places=9)

    def test_points_of_another_side_are_not_shown_in_the_air(self):
        import faux_maya  # noqa: F401 - maya modules for scene.py
        from plasma_dessin.maya_tool import scene as scene_mod
        lf = Lifter(prism([(0, 0), (20, 0), (20, 30), (0, 30)]), offset=0.1)   # x 0..20, z 0..30, y 0..h
        lf.set_frame("+X")
        stub = type("S", (), {"lifter": lf})()
        seen = scene_mod.MayaScene._seen_here
        # a ground curve far away: none of its points
        keep = seen(stub, {"type": "curve", "points": [[-100.0, 5.0]]})
        self.assertFalse(keep((5.0, 0.0)))
        # a drawing of the Top side: its point on the top edge (x = 20) is seen from +X, one in the middle is not
        h = lf.scan.hi[1]
        data = {"type": "trace", "surface": {"axis": "+Y", "points3d": [[20.1, h - 0.1, 10.0], [15.0, h + 0.1, 20.0]]}}
        keep = seen(stub, data)
        self.assertTrue(keep(lf.to2d((20.1, h - 0.1, 10.0))))
        self.assertFalse(keep(lf.to2d((15.0, h + 0.1, 20.0))))
        # same side: everything
        self.assertIsNone(seen(stub, {"type": "trace", "surface": {"axis": "+X", "points3d": []}}))

    def test_only_snaps_near_the_cursor_are_drawn(self):
        s, _ = new_session()
        s.set_tool(TRACE)
        click(s, 100, 100); click(s, 200, 100); click(s, 200, 300)
        s.on_key(VALIDATE)
        s.on_move(ev(105, 100))
        pts = s.overlay().scene_points
        self.assertIn((100 / SCALE, 100 / SCALE), [tuple(q) for q in pts])
        self.assertNotIn((200 / SCALE, 300 / SCALE), [tuple(q) for q in pts])   # 10 cm away

    def test_no_snaps_shown_when_the_cursor_leaves_the_scan(self):
        s, _ = new_session()
        s.set_tool(TRACE)
        click(s, 100, 100); click(s, 200, 100)
        s.on_key(VALIDATE)
        s.on_move(ev(105, 100))
        self.assertTrue(s.overlay().scene_points)
        s.on_move(ev(105, 100, world=False))               # off the support
        self.assertEqual(s.overlay().scene_points, [])


class BevelPathHandles0310(unittest.TestCase):
    """v0.31.0 (Romain, 16 h 20): cuts, flat lines and radii edited with handles in the view."""

    def edit(self):
        s = bevel_session()
        self.assertTrue(s.edit("c0", s.scene.created[0]))
        return s

    def handle(self, s, kind, *rest):
        for ref, pos in s.pending.grab_points():
            if isinstance(ref, tuple) and ref[0] == kind and ref[1:] == rest:
                return pos
        self.fail("no handle %s %s" % (kind, rest))

    def drag(self, s, a, b):
        s.on_move(bp_ev(*a)); s.on_press(bp_ev(*a))
        for k in range(1, 6):
            s.on_move(bp_ev(a[0] + (b[0] - a[0]) * k / 5.0, a[1] + (b[1] - a[1]) * k / 5.0))
        s.on_release(bp_ev(*b))

    def test_handles_are_there(self):
        s = self.edit()
        refs = [r for r, _p in s.pending.grab_points() if isinstance(r, tuple)]
        self.assertEqual(sum(1 for r in refs if r[0] == "cut"), 8)       # 4 turns x start / end
        self.assertEqual(sum(1 for r in refs if r[0] == "edge"), 8)      # 4 runs x 2 edges
        ov = s.overlay()
        self.assertTrue(ov.bevel3d)
        self.assertEqual({k for _l, k in ov.bevel3d}, {"line", "turn", "cut"})

    def test_sliding_a_cut_sets_the_radius(self):
        s = self.edit()
        r0 = s.pending.fillets[1]
        a = self.handle(s, "cut", 1, 0)
        P = s.pending.points[1]
        b = (a[0] + (P[0] - a[0]) * 0.5, a[1] + (P[1] - a[1]) * 0.5)    # halfway to the corner
        self.drag(s, a, b)
        self.assertAlmostEqual(s.pending.fillets[1], 0.5 * r0, delta=0.05 * r0)
        self.assertIn("turn radius", s.message)
        self.assertTrue(s.on_key(VALIDATE))
        self.assertAlmostEqual(s.scene.created[0]["bevel_path"]["force"]["radii"][1], 0.5 * r0, delta=0.05 * r0)

    def test_moving_a_flat_line_moves_that_edge(self):
        s = self.edit()
        secs0 = json.loads(json.dumps(s.pending.bevel_edit["sections"]))
        # v0.32.0: the edge on the front face (b here) slides along that face
        a = self.handle(s, "edge", 0, "b")
        c = _mid(s.pending.points[0], s.pending.points[1])
        b = (a[0] + (c[0] - a[0]) * 0.5, a[1] + (c[1] - a[1]) * 0.5)    # inward, wider rounding

        def depth(sec_):
            a3, b3, d, x, up, to2 = s._bevel_frame3(s.pending, 0)
            mid = bpm._mul(bpm._add(a3, b3), 0.5)
            return bpm._add(mid, bpm._add(bpm._mul(x, sec_["b"][0]), bpm._mul(up, sec_["b"][1])))[2]
        z0 = depth(secs0[0])
        self.drag(s, a, b)
        secs = s.pending.bevel_edit["sections"]
        self.assertNotEqual(secs[0]["b"], secs0[0]["b"])
        self.assertAlmostEqual(depth(secs[0]), z0, delta=0.08)             # still on the face (read normal)
        self.assertEqual(secs[1]["b"], secs0[1]["b"])                    # other runs untouched
        self.assertEqual(secs[0]["a"], secs0[0]["a"])
        self.assertTrue(s.on_key(VALIDATE))
        self.assertEqual(s.scene.updated, ["c0"])
        self.assertEqual(s.scene.created[0]["bevel_path"]["force"]["sections"][0]["b"], secs[0]["b"])

    def test_edge_seen_end_on_says_so(self):
        s = self.edit()
        secs0 = json.loads(json.dumps(s.pending.bevel_edit["sections"]))
        a = self.handle(s, "edge", 0, "a")                             # the flank, seen end-on from the front
        self.drag(s, a, (a[0] + 0.5, a[1] + 0.5))
        self.assertEqual(s.pending.bevel_edit["sections"][0]["a"], secs0[0]["a"])
        self.assertIn("end-on", s.message)

    def test_shift_moves_every_run(self):
        s = self.edit()
        secs0 = json.loads(json.dumps(s.pending.bevel_edit["sections"]))
        a = self.handle(s, "edge", 0, "b")
        b = (a[0] + 0.3, a[1] + 0.3)
        s.on_move(bp_ev(*a)); s.on_press(bp_ev(*a))
        ev2 = bp_ev(*b)
        ev2.shift = True
        s.on_move(bp_ev(a[0] + 0.1, a[1] + 0.1)); s.on_move(ev2)
        s.on_release(bp_ev(*b))
        secs = s.pending.bevel_edit["sections"]
        moved = sum(1 for i in range(len(secs)) if secs[i]["b"] != secs0[i]["b"])
        self.assertEqual(moved, len(secs))

    def test_corners_move_off_the_grid(self):
        s = self.edit()
        s.settings.grid_snap = True
        P = s.pending.points[0]
        self.drag(s, P, (P[0] + 0.37, P[1] + 0.21))
        self.assertAlmostEqual(s.pending.points[0][0], P[0] + 0.37, places=6)
