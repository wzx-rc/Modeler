"""v0.41.5 (Romain, 7 déc 2026 14 h 46, tête d'ork : « la ligne entre 2 points
vrille quand je bouge le curseur [...] il ne devrait rien y avoir d'autre qu'une
interpolation entre les points », « un très léger glissé ça fait un petit
bézier, il faut que ça fasse un Linear », « simplifier le calcul et rendre plus
robuste le Pen Draw »).

WZX Retopo lays the line between two force points as an interpolation: the
drawn curve, a straight depth from one point to the other, and one smooth bow
taken from the scan. Tested here on a rough ball with a pit (the reading of his
scene, essais_maya/tete_traits_live/etat_maya_scan_1448.json, needs the 258 MB
scan: replayed by hand, 18 kinks over 20 deg before, none after)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from plasma_dessin.core import surface  # noqa: E402
from plasma_dessin.core.session import CURVE, Pending  # noqa: E402
from plasma_dessin.core.surface import Frame  # noqa: E402
from tests.test_v0390_curve_modes import curve  # noqa: E402
from tests.test_core import SCALE  # noqa: E402

R = 10.0
PIT = (0.35, 0.10)          # direction of the pit from the top (x, z), and its size below


def rough(n=96, m=192, grain=0.18, pit=3.0):
    """A ball seen from above (+Y) with a grain of `grain` cm and a pit `pit` cm
    deep and 1.2 cm wide beside the top."""
    v, t = [], []
    c = (PIT[0] * R, PIT[1] * R)
    for i in range(n + 1):
        th = math.pi * i / n
        for j in range(m):
            ph = 2 * math.pi * j / m
            r = R + grain * math.sin(23.0 * th + 1.3) * math.sin(17.0 * ph + 0.4)
            x, y, z = r * math.sin(th) * math.cos(ph), r * math.cos(th), r * math.sin(th) * math.sin(ph)
            d = math.hypot(x - c[0], z - c[1])
            if y > 0 and d < 1.2:
                y -= pit * (1.0 - (d / 1.2) ** 2)
            v.append((x, y, z))
    for i in range(n):
        for j in range(m):
            a, b = i * m + j, i * m + (j + 1) % m
            t += [(a, a + m, b), (b, a + m, b + m)]
    return surface.TriangleSurface(v, t, cells=64)


def angle(a, b, c):
    u = [b[i] - a[i] for i in range(len(a))]
    w = [c[i] - b[i] for i in range(len(a))]
    cs = sum(x * y for x, y in zip(u, w)) / max(1e-12, math.hypot(*u) * math.hypot(*w))
    return math.degrees(math.acos(max(-1.0, min(1.0, cs))))


class Reads:
    """Counts the readings of the scan."""

    def __init__(self, surf):
        self.surf, self.n = surf, 0
        self.lo, self.hi, self.size = surf.lo, surf.hi, surf.size

    def lift(self, frame, u, v):
        self.n += 1
        return self.surf.lift(frame, u, v)


SURF = None


def lifter(follow=True):
    global SURF
    if SURF is None:
        SURF = rough()
    reads = Reads(SURF)
    lf = surface.Lifter(reads, offset=0.3, name="rough", frame=Frame("+Y"))
    lf.follow_scan = follow
    return lf, reads


FORCE = [(-4.0, -3.0), (0.5, -2.5), (6.0, 1.0), (2.0, 5.0)]     # the second span crosses the pit's side


def pen(lf, tangents, points=FORCE):
    for q in points:
        hit = lf.sample(q)
        lf.remember(q, hit[0], hit[1])
    p = Pending(CURVE, list(points), segments=6, mode="pen")
    p.tangents = dict(tangents)
    return p.polyline()[0]


TANGENTS = {0: (0.0, 0.0), 1: (2.0, 0.6), 2: (1.0, 2.0), 3: (-2.5, 1.0)}


class PureLine(unittest.TestCase):
    def test_no_kink_on_a_rough_scan(self):
        lf, _ = lifter()
        pol = pen(lf, TANGENTS)
        line = lf.drape(pol, False)
        at = set(line.at)
        worst = max(angle(line[i - 1], line[i], line[i + 1]) for i in range(1, len(line) - 1) if i not in at)
        self.assertLess(worst, 6.0)
        # the line pressed on the scan point by point (before) kinks on the grain
        old, _ = lifter(follow=False)
        pressed = old.lift_all([lf.frame.to2d(q) for q in line], near=False)
        self.assertGreater(max(angle(pressed[i - 1], pressed[i], pressed[i + 1])
                               for i in range(1, len(pressed) - 1)), 3 * worst)

    def test_force_points_stay_on_the_scan(self):
        lf, _ = lifter()
        pol = pen(lf, TANGENTS)
        line = lf.drape(pol, False)
        for q in FORCE:
            p3, n = lf.anchor(q)
            i = line.at[pol.index(q)]
            self.assertLess(math.dist(line[i], tuple(p3[k] + n[k] * 0.3 for k in range(3))), 1e-9)

    def test_steps_over_a_pit(self):
        lf, _ = lifter()
        a, b = (PIT[0] * R - 3.0, PIT[1] * R), (PIT[0] * R + 3.0, PIT[1] * R)      # straight across the pit
        pol = pen(lf, {0: (0.0, 0.0), 1: (0.0, 0.0)}, [a, b])
        line = lf.drape(pol, False)
        c = (PIT[0] * R, PIT[1] * R)
        over = min(line, key=lambda q: math.hypot(q[0] - c[0], q[2] - c[1]))
        ball = math.sqrt(R * R - c[0] ** 2 - c[1] ** 2)
        self.assertLess(lf.sample(c)[0][1], ball - 2.5)           # the pit is there
        self.assertGreater(over[1], ball - 0.2)                   # the line passes at the ball's level
        self.assertLess(over[1], ball + 0.3 + 0.18 + 0.3)

    def test_follows_the_round_of_the_scan(self):
        lf, _ = lifter()
        pol = pen(lf, {0: (0.0, 0.0), 1: (0.0, 0.0)}, [(-6.0, -4.0), (-1.0, -7.0)])
        line = lf.drape(pol, False)
        h = [math.hypot(*q) - R for q in line]
        self.assertGreater(min(h), 0.0)          # never under the ball
        self.assertLess(max(h), 0.3 + 2 * 0.18 + 0.15)

    def test_a_moving_handle_does_not_shake_the_line(self):
        lf, _ = lifter()
        prev, worst = None, 0.0
        for k in range(120):
            a = 2 * math.pi * k / 120.0
            t = dict(TANGENTS)
            t[3] = (TANGENTS[3][0] + 1.2 * math.cos(a), TANGENTS[3][1] + 1.2 * math.sin(a))
            pol = pen(lf, t)
            line = lf.drape_preview(pol, False, moving=True)
            pts = [line[i] for i in line.at]
            if prev is not None:
                drawn = max(math.dist(x, y) for x, y in zip(prev[1], pol))
                worst = max(worst, max(math.dist(x, y) for x, y in zip(prev[0], pts)) / drawn)
            prev = (pts, pol)
        self.assertLess(worst, 2.5)              # the line moves as the drawn curve does

    def test_the_gesture_shows_the_line_that_is_kept(self):
        lf, _ = lifter()
        pol = pen(lf, TANGENTS)
        moving = lf.drape_preview(pol, False, moving=True)
        still = lf.drape_preview(pol, False, moving=False)
        for i, j in zip(moving.at, still.at):
            self.assertLess(math.dist(moving[i], still[j]), 1e-9)

    def test_only_the_span_that_changes_is_read(self):
        lf, reads = lifter()
        pol = pen(lf, TANGENTS)
        lf.drape_preview(pol, False, moving=True)
        reads.n = 0
        t = dict(TANGENTS)
        t[3] = (-2.0, 1.4)                        # the handle of the last point
        lf.drape_preview(pen(lf, t), False, moving=True)
        self.assertLessEqual(reads.n, lf.BOW_SAMPLES)
        reads.n = 0
        lf.drape_preview(pen(lf, t), False, moving=False)
        self.assertEqual(reads.n, 0)

    def test_a_point_with_its_own_offset(self):
        lf, _ = lifter()
        pol = pen(lf, TANGENTS)
        lf.set_rise(lambda q: 1.0 if tuple(q) == FORCE[1] else 0.0, key=1)
        line = lf.drape(pol, False)
        p3, n = lf.anchor(FORCE[1])
        i = line.at[pol.index(FORCE[1])]
        self.assertLess(math.dist(line[i], tuple(p3[k] + n[k] * 1.3 for k in range(3))), 1e-9)
        # its neighbours are not pulled under: the offset fades from point to point
        j = line.at[pol.index(FORCE[1]) + 1]
        self.assertGreater(line[j][1], lf.sample(pol[pol.index(FORCE[1]) + 1])[0][1] + 0.5)


def w(x, y):
    return (x / SCALE, y / SCALE)


class SlightDrag(unittest.TestCase):
    def press_drag(self, s, x, y, moves):
        from tests.test_v0390_curve_modes import ev
        s.on_move(ev(x, y))
        s.on_press(ev(x, y))
        for dx, dy in moves:
            s.on_move(ev(x + dx, y + dy))
        s.on_release(ev(x + moves[-1][0], y + moves[-1][1]))

    def test_slight_drag_is_a_corner(self):
        s, _ = curve("pen")
        self.press_drag(s, 40, 40, [(0, 0)])
        self.press_drag(s, 200, 40, [(3, 1), (7, 2), (11, 4)])          # the hand slipped 12 px
        self.press_drag(s, 200, 200, [(0, 0)])
        p = s.pending
        self.assertEqual(p.tangents[1], (0.0, 0.0))
        self.assertEqual(tuple(p.points[1]), w(200, 40))
        line = p.polyline()[0]
        i = line.index(w(200, 40))
        self.assertAlmostEqual(angle(line[i - 1], line[i], line[i + 1]), 90.0, delta=1e-6)

    def test_real_drag_is_a_handle(self):
        s, _ = curve("pen")
        self.press_drag(s, 40, 40, [(0, 0)])
        self.press_drag(s, 200, 40, [(10, 0), (25, 0), (40, 0)])
        self.assertEqual(s.pending.tangents[1], (40.0 / SCALE, 0.0))

    def test_back_beside_the_press_is_a_corner(self):
        s, _ = curve("pen")
        self.press_drag(s, 40, 40, [(0, 0)])
        self.press_drag(s, 200, 40, [(30, 0), (50, 10), (20, 5), (6, 2)])
        self.assertEqual(s.pending.tangents[1], (0.0, 0.0))

    def test_other_modes_keep_their_drag(self):
        s, _ = curve("points")
        self.press_drag(s, 40, 40, [(0, 0)])
        self.press_drag(s, 200, 40, [(3, 1), (7, 2), (11, 4)])
        self.assertNotEqual(s.pending.tangents.get(1, (0.0, 0.0)), (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
