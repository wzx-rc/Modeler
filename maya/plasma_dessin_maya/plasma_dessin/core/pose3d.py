"""v0.38.0: lines laid on the scan in 3D, stable between their points.

Romain, 6 déc 2026 21 h 46 (head of the ork, perspective view): « Tout les tracé
sont totalement trop perturbé par le scan, il faut trouver un moyen de
totalement supprimer les interferrance [...] Globalement entre deux point le
trait doit rester stable, il ne doit pas chercher à faire des formes
extrement et bizarre, les tracé devront rester fluide et evident [...]
Reprend tout de zero niveau detection ».

Before, every point of a line was dropped onto the scan along the axis of the
side (+Z...): in perspective, or on a face nearly parallel to that axis, a
point fell on whatever was in front (a tooth, the other face of an edge), so
the line jumped from one to the other (hooks, zigzags), and a line could never
go round to the other side of the model.

Now:
- a point clicked keeps the place it was clicked on the scan (its anchor: 3D
  point and normal), front or back;
- between two anchors the line starts as the plain 3D segment (or the curve
  of the drawing) between them, and is pressed onto the scan along the local
  normal (the anchors' normals blended): two short rays per sample, the
  nearest hit kept;
- that height is cleaned (holes filled, single spikes removed) and smoothed
  over a good part of the span, the anchors staying exact: the line follows
  the big shape of the scan, never its small bumps, cracks or the teeth
  behind; it may not sink more than `sink` under the scan (it bridges dips).
"""
import math


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _len(a):
    return math.sqrt(_dot(a, a))


def _unit(a, fallback=(0.0, 1.0, 0.0)):
    n = _len(a)
    return fallback if n < 1e-12 else (a[0] / n, a[1] / n, a[2] / n)


def offset_vector(sv, nv, offset):
    """The offset of a point on the scan: along the line of sight sv where the
    scan faces the eye (the line stays where it is seen), along the normal nv
    where it does not. v0.41.0 (drawing in 3D, a line going round a shape):
    on the far side, the line of sight went into the scan; between, a blend.
    The part along the normal is always `offset`."""
    c = _dot(sv, nv)
    s = min(1.0, max(0.0, (c - 0.2) / 0.4))
    s = s * s * (3.0 - 2.0 * s)
    d = _unit(_lerp(nv, sv, s), nv)
    return _mul(d, offset / max(_dot(d, nv), 0.35))


def _lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def short_hit(surface, origin, direction, reach):
    """Distance along direction (unit) to the scan within reach, or None."""
    near = getattr(surface, "ray_hit_near", None)
    if near is not None:
        hit = near(origin, direction, reach)
    else:
        fn = getattr(surface, "ray_hit", None) or getattr(surface, "ray", None)
        hit = fn(origin, direction) if fn is not None else None
    if hit is None:
        return None
    p = hit[0] if isinstance(hit[0], (tuple, list)) else hit
    t = _dot(_sub(p, origin), direction)
    if t < -1e-9 or t > reach:
        return None
    return t


def height(surface, x, n, reach, front=False):
    """Signed distance from x to the scan along n (outward +), the nearer of
    the two rays, or None when the scan is farther than reach both ways.
    front: the hit along n (toward the eye) wins whenever there is one: the
    line never stays hidden under the scan."""
    up = short_hit(surface, x, n, reach)
    if front and up is not None:
        return up
    down = short_hit(surface, x, _mul(n, -1.0), reach)
    if up is None and down is None:
        return None
    if down is None or (up is not None and up < down):
        return up
    return -down


def _fill(vals):
    """None gaps filled by linear interpolation (ends: the nearest value; all
    None: zeros)."""
    n = len(vals)
    known = [i for i, v in enumerate(vals) if v is not None]
    if not known:
        return [0.0] * n
    out = list(vals)
    for i in range(n):
        if out[i] is not None:
            continue
        a = max((k for k in known if k < i), default=None)
        b = min((k for k in known if k > i), default=None)
        if a is None:
            out[i] = vals[b]
        elif b is None:
            out[i] = vals[a]
        else:
            t = (i - a) / float(b - a)
            out[i] = vals[a] + (vals[b] - vals[a]) * t
    return out


def _median(vals, half=2):
    n = len(vals)
    out = list(vals)
    for i in range(half, n - half):
        w = sorted(vals[i - half:i + half + 1])
        out[i] = w[half]
    return out


def _gauss(vals, sigma, pin=True):
    """Gaussian smoothing (sigma in samples); pin: both ends kept."""
    n = len(vals)
    if n < 3 or sigma < 0.5:
        return list(vals)
    r = int(min(3.0 * sigma, n))
    ker = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-r, r + 1)]
    out = []
    for i in range(n):
        s = w = 0.0
        for k in range(-r, r + 1):
            j = i + k
            if j < 0:
                j = -j                   # mirrored at the ends
            elif j >= n:
                j = 2 * (n - 1) - j
            if 0 <= j < n:
                s += ker[k + r] * vals[j]
                w += ker[k + r]
        out.append(s / w if w > 0 else vals[i])
    if pin:
        a, b = vals[0] - out[0], vals[-1] - out[-1]
        out = [o + a + (b - a) * (i / float(n - 1)) for i, o in enumerate(out)]
    return out


def press_span(surface, base, normals, smooth=0.15, sink=0.05, reach=None, front=False, far_reach=None):
    """Heights (along normals) that lay base (3D samples, its ends ON the scan)
    on the scan, smooth. Returns the list of heights, 0 at both ends."""
    n = len(base)
    if n <= 2:
        return [0.0] * n
    length = sum(_len(_sub(base[i + 1], base[i])) for i in range(n - 1))
    step = length / float(n - 1)
    # a rounded edge between two clicks bulges up to ~0.6 x the span toward
    # the eye; farther is something else (a tooth in front)
    reach = reach or max(4.0 * step, (0.75 if front else 0.35) * length)
    size = getattr(surface, "size", None)
    if size:
        # v0.38.4: a long span (a closed curve laid from one point) never looks
        # farther than 8 % of the scan: it found the rivets and the slit in front
        reach = min(reach, max(4.0 * step, 0.08 * size))
    raw = [0.0] + [height(surface, base[i], normals[i], reach, front) for i in range(1, n - 1)] + [0.0]
    if front:
        # v0.38.1 (PC test of 0.38.0, view grazing the face: 15 points of 109
        # up to 3 cm behind the scan): a sample with nothing in front within
        # reach looks farther toward the eye before going back
        for i in range(1, n - 1):
            if raw[i] is None or raw[i] < 0:
                far = short_hit(surface, base[i], normals[i], far_reach or 3.0 * reach)
                if far is not None:
                    raw[i] = far
    h = _fill(raw)
    h = _median(h)
    sigma = max(1.5, smooth * (n - 1))
    s = _gauss(h, sigma)
    # never sunk more than `sink` under the scan: the line bridges dips and
    # stays visible; a few light passes keep it fluid
    for _ in range(3):
        s = [max(a, b - sink) for a, b in zip(s, h)]
        s = _gauss(s, max(1.0, sigma / 3.0))
    if front:
        # v0.38.1: seen from the eye, the line never goes behind the scan by more
        # than sink: only single-sample spikes are let through (median of 3)
        h3 = _median(_fill(raw), 1)
        for _ in range(2):
            s = [max(a, b - sink) for a, b in zip(s, h3)]
            s = _gauss(s, 1.0)
        s = [max(a, b - sink) for a, b in zip(s, h3)]
    else:
        s = [max(a, b - sink) for a, b in zip(s, h)]
    s[0], s[-1] = 0.0, 0.0
    return s


def lay(surface, anchors, step, offset=0.0, closed=False, smooth=0.15, sink=None, base=None, normals=None,
        view=None):
    """3D line on the scan through anchors [(point, normal) or None per point
    of `base`]. base: [3D point] of the drawing's line (its own points and, for
    curves, the points between); an entry of anchors that is not None is ON
    the scan and stays exact. Returns the dense 3D line, offset along the
    normals.

    view: (eye, direction, ortho) of the camera the line is drawn in. Given,
    the line is pressed along the line of sight (toward the eye): it stays
    exactly where it is drawn on the screen (straight between two clicks of a
    polyline) and only its depth follows the scan, smoothed. Without it (no
    camera known), it is pressed along the blended normals."""
    pts = list(base)
    m = len(pts)
    if m < 2:
        return [_add(a[0], _mul(a[1], offset)) for a in anchors if a is not None]
    if closed:
        pts = pts + [pts[0]]
        anchors = list(anchors) + [anchors[0]]
        if normals is not None:
            normals = list(normals) + [normals[0]]
    # normals: the anchors' (or the guides' given in `normals`), blended
    # along the line (by length)
    guides = [a if a is not None else (normals[i] if normals is not None else None)
              for i, a in enumerate(anchors)]
    acc = [0.0]
    for i in range(1, len(pts)):
        acc.append(acc[-1] + _len(_sub(pts[i], pts[i - 1])))
    known = [i for i, a in enumerate(guides) if a is not None]
    nrm = []
    for i in range(len(pts)):
        if guides[i] is not None:
            nrm.append(_unit(guides[i][1]))
            continue
        a = max((k for k in known if k < i), default=None)
        b = min((k for k in known if k > i), default=None)
        if a is None and b is None:
            nrm.append((0.0, 1.0, 0.0))
        elif a is None or b is None:
            nrm.append(_unit(guides[a if b is None else b][1]))
        else:
            t = (acc[i] - acc[a]) / max(acc[b] - acc[a], 1e-12)
            nrm.append(_unit(_lerp(guides[a][1], guides[b][1], t)))
    # dense samples, every `step`, the points of the line kept
    dense, dn, fixed = [], [], []
    at = []         # v0.39.4: index in the dense line of each point of base
    for i in range(len(pts) - 1):
        at.append(len(dense))
        a, b = pts[i], pts[i + 1]
        k = max(1, int(math.ceil(_len(_sub(b, a)) / max(step, 1e-9))))
        k = min(k, 400)
        for j in range(k):
            t = j / float(k)
            dense.append(_lerp(a, b, t))
            dn.append(_unit(_lerp(nrm[i], nrm[i + 1], t)))
            fixed.append(j == 0 and anchors[i] is not None)
    dense.append(pts[-1])
    dn.append(nrm[-1])
    fixed.append(anchors[-1] is not None)
    nrm_dense = list(dn)
    if view is not None:
        eye, look, ortho = view
        back = _unit(_mul(look, -1.0))
        dn = [back if ortho else _unit(_sub(eye, p), back) for p in dense]
    if sink is None:
        sink = 0.5 * offset if offset > 0 else 0.02 * step
    # pressed span by span, between fixed samples
    heights = [0.0] * len(dense)
    marks = [i for i, f in enumerate(fixed) if f]
    if not marks or marks[0] != 0:
        marks = [0] + marks
    if marks[-1] != len(dense) - 1:
        marks.append(len(dense) - 1)
    for a, b in zip(marks, marks[1:]):
        if b - a < 2:
            continue
        hs = press_span(surface, dense[a:b + 1], dn[a:b + 1], smooth, sink, front=view is not None)
        # a free end (no anchor) takes its own height, not 0
        if not fixed[a]:
            h0 = height(surface, dense[a], dn[a], max(4.0 * step, 1.0)) or 0.0
            hs = [h + h0 * (1.0 - j / float(b - a)) for j, h in enumerate(hs)]
        if not fixed[b]:
            h1 = height(surface, dense[b], dn[b], max(4.0 * step, 1.0)) or 0.0
            hs = [h + h1 * (j / float(b - a)) for j, h in enumerate(hs)]
        heights[a:b + 1] = hs
    at = at[:m] if closed else at + [len(dense) - 1]
    if view is not None:
        # depth and offset along the sight line: the line stays exactly where
        # it is drawn on the screen, just in front of the scan, `offset` away
        # from it (measured along the normal)
        out = [_add(p, _mul(sv, h + offset / max(abs(_dot(sv, nv)), 0.35)))
               for p, sv, nv, h in zip(dense, dn, nrm_dense, heights)]
    else:
        out = [_add(p, _mul(nv, h + offset)) for p, nv, h in zip(dense, dn, heights)]
    if closed:
        out.pop()
    return Laid(out, at)


class Laid(list):
    """v0.39.4: the dense line laid, and `at`: the index in it of each point of
    the drawing (its vertices sit ON the line, not dropped along the axis:
    PC test of 0.39.3, Romain 6 h 39 « C'est quoi ces points toujours là ? »,
    the dots of the line beside it, and the Fill's contour off the line)."""

    def __init__(self, pts, at):
        super().__init__(pts)
        self.at = list(at)


def _cross3(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _hermite_bend(A, nA, B, nB, t):
    """Bend of the line between two points of the scan at t (0..1): the cubic
    leaving A and reaching B in the scan's tangent planes there, minus the
    straight chord. On a sphere: very close to the great circle."""
    C = _sub(B, A)
    L = _len(C)
    if L < 1e-12:
        return (0.0, 0.0, 0.0)
    ta = _sub(C, _mul(nA, _dot(C, nA)))
    tb = _sub(C, _mul(nB, _dot(C, nB)))
    ta = _mul(_unit(ta, C), L) if _len(ta) > 1e-12 else C
    tb = _mul(_unit(tb, C), L) if _len(tb) > 1e-12 else C
    t2, t3 = t * t, t * t * t
    h10 = t3 - 2 * t2 + t
    h11 = t3 - t2
    # H(t) - (A + t C) = h10 (ta - C) + h11 (tb - C)   (h00 + h01 = 1, h01 = 3t²-2t³)
    # exact: H = h00 A + h10 ta + h01 B + h11 tb ; chord = A + t C
    h01 = -2 * t3 + 3 * t2
    h00 = 1 - h01
    H = _add(_add(_mul(A, h00), _mul(ta, h10)), _add(_mul(B, h01), _mul(tb, h11)))
    return _sub(H, _add(A, _mul(C, t)))


def pure_line(surface, pts3, keys, step, offset=0.0, closed=False, view=None):
    """v0.39.5 (Romain, 7 déc 8 h 08: « Ce doit être une ligne logique entre 2
    points qui se sert du scan pour donner une curvature, sans vouloir
    précisément snap le scan [...] faire un trait pur »).

    pts3: the drawing's 3D line (flat); keys: {index: (point on the scan,
    normal)} (its corners). Between two keys the line is the flat line moved
    onto them, bent by the curvature of the scan at both ends (Hermite); no
    sample in between is snapped. It is only lifted, smoothly (one sine bump
    per span), where the scan would hide it. Returns Laid (.at = index of
    each point of pts3 in the dense line)."""
    n = len(pts3)
    ks = sorted(keys)
    if n < 2 or len(ks) < 2 or (not closed and (ks[0] != 0 or ks[-1] != n - 1)):
        return None
    pts = list(pts3) + ([pts3[0]] if closed else [])
    m = len(pts)
    key = dict(keys)
    if closed:
        key[m - 1] = key[0]
    ks = sorted(key)
    # dense samples, the points of the line kept
    dense, at = [], []
    for i in range(m - 1):
        at.append(len(dense))
        a, b = pts[i], pts[i + 1]
        k = min(400, max(1, int(math.ceil(_len(_sub(b, a)) / max(step, 1e-9)))))
        for j in range(k):
            dense.append(_lerp(a, b, j / float(k)))
    at.append(len(dense))
    dense.append(pts[-1])
    out = list(dense)
    nrm = [None] * len(dense)
    for ka, kb in zip(ks, ks[1:]):
        ia, ib = at[ka], at[kb]
        (A, nA), (B, nB) = key[ka], key[kb]
        A0, B0 = dense[ia], dense[ib]
        acc = [0.0]
        for j in range(ia + 1, ib + 1):
            acc.append(acc[-1] + _len(_sub(dense[j], dense[j - 1])))
        total = max(acc[-1], 1e-12)
        L = _len(_sub(B, A))
        reach = max(2.0 * step, 0.25 * L)
        bumps = []
        for j in range(ia, ib + 1):
            t = acc[j - ia] / total
            q = _add(dense[j], _lerp(_sub(A, A0), _sub(B, B0), t))
            q = _add(q, _hermite_bend(A, nA, B, nB, t))
            nv = _unit(_lerp(nA, nB, t), nA)
            out[j], nrm[j] = q, nv
            if 0 < j - ia < ib - ia:
                h = height(surface, q, nv, reach)
                if h is not None and h > 0:
                    bumps.append((j - ia, h))
        # the scan would hide the line: lifted by a smooth envelope just over
        # what hides it. v0.40.6 (PC reading of Romain's sphere, 7 déc 10 h 58: a
        # sine bump divided by sin(pi t) near the ends lifted the line 7 cm):
        # the envelope follows the need, smoothed, never under it
        if bumps:
            need = [0.0] * (ib - ia + 1)
            for j, h in bumps:
                need[j] = h
            sig = max(2.0, 0.12 * (ib - ia))
            env = _gauss(need, sig)
            for _ in range(4):
                env = [max(e, d) for e, d in zip(env, need)]
                env = _gauss(env, sig)
            env = [max(e, d, 0.0) for e, d in zip(env, need)]
            env[0] = env[-1] = 0.0
            cap = 0.3 * L
            for j in range(ia + 1, ib):
                out[j] = _add(out[j], _mul(nrm[j], min(env[j - ia], cap)))
    if view is not None:
        eye, look, ortho = view
    res = []
    for q, nv in zip(out, nrm):
        nv = nv or (0.0, 1.0, 0.0)
        if view is not None and offset:
            sv = _unit(_mul(look, -1.0)) if ortho else _unit(_sub(eye, q))
            res.append(_add(q, offset_vector(sv, nv, offset)))
        else:
            res.append(_add(q, _mul(nv, offset)))
    if closed:
        res.pop()
        at = at[:-1]
    return Laid(res, at)


def corner_keys(pts3, closed, turn_deg=25.0, ring=8):
    """Indices of the corners of a 3D line (and its ends when open); a round
    shape (circle: no corner) gets `ring` evenly spaced points."""
    n = len(pts3)
    out = []
    for i in range(n):
        if not closed and i in (0, n - 1):
            out.append(i)
            continue
        a, b, c = pts3[i - 1], pts3[i], pts3[(i + 1) % n]
        u, v = _sub(b, a), _sub(c, b)
        lu, lv = _len(u), _len(v)
        if lu < 1e-12 or lv < 1e-12:
            continue
        cosang = max(-1.0, min(1.0, _dot(u, v) / (lu * lv)))
        if math.degrees(math.acos(cosang)) > turn_deg:
            out.append(i)
    if closed and len(out) < 3:
        k = max(4, ring)
        out = sorted(set(int(round(j * n / float(k))) % n for j in range(k)))
    return out
