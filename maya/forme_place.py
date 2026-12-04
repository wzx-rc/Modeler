# -*- coding: utf-8 -*-
"""Forme Place for Maya: Forme's way of placing Cubes and Cylinders.

One small window, two tools (Cube, Cylinder). The pointer detects what it is
over:
- the flat face under it (the whole flat area, even when it is cut in many
  polygons), which becomes the plane the shape starts on, lined up with the
  face's longest side; nothing under it: the ground grid;
- the points of interest of that face: corners, middles of sides, centres of
  circles (holes, cylinder caps), the face's centre; then the grid step.

Gesture: press and drag the base, release, move for the height, click. A
click without a drag places a shape of the default size. Alt: Maya's camera.
Ctrl: no points, grid only. Right button or Esc: cancel.

Cylinder on a scan (a dense mesh, "Read round parts on scans" on): drag across
a round part, from one side of its rim to the other, as on a reference in
Forme. The scan is read (a hole, a boss, a stepped button) and the exact
cylinders are placed: one per step, axis on a world axis within 5 degrees,
named Hole or Boss. Needs numpy (Maya 2022 and after have it).

RETOPO tab: a net of curves drawn on the scan (click points, or drag a
curve freehand); every loop with four corners fills with a grid of quads laid
on the scan. The wheel over a curve changes its spans, and those of its ring.
"Plane constraint": a curve stays on the plane read on the scan under it, so
flat faces stay flat and two planes meet on a straight edge. The net is kept
in the scene (group Forme_Retopo); "Extract mesh" copies the quads out.

Install: drag this file onto Maya's viewport: it copies itself to the user
scripts folder, writes its icons and a "Forme" shelf (Forme Place, Cube,
Cylinder), kept between sessions. Without Maya running:
`forme_place.write_install(r"C:/Users/me/Documents/maya/2027")` from mayapy.
"""
import json
import math
import os
import time
import traceback

try:
    import numpy as np
except ImportError:  # the scan read is then off
    np = None

import maya.cmds as cmds
import maya.mel as mel
import maya.api.OpenMaya as om
import maya.api.OpenMayaUI as omui
import maya.OpenMayaUI as omui1

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from shiboken6 import wrapInstance
except ImportError:  # Maya 2024 and before
    from PySide2 import QtCore, QtGui, QtWidgets
    from shiboken2 import wrapInstance

VERSION = "0.10.3"
# Screen distance (logical pixels) under which a point of interest catches.
CATCH = 12.0
# Lower wins when two points are as close on screen (Forme's snap.rs).
RANK = {"End": 0.0, "Center": 0.0, "Origin": 0.0, "Midpoint": 2.0, "Face center": 4.0}
# Faces whose normals differ by less than this belong to the same flat area.
FLAT_COS = math.cos(math.radians(1.0))
MAX_TOPO_FACES = 300000
WORK_PLANE_PX = 130.0            # the work plane's radius on screen (logical pixels)
DEPTH_GAIN = 0.5                 # a Cube's depth on a scan: world units per pointer unit
MAX_REGION = 20000
# A mesh of this many faces or more is a scan: the Cylinder reads its round parts.
SCAN_FACES = 20000
# Scene internal unit (cm) to the millimetres the scan read works in.
MM = 10.0


def _ui(v):
    """Internal length (cm) to the scene's unit, which cmds works in."""
    return om.MDistance.internalToUI(v)


def _internal(v):
    return om.MDistance.uiToInternal(v)


def _maya_window():
    return wrapInstance(int(omui1.MQtUtil.mainWindow()), QtWidgets.QWidget)


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------
class Topo(object):
    """A mesh's faces and which faces share each edge, built once."""

    def __init__(self, fn):
        self.fn = fn
        self.pts = fn.getPoints(om.MSpace.kWorld)
        counts, conn = fn.getVertices()
        conn = list(conn)
        self.faces = []
        i = 0
        for c in counts:
            self.faces.append(conn[i:i + c])
            i += c
        self.edge_faces = {}
        for f, vs in enumerate(self.faces):
            n = len(vs)
            for k in range(n):
                a, b = vs[k], vs[(k + 1) % n]
                self.edge_faces.setdefault((a, b) if a < b else (b, a), []).append(f)
        self._normals = {}

    def normal(self, f):
        n = self._normals.get(f)
        if n is None:
            n = om.MVector(self.fn.getPolygonNormal(f, om.MSpace.kWorld)).normal()
            self._normals[f] = n
        return n

    def edges(self, f):
        vs = self.faces[f]
        n = len(vs)
        for k in range(n):
            a, b = vs[k], vs[(k + 1) % n]
            yield (a, b) if a < b else (b, a)

    def region(self, face):
        """The flat area around a face, and its outlines as loops of vertices."""
        n0 = self.normal(face)
        seen = {face}
        stack = [face]
        while stack and len(seen) < MAX_REGION:
            f = stack.pop()
            for e in self.edges(f):
                for g in self.edge_faces[e]:
                    if g not in seen and self.normal(g) * n0 > FLAT_COS:
                        seen.add(g)
                        stack.append(g)
        adj = {}
        for f in seen:
            for e in self.edges(f):
                if sum(1 for g in self.edge_faces[e] if g in seen) == 1:
                    adj.setdefault(e[0], []).append(e[1])
                    adj.setdefault(e[1], []).append(e[0])
        loops = []
        used = set()
        for start in adj:
            if start in used:
                continue
            loop = [start]
            used.add(start)
            prev, cur = None, start
            while True:
                nxt = [v for v in adj[cur] if v != prev and v not in used]
                if not nxt:
                    break
                prev, cur = cur, nxt[0]
                used.add(cur)
                loop.append(cur)
            if len(loop) >= 3:
                loops.append(loop)
        return seen, loops


class Plane(object):
    """Where a shape starts: a plane, its axes, its points of interest."""

    def __init__(self, o, n, ax, mesh=None, faces=None):
        self.o = om.MPoint(o)
        self.n = om.MVector(n).normal()
        ax = om.MVector(ax)
        ax = (ax - self.n * (ax * self.n)).normal()
        self.ax = ax
        self.az = (ax ^ self.n).normal()
        self.mesh = mesh          # full path of the shape under the pointer
        self.centred = False      # the scan's middle plane (a Cube grows both ways)
        self.faces = faces or set()
        self.pts = []             # (MPoint, kind)
        self.loops = []           # [[MPoint]] outlines, for the drawing
        self.grid_o = om.MPoint(o)

    def add(self, p, kind):
        for q, k in self.pts:
            if q.distanceTo(p) < 1e-5:
                return
        self.pts.append((om.MPoint(p), kind))

    def hit(self, ro, rd):
        d = rd * self.n
        if abs(d) < 1e-7:
            return None
        t = ((self.o - ro) * self.n) / d
        if t < 0:
            return None
        return ro + rd * t

    def on_plane(self, p):
        v = p - self.o
        return om.MPoint(p) - self.n * (v * self.n)


def _stable(v):
    """The same line whichever way its longest side was walked."""
    c = max((abs(v.x), 0), (abs(v.y), 1), (abs(v.z), 2))[1]
    return v * -1.0 if v[c] < 0 else v


def plane_of_face(topo, mesh, face, hit):
    """The plane and points of interest of the flat area a face belongs to."""
    n = topo.normal(face)
    faces, loops = topo.region(face)
    pts = topo.pts
    best_run = None
    found = []     # (MPoint, kind)
    outlines = []
    for loop in loops:
        P = [om.MPoint(pts[v]) for v in loop]
        outlines.append(P)
        k = len(P)
        corners = []
        for i in range(k):
            d1 = om.MVector(P[i] - P[i - 1])
            d2 = om.MVector(P[(i + 1) % k] - P[i])
            if d1.length() < 1e-9 or d2.length() < 1e-9:
                continue
            if (d1.normal() ^ d2.normal()).length() > 0.035:
                corners.append(i)
        centre = om.MVector()
        for p in P:
            centre += om.MVector(p)
        centre = om.MPoint(centre / k)
        radii = [p.distanceTo(centre) for p in P]
        mean = sum(radii) / k
        round_ = (len(corners) >= 10 and len(corners) >= 0.8 * k and mean > 1e-9
                  and all(abs(r - mean) < 0.03 * mean for r in radii))
        if round_:
            found.append((centre, "Center"))
            continue
        for j, i in enumerate(corners):
            a, b = P[i], P[corners[(j + 1) % len(corners)]]
            found.append((a, "End"))
            if len(corners) >= 2:
                found.append((om.MPoint((om.MVector(a) + om.MVector(b)) * 0.5), "Midpoint"))
                run = om.MVector(b - a)
                if best_run is None or run.length() > best_run.length() * 1.001:
                    best_run = run
    if best_run is None or best_run.length() < 1e-9:
        # a round face: the world axis that lies best in the plane
        best_run = min((om.MVector(1, 0, 0), om.MVector(0, 1, 0), om.MVector(0, 0, 1)),
                       key=lambda a: abs(a * n))
    best_run = _stable(best_run - n * (best_run * n))
    pl = Plane(hit, n, best_run, mesh, faces)
    pl.loops = outlines
    for p, kind in found:
        pl.add(pl.on_plane(p), kind)
    # the centre of the area: the middle of its extent along its own axes
    ext = [p for loop in outlines for p in loop]
    if ext:
        us = [(om.MVector(p - pl.o)) * pl.ax for p in ext]
        ws = [(om.MVector(p - pl.o)) * pl.az for p in ext]
        c = pl.o + pl.ax * ((min(us) + max(us)) * 0.5) + pl.az * ((min(ws) + max(ws)) * 0.5)
        if not any(k == "Center" and q.distanceTo(c) < 1e-4 for q, k in pl.pts):
            pl.add(c, "Face center")
        pl.grid_o = om.MPoint(c)
    return pl


def ground_plane():
    up = om.MVector(0, 0, 1) if cmds.upAxis(q=True, axis=True) == "z" else om.MVector(0, 1, 0)
    pl = Plane(om.MPoint(0, 0, 0), up, om.MVector(1, 0, 0))
    pl.add(om.MPoint(0, 0, 0), "Origin")
    return pl


# --------------------------------------------------------------------------
# Reading a round part of a scan, as Forme's Cylinder on a reference
# (rectify_core::slot::Slot::detect_round), in millimetres. The hard-surface
# rule: the read gives ideal shapes, the scan's waves are noise.
# --------------------------------------------------------------------------
SNAP_DEG = 5.0


def _unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v * 0.0


def snap_axis(a):
    """A world axis when within SNAP_DEG of it."""
    for k in range(3):
        if abs(a[k]) >= math.cos(math.radians(SNAP_DEG)):
            out = np.zeros(3)
            out[k] = 1.0 if a[k] > 0 else -1.0
            return out
    return a


def _peaks(x, w, lo, hi, h):
    """The strong peaks of weighted values between lo and hi, and the bin."""
    bin_ = max(h * 0.5, (hi - lo) / 240.0)
    nb = max(int(math.ceil((hi - lo) / bin_)), 3)
    idx = ((x - lo) / bin_).astype(int)
    ok = (idx >= 0) & (idx < nb)
    hist = np.bincount(idx[ok], weights=w[ok], minlength=nb)[:nb]
    sm = np.convolve(np.concatenate([hist[:1], hist, hist[-1:]]), [1, 2, 1], mode="valid")
    top = sm.max() if len(sm) else 0.0
    cand = [i for i in range(1, nb - 1) if sm[i] > sm[i - 1] and sm[i] >= sm[i + 1] and sm[i] >= max(top * 0.25, 4.0)]
    cand.sort(key=lambda i: -sm[i])
    kept = []
    for i in cand:
        if all(abs(k - i) > 3 for k in kept):
            kept.append(i)
    kept.sort()
    return [lo + (i + 0.5) * bin_ for i in kept], bin_


class Scene(object):
    """The scan round the drag, on the plane square to the axis."""

    def __init__(self, P, N, p0, p1, h, n):
        self.h = h
        self.n = n
        self.o = (p0 + p1) * 0.5
        d = (p1 - p0) - n * np.dot(p1 - p0, n)
        self.hl = np.linalg.norm(d) * 0.5
        self.e = _unit(d)
        self.f = np.cross(n, self.e)
        X = P - self.o
        self.q = np.stack([X @ self.e, X @ self.f], axis=1)
        self.hh = X @ n
        self.nz = N @ n
        self.n2 = np.stack([N @ self.e, N @ self.f], axis=1)
        n2l = np.linalg.norm(self.n2, axis=1)
        self.n2l = n2l
        # how much of a wall: nothing on the flat parts, fully where the
        # normal is 65 degrees or more from the axis
        self.wall = np.where(n2l < 0.3, 0.0, np.clip((0.92 - np.abs(self.nz)) / 0.5, 0.0, 1.0))

    def facing(self, c, cut):
        """Wall points whose normal points at c (cut in) or away (raised):
        their indices and distances from c."""
        d = self.q - c
        l = np.linalg.norm(d, axis=1)
        safe = np.maximum(l, 1e-12)
        k = np.einsum("ij,ij->i", self.n2, d) / safe
        m = (self.wall > 0) & (l > 1e-9) & (np.abs(k) > 0.8 * self.n2l) & ((k < 0) == cut)
        return m, l

    def centre_of_walls(self, c0, reach, cut):
        """The point nearest the lines along the wall normals near c0."""
        d = self.q - c0
        dl = np.linalg.norm(d, axis=1)
        m = (self.wall > 0) & (dl <= reach) & (self.n2l > 1e-9)
        u = self.n2[m] / self.n2l[m][:, None]
        m2 = (np.einsum("ij,ij->i", u, d[m]) < 0) == cut
        q, u, w0 = self.q[m][m2], u[m2], self.wall[m][m2]
        if len(q) < 12:
            return None
        c = np.array(c0, float)
        for k in range(12):
            sigma = max(reach * 0.3 * 0.7 ** k, self.h * 2.0)
            off = (c - q)[:, 0] * u[:, 1] - (c - q)[:, 1] * u[:, 0]
            w = w0 / (1.0 + (off / sigma) ** 2)
            M = np.stack([np.stack([1 - u[:, 0] ** 2, -u[:, 0] * u[:, 1]], 1),
                          np.stack([-u[:, 0] * u[:, 1], 1 - u[:, 1] ** 2], 1)], 1)
            A = np.einsum("i,ijk->jk", w, M)
            b = np.einsum("i,ijk,ik->j", w, M, q)
            if abs(np.linalg.det(A)) < 1e-12:
                return None
            nxt = np.linalg.solve(A, b)
            if np.linalg.norm(nxt - c0) > reach * 0.5:
                return None
            c = nxt
        return c

    def fit(self, c, r, cut):
        """The circle fitted on its wall (Gauss-Newton on the distances,
        weighted by wallness, less and less when far)."""
        c = np.array(c, float)
        for _ in range(10):
            m, l = self.facing(c, cut)
            band = r * 0.12 + self.h * 2.0
            sel = m & (np.abs(l - r) < band)
            if sel.sum() < 8:
                break
            q, w = self.q[sel], self.wall[sel]
            d = q - c
            l = np.linalg.norm(d, axis=1)
            res = l - r
            w = w / (1.0 + (res / (band * 0.5)) ** 2)
            J = np.stack([-d[:, 0] / l, -d[:, 1] / l, -np.ones(len(l))], 1)
            A = J.T @ (J * w[:, None])
            g = J.T @ (w * res)
            try:
                step = np.linalg.solve(A + np.eye(3) * 1e-9, -g)
            except np.linalg.LinAlgError:
                break
            c = c + step[:2]
            r = r + step[2]
            if np.linalg.norm(step) < 1e-6:
                break
        return c, r

    def goes_round(self, c, r, cut):
        m, l = self.facing(c, cut)
        sel = m & (np.abs(l - r) < r * 0.15 + self.h * 2.0)
        d = self.q[sel] - c
        s = ((np.arctan2(d[:, 1], d[:, 0]) / (2 * math.pi) + 1.0) * 8).astype(int) % 8
        sectors = np.bincount(s, weights=self.wall[sel], minlength=8)
        return int((sectors >= 2.0).sum())

    def ring_level(self, c, lo, hi, flat=0.9):
        d = np.linalg.norm(self.q - c, axis=1)
        sel = (self.nz > flat) & (d >= lo) & (d <= hi)
        if sel.sum() < 8:
            return None
        return float(np.median(self.hh[sel]))

    def ring(self, cut):
        hl, h = self.hl, self.h
        reach = hl * 1.6 + h * 8.0
        est = self.centre_of_walls(np.zeros(2), hl * 1.2 + h * 2.0, cut)
        for c0 in ([est] if est is not None else []) + [np.zeros(2)]:
            m, l = self.facing(c0, cut)
            peaks, _ = _peaks(l[m], self.wall[m], 0.0, reach, h)
            if not peaks:
                continue
            r0 = min(peaks, key=lambda p: abs(p - hl))
            c, r = self.fit(c0, r0, cut)
            rnd = self.goes_round(c, r, cut)
            if rnd >= 6 and hl * 0.4 < r < hl * 2.0 and np.linalg.norm(c) <= hl * 0.7:
                return c, r, abs(r - hl)
        return None

    def steps(self, c, r, base, cut):
        """The steps inside: (centre, radius, the level outside it), then the
        innermost top or floor."""
        h = self.h
        way = -1.0 if cut else 1.0
        gap = max(r * 0.12, h * 3.0)
        m, l = self.facing(c, cut)
        m = m & (l <= r - gap)
        peaks, _ = _peaks(l[m], self.wall[m], 0.0, r, h)
        peaks.sort(reverse=True)
        band = lambda inner, outer: max((outer - inner) * 0.2, h * 2.0)
        cur_c, cur_r, level = c, r, base
        out = []
        for p in peaks:
            if p > cur_r - gap or p < max(h * 3.0, r * 0.12):
                continue
            ck, rk = self.fit(cur_c, p, cut)
            if (np.linalg.norm(ck - c) > r * 0.2 or rk > cur_r - gap or rk < max(h * 3.0, r * 0.12)
                    or self.goes_round(ck, rk, cut) < 6):
                continue
            b = band(rk, cur_r)
            between = self.ring_level(ck, rk + b, cur_r - b)
            inside = self.ring_level(ck, 0.0, rk - b)
            if between is None or inside is None:
                continue
            if (between - level) * way < h * 2.0 or (inside - between) * way < h * 2.0:
                continue
            out.append((ck, rk, between))
            cur_c, cur_r, level = ck, rk, between
        top = self.ring_level(cur_c, 0.0, cur_r - band(0.0, cur_r) * 0.5)
        return out, (top if top is not None else level)


def dominant_normal(N, w=None):
    """The most common normal (the face, the floor): wide, then narrower."""
    w = np.ones(len(N)) if w is None else w
    n = _unit((N * w[:, None]).sum(0))
    if not n.any():
        return None
    for deg in (30.0, 20.0, 12.0, 8.0, 5.0, 5.0):
        c = N @ n
        ok = c > 0
        ang = np.arccos(np.clip(c[ok], -1, 1))
        s = (N[ok] * (w[ok] * np.exp(-(ang / math.radians(deg)) ** 2))[:, None]).sum(0)
        if np.linalg.norm(s) > 1e-12:
            n = _unit(s)
    return n


def read_round(P, N, h, p0, p1, debug=None):
    """A round part read from a drag p0 -> p1 across it, rim to rim.

    P, N: the scan's vertices and unit vertex normals (world, numpy n x 3),
    already narrowed to the drag's surroundings or not; h: the scan's grain
    (about its edge length). Returns a dict (kind "hole" or "boss", axis
    pointing out of the part, tiers: [(centre, radius, from, to)] with from /
    to along the axis from the centre point) or raises ValueError with a
    message for the user."""
    across = "Drag across the round part, from one side of its rim to the other"
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    L = np.linalg.norm(p1 - p0)
    if L < h * 6.0:
        raise ValueError(across)
    reach = L * 0.75 + h * 4.0
    ab = p1 - p0
    t = np.clip(((P - p0) @ ab) / (ab @ ab), 0.0, 1.0)
    dist = np.linalg.norm(P - (p0 + t[:, None] * ab), axis=1)
    sel = dist <= reach
    if sel.sum() < 50:
        raise ValueError(across)
    P, N = P[sel], N[sel]
    n = dominant_normal(N)
    if n is None:
        raise ValueError(across)
    sc = Scene(P, N, p0, p1, h, n)
    if sc.hl < h * 3:
        raise ValueError(across)
    picks = []
    for cut in (True, False):
        r = sc.ring(cut)
        if r is not None:
            picks.append((r[2], cut, r[0], r[1]))
    if debug:
        debug("axis %s, %d points, drag +-%.3f, picks %s" % (np.round(n, 3), len(P), sc.hl,
                                                                [(round(p[0], 3), p[1], np.round(p[2], 3), round(p[3], 3)) for p in picks]))
    if not picks:
        raise ValueError("No round part there: drag across a hole or a boss, rim to rim")
    _, cut, c, r = min(picks, key=lambda p: p[0])
    # the face round it and the floor (or top) inside it
    # the nearest flat level just outside the rim (a cap stands on its ring)
    base = sc.ring_level(c, r * 1.1, r * 1.1 + max(0.25 * r, 3.0 * h), flat=0.95)
    if base is None:
        band = min(0.45 * r, max(8.0 * h, 1.5))
        base = sc.ring_level(c, r * 1.15, r * 1.15 + band + 4.0 * h, flat=0.95)
    if base is None:
        base = sc.ring_level(c, r * 1.1, r * 1.6, flat=0.8)
    if base is None:
        raise ValueError("The face round it cannot be read")
    steps, top = sc.steps(c, r, base, cut)
    if top is None or abs(top - base) < h * 2.0:
        # no floor (a hole through): the wall's far end
        mw, l = sc.facing(c, cut)
        on = mw & (np.abs(l - r) < r * 0.15 + h * 2.0)
        if on.sum() < 8:
            raise ValueError("Its depth cannot be read")
        top = float(np.percentile(sc.hh[on], 2 if cut else 98))
    to3 = lambda q2, lv: sc.o + sc.e * q2[0] + sc.f * q2[1] + sc.n * lv
    centre = to3(c, base)
    axis = snap_axis(n)
    tiers = []
    edges = [base] + [s[2] for s in steps] + [top]
    rings = [(c, r)] + [(s[0], s[1]) for s in steps]
    for k, (ck, rk) in enumerate(rings):
        a, b = edges[k], edges[k + 1]
        tiers.append((to3(ck, base), float(rk), float(a - base), float(b - base)))
    if debug:
        debug("%s r %.3f, base %.3f, top %.3f, %d tiers" % ("hole" if cut else "boss", r, base, top, len(tiers)))
    return dict(kind="hole" if cut else "boss", axis=axis, centre=centre, radius=float(r), tiers=tiers,
                depth=float(abs(top - base)))


def slot_outline(c, e, s, length, width, per_end):
    """A slot's outline round its centre c (its length along e, its width
    along s): two half circles joined by straight sides, counter-clockwise
    seen from e ^ s."""
    r = min(width, length) * 0.5
    ca, cb = c - e * (length * 0.5 - r), c + e * (length * 0.5 - r)
    out = []
    for i in range(per_end + 1):
        t = math.pi * i / per_end
        out.append(om.MPoint(cb + (s * -math.cos(t) + e * math.sin(t)) * r))
    for i in range(per_end + 1):
        t = math.pi * i / per_end
        out.append(om.MPoint(ca + (s * math.cos(t) - e * math.sin(t)) * r))
    # no point twice (a slot as wide as long is a circle)
    keep = [out[0]]
    for p in out[1:]:
        if p.distanceTo(keep[-1]) > 1e-9:
            keep.append(p)
    if keep[-1].distanceTo(keep[0]) < 1e-9:
        keep.pop()
    return keep


def prism(outline, n, lo, hi):
    """A closed prism: the outline (counter-clockwise around n) from lo to hi
    along n. Vertices, face counts, face vertices; faces look outward."""
    k = len(outline)
    verts = [om.MPoint(p + n * lo) for p in outline] + [om.MPoint(p + n * hi) for p in outline]
    counts, conn = [k, k], list(range(k, 2 * k)) + list(range(k - 1, -1, -1))
    for i in range(k):
        j = (i + 1) % k
        counts.append(4)
        conn += [i, j, k + j, k + i]
    return verts, counts, conn


def _no_undo(fn, *a, **kw):
    """Runs fn out of Maya's undo queue (the live previews)."""
    state = cmds.undoInfo(q=True, state=True)
    if state:
        cmds.undoInfo(stateWithoutFlush=False)
    try:
        return fn(*a, **kw)
    finally:
        if state:
            cmds.undoInfo(stateWithoutFlush=True)


# --------------------------------------------------------------------------
# The viewport
# --------------------------------------------------------------------------
class View(object):
    """A model panel's view: rays, projection, its widget."""

    def __init__(self, view, widget):
        self.view = view
        self.widget = widget
        w = max(widget.width(), 1)
        self.scale = float(view.portWidth()) / w   # port pixels per logical pixel
        self.ph = view.portHeight()

    def port(self, pos):
        """Widget position (logical, y down) to port pixels (y up)."""
        return pos.x() * self.scale, self.ph - 1 - pos.y() * self.scale

    def ray(self, x, y):
        p, d = om.MPoint(), om.MVector()
        self.view.viewToWorld(int(round(x)), int(round(y)), p, d)
        return p, d.normal()

    def project(self, p):
        r = self.view.worldToView(om.MPoint(p))
        return float(r[0]), float(r[1])

    def logical(self, p):
        """World point to the widget's logical pixels (y down)."""
        x, y = self.project(p)
        return x / self.scale, (self.ph - 1 - y) / self.scale


def _layer_hidden(path):
    """Hidden by a display layer on it or on one of its parents (ls -visible
    does not see layers)."""
    parts = path.split("|")
    for i in range(len(parts), 1, -1):
        node = "|".join(parts[:i])
        try:
            if cmds.getAttr(node + ".overrideEnabled") and not cmds.getAttr(node + ".overrideVisibility"):
                return True
        except Exception:
            pass
    return False


def _np3(arr):
    """Points / vectors (MPointArray, MFloatVectorArray, a list) as numpy n x 3."""
    try:
        a = np.array(arr, dtype=float)
        if a.ndim == 2 and a.shape[1] >= 3:
            return np.ascontiguousarray(a[:, :3])
    except Exception:
        pass
    return np.array([(p.x, p.y, p.z) for p in arr], dtype=float)


def view_under_pointer():
    panel = cmds.getPanel(underPointer=True)
    if not panel or cmds.getPanel(typeOf=panel) != "modelPanel":
        return None
    try:
        v = omui.M3dView.getM3dViewFromModelPanel(panel)
        w = wrapInstance(int(v.widget()), QtWidgets.QWidget)
    except Exception:
        return None
    return View(v, w)


def active_view():
    v = omui.M3dView.active3dView()
    return View(v, wrapInstance(int(v.widget()), QtWidgets.QWidget))


# --------------------------------------------------------------------------
# What is drawn over the viewport
# --------------------------------------------------------------------------
class Overlay(QtWidgets.QWidget):
    """A see-through window over the viewport: the detected face's outline,
    the caught point and its name, the sizes. Takes no input."""

    def __init__(self, parent):
        super(Overlay, self).__init__(parent)
        self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                            | QtCore.Qt.WindowTransparentForInput | QtCore.Qt.NoDropShadowWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.loops = []      # [[(x, y)]]
        self.marker = None   # (x, y, label)
        self.text = None     # (x, y, text)
        self.axis = None     # ((x, y), (x, y))
        self.paths = []      # [[(x, y)]] open lines (a drag across a scan)
        self.dots = []       # [(x, y)] its ends
        self.rings = []      # [(x, y, r)] circles on screen
        self.disc = None     # ([(x, y)], (cx, cy), radius): the plane a shape sits on

    def cover(self, widget):
        g = QtCore.QRect(widget.mapToGlobal(QtCore.QPoint(0, 0)), widget.size())
        if self.geometry() != g:
            self.setGeometry(g)
        if not self.isVisible():
            self.show()

    def clear(self):
        self.loops, self.marker, self.text, self.axis = [], None, None, None
        self.paths, self.dots, self.rings, self.disc = [], [], [], None
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        hot = QtGui.QColor(0xFF, 0xCF, 0x5A)
        if self.disc:
            # the plane the shape will sit on (Forme's): white, fading out from its middle
            pts, (cx, cy), r = self.disc
            g = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), max(r, 1.0))
            g.setColorAt(0.0, QtGui.QColor(255, 255, 255, 70))
            g.setColorAt(0.55, QtGui.QColor(255, 255, 255, 34))
            g.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(g))
            p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in pts]))
            p.setBrush(QtCore.Qt.NoBrush)
        pen = QtGui.QPen(hot, 1.5)
        p.setPen(pen)
        for loop in self.loops:
            if len(loop) > 1:
                poly = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in loop])
                p.drawPolygon(poly)
        for path in self.paths:
            if len(path) > 1:
                p.setPen(QtGui.QPen(QtGui.QColor(0xFF, 0xF1, 0xB8), 2.0))
                p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in path]))
        for x, y, r in self.rings:
            p.setPen(QtGui.QPen(hot, 1.5, QtCore.Qt.DashLine))
            p.drawEllipse(QtCore.QPointF(x, y), r, r)
        if self.dots:
            p.setPen(QtGui.QPen(QtGui.QColor(0x0F, 0x11, 0x14), 1.2))
            p.setBrush(QtGui.QColor(0xF2, 0xF3, 0xF5))
            for x, y in self.dots:
                p.drawEllipse(QtCore.QPointF(x, y), 3.5, 3.5)
            p.setBrush(QtCore.Qt.NoBrush)
        if self.axis:
            dash = QtGui.QPen(QtGui.QColor(255, 255, 255, 200), 1.2, QtCore.Qt.DashLine)
            p.setPen(dash)
            p.drawLine(QtCore.QPointF(*self.axis[0]), QtCore.QPointF(*self.axis[1]))
        f = QtGui.QFont(self.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        if self.marker:
            x, y, label = self.marker
            p.setPen(QtGui.QPen(QtGui.QColor(0x0F, 0x11, 0x14), 1.5))
            p.setBrush(hot)
            p.drawEllipse(QtCore.QPointF(x, y), 5.5, 5.5)
            self._tag(p, fm, x + 12, y - 22, label, hot, QtGui.QColor(0x0F, 0x11, 0x14))
        if self.text:
            x, y, text = self.text
            self._tag(p, fm, x + 14, y + 16, text, QtGui.QColor(0x17, 0x19, 0x1D, 235),
                      QtGui.QColor(0xF2, 0xF3, 0xF5))
        p.end()

    def _tag(self, p, fm, x, y, text, bg, fg):
        w = fm.horizontalAdvance(text) + 12
        r = QtCore.QRectF(x, y, w, 18)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 4, 4)
        p.setPen(fg)
        p.drawText(r, QtCore.Qt.AlignCenter, text)


# --------------------------------------------------------------------------
# The tool
# --------------------------------------------------------------------------
class Placer(QtCore.QObject):
    status = QtCore.Signal(str)
    stopped = QtCore.Signal()

    def __init__(self, parent=None):
        super(Placer, self).__init__(parent)
        self.kind = None          # "cube" / "cylinder" / "slot" / "plane"
        self.stage = None         # None / "base" / "height" / "scan" / "slot" / "slot_width"
        self.snap_points = True
        self.grid = 0.0           # in the scene's unit, 0: off (fluid, points still catch)
        self.click_size = 2.0
        self.sides = 38
        self.read_scans = True
        self.overlay = None
        self._filtering = False
        self._nav = False
        self._swallow = False
        # the overlay follows the camera: what was drawn is drawn again
        # whenever a view's camera or projection changes (Alt navigation,
        # the wheel, a framing), from its world points
        self._redraw = None       # (function, arguments) of the last drawing
        self._cams = {}
        self._follow = QtCore.QTimer(self)
        self._follow.setInterval(30)
        self._follow.timeout.connect(self._follow_camera)
        self._meshes = []         # (path, MFnMesh, MObjectHandle)
        self._dirty = False       # undo / redo / a new scene: the meshes read again
        self._callbacks = []
        self._gen = 0             # each start: a stop asked before it is dropped
        self._topos = {}
        self._scans = {}          # path: (key, points mm, normals, grain mm)
        self._last = None         # the last plane found on a mesh
        self._chunk = False
        self.plane = None
        self.node = self.hist = None
        self.p0 = self.p1 = None
        self.h = 0.0
        self._press = None
        self.scan = None          # the scan dragged across: (path, MFnMesh)
        self.centred = False      # a Cube on the scan's middle plane (both ways)
        self.fit = None           # its half depth read on the scan
        self._depth0 = None       # (pointer y, half depth) when the depth began
        self.slot_w = 0.0         # a Slot's width
        self.sample = None        # the Library's sample being placed: (name, source)
        self.preview = None       # its copy under the pointer (out of the undo queue)
        self._skip = set()        # meshes rays go through (the preview's)
        self.angle = 0.0          # its turn round the face's normal (degrees)
        self.scale = 1.0
        self._spot = None         # (point, normal, x axis) where it would go
        self._hold = None         # Ctrl / Shift held: (x, angle, scale) when it began
        self._drop = False        # armed by a press on a tile: its release on a face places it
        self._last_place = None
        self.align = False        # the Library: its up rounded to the world's planes
        self.align_step = 90.0    # by this angle (degrees)
        self._sample_r = 1.0      # the sample's footprint radius (scene's internal unit)
        self.outline = []         # its outline while its height is set
        self._preview_fn = None

    # ---- on / off
    def start(self, kind):
        self.cancel()
        self.end_place()
        self._gen += 1
        self.kind = kind
        self.refresh_meshes()
        if not self._callbacks:
            for ev in ("Undo", "Redo", "SceneOpened", "NewSceneOpened", "PostSceneRead"):
                try:
                    self._callbacks.append(om.MEventMessage.addEventCallback(ev, self._scene_changed))
                except Exception:
                    pass
        if not self._filtering:
            QtWidgets.QApplication.instance().installEventFilter(self)
            self._filtering = True
        if self.overlay is None:
            self.overlay = Overlay(_maya_window())
        self._follow.start()
        self.status.emit("Press and drag on a face or on the grid")

    def stop(self):
        self.cancel()
        self.end_place()
        self.kind = None
        if self._filtering:
            QtWidgets.QApplication.instance().removeEventFilter(self)
            self._filtering = False
        self._follow.stop()
        self._redraw = None
        if self.overlay is not None:
            self.overlay.hide()
            self.overlay.deleteLater()
            self.overlay = None
        self._scans = {}
        for cb in self._callbacks:
            try:
                om.MMessage.removeCallback(cb)
            except Exception:
                pass
        self._callbacks = []
        self._meshes = []
        self.stopped.emit()

    # ---- the Library's Place tool
    def arm(self, name, src, drop=False):
        """Arms placing a sample (a click on its tile)."""
        self.start("place")
        self.sample = (name, src)
        self.angle, self.scale, self._hold, self._spot = 0.0, 1.0, None, None
        self._drop = drop
        self.preview = _load_sample(src)
        _no_undo(cmds.setAttr, self.preview + ".overrideEnabled", 1)
        _no_undo(cmds.setAttr, self.preview + ".overrideDisplayType", 2)
        _no_undo(cmds.setAttr, self.preview + ".visibility", 0)
        self._skip = set(cmds.listRelatives(self.preview, allDescendents=True, type="mesh", fullPath=True) or [])
        bb = cmds.exactWorldBoundingBox(self.preview)
        self._sample_r = _internal(max(abs(bb[0]), abs(bb[3]), abs(bb[2]), abs(bb[5]), 1e-3))
        self.status.emit(name + " \u00b7 click on a face \u00b7 [ ] 15\u00b0 \u00b7 Ctrl turn \u00b7 Shift scale "
                         "\u00b7 Esc: done")

    def end_place(self):
        if self.preview and cmds.objExists(self.preview):
            _no_undo(cmds.delete, self.preview)
        self.preview, self.sample, self._skip, self._spot, self._hold = None, None, set(), None, None
        self._drop = False

    def _place_matrix(self):
        p, n, x = self._spot
        a = math.radians(self.angle)
        z0 = (x ^ n).normal()
        xr = (x * math.cos(a) + z0 * math.sin(a)).normal()
        z = (xr ^ n).normal()
        k = self.scale
        return [xr.x * k, xr.y * k, xr.z * k, 0, n.x * k, n.y * k, n.z * k, 0, z.x * k, z.y * k, z.z * k, 0,
                _ui(p.x), _ui(p.y), _ui(p.z), 1]

    def place_hover(self, view, x, y, ctrl=False, shift=False):
        if self.preview is None:
            return
        if (ctrl or shift) and self._spot is not None:
            # held: the spot stays, the pointer turns (Ctrl) or scales (Shift) it
            if self._hold is None or self._hold[3] != (ctrl, shift):
                self._hold = (x, self.angle, self.scale, (ctrl, shift))
            dx = (x - self._hold[0]) / view.scale
            if ctrl:
                self.angle = self._hold[1] + dx * 0.5
            else:
                s = self._hold[2] * 2.0 ** (dx / 250.0)
                if self.grid > 0:
                    s = round(s / 0.05) * 0.05
                self.scale = min(max(s, 0.05), 20.0)
        else:
            self._hold = None
            pl = self.detect(view, x, y)
            p, kind = self.snap(view, x, y, pl, False)
            if p is None:
                return
            n, ax = om.MVector(pl.n), om.MVector(pl.ax)
            ro, rd = view.ray(x, y)
            hit = self._raycast(ro, rd)
            dense = hit is not None and hit[4].numPolygons >= SCAN_FACES
            if dense or self.align:
                # a scan's normal is noise: the plane fitted round the spot
                n = self._mean_normal(p, n, self._sample_r * self.scale)
            if self.align:
                n = round_to_world(n, self.align_step)
            if dense or self.align:
                ax = world_x_on(n)
            show = Plane(p, n, ax, pl.mesh, pl.faces)
            show.loops = pl.loops
            self._spot = (p, n, om.MVector(show.ax))
            self._spot_kind = kind
            self._spot_plane = show
        self._show_preview(view)

    def _mean_normal(self, p, n, radius):
        """The normal of the plane fitted to the surface round p (rays along
        -n from above, on a 5 x 5 grid as wide as the sample), else n."""
        if np is None:
            return n
        radius = max(radius, _internal(0.05))
        t1 = world_x_on(n)
        t2 = (n ^ t1).normal()
        pts = []
        for i in range(5):
            for j in range(5):
                u, v = (i - 2) * 0.5 * radius, (j - 2) * 0.5 * radius
                o = p + n * (radius * 2.0) + t1 * u + t2 * v
                hit = self._raycast(o, -n)
                if hit is not None and hit[1] < radius * 4.0:
                    pts.append((hit[3].x, hit[3].y, hit[3].z))
        if len(pts) < 6:
            return n
        P = np.array(pts)
        P -= P.mean(axis=0)
        w, vecs = np.linalg.eigh(P.T @ P)
        m = om.MVector(*[float(c) for c in vecs[:, 0]])
        if m.length() < 1e-9:
            return n
        m.normalize()
        return m if m * n >= 0 else -m

    def _show_preview(self, view):
        m = self._place_matrix()
        _no_undo(cmds.xform, self.preview, worldSpace=True, matrix=m)
        _no_undo(cmds.setAttr, self.preview + ".visibility", 1)
        p = self._spot[0]
        txt = "%s \u00b7 %d\u00b0 \u00b7 \u00d7%.2f" % (self.sample[0], round(self.angle) % 360, self.scale)
        self._draw(view, getattr(self, "_spot_plane", None), p, getattr(self, "_spot_kind", None), txt)
        cmds.refresh(currentView=True)

    def turn(self, deg, view=None):
        self.angle += deg
        if self._spot is not None and view is not None:
            self._show_preview(view)

    def place_here(self):
        """A copy of the sample where the preview is, in one undo step."""
        if self.preview is None or self._spot is None:
            return None
        m = tuple(round(v, 6) for v in self._place_matrix())
        if m == self._last_place:
            return None
        self._last_place = m
        cmds.undoInfo(openChunk=True, chunkName="Forme Library")
        try:
            dup = cmds.duplicate(self.preview, returnRootsOnly=True)[0]
            cmds.setAttr(dup + ".overrideEnabled", 0)
            safe = "".join(ch for ch in self.sample[0] if ch.isalnum()) or "Sample"
            dup = cmds.rename(dup, safe + "#")
            cmds.select(dup, replace=True)
        finally:
            cmds.undoInfo(closeChunk=True)
        self.refresh_meshes()
        self.status.emit("Placed " + dup + " \u00b7 click again, Esc: done")
        return dup

    def _scene_changed(self, *_):
        # MFnMesh kept over an undo can point at a mesh that is gone (Maya
        # crashed in PolyEngine on the next ray): read them again first
        self._dirty = True
        self._meshes = []

    def done(self):
        """A shape is made: it stays selected and the tool stops (after the
        event that made it)."""
        g = self._gen
        QtCore.QTimer.singleShot(0, lambda: self._gen == g and self.kind is not None and self.stop())

    def refresh_meshes(self):
        self._meshes, self._topos, self._last, self._dirty = [], {}, None, False
        for path in cmds.ls(type="mesh", noIntermediate=True, visible=True, long=True) or []:
            if _layer_hidden(path):
                continue
            try:
                sel = om.MSelectionList()
                sel.add(path)
                dag = sel.getDagPath(0)
                self._meshes.append((path, om.MFnMesh(dag), om.MObjectHandle(dag.node())))
            except Exception:
                pass

    def _scan_meshes(self):
        return [(p, f) for p, f, _ in self._meshes if p.startswith("|" + SCAN_GROUP + "|")]

    # ---- detection
    def _raycast(self, ro, rd, only=None, skip=None):
        if self._dirty:
            self.refresh_meshes()
        src, vec = om.MFloatPoint(ro.x, ro.y, ro.z), om.MFloatVector(rd.x, rd.y, rd.z)
        best = None
        for path, fn, handle in self._meshes:
            if not (handle.isValid() and handle.isAlive()) or path in self._skip:
                continue
            if (only is not None and path not in only) or (skip is not None and path in skip):
                continue
            try:
                if fn.numPolygons > 5000:
                    try:
                        r = fn.closestIntersection(src, vec, om.MSpace.kWorld, 1.0e7, False,
                                                   accelParams=fn.autoUniformGridParams())
                    except TypeError:
                        r = fn.closestIntersection(src, vec, om.MSpace.kWorld, 1.0e7, False)
                else:
                    r = fn.closestIntersection(src, vec, om.MSpace.kWorld, 1.0e7, False)
            except Exception:
                continue
            if r and r[2] >= 0 and (best is None or r[1] < best[1]):
                best = (path, r[1], r[2], om.MPoint(r[0].x, r[0].y, r[0].z), fn)
        return best

    def scan_middle_plane(self, view):
        """Forme's Cube on a scan: the world plane facing the view most
        (towards the eye) through the middle of the scan's box."""
        scans = [p for p, _ in self._scan_meshes()]
        if not scans:
            return None
        bb = cmds.exactWorldBoundingBox(SCAN_GROUP)
        mid = om.MPoint((bb[0] + bb[3]) * 0.5, (bb[1] + bb[4]) * 0.5, (bb[2] + bb[5]) * 0.5)
        mid = om.MPoint(_internal(mid.x), _internal(mid.y), _internal(mid.z))
        w = view.widget
        _, f = view.ray(*view.port(QtCore.QPoint(w.width() // 2, w.height() // 2)))
        axes = (om.MVector(1, 0, 0), om.MVector(0, 1, 0), om.MVector(0, 0, 1))
        a = max(axes, key=lambda v: abs(v * f))
        n = -a if f * a > 0 else a
        ax = om.MVector(0, 0, 1) if abs(n.x) > 0.5 else om.MVector(1, 0, 0)
        pl = Plane(mid, n, ax)
        pl.centred = True
        pl.add(mid, "Center")
        return pl

    def scan_reach(self, plane, p0, p1):
        """How far the scan reaches along the plane's normal under the
        rectangle p0-p1 on it (rays through a 9 x 9 grid from both sides):
        its front and back from the plane, or None."""
        scans = [p for p, _ in self._scan_meshes()]
        if not scans:
            return None
        bb = cmds.exactWorldBoundingBox(SCAN_GROUP)
        far = _internal(math.sqrt(sum((bb[i + 3] - bb[i]) ** 2 for i in range(3)))) * 2.0 + p0.distanceTo(plane.o)
        n, v = plane.n, p1 - p0
        du, dv = plane.ax * (v * plane.ax), plane.az * (v * plane.az)
        front, back = -1e30, 1e30
        for i in range(9):
            for j in range(9):
                q = p0 + du * (0.02 + 0.96 * i / 8.0) + dv * (0.02 + 0.96 * j / 8.0)
                h = self._raycast(q + n * far, -n, only=scans)
                if h is not None:
                    front = max(front, om.MVector(h[3] - plane.o) * n)
                h = self._raycast(q - n * far, n, only=scans)
                if h is not None:
                    back = min(back, om.MVector(h[3] - plane.o) * n)
        return (front, back) if front > back else None

    def detect(self, view, x, y):
        """The plane under the pointer: a flat face's, else the ground's
        (a Cube with a scan shown: the scan's middle plane facing the view,
        unless a face of another mesh is in front of the scan)."""
        ro, rd = view.ray(x, y)
        hit = self._raycast(ro, rd)
        if self.kind == "cube" and self._scan_meshes():
            scans = [p for p, _ in self._scan_meshes()]
            front = self._raycast(ro, rd, skip=scans)
            if front is None or (hit is not None and hit[0] in scans and hit[1] < front[1]):
                pl = self.scan_middle_plane(view)
                if pl is not None:
                    return pl
            hit = front
        if hit is None:
            return ground_plane()
        path, _, face, point, fn = hit
        last = self._last
        if last is not None and last.mesh == path and face in last.faces:
            last.o = point
            return last
        if fn.numPolygons > MAX_TOPO_FACES:
            n = om.MVector(fn.getPolygonNormal(face, om.MSpace.kWorld))
            pl = Plane(point, n, min((om.MVector(1, 0, 0), om.MVector(0, 1, 0), om.MVector(0, 0, 1)),
                                     key=lambda a: abs(a * n)), path, {face})
        else:
            topo = self._topos.get(path)
            if topo is None:
                topo = self._topos[path] = Topo(fn)
            pl = plane_of_face(topo, path, face, point)
        self._last = pl
        return pl

    def snap(self, view, x, y, plane, ctrl):
        """The pointer on the plane: a point of interest, else the grid."""
        ro, rd = view.ray(x, y)
        p = plane.hit(ro, rd)
        if p is None:
            return None, None
        if self.snap_points and not ctrl:
            best = None
            for q, kind in plane.pts:
                sx, sy = view.project(q)
                d = math.hypot(sx - x, sy - y) / view.scale
                if d < CATCH:
                    score = d + RANK[kind]
                    if best is None or score < best[0]:
                        best = (score, q, kind)
            if best:
                return om.MPoint(best[1]), best[2]
        step = _internal(self.grid)
        if step > 1e-9:
            v = p - plane.grid_o
            u = round((v * plane.ax) / step) * step
            w = round((v * plane.az) / step) * step
            p = plane.grid_o + plane.ax * u + plane.az * w
        return p, None

    # ---- the gesture (x, y in port pixels, y up)
    def hover(self, view, x, y, ctrl=False):
        hit = self._scan_hit(view, x, y)
        if hit is not None:
            self._draw_scan(view, hit[3], None, None)
            self.status.emit("Scan · drag across a round part, rim to rim")
            return None, hit[3], "Scan"
        pl = self.detect(view, x, y)
        p, kind = self.snap(view, x, y, pl, ctrl)
        self._draw(view, pl, p, kind, None)
        where = "Scan middle" if pl.centred else ("Face" if pl.mesh else "Grid")
        self.status.emit(where + (" · " + kind if kind else ""))
        return pl, p, kind

    def press(self, view, x, y, ctrl=False):
        self.refresh_meshes()
        hit = self._scan_hit(view, x, y)
        if hit is not None:
            self.scan = (hit[0], hit[4])
            self.p0, self.p1 = hit[3], om.MPoint(hit[3])
            self._press = (x, y)
            self.stage = "scan"
            self._draw_scan(view, self.p0, self.p1, None)
            return True
        pl = self.detect(view, x, y)
        p, kind = self.snap(view, x, y, pl, ctrl)
        if p is None:
            return False
        self.plane, self.p0, self.p1, self.h = pl, p, om.MPoint(p), 0.0
        self.centred, self.fit = bool(pl.centred and self.kind == "cube"), None
        self._press = (x, y)
        if self.kind == "slot":
            # the slot's two ends first, then its width: no shape yet
            self.stage = "slot"
            return True
        cmds.undoInfo(openChunk=True, chunkName="Forme Place")
        self._chunk = True
        if self.kind == "cube":
            self.node, self.hist = cmds.polyCube(ch=True)
            self.node = cmds.rename(self.node, "Cube#")
        elif self.kind == "plane":
            self.node, self.hist = cmds.polyPlane(ch=True, subdivisionsX=1, subdivisionsY=1)
            self.node = cmds.rename(self.node, "Plane#")
        else:
            self.node, self.hist = cmds.polyCylinder(ch=True, subdivisionsAxis=int(self.sides),
                                                     subdivisionsHeight=1, subdivisionsCaps=0)
            self.node = cmds.rename(self.node, "Cylinder#")
        cmds.setAttr(self.node + ".visibility", 0)
        self.stage = "base"
        return True

    def drag(self, view, x, y, ctrl=False):
        p, kind = self.snap(view, x, y, self.plane, ctrl)
        if p is None:
            return
        self.p1 = p
        cmds.setAttr(self.node + ".visibility", 1)
        self._apply()
        self._draw(view, self.plane, p, kind, self._sizes())
        cmds.refresh(currentView=True)

    def release(self, view, x, y, ctrl=False):
        moved = math.hypot(x - self._press[0], y - self._press[1]) / view.scale
        if moved < 4.0:
            # a click: a shape of the default size on the point
            s = _internal(self.click_size)
            pl = self.plane
            if self.kind in ("cube", "plane"):
                self.p1 = self.p0 + (pl.ax + pl.az) * (s * 0.5)
                self.p0 = self.p0 - (pl.ax + pl.az) * (s * 0.5)
            else:
                self.p1 = self.p0 + pl.ax * (s * 0.5)
            self.h = s
            if self.centred:
                self._centre_on_scan()
                self.h = self.fit or s * 0.5
            cmds.setAttr(self.node + ".visibility", 1)
            self.commit()
            return
        if self.kind == "plane":
            # a Plane has no height
            self.h = 1.0
            self.commit()
            return
        self.stage = "height"
        self._depth0 = None
        if self.centred:
            self._centre_on_scan()
            self.h = self.fit or 0.0
            self._apply()
            cmds.refresh(currentView=True)
            self.status.emit("Depth: both ways from the scan's middle, click to finish")
            return
        self.status.emit("Move for the height, click to finish")

    def _centre_on_scan(self):
        """A Cube drawn on the scan's middle plane, its outline let go: the
        plane moved to the middle of the scan's depth under the outline,
        where its depth starts (half each way) and catches (Forme)."""
        got = self.scan_reach(self.plane, self.p0, self.p1)
        if got is None:
            return
        front, back = got
        mid = (front + back) * 0.5
        n = self.plane.n
        pl = Plane(self.plane.o + n * mid, n, self.plane.ax)
        pl.centred = True
        self.plane = pl
        self.p0, self.p1 = self.p0 + n * mid, self.p1 + n * mid
        self.fit = max((front - back) * 0.5, _internal(0.005))

    def height(self, view, x, y, ctrl=False):
        """The height: the point of the shape's axis nearest to the pointer.
        A Cube on a scan's middle plane (its axis towards the eye, where that
        point jumps) reads the pointer's rise instead, at half speed."""
        pl = self.plane
        c = self._centre()
        ro, rd = view.ray(x, y)
        n = pl.n
        kind = None
        if self.centred:
            if self._depth0 is None:
                self._depth0 = (y, self.h)
            ref = _internal(1.0)
            a, b = view.project(c), view.project(c + pl.ax * ref)
            per_unit = max(math.hypot(a[0] - b[0], a[1] - b[1]) / view.scale / ref, 1e-9)
            t = self._depth0[1] + (y - self._depth0[0]) / view.scale / per_unit * DEPTH_GAIN
            ctrl = True       # no point catching: the depth only catches the scan's
        else:
            w0 = om.MVector(c - ro)
            b = n * rd
            den = 1.0 - b * b
            if abs(den) < 1e-9:
                return
            t = (b * (rd * w0) - (n * w0)) / den
        # a point of interest under the pointer gives its height
        if self.snap_points and not ctrl:
            hit = self._raycast(ro, rd)
            if hit is not None and hit[0] != self._shape():
                other = self.detect(view, x, y)
                best = None
                for q, k in other.pts:
                    sx, sy = view.project(q)
                    d = math.hypot(sx - x, sy - y) / view.scale
                    if d < CATCH and (best is None or d + RANK[k] < best[0]):
                        best = (d + RANK[k], q, k)
                if best:
                    t, kind = om.MVector(best[1] - c) * n, best[2]
        if self.centred:
            # both ways from the scan's middle: the depth's half, catching the scan's
            t = abs(t)
            kind = None
            # caught when the pointer is near where the scan's depth is
            if self.fit and abs(t - self.fit) * per_unit / DEPTH_GAIN < CATCH:
                t, kind = self.fit, "Scan depth"
        if kind is None:
            step = _internal(self.grid)
            if step > 1e-9:
                t = round(t / step) * step
                if self.centred:
                    t = max(t, step * 0.5)
        self.h = t
        self._apply()
        self._draw(view, None, c + n * t, kind, self._sizes(), axis=(c, c + n * t))
        cmds.refresh(currentView=True)

    # ---- a round part of a scan (the Cylinder on a dense mesh)
    def _scan_hit(self, view, x, y):
        """The scan under the pointer, when the Cylinder reads them."""
        if self.kind != "cylinder" or not self.read_scans or np is None:
            return None
        ro, rd = view.ray(x, y)
        hit = self._raycast(ro, rd)
        if hit is None or hit[4].numPolygons < SCAN_FACES:
            return None
        return hit

    def scan_drag(self, view, x, y):
        ro, rd = view.ray(x, y)
        hit = self._raycast(ro, rd)
        if hit is not None and hit[0] == self.scan[0]:
            self.p1 = hit[3]
        else:
            # off the scan (or over something else): on the plane through the
            # press, facing the camera
            den = rd * rd
            t = (om.MVector(self.p0 - ro) * rd) / den if den > 1e-12 else 0.0
            self.p1 = ro + rd * t
        d = self.p0.distanceTo(self.p1)
        f = lambda v: ("%.3f" % _ui(v)).rstrip("0").rstrip(".")
        self._draw_scan(view, self.p0, self.p1, "\u00d8 " + f(d) if d > 1e-9 else None)
        self.status.emit("Release on the other side of the rim")

    def scan_release(self, view, x, y):
        moved = math.hypot(x - self._press[0], y - self._press[1]) / view.scale
        path, fn = self.scan
        self.stage = self.scan = None
        if self.overlay:
            self.overlay.clear()
        if moved < 4.0:
            self.status.emit("Drag across the round part, from one side of its rim to the other")
            return None
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            P, N, h = self.scan_data(path, fn)
            res = read_round(P, N, h, _np3([self.p0])[0] * MM, _np3([self.p1])[0] * MM)
        except ValueError as e:
            self.status.emit(str(e))
            return None
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        return self.place_round(res)

    def scan_data(self, path, fn):
        """The scan's points and unit vertex normals (world, mm) and its grain
        (Forme's h: 1.5 x the square root of the mean triangle area, on a
        sample of faces), kept while the mesh does not move or change."""
        tr = cmds.listRelatives(path, parent=True, fullPath=True)[0]
        key = (fn.numVertices, fn.numPolygons,
               tuple(round(v, 6) for v in cmds.xform(tr, q=True, ws=True, matrix=True)))
        got = self._scans.get(path)
        if got is not None and got[0] == key:
            return got[1:]
        P = _np3(fn.getPoints(om.MSpace.kWorld)) * MM
        N = _np3(fn.getVertexNormals(False, om.MSpace.kWorld))
        N /= np.maximum(np.linalg.norm(N, axis=1), 1e-12)[:, None]
        nf = fn.numPolygons
        area = tris = 0.0
        for f in range(0, nf, max(1, nf // 4000)):
            ids = list(fn.getPolygonVertices(f))
            q = P[ids]
            for i in range(1, len(ids) - 1):
                area += 0.5 * np.linalg.norm(np.cross(q[i] - q[0], q[i + 1] - q[0]))
                tris += 1
        h = 1.5 * math.sqrt(area / max(tris, 1.0))
        self._scans[path] = (key, P, N, h)
        return P, N, h

    def place_round(self, res):
        """The read part's cylinders, one per step, in one undo step."""
        ax = om.MVector(*[float(v) for v in res["axis"]])
        e = om.MVector(1, 0, 0) if abs(ax.x) < 0.9 else om.MVector(0, 0, 1)
        e = (e - ax * (e * ax)).normal()
        f = e ^ ax
        cut = res["kind"] == "hole"
        made = []
        cmds.undoInfo(openChunk=True, chunkName="Forme Place scan")
        try:
            for i, (c, r, a, b) in enumerate(res["tiers"]):
                lo, hi = min(a, b), max(a, b)
                if cut and i == 0:
                    # a hole starts a little outside its rim (Forme)
                    hi += min(max(0.1 * r, 0.1), 0.5)
                c = om.MPoint(*[float(v) / MM for v in c]) + ax * (((lo + hi) * 0.5) / MM)
                node, hist = cmds.polyCylinder(ch=True, subdivisionsAxis=int(self.sides),
                                               subdivisionsHeight=1, subdivisionsCaps=0)
                cmds.setAttr(hist + ".radius", _ui(r / MM))
                cmds.setAttr(hist + ".height", _ui(max(hi - lo, 0.01) / MM))
                cmds.xform(node, worldSpace=True, matrix=[
                    e.x, e.y, e.z, 0, ax.x, ax.y, ax.z, 0, f.x, f.y, f.z, 0, c.x, c.y, c.z, 1])
                made.append(cmds.rename(node, "Hole#" if cut else "Boss#"))
            cmds.select(made, replace=True)
        finally:
            cmds.undoInfo(closeChunk=True)
        g = lambda v: ("%.2f" % _ui(v / MM)).rstrip("0").rstrip(".")
        self.status.emit("%s \u00b7 \u00d8 %s \u00b7 depth %s" % (
            "Hole" if cut else "Boss", " \u2192 ".join(g(2 * t[1]) for t in res["tiers"]), g(res["depth"])))
        self.refresh_meshes()
        self.done()
        return made

    def _follow_camera(self):
        ov, rd = self.overlay, self._redraw
        if ov is None or rd is None or not ov.isVisible():
            return
        if not (ov.loops or ov.marker or ov.text or ov.paths or ov.axis or ov.rings or ov.dots):
            return
        view = rd[1][0]
        try:
            v = view.view
            key = (str(v.modelViewMatrix()), str(v.projectionMatrix()), v.portWidth(), v.portHeight())
        except Exception:
            return
        if self._cams.get(id(view)) == key:
            return
        first = id(view) not in self._cams
        self._cams = {id(view): key}
        if first:
            return
        try:
            view.scale = float(v.portWidth()) / max(view.widget.width(), 1)
            view.ph = v.portHeight()
            rd[0](*rd[1])
        except Exception:
            self._redraw = None

    def _draw_scan(self, view, p0, p1, text):
        self._redraw = (self._draw_scan, (view, p0, p1, text))
        ov = self.overlay
        if ov is None:
            return
        ov.cover(view.widget)
        ov.loops, ov.axis, ov.marker, ov.text = [], None, None, None
        ov.paths, ov.dots, ov.rings = [], [], []
        a = view.logical(p0)
        if p1 is None or p0.distanceTo(p1) < 1e-9:
            ov.marker = (a[0], a[1], "Scan")
        else:
            b = view.logical(p1)
            ov.paths = [[a, b]]
            ov.dots = [a, b]
            ov.rings = [((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, math.hypot(b[0] - a[0], b[1] - a[1]) * 0.5)]
            if text:
                ov.text = (b[0], b[1], text)
        ov.update()

    def _eps(self):
        a, b = self._dims()
        return max(max(a, b, 1e-4) * 0.002, _internal(0.01))  # Maya: sizes >= 0.01

    def _span(self):
        """The shape's bottom and top along the plane's normal: pushed into a
        face it goes down from it."""
        eps = self._eps()
        h = self.h
        if abs(h) < eps:
            return (-eps, eps) if self.centred else (0.0, eps)
        if self.centred:
            return -abs(h), abs(h)
        return (0.0, h) if h > 0 else (h, 0.0)

    def commit(self):
        try:
            if abs(self.h) < 1e-7:
                self.cancel()
                return None
            if self.kind == "slot":
                self._commit_slot()
            else:
                self._apply()
            out = self.node
            cmds.select(out, replace=True)
        finally:
            self._end_chunk()
        self.stage = self.node = self.hist = None
        self.centred, self.fit, self.outline = False, None, []
        if self.overlay:
            self.overlay.clear()
        self.refresh_meshes()
        self.status.emit("Done · " + out.split("|")[-1])
        self.done()
        return out

    # ---- the Slot (Forme's slot.rs): its two ends dragged, then its width,
    # then its height as any shape
    def slot_drag(self, view, x, y, ctrl=False, shift=False):
        p, kind = self.snap(view, x, y, self.plane, ctrl)
        if p is None:
            return
        pl = self.plane
        v = p - self.p0
        if shift and v.length() > 1e-9:
            # its line level, upright or at 45 degrees on its plane
            ang = round(math.atan2(v * pl.az, v * pl.ax) / (math.pi / 4)) * (math.pi / 4)
            u = pl.ax * math.cos(ang) + pl.az * math.sin(ang)
            ln = max(v * u, 0.0)
            step = _internal(self.grid)
            if step > 1e-9:
                ln = round(ln / step) * step
            p = self.p0 + u * ln
        self.p1 = p
        self._draw_slot(view, kind)

    def slot_release(self, view, x, y):
        ln = self.p0.distanceTo(self.p1)
        a, b = view.project(self.p0), view.project(self.p1)
        if math.hypot(a[0] - b[0], a[1] - b[1]) / view.scale < 6.0:
            self.stage = None
            if self.overlay:
                self.overlay.clear()
            self.status.emit("Slot: drag from one end of the slot to the other, then set its width")
            return
        self.slot_w = ln / 3.0
        self.stage = "slot_width"
        self._draw_slot(view, None)
        self.status.emit("Move for the width, click")

    def slot_width(self, view, x, y):
        ro, rd = view.ray(x, y)
        q = self.plane.hit(ro, rd)
        if q is None:
            return
        e = om.MVector(self.p1 - self.p0).normal()
        s = (self.plane.n ^ e).normal()
        w = 2.0 * abs(om.MVector(q - self.p0) * s)
        step = _internal(self.grid)
        if step > 1e-9:
            w = round(w / step) * step
        self.slot_w = min(max(w, _internal(0.01)), self.p0.distanceTo(self.p1))
        self._draw_slot(view, None)

    def _slot_outline(self):
        pl = self.plane
        e = om.MVector(self.p1 - self.p0).normal()
        s = (pl.n ^ e).normal()
        c = self.p0 + om.MVector(self.p1 - self.p0) * 0.5
        return slot_outline(c, e, s, self.p0.distanceTo(self.p1), self.slot_w, max(int(self.sides) // 2, 2))

    def slot_set_width(self):
        """The width set: a flat preview (out of the undo queue), then the height."""
        pl = self.plane
        self.outline = self._slot_outline()
        self.h = 0.0
        verts, counts, conn = prism(self.outline, pl.n, 0.0, self._eps())

        def make():
            fn = om.MFnMesh()
            tr = fn.create(verts, counts, conn)
            name = cmds.rename(om.MFnDagNode(tr).fullPathName(), "Slot#")
            shape = cmds.listRelatives(name, shapes=True, fullPath=True)[0]
            cmds.sets(shape, edit=True, forceElement="initialShadingGroup")
            cmds.polySoftEdge(name, angle=30, ch=False)
            sel = om.MSelectionList()
            sel.add(shape)
            return name, om.MFnMesh(sel.getDagPath(0))
        self.node, self._preview_fn = _no_undo(make)
        self.stage = "height"
        if self.overlay:
            self.overlay.clear()
        self.status.emit("Move for the height, click to finish")

    def _commit_slot(self):
        """The preview replaced by the same prism made with commands, in one undo step."""
        lo, hi = self._span()
        n = self.plane.n
        bottom = [p + n * lo for p in self.outline]
        _no_undo(cmds.delete, self.node)
        self._preview_fn = None
        cmds.undoInfo(openChunk=True, chunkName="Forme Slot")
        self._chunk = True
        f = cmds.polyCreateFacet(point=[(_ui(p.x), _ui(p.y), _ui(p.z)) for p in bottom], ch=False)[0]
        cmds.polyExtrudeFacet(f + ".f[0]", keepFacesTogether=True, localTranslateZ=_ui(hi - lo), ch=False)
        cmds.polyCloseBorder(f, ch=False)
        cmds.polySoftEdge(f, angle=30, ch=False)
        cmds.xform(f, centerPivots=True)
        cmds.sets(f, edit=True, forceElement="initialShadingGroup")
        self.node = cmds.rename(f, "Slot#")

    def _draw_slot(self, view, kind):
        self._redraw = (self._draw_slot, (view, kind))
        ov = self.overlay
        if ov is None:
            return
        ov.cover(view.widget)
        ov.loops, ov.axis, ov.marker, ov.text, ov.rings = [], None, None, None, []
        if self.plane.mesh:
            ov.loops = [[view.logical(q) for q in loop] for loop in self.plane.loops if len(loop) <= 400]
        ln = self.p0.distanceTo(self.p1)
        f = lambda v: ("%.3f" % _ui(v)).rstrip("0").rstrip(".")
        b = view.logical(self.p1)
        if self.stage == "slot_width" or (self.slot_w > 0 and self.stage != "slot"):
            line = self._slot_outline()
            ov.paths = [[view.logical(q) for q in line + line[:1]]]
            ov.dots = []
            ov.text = (b[0], b[1], "L " + f(ln) + " · W " + f(self.slot_w))
        else:
            a = view.logical(self.p0)
            ov.paths = [[a, b]]
            ov.dots = [a, b]
            ov.text = (b[0], b[1], "L " + f(ln)) if ln > 1e-9 else None
        if kind:
            ov.marker = (b[0], b[1], kind)
        ov.update()

    def cancel(self):
        if self.stage is None:
            return
        try:
            if self.node and cmds.objExists(self.node):
                if self._preview_fn is not None:
                    _no_undo(cmds.delete, self.node)
                else:
                    cmds.delete(self.node)
        finally:
            self._end_chunk()
        self._preview_fn = None
        self.centred, self.fit, self.outline, self.slot_w = False, None, [], 0.0
        self.stage = self.node = self.hist = self.scan = None
        if self.overlay:
            self.overlay.clear()
        self.status.emit("Cancelled")

    def _end_chunk(self):
        if self._chunk:
            cmds.undoInfo(closeChunk=True)
            self._chunk = False

    # ---- the shape
    def _shape(self):
        s = cmds.listRelatives(self.node, shapes=True, fullPath=True) if self.node else None
        return s[0] if s else None

    def _centre(self):
        pl = self.plane
        if self.kind == "slot":
            c = om.MVector()
            for p in self.outline:
                c += om.MVector(p)
            return om.MPoint(c / max(len(self.outline), 1))
        if self.kind == "cylinder":
            return om.MPoint(self.p0)
        v = self.p1 - self.p0
        return self.p0 + pl.ax * ((v * pl.ax) * 0.5) + pl.az * ((v * pl.az) * 0.5)

    def _dims(self):
        pl = self.plane
        v = self.p1 - self.p0
        if self.kind == "cylinder":
            r = om.MVector(v - pl.n * (v * pl.n)).length()
            return r, r
        return abs(v * pl.ax), abs(v * pl.az)

    def _sizes(self):
        a, b = self._dims()
        h = abs(self.h)
        f = lambda v: ("%.3f" % _ui(v)).rstrip("0").rstrip(".")
        if self.kind == "cylinder":
            s = "R " + f(a)
        else:
            s = f(a) + " × " + f(b)
        if self.kind == "plane":
            return s
        if self.centred and (self.stage == "height" or h > 0):
            s += " · D " + f(2 * h)
        elif self.stage == "height" or h > 0:
            s += " · H " + ("-" if self.h < 0 else "") + f(h)
        return s

    def _apply(self):
        pl = self.plane
        lo, hi = self._span()
        if self.kind == "slot":
            verts = prism(self.outline, pl.n, lo, hi)[0]
            self._preview_fn.setPoints(om.MPointArray(verts), om.MSpace.kWorld)
            self._preview_fn.updateSurface()
            return
        if self.kind == "plane":
            lo = hi = 0.0
        a, b = self._dims()
        eps = self._eps()
        c = self._centre() + pl.n * ((lo + hi) * 0.5)
        ax, n, az = pl.ax, pl.n, pl.az
        cmds.xform(self.node, worldSpace=True, matrix=[
            ax.x, ax.y, ax.z, 0, n.x, n.y, n.z, 0, az.x, az.y, az.z, 0,
            c.x, c.y, c.z, 1])
        if self.kind == "plane":
            cmds.setAttr(self.hist + ".width", _ui(max(a, eps)))
            cmds.setAttr(self.hist + ".height", _ui(max(b, eps)))
            return
        if self.kind == "cube":
            cmds.setAttr(self.hist + ".width", _ui(max(a, eps)))
            cmds.setAttr(self.hist + ".depth", _ui(max(b, eps)))
        else:
            cmds.setAttr(self.hist + ".radius", _ui(max(a, eps)))
        cmds.setAttr(self.hist + ".height", _ui(hi - lo))

    # ---- drawing
    def _disc(self, view, plane, p):
        """The plane under the pointer as a disc about WORK_PLANE_PX wide on
        screen, round its point: screen points, centre, radius."""
        c = om.MPoint(p) if p is not None else om.MPoint(plane.o)
        ref = _internal(1.0)
        a, b = view.project(c), view.project(c + plane.ax * ref)
        per_unit = math.hypot(a[0] - b[0], a[1] - b[1]) / view.scale / ref
        if per_unit < 1e-9:
            return None
        r = WORK_PLANE_PX / per_unit
        pts = []
        for i in range(48):
            t = 2 * math.pi * i / 48.0
            pts.append(view.logical(c + plane.ax * (r * math.cos(t)) + plane.az * (r * math.sin(t))))
        cx, cy = view.logical(c)
        return pts, (cx, cy), max(math.hypot(x - cx, y - cy) for x, y in pts)

    def _draw(self, view, plane, p, kind, text, axis=None):
        self._redraw = (self._draw, (view, plane, p, kind, text, axis))
        ov = self.overlay
        if ov is None:
            return
        ov.cover(view.widget)
        ov.loops = []
        ov.disc = self._disc(view, plane, p) if plane is not None else None
        if plane is not None and plane.mesh:
            for loop in plane.loops:
                if len(loop) <= 400:
                    ov.loops.append([view.logical(q) for q in loop])
        ov.marker = ov.text = ov.axis = None
        if p is not None:
            x, y = view.logical(p)
            if kind:
                ov.marker = (x, y, kind)
            if text:
                ov.text = (x, y, text)
        if axis:
            ov.axis = (view.logical(axis[0]), view.logical(axis[1]))
        ov.update()

    # ---- Qt events
    def eventFilter(self, obj, ev):
        try:
            return self._handle(obj, ev)
        except Exception:
            traceback.print_exc()
            try:
                self.cancel()
            except Exception:
                pass
            return False

    def _handle_place(self, obj, ev):
        E = QtCore.QEvent
        t = ev.type()
        if t == E.KeyPress:
            k = ev.key()
            if k == QtCore.Qt.Key_Escape:
                self.stop()
                return True
            if k in (QtCore.Qt.Key_BracketLeft, QtCore.Qt.Key_BracketRight):
                self.turn(-15.0 if k == QtCore.Qt.Key_BracketLeft else 15.0, view_under_pointer())
                return True
            return False
        if t not in (E.MouseMove, E.MouseButtonPress, E.MouseButtonRelease, E.MouseButtonDblClick):
            return False
        if not isinstance(obj, QtWidgets.QWidget):
            return False
        mods = ev.modifiers()
        if t == E.MouseButtonPress and mods & QtCore.Qt.AltModifier:
            self._nav = True
        if self._nav:
            if t == E.MouseButtonRelease and ev.buttons() == QtCore.Qt.NoButton:
                self._nav = False
            return False
        if self._swallow and t in (E.MouseButtonRelease, E.MouseButtonDblClick):
            if t == E.MouseButtonRelease:
                self._swallow = False
            return True
        view = view_under_pointer()
        over = view is not None and (obj is view.widget or view.widget.isAncestorOf(obj))
        if self._drop and view is not None:
            # a tile dragged: its release over a face places it there, once
            x, y = view.port(view.widget.mapFromGlobal(QtGui.QCursor.pos()))
            if t == E.MouseMove:
                self.place_hover(view, x, y)
                return False
            if t == E.MouseButtonRelease:
                self._drop = False
                self.place_hover(view, x, y)
                self.place_here()
                self.done()
                return False
        if t == E.MouseButtonRelease:
            self._drop = False
        if not over:
            return False
        x, y = view.port(view.widget.mapFromGlobal(QtGui.QCursor.pos()))
        ctrl, shift = bool(mods & QtCore.Qt.ControlModifier), bool(mods & QtCore.Qt.ShiftModifier)
        if t == E.MouseMove:
            self.place_hover(view, x, y, ctrl, shift)
            return False
        if t in (E.MouseButtonPress, E.MouseButtonDblClick):
            self._swallow = True
            if ev.button() == QtCore.Qt.LeftButton:
                if t == E.MouseButtonPress:
                    self.place_here()
            else:
                self.stop()
            return True
        return False

    def _handle(self, obj, ev):
        E = QtCore.QEvent
        t = ev.type()
        if self.kind is None:
            return False
        if self.kind == "place":
            return self._handle_place(obj, ev)
        if t == E.KeyPress:
            if ev.key() == QtCore.Qt.Key_Escape:
                if self.stage:
                    self.cancel()
                else:
                    self.stop()
                return True
            return False
        if t not in (E.MouseMove, E.MouseButtonPress, E.MouseButtonRelease, E.MouseButtonDblClick):
            return False
        if not isinstance(obj, QtWidgets.QWidget):
            return False
        mods = ev.modifiers()
        alt = bool(mods & QtCore.Qt.AltModifier)
        ctrl = bool(mods & QtCore.Qt.ControlModifier)
        left = ev.button() == QtCore.Qt.LeftButton
        # Alt: Maya's camera, from the press to the release
        if t == E.MouseButtonPress and alt and self.stage != "height":
            self._nav = True
        if self._nav:
            if t == E.MouseButtonRelease and ev.buttons() == QtCore.Qt.NoButton:
                self._nav = False
            return False
        if self._swallow and t in (E.MouseButtonRelease, E.MouseButtonDblClick):
            if t == E.MouseButtonRelease:
                self._swallow = False
            return True
        view = view_under_pointer()
        if view is None or not (obj is view.widget or view.widget.isAncestorOf(obj)):
            if self.stage is None and self.overlay and t == E.MouseMove:
                self.overlay.clear()
            return False
        x, y = view.port(view.widget.mapFromGlobal(QtGui.QCursor.pos()))
        if self.stage is None:
            if t == E.MouseMove and ev.buttons() == QtCore.Qt.NoButton:
                self.hover(view, x, y, ctrl)
                return False
            if t in (E.MouseButtonPress, E.MouseButtonDblClick) and left:
                return self.press(view, x, y, ctrl)
            return False
        if self.stage == "scan":
            if t == E.MouseMove:
                self.scan_drag(view, x, y)
            elif t == E.MouseButtonRelease and left:
                self.scan_release(view, x, y)
            elif t == E.MouseButtonPress and not left:
                self.cancel()
                self._swallow = True
            return True
        if self.stage == "slot":
            if t == E.MouseMove:
                self.slot_drag(view, x, y, ctrl, bool(mods & QtCore.Qt.ShiftModifier))
            elif t == E.MouseButtonRelease and left:
                self.slot_release(view, x, y)
            elif t == E.MouseButtonPress and not left:
                self.cancel()
                self._swallow = True
            return True
        if self.stage == "slot_width":
            if t == E.MouseMove:
                self.slot_width(view, x, y)
            elif t in (E.MouseButtonPress, E.MouseButtonDblClick):
                self._swallow = True
                if left:
                    self.slot_set_width()
                else:
                    self.cancel()
            return True
        if self.stage == "base":
            if t == E.MouseMove:
                self.drag(view, x, y, ctrl)
            elif t == E.MouseButtonRelease and left:
                self.release(view, x, y, ctrl)
            elif t == E.MouseButtonPress and not left:
                self.cancel()
                self._swallow = True
            return True
        if self.stage == "height":
            if t == E.MouseMove:
                self.height(view, x, y, ctrl)
            elif t in (E.MouseButtonPress, E.MouseButtonDblClick):
                self._swallow = True
                if left:
                    self.commit()
                else:
                    self.cancel()
            return True
        return False


# --------------------------------------------------------------------------
# The scan, as Forme's reference: one at a time (a new one replaces it),
# grey, locked (it cannot be picked or moved, the tools still read it),
# shown / hidden, solid / Ghost (seen through). Maya: a group, a display
# layer (Reference = locked) and its own material.
# --------------------------------------------------------------------------
SCAN_GROUP = "Forme_Scan"
SCAN_LAYER = "Forme_Scan_layer"
SCAN_MAT = "Forme_Scan_MAT"
SCAN_GREY = (0.30, 0.315, 0.345)   # Forme's REF_GREY
GHOST = 0.75                        # the Ghost's transparency
LAST_SCAN_VAR = "formePlaceLastScan"
ORANGE_MAT = "Forme_Orange_MAT"
ORANGE = (0.86, 0.40, 0.12)
ORANGE_SEE = 0.55                   # the orange's transparency (its opacity: 1 - this)


def _material(name, colour, transparency):
    """A lambert and its shading group, made once (found by name after)."""
    if not cmds.objExists(name):
        cmds.shadingNode("lambert", asShader=True, name=name)
        sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=name + "SG")
        cmds.connectAttr(name + ".outColor", sg + ".surfaceShader", force=True)
    cmds.setAttr(name + ".color", *colour, type="double3")
    cmds.setAttr(name + ".transparency", transparency, transparency, transparency, type="double3")
    sg = (cmds.listConnections(name + ".outColor", type="shadingEngine") or [None])[0]
    return sg


def _standard_material(name, colour, transparency):
    """A standardSurface and its shading group, made once; an older shader
    of that name (a lambert) is replaced in its group."""
    old_sg = None
    if cmds.objExists(name) and cmds.nodeType(name) != "standardSurface":
        old_sg = (cmds.listConnections(name + ".outColor", type="shadingEngine") or [None])[0]
        cmds.delete(name)
    if not cmds.objExists(name):
        cmds.shadingNode("standardSurface", asShader=True, name=name)
        sg = old_sg or cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=name + "SG")
        cmds.connectAttr(name + ".outColor", sg + ".surfaceShader", force=True)
    cmds.setAttr(name + ".base", 0.9)
    cmds.setAttr(name + ".baseColor", *colour, type="double3")
    cmds.setAttr(name + ".specular", 0.3)
    cmds.setAttr(name + ".specularRoughness", 0.45)
    see = 1.0 - transparency
    cmds.setAttr(name + ".opacity", see, see, see, type="double3")
    return (cmds.listConnections(name + ".outColor", type="shadingEngine") or [None])[0]


def forme_docs_dir():
    """Forme NURBS's documents (files.rs::documents_dir)."""
    d = os.environ.get("FORME_DOCS")
    if d:
        return d
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    return os.path.join(home, "Documents", "Forme NURBS")


def _forme_app_reference(timeout=0.6):
    """The reference the running Forme NURBS has (its link on
    127.0.0.1:47830, remote.rs: one JSON line per request), or None."""
    import json
    import socket
    port = int(os.environ.get("FORME_NURBS_PORT", "47830"))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as c:
            c.settimeout(timeout * 4)
            c.sendall(b'{"method": "status", "params": {}}\n')
            buf = b""
            while not buf.endswith(b"\n"):
                part = c.recv(65536)
                if not part:
                    break
                buf += part
        ok = (json.loads(buf.decode("utf-8")) or {}).get("ok") or {}
        ref = ok.get("reference") or {}
        return ref.get("path") or ok.get("reference_loading")
    except Exception:
        return None


def forme_scan_path():
    """The scan Forme has as its reference: the one open in the running app,
    else the one of its session file (its scene), else of its most recent
    document, else the last scan imported here. None when there is none or
    its file is gone."""
    import glob
    import json
    p = _forme_app_reference()
    if p and os.path.exists(p):
        return p
    d = forme_docs_dir()
    session = os.path.join(d, "Session.fnurbs")
    docs = sorted(glob.glob(os.path.join(d, "*.fnurbs")), key=os.path.getmtime, reverse=True)
    for p in ([session] if os.path.exists(session) else []) + [q for q in docs if q != session]:
        try:
            with open(p, "r") as f:
                ref = (json.load(f) or {}).get("reference") or {}
        except Exception:
            continue
        path = ref.get("path") if isinstance(ref, dict) else None
        if path and os.path.exists(path):
            return path
    last = cmds.optionVar(q=LAST_SCAN_VAR) if cmds.optionVar(exists=LAST_SCAN_VAR) else None
    return last if last and os.path.exists(last) else None


def scan_exists():
    return cmds.objExists(SCAN_GROUP)


def import_scan(path=None):
    """Imports a mesh (.obj, .fbx, .ma / .mb) as the scan: the one there was
    goes, the new one is grey, locked and framed. Maya's file import cannot be
    undone, so the whole import is left out of the undo queue, which is
    flushed (Ctrl+Z never leaves a half-imported scan); the scan's ✕ removes
    it."""
    if path is None:
        got = cmds.fileDialog2(caption="Import scan", fileMode=1, okCaption="Import",
                               fileFilter="Meshes (*.obj *.fbx *.ma *.mb);;OBJ (*.obj);;All files (*.*)")
        if not got:
            return None
        path = got[0]
    ext = os.path.splitext(path)[1].lower()
    kind = {".obj": "OBJ", ".fbx": "FBX", ".ma": "mayaAscii", ".mb": "mayaBinary"}.get(ext)
    if kind == "OBJ":
        cmds.loadPlugin("objExport", quiet=True)
    elif kind == "FBX":
        cmds.loadPlugin("fbxmaya", quiet=True)
    undo_on = cmds.undoInfo(q=True, state=True)
    cmds.undoInfo(stateWithoutFlush=False)
    try:
        if scan_exists():
            cmds.delete(SCAN_GROUP)
        before = set(cmds.ls(assemblies=True, long=True))
        kw = dict(i=True, ignoreVersion=True, mergeNamespacesOnClash=True, namespace="scan")
        if kind:
            kw["type"] = kind
        if kind == "OBJ":
            kw["options"] = "mo=0"
        cmds.file(path, **kw)
        top = [n for n in cmds.ls(assemblies=True, long=True) if n not in before]
        meshes = [n for n in top if cmds.listRelatives(n, allDescendents=True, type="mesh")]
        if not meshes:
            if top:
                cmds.delete(top)
            raise RuntimeError("No mesh in " + os.path.basename(path))
        grp = cmds.group(meshes, name=SCAN_GROUP, world=True)
        cmds.optionVar(stringValue=(LAST_SCAN_VAR, path))
        cmds.addAttr(grp, longName="formeScan", dataType="string")
        cmds.setAttr(grp + ".formeScan", path, type="string")
        shapes = cmds.listRelatives(grp, allDescendents=True, type="mesh", fullPath=True) or []
        cmds.sets(shapes, edit=True, forceElement=_material(SCAN_MAT, SCAN_GREY, 0.0))
        if not cmds.objExists(SCAN_LAYER):
            cmds.createDisplayLayer(name=SCAN_LAYER, empty=True, noRecurse=True)
        cmds.editDisplayLayerMembers(SCAN_LAYER, grp, noRecurse=True)
        cmds.setAttr(SCAN_LAYER + ".visibility", 1)
        cmds.setAttr(SCAN_LAYER + ".displayType", 2)
        cmds.select(clear=True)
    finally:
        if undo_on:
            cmds.undoInfo(stateWithoutFlush=True)
            cmds.flushUndo()
    try:
        cmds.viewFit(SCAN_GROUP, allObjects=False)
    except Exception:
        pass
    return SCAN_GROUP


def scan_state():
    """(shown, ghost, locked), or None without a scan."""
    if not scan_exists():
        return None
    shown = bool(cmds.getAttr(SCAN_LAYER + ".visibility")) if cmds.objExists(SCAN_LAYER) else True
    ghost = cmds.objExists(SCAN_MAT) and cmds.getAttr(SCAN_MAT + ".transparencyR") > 0.01
    locked = cmds.objExists(SCAN_LAYER) and cmds.getAttr(SCAN_LAYER + ".displayType") == 2
    return shown, bool(ghost), bool(locked)


def scan_set(shown=None, ghost=None, locked=None):
    if not scan_exists():
        return None
    if not cmds.objExists(SCAN_LAYER):
        cmds.createDisplayLayer(name=SCAN_LAYER, empty=True, noRecurse=True)
        cmds.editDisplayLayerMembers(SCAN_LAYER, SCAN_GROUP, noRecurse=True)
    if shown is not None:
        cmds.setAttr(SCAN_LAYER + ".visibility", int(bool(shown)))
    if ghost is not None:
        _material(SCAN_MAT, SCAN_GREY, GHOST if ghost else 0.0)
    if locked is not None:
        cmds.setAttr(SCAN_LAYER + ".displayType", 2 if locked else 0)
    return scan_state()


def remove_scan():
    if scan_exists():
        cmds.delete(SCAN_GROUP)


def orange_shader(nodes=None):
    """The orange see-through material (made once), on the selected meshes
    (or `nodes`); faces picked get it alone. Returns what got it."""
    nodes = nodes if nodes is not None else cmds.ls(selection=True, long=True)
    sg = _standard_material(ORANGE_MAT, ORANGE, ORANGE_SEE)
    targets = []
    for n in nodes or []:
        if "." in n:                      # components: faces
            targets.append(n)
        elif cmds.nodeType(n) == "mesh":
            targets.append(n)
        else:
            targets += cmds.listRelatives(n, allDescendents=True, type="mesh", fullPath=True) or []
    targets = [t for t in targets if "." in t or not cmds.getAttr(t + ".intermediateObject")]
    if targets:
        cmds.sets(targets, edit=True, forceElement=sg)
    return targets


def round_to_world(n, step):
    """n rounded to the world: its slope from the ground and its heading
    round Y, each to a multiple of `step` degrees (90: one of the six axes)."""
    step = max(float(step), 0.1)
    n = om.MVector(n).normal()
    el = math.degrees(math.asin(max(-1.0, min(1.0, n.y))))
    el = max(-90.0, min(90.0, round(el / step) * step))
    if abs(abs(el) - 90.0) < 1e-6:
        return om.MVector(0, 1 if el > 0 else -1, 0)
    hd = round(math.degrees(math.atan2(n.x, n.z)) / step) * step
    ce, se = math.cos(math.radians(el)), math.sin(math.radians(el))
    v = om.MVector(ce * math.sin(math.radians(hd)), se, ce * math.cos(math.radians(hd)))
    # snap the zeros (a cos of 90 degrees is 6e-17)
    return om.MVector(*[0.0 if abs(c) < 1e-12 else c for c in (v.x, v.y, v.z)]).normal()


def world_x_on(n):
    """The world's X laid on the plane of normal n (Z when n is along X)."""
    for a in (om.MVector(1, 0, 0), om.MVector(0, 0, 1)):
        v = a - n * (a * n)
        if v.length() > 0.2:
            return v.normal()
    return om.MVector(0, 1, 0)


# --------------------------------------------------------------------------
# The Library, as Forme's (library.rs): samples (a bolt, a rivet, a vent, a
# boss, and the selections saved) placed with clicks on the faces. A sample
# is kept in a frame of its own: its base's middle at the origin, +Y its up.
# Placing: its up along the face's normal, a point of interest (a hole's or
# a face's centre, a middle) catches it, [ ] turn it by 15 degrees, Ctrl held
# turns it freely, Shift held scales it, Esc or a right click ends; a tile
# dragged onto a face places it there.
# --------------------------------------------------------------------------
PREVIEW = "FormePlace_preview"
THUMB = 84


def library_dir():
    d = os.path.join(cmds.internalVar(userAppDir=True), "forme_library")
    if not os.path.isdir(d):
        os.makedirs(d)
    return d


def _mm(v):
    """Millimetres to the scene's unit."""
    return _ui(v / MM)


def _top_face(node):
    sel = om.MSelectionList()
    sel.add(node)
    fn = om.MFnMesh(sel.getDagPath(0).extendToShape())
    best = max(range(fn.numPolygons), key=lambda f: fn.getPolygonNormal(f, om.MSpace.kWorld).y)
    return "%s.f[%d]" % (node, best)


def _build_socket_bolt():
    head = cmds.polyCylinder(r=_mm(5), h=_mm(4), sa=24, sh=1, sc=0, ch=False)[0]
    cmds.move(0, _mm(2), 0, head)
    top = _top_face(head)
    cmds.polyExtrudeFacet(top, offset=_mm(2.2), ch=False)
    cmds.polyExtrudeFacet(top, localTranslateZ=-_mm(2.5), ch=False)
    return [head]


def _build_rivet():
    r = cmds.polySphere(r=_mm(4), sa=24, sh=12, ch=False)[0]
    cmds.scale(1, 0.45, 1, r)
    return [r]


def _build_vent():
    out = []
    for k in (-1, 0, 1):
        line = slot_outline(om.MPoint(0, 0, _internal(_mm(7 * k))), om.MVector(1, 0, 0), om.MVector(0, 0, -1),
                            _internal(_mm(20)), _internal(_mm(4)), 8)
        f = cmds.polyCreateFacet(point=[(_ui(p.x), _ui(p.y), _ui(p.z)) for p in line], ch=False)[0]
        ny = float(cmds.polyInfo(f + ".f[0]", faceNormals=True)[0].split()[3])
        if ny < 0:
            cmds.polyNormal(f, normalMode=0, userNormalMode=0, ch=False)
        cmds.polyExtrudeFacet(f + ".f[0]", localTranslateZ=_mm(2), ch=False)
        cmds.polyCloseBorder(f, ch=False)
        out.append(f)
    return out


def _build_boss():
    a = cmds.polyCylinder(r=_mm(6), h=_mm(3), sa=38, sh=1, sc=0, ch=False)[0]
    cmds.move(0, _mm(1.5), 0, a)
    b = cmds.polyCylinder(r=_mm(3.5), h=_mm(3), sa=38, sh=1, sc=0, ch=False)[0]
    cmds.move(0, _mm(4.5), 0, b)
    return [a, b]


BUILTIN = [("Socket bolt", _build_socket_bolt), ("Rivet", _build_rivet), ("Vent", _build_vent),
           ("Boss", _build_boss)]


def library_samples():
    """(name, builder or .ma path): those that come with the tool, then the
    saved ones by name."""
    out = list(BUILTIN)
    d = library_dir()
    own = sorted((f for f in os.listdir(d) if f.lower().endswith(".ma")), key=lambda f: f.lower())
    out += [(os.path.splitext(f)[0], os.path.join(d, f)) for f in own]
    return out


def _sample_tris(group, limit=20000):
    """The triangles of the meshes under a group (world points)."""
    tris = []
    for shape in cmds.listRelatives(group, allDescendents=True, type="mesh", fullPath=True) or []:
        if cmds.getAttr(shape + ".intermediateObject"):
            continue
        sel = om.MSelectionList()
        sel.add(shape)
        fn = om.MFnMesh(sel.getDagPath(0))
        pts = fn.getPoints(om.MSpace.kWorld)
        _, ids = fn.getTriangles()
        for i in range(0, len(ids) - 2, 3):
            tris.append((pts[ids[i]], pts[ids[i + 1]], pts[ids[i + 2]]))
            if len(tris) >= limit:
                return tris
    return tris


def render_thumb(tris, size=THUMB):
    """A sample drawn shaded from three quarters above (Forme's tiles)."""
    img = QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.transparent)
    if not tris:
        return QtGui.QPixmap.fromImage(img)
    cy, sy = math.cos(math.radians(-35)), math.sin(math.radians(-35))
    cp, sp = math.cos(math.radians(28)), math.sin(math.radians(28))

    def view(p):
        x, y, z = p.x * cy + p.z * sy, p.y, -p.x * sy + p.z * cy
        return x, y * cp - z * sp, y * sp + z * cp
    light = om.MVector(0.35, 0.85, 0.4).normal()
    flat = []
    for a, b, c in tris:
        nrm = om.MVector(b - a) ^ om.MVector(c - a)
        ln = nrm.length()
        # a degenerate or broken triangle (a NaN would reach int() below)
        if not math.isfinite(ln) or ln < 1e-12:
            continue
        nrm = nrm / ln
        lit = nrm * light
        if not math.isfinite(lit):
            continue
        va, vb, vc = view(a), view(b), view(c)
        if not all(math.isfinite(v) for q in (va, vb, vc) for v in q):
            continue
        # the side facing the eye only (the eye looks down -z in view space)
        if (vb[0] - va[0]) * (vc[1] - va[1]) - (vb[1] - va[1]) * (vc[0] - va[0]) <= 0:
            continue
        flat.append(((va[2] + vb[2] + vc[2]) / 3.0, (va, vb, vc), max(lit, 0.0)))
    if not flat:
        return QtGui.QPixmap.fromImage(img)
    xs = [q[0] for f in flat for q in f[1]]
    ys = [q[1] for f in flat for q in f[1]]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1e-9)
    k = size * 0.8 / span
    ox, oy = (max(xs) + min(xs)) * 0.5, (max(ys) + min(ys)) * 0.5
    p = QtGui.QPainter(img)
    try:
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtCore.Qt.NoPen)
        for _, pts, lit in sorted(flat, key=lambda f: f[0]):
            g = int(70 + 175 * (0.25 + 0.75 * min(lit, 1.0)))
            p.setBrush(QtGui.QColor(g, g + 2, min(g + 6, 255)))
            poly = QtGui.QPolygonF([QtCore.QPointF(size * 0.5 + (q[0] - ox) * k, size * 0.5 - (q[1] - oy) * k)
                                    for q in pts])
            p.drawPolygon(poly)
    finally:
        # a painter left open on the image aborts Qt (and Maya) when freed
        p.end()
    return QtGui.QPixmap.fromImage(img)


def _load_sample(src):
    """The sample made in the scene, under a group at the origin (out of the
    undo queue); its group."""
    def make():
        before = set(cmds.ls(assemblies=True, long=True))
        if callable(src):
            tops = src()
        else:
            cmds.file(src, i=True, type="mayaAscii", ignoreVersion=True, defaultNamespace=True,
                      preserveReferences=False)
            tops = [n for n in cmds.ls(assemblies=True, long=True) if n not in before]
        grp = cmds.group(tops, name=PREVIEW, world=True) if tops else cmds.group(empty=True, name=PREVIEW)
        cmds.xform(grp, pivots=(0, 0, 0), worldSpace=True)
        return grp
    return _no_undo(make)


def sample_thumb(name, src):
    """Its tile's picture (made once, kept as a .png beside it)."""
    d = library_dir()
    png = os.path.join(d, ("_builtin%s_" % VERSION if callable(src) else "") + name + ".png")
    if os.path.exists(png):
        pm = QtGui.QPixmap(png)
        if not pm.isNull():
            return pm
    try:
        grp = _load_sample(src)
    except Exception:
        return QtGui.QPixmap()
    try:
        pm = render_thumb(_sample_tris(grp))
    except Exception:
        pm = QtGui.QPixmap()
    finally:
        _no_undo(cmds.delete, grp)
    if pm.isNull():
        return pm
    pm.save(png)
    return pm


def save_sample(name, nodes=None):
    """The selected objects saved as a sample: their base's middle at the
    origin (the box's centre, at its bottom), world +Y its up."""
    nodes = nodes or cmds.ls(selection=True, long=True, transforms=True)
    nodes = [n for n in nodes if cmds.listRelatives(n, allDescendents=True, type="mesh")]
    if not nodes:
        raise RuntimeError("Select the objects to save first")
    safe = "".join(ch for ch in name if ch.isalnum() or ch in " _-").strip() or "Sample"
    path = os.path.join(library_dir(), safe + ".ma")
    bb = cmds.exactWorldBoundingBox(nodes)
    piv = ((bb[0] + bb[3]) * 0.5, bb[1], (bb[2] + bb[5]) * 0.5)
    keep = cmds.ls(selection=True, long=True)

    def make():
        dup = cmds.duplicate(nodes, returnRootsOnly=True, upstreamNodes=False)
        grp = cmds.group(dup, name="FormeSample", world=True)
        cmds.xform(grp, worldSpace=True, translation=(-piv[0], -piv[1], -piv[2]))
        cmds.makeIdentity(grp, apply=True, translate=True)
        kids = cmds.listRelatives(grp, children=True, fullPath=True) or []
        tops = cmds.parent(kids, world=True) if kids else []
        cmds.delete(grp)
        cmds.select(tops, replace=True)
        cmds.file(path, exportSelected=True, type="mayaAscii", force=True, preserveReferences=False,
                  constructionHistory=False, channels=False, constraints=False, expressions=False,
                  shader=True)
        tris = []
        for t in tops:
            tris += _sample_tris(t)
        cmds.delete(tops)
        return tris
    tris = _no_undo(make)
    log = None
    if keep:
        cmds.select(keep, replace=True)
    else:
        cmds.select(clear=True)
    try:
        render_thumb(tris).save(os.path.splitext(path)[0] + ".png")
    except Exception as e:
        log = str(e)
    if log:
        cmds.warning("Forme Place: no picture for " + safe + " (" + log + ")")
    return path


def delete_sample(path):
    for p in (path, os.path.splitext(path)[0] + ".png"):
        if os.path.exists(p):
            os.remove(p)


# --------------------------------------------------------------------------
# Rebuild (a first try): a hard-surface scan read as a modeller would rebuild
# it by hand, not a dense remesh. Three blocks, kept apart to be merged later:
#   1. planes: flat regions facing a world axis (within a few degrees), laid
#      on that axis, as n-gons (what the scan meant, not its wobble);
#   2. holding bevels: small rounds between two planes, not rebuilt: the
#      planes run to their meeting line, kept as a green edge for a bevel
#      at the end, as in normal modelling;
#   3. form bevels: larger rounds, rebuilt as strips of 8 rows (blue), the
#      planes stopping at their tangent lines.
# numpy only (Maya's Python has no scipy). Units: mm.
# --------------------------------------------------------------------------

RB_PLANE_TOL = 7.0      # degrees from a world axis
RB_MIN_PLANE = 20.0     # mm2
RB_SMOOTH_MM = 1.3      # mm: how far the normals are averaged (the scan's speckle)
RB_GROW = 8.0           # mm: how far the planes are grown into the rest
RB_HOLD_R = 2.5         # mm: below, a holding bevel
RB_FORM_R_MAX = 25.0    # mm: above, not believed
RB_SEGMENTS = 8
RB_CELL = 0.25          # mm: the raster an outline is read on
RB_SIMPLIFY = 0.8       # mm: outline tolerance (a hand-made outline, not the scan's wobble)
RB_ON_PLANE = 0.45      # mm: a face this near a plane is on it
RB_SPLIT = 0.5          # mm: a region spread over more is split by depth
RB_MERGE = 0.45         # mm: patches of one axis this near in depth are one plane
RB_THIN = 1.5           # mm: a tail or a slit thinner than this is not drawn
RB_DETAIL = 3.0         # mm: what stands lower on a plane is a detail: the plane runs under it
RB_CYL_MAX = 40.0       # mm: the largest round wall looked for
RB_FINE_R = 3.8         # mm: a round wall this large is cut in 4 x RB_SEGMENTS sides; half under, a quarter under half
RB_BEND = 0.035         # 1 / mm: a region bending more than this is not a plane
RB_SYM_MIN = 0.8        # the share of the scan that must fall on itself, mirrored, to call it symmetric

RB_AX = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float)




# --------------------------------------------------------------------- mesh
class RbMesh(object):
    def __init__(self, V, F):
        self.V, self.F = np.asarray(V, float), np.asarray(F, np.int64)
        a, b, c = (self.V[self.F[:, i]] for i in range(3))
        n = np.cross(b - a, c - a)
        self.A = np.linalg.norm(n, axis=1) * 0.5
        self.N = n / (2 * self.A + 1e-15)[:, None]
        self.C = (a + b + c) / 3.0
        nv = len(self.V)
        E = np.sort(np.stack([self.F[:, [0, 1]], self.F[:, [1, 2]], self.F[:, [2, 0]]], 1).reshape(-1, 2), 1)
        key = E[:, 0] * nv + E[:, 1]
        o = np.argsort(key, kind="stable")
        ks = key[o]
        same = np.nonzero(ks[1:] == ks[:-1])[0]
        self.fa, self.fb = o[same] // 3, o[same + 1] // 3
        self.el = np.linalg.norm(self.C[self.fa] - self.C[self.fb], axis=1)
        self.nf = len(self.F)

    def nb_sum(self, X):
        out = X.copy()
        for d in range(X.shape[1]):
            out[:, d] += np.bincount(self.fa, X[self.fb, d], self.nf) + np.bincount(self.fb, X[self.fa, d], self.nf)
        return out

    def smooth_normals(self, reach=RB_SMOOTH_MM):
        # one pass reaches one ring: about reach^2 / ring^2 passes (a walk)
        passes = int(min(max((reach / max(float(np.mean(self.el)), 1e-6)) ** 2, 2), 80))
        Ns = self.N * self.A[:, None]
        for _ in range(passes):
            Ns = self.nb_sum(Ns)
            Ns /= np.linalg.norm(Ns, axis=1)[:, None] + 1e-15
        self.Ns = Ns
        return Ns

    def components(self, edge_mask):
        L = np.arange(self.nf)
        a, b = self.fa[edge_mask], self.fb[edge_mask]
        while True:
            la, lb = L[a], L[b]
            ch = la != lb
            if not ch.any():
                return L
            m = np.minimum(la[ch], lb[ch])
            np.minimum.at(L, la[ch], m)
            np.minimum.at(L, lb[ch], m)
            while True:
                L2 = L[L]
                if (L2 == L).all():
                    break
                L = L2


# --------------------------------------------------------------- 1. planes
def rb_planes(M, tol=RB_PLANE_TOL, min_area=RB_MIN_PLANE):
    """Regions of faces facing a world axis: label per face (-1: none), and
    per region its axis normal and offset (area-weighted median)."""
    dots = M.Ns @ RB_AX.T
    ax = np.argmax(dots, 1)
    on = dots[np.arange(M.nf), ax] > np.cos(np.radians(tol))
    lab_ax = np.where(on, ax, -1)
    L = M.components((lab_ax[M.fa] == lab_ax[M.fb]) & (lab_ax[M.fa] >= 0))
    L[~on] = -1
    ids, inv = np.unique(L, return_inverse=True)
    area = np.bincount(inv, M.A)
    keep = (area >= min_area) & (ids >= 0)
    newid = np.full(len(ids), -1)
    newid[keep] = np.arange(keep.sum())
    lab = newid[inv]
    planes = []
    out = np.full(M.nf, -1)
    for r in range(keep.sum()):
        idx = np.nonzero(lab == r)[0]
        n = RB_AX[int(np.argmax((M.Ns[idx] * M.A[idx, None]).sum(0) @ RB_AX.T))]
        d = M.C[idx] @ n
        # one region may hold several depths (steps joined by gentle slopes)
        for off in _rb_depths(d, M.A[idx]):
            on = np.abs(d - off) < RB_ON_PLANE
            if M.A[idx[on]].sum() < min_area:
                continue
            k = len(planes)
            out[idx[on]] = k
            planes.append(dict(n=n, o=float(off), area=float(M.A[idx[on]].sum()),
                               spread=float(np.percentile(np.abs(d[on] - off), 90))))
    return _rb_merge_coplanar(out, planes)


def _rb_merge_coplanar(lab, planes, tol=RB_MERGE):
    """Patches facing one way at (nearly) one depth are one plane, at their
    mean depth: what the scan meant, not its wobble."""
    key = lambda p: int(np.argmax(RB_AX @ p["n"]))
    groups = []
    for i in sorted(range(len(planes)), key=lambda i: (key(planes[i]), planes[i]["o"])):
        p = planes[i]
        g = groups[-1] if groups else None
        if g is not None and g["ax"] == key(p) and abs(p["o"] - g["o"]) < tol:
            w = g["area"] + p["area"]
            g["o"] = (g["o"] * g["area"] + p["o"] * p["area"]) / w
            g["area"], g["spread"] = w, max(g["spread"], p["spread"])
            g["ids"].append(i)
        else:
            groups.append(dict(n=p["n"], o=p["o"], area=p["area"], spread=p["spread"], ax=key(p), ids=[i]))
    remap = np.full(len(planes) + 1, -1)
    for k, g in enumerate(groups):
        remap[g["ids"]] = k
    return remap[lab], [dict(n=g["n"], o=float(g["o"]), area=g["area"], spread=g["spread"], patches=len(g["ids"]))
                        for g in groups]


def _rb_depths(d, w, bin_=0.1):
    """The depths a region sits at: peaks of its area along its normal."""
    lo = d.min()
    h = np.bincount(((d - lo) / bin_).astype(int), w)
    hs = np.convolve(h, np.ones(5) / 5.0, "same")
    peaks = [i for i in range(len(hs)) if hs[i] > 0 and hs[i] >= hs[max(i - 6, 0):i + 7].max()]
    peaks = [p for p in peaks if hs[p] > 0.15 * hs.max()]
    res = []
    for p in sorted(peaks, key=lambda p: -hs[p]):
        c = lo + (p + 0.5) * bin_
        if all(abs(c - q) > RB_SPLIT for q in res):
            # the weighted median of the faces round the peak
            near = np.abs(d - c) < RB_ON_PLANE
            o = np.argsort(d[near])
            cw = np.cumsum(w[near][o])
            res.append(float(d[near][o][np.searchsorted(cw, cw[-1] / 2)]))
    return res


# ------------------------------------------------ growth and plane pairs
def rb_grow(M, lab, reach=RB_GROW, stop=None):
    """Each face given to the nearest plane over the surface (within reach;
    never the faces of `stop`: the round walls)."""
    dist = np.where(lab >= 0, 0.0, np.inf)
    owner = lab.copy()
    free = (lab < 0) if stop is None else ((lab < 0) & ~stop)
    for _ in range(400):
        ch = False
        for a, b in ((M.fa, M.fb), (M.fb, M.fa)):
            cand = dist[a] + M.el
            m = (owner[a] >= 0) & (cand < dist[b] - 1e-9) & free[b] & (cand < reach)
            if not m.any():
                continue
            ch = True
            o = np.lexsort((cand[m], b[m]))
            bb, cc, oo = b[m][o], cand[m][o], owner[a][m][o]
            first = np.r_[True, bb[1:] != bb[:-1]]
            dist[bb[first]] = cc[first]
            owner[bb[first]] = oo[first]
        if not ch:
            break
    return owner, dist


def rb_edges(M, lab, planes, owner, dist, hold_r=RB_HOLD_R):
    """Where two grown planes meet at an angle: the edge line, its extent, and
    the round's radius read on the scan (block 2 / block 3)."""
    m = (owner[M.fa] >= 0) & (owner[M.fb] >= 0) & (owner[M.fa] != owner[M.fb])
    ra = np.minimum(owner[M.fa][m], owner[M.fb][m])
    rb = np.maximum(owner[M.fa][m], owner[M.fb][m])
    P = (M.C[M.fa][m] + M.C[M.fb][m]) * 0.5
    key = ra * 1000003 + rb
    edges = []
    for k in np.unique(key):
        s = key == k
        if s.sum() < 6:
            continue
        a, b = int(k // 1000003), int(k % 1000003)
        na, nb = planes[a]["n"], planes[b]["n"]
        th = np.arccos(np.clip(na @ nb, -1, 1))
        if th < np.radians(30) or th > np.radians(150):
            continue
        d = np.cross(na, nb)
        d /= np.linalg.norm(d)
        cab = float(na @ nb)
        lim = np.cos(min(np.radians(15.0), th / 4.0))
        tt = P[s] @ d
        pt = np.linalg.solve(np.array([na, nb, d]), [planes[a]["o"], planes[b]["o"], tt.mean()])
        for lo, hi, part in _rb_stretches(tt):
            Ps = P[s][part]
            # the round: points of the strip, its normal between the two planes'
            g = ((owner == a) | (owner == b)) & (lab < 0)
            t = M.C[g] @ d
            sel = (t > lo) & (t < hi)
            Cg, Ng = M.C[g][sel], M.Ns[g][sel]
            # (only what lies round the line: the two planes own faces far from it too)
            away = np.linalg.norm(np.cross(Cg - pt, d), axis=1)
            keep = away < 1.5 * RB_FORM_R_MAX
            Cg, Ng, away = Cg[keep], Ng[keep], away[keep]
            sa, sb = Cg @ na - planes[a]["o"], Cg @ nb - planes[b]["o"]
            curve = ((Ng @ na < lim) & (Ng @ nb < lim) & (np.abs(Ng @ d) < 0.35) & (Ng @ na > cab - 0.2)
                     & (Ng @ nb > cab - 0.2))
            # a sharp edge (no round): the ridge sits on the line
            ridge_off = float(np.median(np.linalg.norm(np.cross(Ps - pt, d), axis=1)))
            if (away < 3.0).sum() >= 6:
                # (where the two planes' growths met may be off the line: what
                # lies between the planes, close round the line, says it as well)
                ridge_off = min(ridge_off, float(np.median(away[away < 3.0])) / 1.5)
            sharp = dict(a=a, b=b, d=d, p=pt, lo=float(lo), hi=float(hi), r=0.0, c=cab,
                         convex=bool(np.median(Ps @ na - planes[a]["o"] + Ps @ nb - planes[b]["o"]) < 0),
                         angle=float(np.degrees(th)), kind="hold", n=len(Ps), fit=ridge_off, cover=0.0)
            sharp_tol = max(0.5, 1.5 * float(np.mean(M.el)))
            if curve.sum() < 10:
                if ridge_off < sharp_tol:
                    edges.append(sharp)
                continue
            convex = bool(np.median(sa[curve] + sb[curve]) < 0)
            sg = -1.0 if convex else 1.0
            x, y = sg * sa[curve], sg * sb[curve]
            ok = (x > 0.02) & (y > 0.02)
            if ok.sum() < 10:
                if ridge_off < sharp_tol:
                    edges.append(sharp)
                continue
            # a round of radius r tangent to both planes, whatever their angle
            # (x, y: depths under the two planes; at 90 degrees r = x + y + sqrt(2 x y))
            xs, ys = x[ok], y[ok]
            r = float(np.median((xs + ys + np.sqrt(2 * xs * ys * (1 + cab))) / (1 - cab)))
            # once more with only what lies as near the line as such a round does
            nearer = away[curve][ok] < 1.6 * r + 1.5
            if 10 <= nearer.sum() < len(xs):
                xs, ys = xs[nearer], ys[nearer]
                r = float(np.median((xs + ys + np.sqrt(2 * xs * ys * (1 + cab))) / (1 - cab)))
            # is it a round? the points on its circle, spread over its turn
            off = np.sqrt(np.maximum((xs - r) ** 2 + (ys - r) ** 2 - 2 * cab * (xs - r) * (ys - r), 0.0) / (1 - cab ** 2))
            res = float(np.median(np.abs(off - r)))
            ph = np.degrees(np.arctan2((r - ys) - cab * (r - xs), (r - xs) * np.sqrt(1 - cab ** 2)))
            cover = float(np.percentile(ph, 90) - np.percentile(ph, 10))
            kind = "hold" if r < hold_r else ("form" if r <= RB_FORM_R_MAX else "unsure")
            if kind == "form" and (res > max(0.08 * r, 0.4) or cover < 0.45 * np.degrees(th)):
                kind = "unsure"
            if kind == "form" and abs(cab) > 0.05 and (th < np.radians(40.0) or r > 12.0):
                # two planes at a slant, a wide round between them: more likely one bent surface
                kind = "unsure"
            edges.append(dict(a=a, b=b, d=d, p=pt, lo=float(lo), hi=float(hi), r=r, convex=convex, c=cab,
                              angle=float(np.degrees(th)), kind=kind, n=len(Ps), fit=res, cover=cover))
    _rb_ends(M, lab, planes, edges)
    # a form bevel is believed when the scan is there over most of it
    for e in edges:
        if e["kind"] != "form":
            continue
        na, nb = planes[e["a"]]["n"], planes[e["b"]]["n"]
        sg = -1.0 if e["convex"] else 1.0
        cc = e["p"] + sg * e["r"] / (1.0 + e["c"]) * (na + nb)
        g = np.nonzero(((owner == e["a"]) | (owner == e["b"])) & (lab < 0))[0]
        X = M.C[g] - cc
        t = M.C[g] @ e["d"]
        rad = np.linalg.norm(X - np.outer(X @ e["d"], e["d"]), axis=1)
        on = (t > e["lo"]) & (t < e["hi"]) & (np.abs(rad - e["r"]) < max(0.4, 0.08 * e["r"]))
        full = e["r"] * np.radians(e["angle"]) * (e["hi"] - e["lo"])
        e["support"] = float(M.A[g[on]].sum() / max(full, 1e-9))
        if e["support"] < 0.35:
            e["kind"] = "unsure"
    _rb_trim_holds(planes, edges)
    return edges


def _rb_stretches(tt, gap=2.0):
    """Where along their line two planes really meet: (lo, hi, which points)
    per stretch (a gap of `gap` parts two)."""
    o = np.argsort(tt)
    cuts = np.nonzero(np.diff(tt[o]) > gap)[0] + 1
    out = []
    for g in np.split(o, cuts):
        if len(g) < 6:
            continue
        lo, hi = np.percentile(tt[g], 2), np.percentile(tt[g], 98)
        if hi - lo >= 1.0:
            out.append((float(lo), float(hi), g))
    return out


def _rb_trim_holds(planes, edges):
    """A holding edge between a plane A and a cap q stops where A turns into a
    form bevel (A, B) that ends on q: at that bevel's tangent line."""
    for h in edges:
        if h["kind"] != "hold":
            continue
        for f in edges:
            if f["kind"] != "form" or not set(f.get("caps", {}).values()) & {h["a"], h["b"]}:
                continue
            A = ({h["a"], h["b"]} & {f["a"], f["b"]})
            if len(A) != 1:
                continue
            A = A.pop()
            B = f["b"] if f["a"] == A else f["a"]
            nb, ob = planes[B]["n"], planes[B]["o"]
            c = float(h["d"] @ nb)
            if abs(c) < 0.5:
                continue
            lim = f["r"] * (1.0 - f.get("c", 0.0))
            lim = -lim if f["convex"] else lim
            # the line's point where it reaches the tangent line on A
            t = h["p"] @ h["d"] + (lim + ob - h["p"] @ nb) / c
            if (c > 0) == f["convex"]:
                h["hi"] = min(h["hi"], t)
            else:
                h["lo"] = max(h["lo"], t)


def rb_rims(edges, strips):
    """Where a form bevel meets a cap plane: its end row, a holding edge too
    (the rim round a rounded corner). Polylines."""
    out = []
    forms = [e for e in edges if e["kind"] == "form"]
    for e, S in zip(forms, strips):
        for side, j in (("lo", 0), ("hi", 1)):
            if side in e.get("caps", {}):
                out.append(np.array([row[j] for row in S]))
    return out


def _rb_ends(M, lab, planes, edges):
    """An edge runs to the planes across its ends (a box's upright round runs
    from its bottom to its top), when such a plane is there, near its end."""
    for e in edges:
        reach = min(e["r"], 6.0) + 3.0
        e["caps"] = {}
        for side in ("lo", "hi"):
            best = None
            for q, pl in enumerate(planes):
                c = float(pl["n"] @ e["d"])
                if abs(c) < 0.95 or q in (e["a"], e["b"]):
                    continue
                t = pl["o"] * c
                gap = (t - e["hi"]) if side == "hi" else (e["lo"] - t)
                if gap < -1.0 or gap > reach:
                    continue
                end = e["p"] + e["d"] * (t - e["p"] @ e["d"])
                Cq = M.C[lab == q]
                if len(Cq) == 0 or np.min(np.linalg.norm(Cq - end, axis=1)) > e["r"] + 4.0:
                    continue
                if best is None or abs(gap) < abs(best[0]):
                    best = (gap, t, q)
            if best is not None:
                e[side] = float(best[1])
                e["caps"][side] = best[2]


def rb_strip(e, segments=RB_SEGMENTS, planes=None):
    """A form bevel as by Maya's Bevel: `segments` rows of one width between
    its tangent lines on the two planes (whatever their angle). Rows of 3D
    points: (segments + 1) x 2 (its two ends)."""
    na, nb = planes[e["a"]]["n"], planes[e["b"]]["n"]
    r = e["r"]
    sg = -1.0 if e["convex"] else 1.0
    cab = float(na @ nb)
    th = np.arccos(np.clip(cab, -1.0, 1.0))
    c = e["p"] + sg * r / (1.0 + cab) * (na + nb)
    ends = [e["p"] + e["d"] * (e["lo"] - e["p"] @ e["d"]), e["p"] + e["d"] * (e["hi"] - e["p"] @ e["d"])]
    rows = []
    for i in range(segments + 1):
        ph = th * i / segments
        u = -sg * r * (np.sin(th - ph) * na + np.sin(ph) * nb) / np.sin(th)
        rows.append([c + u + (q - e["p"]) for q in ends])
    return np.array(rows)



# ------------------------------------------------- 4. round walls (cylinders)
def _rb_wall_axis(c):
    """A round wall's axis (unit): a world axis, or the direction it was read along."""
    return np.asarray(c["dir"], float) if c.get("dir") is not None else np.eye(3)[c["axis"]]


def rb_cyls(M, lab, planes, min_area=RB_MIN_PLANE, rmax=RB_CYL_MAX, sides=4 * RB_SEGMENTS, cell=0.5,
            min_turn=150.0, dirs=None):
    """Block 4. The round walls along a world axis (a barrel, a pin, a hole),
    among the faces no plane has. As the Cylinder tool reads a round, with no
    drag: each face says where its round's centre is (on its normal's line,
    as far as its own bend tells); where the centres gather is an axis; round
    it, the radii that gather are walls, cut where they stop along the axis.
    With dirs, the walls along those directions instead (a grip's rounds).
    Returns a label per face (-1: none) and the walls: axis (0..2; 3 with
    its own dir), c (the centre in _rb_basis(axis)), r, lo, hi, boss (else a
    hole), a0 and sides (its arc in steps of 360 / of degrees), full."""
    cyl = np.full(M.nf, -1)
    out = []
    need = 0.75 * min_area
    axes = [(k, np.eye(3)[k]) for k in range(3)] if dirs is None else [(3, np.asarray(d, float)) for d in dirs]
    for ai, axd in axes:
        u, v = _rb_basis(axd)
        cm = (lab < 0) & (cyl < 0) & (np.abs(M.Ns @ axd) < 0.2)
        if cm.sum() < 100:
            continue
        # each face's bend in the section: how its normal turns along the surface
        # (all of it on the candidates alone, numbered among themselves)
        cand = np.nonzero(cm)[0]
        nc = len(cand)
        loc = np.full(M.nf, -1, np.int64)
        loc[cand] = np.arange(nc)
        e = cm[M.fa] & cm[M.fb]
        fa, fb = loc[M.fa[e]], loc[M.fb[e]]
        Pu, Pv = M.C[cand] @ u, M.C[cand] @ v
        th = np.arctan2(M.Ns[cand] @ v, M.Ns[cand] @ u)
        dth = (th[fb] - th[fa] + np.pi) % (2 * np.pi) - np.pi
        tm = th[fa] + 0.5 * dth
        ds = (Pu[fb] - Pu[fa]) * -np.sin(tm) + (Pv[fb] - Pv[fa]) * np.cos(tm)
        num = np.bincount(fa, dth * ds, nc) + np.bincount(fb, dth * ds, nc)
        den = np.bincount(fa, ds * ds, nc) + np.bincount(fb, ds * ds, nc)
        for _ in range(6):
            num = num + np.bincount(fa, num[fb], nc) + np.bincount(fb, num[fa], nc)
            den = den + np.bincount(fa, den[fb], nc) + np.bincount(fb, den[fa], nc)
            top = max(float(den.max()), 1e-30)
            num, den = num / top, den / top
        k = num / np.maximum(den, 1e-30)
        P = np.stack([Pu, Pv], 1)
        N2 = np.stack([np.cos(th), np.sin(th)], 1)
        T = M.C[cand] @ axd
        W = M.A[cand].copy()
        mn = P.min(0) - 1.0
        gw, gh = (np.ceil((P.max(0) + 1.0 - mn) / cell).astype(int) + 1)
        bent = (np.abs(k) > 1.0 / (1.5 * rmax)) & (np.abs(k) < 2.0)
        Pb, Nb, Rb, Wb = P[bent], N2[bent], 1.0 / k[bent], W[bent]
        acc = np.zeros(gw * gh)
        for f in np.geomspace(0.55, 1.9, 20):
            ij = ((Pb - Nb * (Rb * f)[:, None] - mn) / cell).astype(int)
            ok = (ij[:, 0] >= 0) & (ij[:, 0] < gw) & (ij[:, 1] >= 0) & (ij[:, 1] < gh)
            acc += np.bincount(ij[ok, 1] * gw + ij[ok, 0], Wb[ok], gw * gh)
        acc = acc.reshape(gh, gw)
        sm = acc.copy()
        sm[1:] += acc[:-1]
        sm[:-1] += acc[1:]
        sm[:, 1:] += acc[:, :-1]
        sm[:, :-1] += acc[:, 1:]
        for _ in range(80):
            kmax = int(np.argmax(sm))
            if sm.flat[kmax] < need:
                break
            cy, cx = divmod(kmax, gw)
            c0 = np.array([cx + 0.5, cy + 0.5]) * cell + mn
            sm[max(cy - 3, 0):cy + 4, max(cx - 3, 0):cx + 4] = 0
            # the faces whose normal's line passes by this centre
            X = P - c0
            l = X[:, 0] * N2[:, 0] + X[:, 1] * N2[:, 1]
            off = np.abs(X[:, 0] * N2[:, 1] - X[:, 1] * N2[:, 0])
            loc = np.nonzero((W > 0) & (off < 2.5) & (np.abs(l) < rmax + 1.0))[0]
            near = (off[loc] < 0.8) & (np.abs(l[loc]) > 0.8) & (np.abs(l[loc]) < rmax)
            if W[loc][near].sum() < need:
                continue
            Pl, Nl, ll = P[loc], N2[loc], l[loc]
            h = np.bincount(((ll[near] + rmax) / 0.1).astype(int), W[loc][near], int(2 * rmax / 0.1) + 2)
            hs = np.convolve(h, [1, 2, 1], "same")
            got = []
            for i in np.argsort(-hs):
                if hs[i] < 3.0 or len(got) >= 8:
                    break
                if all(abs(i - j) >= 5 for j in got):
                    got.append(int(i))
            for i in got:
                r0 = (i + 0.5) * 0.1 - rmax
                sgn = 1.0 if r0 > 0 else -1.0
                Wl = W[loc]
                mem = near & (Wl > 0) & (np.abs(ll - r0) < max(0.3, 0.06 * abs(r0)))
                c, rr = c0, abs(r0)
                for _ in range(3):
                    if mem.sum() < 30:
                        break
                    A_ = np.c_[2 * Pl[mem], np.ones(mem.sum())] * Wl[mem, None]
                    sol = np.linalg.lstsq(A_, (Pl[mem] ** 2).sum(1) * Wl[mem], rcond=None)[0]
                    c = sol[:2]
                    rr = float(np.sqrt(max(sol[2] + c @ c, 1e-9)))
                    X2 = Pl - c
                    d2 = np.linalg.norm(X2, axis=1)
                    rad = (X2[:, 0] * Nl[:, 0] + X2[:, 1] * Nl[:, 1]) / np.maximum(d2, 1e-9)
                    mem = (Wl > 0) & (np.abs(d2 - rr) < max(0.25, 0.04 * rr)) & (rad * sgn > 0.9)
                if mem.sum() < 30 or np.linalg.norm(c - c0) > 1.5 or rr > rmax or rr < 0.8:
                    continue
                X2 = Pl[mem] - c
                ang = np.arctan2(X2[:, 1], X2[:, 0])
                glob = loc[mem]
                for lo, hi, part in _rb_stretches(T[glob], 1.0):
                    idx = glob[part]
                    ar = float(W[idx].sum())
                    ab = np.bincount(((ang[part] + np.pi) / (2 * np.pi) * 72).astype(int) % 72, W[idx], 72)
                    on = ab > 0.3 * (2 * np.pi * rr * (hi - lo) / 72.0)
                    cover = float(on.sum() * 5.0)
                    fit = float(np.median(np.abs(np.linalg.norm(P[idx] - c, axis=1) - rr)))
                    if ar < need or fit > max(0.15, 0.03 * rr):
                        continue
                    # half a turn or more; less (a wide shell) only when large
                    if not (cover >= min_turn or (cover >= 100.0 and rr >= 6.0 and ar >= 5.0 * min_area)):
                        continue
                    cyl[cand[idx]] = len(out)
                    out.append(dict(axis=ai, c=c.copy(), r=rr, lo=float(lo), hi=float(hi), boss=bool(r0 > 0),
                                    cover=cover, area=ar, fit=fit, on=on))
                    if ai == 3:
                        out[-1]["dir"] = axd.copy()
                    W[idx] = 0
    _rb_cyl_clean(out, planes, sides)
    return cyl, out


def _rb_shape(M, mask, rounds=5):
    """How the faces of mask bend: the shape operator read from how the
    smooth normals change towards the neighbours (gathered over `rounds`
    rings). Returns the faces, their strongest bend k1 (1 / mm, over 0 on a
    boss), the bend across it k2, and the direction of least bend (a
    round's axis)."""
    idx = np.nonzero(mask)[0]
    nc = len(idx)
    loc = np.full(M.nf, -1, np.int64)
    loc[idx] = np.arange(nc)
    e = mask[M.fa] & mask[M.fb]
    fa, fb = loc[M.fa[e]], loc[M.fb[e]]
    d = M.C[idx][fb] - M.C[idx][fa]
    dn = M.Ns[idx][fb] - M.Ns[idx][fa]
    z0 = np.zeros(len(d))
    # rows for (W00, W01, W02, W11, W12, W22): W d = dn
    R = [np.stack([d[:, 0], d[:, 1], d[:, 2], z0, z0, z0], 1), np.stack([z0, d[:, 0], z0, d[:, 1], d[:, 2], z0], 1),
         np.stack([z0, z0, d[:, 0], z0, d[:, 1], d[:, 2]], 1)]
    iu = np.triu_indices(6)
    X = np.zeros((nc, 27))
    for i in range(3):
        for c in range(21):
            w = R[i][:, iu[0][c]] * R[i][:, iu[1][c]]
            X[:, c] += np.bincount(fa, w, nc) + np.bincount(fb, w, nc)
        for c in range(6):
            w = R[i][:, c] * dn[:, i]
            X[:, 21 + c] += np.bincount(fa, w, nc) + np.bincount(fb, w, nc)
    for _ in range(rounds):
        Y = X.copy()
        for c in range(27):
            Y[:, c] += np.bincount(fa, X[fb, c], nc) + np.bincount(fb, X[fa, c], nc)
        X = Y / (float(np.abs(Y[:, :1]).max()) + 1e-30)
    A6 = np.zeros((nc, 6, 6))
    A6[:, iu[0], iu[1]] = X[:, :21]
    A6[:, iu[1], iu[0]] = X[:, :21]
    tr = np.trace(A6, axis1=1, axis2=2)
    A6 += (1e-3 * tr / 6 + 1e-30)[:, None, None] * np.eye(6)
    p = np.linalg.solve(A6, X[:, 21:, None])[:, :, 0]
    W = np.zeros((nc, 3, 3))
    W[:, 0, 0], W[:, 0, 1], W[:, 0, 2], W[:, 1, 1], W[:, 1, 2], W[:, 2, 2] = p.T
    W[:, 1, 0], W[:, 2, 0], W[:, 2, 1] = W[:, 0, 1], W[:, 0, 2], W[:, 1, 2]
    n = M.Ns[idx]
    Pm = np.eye(3)[None] - n[:, :, None] * n[:, None, :]
    ev, evec = np.linalg.eigh(Pm @ W @ Pm)
    # (the eigenvector along the normal is not a bend)
    kn = np.argmax(np.abs(np.einsum('fik,fi->fk', evec, n)), axis=1)
    keep = np.array([[1, 2], [0, 2], [0, 1]])[kn]
    k = np.take_along_axis(ev, keep, 1)
    big = np.argmax(np.abs(k), axis=1)
    ar = np.arange(nc)
    return idx, k[ar, big], k[ar, 1 - big], evec[ar, :, keep[ar, 1 - big]]


def rb_axes(M, mask, planes, rmax=RB_CYL_MAX, min_area=40.0, most=4):
    """The directions, away from the world axes, along which the faces of
    mask are round: each face that bends one way only says its axis (its
    direction of least bend), and where these gather is one. A direction is
    put on a tilted plane's normal when near one (the round stands on that
    plane), else made nice as a tilted plane's is. The strongest first."""
    if int(mask.sum()) < 100:
        return []
    idx, k1, k2, d = _rb_shape(M, mask)
    r = 1.0 / np.maximum(np.abs(k1), 1e-9)
    m = (np.abs(k2) < 0.3 * np.abs(k1)) & (r > 1.5) & (r < 1.5 * rmax) & (np.abs(d).max(1) < np.cos(np.radians(8.0)))
    d, w = d[m], M.A[idx][m]
    if not len(d):
        return []
    d = d * np.where(d[:, 1] < 0, -1.0, 1.0)[:, None]
    el = np.degrees(np.arcsin(np.clip(d[:, 2], -1, 1)))
    az = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 360.0
    H = np.bincount(np.clip(((el + 90) / 2).astype(int), 0, 89) * 180 + np.clip((az / 2).astype(int), 0, 179), w, 90 * 180)
    out = []
    left = np.ones(len(d), bool)
    for _ in range(3 * most):
        k = int(np.argmax(H))
        if H[k] <= 0 or len(out) >= most:
            break
        i, j = divmod(k, 180)
        H[k] = 0
        e0, a0 = np.radians(i * 2 - 89), np.radians(j * 2 + 1)
        v = np.array([np.cos(e0) * np.cos(a0), np.cos(e0) * np.sin(a0), np.sin(e0)])
        for _ in range(2):
            near = left & (np.abs(d @ v) > np.cos(np.radians(6.0)))
            if not near.any():
                break
            dd = d[near] * np.sign(d[near] @ v)[:, None]
            v = np.linalg.eigh((dd * w[near, None]).T @ dd)[1][:, 2]
        if not near.any():
            continue
        area = float(w[near].sum())
        left &= ~near
        H = np.bincount(np.clip(((el[left] + 90) / 2).astype(int), 0, 89) * 180
                        + np.clip((az[left] / 2).astype(int), 0, 179), w[left], 90 * 180)
        if area < min_area:
            continue
        on = [p["n"] for p in planes if p.get("tilted") and abs(p["n"] @ v) > np.cos(np.radians(4.0))]
        a = np.asarray(on[0], float) if on else _rb_nice(v)
        a = a / np.linalg.norm(a)
        if np.abs(a).max() > 0.9999 or any(abs(a @ q) > 0.9999 for q, _ in out):
            continue
        out.append((a * (1.0 if a[int(np.argmax(np.abs(a)))] > 0 else -1.0), area))
    return [a for a, _ in sorted(out, key=lambda t: -t[1])]


def _rb_cyl_clean(cyls, planes, sides):
    """The walls as they were meant: those round (nearly) one axis share it,
    an end near a plane square to the axis (or near another wall's end) is on
    it, an arc starts and stops on the steps of the full circle (`sides` of
    them for a large wall, fewer for a small one: see RB_FINE_R)."""
    groups = {}
    for c in cyls:
        groups.setdefault(tuple(np.round(_rb_wall_axis(c), 6).tolist()), []).append(c)
    for key, mine in groups.items():
        axd = np.array(key)
        done = set()
        for c in sorted(mine, key=lambda c: -c["area"]):
            if id(c) in done:
                continue
            grp = [q for q in mine if id(q) not in done and np.linalg.norm(q["c"] - c["c"]) < 0.6]
            # (a full turn places its centre better than an arc)
            w = np.array([q["area"] * (q["cover"] / 360.0) ** 2 for q in grp])
            mean = (np.array([q["c"] for q in grp]) * w[:, None]).sum(0) / w.sum()
            for q in grp:
                q["c"] = mean.copy()
                done.add(id(q))
        marks = [p["o"] * float(p["n"] @ axd) for p in planes if abs(p["n"] @ axd) > 0.9999]
        for c in mine:
            for key in ("lo", "hi"):
                near = [m for m in marks if abs(m - c[key]) < 1.0]
                if near:
                    c[key] = float(min(near, key=lambda m: abs(m - c[key])))
    for c in cyls:
        on = c.pop("on")
        # (a small round is not cut as fine as a large one: sides about 0.8 mm long at least)
        of = sides if c["r"] >= RB_FINE_R else max(sides // 2 if c["r"] >= 0.5 * RB_FINE_R else sides // 4, 4)
        step = 2 * np.pi / of
        c["of"] = of
        c["full"] = bool(c["cover"] >= 300.0)
        if c["full"]:
            c["a0"], c["sides"] = 0.0, of
            continue
        # the arc: all but the widest empty run of the circle
        n = len(on)
        best, run, start = (0, 0), 0, 0
        for i in range(2 * n):
            if not on[i % n]:
                if run == 0:
                    start = i
                run += 1
                if run > best[0]:
                    best = (min(run, n), start)
            else:
                run = 0
        a0 = (best[1] + best[0]) % n * (2 * np.pi / n) - np.pi
        span = (n - best[0]) * (2 * np.pi / n)
        c["a0"] = float(np.round(a0 / step) * step)
        c["sides"] = int(max(np.round((a0 + span - c["a0"]) / step), 2))


def rb_cyl_mesh(c):
    """A round wall as a tube of quads, one span long: its points (3D) and
    its quads (looking out of a boss, into a hole)."""
    a = _rb_wall_axis(c)
    u, v = _rb_basis(a)
    n = c["sides"]
    k = n if c["full"] else n + 1
    t = c["a0"] + (2 * np.pi / c["of"]) * np.arange(k)
    ring = (c["c"][0] + c["r"] * np.cos(t))[:, None] * u + (c["c"][1] + c["r"] * np.sin(t))[:, None] * v
    pts = np.vstack([ring + a * c["lo"], ring + a * c["hi"]])
    quads = []
    for i in range(n):
        j = (i + 1) % k
        q = [i, j, k + j, k + i]
        quads.append(q if c["boss"] else q[::-1])
    return pts, quads


# ------------------------------------------- 1b. planes facing any way
def _rb_nice(n, flat=4.0, snap=2.5):
    """A plane's normal as it was meant: a world axis when nearly one; else
    square to a world axis when nearly so, its angle on a multiple of 15
    degrees when near one, else on a whole degree; else as read."""
    n = np.asarray(n, float) / np.linalg.norm(n)
    k = int(np.argmax(np.abs(n)))
    if np.degrees(np.arccos(min(abs(n[k]), 1.0))) < flat:
        out = np.zeros(3)
        out[k] = np.sign(n[k])
        return out
    small = np.abs(n) < np.sin(np.radians(flat))
    if small.sum() == 1:
        z = int(np.argmax(small))
        i, j = (z + 1) % 3, (z + 2) % 3
        ang = np.degrees(np.arctan2(n[j], n[i]))
        q = round(ang / 15.0) * 15.0
        ang = q if abs(ang - q) < snap else round(ang)
        out = np.zeros(3)
        out[i], out[j] = np.cos(np.radians(ang)), np.sin(np.radians(ang))
        return out
    return n


def rb_dirs(N, w, tol, min_area, most=48, B=24):
    """The ways the faces look most: the peaks of their normals, by area."""
    idx = np.arange(len(N))
    ax = np.argmax(np.abs(N), 1)
    den = np.abs(N[idx, ax]) + 1e-12
    a, b = N[idx, (ax + 1) % 3] / den, N[idx, (ax + 2) % 3] / den
    key = (((ax * 2 + (N[idx, ax] > 0)) * B + np.clip(((a + 1) * 0.5 * B).astype(int), 0, B - 1)) * B
           + np.clip(((b + 1) * 0.5 * B).astype(int), 0, B - 1))
    left = w.copy()
    c4, ct = np.cos(np.radians(4.0)), np.cos(np.radians(tol))
    dirs = []
    for _ in range(most):
        h = np.bincount(key, left, 6 * B * B)
        k = int(np.argmax(h))
        if h[k] < 0.3 * min_area:
            break
        m = (key == k) & (left > 0)
        n = (N[m] * left[m, None]).sum(0)
        n /= np.linalg.norm(n)
        for _ in range(3):
            mm = (N @ n > c4) & (left > 0)
            if not mm.any():
                break
            n = (N[mm] * left[mm, None]).sum(0)
            n /= np.linalg.norm(n)
        mm = (N @ n > ct) & (left > 0)
        if left[mm].sum() >= 2 * min_area:
            dirs.append(n)
        left[mm | m] = 0
    return dirs


def _rb_bend(P2, D2, w):
    """How much a region bends (1 / mm): its normals' drift over its positions."""
    X = np.c_[P2 - np.average(P2, axis=0, weights=w), np.ones(len(P2))] * w[:, None]
    S = np.linalg.lstsq(X, D2 * w[:, None], rcond=None)[0][:2].T
    return float(np.abs(np.linalg.eigvalsh(0.5 * (S + S.T))).max())


def rb_tilted(M, lab, planes, taken=None, tol=RB_PLANE_TOL, min_area=RB_MIN_PLANE):
    """Second pass, block 1: the planes facing any way, among the faces the
    first pass (and the round walls: `taken`) left. The ways the faces look
    most are made nice (_rb_nice), their regions cut by depth as the first
    pass does; a region that bends is not a plane. Adds to `planes` (tilted:
    True when not a world plane) and returns the labels."""
    free = lab < 0
    if taken is not None:
        free = free & ~taken
    fi = np.nonzero(free)[0]
    lab = lab.copy()
    if len(fi) < 10:
        return lab
    dirs = []
    for n in rb_dirs(M.Ns[fi], M.A[fi], tol, min_area):
        q = _rb_nice(n)
        if not any(q @ d > 0.9999 for d in dirs):
            dirs.append(q)
    if not dirs:
        return lab
    D = np.array(dirs)
    best = np.zeros(len(fi), int)
    top = np.full(len(fi), -1.0)
    for k, d in enumerate(D):
        c = M.Ns[fi] @ d
        m = c > top
        best[m], top[m] = k, c[m]
    on = top > np.cos(np.radians(tol))
    lab_d = np.full(M.nf, -1)
    lab_d[fi[on]] = best[on]
    L = M.components((lab_d[M.fa] == lab_d[M.fb]) & (lab_d[M.fa] >= 0))
    L[lab_d < 0] = -1
    ids, inv = np.unique(L, return_inverse=True)
    area = np.bincount(inv, M.A)
    found = []
    for g in np.nonzero((area >= min_area) & (ids >= 0))[0]:
        idx = np.nonzero(inv == g)[0]
        kd = int(lab_d[idx[0]])
        n = D[kd]
        u, v = _rb_basis(n)
        d = M.C[idx] @ n
        for off in _rb_depths(d, M.A[idx]):
            onp = np.abs(d - off) < RB_ON_PLANE
            ar = float(M.A[idx[onp]].sum())
            if ar < min_area:
                continue
            j = idx[onp]
            if len(j) > 4000:
                j = j[::len(j) // 4000]
            bend = _rb_bend(np.stack([M.C[j] @ u, M.C[j] @ v], 1), np.stack([M.Ns[j] @ u, M.Ns[j] @ v], 1),
                            M.A[j] / M.A[j].mean())
            if bend > RB_BEND:
                continue
            found.append(dict(k=kd, n=n, o=float(off), area=ar, idx=idx[onp],
                              spread=float(np.percentile(np.abs(d[onp] - off), 90))))
    # patches of one way at (nearly) one depth are one plane, a first pass plane when one is there
    found.sort(key=lambda f: (f["k"], f["o"]))
    last, had = None, len(planes)
    for f in found:
        world = float(np.abs(f["n"]).max()) > 0.9999
        home = None
        if world:
            for q, p in enumerate(planes):
                if p["n"] @ f["n"] > 0.9999 and abs(p["o"] - f["o"]) < RB_MERGE:
                    home = q
        if home is None and last is not None and last[0] == f["k"] and abs(planes[last[1]]["o"] - f["o"]) < RB_MERGE:
            home = last[1]
        if home is None:
            home = len(planes)
            planes.append(dict(n=f["n"], o=f["o"], area=0.0, spread=f["spread"], patches=0, tilted=not world))
        p = planes[home]
        if home >= had:
            # one of this pass: at its patches' mean depth
            p["o"] = float((p["o"] * p["area"] + f["o"] * f["area"]) / (p["area"] + f["area"]))
        p["area"] += f["area"]
        p["patches"] = p.get("patches", 1) + 1
        lab[f["idx"]] = home
        last = (f["k"], home)
    return lab


def rb_explained(M, lab, cyl, planes, owner, edges):
    """Which faces of the scan the reconstruction accounts for: those on a
    plane (or grown to it and lying on it), on a round wall, or in a form
    bevel's round."""
    ok = (lab >= 0) | (cyl >= 0)
    o = np.array([p["o"] for p in planes] + [0.0])
    n = np.array([p["n"] for p in planes] + [[0.0, 0.0, 0.0]])
    own = np.where(owner >= 0, owner, len(planes))
    ok |= (owner >= 0) & (np.abs(np.einsum("ij,ij->i", M.C, n[own]) - o[own]) < RB_ON_PLANE)
    for e in edges:
        if e["kind"] != "form":
            continue
        na, nb = planes[e["a"]]["n"], planes[e["b"]]["n"]
        sg = -1.0 if e["convex"] else 1.0
        c = e["p"] + sg * e["r"] / (1.0 + e.get("c", 0.0)) * (na + nb)
        X = M.C - c
        t = M.C @ e["d"]
        rad = np.linalg.norm(X - np.outer(X @ e["d"], e["d"]), axis=1)
        ok |= ((owner == e["a"]) | (owner == e["b"])) & (t > e["lo"]) & (t < e["hi"]) & \
            (np.abs(rad - e["r"]) < max(0.4, 0.08 * e["r"]))
    return ok


def rb_read(V, F, tol=RB_PLANE_TOL, hold_r=RB_HOLD_R, segments=RB_SEGMENTS, simplify=RB_SIMPLIFY,
            min_area=RB_MIN_PLANE, detail=RB_DETAIL, tilted=True, round_walls=True, symmetry=True,
            step_walls=True, close=True, ribs=True, say=None):
    """The whole reading of a scan (points in mm, triangles), with no Maya:
    1. the planes of the world; 2. the round walls along the world's axes and
    the planes facing any way, in what the first pass left; then the edges
    (holding, form), the outlines. A dict of all of it."""
    say = say or (lambda *_: None)
    M = RbMesh(V, F)
    M.smooth_normals()
    say("Planes...")
    lab, planes = rb_planes(M, tol, min_area)
    first = len(planes)
    cyl, walls = np.full(M.nf, -1), []
    if round_walls:
        say("Round walls...")
        cyl, walls = rb_cyls(M, lab, planes, min_area, sides=4 * segments)
    if tilted:
        say("Tilted planes...")
        lab = rb_tilted(M, lab, planes, cyl >= 0, tol, min_area)
    sym = None
    if symmetry:
        say("Symmetry...")
        sym = rb_symmetry(M, planes, walls)
    owner, dist = rb_grow(M, lab, stop=cyl >= 0)
    say("Edges...")
    edges = rb_edges(M, lab, planes, owner, dist, hold_r)
    if sym is not None:
        _rb_sym_edges(planes, edges, sym)
    say("Outlines...")
    outs = rb_outlines(M, planes, owner, edges, tol=simplify, lab=lab, detail=detail, segments=segments,
                       hold_r=hold_r, min_area=min_area, cyls=walls, sym=sym)
    forms = [e for e in edges if e["kind"] == "form"]
    strips = [rb_strip(e, segments, planes) for e in forms]
    rims = rb_rims(edges, strips)
    # how even the rows of a bevel are: the widest minus the narrowest, over the mean (0 = all alike)
    spread = 0.0
    for S in strips:
        w = np.linalg.norm(S[1:, 0] - S[:-1, 0], axis=1)
        spread = max(spread, float((w.max() - w.min()) / max(w.mean(), 1e-9)))
    holds = [e for e in edges if e["kind"] == "hold"]
    for e in forms:
        e["na"], e["nb"] = planes[e["a"]]["n"], planes[e["b"]]["n"]
    say("Step walls...")
    drawn = rb_cover(M, planes, outs, walls, forms)
    steps = rb_steps(M, planes, outs, drawn, sym) if step_walls else []
    # what the scan has that nothing drawn accounts for (the red)
    # the top of a wall where the scan had a bevel: a holding edge too
    rims = rims + [w["top"] for w in steps if w["bevel"] >= 0.25]
    ok = rb_cover(M, planes, outs, walls, forms, steps) | rb_cover_holds(M, holds)
    if round_walls and ribs:
        # 3. the ribs: the rounds of less than half a turn, in what nothing accounts for yet (the
        # round of an edge between two planes is its green edge or its blue bevel, never a wall)
        say("Ribs...")
        taken = ok | (cyl >= 0) | rb_cover_holds(M, [dict(e, r=min(e["r"], 3.0)) for e in edges
                                                     if e["kind"] == "unsure" and e.get("r")])
        cyl2, more = rb_cyls(M, np.where(taken, 0, lab), planes, min_area, sides=4 * segments, min_turn=110.0)
        cyl[cyl2 >= 0] = cyl2[cyl2 >= 0] + len(walls)
        walls = walls + more
        if more:
            ok = rb_cover(M, planes, outs, walls, forms, steps) | rb_cover_holds(M, holds)
        if tilted:
            # 4. the rounds along no world axis (a grip's back): where the left faces' axes gather
            say("Tilted rounds...")
            taken = taken | ok | (cyl >= 0)
            dirs = rb_axes(M, ~taken & (lab < 0), planes)
            cyl3, more = rb_cyls(M, np.where(taken, 0, lab), planes, min_area, sides=4 * segments, min_turn=110.0,
                                 dirs=dirs) if dirs else (None, [])
            for c in more:
                # (a round whose axis lies in the mirror, near it: on it)
                if sym is not None and abs(c["dir"][sym["axis"]]) < 1e-6:
                    ua, va = _rb_basis(c["dir"])
                    j = 0 if abs(ua[sym["axis"]]) > 0.5 else 1
                    w = float((ua if j == 0 else va)[sym["axis"]])
                    if abs(c["c"][j] * w - sym["s"]) < 1.2:
                        c["c"][j] = sym["s"] * w
            if more:
                cyl[cyl3 >= 0] = cyl3[cyl3 >= 0] + len(walls)
                walls = walls + more
                ok = rb_cover(M, planes, outs, walls, forms, steps) | rb_cover_holds(M, holds)
    closed = None
    if close:
        say("Closing...")
        closed = rb_closed(M, planes, outs, walls, edges, lab, cyl, segments)
    return dict(M=M, lab=lab, planes=planes, first=first, cyl=cyl, walls=walls, owner=owner, edges=edges, sym=sym,
                outs=outs, forms=forms, holds=holds, strips=strips, steps=steps, closed=closed,
                rims=rims, spread=spread, ok=ok, explained=float(M.A[ok].sum() / M.A.sum()))



# ------------------------------------------------------------- symmetry
def _rb_mirror(P, k, s):
    """Points mirrored across the plane (axis k) = s."""
    Q = np.array(P, float)
    Q[..., k] = 2.0 * s - Q[..., k]
    return Q


def rb_symmetry(M, planes, walls):
    """The mirror plane of the object, when it has one square to a world
    axis: where the scan, mirrored, falls on itself best (by cells of 2.5 mm,
    then finer), then set by what was read (the middles of planes facing each
    other, the round walls' centres). Both sides are then read together: the
    planes that are each other's mirror are set truly so (p["mirror"]: the
    other plane, itself when it crosses the mirror, -1), the round walls
    too. Returns dict(axis, s, score) or None."""
    def cells(P, size):
        q = np.floor(P / size).astype(np.int64) + 100000
        return (q[:, 0] * 400000 + q[:, 1]) * 400000 + q[:, 2]
    S = M.V[::max(len(M.V) // 120000, 1)]
    occ = np.unique(cells(M.V, 2.5))
    best = (0.0, 0, 0.0)
    for k in range(3):
        lo, hi = float(M.V[:, k].min()), float(M.V[:, k].max())
        for s in np.arange(0.5 * (lo + hi) - 0.15 * (hi - lo), 0.5 * (lo + hi) + 0.15 * (hi - lo) + 0.25, 0.5):
            key = cells(_rb_mirror(S, k, s), 2.5)
            i = np.clip(np.searchsorted(occ, key), 0, len(occ) - 1)
            score = float((occ[i] == key).mean())
            if score > best[0]:
                best = (score, k, float(s))
    score, k, s = best
    if score < RB_SYM_MIN:
        return None
    occ = np.unique(cells(M.V, 0.6))
    fine = []
    for t in np.arange(s - 0.7, s + 0.75, 0.1):
        key = cells(_rb_mirror(S, k, t), 0.6)
        i = np.clip(np.searchsorted(occ, key), 0, len(occ) - 1)
        fine.append((float((occ[i] == key).mean()), float(t)))
    s = max(fine)[1]
    # what was read says it finer: planes facing each other, the round walls' centres
    vals, wts = [], []
    for p in planes:
        for q in planes:
            if p["n"][k] > 0.9999 and q["n"][k] < -0.9999 and abs(0.5 * (p["o"] - q["o"]) - s) < 0.6:
                vals.append(0.5 * (p["o"] - q["o"]))
                wts.append(min(p["area"], q["area"]))
    for c in walls:
        if c["axis"] != k:
            ua, va = _rb_basis(np.eye(3)[c["axis"]])
            x = float((c["c"][0] * ua + c["c"][1] * va)[k])
            if abs(x - s) < 1.2 and c["cover"] >= 300.0:
                vals.append(x)
                wts.append(4.0 * c["area"] * (c["cover"] / 360.0) ** 2)
    if vals:
        s = float(np.average(vals, weights=wts))
    e = np.eye(3)[k]
    for p in planes:
        p["mirror"] = -1
    for i, p in enumerate(planes):
        if abs(p["n"][k]) < 1e-6:
            p["mirror"] = i
            continue
        n2, o2 = p["n"] - 2 * p["n"][k] * e, p["o"] - 2 * s * p["n"][k]
        near = [(abs(q["o"] - o2), j) for j, q in enumerate(planes) if j != i and q["n"] @ n2 > 0.9995
                and abs(q["o"] - o2) < 0.8]
        if near:
            p["mirror"] = min(near)[1]
    for i, p in enumerate(planes):
        j = p["mirror"]
        if j >= 0 and j != i and planes[j]["mirror"] != i:
            p["mirror"] = -1
    for i, p in enumerate(planes):
        j = p["mirror"]
        if j > i:
            q = planes[j]
            err = q["o"] - (p["o"] - 2 * s * p["n"][k])
            p["o"], q["o"] = float(p["o"] + 0.5 * err), float(q["o"] - 0.5 * err)
            q["n"] = p["n"] - 2 * p["n"][k] * e
    # the round walls
    for c in walls:
        c["mirror"] = False
    for i, c in enumerate(walls):
        if c["axis"] == k:
            twin = [q for q in walls[i:] if q["axis"] == k and np.linalg.norm(q["c"] - c["c"]) < 0.8
                    and abs(q["r"] - c["r"]) < 0.4 and abs(q["lo"] + c["hi"] - 2 * s) < 1.5
                    and abs(q["hi"] + c["lo"] - 2 * s) < 1.5]
            if twin and not c["mirror"]:
                q = twin[0]
                r, cc = 0.5 * (c["r"] + q["r"]), 0.5 * (c["c"] + q["c"])
                h0, h1 = 0.5 * (c["hi"] - q["lo"]), 0.5 * (q["hi"] - c["lo"])     # their ends' distances to the mirror
                c["r"] = q["r"] = float(r)
                c["c"], q["c"] = cc.copy(), cc.copy()
                c["hi"], q["lo"] = float(s + 0.5 * h0 + 0.5 * (c["hi"] - s)) if q is c else float(s + h0), float(s - h0)
                c["lo"], q["hi"] = float(s - h1), float(s + h1)
                c["mirror"] = q["mirror"] = True
            continue
        ua, va = _rb_basis(np.eye(3)[c["axis"]])
        j = 0 if abs(ua[k]) > 0.5 else 1
        w = float((ua if j == 0 else va)[k])
        if abs(c["c"][j] * w - s) < 1.2:
            c["c"][j] = s * w
            c["mirror"] = True
            continue
        for q in walls[i + 1:]:
            if (q["axis"] == c["axis"] and not q["mirror"] and abs(q["r"] - c["r"]) < 0.4
                    and abs(q["c"][j] * w + c["c"][j] * w - 2 * s) < 0.8 and abs(q["c"][1 - j] - c["c"][1 - j]) < 0.8
                    and abs(q["lo"] - c["lo"]) < 1.5 and abs(q["hi"] - c["hi"]) < 1.5):
                half = 0.5 * (c["c"][j] * w - q["c"][j] * w)
                c["c"][j], q["c"][j] = (s + half) * w, (s - half) * w
                c["c"][1 - j] = q["c"][1 - j] = 0.5 * (c["c"][1 - j] + q["c"][1 - j])
                for key in ("r", "lo", "hi"):
                    c[key] = q[key] = float(0.5 * (c[key] + q[key]))
                c["mirror"] = q["mirror"] = True
                break
    return dict(axis=k, s=s, score=score)


def _rb_sym_edges(planes, edges, sym):
    """Both sides read together: an edge and its mirror take one kind and one
    radius (the better read of the two); an edge read on one side only is
    given to the other."""
    k, s = sym["axis"], sym["s"]
    mir = [p.get("mirror", -1) for p in planes]
    by = {}
    for e in edges:
        by.setdefault((e["a"], e["b"]), []).append(e)
    rank = {"form": 2, "hold": 1, "unsure": 0}

    def ends(e):
        return [e["p"] + e["d"] * (t - e["p"] @ e["d"]) for t in (e["lo"], e["hi"])]

    new = []
    for e in list(edges):
        a2, b2 = mir[e["a"]], mir[e["b"]]
        if a2 < 0 or b2 < 0 or e.get("twin"):
            continue
        A, B = min(a2, b2), max(a2, b2)
        E0, E1 = [_rb_mirror(q, k, s) for q in ends(e)]
        d2 = np.cross(planes[A]["n"], planes[B]["n"])
        d2 /= np.linalg.norm(d2)
        t0, t1 = sorted((float(E0 @ d2), float(E1 @ d2)))
        twins = [f for f in by.get((A, B), []) if f is not e and not f.get("twin")
                 and min(f["hi"], t1) - max(f["lo"], t0) > 0.3 * min(f["hi"] - f["lo"], t1 - t0)]
        if (A, B) == (e["a"], e["b"]):
            # it crosses the mirror (or lies in it): its two ends at one distance
            if abs(e["d"][k]) > 0.9:
                half = 0.5 * (e["hi"] - e["lo"])
                mid = s * np.sign(e["d"][k])
                if abs(0.5 * (e["hi"] + e["lo"]) - mid) < 1.5:
                    e["lo"], e["hi"] = float(mid - half), float(mid + half)
            if not twins:
                continue
        if twins:
            f = max(twins, key=lambda f: min(f["hi"], t1) - max(f["lo"], t0))
            lead = e if (rank[e["kind"]], e.get("n", 0)) >= (rank[f["kind"]], f.get("n", 0)) else f
            if e["kind"] == f["kind"] == "form":
                e["r"] = f["r"] = 0.5 * (e["r"] + f["r"])
            else:
                for key in ("kind", "r", "convex"):
                    e[key] = f[key] = lead[key]
            # one extent, mirrored
            F0, F1 = [_rb_mirror(q, k, s) for q in ends(f)]
            u0, u1 = sorted((float(F0 @ e["d"]), float(F1 @ e["d"])))
            if "lo" not in e.get("caps", {}):
                e["lo"] = 0.5 * (e["lo"] + u0)
            if "hi" not in e.get("caps", {}):
                e["hi"] = 0.5 * (e["hi"] + u1)
            E0, E1 = [_rb_mirror(q, k, s) for q in ends(e)]
            f["lo"], f["hi"] = sorted((float(E0 @ f["d"]), float(E1 @ f["d"])))
            e["twin"] = f["twin"] = True
        elif e["kind"] in ("form", "hold"):
            m = dict(e, a=A, b=B, d=d2, p=_rb_mirror(e["p"], k, s), lo=t0, hi=t1, twin=True, caps={})
            for side, q in e.get("caps", {}).items():
                if mir[q] >= 0:
                    t = float(_rb_mirror(ends(e)[0 if side == "lo" else 1], k, s) @ d2)
                    m["caps"]["lo" if abs(t - t0) < abs(t - t1) else "hi"] = mir[q]
            e["twin"] = True
            new.append(m)
    edges += new
    return edges


def _rb_sym_poly(Q, w, s, tol=1.0):
    """A loop that crosses the mirror (in its plane: the line q . w = s) made
    truly its own mirror: each point and its twin set so, when every point
    has one (else left as read)."""
    R = Q - 2.0 * np.outer(Q @ w - s, w)
    twin = np.zeros(len(Q), int)
    for i in range(len(Q)):
        d = np.linalg.norm(Q - R[i], axis=1)
        twin[i] = int(np.argmin(d))
        if d[twin[i]] > tol:
            return Q
    if not (twin[twin] == np.arange(len(Q))).all():
        return Q
    out = Q.copy()
    for i, j in enumerate(twin):
        if j == i:
            out[i] = Q[i] - (Q[i] @ w - s) * w
        elif i < j:
            m = 0.5 * (Q[i] + R[j])
            out[i], out[j] = m, m - 2.0 * (m @ w - s) * w
    return out


def _rb_sym_rasters(M, planes, rasters, sym, cell):
    """Both sides read together: a plane and its mirror take one region, read
    in the first's frame (the second is its mirror, point for point); a plane
    that crosses the mirror takes its region and its mirror's. A cell one
    side has and the other has not is kept when the scan is there (near the
    plane) on the other side too: there the other side was only read less
    well; a hole on one side stays a hole on both."""
    k, s = sym["axis"], sym["s"]

    def near(i):
        p = planes[i]
        m = (np.abs(M.C @ p["n"] - p["o"]) < 1.2) & (M.Ns @ p["n"] > 0.7)
        return M.C[m]

    def cells(got):
        grid, mn, u, v = got
        ys, xs = np.nonzero(grid)
        return (xs[:, None] * cell + mn[0] + cell / 2) * u + (ys[:, None] * cell + mn[1] + cell / 2) * v

    for i, p in enumerate(planes):
        j = p.get("mirror", -1)
        if j < i or (rasters[i] is None and rasters[j] is None):
            continue
        u, v = _rb_basis(p["n"])
        base = p["o"] * p["n"]
        mine = cells(rasters[i]) + base if rasters[i] is not None else np.zeros((0, 3))
        if j == i:
            other = _rb_mirror(mine, k, s)
            n_mine = near(i)
            n_other = _rb_mirror(n_mine, k, s)
        else:
            q = planes[j]
            other = (_rb_mirror(cells(rasters[j]) + q["o"] * q["n"], k, s) if rasters[j] is not None
                     else np.zeros((0, 3)))
            n_mine, n_other = near(i), _rb_mirror(near(j), k, s)
        every = np.vstack([mine, other])
        P2 = np.stack([every @ u, every @ v], 1)
        mn0 = rasters[i][1] if rasters[i] is not None else P2.min(0)
        lo = mn0 + np.floor((P2.min(0) - 2.0 - mn0) / cell) * cell           # on the first's own lattice
        W, H = (np.ceil((P2.max(0) + 2.0 - lo) / cell).astype(int) + 1)

        def paint(P3, grow):
            g = np.zeros((H, W), bool)
            if len(P3):
                ij = ((np.stack([P3 @ u, P3 @ v], 1) - lo) / cell).astype(int)
                ok = (ij[:, 0] >= 0) & (ij[:, 0] < W) & (ij[:, 1] >= 0) & (ij[:, 1] < H)
                g[ij[ok, 1], ij[ok, 0]] = True
            return _rb_close(g, grow) if grow else g
        A, B = paint(mine, 0), paint(other, 1)
        NA, NB = _rb_dilate(paint(n_mine, 2), 2), _rb_dilate(paint(n_other, 2), 2)
        rasters[i] = ((A & B) | (A & NB) | (B & NA), lo, u, v)
        if j != i:
            rasters[j] = None


# ------------------------------------------------------------- outlines
def _rb_loops(mask):
    """The boundary loops of a raster mask (cell corners, counter-clockwise
    round filled cells)."""
    H, W = mask.shape
    m = np.zeros((H + 2, W + 2), bool)
    m[1:-1, 1:-1] = mask
    nxt = {}
    ys, xs = np.nonzero(m[1:-1, 1:-1] & ~m[:-2, 1:-1])          # filled, empty below (y-1)
    for y, x in zip(ys, xs):
        nxt.setdefault((x, y), []).append((x + 1, y))
    ys, xs = np.nonzero(m[1:-1, 1:-1] & ~m[2:, 1:-1])           # empty above
    for y, x in zip(ys, xs):
        nxt.setdefault((x + 1, y + 1), []).append((x, y + 1))
    ys, xs = np.nonzero(m[1:-1, 1:-1] & ~m[1:-1, :-2])          # empty left
    for y, x in zip(ys, xs):
        nxt.setdefault((x, y + 1), []).append((x, y))
    ys, xs = np.nonzero(m[1:-1, 1:-1] & ~m[1:-1, 2:])           # empty right
    for y, x in zip(ys, xs):
        nxt.setdefault((x + 1, y), []).append((x + 1, y + 1))
    loops = []
    while nxt:
        start = next(iter(nxt))
        loop, cur, prev = [start], start, None
        while True:
            outs = nxt.get(cur)
            if not outs:
                break
            if len(outs) > 1 and prev is not None:
                # a pinch: turn the same way every time (keeps the loops simple)
                dx, dy = cur[0] - prev[0], cur[1] - prev[1]
                outs.sort(key=lambda q: (dx * (q[1] - cur[1]) - dy * (q[0] - cur[0])))
            n = outs.pop(0)
            if not outs:
                del nxt[cur]
            prev, cur = cur, n
            if cur == start:
                break
            loop.append(cur)
        if len(loop) >= 4:
            loops.append(np.array(loop, float))
    return loops


def _rb_dp(P, tol):
    """Douglas-Peucker on a closed loop."""
    if len(P) < 4:
        return P
    # split at the two farthest points
    i0 = 0
    i1 = int(np.argmax(np.linalg.norm(P - P[0], axis=1)))

    def rec(Q):
        if len(Q) < 3:
            return [Q[0]]
        a, b = Q[0], Q[-1]
        ab = b - a
        L = np.linalg.norm(ab)
        if L < 1e-12:
            dd = np.linalg.norm(Q - a, axis=1)
        else:
            dd = np.abs(ab[0] * (Q[:, 1] - a[1]) - ab[1] * (Q[:, 0] - a[0])) / L
        k = int(np.argmax(dd))
        if dd[k] <= tol:
            return [a]
        return rec(Q[:k + 1]) + rec(Q[k:])
    A = rec(np.vstack([P[i0:i1 + 1]]))
    B = rec(np.vstack([P[i1:], P[:1]]))
    return np.array(A + B)


def _rb_straighten(P, tol_deg=6.0):
    """Sides near the plane's axes laid on them (a scan's 'almost straight'
    made straight): each side's direction snapped, then corners re-met."""
    n = len(P)
    if n < 3:
        return P
    lines = []
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        v = b - a
        L = np.linalg.norm(v)
        if L < 1e-9:
            lines.append((a, np.array([1.0, 0.0])))
            continue
        v /= L
        ang = np.degrees(np.arctan2(v[1], v[0]))
        q = round(ang / 90.0) * 90.0
        if abs(ang - q) < tol_deg:
            v = np.array([np.cos(np.radians(q)), np.sin(np.radians(q))])
            v[np.abs(v) < 1e-12] = 0
        mid = (a + b) * 0.5
        lines.append((mid, v))
    out = []
    for i in range(n):
        (p0, v0), (p1, v1) = lines[i - 1], lines[i]
        den = v0[0] * v1[1] - v0[1] * v1[0]
        if abs(den) < 1e-6:
            out.append(P[i])
            continue
        t = ((p1[0] - p0[0]) * v1[1] - (p1[1] - p0[1]) * v1[0]) / den
        q = p0 + v0 * t
        out.append(q if np.linalg.norm(q - P[i]) < 3.0 else P[i])
    return np.array(out)


def _rb_basis(n):
    """Two axes in the plane square to n: u along the world axis the plane
    holds when it holds one (the first of them), v = n ^ u."""
    a = np.eye(3)[int(np.argmin(np.round(np.abs(n), 6)))]
    u = a - n * (a @ n)
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


def _rb_dp_idx(P, tol):
    """Douglas-Peucker on a closed loop: the indices kept."""
    n = len(P)
    i1 = int(np.argmax(np.linalg.norm(P - P[0], axis=1)))
    keep = {0, i1}
    stack = [(0, i1), (i1, n)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        A, B = P[a], P[b % n]
        Q = P[a + 1:b]
        ab = B - A
        L = np.linalg.norm(ab)
        if L < 1e-12:
            dd = np.linalg.norm(Q - A, axis=1)
        else:
            dd = np.abs(ab[0] * (Q[:, 1] - A[1]) - ab[1] * (Q[:, 0] - A[0])) / L
        k = int(np.argmax(dd))
        if dd[k] > tol:
            m = a + 1 + k
            keep.add(m)
            stack += [(a, m), (m, b)]
    return sorted(keep)


_RB_S = 0.7071067811865476
# a side's class: along u, the diagonal, along v, the other diagonal
_RB_DIR = [(1.0, 0.0), (_RB_S, _RB_S), (0.0, 1.0), (-_RB_S, _RB_S)]
_RB_NRM = [(0.0, 1.0), (-_RB_S, _RB_S), (1.0, 0.0), (_RB_S, _RB_S)]


def _rb_area(Q):
    return 0.5 * float(np.sum(Q[:, 0] * np.roll(Q[:, 1], -1) - np.roll(Q[:, 0], -1) * Q[:, 1]))


def _rb_simple(Q):
    """No two sides of the polygon cross."""
    n = len(Q)
    A, B = Q, np.roll(Q, -1, axis=0)
    for i in range(n):
        j = np.arange(i + 2, n if i > 0 else n - 1)
        if not len(j):
            continue
        ab = B[i] - A[i]
        s1 = np.sign(ab[0] * (A[j, 1] - A[i, 1]) - ab[1] * (A[j, 0] - A[i, 0]))
        s2 = np.sign(ab[0] * (B[j, 1] - A[i, 1]) - ab[1] * (B[j, 0] - A[i, 0]))
        d = B[j] - A[j]
        s3 = np.sign(d[:, 0] * (A[i, 1] - A[j, 1]) - d[:, 1] * (A[i, 0] - A[j, 0]))
        s4 = np.sign(d[:, 0] * (B[i, 1] - A[j, 1]) - d[:, 1] * (B[i, 0] - A[j, 0]))
        if np.any((s1 * s2 < 0) & (s3 * s4 < 0)):
            return False
    return True


def _rb_sides(D, tol):
    """The loop cut in sides (Douglas-Peucker), each with its class (0, 45,
    90, 135 degrees, or free), its line and the loop's points it covers."""
    idx = _rb_dp_idx(D, tol)
    m = len(idx)
    sides = []
    for k in range(m):
        a, b = idx[k], idx[(k + 1) % m]
        pts = D[a:b + 1] if b > a else np.vstack([D[a:], D[:b + 1]])
        v = pts[-1] - pts[0]
        L = float(np.linalg.norm(v))
        if L < 1e-9:
            continue
        v = v / L
        ang = np.degrees(np.arctan2(v[1], v[0])) % 180.0
        c = int(round(ang / 45.0)) % 4
        dev = abs(((ang - c * 45.0 + 90.0) % 180.0) - 90.0)
        if dev < 15.0:
            nrm = np.array(_RB_NRM[c])
            dv = np.array(_RB_DIR[c])
            if dv @ v < 0:
                dv = -dv
        else:
            c, dv = None, v
            nrm = np.array([-v[1], v[0]])
        off = float(np.median(pts @ nrm))
        sides.append(dict(c=c, n=nrm, d=dv, off=off, raw=off, L=L, pts=pts))
    return sides


def _rb_merge_sides(sides, gap=0.8):
    """Consecutive sides of one class on (nearly) one line become one."""
    ch = True
    while ch and len(sides) > 3:
        ch = False
        for i in range(len(sides)):
            a, b = sides[i - 1], sides[i]
            if a is b or a["c"] is None or a["c"] != b["c"] or a["d"] @ b["d"] < 0 or abs(a["off"] - b["off"]) > gap:
                continue
            w = a["L"] + b["L"]
            a["off"] = (a["off"] * a["L"] + b["off"] * b["L"]) / w
            a["raw"] = (a["raw"] * a["L"] + b["raw"] * b["L"]) / w
            a["L"] = w
            a["pts"] = np.vstack([a["pts"], b["pts"]])
            sides.pop(i)
            ch = True
            break
    return sides


def _rb_meet(a, b):
    """Where two sides' lines meet (None when they run alike)."""
    Mx = np.array([a["n"], b["n"]])
    if abs(np.linalg.det(Mx)) < 0.05:
        return None
    return np.linalg.solve(Mx, [a["off"], b["off"]])


def _rb_regular(D, tol, snap=None, arcs=(), segments=RB_SEGMENTS, hold_r=RB_HOLD_R):
    """A loop as it would be drawn by hand: its sides laid at 0 / 45 / 90
    degrees on the construction lines (`snap`: class -> offsets), its tiny
    sides gone, its round corners as arcs of even segments (sharp under
    hold_r: a bevel later). Returns the polygon and its sides, or None."""
    area0 = _rb_area(D)
    sides = _rb_merge_sides(_rb_sides(D, tol))
    if len(sides) < 3:
        return None, []
    # tiny sides: a jog between two alike stays (square to them), others go
    i = 0
    while i < len(sides) and len(sides) > 3:
        s = sides[i]
        if s["L"] < 1.2:
            a, b = sides[i - 1], sides[(i + 1) % len(sides)]
            alike = a["c"] is not None and a["c"] == b["c"]
            if alike and abs(a["off"] - b["off"]) > 0.8:
                c = (a["c"] + 2) % 4
                s["c"], s["n"] = c, np.array(_RB_NRM[c])
                dv = np.array(_RB_DIR[c])
                s["d"] = dv if dv @ (s["pts"][-1] - s["pts"][0]) >= 0 else -dv
                s["off"] = s["raw"] = float(np.median(s["pts"] @ s["n"]))
                s["L"] = 1.2            # kept
            else:
                sides.pop(i)
                continue
        i += 1
    sides = _rb_merge_sides(sides)
    if len(sides) < 3:
        return None, []
    # the end of a slot or of a tongue, between two sides that run alike and face each other: square to them
    # when it is no longer than the way across (the scan's arch or slant; a real slanted end is longer)
    seen = 0
    while seen < len(sides) and len(sides) > 4:
        a = sides[0]
        for ln in ((1, 2) if a["c"] in (0, 2) else ()):
            run, b = sides[1:1 + ln], sides[1 + ln]
            across = abs(a["off"] - b["off"])
            if (b["c"] != a["c"] or a["d"] @ b["d"] > 0 or not 0.8 < across < 4.0 or any(q["c"] in (0, 2) for q in run)
                    or sum(q["L"] for q in run) > 1.3 * across):
                continue
            c = (a["c"] + 2) % 4
            nrm, dv = np.array(_RB_NRM[c]), np.array(_RB_DIR[c])
            pts = np.vstack([q["pts"] for q in run])
            if dv @ (pts[-1] - pts[0]) < 0:
                dv = -dv
            v = pts @ nrm
            off = float(np.percentile(v, 85.0 if np.median(v) > 0.5 * (v[0] + v[-1]) else 15.0))
            sides[1:1 + ln] = [dict(c=c, n=nrm, d=dv, off=off, raw=off, L=across, pts=pts)]
            seen = -1
            break
        seen += 1
        sides = sides[1:] + sides[:1]
    if snap:
        for s in sides:
            cand = snap.get(s["c"]) if s["c"] in (0, 2) else None
            if cand is not None and len(cand):
                k = int(np.argmin(np.abs(cand - s["off"])))
                if abs(cand[k] - s["off"]) < 0.6:
                    s["off"] = float(cand[k])
        sides = _rb_merge_sides(sides, 0.05)
        if len(sides) < 3:
            return None, []
    # round corners: between two square sides, a run that turns from one to the other
    n = len(sides)
    items = []           # ("line", side) or ("pts", points)
    used = [False] * n
    arcs_at = {}
    for i in range(n):
        a = sides[i]
        if a["c"] not in (0, 2):
            continue
        for ln in (0, 1, 2, 3):
            k = (i + ln + 1) % n
            run = [(i + 1 + q) % n for q in range(ln)]
            if k == i or i in run or any(sides[q]["c"] in (0, 2) for q in run) or any(used[q] for q in run):
                break
            b = sides[k]
            if b["c"] not in (0, 2):
                continue
            if b["c"] == a["c"]:
                break
            X = _rb_meet(a, b)
            Xr = _rb_meet(dict(n=a["n"], off=a["raw"]), dict(n=b["n"], off=b["raw"]))
            if X is None or Xr is None:
                break
            # the corner's points: off both lines (a side may hold the start of
            # the round); a round tangent to both has r = x + y + sqrt(2 x y)
            R = np.vstack([a["pts"][len(a["pts"]) // 2:]] + [sides[q]["pts"] for q in run]
                          + [b["pts"][:max(len(b["pts"]) // 2, 1)]])
            x, y = (Xr - R) @ a["d"], (R - Xr) @ b["d"]
            mid = (x > 0.3) & (y > 0.3)
            if mid.sum() < 6:
                break
            x, y = x[mid], y[mid]
            r = float(np.median(x + y + np.sqrt(2 * x * y)))
            res = float(np.median(np.abs(np.hypot(x - r, y - r) - r)))
            Pm = R[mid] - R[mid].mean(0)
            flat = float(np.median(np.abs(Pm @ np.linalg.eigh(Pm.T @ Pm)[1][:, 0])))
            if r > 30.0 or res > max(0.2, 0.05 * r) or flat <= res:
                break
            for q in run:
                used[q] = True
            if r >= hold_r:
                C = X - a["d"] * r + b["d"] * r
                for kc, kr in arcs:
                    if np.linalg.norm(kc - C) < 1.5 and abs(kr - r) < 1.0:
                        C, r = np.asarray(kc, float), float(kr)
                t = 0.5 * np.pi * np.arange(segments + 1) / float(segments)
                arcs_at[i] = C + r * (-b["d"][None, :] * np.cos(t)[:, None] + a["d"][None, :] * np.sin(t)[:, None])
            break
    for i in range(n):
        if used[i]:
            continue
        items.append(("line", sides[i]))
        if i in arcs_at:
            items.append(("pts", arcs_at[i]))
    if sum(1 for it in items if it[0] == "line") < 2:
        return None, []
    out = []
    m = len(items)
    for i in range(m):
        cur, nxt = items[i], items[(i + 1) % m]
        if cur[0] == "pts":
            out += list(cur[1])
            continue
        if nxt[0] == "pts":
            continue
        X = _rb_meet(cur[1], nxt[1])
        seam = 0.5 * (cur[1]["pts"][-1] + nxt[1]["pts"][0])
        if X is None or np.linalg.norm(X - seam) > 2.5:
            # they meet far away (or never): each stops at the seam, a short link between
            for sd in (cur[1], nxt[1]):
                out.append(seam + sd["n"] * (sd["off"] - seam @ sd["n"]))
        else:
            out.append(X)
    Q = np.array(out)
    # no point twice
    keep = [0]
    for i in range(1, len(Q)):
        if np.linalg.norm(Q[i] - Q[keep[-1]]) > 1e-6:
            keep.append(i)
    if len(keep) > 1 and np.linalg.norm(Q[keep[-1]] - Q[keep[0]]) < 1e-6:
        keep.pop()
    Q = _rb_no_spikes(Q[keep])
    if len(Q) < 3:
        return None, []
    ar = _rb_area(Q)
    if ar * area0 <= 0 or not (0.75 < ar / area0 < 1.3) or not _rb_simple(Q):
        return None, []
    return Q, [s for i, s in enumerate(sides) if not used[i]]


def _rb_no_spikes(Q, sharp=22.0, flat=2.0):
    """The polygon without its needle points (a corner sharper than `sharp`
    degrees) and without the points that lie on a straight side."""
    Q = list(Q)
    ch = True
    while ch and len(Q) > 3:
        ch = False
        for i in range(len(Q)):
            a, b = Q[i - 1] - Q[i], Q[(i + 1) % len(Q)] - Q[i]
            la, lb = np.linalg.norm(a), np.linalg.norm(b)
            if la < 1e-6 or lb < 1e-6:
                Q.pop(i)
                ch = True
                break
            ang = np.degrees(np.arccos(np.clip(a @ b / (la * lb), -1.0, 1.0)))
            if ang < sharp or ang > 180.0 - flat:
                Q.pop(i)
                ch = True
                break
    return np.array(Q)


def _rb_round_loop(D, segments=RB_SEGMENTS, rounds=()):
    """A loop that is a circle or a slot: its clean polygon (as it winds),
    else None. `rounds`: the circles known here (centre, radius: the round
    walls that cross the plane); a loop near one takes it, point for point."""
    area = _rb_area(D)
    n = 4 * segments
    t = 2 * np.pi * np.arange(n) / n
    for kc, kr in rounds:
        rad = np.linalg.norm(D - kc, axis=1)
        if abs(float(np.median(rad)) - kr) < 1.0 and np.percentile(np.abs(rad - kr), 90) < max(0.8, 0.15 * kr):
            Q = kc + kr * np.stack([np.cos(t), np.sin(t)], 1)
            return Q if area > 0 else Q[::-1]
    c = D.mean(0)
    X = D - c
    rad = np.linalg.norm(X, axis=1)
    r0 = float(np.median(rad))
    dev = np.abs(rad - r0)
    if r0 > 0.8 and np.median(dev) < max(0.15, 0.03 * r0) and np.percentile(dev, 95) < max(0.45, 0.1 * r0):
        Q = c + r0 * np.stack([np.cos(t), np.sin(t)], 1)
        return Q if area > 0 else Q[::-1]
    w, vec = np.linalg.eigh(X.T @ X)
    e = vec[:, 1]
    ang = np.degrees(np.arctan2(e[1], e[0]))
    q = round(ang / 45.0) * 45.0
    if abs(ang - q) < 10.0:
        e = np.array([np.cos(np.radians(q)), np.sin(np.radians(q))])
    f = np.array([-e[1], e[0]])
    a, b = X @ e, X @ f
    ca, cb = 0.5 * (a.max() + a.min()), 0.5 * (b.max() + b.min())
    a, b = a - ca, b - cb
    hl, hw = float(np.percentile(np.abs(a), 98)), float(np.percentile(np.abs(b), 98))
    if hw < 0.6 or hl < 1.15 * hw or hl > 12 * hw:
        return None
    s = hl - hw
    dev = np.abs(np.hypot(np.maximum(np.abs(a) - s, 0.0), b) - hw)
    if np.median(dev) > max(0.15, 0.05 * hw) or np.percentile(dev, 95) > max(0.45, 0.2 * hw):
        return None
    c2 = c + e * ca + f * cb
    t = np.pi * np.arange(2 * segments + 1) / (2.0 * segments) - 0.5 * np.pi
    right = c2 + e * s + hw * (np.cos(t)[:, None] * e + np.sin(t)[:, None] * f)
    left = c2 - e * s - hw * (np.cos(t)[:, None] * e + np.sin(t)[:, None] * f)
    Q = np.vstack([right, left])
    return Q if area > 0 else Q[::-1]


def _rb_flood(seed, allowed):
    """The allowed cells reached from the seed."""
    cur = seed.copy()
    while True:
        nxt = (_rb_dilate(cur, 2) & allowed) | cur
        if (nxt == cur).all():
            return cur
        cur = nxt


def _rb_raster(M, planes, owner, lab, edges, r, cell, detail):
    """A plane's region on a raster in its own plane: its faces, the low
    details standing on it filled (the plate runs under them, as it would be
    modelled), grown to and cut at its edges. (grid, origin, u, v) or None."""
    pl = planes[r]
    n, o = pl["n"], pl["o"]
    u, v = _rb_basis(n)
    m = (owner == r) & (np.abs(M.C @ n - o) < RB_ON_PLANE)
    if lab is not None:
        m |= lab == r
    if not m.any():
        return None
    # the faces drawn on the raster (sampled finer than a cell)
    fi = np.nonzero(m)[0]
    T = M.V[M.F[fi]]
    T2 = np.stack([T @ u, T @ v], -1)
    mn = T2.reshape(-1, 2).min(0) - 3.0
    mx = T2.reshape(-1, 2).max(0) + 3.0
    W, H = (np.ceil((mx - mn) / cell).astype(int) + 1)
    grid = np.zeros((H, W), bool)
    side = np.max(np.linalg.norm(T2 - np.roll(T2, 1, axis=1), axis=2), axis=1)
    ks = np.clip(np.ceil(side / (cell * 0.7)).astype(int), 1, 400)
    for k in np.unique(ks):
        sel = ks == k
        ii, jj = np.meshgrid(np.arange(k + 1), np.arange(k + 1))
        keep = ii + jj <= k
        w1, w2 = ii[keep] / float(k), jj[keep] / float(k)
        w0 = 1.0 - w1 - w2
        Q = (T2[sel, 0, None, :] * w0[None, :, None] + T2[sel, 1, None, :] * w1[None, :, None]
             + T2[sel, 2, None, :] * w2[None, :, None]).reshape(-1, 2)
        ij = ((Q - mn) / cell).astype(int)
        grid[ij[:, 1], ij[:, 0]] = True
    # close the scan's speckle
    grid = _rb_close(grid, 3)
    if detail > 0:
        # what stands on the plane: all of a low detail (a rib, a bolt, a
        # raised panel under `detail` high) is filled; what joins a taller
        # part is left out
        h = M.C @ n - o
        cu, cv = M.C @ u, M.C @ v
        box = (h > RB_ON_PLANE) & (h < 60.0) & (cu > mn[0]) & (cu < mx[0]) & (cv > mn[1]) & (cv < mx[1])
        if box.any():
            ij = ((np.stack([cu[box], cv[box]], 1) - mn) / cell).astype(int)
            top = np.zeros((H, W))
            np.maximum.at(top, (ij[:, 1], ij[:, 0]), h[box])
            above = _rb_close(top > 0, 2) & ~grid
            tall = _rb_flood(top > detail, above | (top > detail))
            grid |= _rb_flood(grid, above & ~tall)
            grid = _rb_close(grid, 3)
    # each cell's 3D point on the plane
    gx, gy = np.meshgrid(np.arange(W) * cell + mn[0] + cell / 2, np.arange(H) * cell + mn[1] + cell / 2)
    P3 = (gx[..., None] * u + gy[..., None] * v + o * n)
    mine = [e for e in edges if r in (e["a"], e["b"]) and e["kind"] in ("hold", "form")]
    grown = _rb_dilate(grid, int(3.0 / cell))
    adds, cuts = [], []
    for e in mine:
        other = e["b"] if e["a"] == r else e["a"]
        nb, ob = planes[other]["n"], planes[other]["o"]
        t = P3 @ e["d"]
        band = (t > e["lo"] - 0.5) & (t < e["hi"] + 0.5)
        sb = P3 @ nb - ob
        cut = 0.0 if e["kind"] == "hold" else e["r"] * (1.0 - e.get("c", 0.0))
        if e["convex"]:
            ok = sb <= -cut
            reach = (sb > -cut - 3.0)
        else:
            ok = sb >= cut
            reach = (sb < cut + 3.0)
        # grow up to the line within the band; cut there once all have grown
        adds.append(band & reach & ok & grown)
        cuts.append(band & ~ok)
    for e in edges:
        if e["kind"] != "form" or r not in e.get("caps", {}).values() or abs(e.get("c", 0.0)) > 0.05:
            continue
        na, nb = planes[e["a"]]["n"], planes[e["b"]]["n"]
        sg = -1.0 if e["convex"] else 1.0
        x = sg * (P3 @ na - planes[e["a"]]["o"])
        y = sg * (P3 @ nb - planes[e["b"]]["o"])
        rr = e["r"]
        # beyond the round's arc, in the corner square: not this plane's
        cuts.append((x < rr) & (y < rr) & (np.hypot(x - rr, y - rr) > rr) & (x > -1.0) & (y > -1.0))
    for m_ in adds:
        grid |= m_
    for m_ in cuts:
        grid &= ~m_
    return grid, mn, u, v


def _rb_cluster(vals, wts, tol=0.5):
    """Values gathered where they crowd (weighted): the crowds' means."""
    if not len(vals):
        return np.zeros(0)
    o = np.argsort(vals)
    vals, wts = np.asarray(vals, float)[o], np.asarray(wts, float)[o]
    out, s, w, last = [], 0.0, 0.0, None
    for x, k in zip(vals, wts):
        if last is not None and x - last > tol:
            out.append(s / w)
            s = w = 0.0
        s += x * k
        w += k
        last = x
    out.append(s / w)
    return np.array(out)


def rb_dense(M, planes, owner, edges, cell=RB_CELL, lab=None, detail=RB_DETAIL, sym=None):
    """Each plane's loops as its raster gives them: (loops, u, v) per plane
    (none for a plane that is drawn as its mirror's mirror)."""
    rasters = [_rb_raster(M, planes, owner, lab, edges, r, cell, detail) for r in range(len(planes))]
    if sym is not None:
        _rb_sym_rasters(M, planes, rasters, sym, cell)
    dense = []
    for r in range(len(planes)):
        got = rasters[r]
        loops = []
        if got is not None:
            grid, mn, u, v = got
            # no tail, no slit thinner than RB_THIN: nobody would model them
            k = max(int(round(0.5 * RB_THIN / cell)), 1)
            grid = _rb_square(_rb_square(grid, k, False), k, True)       # opened
            grid = _rb_square(_rb_square(grid, k, True), k, False)       # closed
            for L in _rb_loops(grid):
                Q = L * cell + mn
                if abs(_rb_area(Q)) >= 3.0:
                    loops.append(Q)
            dense.append((loops, u, v))
        else:
            dense.append(([], None, None))
    return dense


def rb_outlines(M, planes, owner, edges, cell=RB_CELL, tol=RB_SIMPLIFY, lab=None, detail=RB_DETAIL,
                segments=RB_SEGMENTS, hold_r=RB_HOLD_R, dense=None, min_area=RB_MIN_PLANE, cyls=(), sym=None):
    """Each plane's n-gons, as drawn by hand: its region read on a raster in
    its own plane (see _rb_raster), then each loop a circle, a slot, or sides
    at 0 / 45 / 90 degrees laid on construction lines shared by the whole
    object (the planes' own positions, the bevels' tangent lines, and where
    sides crowd), round corners as arcs of even segments. Per plane, loops
    (pts in 3D, uv in the plane, hole or not)."""
    # 1. the loops as the raster gives them
    if dense is None:
        dense = rb_dense(M, planes, owner, edges, cell, lab, detail, sym)
    # 2. the construction lines, per world axis: the planes, the tangent
    # lines of the form bevels, then where the sides themselves crowd
    fixed = {0: [], 1: [], 2: []}
    world = lambda w: float(np.abs(w).max()) > 0.9999
    for p in planes:
        if world(p["n"]):
            k = int(np.argmax(np.abs(p["n"])))
            fixed[k].append(p["o"] * p["n"][k])
    for e in edges:
        if e["kind"] != "form":
            continue
        for q in (e["a"], e["b"]):
            p = planes[q]
            if not world(p["n"]):
                continue
            k = int(np.argmax(np.abs(p["n"])))
            t = e["r"] * (1.0 - e.get("c", 0.0))
            fixed[k].append((p["o"] - t if e["convex"] else p["o"] + t) * p["n"][k])
    for c in cyls:
        # a round wall's ends, and its centre
        ua, va = _rb_basis(np.eye(3)[c["axis"]])
        fixed[c["axis"]] += [c["lo"], c["hi"]]
        ku, kv = int(np.argmax(np.abs(ua))), int(np.argmax(np.abs(va)))
        fixed[ku].append(c["c"][0] * ua[ku])
        fixed[kv].append(c["c"][1] * va[kv])
    loose = {0: ([], []), 1: ([], []), 2: ([], [])}
    for loops, u, v in dense:
        for D in loops:
            if _rb_round_loop(D, segments) is not None:
                continue
            _, sides = _rb_regular(D, tol, None, (), segments, hold_r)
            for s in sides:
                if s["c"] not in (0, 2) or s["L"] < 2.0:
                    continue
                w = v if s["c"] == 0 else u          # the axis its offset is along
                if not world(w):
                    continue
                k = int(np.argmax(np.abs(w)))
                loose[k][0].append(s["off"] * w[k])
                loose[k][1].append(s["L"])
    lines = {}
    for k in range(3):
        fx = np.array(sorted(fixed[k]))
        vals, wts = np.array(loose[k][0]), np.array(loose[k][1])
        if len(fx) and len(vals):
            far = np.min(np.abs(vals[:, None] - fx[None, :]), axis=1) > 0.6
            vals, wts = vals[far], wts[far]
        lines[k] = np.concatenate([fx, _rb_cluster(vals, wts)])
        if sym is not None and sym["axis"] == k and len(lines[k]):
            # the same lines on both sides of the mirror
            half = _rb_cluster(np.abs(lines[k] - sym["s"]), np.ones(len(lines[k])), 0.3)
            lines[k] = np.unique(np.concatenate([sym["s"] + half, sym["s"] - half]))
    # 3. each loop drawn clean
    out = []
    for r, (loops, u, v) in enumerate(dense):
        res = []
        if loops:
            pl = planes[r]
            ku, kv = int(np.argmax(np.abs(u))), int(np.argmax(np.abs(v)))
            snap = {}
            if world(v):
                snap[0] = lines[kv] * v[kv]
            if world(u):
                snap[2] = lines[ku] * u[ku]
            arcs = []
            for e in edges:
                if e["kind"] == "form" and r in e.get("caps", {}).values() and abs(e.get("c", 0.0)) < 0.05:
                    sg = -1.0 if e["convex"] else 1.0
                    c3 = e["p"] + sg * e["r"] * (planes[e["a"]]["n"] + planes[e["b"]]["n"])
                    arcs.append((np.array([c3 @ u, c3 @ v]), e["r"]))
            # the round walls that cross this plane: their circles are known
            rounds = []
            if world(pl["n"]):
                kn = int(np.argmax(np.abs(pl["n"])))
                for c in cyls:
                    if c["axis"] == kn and c["lo"] - 1.0 <= pl["o"] * pl["n"][kn] <= c["hi"] + 1.0:
                        ua, va = _rb_basis(np.eye(3)[kn])
                        c3 = c["c"][0] * ua + c["c"][1] * va
                        rounds.append((np.array([c3 @ u, c3 @ v]), c["r"]))
            # a plane that crosses the mirror: the mirror's line in it
            w2 = None
            if sym is not None and pl.get("mirror", -1) == r:
                ek = np.eye(3)[sym["axis"]]
                w2 = np.array([ek @ u, ek @ v])
            for D in loops:
                Q = _rb_round_loop(D, segments, rounds)
                if Q is None:
                    Q, _ = _rb_regular(D, tol, snap, arcs, segments, hold_r)
                if Q is None:
                    Q, _ = _rb_regular(D, tol, None, arcs, segments, hold_r)
                if Q is None:
                    Q = _rb_straighten(_rb_dp(D, tol))
                    if len(Q) < 3:
                        continue
                if w2 is not None:
                    Q = _rb_sym_poly(Q, w2, sym["s"])
                ar = _rb_area(Q)
                per = float(np.sum(np.linalg.norm(Q - np.roll(Q, -1, axis=0), axis=1)))
                if abs(ar) < (6.0 if ar < 0 else min_area) or 2.0 * abs(ar) / max(per, 1e-9) < 0.75:
                    continue
                res.append(dict(pts=Q[:, :1] * u + Q[:, 1:] * v + pl["o"] * pl["n"], hole=ar < 0,
                                area=abs(ar), uv=Q))
            res.sort(key=lambda t: -t["area"])
        out.append(res)
    if sym is not None:
        # a plane drawn as its mirror's mirror, point for point
        for r, pl in enumerate(planes):
            j = pl.get("mirror", -1)
            if j < 0 or j >= r:
                continue
            out[r].extend(_rb_twin_loops(out[j], pl, sym))
    return out


def _rb_dilate(g, k):
    out = g.copy()
    for _ in range(k):
        o = out.copy()
        o[1:] |= out[:-1]
        o[:-1] |= out[1:]
        o[:, 1:] |= out[:, :-1]
        o[:, :-1] |= out[:, 1:]
        out = o
    return out


def _rb_square(g, k, grow):
    """Dilated (grow) or eroded by a square of k cells each way: unlike
    _rb_dilate's diamond, it leaves the square corners as they are."""
    out = g if grow else ~g
    for ax in (0, 1):
        o = out.copy()
        for q in range(1, k + 1):
            if ax == 0:
                o[q:] |= out[:-q]
                o[:-q] |= out[q:]
            else:
                o[:, q:] |= out[:, :-q]
                o[:, :-q] |= out[:, q:]
        out = o
    return out if grow else ~out


def _rb_erode(g, k):
    return ~_rb_dilate(~g, k)


def _rb_close(g, k):
    return _rb_erode(_rb_dilate(g, k), k)


# ------------------------------- 5. what is drawn of the scan, the step walls
def _rb_in_loops(P, loops):
    """Which 2D points lie in a plane's drawn faces (even-odd over its loops)."""
    x, y = P[:, 0], P[:, 1]
    inside = np.zeros(len(P), bool)
    for lp in loops:
        Q = lp["uv"]
        for i in range(len(Q)):
            (x0, y0), (x1, y1) = Q[i], Q[(i + 1) % len(Q)]
            if y0 == y1:
                continue
            c = (y0 > y) != (y1 > y)
            c[c] = x[c] < x0 + (y[c] - y0) * (x1 - x0) / (y1 - y0)
            inside ^= c
    return inside


def rb_cover(M, planes, outs, walls=(), forms=(), steps=(), tol=0.6):
    """Which faces of the scan lie on what was drawn, within tol and facing
    the same way: a plane's n-gons, a round wall's tube, a form bevel's
    strip, a step's wall. The rest is what the reconstruction leaves out."""
    ok = np.zeros(M.nf, bool)
    C, N = M.C, M.Ns
    for pl, loops in zip(planes, outs):
        if not loops:
            continue
        near = np.nonzero((np.abs(C @ pl["n"] - pl["o"]) < tol) & (N @ pl["n"] > 0.7))[0]
        if len(near):
            u, v = _rb_basis(pl["n"])
            ok[near[_rb_in_loops(np.stack([C[near] @ u, C[near] @ v], 1), loops)]] = True
    for c in walls:
        a = _rb_wall_axis(c)
        u, v = _rb_basis(a)
        x, y, t = C @ u - c["c"][0], C @ v - c["c"][1], C @ a
        m = (np.abs(np.hypot(x, y) - c["r"]) < max(tol, 0.05 * c["r"])) & (t > c["lo"] - tol) & (t < c["hi"] + tol)
        if not c["full"]:
            m &= np.mod(np.arctan2(y, x) - c["a0"], 2 * np.pi) <= c["sides"] * 2 * np.pi / c["of"] + 0.05
        ok |= m
    for e in forms:
        na, nb = e["na"], e["nb"]
        cab = float(na @ nb)
        sg = -1.0 if e["convex"] else 1.0
        X = C - (e["p"] + sg * e["r"] / (1.0 + cab) * (na + nb))
        t = C @ e["d"]
        X = X - np.outer(X @ e["d"], e["d"])
        rad = np.linalg.norm(X, axis=1)
        mid = (na + nb) / np.linalg.norm(na + nb)
        ok |= (np.abs(rad - e["r"]) < max(tol, 0.08 * e["r"])) & (t > e["lo"] - tol) & (t < e["hi"] + tol) & \
            (-sg * (X @ mid) >= rad * (np.cos(0.5 * np.arccos(np.clip(cab, -1, 1))) - 0.05))
    for w in steps:
        n = planes[w["plane"]]["n"]
        z = planes[w["plane"]]["o"] - C @ n
        P = w["top"]
        near = np.nonzero((z > -tol) & (z < w["depth"] + tol) & (np.abs(N @ n) < 0.7))[0]
        for i in range(len(P) - 1):
            d = P[i + 1] - P[i]
            L = np.linalg.norm(d)
            d = d / max(L, 1e-9)
            X = C[near] - P[i]
            t = X @ d
            ok[near[(t > -tol) & (t < L + tol) & (np.abs(X @ np.cross(d, n)) < tol)]] = True
    return ok


def rb_cover_holds(M, holds, tol=0.6):
    """The faces in a holding bevel's round: accounted for by its green edge."""
    ok = np.zeros(M.nf, bool)
    for e in holds:
        X = M.C - e["p"]
        t = M.C @ e["d"]
        X = X - np.outer(X @ e["d"], e["d"])
        ok |= (np.einsum("ij,ij->i", X, X) < max(1.0, 1.5 * e["r"] + tol) ** 2) & (t > e["lo"]) & (t < e["hi"])
    return ok


def _rb_twin_loops(loops, pl, sym):
    """A plane's loops as its mirror's, mirrored point for point."""
    u, v = _rb_basis(pl["n"])
    res = []
    for lp in loops:
        P3 = _rb_mirror(lp["pts"], sym["axis"], sym["s"])
        Q = np.stack([P3 @ u, P3 @ v], 1)
        if (_rb_area(Q) < 0) != lp["hole"]:
            P3, Q = P3[::-1], Q[::-1]
        res.append(dict(pts=P3, hole=lp["hole"], area=lp["area"], uv=Q))
    return res


def _rb_push_sides(Q, off):
    """The polygon with each side pushed out by its own amount (a loop runs
    with its face on the left, so out is on the right). Two sides in line
    pushed differently get a jog between them. Returns the new points and,
    per side, the indices of its two ends in them."""
    m = len(Q)
    D = np.roll(Q, -1, axis=0) - Q
    D = D / np.maximum(np.linalg.norm(D, axis=1), 1e-9)[:, None]
    O = np.stack([D[:, 1], -D[:, 0]], 1)
    pts, first, last = [], [0] * m, [0] * m
    for i in range(m):
        h = i - 1
        a, b = Q[i] + O[h] * off[h], Q[i] + O[i] * off[i]
        cr = D[h, 0] * D[i, 1] - D[h, 1] * D[i, 0]
        if abs(cr) > 0.15:
            # where the two pushed lines meet
            t = ((b[0] - a[0]) * D[i, 1] - (b[1] - a[1]) * D[i, 0]) / cr
            pts.append(a + D[h] * t)
            last[h] = first[i] = len(pts) - 1
        elif np.linalg.norm(a - b) < 0.05:
            pts.append(0.5 * (a + b))
            last[h] = first[i] = len(pts) - 1
        else:
            pts += [a, b]
            last[h], first[i] = len(pts) - 2, len(pts) - 1
    return np.array(pts), first, last


def rb_steps(M, planes, outs, drawn, sym=None, reach=8.0, cell=0.5, tol=0.6, out_max=3.0, min_len=3.0):
    """The walls of the steps. Out of a side of a plane's outline, where the
    scan goes straight down to a plane facing the same way (and that plane
    is there at its foot), a wall between the two: what joins a raised plate
    to the face it stands on, a pocket's floor to its rim. Read on the scan,
    not guessed from the outlines; a side that a drawn plane already closes
    is left alone. The scan's wall stands a bevel's width out of the flat
    face: the side is pushed out to it (the loops in `outs` are changed), so
    the face and its wall share a sharp edge, kept green when the scan had a
    bevel there. Per wall: its plane, the plane it lands on, the depth, the
    bevel's width and its top points (a run of sides, each a quad down)."""
    res = []
    mir = [p.get("mirror", -1) for p in planes] if sym is not None else [-1] * len(planes)
    for k, (pl, loops) in enumerate(zip(planes, outs)):
        if not loops or (0 <= mir[k] < k):
            continue
        n = pl["n"]
        u, v = _rb_basis(n)
        below = sorted((pl["o"] - q["o"], j) for j, q in enumerate(planes)
                       if j != k and outs[j] and float(q["n"] @ n) > 0.9995 and 0.3 < pl["o"] - q["o"] < reach)
        if not below:
            continue
        z = pl["o"] - M.C @ n
        zone = (z > -tol) & (z < reach + tol)
        dot = M.Ns @ n
        side = np.nonzero(zone & (np.abs(dot) < 0.45) & ~drawn)[0]
        floor = np.nonzero(zone & (dot > 0.8))[0]
        if len(side) < 8:
            continue
        Su, Sv, Sz = M.C[side] @ u, M.C[side] @ v, z[side]
        Nu, Nv = M.Ns[side] @ u, M.Ns[side] @ v
        Fu, Fv, Fz = M.C[floor] @ u, M.C[floor] @ v, z[floor]
        nz = int(np.ceil(reach / cell))
        changed = False
        for lp in loops:
            Q = lp["uv"]
            m = len(Q)
            if m < 3:
                continue
            D = np.roll(Q, -1, axis=0) - Q
            Ls = np.linalg.norm(D, axis=1)
            D = D / np.maximum(Ls, 1e-9)[:, None]
            O = np.stack([D[:, 1], -D[:, 0]], 1)
            land, off = [-1] * m, np.zeros(m)
            for i in range(m):
                L = float(Ls[i])
                if L < 0.2:
                    continue
                a, d, o = Q[i], D[i], O[i]
                s = (Su - a[0]) * o[0] + (Sv - a[1]) * o[1]
                t = (Su - a[0]) * d[0] + (Sv - a[1]) * d[1]
                face = (t > 0) & (t < L) & (s > -tol) & (s < out_max) & (Nu * o[0] + Nv * o[1] > 0.7)
                deep = face & (Sz > 0.3)
                if deep.sum() < 3:
                    continue
                # where the wall stands: the nearest crowd of faces out of the side
                h, be = np.histogram(s[deep], bins=np.arange(-tol, out_max + 0.2, 0.2))
                b = int(np.argmax(h >= 0.5 * h.max()))
                s0 = float(np.median(s[deep & (np.abs(s - (be[b] + 0.1)) < 0.3)]))
                s0 = 0.0 if abs(s0) < 0.25 else round(s0 / 0.05) * 0.05
                sel = face & (np.abs(s - s0) < tol)
                nt = max(int(round(L / cell)), 1)
                H = np.zeros((nz, nt), bool)
                H[np.clip((Sz[sel] / cell).astype(int), 0, nz - 1), np.minimum((t[sel] / L * nt).astype(int), nt - 1)] = True
                row = H.mean(1)
                fs = (Fu - a[0]) * o[0] + (Fv - a[1]) * o[1] - s0
                ft = (Fu - a[0]) * d[0] + (Fv - a[1]) * d[1]
                fsel = (fs > 0.2) & (fs < 3.0) & (ft > 0) & (ft < L)
                for dz, j in reversed(below):
                    # between the bevel at the top and the one at the foot, the wall is there
                    skip = min(1.2, 0.3 * dz)
                    r0, r1 = int(skip / cell), max(int(np.ceil((dz - skip) / cell)), int(skip / cell) + 1)
                    if row[r0:r1].mean() < 0.6 or row[r0:r1].min() < 0.3:
                        continue
                    g = fsel & (np.abs(Fz - dz) < tol)
                    if len(np.unique(np.minimum((ft[g] / L * nt).astype(int), nt - 1))) < 0.4 * nt:
                        continue
                    land[i], off[i] = j, s0
                    break
            # short sides (an arc's) follow their neighbours; a lone short wall is none
            for i in range(m):
                a, b = land[i - 1], land[(i + 1) % m]
                if Ls[i] < 2.0 and a == b and land[i] != a and (a >= 0 or Ls[i - 1] > 2.0 or Ls[(i + 1) % m] > 2.0):
                    land[i], off[i] = a, (off[i - 1] if a >= 0 else 0.0)
            if sym is not None and mir[k] == k:
                # a face across the mirror: its two halves alike
                mid = Q + 0.5 * D * Ls[:, None]
                P3 = _rb_mirror(mid[:, :1] * u + mid[:, 1:] * v + pl["o"] * n, sym["axis"], sym["s"])
                tw = np.stack([P3 @ u, P3 @ v], 1)
                for i in range(m):
                    dd = np.linalg.norm(mid - tw[i], axis=1)
                    i2 = int(np.argmin(dd))
                    if i2 <= i or dd[i2] > 0.05:
                        continue
                    if land[i] < 0 or land[i2] < 0:
                        q = i if land[i] >= 0 else i2
                        land[i], land[i2], off[i], off[i2] = land[q], land[q], off[q], off[q]
                    elif land[i] == land[i2]:
                        off[i] = off[i2] = 0.5 * (off[i] + off[i2])
            if all(j < 0 for j in land):
                continue
            # runs of sides landing on one plane
            start = next((i for i in range(m) if land[i] != land[i - 1]), 0)
            runs, i = [], 0
            while i < m:
                j = land[(start + i) % m]
                e = i
                while e < m and land[(start + e) % m] == j:
                    e += 1
                idx = [(start + q) % m for q in range(i, e)]
                if j >= 0 and len(idx) < m and (Ls[idx].sum() < min_len or Ls[idx].max() < 2.0):
                    # too short, or a piece of a round alone: none
                    for q in idx:
                        land[q], off[q] = -1, 0.0
                elif j >= 0:
                    short = [q for q in idx if Ls[q] < 2.0]
                    if len(short) >= 3:
                        off[short] = float(np.median(off[short]))
                    runs.append((j, idx))
                i = e
            if not runs:
                continue
            Q2, first, last = _rb_push_sides(Q, off)
            if np.any(off != 0.0):
                a0, a1 = _rb_area(Q), _rb_area(Q2)
                if (a0 < 0) != (a1 < 0) or abs(a1) > 1.5 * abs(a0) + 20.0 or abs(a1) < 0.5 * abs(a0) or not _rb_simple(Q2):
                    # pushing would spoil the outline: the walls where it stays as drawn only
                    for q in range(m):
                        if off[q] != 0.0:
                            land[q], off[q] = -1, 0.0
                    runs = [(j, [q for q in idx if land[q] >= 0]) for j, idx in runs]
                    runs = [(j, idx) for j, idx in runs if idx and all(b - a in (1, 1 - m) for a, b in zip(idx, idx[1:]))]
                    Q2, first, last = _rb_push_sides(Q, off)
                else:
                    lp["uv"], lp["area"] = Q2, abs(a1)
                    lp["pts"] = Q2[:, :1] * u + Q2[:, 1:] * v + pl["o"] * n
                    changed = True
            P3 = Q2[:, :1] * u + Q2[:, 1:] * v + pl["o"] * n
            for j, idx in runs:
                top = []
                for q in idx:
                    for w in (first[q], last[q]):
                        if not top or w != top[-1]:
                            top.append(w)
                res.append(dict(plane=k, to=j, depth=float(pl["o"] - planes[j]["o"]), top=P3[top],
                                bevel=float(np.max(off[idx])), closed=(len(idx) == m)))
        if changed and sym is not None and mir[k] > k:
            outs[mir[k]] = _rb_twin_loops(loops, planes[mir[k]], sym)
    if sym is not None:
        # a twin plane's walls: its mirror's, mirrored
        for w in list(res):
            j = mir[w["plane"]]
            if j > w["plane"]:
                # it lands on the twin of the plane the first lands on, else on the plane found at that depth
                to = mir[w["to"]]
                if to < 0:
                    near = [(abs(planes[j]["o"] - q["o"] - w["depth"]), i) for i, q in enumerate(planes)
                            if i != j and outs[i] and float(q["n"] @ planes[j]["n"]) > 0.9995]
                    to = min(near)[1] if near and min(near)[0] < 0.6 else -1
                depth = w["depth"] if to < 0 else float(planes[j]["o"] - planes[to]["o"])
                res.append(dict(plane=j, to=to, depth=depth, closed=w["closed"], bevel=w["bevel"],
                                top=_rb_mirror(w["top"], sym["axis"], sym["s"])[::-1]))
    return res


def rb_step_mesh(w, planes):
    """A step's wall as quads: its points, its quads (facing out of the face above)."""
    n = planes[w["plane"]]["n"]
    P = np.asarray(w["top"])
    k = len(P)
    pts = np.vstack([P, P - n * w["depth"]])
    quads = [[i, k + i, k + i + 1, i + 1] for i in range(k - 1)]
    return pts, quads


# ------------------------------------------------- 6. the closed object
def _rb_half_edges(F, nv):
    """twin[h] for half-edge h = 3 f + i (F[f, i] -> F[f, i + 1]); -1 on a border or a non-manifold edge."""
    nf = len(F)
    a = F.reshape(-1); b = np.roll(F, -1, axis=1).reshape(-1)
    key = np.minimum(a, b) * nv + np.maximum(a, b)
    o = np.argsort(key, kind='stable'); ks = key[o]
    st = np.nonzero(np.r_[True, ks[1:] != ks[:-1]])[0]; cnt = np.diff(np.r_[st, len(ks)])
    twin = np.full(3 * nf, -1, np.int64)
    two = st[cnt == 2]
    twin[o[two]] = o[two + 1]; twin[o[two + 1]] = o[two]
    return twin, a, b, key

class RbSurf(object):
    """A surface a region lies on: kind 'plane' (n, o), 'cyl' (point c, unit axis a, r), or 'free'."""
    def __init__(self, kind, **kw):
        self.kind = kind; self.__dict__.update(kw)
    def proj(self, X):
        if self.kind == 'plane':
            return X - np.outer(X @ self.n - self.o, self.n)
        if self.kind == 'cyl':
            D = X - self.c; D = D - np.outer(D @ self.a, self.a)
            L = np.linalg.norm(D, axis=1)[:, None]
            return X + D * (self.r / np.maximum(L, 1e-9) - 1.0)
        return X
    def dist(self, X):
        if self.kind == 'plane':
            return X @ self.n - self.o
        if self.kind == 'cyl':
            D = X - self.c; D = D - np.outer(D @ self.a, self.a)
            return np.linalg.norm(D, axis=1) - self.r
        return np.zeros(len(X))
    def param(self, X):
        D = X - self.c
        return np.arctan2(D @ self.e2, D @ self.e1), X @ self.a
    def point(self, th, t):
        th = np.asarray(th, float)
        c0 = self.c - self.a * (self.c @ self.a)
        return c0 + self.r * (np.cos(th)[..., None] * self.e1 + np.sin(th)[..., None] * self.e2) + np.asarray(t, float)[..., None] * self.a
    def snap_angle(self, th):
        k = np.round((th - self.phase) / self.step)
        if self.arc is not None: k = np.clip(k, 0, self.arc)
        return self.phase + k * self.step, k
    def normal(self, X):
        if self.kind == 'plane':
            return np.tile(self.n, (len(X), 1))
        D = X - self.c; D = D - np.outer(D @ self.a, self.a)
        D = D / np.maximum(np.linalg.norm(D, axis=1), 1e-9)[:, None]
        return D * self.sign

def rb_surfaces(planes, walls, edges, segments=RB_SEGMENTS):
    """The surfaces read so far: the planes, the round walls, the form bevels' rounds."""
    S = []
    for p in planes:
        S.append(RbSurf('plane', n=np.asarray(p['n'], float), o=float(p['o']), tilted=bool(p.get('tilted')), src='plane'))
    for c in walls:
        a = _rb_wall_axis(c); u, v = _rb_basis(a)
        S.append(RbSurf('cyl', c=c['c'][0] * u + c['c'][1] * v, a=a, r=float(c['r']), sign=1.0 if c['boss'] else -1.0, lo=c['lo'], hi=c['hi'], src='wall',
                      e1=u, e2=v, step=2 * np.pi / c['of'], phase=float(c['a0']), arc=None, of=int(c['of'])))
    for e in edges:
        if e['kind'] != 'form': continue
        na, nb = planes[e['a']]['n'], planes[e['b']]['n']
        cab = float(na @ nb); sg = -1.0 if e['convex'] else 1.0
        th = float(np.arccos(np.clip(cab, -1, 1)))
        e2 = nb - cab * na; e2 = e2 / np.linalg.norm(e2)
        seg = int(segments)
        S.append(RbSurf('cyl', c=e['p'] + sg * e['r'] / (1.0 + cab) * (na + nb), a=np.asarray(e['d'], float), r=float(e['r']), sign=-sg, lo=e['lo'], hi=e['hi'], src='bevel', mid=(na + nb) / np.linalg.norm(na + nb), half=0.5 * th,
                      e1=-sg * np.asarray(na, float), e2=-sg * e2, step=th / seg, phase=0.0, arc=seg, of=0))
    return S

def rb_label(M, planes, outs, S, lab, cyl, grow_d=1.0, grow_cos=0.64, say=None):
    """Each face its surface (index in S) or -1: what the reading found, the bevels' rounds, then grown into the
    faces next to them that lie near the surface and face its way (a holding bevel's half)."""
    say = say or (lambda *_: None)
    P = len(planes)
    L = np.where(lab >= 0, lab, -1).astype(np.int64)
    L[(L < 0) & (cyl >= 0)] = P + cyl[(L < 0) & (cyl >= 0)]
    C, N = M.C, M.Ns
    for i, s in enumerate(S):
        if s.src != 'bevel': continue
        X = C - s.c; t = C @ s.a
        X = X - np.outer(X @ s.a, s.a); rad = np.linalg.norm(X, axis=1)
        m = (L < 0) & (np.abs(rad - s.r) < max(0.6, 0.08 * s.r)) & (t > s.lo) & (t < s.hi) & (s.sign * (X @ s.mid) >= rad * (np.cos(s.half) - 0.05))
        L[m] = i
    for k, (pl, loops) in enumerate(zip(planes, outs)):
        if not loops: continue
        near = np.nonzero((L < 0) & (np.abs(C @ pl['n'] - pl['o']) < 0.6) & (N @ pl['n'] > 0.7))[0]
        if len(near):
            u, v = _rb_basis(pl['n'])
            L[near[_rb_in_loops(np.stack([C[near] @ u, C[near] @ v], 1), loops)]] = k
    fa, fb = M.fa, M.fb
    kind = np.array([0 if s.kind == 'plane' else 1 for s in S])
    Pn = np.array([s.n if s.kind == 'plane' else [0, 0, 0] for s in S]); Po = np.array([s.o if s.kind == 'plane' else 0 for s in S])
    for it in range(60):
        got = 0
        for a, b in ((fa, fb), (fb, fa)):
            m = (L[a] >= 0) & (L[b] < 0)
            src, dst = L[a[m]], b[m]
            # planes: all at once
            pm = kind[src] == 0
            d = np.einsum('ij,ij->i', C[dst[pm]], Pn[src[pm]]) - Po[src[pm]]
            c = np.einsum('ij,ij->i', N[dst[pm]], Pn[src[pm]])
            okp = (np.abs(d) < grow_d) & (c > grow_cos)
            L[dst[pm][okp]] = src[pm][okp]; got += int(okp.sum())
            # the round ones: one by one (few faces each)
            for i in np.unique(src[~pm]):
                s = S[i]; q = dst[~pm][src[~pm] == i]
                q = q[L[q] < 0]
                if not len(q): continue
                ok = (np.abs(s.dist(C[q])) < max(0.6, 0.08 * s.r)) & (np.einsum('ij,ij->i', s.normal(C[q]), N[q]) > grow_cos)
                t = C[q] @ s.a
                ok &= (t > s.lo - 2.5) & (t < s.hi + 2.5)
                L[q[ok]] = i; got += int(ok.sum())
        if not got: break
    say('  grown in %d rounds; on a surface %.1f%% of the area' % (it + 1, 100 * M.A[L >= 0].sum() / M.A.sum()))
    return L

def rb_facets(M, L, S, min_area=4.0, tol=9.0, reach=0.5, on=0.3, rounds=6, say=None):
    """The small flat faces among what is on no surface: a chamfer, a facet,
    the end of a boss, too small or too tilted for the reading, each a plane
    of the closed object (the reading's own planes stay as they are: drawn,
    shown, mirrored). Read on normals smoothed over `reach` only, so that a
    facet a few mm wide keeps its own; the ways those faces look most are
    made nice (_rb_nice, or an existing plane's way when nearly it), their
    regions cut by depth, a region that bends left out. A patch at the depth
    of a plane there already joins it. Then each new plane is grown into
    the faces next to it that lie on it (a holding bevel's half). Returns
    the labels and the surfaces with the new planes at the end."""
    say = say or (lambda *_: None)
    L, S = L.copy(), list(S)
    base = len(S)
    passes = int(min(max((reach / max(float(np.mean(M.el)), 1e-6)) ** 2, 2), 80))
    Nl = M.N * M.A[:, None]
    for _ in range(passes):
        Nl = M.nb_sum(Nl)
        Nl /= np.linalg.norm(Nl, axis=1)[:, None] + 1e-15
    c3, ct = np.cos(np.radians(3.0)), np.cos(np.radians(tol))
    area = 0.0
    for rnd in range(rounds):
        fi = np.nonzero(L < 0)[0]
        if len(fi) < 10:
            break
        dirs = []
        for n in rb_dirs(Nl[fi], M.A[fi], tol, min_area, most=64):
            q = _rb_nice(n)
            near = [t.n for t in S if t.kind == 'plane' and float(t.n @ q) > c3]
            if near:
                q = max(near, key=lambda d: float(d @ q))
            if not any(float(q @ d) > 0.9999 for d in dirs):
                dirs.append(np.asarray(q, float))
        if not dirs:
            break
        D = np.array(dirs)
        best = np.zeros(len(fi), int)
        top = np.full(len(fi), -1.0)
        for k, d in enumerate(D):
            c = Nl[fi] @ d
            m = c > top
            best[m], top[m] = k, c[m]
        lab_d = np.full(M.nf, -1)
        lab_d[fi[top > ct]] = best[top > ct]
        comp = M.components((lab_d[M.fa] == lab_d[M.fb]) & (lab_d[M.fa] >= 0))
        comp[lab_d < 0] = -1
        ids, inv = np.unique(comp, return_inverse=True)
        ar = np.bincount(inv, M.A)
        got = 0
        for g in np.nonzero((ar >= min_area) & (ids >= 0))[0]:
            idx = np.nonzero(inv == g)[0]
            n = D[int(lab_d[idx[0]])]
            u, v = _rb_basis(n)
            d = M.C[idx] @ n
            for off in _rb_depths(d, M.A[idx]):
                j = idx[np.abs(d - off) < on]
                a = float(M.A[j].sum())
                if a < min_area:
                    continue
                q = j if len(j) <= 4000 else j[::len(j) // 4000]
                if _rb_bend(np.stack([M.C[q] @ u, M.C[q] @ v], 1), np.stack([Nl[q] @ u, Nl[q] @ v], 1),
                            M.A[q] / M.A[q].mean()) > RB_BEND:
                    continue
                off = float(np.average(M.C[j] @ n, weights=M.A[j]))
                home = None
                for i, t in enumerate(S):
                    if t.kind == 'plane' and float(t.n @ n) > 0.9999 and abs(t.o - off) < (RB_MERGE if i < base else on):
                        home = i
                if home is None:
                    home = len(S)
                    S.append(RbSurf('plane', n=n, o=off, tilted=float(np.abs(n).max()) < 0.9999, src='plane', facet=True))
                L[j] = home
                got += 1
                area += a
        if not got:
            break
    # grown into the faces that lie on them
    if len(S) > base:
        Pn = np.array([t.n if t.kind == 'plane' else [0.0, 0.0, 0.0] for t in S])
        Po = np.array([t.o if t.kind == 'plane' else 0.0 for t in S])
        for it in range(40):
            got = 0
            for a, b in ((M.fa, M.fb), (M.fb, M.fa)):
                m = (L[a] >= base) & (L[b] < 0)
                src, dst = L[a[m]], b[m]
                ok = ((np.abs(np.einsum('ij,ij->i', M.C[dst], Pn[src]) - Po[src]) < on)
                      & (np.einsum('ij,ij->i', M.Ns[dst], Pn[src]) > 0.64))
                L[dst[ok]] = src[ok]
                got += int(ok.sum())
            if not got:
                break
    say('  %d small planes more (%.0f mm2 of flat faces that were on no surface)' % (len(S) - base, area))
    return L, S

def _rb_comp(n, a, b):
    """The connected parts of a small graph: a label per node (its part's lowest node)."""
    L = np.arange(n)
    while True:
        la, lb = L[a], L[b]
        ch = la != lb
        if not ch.any():
            return L
        m = np.minimum(la[ch], lb[ch])
        np.minimum.at(L, la[ch], m)
        np.minimum.at(L, lb[ch], m)
        while True:
            L2 = L[L]
            if (L2 == L).all():
                break
            L = L2


def _rb_round_fit(C, N, w, ax=None):
    """The round some faces lie on: its axis the way their normals look
    least (they turn about it), its circle the one through them across the
    axis. Returns the axis, a point of it, the radius and how the normals
    spread (least first: 0 when they all lie across the axis)."""
    ev = np.zeros(3)
    if ax is None:
        ev, evec = np.linalg.eigh((N * w[:, None]).T @ N / w.sum())
        ax = evec[:, 0]
    u, v = _rb_basis(ax)
    P2 = np.stack([C @ u, C @ v], 1)
    sol = np.linalg.lstsq(np.c_[2 * P2, np.ones(len(P2))] * w[:, None], (P2 ** 2).sum(1) * w, rcond=None)[0]
    return ax, sol[0] * u + sol[1] * v, float(np.sqrt(max(sol[2] + sol[:2] @ sol[:2], 0.0))), ev


def rb_rounds(M, L, S, min_area=8.0, tol=0.25, reach=0.5, cell=2.5, hold_r=RB_HOLD_R, rmax=RB_CYL_MAX,
              sides=4 * RB_SEGMENTS, fit=0.15, say=None):
    """The round faces among what is on no surface, whatever their axis: a
    fillet that runs across, a boss or a hole that leans, a tube. The
    reading looks for rounds along the world axes and the grip's ways only;
    here each place of the free faces is asked in turn (the fullest cells of
    a grid first, so the same scan gives the same rounds): the faces round
    it tell an axis (the way their normals look least) and a circle, the
    free faces connected to it that lie on that round join, and the round
    is read again from them until it holds. Kept when it fits (`fit` mm),
    turns enough to be a round and is no holding bevel (a small radius that
    turns less than half a turn: those stay edges). An axis nearly a world
    axis, a plane's normal or another round's axis is that one. A round
    there already (same axis, centre and radius) takes the faces. Returns
    the labels and the surfaces with the new rounds at the end."""
    say = say or (lambda *_: None)
    L, S = L.copy(), list(S)
    base = len(S)
    fi = np.nonzero(L < 0)[0]
    if len(fi) < 50:
        return L, S
    passes = int(min(max((reach / max(float(np.mean(M.el)), 1e-6)) ** 2, 2), 80))
    Nl = M.N * M.A[:, None]
    for _ in range(passes):
        Nl = M.nb_sum(Nl)
        Nl /= np.linalg.norm(Nl, axis=1)[:, None] + 1e-15
    C, N, A = M.C[fi], Nl[fi], M.A[fi]
    nfree = len(fi)
    idx = np.full(M.nf, -1)
    idx[fi] = np.arange(nfree)
    # each free face's free neighbours (nfree: none)
    em = (idx[M.fa] >= 0) & (idx[M.fb] >= 0)
    src, dst = np.r_[idx[M.fa[em]], idx[M.fb[em]]], np.r_[idx[M.fb[em]], idx[M.fa[em]]]
    o = np.argsort(src, kind='stable')
    src, dst = src[o], dst[o]
    slot = np.arange(len(src)) - np.searchsorted(src, src)
    nb = np.full((nfree, 3), nfree)
    nb[src[slot < 3], slot[slot < 3]] = dst[slot < 3]
    left = np.ones(nfree, bool)
    loc = np.full(nfree + 1, -1)
    # a grid over the free faces: who is near, fast; and the seeds, in each cell the face nearest the middle of its faces
    g0 = np.floor(C.min(0) / cell).astype(np.int64)
    g = np.floor(C / cell).astype(np.int64) - g0
    dims = g.max(0) + 1
    ids, inv = np.unique((g[:, 0] * dims[1] + g[:, 1]) * dims[2] + g[:, 2], return_inverse=True)
    grid = np.full(int(dims.prod()), -1)
    grid[ids] = np.arange(len(ids))
    by_cell = np.argsort(inv, kind='stable')
    start = np.searchsorted(inv[by_cell], np.arange(len(ids) + 1))
    ar = np.bincount(inv, A)
    mid = np.stack([np.bincount(inv, A * C[:, d]) for d in range(3)], 1) / ar[:, None]
    o = np.lexsort((((C - mid[inv]) ** 2).sum(1), inv))
    seed = o[np.r_[True, inv[o][1:] != inv[o][:-1]]]
    seed = seed[np.argsort(-ar, kind='stable')]
    seed = seed[np.sort(ar)[::-1] >= 0.25 * min_area]
    ways = [np.eye(3)[k] for k in range(3)] + [t.n if t.kind == 'plane' else t.a for t in S if t.kind in ('plane', 'cyl')]
    c4 = np.cos(np.radians(4.0))

    def box(lo, hi):
        """The free faces not taken yet in the cells a box touches."""
        a = np.maximum(np.floor(lo / cell).astype(np.int64) - g0, 0)
        b = np.minimum(np.floor(hi / cell).astype(np.int64) - g0, dims - 1)
        if (b < a).any():
            return np.zeros(0, np.int64)
        ii = np.mgrid[a[0]:b[0] + 1, a[1]:b[1] + 1, a[2]:b[2] + 1].reshape(3, -1)
        k = grid[(ii[0] * dims[1] + ii[1]) * dims[2] + ii[2]]
        k = k[k >= 0]
        if not len(k):
            return np.zeros(0, np.int64)
        f = np.concatenate([by_cell[start[c]:start[c + 1]] for c in k])
        return f[left[f]]

    def on(f, ax, c, r, sg=0.0):
        D = C[f] - c
        D = D - np.outer(D @ ax, ax)
        rad = np.linalg.norm(D, axis=1)
        cs = np.einsum('ij,ij->i', D / np.maximum(rad, 1e-9)[:, None], N[f])
        if not sg:
            sg = 1.0 if float(np.average(cs, weights=A[f])) > 0 else -1.0
        return (np.abs(rad - r) < tol) & (cs * sg > 0.9), sg, rad

    def part(f, s):
        """Of the faces f, those connected to s (None when s is not one of them)."""
        loc[f] = np.arange(len(f))
        out = None
        if loc[s] >= 0:
            nl = loc[nb[f]]
            i, j = np.nonzero(nl >= 0)
            lab = _rb_comp(len(f), i, nl[i, j])
            out = f[lab == lab[loc[s]]]
        loc[f] = -1
        return out

    got, area, joined = 0, 0.0, 0
    for s in seed:
        if not left[s]:
            continue
        near = box(C[s] - cell, C[s] + cell)
        near = near[np.linalg.norm(C[near] - C[s], axis=1) < cell]
        if A[near].sum() < 0.5 * min_area:
            continue
        ax, c, r, ev = _rb_round_fit(C[near], N[near], A[near])
        if ev[0] > 0.02 or ev[1] < 0.01 or not 0.6 <= r <= rmax:
            continue
        f, n_was, sg = near, -1, 0.0
        for it in range(16):
            ext = max(3.0, 0.5 * float(np.ptp(C[f], axis=0).max()))
            cand = box(C[f].min(0) - ext, C[f].max(0) + ext)
            m, sg, _ = on(cand, ax, c, r)
            f = part(cand[m], s)
            if f is None or A[f].sum() < 0.75 * min_area:
                f = None
                break
            ax, c, r, ev = _rb_round_fit(C[f], N[f], A[f])
            if ev[0] > 0.02 or not 0.6 <= r <= rmax:
                f = None
                break
            if len(f) == n_was:
                break
            n_was = len(f)
        if f is None:
            continue
        # an axis nearly one known is that one, when the faces still fit it
        for q in ways:
            if c4 < abs(float(q @ ax)) < 1.0 - 1e-9:
                q = q * np.sign(float(q @ ax))
                _, c2, r2, _ = _rb_round_fit(C[f], N[f], A[f], ax=q)
                m2, _, rad2 = on(f, q, c2, r2, sg)
                f2 = part(f[m2], s)
                if (f2 is not None and A[f2].sum() > 0.9 * A[f].sum()
                        and float(np.sqrt(np.average((rad2 - r2) ** 2, weights=A[f]))) < fit):
                    ax, c, r, f = q, c2, r2, f2
                break
        m, sg, rad = on(f, ax, c, r, sg)
        rms = float(np.sqrt(np.average((rad - r) ** 2, weights=A[f])))
        a = float(A[f].sum())
        u, v = _rb_basis(ax)
        D = C[f] - c
        th = np.sort(np.arctan2(D @ v, D @ u))
        gaps = np.diff(np.r_[th, th[0] + 2 * np.pi])
        k = int(np.argmax(gaps))
        turn = 2 * np.pi - float(gaps[k])
        if rms > fit or a < min_area or turn < np.radians(12.0):
            continue
        if r < hold_r and turn < np.radians(150.0):
            left[f] = False                              # a holding bevel: an edge, not a surface
            continue
        t = C[f] @ ax
        lo, hi = float(t.min()), float(t.max())
        c = c - ax * float(c @ ax)
        home = None
        for i, q in enumerate(S):
            if (q.kind == 'cyl' and q.src == 'wall' and abs(float(q.a @ ax)) > 0.9995 and abs(q.r - r) < 0.3
                    and np.linalg.norm((q.c - c) - ax * float((q.c - c) @ ax)) < 0.3 and q.sign == sg):
                home = i
        if home is not None:
            q = S[home]
            lo, hi = (lo, hi) if float(q.a @ ax) > 0 else (-hi, -lo)
            q.lo, q.hi = min(q.lo, lo), max(q.hi, hi)
            joined += 1
        else:
            of = sides if r >= RB_FINE_R else max(sides // 2 if r >= 0.5 * RB_FINE_R else sides // 4, 4)
            if turn >= np.radians(300.0):
                e1, e2, step, phase, arc = u, v, 2 * np.pi / of, 0.0, None
            else:
                # an arc: its steps from its one end to the other, its middle at angle 0
                n = int(max(np.round(turn / (2 * np.pi / of)), 2))
                am = float(th[(k + 1) % len(th)]) + 0.5 * turn
                e1, e2 = np.cos(am) * u + np.sin(am) * v, -np.sin(am) * u + np.cos(am) * v
                step, phase, arc = turn / n, -0.5 * turn, n
            home = len(S)
            S.append(RbSurf('cyl', c=c, a=ax, r=r, sign=sg, lo=lo, hi=hi, src='wall', e1=e1, e2=e2, step=step, phase=phase, arc=arc,
                          of=of if arc is None else 0, found=True))
            ways.append(ax)
            got += 1
        L[fi[f]] = home
        left[f] = False
        area += a
    say('  %d rounds more of any axis, %d joined to a wall (%.0f mm2 of round faces that were on no surface)' % (got, joined, area))
    return L, S

def rb_settle(M, L, S, grow_d=1.0, rounds=40, margin=1.2, steps=False, say=None):
    """The border between two surfaces put where the faces turn from the one
    to the other: a face on that border goes to the neighbour's surface when
    it lies on it and fits it clearly better (how far it stands off, which
    way it faces). The growing takes the faces first come, first served:
    a low rib's back went to the plane it stands on. Planes and round
    walls only (a bevel's round keeps what its two planes give it)."""
    say = say or (lambda *_: None)
    L = L.copy()
    C, N = M.C, M.Ns
    fa, fb = M.fa, M.fb
    free = np.array([s.src == 'bevel' for s in S] + [True])
    # (two planes that face the same way, a step apart: the outlines read for them said which is where)
    Pn = np.array([s.n if s.kind == 'plane' else [0.0, 0.0, 0.0] for s in S] + [[0.0, 0.0, 0.0]])
    alike = (Pn @ Pn.T > 0.95) & (not steps)

    def score(q, si):
        # how badly each face q fits its surface si (0: on it and facing its way), inf where it is not on it
        out = np.full(len(q), np.inf)
        for i in np.unique(si).tolist():
            m = si == i
            s = S[i]; f = q[m]
            d = np.abs(s.dist(C[f])); c = np.einsum('ij,ij->i', s.normal(C[f]), N[f])
            ok = d < (grow_d if s.kind == 'plane' else max(0.6, 0.08 * s.r))
            if s.kind == 'cyl':
                t = C[f] @ s.a
                ok &= (t > s.lo - 0.5) & (t < s.hi + 0.5)
            out[m] = np.where(ok, d / 0.5 + (1.0 - c) / 0.15, np.inf)
        return out
    total = 0
    for it in range(rounds):
        got = 0
        for a, b in ((fa, fb), (fb, fa)):
            m = (L[a] != L[b]) & ~free[L[a]] & ~free[L[b]] & ~alike[L[a], L[b]]
            src, dst = L[a[m]], b[m]
            # (a face with several neighbours across the border: the first one's surface)
            dst, k = np.unique(dst, return_index=True); src = src[k]
            new, old = score(dst, src), score(dst, L[dst])
            go = new < old - margin
            L[dst[go]] = src[go]; got += int(go.sum())
        total += got
        if not got: break
    say('  borders settled in %d rounds: %d faces to the surface they fit better' % (it + 1, total))
    return L

def rb_thin(M, L, S, width=RB_THIN, least=1.0, say=None):
    """The regions without their thin tongues: what of a plane's faces (or
    of a round part that is wider elsewhere) is narrower than `width` (mm,
    measured over the mesh) and more than a corner's tip (`least`, mm2)
    goes back to no surface. A strip of a plane grown along another's edge
    is no part of a hand-made plane; its border would be two lines side by
    side. Returns the labels."""
    say = say or (lambda *_: None)
    nf = len(M.F)
    twin = _rb_half_edges(M.F, len(M.V))[0]
    nb = np.where(twin >= 0, twin // 3, np.repeat(np.arange(nf), 3)).reshape(nf, 3)
    w = np.linalg.norm(M.C[nb] - M.C[:, None, :], axis=2)
    isp = np.zeros(nf, bool)
    kp = np.array([s.kind == 'plane' for s in S])
    isp[L >= 0] = kp[L[L >= 0]]
    same = L[nb] == L[:, None]
    w = np.where(same, w, np.inf)
    r = 0.5 * width

    def spread(d, reach):
        # (how far over the mesh, through faces of one label, from where d is 0)
        for _ in range(400):
            new = np.minimum(d, (d[nb] + w).min(1))
            new[new > reach] = np.inf
            if not (new < d).any():
                break
            d = new
        return d
    # how deep each face lies in its region: from the faces at the region's border
    edge = ~same.all(1)
    on = L >= 0
    depth = spread(np.where(on & edge, 0.0, np.inf), 2.0 * r)
    core = on & ~np.isfinite(depth) & ~edge | (on & (depth >= r))
    back = spread(np.where(core, 0.0, np.inf), r + 0.25)
    thin = on & ~np.isfinite(back)
    # (a round part that is thin all over, a ring, a small boss, is what it is: only the tongues of a wider one go)
    whole = M.components(L[M.fa] == L[M.fb])
    wide = np.zeros(int(whole.max()) + 1, bool)
    wide[whole[core]] = True
    thin &= isp | wide[whole]
    if not thin.any():
        return L
    # by pieces: a corner's tip is left
    comp = M.components(thin[M.fa] & thin[M.fb] & (L[M.fa] == L[M.fb]))
    ids, inv = np.unique(comp[thin], return_inverse=True)
    area = np.bincount(inv, M.A[thin])
    go = np.zeros(nf, bool)
    go[np.nonzero(thin)[0]] = area[inv] >= least
    say('  %d thin tongues of surfaces (%.0f mm2) back to no surface' % (int((area >= least).sum()), float(M.A[go].sum())))
    L = L.copy()
    L[go] = -1
    return L

def rb_regions(M, L, min_area=3.0, say=None):
    """Connected regions of one surface (or of none). The small ones go to the neighbour they touch the most."""
    say = say or (lambda *_: None)
    fa, fb = M.fa, M.fb
    for it in range(6):
        comp = M.components(L[fa] == L[fb])
        ids, inv = np.unique(comp, return_inverse=True)
        area = np.bincount(inv, M.A)
        small = area < min_area
        if not small.any(): break
        ca, cb = inv[fa], inv[fb]
        m = ca != cb
        if not m.any(): break
        # per small region, the neighbour with the longest shared border
        ea = np.r_[ca[m], cb[m]]; eb = np.r_[cb[m], ca[m]]
        w = np.r_[M.el[m], M.el[m]]
        sel = small[ea]
        key = ea[sel] * len(ids) + eb[sel]
        uk, ui = np.unique(key, return_inverse=True)
        tot = np.bincount(ui, w[sel])
        ka, kb = uk // len(ids), uk % len(ids)
        o = np.lexsort((tot, ka))
        last = np.r_[ka[o][1:] != ka[o][:-1], True]
        tgt = np.full(len(ids), -1); tgt[ka[o][last]] = kb[o][last]
        # a small one goes to a bigger one (or to a small one with a lower index, to end somewhere)
        go = small & (tgt >= 0) & (~small[np.maximum(tgt, 0)] | (tgt < np.arange(len(ids))))
        if not go.any(): break
        first = np.zeros(len(ids), np.int64); first[inv] = np.arange(len(inv))   # one face of each region
        newL = L.copy()
        f = np.nonzero(go[inv])[0]
        newL[f] = L[first[tgt[inv[f]]]]
        L = newL
    comp = M.components(L[fa] == L[fb])
    ids, reg = np.unique(comp, return_inverse=True)
    say('  %d regions (%d on a surface, %d free)' % (len(ids), len(np.unique(reg[L >= 0])), len(np.unique(reg[L < 0]))))
    return L, reg

def _rb_dp3(P, tol, closed=False):
    """Douglas-Peucker on a 3D polyline: the indices kept."""
    n = len(P)
    if n <= 2: return list(range(n))
    keep = np.zeros(n, bool); keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    if closed:
        j = int(np.argmax(np.linalg.norm(P - P[0], axis=1))); keep[j] = True
        stack = [(0, j), (j, n - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2: continue
        d = P[b] - P[a]; L = np.linalg.norm(d)
        X = P[a + 1:b] - P[a]
        if L < 1e-9: dist = np.linalg.norm(X, axis=1)
        else:
            d = d / L; dist = np.linalg.norm(X - np.outer(X @ d, d), axis=1)
        i = int(np.argmax(dist))
        if dist[i] > tol:
            keep[a + 1 + i] = True; stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return list(np.nonzero(keep)[0])

def _rb_cross_pairs(Q):
    """The pairs of sides of a 2D polygon that cross."""
    n = len(Q); out = []
    A, B = Q, np.roll(Q, -1, axis=0)
    for i in range(n):
        j = np.arange(i + 2, n if i > 0 else n - 1)
        if not len(j): continue
        ab = B[i] - A[i]
        s1 = np.sign(ab[0] * (A[j, 1] - A[i, 1]) - ab[1] * (A[j, 0] - A[i, 0]))
        s2 = np.sign(ab[0] * (B[j, 1] - A[i, 1]) - ab[1] * (B[j, 0] - A[i, 0]))
        d = B[j] - A[j]
        s3 = np.sign(d[:, 0] * (A[i, 1] - A[j, 1]) - d[:, 1] * (A[i, 0] - A[j, 0]))
        s4 = np.sign(d[:, 0] * (B[i, 1] - A[j, 1]) - d[:, 1] * (B[i, 0] - A[j, 0]))
        out += [(i, int(x)) for x in j[(s1 * s2 < 0) & (s3 * s4 < 0)]]
    return out

def _rb_tidy(P, T, ref=None, rounds=8, gap=0.1):
    """A light mesh's triangles put right by turning edges. An inner edge
    between two triangles is turned to the other diagonal of their quad
    when that undoes a fold (a triangle that looks away from ref, or the
    two folded back on each other) without making one; or, where the four
    points are nearly in one plane (within gap, mm), when that undoes a
    sliver. The border's edges stay. Returns the triangles."""
    T = np.array(T, np.int64).reshape(-1, 3)
    if len(T) < 2:
        return T

    def look(q):
        n = np.cross(P[q[1]] - P[q[0]], P[q[2]] - P[q[0]])
        l = float(np.linalg.norm(n))
        e = [float(np.linalg.norm(P[q[(k + 1) % 3]] - P[q[k]])) for k in range(3)]
        e.sort()
        # (the smallest angle faces the shortest side)
        return n / max(l, 1e-15), np.degrees(np.arcsin(min(l / max(e[1] * e[2], 1e-15), 1.0)))

    for _ in range(rounds):
        at = {}
        for n, (a, b, c) in enumerate(T.tolist()):
            at[(a, b)] = (n, c)
            at[(b, c)] = (n, a)
            at[(c, a)] = (n, b)
        done = set()
        turned = 0
        for (a, b), (n, c) in list(at.items()):
            if a > b or n in done or (b, a) not in at:
                continue
            m, d = at[(b, a)]
            if m in done or m == n or c == d or (c, d) in at or (d, c) in at:
                continue
            n1, s1 = look((a, b, c))
            n2, s2 = look((b, a, d))
            m1, t1 = look((a, d, c))
            m2, t2 = look((d, b, c))
            r = None
            if ref is not None:
                r = ref[[a, b, c, d]].sum(0)
                r = r / np.linalg.norm(r) if np.linalg.norm(r) > 1e-9 else None
            if r is None:
                r = n1 + n2
                if np.linalg.norm(r) < 0.5:
                    continue                # (folded flat with nothing to say which way is out)
                r = r / np.linalg.norm(r)
            was = min(float(n1 @ r), float(n2 @ r))
            now = min(float(m1 @ r), float(m2 @ r))
            go = False
            if (was < 0.2 or float(n1 @ n2) < -0.5) and now > 0.3 and float(m1 @ m2) > 0.0 and min(t1, t2) > 2.0:
                go = True
            elif was > 0.5 and now > 0.5 and float(m1 @ m2) > 0.9 and min(s1, s2) < 20.0 and min(t1, t2) > min(s1, s2) + 5.0:
                # the gap between the two diagonals: how far the four points are from one plane
                x = np.cross(P[b] - P[a], P[d] - P[c])
                lx = float(np.linalg.norm(x))
                go = lx > 1e-12 and abs(float((P[c] - P[a]) @ x)) / lx < gap
            if go:
                T[n] = (a, d, c)
                T[m] = (d, b, c)
                done.update((n, m))
                turned += 1
        if not turned:
            break
    return T


def _rb_decimate(P, T, pinned, err=0.12, rounds=80, ref=None):
    """A triangle mesh made light: edges collapsed, one end onto the other,
    while the surface stays within err (mm, on average) of the planes of the
    triangles it stands for (quadrics). Many edges a round, none touching
    another; a collapse that would turn a triangle over is left. With `ref`
    (per point, where the surface should look), a triangle that looks the
    other way is a fold: no collapse may make one, nor leave as many as it
    found. The pinned points (the borders) never move nor go. Returns the
    triangles left (indices in P)."""
    n = len(P)
    a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    nn = np.cross(b - a, c - a)
    ar = np.linalg.norm(nn, axis=1) * 0.5
    nn = nn / (2.0 * ar + 1e-15)[:, None]
    pl = np.concatenate([nn, -np.einsum("ij,ij->i", nn, a)[:, None]], 1)
    K = (pl[:, :, None] * pl[:, None, :] * ar[:, None, None]).reshape(-1, 16)
    Q = np.zeros((n, 16))
    W = np.zeros(n)
    for k in range(3):
        for d in range(16):
            Q[:, d] += np.bincount(T[:, k], K[:, d], n)
        W += np.bincount(T[:, k], ar, n)
    Q = Q.reshape(n, 4, 4)
    H = np.concatenate([P, np.ones((n, 1))], 1)
    lim = err * err
    rnd = np.random.RandomState(7)
    blocked = np.zeros(0, np.int64)       # the collapses (gone * n + stay) that would turn a triangle over
    for _ in range(rounds):
        E = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1)
        E = np.unique(E[:, 0] * n + E[:, 1])
        i, j = E // n, E % n
        Qs = Q[i] + Q[j]
        Ws = W[i] + W[j] + 1e-15
        ci = np.einsum("ek,ekl,el->e", H[i], Qs, H[i]) / Ws        # j onto i
        cj = np.einsum("ek,ekl,el->e", H[j], Qs, H[j]) / Ws        # i onto j
        ci[pinned[j]] = np.inf
        cj[pinned[i]] = np.inf
        if len(blocked):
            ci[np.isin(j * n + i, blocked)] = np.inf
            cj[np.isin(i * n + j, blocked)] = np.inf
        # where all is flat the costs are all nothing: the short edges first, then by lot
        cost = np.minimum(ci, cj) + 1e-9 * np.einsum("ij,ij->i", P[i] - P[j], P[i] - P[j]) + 1e-12 * rnd.rand(len(E))
        n0 = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        bad0 = np.zeros(len(T), bool)
        if ref is not None:
            bad0 = np.einsum("ij,ij->i", n0, ref[T[:, 0]] + ref[T[:, 1]] + ref[T[:, 2]]) < 0
        ok = cost < lim
        if not ok.any():
            break
        vmin = np.full(n, np.inf)
        np.minimum.at(vmin, i[ok], cost[ok])
        np.minimum.at(vmin, j[ok], cost[ok])
        sel = ok & (cost <= vmin[i]) & (cost <= vmin[j])
        stay = np.where(ci <= cj, i, j)[sel]
        gone = np.where(ci <= cj, j, i)[sel]
        if len(gone):
            # the sheet stays a sheet: the two ends must share two neighbours, no more
            AK = np.sort(np.concatenate([i * n + j, j * n + i]))
            a0, a1 = np.searchsorted(AK, gone * n), np.searchsorted(AK, (gone + 1) * n)
            ln = a1 - a0
            own = np.repeat(np.arange(len(gone)), ln)
            nb = AK[np.repeat(a0, ln) + np.arange(int(ln.sum())) - np.repeat(np.cumsum(ln) - ln, ln)] % n
            both = np.isin(stay[own] * n + nb, AK)
            fine = np.bincount(own[both], minlength=len(gone)) == 2
            blocked = np.concatenate([blocked, gone[~fine] * n + stay[~fine]])
            stay, gone = stay[fine], gone[fine]
        m = np.arange(n)
        m[gone] = stay
        T2 = m[T]
        live = (T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0])
        n1 = np.cross(P[T2[:, 1]] - P[T2[:, 0]], P[T2[:, 2]] - P[T2[:, 0]])
        flip = live & ~bad0 & (np.einsum("ij,ij->i", n0, n1) < 0.2 * np.linalg.norm(n0, axis=1) * np.linalg.norm(n1, axis=1))
        badv = np.zeros(n, bool)
        badv[T[flip].ravel()] = True
        if ref is not None:
            # around a point that goes: no fold made, and where there were some, fewer
            bad1 = live & (np.einsum("ij,ij->i", n1, ref[T2[:, 0]] + ref[T2[:, 1]] + ref[T2[:, 2]]) < 0)
            was = np.bincount(T[bad0].ravel(), minlength=n)
            now = np.bincount(T[bad1].ravel(), minlength=n)
            badv |= (now > 0) & (now >= was)
        if badv[gone].any():
            keep = ~badv[gone]
            blocked = np.concatenate([blocked, gone[~keep] * n + stay[~keep]])
            stay, gone = stay[keep], gone[keep]
            m = np.arange(n)
            m[gone] = stay
            T2 = m[T]
            live = (T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0])
        if not len(gone):
            continue
        Q[stay] += Q[gone]
        W[stay] += W[gone]
        T = T2[live]
        srt = np.sort(T, 1)
        _, first, cnt = np.unique(srt, axis=0, return_index=True, return_counts=True)
        T = T[first[cnt % 2 == 1]]
        if not len(T):
            break
    return T


def _rb_sheet_bad(quads, T, loops):
    """The vertices at the edges that keep these faces from being one clean
    sheet hung on the loops: an edge must be between two faces that run
    opposite ways along it, or on a loop (once, the loop's way). None: the
    sheet is clean."""
    A = [np.asarray(T[:, k], np.int64) for k in range(3)] if len(T) else []
    B = [np.asarray(T[:, (k + 1) % 3], np.int64) for k in range(3)] if len(T) else []
    for q in quads:
        q = np.asarray(q, np.int64)
        A.append(q)
        B.append(np.roll(q, -1))
    la = [np.asarray(q, np.int64) for q in loops]
    sh = np.int64(31)
    if la:
        LA = np.concatenate(la)
        LB = np.concatenate([np.roll(q, -1) for q in la])
        lk = (LA << sh) + LB
        # a loop's side used twice by the loop itself (out and back) is no border
        lk = np.unique(lk[~np.isin(lk, (LB << sh) + LA)])
    else:
        lk = np.zeros(0, np.int64)
    if A:
        A, B = np.concatenate(A), np.concatenate(B)
        key = (A << sh) + B
        uk, cnt = np.unique(key, return_counts=True)
        lone = uk[~np.isin(uk, (B << sh) + A)]             # the edges with no face across
        bad = np.concatenate([uk[cnt > 1], lone[~np.isin(lone, lk)], lk[~np.isin(lk, lone)]])
    else:
        bad = lk
    if not len(bad):
        return bad
    return np.unique(np.concatenate([bad >> sh, bad & ((np.int64(1) << sh) - 1)]))


def _rb_sheet(quads, T, loops):
    """Whether these faces are one clean sheet hung on the loops."""
    return not len(_rb_sheet_bad(quads, T, loops))


def _rb_split_chords(V, T, deg, base):
    """The inner edges of a region that join two of its border vertices
    (chords), each cut in two by a new point at its middle (numbered from
    `base`). Bringing the border's vertices together along the border then
    cannot fold a pocket of the region onto one edge. Returns the triangles
    and the new points."""
    nv = len(V)
    T = np.asarray(T, np.int64).copy()
    P = []
    npts = 0
    N = np.int64(nv + base + 4 * len(T) + 8)
    for _ in range(60):
        A = T.reshape(-1)
        Bv = T[:, [1, 2, 0]].reshape(-1)
        on = (A < nv) & (Bv < nv)
        on[on] = (deg[A[on]] > 0) & (deg[Bv[on]] > 0)
        if not on.any():
            break
        key = np.minimum(A, Bv) * N + np.maximum(A, Bv)
        uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
        ch = on & (cnt[inv] == 2)
        if not ch.any():
            break
        # one chord per triangle at most: a chord goes when both its triangles have none lower
        big = np.iinfo(np.int64).max
        low = np.where(ch, key, big).reshape(-1, 3).min(1)
        pick = ch & (key == np.repeat(low, 3))
        h = np.nonzero(pick)[0]
        o = np.argsort(key[h], kind="stable")
        h = h[o]
        kk = key[h]
        pair = np.nonzero(kk[1:] == kk[:-1])[0]
        if not len(pair):
            break
        h1, h2 = h[pair], h[pair + 1]
        a, b = A[h1], Bv[h1]
        x, y = T[h1 // 3, (h1 % 3 + 2) % 3], T[h2 // 3, (h2 % 3 + 2) % 3]
        m = base + npts + np.arange(len(pair), dtype=np.int64)
        P.append(0.5 * (V[a] + V[b]))
        npts += len(pair)
        T[h1 // 3] = np.stack([a, m, x], 1)
        T[h2 // 3] = np.stack([b, m, y], 1)
        T = np.vstack([T, np.stack([m, b, x], 1), np.stack([m, a, y], 1)])
    return T, (np.vstack(P) if P else np.zeros((0, 3)))


def _rb_light(V, T, pos, rep, deg, surf, way, size, err, base, levels, loops):
    """A region's light mesh from its own triangles T (see rb_close). The
    border vertices go to the kept ones (rep). The inner ones are gathered,
    by `way`: "grid": on a round surface, at the nodes of its grid (its
    steps around, the levels of its rings along), and two triangles that
    fill a cell make a quad; "cells": by cells of `size`. Where gathering
    breaks the sheet (two sides of a thin part brought together, an edge
    with three faces), the vertices there are left as the scan has them and
    it is done again. What is left of triangles is then made light. Returns
    the quads, the triangles, the points made (numbered from `base`) and the
    share of the region left folded (triangles that look away from the
    surface)."""
    nv = len(V)
    T, mids = _rb_split_chords(V, T, deg, base)
    nmid = len(mids)
    vid = np.unique(T)
    li = np.searchsorted(vid, T)
    old = vid < nv
    vo = np.minimum(vid, nv - 1)
    inn = ~old | (deg[vo] == 0)
    Pin = np.where(old[inn][:, None], V[vo[inn]], mids[np.clip(vid[inn] - base, 0, max(nmid - 1, 0))]
                   if nmid else V[vo[inn]])
    mloc = np.where(old, rep[vo], vid)
    loose = np.zeros(int(inn.sum()), bool)
    # where each of the scan's triangles looks
    Pv = np.where(old[:, None], V[vo], mids[np.clip(vid - base, 0, max(nmid - 1, 0))] if nmid else V[vo])
    N0 = np.cross(Pv[li[:, 1]] - Pv[li[:, 0]], Pv[li[:, 2]] - Pv[li[:, 0]])
    bv = np.unique(rep[vo[old & ~inn]])
    lv = None
    if way == "grid" and len(Pin):
        th, t = surf.param(Pin)
        tk, kk = surf.snap_angle(th)
        if surf.arc is None:
            kk = np.mod(kk, surf.of)
        lv = np.array(sorted(levels))
        if len(lv):
            lv = lv[np.r_[True, np.diff(lv) > 0.5]]
        if len(lv) < 2:
            lv = np.array([t.min(), t.max()]) if not len(lv) else \
                np.unique(np.r_[lv, [t.min(), t.max()][int(abs(t.min() - lv[0]) < abs(t.max() - lv[0]))]])
        code = kk.astype(np.int64) * len(lv) + np.argmin(np.abs(t[:, None] - lv[None]), axis=1)
    elif len(Pin):
        # (by cell and by the way the scan looks there: the two sides of a thin part are never gathered together)
        Nw = np.stack([np.bincount(li.ravel(), np.repeat(N0[:, d], 3), len(vid)) for d in range(3)], 1)[inn]
        code = np.concatenate([np.floor(Pin / size).astype(np.int64),
                               (2 * np.argmax(np.abs(Nw), axis=1) + (Nw[np.arange(len(Nw)), np.argmax(np.abs(Nw), axis=1)] > 0))[:, None]], 1)
    grid = None
    cpts = np.zeros((0, 3))
    T2 = np.zeros((0, 3), np.int64)
    for turn in range(7):
        tight = ~loose
        target = vid[inn].copy()
        cpts = np.zeros((0, 3))
        grid = None
        if tight.any() and way == "grid":
            uq, inv = np.unique(code[tight], return_inverse=True)
            cen = surf.point(surf.phase + (uq // len(lv)) * surf.step, lv[uq % len(lv)])
            # a node where a kept border vertex already stands is that vertex
            node = np.full(len(uq), -1, np.int64)
            if len(bv):
                dd = np.linalg.norm(cen[:, None, :] - pos[bv][None], axis=2)
                jn = np.argmin(dd, axis=1)
                hit = dd[np.arange(len(uq)), jn] < 0.08
                node[hit] = bv[jn[hit]]
            made = node < 0
            node[made] = base + nmid + np.arange(int(made.sum()))
            cpts = cen[made]
            target[tight] = node[inv]
            grid = (uq, node, len(lv))
        elif tight.any():
            uq, inv = np.unique(code[tight], axis=0, return_inverse=True)
            inv = inv.reshape(-1)
            cnt = np.bincount(inv).astype(float)
            cpts = np.stack([np.bincount(inv, Pin[tight, d]) / cnt for d in range(3)], 1)
            if surf is not None:
                cpts = surf.proj(cpts)
            target[tight] = base + nmid + inv
        mloc[inn] = target
        T2 = mloc[li]
        rows = np.nonzero((T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0]))[0]
        T2 = T2[rows]
        if len(T2):
            srt = np.sort(T2, 1)
            _, first, cnt = np.unique(srt, axis=0, return_index=True, return_counts=True)
            first = first[cnt % 2 == 1]
            T2, rows = T2[first], rows[first]
        bad = _rb_sheet_bad((), T2, loops)
        if not len(bad) or not tight.any():
            break
        # the gathered vertices at the bad places and next to them: left as they are
        if len(T2):
            E = np.concatenate([T2[:, [0, 1]], T2[:, [1, 2]], T2[:, [2, 0]]])
            hot = np.unique(np.concatenate([bad, E[np.isin(E[:, 0], bad), 1], E[np.isin(E[:, 1], bad), 0]]))
        else:
            hot = bad
        more = tight & np.isin(target, hot)
        if turn >= 5 or not more.any():
            more = tight
        loose |= more
    # the border's vertices were moved (onto their surfaces, the outlines, the steps of the rounds): an inner
    # vertex that the border went past makes a triangle that looks the other way than the scan's. Tucked in:
    # the inner corners of such a triangle go to its nearest border corner
    ptl = np.vstack([mids, cpts])
    l0 = np.linalg.norm(N0, axis=1)
    before = (T2, rows, len(_rb_sheet_bad((), T2, loops)))
    for _ in range(30):
        if not len(T2):
            break
        isb = (T2 < nv) & (deg[np.minimum(T2, nv - 1)] > 0)
        Pc = np.where(isb[..., None], pos[np.minimum(T2, nv - 1)], V[np.minimum(T2, nv - 1)])
        if len(ptl):
            Pc = np.where((T2 >= nv)[..., None], ptl[np.clip(T2 - base, 0, len(ptl) - 1)], Pc)
        nn = np.cross(Pc[:, 1] - Pc[:, 0], Pc[:, 2] - Pc[:, 0])
        away = np.einsum("ij,ij->i", nn, N0[rows]) < 0.2 * np.linalg.norm(nn, axis=1) * l0[rows]
        go = {}
        for t_ in np.nonzero(away & isb.any(1) & ~isb.all(1))[0].tolist():
            bs = [k_ for k_ in range(3) if isb[t_, k_]]
            for k_ in range(3):
                if not isb[t_, k_] and int(T2[t_, k_]) not in go:
                    go[int(T2[t_, k_])] = int(T2[t_, min(bs, key=lambda b_: float(np.linalg.norm(Pc[t_, b_] - Pc[t_, k_])))])
        if not go:
            break
        ks = np.array(sorted(go))
        vs = np.array([go[k_] for k_ in ks.tolist()])
        at_ = np.minimum(np.searchsorted(ks, T2), len(ks) - 1)
        T2 = np.where(ks[at_] == T2, vs[at_], T2)
        keep = np.nonzero((T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0]))[0]
        T2, rows = T2[keep], rows[keep]
        if len(T2):
            _, first, cnt = np.unique(np.sort(T2, 1), axis=0, return_index=True, return_counts=True)
            first = first[cnt % 2 == 1]
            T2, rows = T2[first], rows[first]
    if T2 is not before[0] and len(_rb_sheet_bad((), T2, loops)) > before[2]:
        T2, rows = before[0], before[1]         # (the sheet did not stand it: as it was)
    # what even the scan's own triangles leave folded: a thin part whose two borders went to the same
    # kept vertices. Closed like a zip: of each edge with more than two faces, the inner end goes to the other
    big = np.int64(base + nmid + len(cpts) + 1)
    for _ in range(200):
        if not len(T2):
            break
        E = np.concatenate([T2[:, [0, 1]], T2[:, [1, 2]], T2[:, [2, 0]]])
        uk, cnt = np.unique(E.min(1) * big + E.max(1), return_counts=True)
        over = uk[cnt > 2]
        if not len(over):
            break
        a, b = over // big, over % big
        ia = (a >= nv) | (deg[np.minimum(a, nv - 1)] == 0)
        ib = (b >= nv) | (deg[np.minimum(b, nv - 1)] == 0)
        src, dst = np.where(ib, b, a), np.where(ib, a, b)
        go = {}
        held = set()
        for s_, d_, ok_ in zip(src.tolist(), dst.tolist(), (ia | ib).tolist()):
            # (one move per vertex and per turn, and never onto a vertex that moves)
            if ok_ and s_ not in go and s_ not in held and d_ not in go:
                go[s_] = d_
                held.add(d_)
        if not go:
            break
        ks = np.array(sorted(go))
        vs = np.array([go[k_] for k_ in ks.tolist()])
        at_ = np.minimum(np.searchsorted(ks, T2), len(ks) - 1)
        T2 = np.where(ks[at_] == T2, vs[at_], T2)
        keep = np.nonzero((T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0]))[0]
        T2, rows = T2[keep], rows[keep]
        if len(T2):
            _, first, cnt = np.unique(np.sort(T2, 1), axis=0, return_index=True, return_counts=True)
            first = first[cnt % 2 == 1]
            T2, rows = T2[first], rows[first]
    if surf is not None and loose.any():
        lo = vid[inn][loose]
        lo = lo[lo < nv]
        pos[lo] = surf.proj(V[lo])
    pts = np.vstack([mids, cpts])
    quads = []
    if grid is not None and len(T2):
        # two triangles that fill a cell of the grid: one quad
        uq, node, nl = grid
        at = dict(zip(uq.tolist(), node.tolist()))
        tset = {}
        for i, tr in enumerate(T2.tolist()):
            tset[frozenset(tr)] = i
        gone = set()
        for code_, n00 in at.items():
            kq, jq = divmod(code_, nl)
            k2 = (kq + 1) % surf.of if surf.arc is None else kq + 1
            n10, n01, n11 = at.get(k2 * nl + jq), at.get(kq * nl + jq + 1), at.get(k2 * nl + jq + 1)
            if jq + 1 >= nl or None in (n10, n01, n11) or len({n00, n10, n01, n11}) < 4:
                continue
            for d1, d2 in (((n00, n10, n11), (n00, n11, n01)), ((n00, n10, n01), (n10, n11, n01))):
                i1, i2 = tset.get(frozenset(d1)), tset.get(frozenset(d2))
                if i1 is None or i2 is None or i1 in gone or i2 in gone:
                    continue
                tr = T2[i1].tolist()
                q = [n00, n10, n11, n01]
                a = q.index(tr[0])
                fwd = (q.index(tr[1]) - a) % 4 < (q.index(tr[2]) - a) % 4
                quads.append(q if fwd else q[::-1])
                gone.update((i1, i2))
                break
        T2 = T2[[i for i in range(len(T2)) if i not in gone]]
    if len(T2) > 8 and (grid is None or loose.any()):
        # made light: as few triangles as the shape allows, the border (and the grid) left alone
        ids = np.unique(T2)
        loc = np.searchsorted(ids, T2)
        oldi = ids < nv
        io = np.minimum(ids, nv - 1)
        Pl = np.where(oldi[:, None], pos[io], pts[np.clip(ids - base, 0, max(len(pts) - 1, 0))]
                      if len(pts) else pos[io])
        pinned = oldi & (deg[io] > 0)
        if grid is not None:
            pinned |= np.isin(ids, grid[1])
        # where the sheet should look, per point: its surface's way, or the scan's own triangles'
        if surf is not None:
            ref = surf.normal(Pl)
        else:
            Nv = np.zeros((len(vid), 3))
            for d in range(3):
                Nv[:, d] = np.bincount(li.ravel(), np.repeat(N0[:, d], 3), len(vid))
            tg, tinv = np.unique(mloc, return_inverse=True)
            Nt = np.stack([np.bincount(tinv, Nv[:, d], len(tg)) for d in range(3)], 1)
            at = np.minimum(np.searchsorted(tg, ids), len(tg) - 1)
            ref = np.where((tg[at] == ids)[:, None], Nt[at], 0.0)
        T2 = ids[_rb_tidy(Pl, _rb_decimate(Pl, loc, pinned, err, ref=ref), ref)]
    # the share of the region whose triangles look away from its surface (folds)
    share = 0.0
    if surf is not None and len(T2):
        Pn = pos[np.minimum(T2, nv - 1)]
        if len(pts):
            Pn = np.where((T2 < nv)[..., None], Pn, pts[np.clip(T2 - base, 0, len(pts) - 1)])
        nn = np.cross(Pn[:, 1] - Pn[:, 0], Pn[:, 2] - Pn[:, 0])
        ln = np.linalg.norm(nn, axis=1)
        away = np.einsum("ij,ij->i", nn, surf.normal(Pn.mean(1))) < 0.3 * ln
        share = float(ln[away].sum() / max(float(np.linalg.norm(N0, axis=1).sum()), 1e-12))
    return quads, T2, pts, share


def _rb_ears(P, eps=0.05):
    """A simple polygon (its corners in 2D, counter-clockwise) cut into
    triangles, ear by ear; the ear whose new side is the shortest goes
    first, a length along the second axis counting for little (eps): on a
    round surface unrolled, the sides made run along it, from one ring to
    the other. Returns the triangles (corner indices), or None when no ear
    is found (the polygon crosses itself)."""
    idx = list(range(len(P)))
    out = []
    while len(idx) > 3:
        m = len(idx)
        I = np.array(idx)
        A, B, C = P[np.roll(I, 1)], P[I], P[np.roll(I, -1)]
        cr = (B[:, 0] - A[:, 0]) * (C[:, 1] - B[:, 1]) - (B[:, 1] - A[:, 1]) * (C[:, 0] - B[:, 0])
        d = (C[:, 0] - A[:, 0]) ** 2 + (eps * (C[:, 1] - A[:, 1])) ** 2
        best = None
        for k in np.argsort(d).tolist():
            if cr[k] <= 1e-10:
                continue
            a, b, c = A[k], B[k], C[k]
            Q = P[I]
            d1 = (b[0] - a[0]) * (Q[:, 1] - a[1]) - (b[1] - a[1]) * (Q[:, 0] - a[0])
            d2 = (c[0] - b[0]) * (Q[:, 1] - b[1]) - (c[1] - b[1]) * (Q[:, 0] - b[0])
            d3 = (a[0] - c[0]) * (Q[:, 1] - c[1]) - (a[1] - c[1]) * (Q[:, 0] - c[0])
            ins = (d1 > -1e-9) & (d2 > -1e-9) & (d3 > -1e-9)
            # (a corner standing exactly at one of the ear's three is no obstacle)
            for e in (a, b, c):
                ins &= (np.abs(Q[:, 0] - e[0]) > 1e-9) | (np.abs(Q[:, 1] - e[1]) > 1e-9)
            if not ins.any():
                best = k
                break
        if best is None:
            return None
        out.append((idx[best - 1], idx[best], idx[(best + 1) % m]))
        del idx[best]
    out.append(tuple(idx))
    return out


def _rb_cuts(a, b, P, Q):
    """Whether the segment a-b properly crosses one of the segments P[i]-Q[i]."""
    d = b - a
    s1 = d[0] * (P[:, 1] - a[1]) - d[1] * (P[:, 0] - a[0])
    s2 = d[0] * (Q[:, 1] - a[1]) - d[1] * (Q[:, 0] - a[0])
    e = Q - P
    s3 = e[:, 0] * (a[1] - P[:, 1]) - e[:, 1] * (a[0] - P[:, 0])
    s4 = e[:, 0] * (b[1] - P[:, 1]) - e[:, 1] * (b[0] - P[:, 0])
    return bool(np.any((s1 * s2 < -1e-12) & (s3 * s4 < -1e-12)))


def _rb_sees(a, b, A, B):
    """Whether the segment a-b crosses none of the sides A[i]-B[i] and passes by none of their ends."""
    if _rb_cuts(a, b, A, B):
        return False
    d = b - a
    L2 = float(d @ d)
    if L2 < 1e-18:
        return False
    w = ((A - a) @ d) / L2
    off = np.abs((A[:, 0] - a[0]) * d[1] - (A[:, 1] - a[1]) * d[0]) / np.sqrt(L2)
    return not bool(((w > 1e-6) & (w < 1 - 1e-6) & (off < 1e-6)).any())


def _rb_strips(C, kx, free, reach=0.45):
    """An unrolled round region (its corners C, counter-clockwise; kx: how
    far round each stands, in the surface's steps) cut along the surface's
    lines: at each step, between two corners that stand near that line
    (within reach) and see each other across the region. Only the corners
    of `free` may be joined (not those the polygon passes twice). Returns
    the cells (lists of corner indices), one when nothing was cut."""
    n = len(C)
    A, B = C, np.roll(C, -1, axis=0)

    def inside(p):
        c = (A[:, 1] > p[1]) != (B[:, 1] > p[1])
        x = A[c, 0] + (p[1] - A[c, 1]) / (B[c, 1] - A[c, 1]) * (B[c, 0] - A[c, 0])
        return bool(np.sum(x > p[0]) % 2)

    cuts = []
    for q in range(int(np.ceil(kx.min() + 0.3)), int(np.floor(kx.max() - 0.3)) + 1):
        cand = np.nonzero(free & (np.abs(kx - q) < reach))[0].tolist()
        if len(cand) < 2:
            continue
        took = []
        for _, i, j in sorted((abs(kx[i] - q) + abs(kx[j] - q), i, j) for a_, i in enumerate(cand) for j in cand[a_ + 1:]):
            if (j - i) % n in (1, n - 1):
                continue
            d = C[j] - C[i]
            lo, hi = sorted((C[i, 1], C[j, 1]))
            # (a line along the surface, not a side of the border nor a second line over one taken)
            if abs(d[1]) < 2.0 * abs(d[0]) + 1e-6 or any(lo < h2 - 1e-9 and l2 < hi - 1e-9 for l2, h2 in took):
                continue
            if not _rb_sees(C[i], C[j], A, B) or not inside(0.5 * (C[i] + C[j])):
                continue
            took.append((lo, hi))
            cuts.append((i, j))
    cells = [list(range(n))]
    for i, j in cuts:
        for ci, cell in enumerate(cells):
            if i in cell and j in cell:
                a, b = sorted((cell.index(i), cell.index(j)))
                if b - a >= 2 and len(cell) - (b - a) >= 2:
                    cells[ci] = cell[a:b + 1]
                    cells.append(cell[b:] + cell[:a + 1])
                break
    return cells


def _rb_round_mesh(surf, loops, pos, sag=0.8, base=None):
    """A round region's faces from its border alone. The surface is unrolled
    (the way round, the way along); the region there is a polygon (with
    holes; a band that goes all the way round is opened along one line from
    ring to ring), cut into triangles whose sides run along the surface;
    two triangles between the same two lines along it make a quad. Nothing
    is gathered, so nothing folds. Returns the quads and the triangles
    (vertex ids) and the points added inside (numbered from `base`; none
    without it), or None when the border does not make a clean polygon
    there, or a side would pass too far (sag, mm) from the surface."""
    per = 2.0 * np.pi * surf.r
    L = []
    for q in loops:
        q = np.asarray(q, np.int64)
        if len(q) < 3:
            return None
        th, t = surf.param(pos[q])
        dth = (np.diff(np.r_[th, th[:1]]) + np.pi) % (2 * np.pi) - np.pi
        un = th[0] + np.r_[0.0, np.cumsum(dth[:-1])]
        sx = surf.sign * surf.r * un
        turn = int(np.round(surf.sign * dth.sum() / (2 * np.pi)))
        L.append((q, np.stack([sx, t], 1), turn))
    flat = [l for l in L if l[2] == 0]
    up = [l for l in L if l[2] == 1]
    down = [l for l in L if l[2] == -1]
    if len(flat) + len(up) + len(down) != len(L):
        return None

    def area(C):
        return 0.5 * float(np.sum(C[:, 0] * np.roll(C[:, 1], -1) - np.roll(C[:, 0], -1) * C[:, 1]))

    if not up and not down:
        ar = [area(c) for _, c, _ in flat]
        o = int(np.argmax(ar))
        if ar[o] <= 1e-6:
            return None
        ids, C = flat[o][0], flat[o][1]
        holes = [flat[k] for k in range(len(flat)) if k != o]
        if any(area(c) > 0 for _, c, _ in holes):
            return None
    elif len(up) == 1 and len(down) == 1:
        (qa, ca, _), (qb, cb, _) = up[0], down[0]
        # opened along the shortest line from the one ring to the other
        best = None
        for i in range(len(qa)):
            ds = (cb[:, 0] - ca[i, 0] + 0.5 * per) % per - 0.5 * per
            j = int(np.argmin(np.abs(ds) + 0.05 * np.abs(cb[:, 1] - ca[i, 1])))
            cost = abs(ds[j]) + 0.05 * abs(cb[j, 1] - ca[i, 1])
            if best is None or cost < best[0]:
                best = (cost, i, j, ds[j])
        _, i, j, ds = best
        # (each ring from its new start on, still unrolled in one run)
        qa, ca = np.roll(qa, -i), np.roll(ca, -i, axis=0)
        if i:
            ca[len(qa) - i:, 0] += per
        qb, cb = np.roll(qb, -j), np.roll(cb, -j, axis=0)
        if j:
            cb[len(qb) - j:, 0] -= per
        cb = cb + [ca[0, 0] + ds - cb[0, 0], 0.0]
        ids = np.concatenate([qa, qa[:1], qb[:1], qb[1:], qb[:1]])
        C = np.vstack([ca, ca[:1] + [per, 0.0], cb[:1] + [per, 0.0], cb[1:] + [per, 0.0], cb[:1]])
        if area(C) <= 1e-6:
            return None
        holes = flat
    else:
        return None
    # each hole joined to the polygon by a line that crosses nothing
    lo, hi = C[:, 0].min(), C[:, 0].max()
    todo = []
    for qh, ch, _ in holes:
        k = np.round((0.5 * (lo + hi) - ch[:, 0].mean()) / per)
        todo.append((qh, ch + [k * per, 0.0]))
    todo.sort(key=lambda h: -h[1][:, 0].max())
    for n_, (qh, ch) in enumerate(todo):
        P1 = [C] + [h[1] for h in todo[n_:]]
        A = np.vstack(P1)
        B = np.vstack([np.roll(c, -1, axis=0) for c in P1])
        ih = int(np.argmax(ch[:, 0]))
        done = False
        for io in np.argsort(np.linalg.norm(C - ch[ih], axis=1)).tolist()[:24]:
            if _rb_sees(ch[ih], C[io], A, B):
                ids = np.concatenate([ids[:io + 1], np.roll(qh, -ih), qh[ih:ih + 1], ids[io:]])
                C = np.vstack([C[:io + 1], np.roll(ch, -ih, axis=0), ch[ih:ih + 1], C[io:]])
                done = True
                break
        if not done:
            return None
    # cut along the surface's lines first: a cell between two lines next to each other is one face (a quad;
    # more corners when the border has some between the two lines)
    stepr = max(abs(surf.step) * surf.r, 1e-6)
    kx = (C[:, 0] / (surf.sign * surf.r) - surf.phase) / surf.step
    _, first, cnt = np.unique(ids, return_index=True, return_counts=True)
    once = np.zeros(len(ids), bool)
    once[first[cnt == 1]] = True
    faces, tri = [], []
    for cell in _rb_strips(C, kx, once):
        if 4 <= len(cell) <= 12 and float(np.ptp(kx[cell])) <= 1.95 and len(set(ids[cell].tolist())) == len(cell):
            faces.append(cell)
            continue
        # (one step round counts as the whole way along: the new sides go from ring to ring first)
        t3 = _rb_ears(C[cell] / [stepr, max(float(np.ptp(C[:, 1])), 1e-6)]) if len(cell) > 3 else [(0, 1, 2)]
        if t3 is None:
            return None
        tri += [[cell[a], cell[b], cell[c]] for a, b, c in t3]
    tri = np.array(tri, np.int64).reshape(-1, 3)
    T = ids[tri]
    ok = (T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 2] != T[:, 0])
    # (a triangle with no area between three corners in a row is nothing; with a vertex twice, the border is wrong)
    flat3 = np.abs((C[tri[:, 1], 0] - C[tri[:, 0], 0]) * (C[tri[:, 2], 1] - C[tri[:, 0], 1])
                   - (C[tri[:, 1], 1] - C[tri[:, 0], 1]) * (C[tri[:, 2], 0] - C[tri[:, 0], 0])) < 1e-9
    if (~ok & ~flat3).any():
        return None
    tri, T = tri[ok], T[ok]
    if not len(T) and not faces:
        return None
    # no side cutting far through the surface (measured from where its two ends stand; the border's own
    # sides are as they are, whoever draws the part). An inner side between two triangles that does is cut in
    # two by a point put on the surface, and again as long as needed.
    N_ = np.int64(1) << 31
    lk = np.concatenate([np.asarray(q, np.int64) * N_ + np.roll(np.asarray(q, np.int64), -1) for q in loops])
    lim = min(sag, max(0.15, 0.03 * surf.r))
    P3 = pos[ids]
    npts = 0
    for turn in range(8):
        if not len(tri):
            break
        nt = len(tri)
        ei = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
        offc = surf.dist(P3)
        sg = np.abs(surf.dist(0.5 * (P3[ei[:, 0]] + P3[ei[:, 1]])) - 0.5 * (offc[ei[:, 0]] + offc[ei[:, 1]]))
        sg[np.isin(ids[ei[:, 0]] * N_ + ids[ei[:, 1]], lk)] = 0.0
        far = np.nonzero(sg > lim)[0]
        if not len(far):
            break
        made = 0
        if base is not None and turn < 7 and npts < 4 * len(loops[0]):
            big = np.int64(len(C) + 1)
            key = ei[:, 0] * big + ei[:, 1]
            order = np.argsort(key)
            ks = key[order]
            busy = set()
            addC, addP, addT = [], [], []
            tri = tri.copy()
            for f in far[np.argsort(-sg[far])].tolist():
                i, j = int(ei[f, 0]), int(ei[f, 1])
                w = int(np.searchsorted(ks, j * big + i))
                if w >= len(ks) or ks[w] != j * big + i:
                    continue                # (across: a face of a strip, or the seam: left as it is)
                tw = int(order[w])
                n_, m_ = f % nt, tw % nt
                if n_ in busy or m_ in busy:
                    continue
                busy.update((n_, m_))
                c, d = int(tri[n_, (f // nt + 2) % 3]), int(tri[m_, (tw // nt + 2) % 3])
                x = len(C) + len(addC)
                cm = 0.5 * (C[i] + C[j])
                addC.append(cm)
                addP.append(surf.point(np.array([cm[0] / (surf.sign * surf.r)]), np.array([cm[1]]))[0])
                tri[n_] = (i, x, c)
                tri[m_] = (j, x, d)
                addT += [(x, j, c), (x, i, d)]
                made += 1
            if made:
                C = np.vstack([C, np.array(addC)])
                P3 = np.vstack([P3, np.array(addP)])
                ids = np.concatenate([ids, base + npts + np.arange(made, dtype=np.int64)])
                npts += made
                tri = np.vstack([tri, np.array(addT, np.int64)])
        if not made:
            if float(sg[far].max()) > sag:
                return None
            break
    T = ids[tri]
    for c in faces:
        c = np.asarray(c)
        a, b = c, np.roll(c, -1)
        offc = surf.dist(P3[c])
        sg = np.abs(surf.dist(0.5 * (P3[a] + P3[b])) - 0.5 * (offc + np.roll(offc, -1)))
        if float(sg[~np.isin(ids[a] * N_ + ids[b], lk)].max(initial=0.0)) > sag:
            return None
    # two triangles between the same two lines along the surface: a quad
    tol = max(0.05, 0.25 * abs(surf.step) * surf.r)
    at = {}
    for n_, (a, b, c) in enumerate(T.tolist()):
        at[(a, b)] = (n_, 0)
        at[(b, c)] = (n_, 1)
        at[(c, a)] = (n_, 2)
    used = np.zeros(len(T), bool)
    quads = [ids[c].tolist() for c in faces]
    for n_ in range(len(T)):
        if used[n_]:
            continue
        for k in range(3):
            a, b, c = (int(T[n_, (k + d) % 3]) for d in range(3))
            other = at.get((b, a))
            if other is None or used[other[0]] or other[0] == n_:
                continue
            m_, k2 = other
            d_ = int(T[m_, (k2 + 2) % 3])
            if len({a, b, c, d_}) < 4:
                continue
            Ca, Cb, Cc = (C[tri[n_, (k + d) % 3]] for d in range(3))
            Cd = C[tri[m_, (k2 + 2) % 3]] + (Ca - C[tri[m_, (k2 + 1) % 3]])
            Q = np.array([Ca, Cd, Cb, Cc])
            side = np.abs(np.roll(Q[:, 0], -1) - Q[:, 0])
            along = (side[0] < tol and side[2] < tol) or (side[1] < tol and side[3] < tol)
            e = np.roll(Q, -1, axis=0) - Q
            turn = e[:, 0] * np.roll(e[:, 1], -1) - e[:, 1] * np.roll(e[:, 0], -1)
            if along and (turn > 1e-9).all():
                quads.append([a, d_, b, c])
                used[n_] = used[m_] = True
                break
    return quads, T[~used], P3[len(P3) - npts:]


def _rb_on_line(a, b, X):
    """The points X put on the line where the planes a and b meet; None when the two run alike."""
    c = float(a.n @ b.n)
    if abs(c) > 0.9999:
        return None
    da, db = a.dist(X), b.dist(X)
    k = 1.0 / (1.0 - c * c)
    return X - np.outer(k * (da - c * db), a.n) - np.outer(k * (db - c * da), b.n)


def _rb_step(a, b, X, near=1.2):
    """Whether the planes a and b, where their regions touch along the points
    X, make a step and not a crease: they face nearly the same way and the
    line where they meet (if any) is not there."""
    if float(a.n @ b.n) <= 0.95:
        return False
    Y = _rb_on_line(a, b, X)
    return Y is None or float(np.median(np.linalg.norm(Y - X, axis=1))) > near


def _rb_drawn(D, snap=None, tol=RB_SIMPLIFY, segments=RB_SEGMENTS):
    """The border loop of a plane's region (its points in the plane, 2D) as
    it would be drawn by hand: a circle, a slot, else straight sides at 0 /
    45 / 90 degrees on the construction lines, with round corners (see
    _rb_regular). Returns the polygon and, for each of its corners, the
    loop's point nearest to it, in the loop's order; None when no such
    drawing follows the loop."""
    if len(D) < 12 or abs(_rb_area(D)) < 2.0:
        return None
    Q = _rb_round_loop(D, segments)
    if Q is None and snap:
        Q, _ = _rb_regular(D, tol, snap, (), segments)
    if Q is None:
        Q, _ = _rb_regular(D, tol, None, (), segments)
    if Q is None:
        Q, _ = _rb_regular(D, 0.6 * tol, None, (), segments)
    if Q is None:
        Q = _rb_no_spikes(_rb_straighten(_rb_dp(D, tol)))
        if len(Q) < 3 or _rb_area(Q) * _rb_area(D) <= 0 or not _rb_simple(Q):
            return None
    # each corner its point of the loop, the corners in the loop's order: the nearest ones that keep that order
    m, n = len(Q), len(D)
    k = int(np.argmin(((D - Q[0]) ** 2).sum(1)))
    Dr = np.roll(D, -k, axis=0)
    cost = np.full(n, np.inf)
    cost[0] = 0.0
    back = np.zeros((m, n), np.int32)
    for j in range(1, m):
        # (the best so far strictly before each point)
        run = np.minimum.accumulate(cost)
        arg = np.maximum.accumulate(np.where(cost <= run, np.arange(n), 0))
        d = np.sqrt(((Dr - Q[j]) ** 2).sum(1))
        cost = np.r_[np.inf, run[:-1] + d[1:]]
        back[j, 1:] = arg[:-1]
    a = np.zeros(m, np.int64)
    i = int(np.argmin(cost))
    if not np.isfinite(cost[i]):
        return None
    for j in range(m - 1, 0, -1):
        a[j] = i
        i = int(back[j, i])
    far = np.sqrt(((Dr[a] - Q) ** 2).sum(1))
    if far.max() > 4.0:
        return None                         # (a corner with nothing of the loop near it)
    a = (a + k) % n
    k = int(np.argmin(a))
    Q, a = np.roll(Q, -k, axis=0), np.roll(a, -k)
    return Q, a


def rb_close(M, S, L, reg, tol=0.5, cell=0.6, err=0.12, guides=None, snap=1.2, far=2.0, draw=True, eat=1.0, jfar=1.5, undrawn=(), blamed=None, say=None):
    """The closed mesh: per region a polygon (planes) or a light mesh (the rest), all on shared, cleaned borders.
    With `draw`, a plane's border is not left where the scan's faces happen to leave the plane: each loop of the
    plane's region is drawn as by hand (_rb_drawn: straight sides at 0 / 45 / 90 degrees, slots, circles) and
    its corners are the border's vertices, along what is on no surface, along a parallel plane a step below,
    along a round wall it neither goes round nor follows. A stretch whose drawing makes a plane cross itself
    is done again as the scan has it (`undrawn`: its half-edges)."""
    say = say or (lambda *_: None)
    V, F = M.V, M.F
    nv, nf = len(V), len(F)
    twin, ta, tb, key = _rb_half_edges(F, nv)
    hf = np.arange(3 * nf) // 3
    rg = reg[hf]
    other = np.where(twin >= 0, reg[np.maximum(twin, 0) // 3], -1)
    isb = other != rg
    B = np.nonzero(isb)[0]
    say('  %d border half-edges, %d on the scan\'s own border' % (len(B), int((twin[B] < 0).sum())))
    # next border half-edge of the same region, turning about the head vertex
    cur = B.copy(); nxt = np.full(3 * nf, -1, np.int64); todo = np.arange(len(B))
    for _ in range(200):
        g = (cur[todo] // 3) * 3 + (cur[todo] % 3 + 1) % 3
        done = isb[g]
        nxt[B[todo[done]]] = g[done]
        cur[todo[~done]] = twin[g[~done]]
        todo = todo[~done]
        if not len(todo): break
    # junctions: border vertices where the border does not simply pass
    ek = key[B]
    uk = np.unique(ek)
    deg = np.bincount(np.r_[uk // nv, uk % nv], minlength=nv)
    junction = (deg > 0) & (deg != 2)
    # the loops of each region (cycles of nxt)
    seen = np.zeros(3 * nf, bool)
    nxt_l, ta_l = nxt.tolist(), ta.tolist()
    loops = []                      # (region, [half-edges])
    for h in B.tolist():
        if seen[h]: continue
        c = []; g = h
        while not seen[g]:
            seen[g] = True; c.append(g); g = nxt_l[g]
        loops.append((int(rg[h]), c))
    say('  %d loops, %d junctions' % (len(loops), int(junction.sum())))
    # the surfaces met at each border vertex
    rsurf = np.full(reg.max() + 1, -1); rsurf[reg] = L
    pos = V.copy(); keep = np.zeros(nv, bool); rep = np.arange(nv)
    jv = np.nonzero(junction)[0]
    keep[jv] = True
    # a plane's border with what is on no surface: drawn as by hand, per loop of the plane's region (straight
    # sides, slots, circles), not left where the scan's faces happen to leave the plane
    vdrawn, hdrawn, redo = {}, {}, {}       # per vertex the drawn chains that placed it; per such chain its half-edges; per plane gone wrong, the chains to undo
    undrawn = np.unique(np.asarray(undrawn, np.int64))
    recs = []                       # per drawn loop: its corners (3D), the loop's vertex at each, the corners a junction took
    hrec = np.full(3 * nf, -1, np.int64); hidx = np.zeros(3 * nf, np.int64); hsoft = np.zeros(3 * nf, bool)
    jside = {}                      # per junction, the drawn sides that end there (as planes: normal, offset)
    ndrawn = [0, 0]
    for r, c in (loops if draw else ()):
        si = rsurf[r]
        if si < 0 or S[si].kind != 'plane': continue
        s = S[si]; u, w = _rb_basis(s.n)
        ca = np.array(c); N = len(c); vi = ta[ca]
        oreg = other[ca]
        osf = np.where(oreg >= 0, rsurf[np.maximum(oreg, 0)], -1)
        # the stretches to draw (soft): along what is on no surface; along a plane that faces the same way, a
        # step below (the upper one's border is the one drawn); along a round wall that the border neither goes
        # round nor follows straight
        soft = osf < 0
        cut = np.nonzero(oreg != np.roll(oreg, 1))[0]
        for q in range(len(cut)):
            a0, a1 = int(cut[q]), int(cut[q + 1] if q + 1 < len(cut) else cut[0] + N)
            so = int(osf[a0])
            if so < 0: continue
            idx = np.arange(a0, a1 + 1) % N
            Xr = V[vi[idx]]
            if S[so].kind == 'plane':
                if _rb_step(s, S[so], Xr):
                    # (seen from the other plane's loop the same stretch gives the opposite: one of the two draws it)
                    up = float(np.mean(S[so].dist(Xr) - s.dist(Xr)))
                    if up > 1e-9 or (abs(up) <= 1e-9 and si < so): soft[idx[:-1]] = True
            elif S[so].src == 'wall':
                th, t = S[so].param(Xr)
                arc = float(np.ptp(np.unwrap(th))) * S[so].r
                if arc <= 1.2 * S[so].step * S[so].r or arc < 0.5 * float(np.ptp(t)):
                    # (a wall met at a shallow angle: where the two surfaces meet is not where the scan has the border)
                    Y = Xr
                    for _ in range(8):
                        Y = S[so].proj(s.proj(Y))
                    if not (arc < 0.8 and float(np.ptp(t)) > 1.0) or float(np.median(np.linalg.norm(Y - Xr, axis=1))) > 1.0:
                        soft[idx[:-1]] = True
                elif abs(float(S[so].a @ s.n)) < 0.2:
                    # (a plane that runs along the wall's axis meets it on straight lines along that axis only: a
                    # border that goes round the wall away from them, a rib standing out of the plane, is the plane's to draw)
                    Y = Xr
                    for _ in range(8):
                        Y = S[so].proj(s.proj(Y))
                    if float(np.median(np.linalg.norm(Y - Xr, axis=1))) > 0.6:
                        soft[idx[:-1]] = True
        if len(undrawn): soft &= ~np.isin(ca, undrawn)
        if not soft.any(): continue
        g = guides.get(int(si)) if guides else None
        lines = None
        if g is not None:
            lines = {0: np.unique(np.round(g['A'][np.abs(g['D'][:, 1]) < 1e-6, 1], 4)), 2: np.unique(np.round(g['A'][np.abs(g['D'][:, 0]) < 1e-6, 0], 4))}
        # (where the plane meets another surface the border is their meeting line, not the scan's: the loop is
        # drawn from there)
        P3 = V[vi].copy()
        for so in np.unique(osf[(osf >= 0) & ~soft]).tolist():
            e = np.nonzero((osf == so) & ~soft)[0]
            e = np.unique(np.r_[e, (e + 1) % N])
            Y = _rb_on_line(s, S[so], P3[e]) if S[so].kind == 'plane' else None
            if Y is None:
                Y = P3[e]
                for _ in range(8):
                    Y = S[so].proj(s.proj(Y))
            ok = np.linalg.norm(Y - V[vi[e]], axis=1) < far
            P3[e[ok]] = Y[ok]
        D2 = np.stack([P3 @ u, P3 @ w], 1)
        got = _rb_drawn(D2, lines)
        ndrawn[got is None] += 1
        if got is None: continue
        Q, at = got
        m = len(Q)
        dv = np.roll(Q, -1, axis=0) - Q; ln = np.linalg.norm(dv, axis=1)
        n2 = np.stack([-dv[:, 1], dv[:, 0]], 1) / np.maximum(ln, 1e-12)[:, None]
        N3 = n2[:, :1] * u + n2[:, 1:] * w; off = (Q * n2).sum(1)
        Q3 = Q[:, :1] * u + Q[:, 1:] * w + s.o * s.n
        eaten = set()
        for i in np.nonzero(junction[vi])[0].tolist():
            for fwd in (True, False):
                e = i if fwd else (i - 1) % N
                if not soft[e]: continue
                j = (int(np.searchsorted(at, e, side='right')) - 1) % m
                # (a corner right next to the junction is the junction itself: the side beyond it is the one that ends here)
                if fwd and np.linalg.norm(Q[(j + 1) % m] - D2[i]) < eat:
                    j = (j + 1) % m; eaten.add(j)
                elif not fwd and np.linalg.norm(Q[j] - D2[i]) < eat:
                    eaten.add(j); j = (j - 1) % m
                if ln[j] > 1e-6: jside.setdefault(int(vi[i]), []).append((N3[j], float(off[j]), Q3[j], Q3[(j + 1) % m]))
        hrec[ca] = len(recs); hidx[ca] = np.arange(N); hsoft[ca] = soft
        recs.append(dict(Q3=Q3, at=dict(zip(at.tolist(), range(m))), eaten=eaten, n=N))
    if draw: say('  %d loops of planes drawn by hand, %d left as the scan has them' % tuple(ndrawn))
    # junction positions: on every surface that meets there
    order = np.argsort(ta[B], kind='stable'); tv = ta[B][order]; tr = rsurf[rg[B][order]]
    st = np.searchsorted(tv, jv); en = np.searchsorted(tv, jv, side='right')
    for v, a, b in zip(jv.tolist(), st.tolist(), en.tolist()):
        ss = [S[i] for i in set(tr[a:b].tolist()) if i >= 0]
        if not ss: continue
        # (of planes that face the same way, one a step above another, the upper one only: they do not meet here)
        pl = [s for s in ss if s.kind == 'plane']
        if len(pl) > 1:
            d = [float(s.dist(V[v:v + 1])[0]) for s in pl]
            under = [any(j != i and _rb_step(q, s, V[v:v + 1]) and (dq, j) < (ds, i) for j, (q, dq) in enumerate(zip(pl, d)))
                     for i, (s, ds) in enumerate(zip(pl, d))]
            gone = [s for s, low in zip(pl, under) if low]
            ss = [s for s in ss if not any(s is g for g in gone)]
        x = V[v:v + 1].copy()
        for _ in range(25):
            for s in ss: x = s.proj(x)
        if np.linalg.norm(x[0] - V[v]) < far: pos[v] = x[0]
        if v in jside:
            # on the drawn sides that end here too, when they pass near (two sides that run nearly alike meet far
            # away), or further when that is on a drawn side itself: the drawing cut off a point of the region
            y = pos[v:v + 1].copy()
            for _ in range(25):
                for N3, off, _, _ in jside[v]: y = y - np.outer(y @ N3 - off, N3)
                for s in ss: y = s.proj(y)
            on = min(float(np.linalg.norm(y[0] - (A + (B - A) * np.clip((y[0] - A) @ (B - A) / max(float((B - A) @ (B - A)), 1e-12), 0.0, 1.0))))
                     for _, _, A, B in jside[v])
            if np.linalg.norm(y[0] - pos[v]) < jfar or (on < 0.2 and np.linalg.norm(y[0] - V[v]) < 2.0 * far): pos[v] = y[0]
        for s in ss:
            if s.kind != 'cyl': continue
            y = pos[v:v + 1].copy()
            th, t = s.param(y)
            tk, _ = s.snap_angle(th)
            if abs(float(np.angle(np.exp(1j * (th[0] - tk[0]))))) * s.r > 0.6: continue
            for _ in range(6):
                for q in ss:
                    if q is not s: y = q.proj(y)
                th, t = s.param(y)
                y = s.point(tk, t)
            if max(abs(float(q.dist(y)[0])) for q in ss) < 0.15 and np.linalg.norm(y[0] - V[v]) < far:
                pos[v] = y[0]
            break
    # chains: each loop cut at its junctions; cleaned once (the lower half-edge key decides who does it)
    done = set()
    nfar = [0]
    rings = {}                      # per round surface, the levels (along its axis) of the rings found on it
    stood = {}                      # where a border's vertex was put on a step of a round surface: which vertex
    jl = junction.tolist()
    nchain = 0
    for r, c in loops:
        vs = [ta_l[h] for h in c]
        cuts = [i for i, v in enumerate(vs) if jl[v]]
        if not cuts:
            segs = [(c, True)]
        else:
            c2 = c[cuts[0]:] + c[:cuts[0]]; vs2 = vs[cuts[0]:] + vs[:cuts[0]]
            idx = [i for i, v in enumerate(vs2) if jl[v]] + [len(c2)]
            segs = [(c2[idx[i]:idx[i + 1]], False) for i in range(len(idx) - 1)]
        for hs, closed in segs:
            kmin = min(int(key[h]) for h in hs) if len(hs) < 50 else int(key[hs].min())
            if kmin in done: continue
            done.add(kmin); nchain += 1
            ids = [ta_l[h] for h in hs] + [int(tb[hs[-1]])]
            sa, sb = rsurf[r], (rsurf[other[hs[0]]] if other[hs[0]] >= 0 else -1)
            X = V[ids].copy()
            ss = [S[i] for i in (sa, sb) if i >= 0]
            if len(ss) == 2 and ss[0].kind == 'plane' and ss[1].kind == 'plane':
                if _rb_step(ss[0], ss[1], X):
                    # (two planes that face the same way, one a step above the other: the border is the upper one's)
                    ss = [ss[0] if float(np.mean(ss[1].dist(X) - ss[0].dist(X))) >= 0 else ss[1]]
                else:
                    Y = _rb_on_line(ss[0], ss[1], X)
                    if Y is not None: X = Y
            for _ in range(8 if len(ss) > 1 else 1):
                for s in ss: X = s.proj(X)
            if not closed:
                X[0], X[-1] = pos[ids[0]], pos[ids[-1]]
            forced = []
            g = None
            rec = None
            if hrec[hs[0]] >= 0 and hsoft[hs[0]]:
                rec = recs[hrec[hs[0]]]; hh = np.asarray(hs)
                li = np.r_[hidx[hh], (hidx[hh[-1]] + 1) % rec['n']]
            elif twin[hs[0]] >= 0 and hrec[twin[hs[0]]] >= 0 and hsoft[twin[hs[0]]]:
                tw = twin[np.asarray(hs)]
                if (tw >= 0).all() and (hrec[tw] == hrec[tw[0]]).all():
                    rec = recs[hrec[tw[0]]]
                    li = np.r_[(hidx[tw] + 1) % rec['n'], hidx[tw[-1]]]
            kd = None
            if rec is not None:
                # the drawn loop's corners that fall in this chain: its vertices, there; straight between
                kd = []
                for i in (range(len(ids) - 1) if closed else range(1, len(ids) - 1)):
                    j = rec['at'].get(int(li[i]))
                    if j is None or j in rec['eaten']: continue
                    y = rec['Q3'][j]
                    if not closed and min(np.linalg.norm(y - X[0]), np.linalg.norm(y - X[-1])) < 0.2: continue
                    X[i] = y; kd.append(i)
                if closed and len(kd) < 3: kd = None
                elif not closed: kd = [0] + kd + [len(ids) - 1]
                rd = next((S[i] for i in (sa, sb) if i >= 0 and S[i].kind == 'cyl'), None)
                if kd is not None and rd is not None:
                    # along a round surface: a vertex on each drawn side where it crosses one of the surface's
                    # steps, so that the round part still gets its bands (in a row on the plane's side: nothing to it)
                    more = []
                    for i0, i1 in zip(kd[:-1], kd[1:]):
                        if i1 - i0 < 2: continue
                        A, B = X[i0], X[i1]
                        lam = np.linspace(0.0, 1.0, 65)
                        stp = (np.unwrap(rd.param(A + np.outer(lam, B - A))[0]) - rd.phase) / rd.step
                        d = np.diff(stp)
                        if not ((d > 1e-9).all() or (d < -1e-9).all()): continue
                        up = stp[-1] > stp[0]
                        qs = np.arange(np.ceil(min(stp[0], stp[-1]) + 0.25), np.floor(max(stp[0], stp[-1]) - 0.25) + 1.0)
                        ls = np.interp(qs, stp if up else stp[::-1], lam if up else lam[::-1])
                        last = i0
                        for l in (ls if up else ls[::-1]).tolist():
                            i = max(int(round(i0 + l * (i1 - i0))), last + 1)
                            if i >= i1: break
                            X[i] = A + (B - A) * l; more.append(i); last = i
                    kd = sorted(set(kd) | set(more))
                if kd is not None:
                    hdrawn[kmin] = np.asarray(hs) if hrec[hs[0]] >= 0 and hsoft[hs[0]] else twin[np.asarray(hs)]
                    for i in kd: vdrawn.setdefault(ids[i], set()).add(kmin)
            if guides is not None and kd is None:
                # a plane's border with what is not a surface: laid on the outline drawn for that plane
                if sa >= 0 and sb < 0: g = guides.get(int(sa))
                elif sb >= 0 and sa < 0: g = guides.get(int(sb))
                elif sa >= 0 and sb >= 0 and S[sa].kind == 'plane' and S[sb].kind != 'plane': g = guides.get(int(sa)); g = g and dict(g, corners_only=True)
                elif sa >= 0 and sb >= 0 and S[sb].kind == 'plane' and S[sa].kind != 'plane': g = guides.get(int(sb)); g = g and dict(g, corners_only=True)
            if g:
                u, w, o, n = g['u'], g['v'], g['o'], g['n']
                P2 = np.stack([X @ u, X @ w], 1)
                ok = None
                if not g.get('corners_only'):
                    A, D, LL = g['A'], g['D'], g['L']
                    t = np.clip(((P2[:, None, :] - A[None]) * D[None]).sum(2) / LL[None], 0.0, 1.0)
                    Q = A[None] + D[None] * t[:, :, None]
                    dd = np.linalg.norm(Q - P2[:, None, :], axis=2)
                    j = np.argmin(dd, axis=1); ok = dd[np.arange(len(P2)), j] < snap
                    # by stretches, not point by point (no teeth where the border hovers at the limit)
                    if len(ok) >= 9:
                        w = min(21, (len(ok) // 2) * 2 - 1)
                        pad = np.r_[ok[-(w // 2):], ok, ok[:w // 2]] if closed else np.r_[np.repeat(ok[:1], w // 2), ok, np.repeat(ok[-1:], w // 2)]
                        frac = np.convolve(pad.astype(float), np.ones(w) / w, mode='valid')
                        ok = (frac > 0.5) & (dd[np.arange(len(P2)), j] < 2.5 * snap)
                    P2[ok] = Q[np.arange(len(P2)), j][ok]
                dc = np.linalg.norm(P2[:, None, :] - g['A'][None], axis=2)
                i = np.argmin(dc, axis=0)
                for c in np.nonzero(dc[i, np.arange(dc.shape[1])] < (0.4 if ok is None else 0.8))[0]:
                    if (0 < i[c] < len(ids) - 1 or closed) and (ok is None or ok[i[c]]):
                        P2[i[c]] = g['A'][c]; forced.append(int(i[c]))
                X2 = P2[:, :1] * u + P2[:, 1:] * w + o * n
                if not closed:
                    X2[0], X2[-1] = X[0], X[-1]
                X = X2
            k = None
            cy = [(i, o) for i, o in ((sa, sb), (sb, sa)) if i >= 0 and S[i].kind == 'cyl' and kd is None]
            if cy:
                # (between two round surfaces: the one the border goes further round, in its steps)
                if len(cy) > 1:
                    cy.sort(key=lambda c: -float(np.ptp(np.unwrap(S[c[0]].param(X)[0]))) / abs(S[c[0]].step))
                s, so = S[cy[0][0]], cy[0][1]
                th, t = s.param(X)
                th = np.unwrap(th)
                arc, run = float(np.ptp(th)) * s.r, float(np.ptp(t))
                ring = run < 0.8
                if arc > 1.2 * s.step * s.r:
                    # a border that goes round (a ring when it keeps its level): its vertices at the surface's steps
                    lev = float(np.median(t))
                    n = len(ids)
                    k = {0, n - 1}
                    stp = (th - s.phase) / s.step                # the way round, in steps

                    def at(q, i, lv):
                        a = s.phase + q * s.step
                        y = s.point(np.array([a]), np.array([t[i] if (so >= 0 or not ring) else lv]))
                        if so >= 0:
                            for _ in range(4):
                                y = S[so].proj(y); y = s.point(np.array([a]), s.param(y)[1])
                        return y[0]
                    if closed:
                        # (a closed border starts anywhere: its first vertex on a step too)
                        q = float(np.round(stp[0]))
                        X[0] = X[n - 1] = at(q, 0, lev)
                        stp[n - 1] += q - stp[0]; stp[0] = q
                    # the stretches where the border goes one way round (a border may go round, along, and back)
                    cuts, way, ext = [0], 0, 0
                    for i in range(1, n):
                        if way == 0:
                            if abs(stp[i] - stp[cuts[-1]]) > 1.0:
                                way, ext = (1 if stp[i] > stp[cuts[-1]] else -1), i
                        elif (stp[i] - stp[ext]) * way > 0:
                            ext = i
                        elif (stp[ext] - stp[i]) * way > 1.0:
                            cuts.append(ext); way, ext = -way, i
                    cuts.append(n - 1)
                    for c0, c1 in zip(cuts[:-1], cuts[1:]):
                        if c1 - c0 < 2: continue
                        sgn = 1.0 if stp[c1] >= stp[c0] else -1.0
                        # (a ring that goes and comes back, round a thin tongue: each way at its own level)
                        lv = lev if len(cuts) == 2 else float(np.median(t[c0:c1 + 1]))
                        thm = np.maximum.accumulate(sgn * stp[c0:c1 + 1])       # never turning back along the stretch
                        q0 = int(np.ceil(min(stp[c0], stp[c1]) - 1e-6)); q1 = int(np.floor(max(stp[c0], stp[c1]) + 1e-6))
                        for q in (range(q0, q1 + 1) if sgn > 0 else range(q1, q0 - 1, -1)):
                            i = int(min(np.searchsorted(thm, sgn * q), c1 - c0))
                            if i > 0 and abs(thm[i - 1] - sgn * q) < abs(thm[i] - sgn * q): i -= 1
                            i += c0
                            if i in k or abs(stp[i] - q) > 0.75: continue      # (no vertex of the scan near this step, here)
                            y = at(q, i, lv)
                            if not closed and min(np.linalg.norm(y - X[0]), np.linalg.norm(y - X[-1])) < 0.3: continue      # the ends stand there already
                            # (never where another border's vertex was put: two borders one upon the other leave no room between)
                            spot = tuple(np.round(y / 0.02).astype(np.int64).tolist())
                            if stood.setdefault(spot, ids[i]) != ids[i]: continue
                            X[i] = y; k.add(i)
                    k = sorted(k)
                    if ring:
                        rings.setdefault(int(cy[0][0]), []).append(lev)
                    else:
                        # between two steps, the vertices that the border's shape still needs
                        more = []
                        for i0, i1 in zip(k[:-1], k[1:]):
                            if i1 - i0 > 2:
                                more += [i0 + j for j in _rb_dp3(X[i0:i1 + 1], 2.0 * tol)[1:-1]]
                        k = sorted(set(k) | set(more))
                elif arc < 0.8 and run > 1.0 and not closed:
                    k = [0, len(ids) - 1]
            if kd is not None:
                k = kd
            elif k is None:
                k = _rb_dp3(X, tol if (sa >= 0 and sb >= 0) else 2.0 * tol, closed)
                if forced: k = sorted(set(k) | set(forced))
            if closed and len(k) < 4 and kd is None:
                k = sorted(set(k) | {len(ids) // 3, 2 * len(ids) // 3})
            # no whisker: where the border goes out and comes back along itself (its wobble, flattened onto the line
            # two surfaces meet on), the vertex at the tip is not kept
            k = list(k)
            while len(k) > (4 if closed else 2):
                P = X[k]
                a, b = P[:-2] - P[1:-1], P[2:] - P[1:-1]
                la, lb = np.linalg.norm(a, axis=1), np.linalg.norm(b, axis=1)
                c = np.where(np.minimum(la, lb) > 1e-6, (a * b).sum(1) / np.maximum(la * lb, 1e-12), -1.0)
                i = int(np.argmax(c))
                if c[i] < 0.94: break
                del k[i + 1]
            kk = np.array(k)
            mv = np.linalg.norm(X[kk] - V[np.array(ids)[kk]], axis=1) < far
            nfar[0] += int((~mv).sum())
            for i, good in zip(k, mv):
                v = ids[i]
                keep[v] = True
                if not jl[v] and good: pos[v] = X[i]
            # the others follow the kept vertex nearest along the chain
            arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(V[ids], axis=0), axis=1))]
            j = np.searchsorted(kk, np.arange(len(ids)))
            j = np.clip(j, 1, len(kk) - 1)
            lo, hi = kk[j - 1], kk[j]
            near = np.where(arc - arc[lo] <= arc[hi] - arc, lo, hi)
            idv = np.array(ids)
            rep[idv] = idv[near]
    say('  %d chains, %d border vertices kept of %d (%d left where the scan has them: too far)' % (nchain, int(keep.sum()), int((deg > 0).sum()), nfar[0]))
    # faces
    polys, tris = [], []           # polys: (surface index, [loops of vertex ids]) ; tris: (surface index, (m, 3) ids)
    nextra = 0
    nquads = 0
    why = [0, 0, 0]
    retried = [0, 0]
    extra = []                                # the positions of the vertices made inside the light meshes
    by_reg = {}
    for r, c in loops:
        by_reg.setdefault(r, []).append([v for v in (rep[ta_l[h]] for h in c)])
    nreg = reg.max() + 1
    # the loops of each region, as kept vertices (a spur, out and back along one edge, is nothing)
    rloops = {}
    for r, cs in by_reg.items():
        lp = []
        for c in cs:
            q = [c[i] for i in range(len(c)) if c[i] != c[i - 1]]
            i = 0
            while len(q) >= 3 and i < len(q):
                if q[i - 1] == q[(i + 1) % len(q)]:
                    j = (i + 1) % len(q)
                    for d in sorted((i, j), reverse=True): del q[d]
                    i = max(i - 2, 0)
                else:
                    i += 1
            if len(q) >= 3: lp.append(q)
        rloops[r] = lp
    # a knot made by moving the vertices onto their surfaces: those vertices back where the scan has them
    lined = set()                   # the vertices set in a row: not to be put back
    for sweep in range(8):
        undone = 0
        for r, lp in rloops.items():
            si = rsurf[r]
            if si < 0 or S[si].kind != 'plane': continue
            s = S[si]
            u = np.eye(3)[int(np.argmin(np.abs(s.n)))]; u = u - s.n * (u @ s.n); u /= np.linalg.norm(u); w = np.cross(s.n, u)
            for q in lp:
                if len(q) < 4: continue
                qa = np.array(q)
                for i, j in _rb_cross_pairs(np.stack([pos[qa] @ u, pos[qa] @ w], 1)):
                    inner = list(range(i + 1, j + 1)) if j - i <= len(q) - (j - i) else list(range(j + 1, len(q))) + list(range(0, i + 1))
                    if len(inner) > 8: continue
                    back = 0
                    for x in inner:
                        v = q[x]; y = s.proj(V[v:v + 1])[0]
                        if v not in lined and np.linalg.norm(pos[v] - y) > 1e-6: pos[v] = y; back += 1
                    if not back:
                        # still a knot where the scan has them: in a row between the knot's two ends
                        e0, e1 = pos[q[inner[0] - 1]], pos[q[(inner[-1] + 1) % len(q)]]
                        for k, x in enumerate(inner):
                            y = e0 + (e1 - e0) * ((k + 1.0) / (len(inner) + 1.0))
                            lined.add(q[x])
                            if np.linalg.norm(pos[q[x]] - y) > 1e-6: pos[q[x]] = y; back += 1
                    undone += back
        if undone: say('  sweep %d: %d vertices put back' % (sweep, undone))
        if not undone: break
    order_f = np.argsort(reg, kind='stable'); rs = np.searchsorted(reg[order_f], np.arange(nreg + 1))
    fails = 0
    drawn = 0
    rquad, rtris = {}, {}            # the quads of the round parts drawn from their border, and those parts' light meshes
    fell = []                                 # the planes that could not be one polygon, with their loops
    flat = set()                              # the planes' regions made one polygon
    for r in range(nreg):
        si = rsurf[r]
        lp = rloops.get(r, [])
        if si >= 0 and S[si].kind == 'plane' and lp:
            s = S[si]
            u = np.eye(3)[int(np.argmin(np.abs(s.n)))]; u = u - s.n * (u @ s.n); u /= np.linalg.norm(u); w = np.cross(s.n, u)
            # a loop that passes twice by a vertex is two loops that touch there
            cut = []
            stack = [list(q) for q in lp]
            while stack:
                c = stack.pop()
                seen = {}
                for i2, v in enumerate(c):
                    if v in seen:
                        stack.append(c[seen[v]:i2])
                        stack.append(c[i2:] + c[:seen[v]])
                        break
                    seen[v] = i2
                else:
                    if len(c) >= 3: cut.append(c)
            P2s = [np.stack([pos[q] @ u, pos[q] @ w], 1) for q in cut]
            ar = [0.5 * float(np.sum(P2[:, 0] * np.roll(P2[:, 1], -1) - np.roll(P2[:, 0], -1) * P2[:, 1])) for P2 in P2s]
            outers = [k for k, a in enumerate(ar) if a > 0.02]
            holes = {k: [] for k in outers}
            good = bool(outers)
            if not good: why[2] += 1
            for k, a in enumerate(ar):
                if not good or k in holes: continue
                # a hole goes to the smallest outer loop around it
                mid = 0.5 * (P2s[k][0] + P2s[k][1])
                inside = [o for o in outers if _rb_in_loops(mid[None], [dict(uv=P2s[o])])[0]]
                if a > -1e-9 or not inside: good = False; why[2] += 1; break
                holes[min(inside, key=lambda o: ar[o])].append(k)
            blame = None
            if good:
                for k, q in enumerate(cut):
                    if len(q) > 3 and not _rb_simple(P2s[k]):
                        good = False; why[1] += 1
                        blame = [q[x % len(q)] for i, j in _rb_cross_pairs(P2s[k]) for x in (i, i + 1, j, j + 1)]
                        break
            if good:
                why[0] += len(cut) - len(lp)
                for o in outers:
                    polys.append((si, [cut[o]] + [cut[k] for k in holes[o]]))
                flat.add(r)
                continue
            fails += 1
            fell.append((int(si), lp))
            # (the drawn chains at the sides that cross, or all of the region's when it is wrong otherwise: to undo)
            redo[r] = set()
            for v in (blame if blame is not None else [v for q in lp for v in q]):
                redo[r].update(vdrawn.get(int(v), ()))
    # a plane whose drawn border gave no clean polygon: again, the stretches at fault left as the scan has them;
    # and once more if some of the planes are wrong all the same, with what was undone for those drawn after all
    if blamed is None and any(redo.values()):
        say('  %d planes wrong with their drawn borders: again, %d stretches left as the scan has them'
            % (fails, len(set().union(*redo.values()))))
        blamed = {r: np.concatenate([hdrawn[k] for k in ks]) for r, ks in redo.items() if ks}
        return rb_close(M, S, L, reg, tol, cell, err, guides, snap, far, draw, eat, jfar,
                        np.concatenate(list(blamed.values())), blamed, say)
    if isinstance(blamed, dict) and any(r in redo for r in blamed):
        say('  %d of them wrong all the same: once more, their stretches drawn' % sum(r in redo for r in blamed))
        return rb_close(M, S, L, reg, tol, cell, err, guides, snap, far, draw, eat, jfar,
                        np.concatenate([np.zeros(0, np.int64)] + [h for r, h in blamed.items() if r not in redo]), 'last', say)
    for r in range(nreg):
        if r in flat: continue
        si = rsurf[r]
        lp = rloops.get(r, [])
        # a light mesh. First the way that gives the best faces; if what comes out is not a clean
        # sheet hung on the region's border (an edge with three faces, a fold), a safer way
        fr = order_f[rs[r]:rs[r + 1]]
        T = F[fr]
        if si >= 0 and S[si].kind == "cyl":
            # a round part: its faces from its border alone, when the border makes a clean polygon round it
            made = _rb_round_mesh(S[si], lp, pos, base=nv + nextra)
            if made is not None and _rb_sheet(made[0], made[1], lp):
                if len(made[2]):
                    extra.append(made[2])
                    nextra += len(made[2])
                for q in made[0]:
                    rquad[len(polys)] = drawn
                    polys.append((si, [q]))
                nquads += len(made[0])
                if len(made[1]):
                    rtris[drawn] = len(tris)
                    tris.append((si, made[1]))
                drawn += 1
                continue
            retried[0] += 1
        ways = [("cells", cell)]
        for wi, (way, size) in enumerate(ways):
            quads, T2, pts, folded = _rb_light(V, T, pos, rep, deg, S[si] if si >= 0 else None, way, size, err,
                                               nv + nextra, rings.get(int(si), ()), lp)
            clean = _rb_sheet(quads, T2, lp)
            if clean:
                break
        retried[1] += int(not clean)
        if len(pts):
            extra.append(pts)
            nextra += len(pts)
        for q in quads:
            polys.append((si, [q]))
        nquads += len(quads)
        if len(T2):
            tris.append((si, T2))
    X = np.vstack([pos] + extra) if extra else pos
    polys, tris, back = _rb_demote(polys, tris, rquad, rtris)
    if back:
        say('  %d quads of round parts on an edge that another part has too, back to triangles' % back)
    X, tris, cut = _rb_mend(X, polys, tris)
    if cut:
        say('  %d edges that two parts had in common, cut in two' % cut)
    polys = [(si, [list(q) for q in lp]) for si, lp in polys]
    X, parted = _rb_unpinch(X, polys, tris)
    if parted:
        say('  %d vertices where two fans touched by a point, parted' % parted)
    polys, tris, crumbs = _rb_crumbs(X, polys, tris)
    if crumbs:
        say('  %d flat pieces left alone by that, taken away' % crumbs)
    say('  planes: %d loops cut where they touched themselves; fell back: %d sides crossing, %d loops wrong way' % tuple(why))
    say('  %d round parts drawn from their border, %d not; %d light meshes still not clean' % (drawn, retried[0], retried[1]))
    say('  %d polygons (%d quads on rounds), %d light meshes with %d triangles; %d planes fell back' % (len(polys), nquads, len(tris), sum(len(t) for _, t in tris), fails))
    # only the points that a face uses
    used = np.zeros(len(X), bool)
    for _, lp in polys:
        for q in lp:
            used[q] = True
    for _, T in tris:
        used[T.reshape(-1)] = True
    num = np.cumsum(used) - 1
    polys = [(si, [num[q].tolist() for q in lp]) for si, lp in polys]
    tris = [(si, num[T]) for si, T in tris]
    fell = [(si, [num[np.asarray(q)].tolist() for q in lp]) for si, lp in fell]
    ids = np.nonzero(used)[0]
    X = X[used]
    apart = _rb_apart(X, np.where((ids < nv)[:, None], V[np.minimum(ids, nv - 1)], np.nan))
    if apart:
        say('  %d vertices that stood at the place of another, moved apart' % apart)
    return dict(X=X, polys=polys, tris=tris, unclean=retried[1], fell=fell)

def _rb_face_edges(polys, tris):
    """Every side of every face: its two ends (in the face's way), and the
    light mesh it belongs to (-1 for a polygon) with its place there."""
    A, B, G, H = [], [], [], []
    for _, lp in polys:
        for q in lp:
            q = np.asarray(q, np.int64)
            A.append(q)
            B.append(np.roll(q, -1))
            G.append(np.full(len(q), -1, np.int64))
            H.append(np.zeros(len(q), np.int64))
    for g, (_, T) in enumerate(tris):
        T = np.asarray(T, np.int64)
        A.append(T.reshape(-1))
        B.append(T[:, [1, 2, 0]].reshape(-1))
        G.append(np.full(3 * len(T), g, np.int64))
        H.append(np.arange(3 * len(T), dtype=np.int64))
    if not A:
        z = np.zeros(0, np.int64)
        return z, z, z, z
    return np.concatenate(A), np.concatenate(B), np.concatenate(G), np.concatenate(H)


def _rb_demote(polys, tris, rquad, rtris):
    """A round part drawn from its border may cross, between two vertices of
    that border, along an edge that another part has too. Its quads on such
    an edge go back to two triangles in the part's own light mesh, where
    _rb_mend can cut the edge. rquad: polygon index -> its part; rtris: part
    -> its light mesh (index in tris). Returns the polygons, the light
    meshes and how many quads went back."""
    if not rquad:
        return polys, tris, 0
    A, B, _, _ = _rb_face_edges(polys, tris)
    N = np.int64(max(int(A.max()), int(B.max())) + 1)
    uk, cnt = np.unique(np.minimum(A, B) * N + np.maximum(A, B), return_counts=True)
    over = set(uk[cnt > 2].tolist())
    if not over:
        return polys, tris, 0
    tris = list(tris)
    gone = set()
    for pi, part in rquad.items():
        q = [int(v) for v in polys[pi][1][0]]
        if not any(int(min(a, b) * N + max(a, b)) in over for a, b in zip(q, q[1:] + q[:1])):
            continue
        two = np.array([[q[0], q[k_], q[k_ + 1]] for k_ in range(1, len(q) - 1)], np.int64)
        g = rtris.get(part)
        if g is None:
            rtris[part] = len(tris)
            tris.append((polys[pi][0], two))
        else:
            tris[g] = (tris[g][0], np.vstack([np.asarray(tris[g][1], np.int64), two]))
        gone.add(pi)
    return [p for i, p in enumerate(polys) if i not in gone], tris, len(gone)


def _rb_mend(X, polys, tris):
    """An edge that more than two faces use, once every part is a clean
    sheet: a light mesh crosses, between two vertices of its border, along an
    edge that another part has too. That inner edge of the light mesh is cut
    in two by a new point. Returns the points, the light meshes and how many
    edges were cut."""
    tris = [(si, np.asarray(T, np.int64).copy()) for si, T in tris]
    cut = 0
    for _ in range(12):
        A, B, G, H = _rb_face_edges(polys, tris)
        N = np.int64(len(X) + 1)
        key = np.minimum(A, B) * N + np.maximum(A, B)
        uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
        many = np.nonzero(cnt[inv] > 2)[0]
        if not len(many):
            break
        # per edge and light mesh: an inner edge there when that mesh has it twice
        o = many[np.lexsort((G[many], inv[many]))]
        e, g = inv[o], G[o]
        st = np.r_[0, np.nonzero((np.diff(e) != 0) | (np.diff(g) != 0))[0] + 1, len(o)]
        todo = {}
        left = {}
        for a, b in zip(st[:-1].tolist(), st[1:].tolist()):
            ee = int(e[a])
            if g[a] >= 0 and b - a == 2:
                todo.setdefault(ee, []).append((int(g[a]), int(H[o[a]]), int(H[o[a + 1]])))
            else:
                left[ee] = left.get(ee, 0) + b - a
        new = []
        used = set()
        for ee, lst in todo.items():
            if not left.get(ee, 0):
                lst = lst[1:]               # nobody else has it: one of the meshes keeps it
            for nth, (gi, h1, h2) in enumerate(lst):
                if (gi, h1 // 3) in used or (gi, h2 // 3) in used:
                    continue                # one cut per triangle and per turn
                used.update(((gi, h1 // 3), (gi, h2 // 3)))
                T = tris[gi][1]
                m = len(X) + len(new)
                a, b = int(T[h1 // 3, h1 % 3]), int(T[h1 // 3, (h1 % 3 + 1) % 3])
                x, y = int(T[h1 // 3, (h1 % 3 + 2) % 3]), int(T[h2 // 3, (h2 % 3 + 2) % 3])
                if int(T[h2 // 3, h2 % 3]) != b:
                    continue                # the two triangles run the same way: not a sheet's inner edge
                w = 0.5 + 0.1 * ((nth + 1) // 2) * (1 - 2 * (nth % 2))      # never two new points at one place
                lo_, hi_ = (a, b) if a < b else (b, a)
                new.append(X[lo_] * (1.0 - w) + X[hi_] * w)
                T[h1 // 3] = (a, m, x)
                T[h2 // 3] = (b, m, y)
                tris[gi] = (tris[gi][0], np.vstack([T, [[m, b, x], [m, a, y]]]))
                cut += 1
        if not new:
            break
        X = np.vstack([X, np.array(new)])
    return X, tris, cut


def rb_open_edges(res):
    """The edges that are not between exactly two faces running opposite
    ways along them: the holes left, and the places where more than two
    faces meet. Returns those edges and the number of edges."""
    A, B, _, _ = _rb_face_edges(res["polys"], res["tris"])
    if not len(A):
        return np.zeros((0, 2), np.int64), 0
    N = np.int64(max(int(A.max()), int(B.max())) + 1)
    key = np.minimum(A, B) * N + np.maximum(A, B)
    uk, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    fwd = np.bincount(inv, (A < B).astype(float), minlength=len(uk))
    bad = (cnt != 2) | (fwd != 1)
    return np.stack([uk[bad] // N, uk[bad] % N], 1), len(uk)


def rb_pinched(res):
    """The vertices where the faces around do not make one turn (two fans
    that touch by a point only)."""
    link = {}
    for _, lp in res["polys"]:
        for q in lp:
            q = [int(v) for v in q]
            for i in range(len(q)):
                link.setdefault(q[i], []).append((q[i - 1], q[(i + 1) % len(q)]))
    for _, T in res["tris"]:
        for a, b, c in np.asarray(T).tolist():
            link.setdefault(a, []).append((c, b))
            link.setdefault(b, []).append((a, c))
            link.setdefault(c, []).append((b, a))
    bad = []
    for v, cs in link.items():
        nb = {}
        for p, q in cs:
            nb.setdefault(p, []).append(q)
            nb.setdefault(q, []).append(p)
        seen = {cs[0][0]}
        stack = [cs[0][0]]
        while stack:
            for w in nb[stack.pop()]:
                if w not in seen:
                    seen.add(w)
                    stack.append(w)
        if len(seen) < len(nb):
            bad.append(v)
    return np.array(sorted(bad), np.int64)


def _rb_unpinch(X, polys, tris):
    """A vertex where two fans of faces touch by a point only: every fan but
    the main one (the one where the most parts meet) gets a vertex of its
    own, set halfway to the middle of its neighbours. Returns the points and
    how many vertices were parted."""
    bad = set(rb_pinched(dict(polys=polys, tris=tris)).tolist())
    if not bad:
        return X, 0
    at = {}
    for n, (_, lp) in enumerate(polys):
        for li, q in enumerate(lp):
            for i in range(len(q)):
                if int(q[i]) in bad:
                    at.setdefault(int(q[i]), []).append((0, n, li, i, int(q[i - 1]), int(q[(i + 1) % len(q)])))
    for n, (_, T) in enumerate(tris):
        rows, cols = np.nonzero(np.isin(T, list(bad)))
        for r, c in zip(rows.tolist(), cols.tolist()):
            at.setdefault(int(T[r, c]), []).append((1, n, r, c, int(T[r, (c + 2) % 3]), int(T[r, (c + 1) % 3])))
    new = []
    for v, cs in at.items():
        nb = {}
        for k, c in enumerate(cs):
            nb.setdefault(c[4], []).append(k)
            nb.setdefault(c[5], []).append(k)
        fan = [-1] * len(cs)
        fans = []
        for k in range(len(cs)):
            if fan[k] >= 0:
                continue
            fan[k] = len(fans)
            stack, mine = [k], []
            while stack:
                j = stack.pop()
                mine.append(j)
                for w in cs[j][4:6]:
                    for i in nb[w]:
                        if fan[i] < 0:
                            fan[i] = len(fans)
                            stack.append(i)
            fans.append(mine)
        main = max(range(len(fans)), key=lambda f: (len({cs[j][:2] for j in fans[f]}), len(fans[f])))
        for f, mine in enumerate(fans):
            if f == main:
                continue
            m = len(X) + len(new)
            around = sorted({w for j in mine for w in cs[j][4:6]})
            new.append(0.5 * (X[v] + X[around].mean(0)))
            for j in mine:
                kind, n, i1, i2 = cs[j][:4]
                if kind:
                    tris[n][1][i1, i2] = m
                else:
                    polys[n][1][i1][i2] = m
    if not new:
        return X, 0
    return np.vstack([X, np.array(new)]), len(new)


def _rb_crumbs(X, polys, tris, small=0.5):
    """The pieces that hold together by their vertices: all but the largest
    go when they enclose next to nothing (a flat pillow left where a small
    part was swallowed by what is around it). Returns the polygons, the
    light meshes and how many pieces went."""
    par = list(range(len(X)))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    for _, lp in polys:
        r = find(int(lp[0][0]))
        for q in lp:
            for v in q:
                par[find(int(v))] = r
    for _, T in tris:
        for a, b, c in np.asarray(T).tolist():
            r = find(a)
            par[find(b)] = r
            par[find(c)] = r
    root = np.array([find(v) for v in range(len(X))])
    vol = {}
    cnt = {}
    for _, lp in polys:
        r = int(root[int(lp[0][0])])
        cnt[r] = cnt.get(r, 0) + 1
        for q in lp:                              # a hole runs the other way: its fan takes away
            P = X[np.asarray(q)]
            vol[r] = vol.get(r, 0.0) + float((np.cross(P[1:-1], P[2:]) @ P[0]).sum()) / 6.0
    for _, T in tris:
        T = np.asarray(T)
        r = root[T[:, 0]]
        v6 = np.einsum("ij,ij->i", X[T[:, 0]], np.cross(X[T[:, 1]], X[T[:, 2]])) / 6.0
        for k in np.unique(r).tolist():
            vol[k] = vol.get(k, 0.0) + float(v6[r == k].sum())
            cnt[k] = cnt.get(k, 0) + int((r == k).sum())
    if len(cnt) < 2:
        return polys, tris, 0
    main = max(cnt, key=lambda k: cnt[k])
    gone = {k for k in cnt if k != main and abs(vol.get(k, 0.0)) < small}
    if not gone:
        return polys, tris, 0
    polys = [(si, lp) for si, lp in polys if int(root[int(lp[0][0])]) not in gone]
    out = []
    for si, T in tris:
        T = np.asarray(T)
        T = T[~np.isin(root[T[:, 0]], list(gone))]
        if len(T):
            out.append((si, T))
    return polys, out, len(gone)


def _rb_apart(X, back, eps=0.01):
    """Two vertices at one place (two corners brought onto the same meeting
    point of their surfaces) would be welded in the scene, and the faces
    around them tied in a knot: the second goes back where the scan has it
    (`back`; or a hair aside, for a point that is not the scan's: nan
    there). X is changed in place. Returns how many were moved."""
    moved = 0
    rnd = np.random.RandomState(3)
    for _ in range(4):
        d = rnd.randn(3)
        d /= np.linalg.norm(d)
        t = X @ d
        o = np.argsort(t)
        ts = t[o]
        hit = []
        for k in range(1, 64):
            if k >= len(o):
                break
            near = np.nonzero(ts[k:] - ts[:-k] < eps)[0]
            if not len(near):
                break
            a, b = o[near], o[near + k]
            close = np.linalg.norm(X[a] - X[b], axis=1) < eps
            hit += list(zip(a[close].tolist(), b[close].tolist()))
        if not hit:
            break
        for a, b in hit:
            b = max(a, b)
            if np.isfinite(back[b, 0]) and np.linalg.norm(back[b] - X[b]) > eps:
                X[b] = back[b]
            else:
                X[b] = X[b] + rnd.randn(3) * 2.0 * eps
            moved += 1
    return moved


def rb_guides(planes, outs):
    """Per plane with a drawn outline, that outline as segments in the plane (see rb_close)."""
    guides = {}
    for k, (pl, loops) in enumerate(zip(planes, outs)):
        if not loops:
            continue
        u, v = _rb_basis(pl["n"])
        A = np.vstack([lp["uv"] for lp in loops])
        D = np.vstack([np.roll(lp["uv"], -1, axis=0) for lp in loops]) - A
        guides[k] = dict(u=u, v=v, o=pl["o"], n=pl["n"], A=A, D=D, L=np.maximum((D * D).sum(1), 1e-12))
    return guides


def rb_closed(M, planes, outs, walls, edges, lab, cyl, segments=RB_SEGMENTS, say=None):
    """The reconstruction as one closed object. Every face of the scan goes
    to a surface (a plane, a round wall, a form bevel's round) or to none;
    the connected regions of that partition share their borders, cleaned
    once for both sides: a straight line where two planes meet, the drawn
    outline where a plane ends on nothing, the steps of a round surface
    along its rings. A plane's region is one n-gon (with its holes), a round
    one quads on its grid, what is on no surface a light mesh hung on the
    same borders. Returns the points, the polygons and triangles (each with
    its surface's index, -1 for none), the surfaces' kinds and the edges
    left open (none when the scan itself is closed)."""
    S = rb_surfaces(planes, walls, edges, segments)
    L = rb_label(M, planes, outs, S, lab, cyl, say=say)
    L, S = rb_facets(M, L, S, say=say)
    L, S = rb_rounds(M, L, S, say=say)
    L = rb_settle(M, L, S, say=say)
    L = rb_thin(M, L, S, say=say)
    L, reg = rb_regions(M, L, say=say)
    res = rb_close(M, S, L, reg, guides=rb_guides(planes, outs), say=say)
    res["kinds"] = [(s.kind, s.src, bool(getattr(s, "tilted", False))) for s in S]
    res["open"], res["edges"] = rb_open_edges(res)
    res["pinched"] = rb_pinched(res)
    res["on_surface"] = float(M.A[L >= 0].sum() / M.A.sum())
    return res


def rb_test_box(size=(40.0, 20.0, 24.0), r_side=6.0, r_cap=1.0, step=0.5):
    """A box (mm, base on the ground) as a scan would give it: its 4 upright
    edges rounded r_side, its top and bottom edges r_cap; a closed mesh of
    triangles about `step` apart. Vertices, triangles."""
    hx, hy, hz = size[0] / 2.0, size[1] / 2.0, size[2] / 2.0
    # a cube cut in a grid, its points pushed onto the rounded box
    nx, ny, nz = (max(int(round(2 * h / step)), 2) for h in (hx, hy, hz))
    pts, tris = [], []
    def face(o, a, b, na, nb):
        base = len(pts)
        for j in range(nb + 1):
            for i in range(na + 1):
                pts.append(o + a * (i / float(na)) + b * (j / float(nb)))
        for j in range(nb):
            for i in range(na):
                p = base + j * (na + 1) + i
                q = p + na + 1
                tris.extend([(p, p + 1, q + 1), (p, q + 1, q)])
    X, Y, Z = np.eye(3)
    c = np.array([-hx, -hy, -hz])
    face(c, Y * 2 * hy, X * 2 * hx, ny, nx)                      # -Z
    face(c + Z * 2 * hz, X * 2 * hx, Y * 2 * hy, nx, ny)         # +Z
    face(c, Z * 2 * hz, Y * 2 * hy, nz, ny)                      # -X
    face(c + X * 2 * hx, Y * 2 * hy, Z * 2 * hz, ny, nz)         # +X
    face(c, X * 2 * hx, Z * 2 * hz, nx, nz)                      # -Y
    face(c + Y * 2 * hy, Z * 2 * hz, X * 2 * hx, nz, nx)         # +Y
    P = np.array(pts)
    key = np.round(P / (step * 0.01)).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    inv = inv.reshape(-1)
    P = P[first]
    T = inv[np.array(tris)]
    T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])]

    def sdf(p):
        # the rounded rectangle (x, z), then its edge with the caps rounded
        qx, qz = np.abs(p[:, 0]) - (hx - r_side), np.abs(p[:, 2]) - (hz - r_side)
        d2 = np.hypot(np.maximum(qx, 0), np.maximum(qz, 0)) + np.minimum(np.maximum(qx, qz), 0) - r_side
        dy = np.abs(p[:, 1]) - hy
        a, b = d2 + r_cap, dy + r_cap
        return np.hypot(np.maximum(a, 0), np.maximum(b, 0)) + np.minimum(np.maximum(a, b), 0) - r_cap
    e = 1e-4
    for _ in range(12):
        d = sdf(P)
        g = np.stack([(sdf(P + np.eye(3)[k] * e) - sdf(P - np.eye(3)[k] * e)) / (2 * e) for k in range(3)], 1)
        g /= np.maximum(np.linalg.norm(g, axis=1), 1e-12)[:, None]
        P = P - g * d[:, None]
    P[:, 1] += hy
    return P, T


def rb_test_part(step=0.5):
    """A part (mm) for the second pass, as a scan would give it: a block
    40 x 20 x 24 with one upright edge cut at 45 degrees (a tilted plane, 8 mm
    each way), sharp edges, and a round boss (radius 5, 8 high) standing on
    its top. Two shells, each a mesh of triangles about `step` apart.
    Vertices, triangles."""
    pts, tris = [], []

    def shell(loop, a, lo, hi, bottom=True):
        # the loop (in the plane square to the axis a, counter-clockwise round it) from lo to hi
        k = len(loop)
        nz = max(int(round((hi - lo) / step)), 2)
        base = len(pts)
        for j in range(nz + 1):
            for q in loop:
                pts.append(q + a * (lo + (hi - lo) * j / float(nz)))
        for j in range(nz):
            for i in range(k):
                p0, p1 = base + j * k + i, base + j * k + (i + 1) % k
                tris.extend([(p0, p1, p1 + k), (p0, p1 + k, p0 + k)])
        c = loop.mean(0)
        rings = max(int(round(np.linalg.norm(loop - c, axis=1).min() / step)), 2)
        for end, h, flip in ((0, lo, True), (nz, hi, False)):
            if end == 0 and not bottom:
                continue
            prev = [base + end * k + i for i in range(k)]
            for r_ in range(1, rings):
                cur = list(range(len(pts), len(pts) + k))
                for q in loop:
                    pts.append(c + (q - c) * (1.0 - r_ / float(rings)) + a * h)
                for i in range(k):
                    i1 = (i + 1) % k
                    for t in ((prev[i], prev[i1], cur[i1]), (prev[i], cur[i1], cur[i])):
                        tris.append(t[::-1] if flip else t)
                prev = cur
            top = len(pts)
            pts.append(c + a * h)
            for i in range(k):
                t = (prev[i], prev[(i + 1) % k], top)
                tris.append(t[::-1] if flip else t)

    def dense(corners):
        out = []
        for i in range(len(corners)):
            p0, p1 = corners[i], corners[(i + 1) % len(corners)]
            n = max(int(round(np.linalg.norm(p1 - p0) / step)), 1)
            out += [p0 + (p1 - p0) * (j / float(n)) for j in range(n)]
        return np.array(out)
    X, Y, Z = np.eye(3)
    block = dense([np.array(q, float) for q in ((-20, 0, 0), (20, 0, 0), (20, 20, 0), (-12, 20, 0), (-20, 12, 0))])
    shell(block, Z, -12.0, 12.0)
    n = int(round(2 * np.pi * 5.0 / step))
    t = 2 * np.pi * np.arange(n) / n
    boss = np.array([6.0, 0, 0]) + 5.0 * (np.cos(t)[:, None] * Z + np.sin(t)[:, None] * X)
    shell(boss, Y, 20.0, 28.0, bottom=False)
    return np.array(pts), np.array(tris)


# ------------------------------------------------------------- in Maya
REBUILD_GROUP = "Forme_Rebuild"
REBUILD_PLANE_MAT = "Forme_RebuildPlane_MAT"
REBUILD_BEVEL_MAT = "Forme_RebuildBevel_MAT"
REBUILD_ROUND_MAT = "Forme_RebuildRound_MAT"
REBUILD_FREE_MAT = "Forme_RebuildFree_MAT"
REBUILD_DATA = "formeHoldEdges"
REBUILD_SOURCE = "formeRebuildSource"
REBUILD_RED_SET = "formeRebuildMissing"


def rebuild_source():
    """The mesh read: the selected one, else the scan (Import Scan's)."""
    sel = cmds.ls(selection=True, long=True, dag=True, type="mesh", noIntermediate=True) or []
    if not sel and cmds.objExists(SCAN_GROUP):
        sel = [m for m in cmds.listRelatives(SCAN_GROUP, allDescendents=True, type="mesh", fullPath=True) or []
               if not cmds.getAttr(m + ".intermediateObject")]
    sel = [m for m in sel if not m.startswith("|" + REBUILD_GROUP)]
    if not sel:
        return None
    return max(sel, key=lambda m: cmds.polyEvaluate(m, face=True))


def _rb_arrays(shape):
    """The mesh's points (world, mm) and triangles."""
    sel = om.MSelectionList()
    sel.add(shape)
    fn = om.MFnMesh(sel.getDagPath(0))
    V = _np3(fn.getPoints(om.MSpace.kWorld)) * MM
    _, ids = fn.getTriangles()
    F = np.fromiter(ids, dtype=np.int64, count=len(ids)).reshape(-1, 3)
    return V, F


def _rb_scene(p):
    return (_ui(float(p[0]) / MM), _ui(float(p[1]) / MM), _ui(float(p[2]) / MM))


def _rb_inside(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def rb_faces(loops):
    """A plane's loops as faces: each outside loop with the holes inside it."""
    outs = [lp for lp in loops if not lp["hole"]]
    holes = [lp for lp in loops if lp["hole"]]
    faces = [[o] for o in outs]
    for h in holes:
        for f in faces:
            if _rb_inside(h["uv"][0], f[0]["uv"]):
                f.append(h)
                break
    return faces


def _rb_facet(face, name, normal=None):
    """One n-gon (with its holes) as a mesh, facing `normal`."""
    pts = [_rb_scene(p) for p in face[0]["pts"]]
    for h in face[1:]:
        pts += [()] + [_rb_scene(p) for p in h["pts"]]
    node = cmds.polyCreateFacet(point=pts, name=name, ch=False)[0]
    if normal is not None:
        got = [float(v) for v in cmds.polyInfo(node + ".f[0]", faceNormals=True)[0].split(":")[1].split()]
        if np.dot(got, normal) < 0:
            cmds.polyNormal(node, normalMode=0, userNormalMode=0, ch=False)
    return node


def _rb_build_closed(top, closed, planes, say):
    """The closed object in the scene, from rb_closed: the planes' n-gons
    (those with holes through polyCreateFacet), the quads and triangles of
    the rest, united then welded where they share a point. Returns the node,
    its faces, the border edges left (0 = closed), the n-gons that failed and
    the edges and vertices where more than one sheet meets (non-manifold)."""
    X, kinds = closed["X"], closed["kinds"]
    mats = {"plane": (REBUILD_PLANE_MAT, (0.86, 0.86, 0.84)), "wall": (REBUILD_ROUND_MAT, (0.62, 0.45, 1.0)),
            "bevel": (REBUILD_BEVEL_MAT, (0.22, 0.52, 1.0)), "free": (REBUILD_FREE_MAT, (0.93, 0.6, 0.32))}
    nodes, failed = [], 0
    rest = {}
    for si, loops in closed["polys"]:
        src = kinds[si][1] if si >= 0 else "free"
        if len(loops) > 1:
            try:
                node = _rb_facet([dict(pts=X[np.asarray(q)]) for q in loops], "RebuildClosedFace#", planes[si]["n"])
                cmds.sets(node, edit=True, forceElement=_standard_material(mats[src][0], mats[src][1], 0.0))
                nodes.append(node)
            except Exception as e:
                failed += 1
                say("closed: an n-gon of plane %d: %s" % (si, e))
        else:
            rest.setdefault(src, []).append(list(loops[0]))
    for si, T in closed["tris"]:
        rest.setdefault(kinds[si][1] if si >= 0 else "free", []).extend(T.tolist())
    for src, faces in rest.items():
        ids = np.unique(np.concatenate([np.asarray(f) for f in faces]))
        at = {int(v): i for i, v in enumerate(ids)}
        pts = om.MPointArray([om.MPoint(*[_internal(c) for c in _rb_scene(X[v])]) for v in ids])
        counts = [len(f) for f in faces]
        conn = [at[int(v)] for f in faces for v in f]
        tr = om.MFnMesh().create(pts, counts, conn)
        node = cmds.rename(om.MFnDagNode(tr).fullPathName(), "RebuildClosed_%s" % src)
        cmds.sets(node, edit=True, forceElement=_standard_material(mats[src][0], mats[src][1], 0.0))
        nodes.append(node)
    if not nodes:
        return None, 0, 0, failed, 0
    if len(nodes) > 1:
        node = cmds.polyUnite(nodes, name="Rebuild_Closed", ch=False, mergeUVSets=True)[0]
    else:
        node = cmds.rename(nodes[0], "Rebuild_Closed")
    cmds.polyMergeVertex(node, distance=_ui(0.002 / MM), ch=False)
    try:
        cmds.polySoftEdge(node, angle=30, ch=False)
    except Exception:
        pass
    node = cmds.parent(node, top)[0]
    node = top + "|" + node.split("|")[-1]
    sel = om.MSelectionList()
    sel.add(node)
    it = om.MItMeshEdge(sel.getDagPath(0))
    border = 0
    while not it.isDone():
        if it.onBoundary():
            border += 1
        it.next()
    odd = 0
    try:
        for flag in ("nonManifoldEdges", "nonManifoldVertices"):
            got = cmds.polyInfo(node, **{flag: True}) or []
            odd += len(cmds.ls(got, flatten=True) or [])
    except Exception:
        odd = -1
    return node, int(cmds.polyEvaluate(node, face=True)), border, failed, odd


def rebuild_scan(shape=None, tol=RB_PLANE_TOL, hold_r=RB_HOLD_R, segments=RB_SEGMENTS, simplify=RB_SIMPLIFY,
                 min_area=RB_MIN_PLANE, detail=RB_DETAIL, log=None):
    """Reads the mesh (the scan by default) and builds its reconstruction
    (see rb_read): the planes as n-gons (white), the holding bevels as green
    edges kept for a bevel later (their lines are stored on the group), the
    form bevels as strips of `segments` rows (blue), the round walls as tubes
    (violet). Returns counts and the time it took."""
    import json
    import time
    say = log or (lambda *_: None)
    shape = shape or rebuild_source()
    if shape is None:
        raise RuntimeError("Import the scan or select a mesh first")
    if np is None:
        raise RuntimeError("Needs numpy")
    t0 = time.time()
    say("Reading %s" % shape.split("|")[-1])
    V, F = _rb_arrays(shape)
    got = rb_read(V, F, tol, hold_r, segments, simplify, min_area, detail, say=say)
    planes, edges, outs, walls = got["planes"], got["edges"], got["outs"], got["walls"]
    forms, holds, strips, rims, spread = got["forms"], got["holds"], got["strips"], got["rims"], got["spread"]
    steps = got["steps"]
    read = time.time() - t0
    say("Building...")
    cmds.undoInfo(openChunk=True, chunkName="Forme Rebuild")
    try:
        rebuild_clear()
        top = cmds.group(empty=True, name=REBUILD_GROUP, world=True)
        # 1. the planes: one n-gon each (its holes in it)
        facets = []
        for k, loops in enumerate(outs):
            for face in rb_faces(loops):
                try:
                    facets.append(_rb_facet(face, "RebuildPlane%d_" % k, planes[k]["n"]))
                except Exception as e:
                    say("plane %d: %s" % (k, e))
        n_faces = len(facets)
        if len(facets) > 1:
            planes_node = cmds.polyUnite(facets, name="Rebuild_Planes", ch=False, mergeUVSets=True)[0]
        elif facets:
            planes_node = cmds.rename(facets[0], "Rebuild_Planes")
        else:
            planes_node = None
        if planes_node:
            cmds.parent(planes_node, top)
            cmds.sets(planes_node, edit=True,
                      forceElement=_standard_material(REBUILD_PLANE_MAT, (0.86, 0.86, 0.84), 0.0))
        # 2. the holding bevels: green edges, kept (lines in the group's data)
        hold_grp = cmds.group(empty=True, name="Rebuild_HoldEdges", parent=top)
        data = []
        for e in holds:
            p0 = e["p"] + e["d"] * (e["lo"] - e["p"] @ e["d"])
            p1 = e["p"] + e["d"] * (e["hi"] - e["p"] @ e["d"])
            a, b = _rb_scene(p0), _rb_scene(p1)
            c = cmds.curve(degree=1, point=[a, b], name="HoldEdge#")
            sh = cmds.listRelatives(c, shapes=True, fullPath=True)[0]
            cmds.setAttr(sh + ".overrideEnabled", 1)
            cmds.setAttr(sh + ".overrideRGBColors", 1)
            cmds.setAttr(sh + ".overrideColorRGB", 0.25, 0.92, 0.35)
            if cmds.attributeQuery("lineWidth", node=sh, exists=True):
                cmds.setAttr(sh + ".lineWidth", 3.0)
            cmds.parent(c, hold_grp)
            data.append(dict(a=a, b=b, radius_mm=round(e["r"], 2), convex=e["convex"]))
        for R in rims:
            # a form bevel's rim on its cap: a holding edge too, round the corner
            c = cmds.curve(degree=1, point=[_rb_scene(p) for p in R], name="HoldRim#")
            sh = cmds.listRelatives(c, shapes=True, fullPath=True)[0]
            cmds.setAttr(sh + ".overrideEnabled", 1)
            cmds.setAttr(sh + ".overrideRGBColors", 1)
            cmds.setAttr(sh + ".overrideColorRGB", 0.25, 0.92, 0.35)
            if cmds.attributeQuery("lineWidth", node=sh, exists=True):
                cmds.setAttr(sh + ".lineWidth", 3.0)
            cmds.parent(c, hold_grp)
            data.append(dict(points=[_rb_scene(p) for p in R], radius_mm=None, rim=True))
        cmds.addAttr(top, longName=REBUILD_DATA, dataType="string")
        cmds.setAttr(top + "." + REBUILD_DATA, json.dumps(data), type="string")
        # 3. the form bevels: strips of `segments` rows, as Maya's Bevel
        if strips:
            pts, counts, conn = om.MPointArray(), [], []
            for e, S in zip(forms, strips):
                out = planes[e["a"]]["n"] + planes[e["b"]]["n"]
                q = np.cross(S[1][0] - S[0][0], S[0][1] - S[0][0])
                flip = q @ out < 0
                base = len(pts)
                for row in S:
                    for p in row:
                        pts.append(om.MPoint(*[_internal(c) for c in _rb_scene(p)]))
                for i in range(len(S) - 1):
                    a, b, c, d = base + 2 * i, base + 2 * i + 2, base + 2 * i + 3, base + 2 * i + 1
                    counts.append(4)
                    conn += [a, d, c, b] if flip else [a, b, c, d]
            tr = om.MFnMesh().create(pts, counts, conn)
            node = cmds.rename(om.MFnDagNode(tr).fullPathName(), "Rebuild_FormBevels")
            cmds.parent(node, top)
            node = top + "|" + node.split("|")[-1]
            cmds.sets(node, edit=True,
                      forceElement=_standard_material(REBUILD_BEVEL_MAT, (0.22, 0.52, 1.0), 0.0))
        # 4. the round walls: tubes, one span long, on the steps of the planes' circles
        if walls:
            pts, counts, conn = om.MPointArray(), [], []
            for c in walls:
                P, quads = rb_cyl_mesh(c)
                base = len(pts)
                for q in P:
                    pts.append(om.MPoint(*[_internal(x) for x in _rb_scene(q)]))
                for q in quads:
                    counts.append(4)
                    conn += [base + i for i in q]
            tr = om.MFnMesh().create(pts, counts, conn)
            node = cmds.rename(om.MFnDagNode(tr).fullPathName(), "Rebuild_Cylinders")
            cmds.parent(node, top)
            node = top + "|" + node.split("|")[-1]
            cmds.sets(node, edit=True,
                      forceElement=_standard_material(REBUILD_ROUND_MAT, (0.62, 0.45, 1.0), 0.0))
        # 5. the walls of the steps: quads from a face's side down to the face below
        if steps:
            pts, counts, conn = om.MPointArray(), [], []
            for w in steps:
                P, quads = rb_step_mesh(w, planes)
                base = len(pts)
                for q in P:
                    pts.append(om.MPoint(*[_internal(x) for x in _rb_scene(q)]))
                for q in quads:
                    counts.append(4)
                    conn += [base + i for i in q]
            tr = om.MFnMesh().create(pts, counts, conn)
            node = cmds.rename(om.MFnDagNode(tr).fullPathName(), "Rebuild_Walls")
            cmds.parent(node, top)
            node = top + "|" + node.split("|")[-1]
            cmds.sets(node, edit=True,
                      forceElement=_standard_material(REBUILD_PLANE_MAT, (0.86, 0.86, 0.84), 0.0))
        # 6. the closed object: all of it in one, shown first (the blocks above stay, hidden)
        closed_node, closed_faces, border, closed_failed, odd = None, 0, -1, 0, 0
        if got.get("closed"):
            say("Closing...")
            closed_node, closed_faces, border, closed_failed, odd = _rb_build_closed(top, got["closed"], planes, say)
            if closed_node:
                for name in ("Rebuild_Planes", "Rebuild_Walls", "Rebuild_FormBevels", "Rebuild_Cylinders"):
                    if cmds.objExists(top + "|" + name):
                        cmds.setAttr(top + "|" + name + ".visibility", 0)
        # 7. what is left out of the scan, kept on it as a colour set (shown on demand)
        cmds.addAttr(top, longName=REBUILD_SOURCE, dataType="string")
        cmds.setAttr(top + "." + REBUILD_SOURCE, shape, type="string")
        red = False
        try:
            red = _rb_paint_missing(shape, F, got["ok"])
        except Exception as e:
            say("missing parts not painted: %s" % e)
        cmds.select(clear=True)
    finally:
        cmds.undoInfo(closeChunk=True)
    took = time.time() - t0
    res = dict(planes=len(planes), faces=n_faces, hold=len(holds), form=len(forms), rims=len(rims),
               unsure=sum(e["kind"] == "unsure" for e in edges), read_seconds=round(read, 1),
               tilted=sum(bool(p_.get("tilted")) for p_ in planes), cylinders=len(walls),
               walls=len(steps), red=bool(red), closed=bool(closed_node), closed_faces=closed_faces,
               closed_triangles=(sum(len(t) for _, t in got["closed"]["tris"]) if got.get("closed") else 0),
               open_edges=border, open_read=(len(got["closed"]["open"]) if got.get("closed") else -1),
               closed_failed=closed_failed, nonmanifold=odd,
               pinched_read=(len(got["closed"]["pinched"]) if got.get("closed") else -1),
               on_surface=(round(100.0 * got["closed"]["on_surface"], 1) if got.get("closed") else 0.0),
               explained=round(100.0 * got["explained"], 1),
               mirror=("XYZ"[got["sym"]["axis"]] if got["sym"] else ""),
               verts=sum(len(lp["uv"]) for loops in outs for lp in loops), spread=round(spread, 6),
               seconds=round(took, 1), triangles=int(len(F)))
    say("%s%d planes (%d tilted), %d walls, %d green edges, %d blue bevels, %d cylinders%s: %.0f%% of the scan, in %.0f s"
        % (("Closed, no open edge. " if border == 0 else "%d open edges. " % border) if closed_node else "",
           res["planes"], res["tilted"], res["walls"], res["hold"], res["form"], res["cylinders"],
           (", mirror across " + res["mirror"]) if res["mirror"] else "",
           res["on_surface"] if closed_node else res["explained"], took))
    return res


def _rb_paint_missing(shape, F, ok):
    """Keeps on the read mesh, as a colour set, what the reconstruction leaves
    out of it: red where most of what meets at a vertex is not drawn, white
    elsewhere. Not shown until asked (rebuild_show("red", True))."""
    sel = om.MSelectionList()
    sel.add(shape)
    fn = om.MFnMesh(sel.getDagPath(0))
    nv = fn.numVertices
    bad = np.bincount(F.ravel(), np.repeat(~ok, 3).astype(float), nv) > 0.5 * np.bincount(F.ravel(), minlength=nv)
    if REBUILD_RED_SET not in (fn.getColorSetNames() or []):
        fn.createColorSet(REBUILD_RED_SET, False)
    fn.setCurrentColorSetName(REBUILD_RED_SET)
    white, red = om.MColor((1.0, 1.0, 1.0, 1.0)), om.MColor((1.0, 0.16, 0.12, 1.0))
    fn.setVertexColors(om.MColorArray([red if b else white for b in bad]), om.MIntArray(list(range(nv))))
    return True


def _rb_source():
    """The mesh the reconstruction in the scene was read from (if still there)."""
    a = REBUILD_GROUP + "." + REBUILD_SOURCE
    if cmds.objExists(a):
        shape = cmds.getAttr(a)
        if shape and cmds.objExists(shape):
            return shape
    return None


def _rb_show_missing(shape, on):
    if on and REBUILD_RED_SET in (cmds.polyColorSet(shape, query=True, allColorSets=True) or []):
        cmds.polyColorSet(shape, currentColorSet=True, colorSet=REBUILD_RED_SET)
        if cmds.attributeQuery("materialBlend", node=shape, exists=True):
            cmds.setAttr(shape + ".materialBlend", 3)      # multiply: the scan keeps its own look where white
        cmds.setAttr(shape + ".displayColors", 1)
    elif not on:
        cmds.setAttr(shape + ".displayColors", 0)


def rebuild_clear():
    shape = _rb_source()
    if shape:
        try:
            _no_undo(_rb_show_missing, shape, False)
            if REBUILD_RED_SET in (cmds.polyColorSet(shape, query=True, allColorSets=True) or []):
                _no_undo(cmds.polyColorSet, shape, delete=True, colorSet=REBUILD_RED_SET)
        except Exception:
            traceback.print_exc()
    if cmds.objExists(REBUILD_GROUP):
        cmds.delete(REBUILD_GROUP)


def rebuild_show(part, on):
    if part == "red":
        shape = _rb_source()
        if shape:
            _no_undo(_rb_show_missing, shape, bool(on))
        return
    nodes = {"closed": ("Rebuild_Closed",), "planes": ("Rebuild_Planes", "Rebuild_Walls"), "hold": ("Rebuild_HoldEdges",),
             "form": ("Rebuild_FormBevels",), "round": ("Rebuild_Cylinders",)}[part]
    for node in nodes:
        path = REBUILD_GROUP + "|" + node
        if cmds.objExists(path):
            _no_undo(cmds.setAttr, path + ".visibility", bool(on))


# --------------------------------------------------------------------------
# RETOPO: a net of curves drawn on the scan. Every loop of the net that has
# four corners is filled with a grid of quads; a curve's number of spans is
# shared by the curve facing it across each grid, so the rows go on from one
# grid to the next. With the plane constraint, a curve is held on the plane
# read on the scan under it: its points, the grids between such curves and
# the lines where two planes meet stay exact.
# This part reads with numpy alone (no Maya): the surface is anything with
# closest(points) -> points, normals. Lengths in mm, as the scan's reading.
# --------------------------------------------------------------------------
RT_SIZE = 4.0                # mm: a quad's wanted side (a new curve's spans: its length / this)
RT_CORNER = 35.0             # degrees: a loop of more than four points turns at least this much at a corner
RT_JOIN = 2.0                # mm: a curve's end this near its plane is put on it
RT_PLANE_REACH = 4.0         # mm: the scan is read this far round a click for its plane
RT_PLANE_WORLD = 7.0         # degrees: a plane this near a world axis is square to it
RT_SAME_PLANE = (10.0, 0.6)  # degrees, mm: a plane this near one already there is that one


def _rt_unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v * 0.0


def _rt_square(n, world):
    """n made a world axis when within `world` degrees of it."""
    k = int(np.argmax(np.abs(n)))
    if world > 0 and abs(n[k]) > math.cos(math.radians(world)):
        a = np.zeros(3)
        a[k] = 1.0 if n[k] > 0 else -1.0
        return a
    return n


def rt_on_planes(P, planes):
    """Points moved the least onto every plane [(point, normal)]: two planes,
    the line where they meet; three, their corner."""
    P = np.atleast_2d(np.asarray(P, float))
    if not len(planes) or not len(P):
        return P.copy()
    A = np.array([n for _, n in planes], float)
    d = np.array([np.dot(o, n) for o, n in planes], float)
    return P - (P @ A.T - d) @ np.linalg.pinv(A, rcond=0.05).T


def rt_fit_plane(P, N, p, n0, reach=RT_PLANE_REACH, world=RT_PLANE_WORLD):
    """The scan's plane round p: fitted on the points within `reach` whose
    normal is near n0, the points off it left out (an edge, a rivet), made
    square to a world axis when within `world` degrees. (point, normal), the
    point being p put on the plane; None when the scan is not flat there."""
    p, n0 = np.asarray(p, float), _rt_unit(np.asarray(n0, float))
    idx = np.nonzero(np.abs(P[:, 0] - p[0]) < reach)[0]
    Q = P[idx]
    m = (np.abs(Q[:, 1] - p[1]) < reach) & (np.abs(Q[:, 2] - p[2]) < reach)
    idx, Q = idx[m], Q[m]
    d = Q - p
    m = (np.einsum("ij,ij->i", d, d) < reach * reach) & (N[idx] @ n0 > 0.8)
    Q = Q[m]
    if len(Q) < 8:
        return None
    keep = np.ones(len(Q), bool)
    n = n0
    for _ in range(3):
        c = Q[keep].mean(axis=0)
        X = Q[keep] - c
        n = np.linalg.eigh(X.T @ X)[1][:, 0]
        if n @ n0 < 0:
            n = -n
        r = (Q - c) @ n
        mid = np.median(r[keep])
        s = 1.4826 * np.median(np.abs(r[keep] - mid))
        keep = np.abs(r - mid) < max(2.5 * s, 0.05)
        if keep.sum() < 8:
            return None
    n = _rt_square(n, world)
    if np.std((Q[keep] - Q[keep].mean(axis=0)) @ n) > 0.25 * reach:
        return None
    off = float(np.median(Q[keep] @ n))
    return p - n * (p @ n - off), n


def _rt_spline(C, per=12):
    """A smooth line through the points C (a centripetal Catmull-Rom), `per`
    pieces between two of them; two points: the straight line."""
    C = np.asarray(C, float)
    if len(C) < 3:
        t = np.linspace(0.0, 1.0, per + 1)[:, None]
        return C[0] + (C[-1] - C[0]) * t
    Q = np.vstack([2 * C[0] - C[1], C, 2 * C[-1] - C[-2]])
    out = [C[:1]]
    for i in range(len(C) - 1):
        p0, p1, p2, p3 = Q[i:i + 4]
        t1 = max(np.linalg.norm(p1 - p0), 1e-9) ** 0.5
        t2 = t1 + max(np.linalg.norm(p2 - p1), 1e-9) ** 0.5
        t3 = t2 + max(np.linalg.norm(p3 - p2), 1e-9) ** 0.5
        t = np.linspace(t1, t2, per + 1)[1:, None]
        a1 = (t1 - t) / t1 * p0 + t / t1 * p1
        a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
        a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
        b1 = (t2 - t) / t2 * a1 + t / t2 * a2
        b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
        out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    return np.vstack(out)


def _rt_along(L):
    """How far along the line L each of its points is (0 to its length)."""
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(L, axis=0), axis=1))])


def _rt_resample(L, n):
    """n + 1 points at equal steps along the line L."""
    s = _rt_along(L)
    if s[-1] < 1e-12:
        return np.repeat(L[:1], n + 1, axis=0)
    t = np.linspace(0.0, s[-1], n + 1)
    return np.stack([np.interp(t, s, L[:, k]) for k in range(3)], axis=1)


def rt_simplify(L, tol, most=6):
    """The few points a drawn line goes through: points of the stroke are
    added, the farthest first, until the smooth line through them is within
    `tol` of it (at most `most` between its ends)."""
    L = np.asarray(L, float)
    if len(L) < 3:
        return []
    keep = [0, len(L) - 1]
    while len(keep) - 2 < most:
        S = _rt_spline(L[keep], per=16)
        A, D = S[:-1], np.diff(S, axis=0)
        t = np.clip(np.einsum("pmk,mk->pm", L[:, None] - A[None], D) / np.maximum((D * D).sum(axis=1), 1e-18), 0, 1)
        far = np.linalg.norm(L[:, None] - (A[None] + t[..., None] * D[None]), axis=2).min(axis=1)
        far[keep] = 0.0
        k = int(np.argmax(far))
        if far[k] <= tol:
            break
        keep = sorted(keep + [k])
    return [L[k] for k in keep[1:-1]]


class RtNet(object):
    """The net: points (nodes) on the scan, curves (edges) between two of
    them through their own middle points, each with a number of spans, and
    the planes some curves are held on. solve() reads its loops and fills
    them; mesh() gives the quads."""

    def __init__(self, size=RT_SIZE):
        self.size = float(size)
        self.nodes = {}       # id: {"p": point, "n": the scan's normal there}
        self.edges = {}       # id: {"a": node, "b": node, "mid": [points], "n": spans, "planes": [ids]}
        self.planes = {}      # id: {"o": point, "n": normal, "hits": the clicks that made it, "world": degrees}
        self.holes = set()    # loops left empty on purpose: frozenset of their curves
        self._id = 0
        self.pos = {}         # node: where it is (its point put on its planes), by solve()
        self.curves = {}      # edge: {"line": dense points, "pts": spans + 1 points, "nrm": their normals}
        self.patches = []     # the loops with four corners
        self.loops = []       # the other loops: (curves, line, why)
        self._kept = {}

    # ---- kept in the scene
    def dump(self):
        r = lambda v: [round(float(c), 5) for c in v]
        return json.dumps({
            "size": self.size, "id": self._id,
            "nodes": {str(i): {"p": r(N["p"]), "n": r(N["n"])} for i, N in self.nodes.items()},
            "edges": {str(e): {"a": E["a"], "b": E["b"], "mid": [r(m) for m in E["mid"]], "n": E["n"],
                               "planes": list(E["planes"])} for e, E in self.edges.items()},
            "planes": {str(k): {"o": r(pl["o"]), "n": r(pl["n"]), "hits": [r(h) for h in pl["hits"]],
                                "nrm": r(pl["nrm"]), "world": pl["world"]} for k, pl in self.planes.items()},
            "holes": [sorted(h) for h in self.holes]})

    @classmethod
    def load(cls, text):
        d = json.loads(text)
        net = cls(d.get("size", RT_SIZE))
        net._id = int(d.get("id", 0))
        a = lambda v: np.array(v, float)
        net.nodes = {int(i): {"p": a(N["p"]), "n": a(N["n"])} for i, N in d.get("nodes", {}).items()}
        net.edges = {int(e): {"a": int(E["a"]), "b": int(E["b"]), "mid": [a(m) for m in E["mid"]],
                              "n": int(E["n"]), "planes": [int(k) for k in E.get("planes", [])]}
                     for e, E in d.get("edges", {}).items()}
        net.planes = {int(k): {"o": a(pl["o"]), "n": a(pl["n"]), "hits": [a(h) for h in pl.get("hits", [])],
                               "nrm": a(pl.get("nrm", pl["n"])), "world": float(pl.get("world", RT_PLANE_WORLD))}
                      for k, pl in d.get("planes", {}).items()}
        net.holes = set(frozenset(int(e) for e in h) for h in d.get("holes", []))
        for coll in (net.nodes, net.edges, net.planes):
            net._id = max([net._id] + list(coll))
        return net

    # ---- its parts
    def _new(self):
        self._id += 1
        return self._id

    def edges_at(self, i):
        return [e for e, E in self.edges.items() if E["a"] == i or E["b"] == i]

    def find_edge(self, a, b):
        for e, E in self.edges.items():
            if (E["a"], E["b"]) in ((a, b), (b, a)):
                return e
        return None

    def node_planes(self, i):
        """The planes a node is held on: those of the curves that end on it."""
        out = []
        for E in self.edges.values():
            if E["a"] == i or E["b"] == i:
                out += [k for k in E["planes"] if k not in out and k in self.planes]
        return sorted(out)

    def edge_planes(self, e):
        """The planes a curve is held on: its own, and those both its ends
        are on (the line where two planes meet)."""
        E = self.edges[e]
        a, b = self.node_planes(E["a"]), self.node_planes(E["b"])
        own = [k for k in E["planes"] if k in self.planes]
        return sorted(set(own) | (set(a) & set(b)))

    def _pl(self, ids):
        return [(self.planes[k]["o"], self.planes[k]["n"]) for k in ids]

    def where(self, i):
        """A node's point, put on its planes."""
        ids = self.node_planes(i)
        p = self.nodes[i]["p"]
        return rt_on_planes(p, self._pl(ids))[0] if ids else np.array(p, float)

    def add_plane(self, o, n, world=RT_PLANE_WORLD):
        """The plane (o, n) read round a click, or the one already there
        that it is."""
        o, n = np.asarray(o, float), _rt_unit(np.asarray(n, float))
        j = self._same_plane(o, n)
        if j is not None:
            return j
        k = self._new()
        self.planes[k] = {"o": o, "n": n, "hits": [o.copy()], "nrm": n.copy(), "world": float(world)}
        return k

    def _same_plane(self, o, n, but=None):
        deg, mm = RT_SAME_PLANE
        near = [(abs((o - pl["o"]) @ pl["n"]), k) for k, pl in self.planes.items()
                if k != but and pl["n"] @ n > math.cos(math.radians(deg)) and abs((o - pl["o"]) @ pl["n"]) < mm]
        return min(near)[1] if near else None

    def plane_agrees(self, k, p, n):
        """Is a click (its point, the scan's normal there) on this plane's
        face: the same way up, and, once the plane is set by three clicks,
        within 2 x RT_JOIN of it."""
        pl = self.planes[k]
        if len(pl["hits"]) < 3:
            return bool(n @ _rt_unit(pl["nrm"]) > math.cos(math.radians(35.0)))
        return bool(abs((np.asarray(p, float) - pl["o"]) @ pl["n"]) <= 2.0 * RT_JOIN and n @ pl["n"] > 0.64)

    def plane_hit(self, k, p, n):
        """One more click on a plane. A face of a scan is never quite flat
        and the plane read round one click leans (a click near a corner is
        on its round): with two clicks the plane goes through both, from
        three that are not in a line it is the plane through them all,
        square to the world as it was read. Returns the plane (another one
        already there when it has become that one)."""
        pl = self.planes[k]
        pl["hits"].append(np.array(p, float))
        pl["nrm"] = pl["nrm"] + np.asarray(n, float)
        H = np.array(pl["hits"])
        c, up = H.mean(axis=0), _rt_unit(pl["nrm"])
        sv, vt = np.linalg.svd(H - c)[1:]
        m = pl["n"]
        if len(H) >= 3 and sv[1] > 1.0:
            q = vt[2] if vt[2] @ up >= 0 else -vt[2]
            if q @ up > math.cos(math.radians(35.0)):
                m = q
        elif sv[0] > 1.0:
            m = _rt_unit(up - (up @ vt[0]) * vt[0])
        pl["n"], pl["o"] = _rt_square(m, pl["world"]), c
        j = self._same_plane(pl["o"], pl["n"], but=k) if len(H) >= 3 else None
        if j is None:
            return k
        for E in self.edges.values():
            E["planes"] = sorted(set(j if x == k else x for x in E["planes"]))
        self.planes[j]["hits"] += pl["hits"]
        self.planes[j]["nrm"] = self.planes[j]["nrm"] + pl["nrm"]
        del self.planes[k]
        return j

    def add_node(self, p, n):
        i = self._new()
        self.nodes[i] = {"p": np.array(p, float), "n": _rt_unit(np.array(n, float))}
        return i

    def add_edge(self, a, b, mid=(), plane=None, spans=None):
        """A curve from a to b through `mid`. Held on `plane` when both its
        ends are within RT_JOIN of it. None when it cannot be (the same
        point twice, a second straight curve between two points)."""
        if a == b or a not in self.nodes or b not in self.nodes:
            return None
        mid = [np.array(m, float) for m in mid]
        if not mid and self.find_edge(a, b) is not None:
            return None
        planes = []
        if plane is not None and plane in self.planes:
            o, n = self.planes[plane]["o"], self.planes[plane]["n"]
            if all(abs((self.where(i) - o) @ n) <= RT_JOIN for i in (a, b)):
                planes = [plane]
        if spans is None:
            L = np.array([self.where(a)] + mid + [self.where(b)])
            spans = int(round(_rt_along(_rt_spline(L))[-1] / max(self.size, 1e-6)))
        e = self._new()
        self.edges[e] = {"a": a, "b": b, "mid": mid, "n": max(1, int(spans)), "planes": planes}
        return e

    def purge(self, keep=(), planes=()):
        """Points no curve ends on are dropped (but `keep`), and the planes
        no curve is on (but `planes`)."""
        used, held = set(keep), set(planes)
        for E in self.edges.values():
            used.add(E["a"])
            used.add(E["b"])
            held.update(E["planes"])
        for i in [i for i in self.nodes if i not in used]:
            del self.nodes[i]
        for k in [k for k in self.planes if k not in held]:
            del self.planes[k]
        live = set(self.edges)
        self.holes = set(h for h in self.holes if h <= live)

    def remove_edge(self, e, keep=(), planes=()):
        self.edges.pop(e, None)
        self.purge(keep, planes)

    def split_edge(self, e, p, n=None):
        """A new point on a curve, nearest p: the curve becomes two, its spans
        shared between them. The new node."""
        E = self.edges[e]
        line = self.curves[e]["line"] if e in self.curves else np.array([self.where(E["a"]), self.where(E["b"])])
        s = _rt_along(line)
        k = int(np.argmin(np.linalg.norm(line - np.asarray(p, float), axis=1)))
        k = min(max(k, 1), len(line) - 2) if len(line) > 2 else k
        t = s[k] / max(s[-1], 1e-12)
        first, second = [], []
        for m in E["mid"]:
            km = int(np.argmin(np.linalg.norm(line - m, axis=1)))
            if abs(km - k) <= 1:
                continue                          # (the middle point the new one takes the place of)
            (first if km < k else second).append(m)
        nrm = n if n is not None else (self.curves[e]["dn"][k] if e in self.curves else self.nodes[E["a"]]["n"])
        i = self.add_node(line[k], nrm)
        n1 = max(1, int(round(E["n"] * t)))
        n1 = min(n1, max(1, E["n"] - 1))
        n2 = max(1, E["n"] - n1)
        del self.edges[e]
        for a, b, mid, sp in ((E["a"], i, first, n1), (i, E["b"], second, n2)):
            f = self._new()
            self.edges[f] = {"a": a, "b": b, "mid": mid, "n": sp, "planes": list(E["planes"])}
        self.holes = set(h for h in self.holes if e not in h)
        return i

    def remove_node(self, i, keep=(), planes=()):
        """A point taken away. Between two curves only: they become one
        curve through where it was; else its curves go with it."""
        es = self.edges_at(i)
        if len(es) == 2:
            E1, E2 = self.edges[es[0]], self.edges[es[1]]
            x = E1["b"] if E1["a"] == i else E1["a"]
            y = E2["b"] if E2["a"] == i else E2["a"]
            if x != y:
                m1 = E1["mid"] if E1["b"] == i else E1["mid"][::-1]
                m2 = E2["mid"] if E2["a"] == i else E2["mid"][::-1]
                mid = list(m1) + [self.where(i)] + list(m2)
                both = [k for k in E1["planes"] if k in E2["planes"]]
                n = E1["n"] + E2["n"]
                del self.edges[es[0]], self.edges[es[1]]
                e = self._new()
                self.edges[e] = {"a": x, "b": y, "mid": mid, "n": n, "planes": both}
                self.purge(keep, planes)
                return e
        for e in es:
            del self.edges[e]
        self.nodes.pop(i, None)
        self.purge(keep, planes)
        return None

    # ---- read
    def _curve(self, e, surf):
        E = self.edges[e]
        ids = self.edge_planes(e)
        pa, pb = self.pos[E["a"]], self.pos[E["b"]]
        key = (pa.tobytes(), pb.tobytes(), b"".join(m.tobytes() for m in E["mid"]), E["n"], tuple(ids),
               tuple((self.planes[k]["o"].tobytes(), self.planes[k]["n"].tobytes()) for k in ids))
        got = self._kept.get(("c", e))
        if got is not None and got[0] == key:
            return got[1]
        pl = self._pl(ids)
        mid = list(rt_on_planes(E["mid"], pl)) if (pl and E["mid"]) else list(E["mid"])
        line = _rt_spline(np.array([pa] + mid + [pb]), per=12 if mid else max(8, 3 * E["n"]))

        def on(L):
            if pl:
                n = _rt_unit(sum(nk if nk @ self.nodes[E["a"]]["n"] >= 0 else -nk for _, nk in pl))
                L = rt_on_planes(L, pl)
                Nn = np.tile(n, (len(L), 1))
            else:
                L, Nn = surf.closest(L)
                L, Nn = np.array(L, float), np.array(Nn, float)
            L[0], L[-1] = pa, pb
            return L, Nn
        line, dn = on(line)
        pts, nrm = on(_rt_resample(line, E["n"]))
        c = {"line": line, "dn": dn, "pts": pts, "nrm": nrm, "planes": ids}
        self._kept[("c", e)] = (key, c)
        return c

    def _faces(self):
        """The net's loops: for every curve taken one way, the curves that
        follow it keeping the loop's inside on the left (seen from outside
        the scan). Curves that end nowhere are left out."""
        live = dict(self.edges)
        while True:
            deg = {}
            for E in live.values():
                deg[E["a"]] = deg.get(E["a"], 0) + 1
                deg[E["b"]] = deg.get(E["b"], 0) + 1
            dead = [e for e, E in live.items() if deg[E["a"]] < 2 or deg[E["b"]] < 2]
            if not dead:
                break
            for e in dead:
                del live[e]
        ring = {}
        for e, E in live.items():
            L = self.curves[e]["line"]
            k = max(1, len(L) // 8)
            for node, d in ((E["a"], L[k] - L[0]), (E["b"], L[-1 - k] - L[-1])):
                n = self.nodes[node]["n"]
                t1 = _rt_unit(np.cross(n, [0.0, 0.0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0.0, 0.0]))
                t2 = np.cross(n, t1)
                ring.setdefault(node, []).append((math.atan2(d @ t2, d @ t1), e))
        for node in ring:
            ring[node].sort()
        used, faces = set(), []
        for e0 in live:
            for fwd0 in (True, False):
                if (e0, fwd0) in used:
                    continue
                face, e, fwd = [], e0, fwd0
                while (e, fwd) not in used and len(face) <= len(live) * 2:
                    used.add((e, fwd))
                    face.append((e, fwd))
                    v = live[e]["b"] if fwd else live[e]["a"]
                    order = [x for _, x in ring[v]]
                    e = order[order.index(e) - 1]
                    fwd = live[e]["a"] == v
                faces.append(face)
        return faces

    def _side(self, half, what="pts"):
        """The points along a run of curves, each taken its way."""
        out = []
        for e, fwd in half:
            P = self.curves[e][what]
            P = P if fwd else P[::-1]
            out.append(P if not out else P[1:])
        return np.vstack(out)

    def solve(self, surf):
        """Reads the net: where its points are, its curves on the scan (or on
        their planes), its loops, and the grid of every loop with four
        corners whose facing sides have as many spans."""
        self.pos = {i: self.where(i) for i in self.nodes}
        self.curves = {e: self._curve(e, surf) for e in self.edges}
        for k in [k for k in self._kept if k[0] == "c" and k[1] not in self.edges]:
            del self._kept[k]
        self.patches, self.loops = [], []
        seen = set()
        for face in self._faces():
            key = frozenset(e for e, _ in face)
            nodes = [self.edges[e]["a"] if fwd else self.edges[e]["b"] for e, fwd in face]
            if len(set(nodes)) != len(nodes) or len(key) != len(face) or key in seen:
                continue
            line = self._side(face, "line")
            nrm = self._side(face, "dn").mean(axis=0)
            c = line.mean(axis=0)
            area = 0.5 * np.cross(line[:-1] - c, line[1:] - c).sum(axis=0)
            if area @ nrm <= 0.5 * np.linalg.norm(area):
                continue                              # (the outside of the net, or a loop round the scan)
            seen.add(key)
            k = len(face)
            if k < 4:
                self.loops.append((key, line, "%d sides" % k))
                continue
            turn = []
            for j in range(k):
                A = self._side([face[j - 1]], "line")
                B = self._side([face[j]], "line")
                d0, d1 = _rt_unit(A[-1] - A[-2]), _rt_unit(B[1] - B[0])
                turn.append(math.degrees(math.acos(max(-1.0, min(1.0, float(d0 @ d1))))))
            if k == 4:
                corners = [0, 1, 2, 3]
            else:
                order = sorted(range(k), key=lambda j: -turn[j])
                if turn[order[3]] < RT_CORNER or turn[order[4]] >= RT_CORNER:
                    self.loops.append((key, line, "%d corners" % sum(1 for t in turn if t >= RT_CORNER)))
                    continue
                corners = sorted(order[:4])
            face = face[corners[0]:] + face[:corners[0]]
            cut = [c_ - corners[0] for c_ in corners] + [k]
            sides = [face[cut[s]:cut[s + 1]] for s in range(4)]
            spans = [sum(self.edges[e]["n"] for e, _ in s) for s in sides]
            p = {"key": key, "sides": sides, "spans": spans, "line": line, "hole": key in self.holes,
                 "ok": spans[0] == spans[2] and spans[1] == spans[3], "grid": None}
            planes = None
            for e in key:
                ids = set(self.curves[e]["planes"])
                planes = ids if planes is None else planes & ids
            p["planes"] = sorted(planes or [])
            if p["ok"] and not p["hole"]:
                p["grid"] = self._grid(p, surf)
            self.patches.append(p)
        for k in [k for k in self._kept if k[0] == "g" and k[1] not in seen]:
            del self._kept[k]
        return self

    def _grid(self, p, surf):
        """A patch's points, rows from its first side to the one facing it:
        its sides blended (a Coons patch), then put on the scan, or on the
        plane all its curves are on."""
        B, R = self._side(p["sides"][0]), self._side(p["sides"][1])
        T, L = self._side(p["sides"][2])[::-1], self._side(p["sides"][3])[::-1]
        key = (B.tobytes(), R.tobytes(), T.tobytes(), L.tobytes(), tuple(p["planes"]))
        got = self._kept.get(("g", p["key"]))
        if got is not None and got[0] == key:
            return got[1]
        par = lambda X: _rt_along(X) / max(_rt_along(X)[-1], 1e-12)
        u = (0.5 * (par(B) + par(T)))[None, :, None]
        v = (0.5 * (par(L) + par(R)))[:, None, None]
        X = ((1 - v) * B[None] + v * T[None] + (1 - u) * L[:, None] + u * R[:, None]
             - ((1 - u) * (1 - v) * B[0] + u * (1 - v) * B[-1] + (1 - u) * v * T[0] + u * v * T[-1]))
        if X.shape[0] > 2 and X.shape[1] > 2:
            inner = X[1:-1, 1:-1].reshape(-1, 3)
            if p["planes"]:
                inner = rt_on_planes(inner, self._pl(p["planes"]))
            else:
                inner = np.array(surf.closest(inner)[0], float)
            X[1:-1, 1:-1] = inner.reshape(X.shape[0] - 2, X.shape[1] - 2, 3)
        X[0], X[-1], X[:, 0], X[:, -1] = B, T, L, R
        self._kept[("g", p["key"])] = (key, X)
        return X

    # ---- spans
    def spans(self, e, delta):
        """A curve's spans changed by delta, and with it the curve facing it
        across every grid, on and on (a ring), so that the grids stay grids.
        False, nothing changed, when a curve would be left without a span or
        a grid would stop being one."""
        if e not in self.edges or not delta:
            return False
        count = {k: E["n"] for k, E in self.edges.items()}
        length = {k: _rt_along(c["line"])[-1] for k, c in self.curves.items()}
        grids = [p for p in self.patches if p["ok"]]
        done, seen, todo = set(), set(), [e]
        while todo:
            f = todo.pop()
            if f in seen:
                continue
            seen.add(f)
            count[f] += delta
            if count[f] < 1:
                return False
            for pi, p in enumerate(grids):
                for s in range(4):
                    if all(x != f for x, _ in p["sides"][s]) or (pi, s % 2) in done:
                        continue
                    done.add((pi, s % 2))
                    cand = [x for x, _ in p["sides"][(s + 2) % 4] if x not in seen]
                    if delta < 0:
                        cand = [x for x in cand if count[x] > 1]
                    if not cand:
                        return False
                    per = lambda x: length.get(x, 0.0) / count[x]
                    todo.append(max(cand, key=per) if delta > 0 else min(cand, key=per))
        for p in grids:
            sp = [sum(count[x] for x, _ in s) for s in p["sides"]]
            if sp[0] != sp[2] or sp[1] != sp[3]:
                return False
        for k, n in count.items():
            self.edges[k]["n"] = n
        return True

    def settle(self, surf, prefer=()):
        """solve(), then the loops whose facing sides do not have as many
        spans are made grids when they can be: the curves just drawn
        (`prefer`) follow the ones that were there."""
        prefer = set(prefer)
        for _ in range(12):
            self.solve(surf)
            moved = False
            for p in self.patches:
                if p["ok"] or p["hole"]:
                    continue
                for ax in (0, 1):
                    sa, sb = p["spans"][ax], p["spans"][ax + 2]
                    if sa == sb:
                        continue
                    tries = [(p["sides"][ax], sb - sa), (p["sides"][ax + 2], sa - sb)]
                    tries.sort(key=lambda t: (not any(x in prefer for x, _ in t[0]), -t[1]))
                    for side, d in tries:
                        es = sorted((x for x, _ in side), key=lambda x: (x not in prefer, -self.edges[x]["n"]))
                        if any(self.spans(x, d) for x in es):
                            moved = True
                            break
                    if moved:
                        break
                if moved:
                    break
            if not moved:
                break
        return self

    # ---- the quads
    def mesh(self):
        """Points and quads of the grids, their points shared along the
        curves (one mesh), the quads facing out of the scan."""
        V, ids, quads = [], {}, []

        def vid(key, p):
            if key not in ids:
                ids[key] = len(V)
                V.append(p)
            return ids[key]

        def along(half):
            out = []
            for e, fwd in half:
                E, P = self.edges[e], self.curves[e]["pts"]
                run = []
                for q in range(E["n"] + 1):
                    k = q if fwd else E["n"] - q
                    key = ("n", E["a"]) if k == 0 else ("n", E["b"]) if k == E["n"] else ("e", e, k)
                    run.append(vid(key, P[k]))
                out += run if not out else run[1:]
            return out
        for p in self.patches:
            X = p["grid"]
            if X is None:
                continue
            rows, cols = X.shape[0], X.shape[1]
            G = np.full((rows, cols), -1, int)
            G[0], G[:, -1] = along(p["sides"][0]), along(p["sides"][1])
            G[-1], G[:, 0] = along(p["sides"][2])[::-1], along(p["sides"][3])[::-1]
            for j in range(1, rows - 1):
                for i in range(1, cols - 1):
                    G[j, i] = len(V)
                    V.append(X[j, i])
            for j in range(rows - 1):
                for i in range(cols - 1):
                    quads.append([int(G[j, i]), int(G[j, i + 1]), int(G[j + 1, i + 1]), int(G[j + 1, i])])
        return (np.array(V, float).reshape(-1, 3), quads)


def rt_lift(V, quads, d):
    """The points moved by d (mm) along the mesh's own vertex normals (the
    quads' normals, by area, round each point): the net shown just off the
    scan so the two do not flicker; -d puts them back."""
    V = np.asarray(V, dtype=float).reshape(-1, 3)
    Q = np.asarray(quads, dtype=int).reshape(-1, 4)
    if not len(Q) or not d:
        return V.copy()
    P = V[Q]
    n = np.zeros((len(Q), 3))
    for i in range(4):
        n += np.cross(P[:, i], P[:, (i + 1) % 4])
    N = np.zeros_like(V)
    for i in range(4):
        np.add.at(N, Q[:, i], n)
    L = np.linalg.norm(N, axis=1)
    N = np.where(L[:, None] > 1e-12, N / np.maximum(L, 1e-12)[:, None], 0.0)
    return V + d * N


# ------------------------------------------------------------- Retopo in Maya
# The net is drawn with the pointer on the scan (or, without a scan, on the
# meshes shown): a click puts a point, the next click a curve from the last
# point; a drag draws a curve freehand. A click on a point or on a curve
# already there joins it and ends the line. A loop with four corners fills
# with quads (violet over the view, and a real mesh, Forme_Retopo|Retopo_Net).
# The wheel over a curve changes its spans. The net is kept in the scene (a
# text on Forme_Retopo) and has its own undo while the tool is on.
RT_GROUP = "Forme_Retopo"
RT_MESH = "Retopo_Net"
RT_MAT = "Forme_Retopo_MAT"
RT_VIOLET = (0.50, 0.38, 0.85)
RT_DRAG_PX = 6.0             # a press that moves less than this is a click
RT_LIFT = 0.1                # mm: the net's mesh is shown this far off the scan (no flicker)
RT_SEE = 1.5                 # mm: a point this far under the scan still shows


class RtSurface(object):
    """The meshes the net lies on, for the net's reading: the closest point
    and its normal, in mm (world)."""

    def __init__(self, meshes):
        self.items = []
        for _path, fn in meshes:
            mi = m = None
            try:
                dag = fn.getPath()
                m = dag.inclusiveMatrix()
                mi = om.MMeshIntersector()
                mi.create(dag.node(), m)
            except Exception:
                mi = None
            self.items.append([mi, m, fn])

    def _one(self, item, mp):
        mi, m, fn = item
        if mi is not None:
            try:
                r = mi.getClosestPoint(mp)
                return om.MPoint(r.point) * m, om.MVector(r.normal).transformAsNormal(m)
            except Exception:
                item[0] = None                   # (this Maya's intersector differs: the mesh itself answers)
        q, n, _ = fn.getClosestPointAndNormal(mp, om.MSpace.kWorld)
        return om.MPoint(q), om.MVector(n)

    def closest(self, P):
        Q = np.array(P, dtype=float).reshape(-1, 3)
        N = np.zeros_like(Q)
        N[:, 1] = 1.0
        for k in range(len(Q)):
            mp = om.MPoint(Q[k, 0] / MM, Q[k, 1] / MM, Q[k, 2] / MM)
            best = None
            for item in self.items:
                try:
                    q, n = self._one(item, mp)
                except Exception:
                    continue
                d = q.distanceTo(mp)
                if best is None or d < best[0]:
                    best = (d, q, n)
            if best is not None:
                Q[k] = (best[1].x * MM, best[1].y * MM, best[1].z * MM)
                N[k] = _rt_unit(np.array([best[2].x, best[2].y, best[2].z]))
        return Q, N


def rt_group(make=True):
    path = "|" + RT_GROUP
    if not cmds.objExists(path):
        if not make:
            return None
        _no_undo(cmds.group, empty=True, name=RT_GROUP, world=True)
    if not cmds.attributeQuery("formeNet", node=path, exists=True):
        _no_undo(cmds.addAttr, path, longName="formeNet", dataType="string")
    return path


def rt_saved_net():
    """The net kept in the scene, or None."""
    grp = rt_group(False)
    if grp is None:
        return None
    try:
        text = cmds.getAttr(grp + ".formeNet")
        return RtNet.load(text) if text else None
    except Exception:
        traceback.print_exc()
        return None


def rt_save_net(net):
    _no_undo(cmds.setAttr, rt_group() + ".formeNet", net.dump(), type="string")


def rt_build_mesh(V, quads):
    """The net's quads as one mesh under Forme_Retopo, made again at each
    change (out of the undo queue: the net has its own undo)."""
    path = "|" + RT_GROUP + "|" + RT_MESH
    if cmds.objExists(path):
        _no_undo(cmds.delete, path)
    if not len(quads):
        return None
    grp = rt_group()
    _no_undo(cmds.createNode, "transform", name=RT_MESH, parent=grp, skipSelect=True)
    sel = om.MSelectionList()
    sel.add(path)
    pts = om.MPointArray()
    for p in rt_lift(V, quads, RT_LIFT):
        pts.append(om.MPoint(p[0] / MM, p[1] / MM, p[2] / MM))
    fn = om.MFnMesh()
    fn.create(pts, [4] * len(quads), [int(i) for q in quads for i in q], parent=sel.getDependNode(0))
    shapes = cmds.listRelatives(path, shapes=True, fullPath=True) or []
    if shapes:
        _no_undo(cmds.sets, shapes, edit=True, forceElement=_material(RT_MAT, RT_VIOLET, 0.0))
    return path


def rt_extract():
    """The net's mesh copied out as a plain object (Retopo1, Retopo2...),
    selected, its points put back on the scan (the shown mesh is lifted by
    RT_LIFT): what is kept when the net is cleared. One undo."""
    path = "|" + RT_GROUP + "|" + RT_MESH
    if not cmds.objExists(path):
        return None
    cmds.undoInfo(openChunk=True, chunkName="Forme Retopo extract")
    try:
        dup = cmds.duplicate(path, name="Retopo1")[0]
        dup = cmds.parent(dup, world=True)[0]
        sel = om.MSelectionList()
        sel.add(dup)
        fn = om.MFnMesh(sel.getDagPath(0))
        counts, ids = fn.getVertices()
        if len(counts) and all(c == 4 for c in counts):
            V = _np3(fn.getPoints(om.MSpace.kWorld)) * MM
            back = rt_lift(V, np.array(list(ids), dtype=int).reshape(-1, 4), -RT_LIFT) / MM
            fn.setPoints(om.MPointArray([om.MPoint(*[float(c) for c in p]) for p in back]), om.MSpace.kWorld)
        cmds.polySoftEdge(dup, angle=30, constructionHistory=False)
        cmds.select(dup, replace=True)
    finally:
        cmds.undoInfo(closeChunk=True)
    return dup


def rt_screen(view, P):
    """World points (mm) on the view's widget (logical pixels, y down), all
    at once with the view's matrices: positions, and the unit way from each
    point to the eye."""
    P = np.atleast_2d(np.asarray(P, dtype=float)).reshape(-1, 3) / MM
    if not len(P):
        return np.zeros((0, 2)), np.zeros((0, 3))
    v = view.view
    mv = np.array(list(v.modelViewMatrix()), dtype=float).reshape(4, 4)
    pr = np.array(list(v.projectionMatrix()), dtype=float).reshape(4, 4)
    inv = np.linalg.inv(mv)
    C = np.c_[P, np.ones(len(P))] @ mv @ pr
    w = np.where(np.abs(C[:, 3]) < 1e-12, 1e-12, C[:, 3])
    x = (C[:, 0] / w * 0.5 + 0.5) * v.portWidth()
    y = (C[:, 1] / w * 0.5 + 0.5) * v.portHeight()
    S = np.stack([x / view.scale, (view.ph - 1 - y) / view.scale], axis=1)
    if abs(pr[3, 3]) < 1e-9:                       # a perspective: the eye is a point
        eye = inv[3, :3] - P
        S[C[:, 3] <= 1e-9] = np.nan
    else:
        eye = np.tile(inv[2, :3], (len(P), 1))
    eye /= np.maximum(np.linalg.norm(eye, axis=1), 1e-12)[:, None]
    if not getattr(view, "_rt_checked", False):
        # once per view: the same as Maya's own projection, else Maya's is used, point by point
        view._rt_checked = True
        a = view.logical(om.MPoint(P[0, 0], P[0, 1], P[0, 2]))
        view._rt_slow = not (np.isfinite(S[0]).all() and math.hypot(S[0, 0] - a[0], S[0, 1] - a[1]) < 3.0)
    if getattr(view, "_rt_slow", False):
        S = np.array([view.logical(om.MPoint(p[0], p[1], p[2])) for p in P], dtype=float)
    return S, eye


class NetOverlay(Overlay):
    """The net over the viewport: the grids in violet with their rows
    dashed, the curves, the points, the spans."""

    def __init__(self, parent):
        super(NetOverlay, self).__init__(parent)
        self.net_clear()

    def net_clear(self):
        self.fills = []      # [(points, kind)] kind: "grid" / "hot" / "bad"
        self.inner = []      # [points] the rows inside the grids
        self.lines = []      # [(points, kind)] kind: "free" / "plane" / "hot" / "band"
        self.knots = []      # [(x, y, kind)] kind: "node" / "hot" / "last" / "mid"
        self.tags = []       # [(x, y, text, kind)]

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        try:
            self._paint(p)
        except Exception:
            traceback.print_exc()
        finally:
            p.end()

    def _paint(self, p):
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        poly = lambda pts: QtGui.QPolygonF([QtCore.QPointF(float(x), float(y)) for x, y in pts])
        ink = QtGui.QColor(0x0F, 0x11, 0x14)
        if self.disc:
            pts, (cx, cy), r = self.disc
            g = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), max(r, 1.0))
            g.setColorAt(0.0, QtGui.QColor(255, 255, 255, 80))
            g.setColorAt(0.7, QtGui.QColor(255, 255, 255, 40))
            g.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(g))
            p.drawPolygon(poly(pts))
        fill = {"grid": QtGui.QColor(132, 96, 240, 105), "hot": QtGui.QColor(160, 128, 255, 150),
                "bad": QtGui.QColor(255, 77, 77, 50), "hole": QtGui.QColor(255, 255, 255, 26)}
        p.setPen(QtCore.Qt.NoPen)
        for pts, kind in self.fills:
            if len(pts) > 2:
                p.setBrush(fill[kind])
                p.drawPolygon(poly(pts))
        p.setBrush(QtCore.Qt.NoBrush)
        dash = QtGui.QPen(QtGui.QColor(255, 255, 255, 150), 1.0, QtCore.Qt.DashLine)
        p.setPen(dash)
        for pts in self.inner:
            if len(pts) > 1:
                p.drawPolyline(poly(pts))
        pen = {"free": QtGui.QPen(QtGui.QColor(0xFF, 0x9A, 0x2E), 2.0),
               "plane": QtGui.QPen(QtGui.QColor(0x4F, 0xD6, 0xC8), 2.0),
               "hot": QtGui.QPen(QtGui.QColor(0xFF, 0xF1, 0xB8), 3.0),
               "bad": QtGui.QPen(QtGui.QColor(0xFF, 0x4D, 0x4D), 1.5, QtCore.Qt.DashLine),
               "band": QtGui.QPen(QtGui.QColor(0xFF, 0xF1, 0xB8), 1.5, QtCore.Qt.DashLine)}
        for pts, kind in self.lines:
            if len(pts) > 1:
                p.setPen(pen[kind])
                p.drawPolyline(poly(pts))
        for x, y, kind in self.knots:
            if kind == "mid":
                p.setPen(QtGui.QPen(ink, 1.0))
                p.setBrush(QtGui.QColor(0xFF, 0x9A, 0x2E))
                p.drawEllipse(QtCore.QPointF(x, y), 3.0, 3.0)
            else:
                p.setPen(QtGui.QPen(QtGui.QColor(0xFF, 0x9A, 0x2E), 1.8))
                p.setBrush({"node": QtGui.QColor(0x17, 0x19, 0x1D, 200), "hot": QtGui.QColor(0xFF, 0xF1, 0xB8),
                            "last": QtGui.QColor(0xFF, 0x9A, 0x2E)}[kind])
                r = 6.0 if kind != "node" else 5.0
                p.drawEllipse(QtCore.QPointF(x, y), r, r)
        p.setBrush(QtCore.Qt.NoBrush)
        f = QtGui.QFont(self.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        for x, y, text, kind in self.tags:
            if kind == "bad":
                self._tag(p, fm, x - 14, y - 9, text, QtGui.QColor(0xFF, 0x4D, 0x4D), ink)
            else:
                self._tag(p, fm, x + 10, y - 26, text, QtGui.QColor(0x17, 0x19, 0x1D, 235),
                          QtGui.QColor(0xF2, 0xF3, 0xF5))
        if self.text:
            x, y, text = self.text
            self._tag(p, fm, x + 14, y + 16, text, QtGui.QColor(0x17, 0x19, 0x1D, 235),
                      QtGui.QColor(0xF2, 0xF3, 0xF5))


class Retopo(QtCore.QObject):
    """The Retopo tab's tool. Positions are port pixels (y up), as the
    Placer's: hover, press, drag, release, wheel, key."""
    status = QtCore.Signal(str)
    stopped = QtCore.Signal()
    changed = QtCore.Signal()

    def __init__(self, placer, parent=None):
        super(Retopo, self).__init__(parent)
        self.pl = placer
        self.on = False
        self.net = RtNet()
        self.size = RT_SIZE
        self.plane_on = False
        self.reach = RT_PLANE_REACH
        self.world = RT_PLANE_WORLD
        self.overlay = None
        self.surf = None
        self.targets = set()
        self.chain = None         # the point the line being drawn goes on from
        self.chain_plane = None   # the plane that line is held on
        self.hot = None           # under the pointer: ("node", id) / ("mid", edge, k) / ("edge", id) / ("patch", key)
        self._press = None
        self._scr = None          # where the net is on screen (the last drawing)
        self._view = None
        self._pointer = None      # the pointer's point on the scan (mm), for the line being drawn
        self._pointer_on = None   # where a click or a stroke's end joins a curve
        self._disc = None         # the plane read under the pointer: (point, normal)
        self._disc_at = 0.0
        self._undo, self._redo = [], []
        self._filtering = False
        self._nav = False
        self._swallow = False
        self._cam = None
        self._callbacks = []
        self._follow = QtCore.QTimer(self)
        self._follow.setInterval(30)
        self._follow.timeout.connect(self._follow_camera)

    # ---- on / off
    def start(self):
        if self.on:
            return
        self.pl.stop()
        self.on = True
        self._read_scene()
        if not self._callbacks:
            for ev in ("Undo", "Redo", "SceneOpened", "NewSceneOpened", "PostSceneRead"):
                try:
                    self._callbacks.append(om.MEventMessage.addEventCallback(ev, self._scene_changed, ev))
                except Exception:
                    pass
        if not self._filtering:
            QtWidgets.QApplication.instance().installEventFilter(self)
            self._filtering = True
        if self.overlay is None:
            self.overlay = NetOverlay(_maya_window())
        self._follow.start()
        self._say()
        self.changed.emit()
        try:
            self._draw(active_view())
        except Exception:
            pass

    def _read_scene(self, net=True):
        """The meshes to draw on (the scan when there is one, else every
        mesh shown but the net's own) and, with `net`, the net kept in the
        scene."""
        self.pl.refresh_meshes()
        own = "|" + RT_GROUP + "|"
        scans = self.pl._scan_meshes()
        meshes = scans or [(p, f) for p, f, _ in self.pl._meshes if not p.startswith(own)]
        self.targets = set(p for p, _ in meshes)
        self.surf = RtSurface(meshes)
        self._press = None
        if net:
            got = rt_saved_net()
            self.net = got if got is not None else RtNet(self.size)
            self.net.size = self.size
            self.chain = self.chain_plane = self.hot = None
            self._undo, self._redo = [], []
        if self.targets:
            self.net.settle(self.surf)

    def _scene_changed(self, ev=None, *_):
        # an undo or a redo of Maya's: its meshes are read again (an MFnMesh kept over one can be gone);
        # another scene: its own net too
        self.pl._scene_changed()
        if self.on:
            new = ev not in ("Undo", "Redo")
            QtCore.QTimer.singleShot(0, lambda: self.on and (self._read_scene(new), self._commit(save=False)))

    def stop(self):
        if not self.on:
            return
        self.end_chain()
        self.on = False
        try:
            self._commit(draw=False)
        except Exception:
            traceback.print_exc()
        if self._filtering:
            QtWidgets.QApplication.instance().removeEventFilter(self)
            self._filtering = False
        self._follow.stop()
        if self.overlay is not None:
            self.overlay.hide()
            self.overlay.deleteLater()
            self.overlay = None
        for cb in self._callbacks:
            try:
                om.MMessage.removeCallback(cb)
            except Exception:
                pass
        self._callbacks = []
        self._press = self._scr = self.surf = None
        self.stopped.emit()

    def _say(self, text=None):
        if text is None:
            if not self.targets:
                text = "Nothing to draw on: import a scan (PLACE) or show a mesh"
            elif self.chain is not None:
                text = "Click: next point · on a point or a curve: join and end · Enter / right click: end"
            else:
                text = "Click points or drag a curve on the scan" + (" · plane constraint on" if self.plane_on else "")
        self.status.emit(text)

    def counts(self):
        """(grids, quads, loops that are not grids)."""
        grids = [p for p in self.net.patches if p["grid"] is not None]
        quads = sum((p["grid"].shape[0] - 1) * (p["grid"].shape[1] - 1) for p in grids)
        bad = sum(1 for p in self.net.patches if not p["ok"] and not p["hole"])
        return len(grids), quads, bad

    # ---- the pointer on the scan
    def _ray(self, view, x, y):
        ro, rd = view.ray(x, y)
        return ro, rd, np.array([ro.x, ro.y, ro.z]) * MM, np.array([rd.x, rd.y, rd.z])

    def _hit(self, view, x, y):
        """The scan under the pointer: (point mm, normal towards the eye,
        mesh path, MFnMesh), or None."""
        if not self.targets:
            return None
        ro, rd, _, d = self._ray(view, x, y)
        hit = self.pl._raycast(ro, rd, only=self.targets)
        if hit is None:
            return None
        path, _, face, point, fn = hit
        try:
            n = fn.getPolygonNormal(face, om.MSpace.kWorld)
            n = _rt_unit(np.array([n.x, n.y, n.z]))
        except Exception:
            n = -d
        if n @ d > 0:
            n = -n
        return np.array([point.x, point.y, point.z]) * MM, n, path, fn

    def _on_plane(self, view, x, y, plane, near=None):
        """The pointer on a plane of the net (mm); None when the view looks
        along it, or when it lands farther than 3 x RT_JOIN from `near` (the
        scan under the pointer)."""
        pl = self.net.planes.get(plane)
        if pl is None:
            return None
        _, _, o, d = self._ray(view, x, y)
        k = d @ pl["n"]
        if abs(k) < 0.05:
            return None
        p = o + d * ((pl["o"] - o) @ pl["n"] / k)
        if near is not None and np.linalg.norm(p - near) > 3.0 * RT_JOIN:
            return None
        return p

    def _fit(self, hit):
        """The plane of the scan round a hit, as a plane of the net, or None."""
        if hit is None or np is None:
            return None
        p, n, path, fn = hit
        try:
            P, N, _ = self.pl.scan_data(path, fn)
            got = rt_fit_plane(P, N, p, n, self.reach, self.world)
        except Exception:
            traceback.print_exc()
            return None
        return got

    def _smooth_normal(self, hit):
        """The scan's normal round a hit (its facets' own are noise)."""
        p, n, path, fn = hit
        try:
            P, N, h = self.pl.scan_data(path, fn)
            r = max(1.0, 2.0 * h)
            idx = np.nonzero(np.abs(P[:, 0] - p[0]) < r)[0]
            m = (np.abs(P[idx, 1] - p[1]) < r) & (np.abs(P[idx, 2] - p[2]) < r)
            s = N[idx[m]].sum(axis=0)
            if np.linalg.norm(s) > 1e-9 and _rt_unit(s) @ n > 0.3:
                return _rt_unit(s)
        except Exception:
            pass
        return n

    def _pick(self, view, x, y):
        """What of the net is under the pointer."""
        scr = self._scr
        if scr is None:
            return None
        lx, ly = x / view.scale, (view.ph - 1 - y) / view.scale
        best = None
        for i, (sx, sy, see) in scr["nodes"].items():
            d = math.hypot(sx - lx, sy - ly)
            if see and d < CATCH and (best is None or d < best[0]):
                best = (d, ("node", i))
        if best is not None:
            return best[1]
        for (e, k), (sx, sy) in scr["mids"].items():
            d = math.hypot(sx - lx, sy - ly)
            if d < CATCH * 0.8 and (best is None or d < best[0]):
                best = (d, ("mid", e, k))
        if best is not None:
            return best[1]
        q = np.array([lx, ly])
        for e, S in scr["edges"].items():
            if len(S) < 2:
                continue
            A, D = S[:-1], np.diff(S, axis=0)
            t = np.clip(((q - A) * D).sum(axis=1) / np.maximum((D * D).sum(axis=1), 1e-12), 0.0, 1.0)
            d = np.linalg.norm(q - (A + t[:, None] * D), axis=1)
            d = d[np.isfinite(d)]
            if len(d) and d.min() < CATCH * 0.7 and (best is None or d.min() < best[0]):
                best = (float(d.min()), ("edge", e))
        if best is not None:
            return best[1]
        for key, S in scr["patches"]:
            if _rt_inside(q, S):
                return ("patch", key)
        return None

    # ---- the gesture
    def hover(self, view, x, y):
        self.hot = self._pick(view, x, y)
        hit = self._hit(view, x, y)
        self._pointer = None
        pl = self.net.planes.get(self.chain_plane) if self.chain is not None else None
        same = pl is not None and hit is not None and self.net.plane_agrees(self.chain_plane, hit[0], hit[1])
        if hit is not None:
            self._pointer = hit[0]
            if same and len(pl["hits"]) > 1:
                p = self._on_plane(view, x, y, self.chain_plane, hit[0])
                self._pointer = p if p is not None else hit[0]
        self._disc = None
        if self.plane_on and hit is not None and (self.hot is None or self.hot[0] == "patch"):
            if same and len(pl["hits"]) > 1:
                self._disc = (rt_on_planes(hit[0], [(pl["o"], pl["n"])])[0], pl["n"])
            elif time.time() - self._disc_at > 0.08:
                self._disc_at = time.time()
                self._disc = self._fit(hit)
        self._draw(view)
        return self.hot

    def press(self, view, x, y, shift=False, ctrl=False):
        """Shift held: the drag draws a straight curve; Shift or Ctrl at the
        press: a curve drawn from the point or curve under it (instead of
        moving or bending it)."""
        self._press = {"x": x, "y": y, "shift": shift, "free": bool(shift or ctrl),
                       "hot": self._pick(view, x, y), "hit": self._hit(view, x, y), "mode": None}
        return True

    def drag(self, view, x, y, shift=None):
        pr = self._press
        if pr is None:
            return
        if shift is not None:
            pr["shift"] = bool(shift)              # (Shift can be pressed or let go along the drag)
        if pr["mode"] is None:
            if math.hypot(x - pr["x"], y - pr["y"]) / view.scale < RT_DRAG_PX:
                return
            hot = pr["hot"]
            if hot is not None and hot[0] == "node" and not pr["free"]:
                self._push()
                pr["mode"], pr["node"] = "node", hot[1]
            elif hot is not None and hot[0] == "mid" and not pr["free"]:
                self._push()
                pr["mode"], pr["edge"], pr["k"] = "mid", hot[1], hot[2]
            elif hot is not None and hot[0] == "edge" and not pr["free"] and pr["hit"] is not None:
                self._push()
                pr["mode"], pr["edge"] = "mid", hot[1]
                pr["k"] = self._insert_mid(hot[1], pr["hit"][0])
            elif pr["hit"] is not None:
                pr["mode"], pr["pts"] = "stroke", [pr["hit"][0]]
            else:
                pr["mode"] = "none"
        hit = self._hit(view, x, y)
        if pr["mode"] == "node" and pr["node"] in self.net.nodes:
            ids = self.net.node_planes(pr["node"])
            p = self._on_plane(view, x, y, ids[0]) if ids else None
            if p is None and hit is not None:
                p = hit[0]
            if p is not None:
                self.net.nodes[pr["node"]]["p"] = np.array(p, float)
                if hit is not None:
                    self.net.nodes[pr["node"]]["n"] = hit[1]
                self.net.solve(self.surf)
        elif pr["mode"] == "mid" and pr["edge"] in self.net.edges:
            ids = self.net.edge_planes(pr["edge"])
            p = self._on_plane(view, x, y, ids[0]) if ids else None
            if p is None and hit is not None:
                p = hit[0]
            if p is not None:
                self.net.edges[pr["edge"]]["mid"][pr["k"]] = np.array(p, float)
                self.net.solve(self.surf)
        elif pr["mode"] == "stroke" and hit is not None:
            if np.linalg.norm(hit[0] - pr["pts"][-1]) > 0.05:
                pr["pts"].append(hit[0])
        if pr["mode"] == "stroke":
            # Shift: straight as seen, from the press to the pointer, laid on the scan along the view
            pr["line"] = self._seen_line(view, pr["x"], pr["y"], x, y) if pr["shift"] else None
        self._draw(view)

    def release(self, view, x, y, shift=None):
        pr, self._press = self._press, None
        if pr is None:
            return
        if shift is not None:
            pr["shift"] = bool(shift)
        if pr["mode"] is None:
            self.click(view, pr["x"], pr["y"], pr["hot"], pr["hit"])
        elif pr["mode"] in ("node", "mid"):
            self.net.settle(self.surf)
            self._commit(view)
        elif pr["mode"] == "stroke":
            self._stroke(view, x, y, pr)
        self.hot = self._pick(view, x, y)
        self._draw(view)

    def _insert_mid(self, e, p):
        """A middle point put in a curve where p is along it; its place in
        the curve's middle points."""
        E = self.net.edges[e]
        line = self.net.curves[e]["line"]
        at = lambda q: int(np.argmin(np.linalg.norm(line - q, axis=1)))
        k = at(p)
        place = sum(1 for m in E["mid"] if at(m) < k)
        E["mid"].insert(place, np.array(p, float))
        return place

    def _join(self, hot, keep=()):
        """The point of the net a click or a stroke's end lands on: the node
        under it, a new node on the curve under it, or None."""
        if hot is None:
            return None
        if hot[0] == "node" and hot[1] in self.net.nodes:
            return hot[1]
        if hot[0] in ("edge", "mid") and hot[1] in self.net.edges and self._pointer_on is not None:
            return self.net.split_edge(hot[1], self._pointer_on)
        return None

    def click(self, view, x, y, hot=None, hit=None):
        """A point of the line being drawn: on the scan (a new point, the
        line goes on), or on the net (it joins there and ends)."""
        if hot is None and hit is None:
            hot, hit = self._pick(view, x, y), self._hit(view, x, y)
        self._pointer_on = hit[0] if hit is not None else None
        if hit is None and (hot is None or hot[0] != "node"):
            self.end_chain()                      # (a click off the scan)
            self._commit(view)
            return None
        self._push()
        plane = self.chain_plane if self.plane_on else None
        tid = self._join(hot)
        free = tid is None
        if free:
            p, n = hit[0], self._smooth_normal(hit)
            if self.plane_on:
                if plane is not None and plane in self.net.planes and self.net.plane_agrees(plane, p, n):
                    plane = self.net.plane_hit(plane, p, n)
                else:
                    # another face: its plane, read round the click, then set by the clicks that follow
                    got = self._fit(hit)
                    plane = self.net.add_plane(got[0] if got else p, got[1] if got else n, self.world)
                    last = self.net.nodes.get(self.chain)
                    if last is not None and len(self.net.planes[plane]["hits"]) == 1 and last["n"] @ n > 0.82:
                        plane = self.net.plane_hit(plane, self.net.where(self.chain), last["n"])
                on = self._on_plane(view, x, y, plane, p)
                p = on if on is not None else p
            tid = self.net.add_node(p, n)
        made = None
        if self.chain is not None and self.chain in self.net.nodes and tid != self.chain:
            made = self.net.add_edge(self.chain, tid, plane=plane)
        ended = (not free) and self.chain is not None
        if ended or (self.chain is not None and tid == self.chain):
            self.chain = self.chain_plane = None
            self.net.purge()
        else:
            self.chain, self.chain_plane = tid, (plane if self.plane_on else None)
            self.net.purge([tid], [plane] if plane is not None else [])
        self.net.settle(self.surf, [made] if made is not None else ())
        self._commit(view)
        return tid

    def _seen_line(self, view, x0, y0, x1, y1, n=16):
        """The straight line on screen from (x0, y0) to (x1, y1), each of its
        points on the scan under it (mm): a section of the scan by a plane
        through the eye, straight on a flat face. None off the scan."""
        out = []
        for t in np.linspace(0.0, 1.0, n):
            hit = self._hit(view, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
            if hit is not None:
                out.append(hit[0])
        return np.array(out) if len(out) > 1 else None

    def _stroke(self, view, x, y, pr):
        """A curve drawn freehand: from where it was pressed to where it is
        released (each joined to the net when on it), through the few points
        that keep its shape; with Shift held, straight (no middle point)."""
        straight = bool(pr.get("shift"))
        if straight and pr.get("line") is None:
            pr["line"] = self._seen_line(view, pr["x"], pr["y"], x, y)
        pts = np.array(pr["line"] if straight and pr.get("line") is not None else pr["pts"], float)
        if len(pts) < 2 or _rt_along(pts)[-1] < 0.5:
            return
        self._push()
        self._pointer_on = pts[0]
        a = self._join(pr["hot"])
        if a is None:
            a = self.net.add_node(pts[0], self._smooth_normal(pr["hit"]))
        else:
            self.net.solve(self.surf)
            self._draw(view)
        hit = self._hit(view, x, y)
        self._pointer_on = pts[-1]
        b = self._join(self._pick(view, x, y))
        if b is None or b == a:
            b = self.net.add_node(pts[-1], self._smooth_normal(hit) if hit is not None else self.net.nodes[a]["n"])
        length = _rt_along(pts)[-1]
        mid = [m for m in rt_simplify(pts, max(0.3, 0.015 * length))
               if min(np.linalg.norm(m - pts[0]), np.linalg.norm(m - pts[-1])) > 0.25 * self.net.size]
        plane = None
        if self.plane_on:
            k = len(pts) // 2
            ro_hit = (pts[k], pr["hit"][1], pr["hit"][2], pr["hit"][3])
            got = self._fit(ro_hit)
            plane = self.net.add_plane(got[0], got[1], self.world) if got is not None else None
        made = self.net.add_edge(a, b, mid=mid, plane=plane)
        self.chain = self.chain_plane = None
        self.net.purge()
        self.net.settle(self.surf, [made] if made is not None else ())
        self._commit(view)

    def end_chain(self):
        self.chain = self.chain_plane = None
        self.net.purge()

    def wheel(self, view, x, y, steps):
        """The wheel over a curve: its spans, and the ring's."""
        hot = self.hot
        if hot is None or hot[0] not in ("edge", "mid") or not steps:
            return False
        before = self.net.dump()
        if self.net.spans(hot[1], 1 if steps > 0 else -1):
            self._undo.append(before)
            del self._redo[:]
            self.net.settle(self.surf)
            self._commit(view)
        else:
            self._say("These spans cannot change (a curve would have none, or a grid would break)")
        return True

    def key(self, name, view=None):
        if name == "esc":
            if self._press is not None:
                pr, self._press = self._press, None
                if pr["mode"] in ("node", "mid") and self._undo:
                    self.undo()
                    self._redo.pop()
                else:
                    self._draw(view)
            elif self.chain is not None:
                self.end_chain()
                self._commit(view)
            else:
                self.stop()
        elif name == "enter":
            self.end_chain()
            self._commit(view)
        elif name == "delete":
            self.delete(view)
        elif name == "undo":
            self.undo()
        elif name == "redo":
            self.redo()

    def delete(self, view=None):
        """Delete over a point: it goes (two curves through it become one);
        over a curve's middle point: that point; over a curve: the curve;
        inside a loop: the grid is emptied, or filled again."""
        hot = self.hot
        if hot is None:
            if self.chain is not None:
                self.end_chain()
                self._commit(view)
            return
        self._push()
        keep = [self.chain] if self.chain is not None else []
        held = [self.chain_plane] if self.chain_plane is not None else []
        if hot[0] == "node" and hot[1] in self.net.nodes:
            if hot[1] == self.chain:
                self.chain = self.chain_plane = None
                keep = held = []
            self.net.remove_node(hot[1], keep, held)
        elif hot[0] == "mid" and hot[1] in self.net.edges and hot[2] < len(self.net.edges[hot[1]]["mid"]):
            self.net.edges[hot[1]]["mid"].pop(hot[2])
        elif hot[0] == "edge" and hot[1] in self.net.edges:
            self.net.remove_edge(hot[1], keep, held)
        elif hot[0] == "patch":
            self.net.holes ^= {hot[1]}
        self.hot = None
        self.net.settle(self.surf)
        self._commit(view)

    def clear(self):
        self._push()
        self.net = RtNet(self.size)
        self.chain = self.chain_plane = self.hot = None
        self.net.solve(self.surf)
        self._commit()

    def set_size(self, size):
        self.size = self.net.size = float(size)

    # ---- its own undo
    def _push(self):
        self._undo.append(self.net.dump())
        del self._undo[:-100]
        del self._redo[:]

    def _restore(self, text):
        self.net = RtNet.load(text)
        self.net.size = self.size
        self.chain = self.chain_plane = self.hot = self._press = None
        self.net.solve(self.surf)
        self._commit()

    def undo(self):
        if self._undo:
            self._redo.append(self.net.dump())
            self._restore(self._undo.pop())

    def redo(self):
        if self._redo:
            self._undo.append(self.net.dump())
            self._restore(self._redo.pop())

    # ---- shown
    def _commit(self, view=None, save=True, draw=True):
        """After a change: the net kept in the scene, its mesh made again,
        the view drawn."""
        if save:
            try:
                if rt_group(False) is not None or self.net.edges:
                    rt_save_net(self.net)
                V, Q = self.net.mesh()
                rt_build_mesh(V, Q)
            except Exception:
                traceback.print_exc()
        self._say()
        self.changed.emit()
        if draw:
            self._draw(view if view is not None else self._view)

    def _follow_camera(self):
        view = self._view
        if view is None or self.overlay is None or not self.overlay.isVisible() or self._press is not None:
            return
        try:
            v = view.view
            key = (str(v.modelViewMatrix()), str(v.projectionMatrix()), v.portWidth(), v.portHeight())
        except Exception:
            return
        if self._cam == key:
            return
        first = self._cam is None
        self._cam = key
        if first:
            return
        try:
            view.scale = float(v.portWidth()) / max(view.widget.width(), 1)
            view.ph = v.portHeight()
            self._draw(view)
        except Exception:
            traceback.print_exc()

    def _seen(self, view, P, S, deep=()):
        """Which points are not behind the scan, from this view (`deep`:
        those held on a plane, which can lie well under the scan's skin)."""
        out = np.zeros(len(P), bool)
        for k in range(len(P)):
            if not np.isfinite(S[k]).all():
                continue
            x, y = S[k, 0] * view.scale, view.ph - 1 - S[k, 1] * view.scale
            ro, rd, o, d = self._ray(view, x, y)
            hit = self.pl._raycast(ro, rd, only=self.targets) if self.targets else None
            if hit is None:
                out[k] = True
                continue
            h = np.array([hit[3].x, hit[3].y, hit[3].z]) * MM
            out[k] = (h - o) @ d >= (P[k] - o) @ d - (4.0 * RT_SEE if k in deep else RT_SEE)
        return out

    def _draw(self, view=None):
        ov = self.overlay
        if view is None or ov is None:
            return
        if view is not self._view:
            self._view, self._cam = view, None
        net = self.net
        ov.cover(view.widget)
        ov.net_clear()
        ov.loops, ov.marker, ov.text, ov.axis, ov.paths, ov.dots, ov.rings, ov.disc = [], None, None, None, [], [], [], None
        scr = {"nodes": {}, "mids": {}, "edges": {}, "patches": []}
        ids = [i for i in net.nodes]
        if ids:
            P = np.array([net.pos.get(i, net.nodes[i]["p"]) for i in ids])
            S, _ = rt_screen(view, P)
            see = self._seen(view, P, S, set(k for k, i in enumerate(ids) if net.node_planes(i)))
            for i, s, ok in zip(ids, S, see):
                scr["nodes"][i] = (float(s[0]), float(s[1]), bool(ok))
        hot = self.hot
        for e, c in net.curves.items():
            if e not in net.edges:
                continue
            E = net.edges[e]
            a, b = scr["nodes"].get(E["a"]), scr["nodes"].get(E["b"])
            if not ((a and a[2]) or (b and b[2])):
                continue
            S, eye = rt_screen(view, c["line"])
            facing = (np.einsum("ij,ij->i", eye, c["dn"]) > -0.2) & np.isfinite(S).all(axis=1)
            S = S[facing]
            if len(S) < 2:
                continue
            scr["edges"][e] = S
            is_hot = hot is not None and hot[0] in ("edge", "mid") and hot[1] == e
            ov.lines.append((S, "hot" if is_hot else ("plane" if c["planes"] else "free")))
            if is_hot:
                m = S[len(S) // 2]
                ov.tags.append((float(m[0]), float(m[1]), str(E["n"]), "spans"))
                if E["mid"]:
                    M, _ = rt_screen(view, np.array(rt_on_planes(E["mid"], net._pl(c["planes"]))))
                    for k, s in enumerate(M):
                        if np.isfinite(s).all():
                            scr["mids"][(e, k)] = (float(s[0]), float(s[1]))
                            ov.knots.append((float(s[0]), float(s[1]), "mid"))
        for p in net.patches:
            nodes = [net.edges[e]["a"] if fwd else net.edges[e]["b"] for s in p["sides"] for e, fwd in s]
            if sum(1 for i in nodes if scr["nodes"].get(i, (0, 0, False))[2]) < 2:
                continue
            S, eye = rt_screen(view, p["line"])
            if not np.isfinite(S).all():
                continue
            area = 0.5 * float(np.sum(S[:-1, 0] * S[1:, 1] - S[1:, 0] * S[:-1, 1]))
            if area >= 0:                              # (seen from behind: y goes down on screen)
                continue
            scr["patches"].append((p["key"], S))
            is_hot = hot is not None and hot[0] == "patch" and hot[1] == p["key"]
            if p["hole"]:
                if is_hot:
                    ov.fills.append((S, "hole"))
                continue
            if not p["ok"]:
                ov.fills.append((S, "bad"))
                ov.lines.append((S, "bad"))
                c = S.mean(axis=0)
                sp = p["spans"]
                bad = "%d ≠ %d" % ((sp[0], sp[2]) if sp[0] != sp[2] else (sp[1], sp[3]))
                ov.tags.append((float(c[0]), float(c[1]), bad, "bad"))
                continue
            ov.fills.append((S, "hot" if is_hot else "grid"))
            X = p["grid"]
            rows = [X[j] for j in range(1, X.shape[0] - 1)] + [X[:, i] for i in range(1, X.shape[1] - 1)]
            if rows:
                L, _ = rt_screen(view, np.vstack(rows))
                k = 0
                for r in rows:
                    ov.inner.append(L[k:k + len(r)])
                    k += len(r)
        for i, (sx, sy, ok) in scr["nodes"].items():
            if ok:
                kind = "last" if i == self.chain else ("hot" if hot == ("node", i) else "node")
                ov.knots.append((sx, sy, kind))
        pr = self._press
        if pr is not None and pr.get("mode") == "stroke" and len(pr["pts"]) > 1:
            S, _ = rt_screen(view, pr["line"] if pr.get("shift") and pr.get("line") is not None else np.array(pr["pts"]))
            ov.lines.append((S[np.isfinite(S).all(axis=1)], "band"))
        elif self.chain is not None and self.chain in scr["nodes"] and self._pointer is not None:
            S, _ = rt_screen(view, np.array([net.pos.get(self.chain, net.nodes[self.chain]["p"]), self._pointer]))
            if np.isfinite(S).all():
                ov.lines.append((S, "band"))
                n = max(1, int(round(np.linalg.norm(self._pointer - net.pos.get(self.chain, self._pointer))
                                     / max(net.size, 1e-6))))
                ov.tags.append((float(S[1, 0]), float(S[1, 1]), str(n), "spans"))
        if self._disc is not None and self._press is None:
            o, n = self._disc
            t1 = _rt_unit(np.cross(n, [0.0, 0.0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0.0, 0.0]))
            t2 = np.cross(n, t1)
            ang = np.linspace(0.0, 2 * math.pi, 49)[:-1]
            ring = o + self.reach * (np.outer(np.cos(ang), t1) + np.outer(np.sin(ang), t2))
            S, _ = rt_screen(view, np.vstack([ring, o]))
            if np.isfinite(S).all():
                c = S[-1]
                ov.disc = ([(float(a), float(b)) for a, b in S[:-1]], (float(c[0]), float(c[1])),
                           float(np.max(np.linalg.norm(S[:-1] - c, axis=1))))
        self._scr = scr
        ov.update()

    # ---- Qt events
    def eventFilter(self, obj, ev):
        try:
            return self._handle(obj, ev)
        except Exception:
            traceback.print_exc()
            self._press = None
            return False

    def _key_name(self, ev):
        k, mods = ev.key(), ev.modifiers()
        ctrl, shift = bool(mods & QtCore.Qt.ControlModifier), bool(mods & QtCore.Qt.ShiftModifier)
        if k == QtCore.Qt.Key_Escape:
            return "esc"
        if k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            return "enter"
        if k in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            return "delete"
        if ctrl and k == QtCore.Qt.Key_Z:
            return "redo" if shift else "undo"
        if ctrl and k == QtCore.Qt.Key_Y:
            return "redo"
        return None

    def _handle(self, obj, ev):
        E = QtCore.QEvent
        t = ev.type()
        if not self.on:
            return False
        if t in (E.ShortcutOverride, E.KeyPress):
            name = self._key_name(ev)
            if name is None:
                return False
            view = view_under_pointer()
            if view is None:
                return False                      # (the keys are the tool's only with the pointer over a view)
            if t == E.ShortcutOverride:
                ev.accept()
                return True
            self.key(name, view)
            return True
        if t not in (E.MouseMove, E.MouseButtonPress, E.MouseButtonRelease, E.MouseButtonDblClick, E.Wheel):
            return False
        if not isinstance(obj, QtWidgets.QWidget):
            return False
        mods = ev.modifiers()
        if t == E.MouseButtonPress and mods & QtCore.Qt.AltModifier:
            self._nav = True                      # Alt: Maya's camera, from the press to the release
        if self._nav:
            if t == E.MouseButtonRelease and ev.buttons() == QtCore.Qt.NoButton:
                self._nav = False
            return False
        if self._swallow and t in (E.MouseButtonRelease, E.MouseButtonDblClick):
            if t == E.MouseButtonRelease:
                self._swallow = False
            return True
        view = view_under_pointer()
        if view is None or not (obj is view.widget or view.widget.isAncestorOf(obj)):
            return False
        x, y = view.port(view.widget.mapFromGlobal(QtGui.QCursor.pos()))
        if t == E.Wheel:
            if self.hot is None or self.hot[0] not in ("edge", "mid") or mods & QtCore.Qt.AltModifier:
                return False                      # (elsewhere the wheel is the camera's)
            d = ev.angleDelta().y()
            self.wheel(view, x, y, 1 if d > 0 else (-1 if d < 0 else 0))
            return True
        left = ev.button() == QtCore.Qt.LeftButton
        if t == E.MouseMove:
            if self._press is not None:
                self.drag(view, x, y, bool(mods & QtCore.Qt.ShiftModifier))
                return True
            if ev.buttons() == QtCore.Qt.NoButton:
                self.hover(view, x, y)
            return False
        if t in (E.MouseButtonPress, E.MouseButtonDblClick):
            if left:
                return self.press(view, x, y, bool(mods & QtCore.Qt.ShiftModifier),
                                  bool(mods & QtCore.Qt.ControlModifier))
            if self.chain is not None or self._press is not None:
                # another button while a line is drawn: the line ends there
                self.key("esc" if self._press is not None else "enter", view)
                self._swallow = True
                return True
            return False
        if t == E.MouseButtonRelease and left and self._press is not None:
            self.release(view, x, y, bool(mods & QtCore.Qt.ShiftModifier))
            return True
        return False


def _rt_inside(q, S):
    """Is the screen point q inside the outline S."""
    x, y = S[:-1, 0], S[:-1, 1]
    x2, y2 = S[1:, 0], S[1:, 1]
    cross = ((y > q[1]) != (y2 > q[1])) & (q[0] < (x2 - x) * (q[1] - y) / np.where(y2 == y, 1e-12, y2 - y) + x)
    return bool(cross.sum() % 2)


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------
STYLE = """
QWidget#formePlace { background: #17191D; }
QWidget#formePlace QLabel { color: #9AA1AB; font-size: 11px; }
QWidget#formePlace QLabel#title { color: #F2F3F5; font-size: 13px; font-weight: 600; }
QWidget#formePlace QLabel#logo { background: #F2F3F5; color: #0F1114; font-weight: 800; font-size: 14px;
    border-radius: 6px; min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px; }
QWidget#formePlace QLabel#status { color: #FFCF5A; font-size: 11px; }
QWidget#formePlace QLabel#section { color: #9AA1AB; font-size: 10px; letter-spacing: 1px; }
QWidget#formePlace QPushButton#tool { background: #17191D; color: #F2F3F5; border: 1px solid #2A2E35;
    border-radius: 8px; padding: 9px 10px; text-align: left; font-size: 11px; font-weight: 600; letter-spacing: 1px; }
QWidget#formePlace QPushButton#tool:hover { background: #25292F; }
QWidget#formePlace QPushButton#tool:checked { background: #25292F; border: 1px solid #F2F3F5; }
QWidget#formePlace QPushButton#chip { background: #0F1114; color: #9AA1AB; border: 1px solid #2A2E35;
    border-radius: 6px; padding: 5px 8px; font-size: 10.5px; }
QWidget#formePlace QPushButton#chip:hover { color: #F2F3F5; }
QWidget#formePlace QPushButton#chip:checked { color: #0F1114; background: #F2F3F5; border: 1px solid #F2F3F5; }
QWidget#formePlace QPushButton#chip:disabled { color: #4A4F57; }
QWidget#formePlace QPushButton#orange { background: #FF6B0D; color: #0F1114; border: none;
    border-radius: 8px; padding: 8px 10px; font-size: 11px; font-weight: 700; letter-spacing: 1px; }
QWidget#formePlace QPushButton#orange:hover { background: #FF8A3D; }
QWidget#formePlace QDoubleSpinBox, QWidget#formePlace QSpinBox { background: #0F1114; color: #F2F3F5;
    border: 1px solid #2A2E35; border-radius: 6px; padding: 3px 6px; min-width: 64px; }
QWidget#formePlace QCheckBox { color: #E4E7EB; font-size: 11px; spacing: 7px; }
QWidget#formePlace QListWidget#library { background: #0F1114; color: #9AA1AB; border: 1px solid #2A2E35;
    border-radius: 8px; font-size: 10px; }
QWidget#formePlace QListWidget#library::item:selected { background: #25292F; color: #F2F3F5; }
QWidget#formePlace QTabWidget::pane { border: none; }
QWidget#formePlace QTabBar::tab { background: #0F1114; color: #9AA1AB; border: 1px solid #2A2E35;
    padding: 6px 14px; font-size: 10.5px; font-weight: 600; letter-spacing: 1px; margin-right: 4px;
    border-radius: 6px; }
QWidget#formePlace QTabBar::tab:selected { background: #F2F3F5; color: #0F1114; border: 1px solid #F2F3F5; }
QWidget#formePlace QFrame#line { background: #2A2E35; max-height: 1px; min-height: 1px; }
QWidget#formePlace QLabel#help { color: #9AA1AB; font-size: 10.5px; }
"""


class Window(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super(Window, self).__init__(parent or _maya_window())
        self.setObjectName("formePlace")
        self.setWindowFlags(QtCore.Qt.Tool)
        self.setWindowTitle("Forme Place " + VERSION)
        self.setStyleSheet(STYLE)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setAttribute(QtCore.Qt.WA_StyledBackground)
        self.tool = Placer(self)
        self.tool.status.connect(self._status)
        self.tool.stopped.connect(self._stopped)
        self.retopo = Retopo(self.tool, self)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(8)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName("tabs")
        place = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(place)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)
        head = QtWidgets.QHBoxLayout()
        logo = QtWidgets.QLabel("F")
        logo.setObjectName("logo")
        logo.setAlignment(QtCore.Qt.AlignCenter)
        title = QtWidgets.QLabel("Forme Place")
        title.setObjectName("title")
        head.addWidget(logo)
        head.addWidget(title)
        head.addStretch(1)
        outer.addLayout(head)
        outer.addWidget(self.tabs)
        self.tabs.addTab(place, "PLACE")

        self.buttons = {}
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        for kind, label in (("cube", "CUBE"), ("cylinder", "CYLINDER"), ("slot", "SLOT"), ("plane", "PLANE")):
            b = QtWidgets.QPushButton(label)
            b.setObjectName("tool")
            b.setCheckable(True)
            b.clicked.connect(lambda on, k=kind: self._pick(k, on))
            self.buttons[kind] = b
            row.addWidget(b)
        lay.addLayout(row)

        self.status = QtWidgets.QLabel("Pick a tool")
        self.status.setObjectName("status")
        lay.addWidget(self.status)
        lay.addWidget(self._line())

        form = QtWidgets.QGridLayout()
        form.setVerticalSpacing(6)
        self.grid = self._spin(self.tool.grid, 0.0, 1000.0, 0.1)
        self.csize = self._spin(self.tool.click_size, 0.001, 100000.0, 0.5)
        self.sides = QtWidgets.QSpinBox()
        self.sides.setRange(3, 256)
        self.sides.setValue(self.tool.sides)
        for r, (text, w) in enumerate((("Grid step (0: off)", self.grid), ("Click size", self.csize),
                                       ("Cylinder sides", self.sides))):
            form.addWidget(QtWidgets.QLabel(text), r, 0)
            form.addWidget(w, r, 1)
        lay.addLayout(form)
        self.snap = QtWidgets.QCheckBox("Snap to points")
        self.snap.setChecked(True)
        self.scans = QtWidgets.QCheckBox("Cylinder: read round parts on scans")
        self.scans.setChecked(np is not None)
        self.scans.setEnabled(np is not None)
        if np is None:
            self.scans.setToolTip("Needs numpy")
        for w in (self.snap, self.scans):
            lay.addWidget(w)
            w.toggled.connect(self._settings)
        for w in (self.grid, self.csize, self.sides):
            w.valueChanged.connect(self._settings)
        lay.addWidget(self._line())

        # the scan (Forme's reference)
        srow = QtWidgets.QHBoxLayout()
        srow.setSpacing(6)
        imp = QtWidgets.QPushButton("IMPORT SCAN")
        imp.setObjectName("tool")
        imp.setToolTip("Import the scan Forme has open, directly (grey, locked, replaces the one there "
                       "was). Shift+click: pick another file")
        imp.clicked.connect(lambda *_: self._import_scan(
            forme=not (QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ShiftModifier)))
        srow.addWidget(imp)
        other = QtWidgets.QPushButton("\u2026")
        other.setObjectName("chip")
        other.setToolTip("Import another mesh as the scan")
        other.clicked.connect(lambda *_: self._import_scan(forme=False))
        srow.addWidget(other)
        self.scan_chips = {}
        for key, label, tip in (("shown", "Shown", "Show / hide the scan"),
                                ("ghost", "Ghost", "Ghost: seen through, the part inside it shows"),
                                ("locked", "Locked", "Locked: it cannot be picked or moved (the tools still read it)")):
            b = QtWidgets.QPushButton(label)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setToolTip(tip)
            b.clicked.connect(lambda on, k=key: self._scan_chip(k, on))
            self.scan_chips[key] = b
            srow.addWidget(b)
        rm = QtWidgets.QPushButton("\u2715")
        rm.setObjectName("chip")
        rm.setToolTip("Remove the scan")
        rm.clicked.connect(self._remove_scan)
        self.scan_chips["remove"] = rm
        srow.addWidget(rm)
        lay.addLayout(srow)
        orange = QtWidgets.QPushButton("ORANGE SEE-THROUGH ON SELECTION")
        orange.setObjectName("orange")
        orange.setToolTip("An orange transparent material on the selected meshes (or faces)")
        orange.clicked.connect(self._orange)
        lay.addWidget(orange)
        self._scan_ui()

        # the Library (Forme's): tiles, a click arms placing, a drag drops it
        lay.addWidget(self._line())
        lrow = QtWidgets.QHBoxLayout()
        self.lib_btn = QtWidgets.QPushButton("LIBRARY")
        self.lib_btn.setObjectName("tool")
        self.lib_btn.setCheckable(True)
        self.lib_btn.setToolTip("Samples (a bolt, a rivet, a vent, a boss) placed with clicks on the faces")
        self.lib_btn.toggled.connect(self._library_toggle)
        lrow.addWidget(self.lib_btn)
        self.lib_save = QtWidgets.QPushButton("Save selection")
        self.lib_save.setObjectName("chip")
        self.lib_save.setToolTip("Save the selected objects as a new sample")
        self.lib_save.clicked.connect(self._library_save)
        lrow.addWidget(self.lib_save)
        lay.addLayout(lrow)
        self.lib = QtWidgets.QListWidget()
        self.lib.setObjectName("library")
        self.lib.setViewMode(QtWidgets.QListView.IconMode)
        self.lib.setIconSize(QtCore.QSize(THUMB, THUMB))
        self.lib.setGridSize(QtCore.QSize(THUMB + 16, THUMB + 26))
        self.lib.setMovement(QtWidgets.QListView.Static)
        self.lib.setResizeMode(QtWidgets.QListView.Adjust)
        self.lib.setDragEnabled(False)
        self.lib.setMinimumHeight((THUMB + 26) * 2 + 8)
        self.lib.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.lib.customContextMenuRequested.connect(self._library_menu)
        self.lib.itemPressed.connect(self._library_pressed)
        self.lib.hide()
        self.lib_save.hide()
        lay.addWidget(self.lib)
        self.lib_opts = QtWidgets.QWidget()
        arow = QtWidgets.QHBoxLayout(self.lib_opts)
        arow.setContentsMargins(0, 0, 0, 0)
        arow.setSpacing(6)
        self.align = QtWidgets.QCheckBox("Align to world")
        self.align.setToolTip("Round the face's slope to the world's planes (a face 3 degrees off the "
                              "ground counts as the ground), its normal averaged under the sample")
        self.align_step = QtWidgets.QComboBox()
        self.align_step.addItems(["15\u00b0", "45\u00b0", "90\u00b0", "Custom"])
        self.align_step.setCurrentIndex(2)
        self.align_deg = QtWidgets.QDoubleSpinBox()
        self.align_deg.setRange(0.5, 90.0)
        self.align_deg.setDecimals(1)
        self.align_deg.setSuffix("\u00b0")
        self.align_deg.setValue(30.0)
        self.align_deg.setEnabled(False)
        for wd in (self.align, self.align_step, self.align_deg):
            arow.addWidget(wd)
        arow.addStretch(1)
        self.align.toggled.connect(self._settings)
        self.align_step.currentIndexChanged.connect(self._align_step)
        self.align_deg.valueChanged.connect(self._settings)
        self.lib_opts.hide()
        lay.addWidget(self.lib_opts)
        lay.addWidget(self._line())
        tips = QtWidgets.QLabel("Drag the base, release, move for the height, click.\n"
                                "Cube with a scan: drawn facing the view, its depth\n"
                                "read on the scan, both ways from its middle.\n"
                                "Slot: drag end to end, move for the width, click,\n"
                                "then the height.  Plane: drag it.\n"
                                "On a scan, Cylinder: drag across a hole or a boss,\n"
                                "rim to rim: its exact cylinders are placed.\n"
                                "Click: a shape of the click size.\n"
                                "Alt: camera.  Ctrl: grid only.  Esc: cancel.")
        tips.setObjectName("help")
        lay.addWidget(tips)
        lay.addStretch(1)
        self.tabs.addTab(self._rebuild_page(), "REBUILD")
        self.tabs.addTab(self._retopo_page(), "RETOPO")

    # ---- the Retopo tab
    def _retopo_page(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)
        self.rt_btn = QtWidgets.QPushButton("DRAW NET")
        self.rt_btn.setObjectName("tool")
        self.rt_btn.setCheckable(True)
        self.rt_btn.setToolTip("Draw curves on the scan: every loop with four corners fills with quads")
        self.rt_btn.toggled.connect(self._retopo_toggle)
        lay.addWidget(self.rt_btn)
        self.rt_status = QtWidgets.QLabel("Curves drawn on the scan, their loops filled with quads")
        self.rt_status.setObjectName("status")
        self.rt_status.setWordWrap(True)
        lay.addWidget(self.rt_status)
        lay.addWidget(self._line())
        self.rt_plane = QtWidgets.QCheckBox("Plane constraint")
        self.rt_plane.setToolTip("A curve stays on the plane read on the scan under it: flat faces stay flat, "
                                 "and the curve between two planes is the line where they meet")
        lay.addWidget(self.rt_plane)
        form = QtWidgets.QGridLayout()
        form.setVerticalSpacing(6)
        self.rt_size = self._spin(RT_SIZE, 0.1, 1000.0, 0.5)
        self.rt_reach = self._spin(RT_PLANE_REACH, 0.5, 100.0, 0.5)
        self.rt_world = self._spin(RT_PLANE_WORLD, 0.0, 45.0, 0.5)
        for r, (text, wd) in enumerate((("Quad size (mm)", self.rt_size),
                                        ("Plane: read round the click (mm)", self.rt_reach),
                                        ("Plane: square to the world under (\u00b0)", self.rt_world))):
            form.addWidget(QtWidgets.QLabel(text), r, 0)
            form.addWidget(wd, r, 1)
        lay.addLayout(form)
        for wd in (self.rt_size, self.rt_reach, self.rt_world):
            wd.valueChanged.connect(self._retopo_settings)
        self.rt_plane.toggled.connect(self._retopo_settings)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        for label, tip, fn in (("Undo", "The net's last change back (Ctrl+Z over the view)", self.retopo.undo),
                               ("Redo", "Ctrl+Shift+Z over the view", self.retopo.redo),
                               ("Extract mesh", "Copy the quads out as a plain object (Retopo1...)", self._retopo_extract),
                               ("Clear", "Empty the net (Undo brings it back)", self.retopo.clear)):
            c = QtWidgets.QPushButton(label)
            c.setObjectName("chip")
            c.setToolTip(tip)
            c.clicked.connect(lambda *_, f=fn: self._retopo_do(f))
            row.addWidget(c)
        lay.addLayout(row)
        self.rt_count = QtWidgets.QLabel("")
        lay.addWidget(self.rt_count)
        lay.addWidget(self._line())
        tips = QtWidgets.QLabel("Click on the scan: a point; click again: a curve.\n"
                                "Drag: a curve drawn freehand; Shift held: a straight one.\n"
                                "From a point or a curve: Shift+drag (straight), Ctrl+drag (freehand).\n"
                                "Click a point or a curve of the net: join it, end the line.\n"
                                "Enter, right click or a double click: end the line.\n"
                                "A loop with four corners fills with quads.\n"
                                "Wheel over a curve: its spans (the whole ring follows).\n"
                                "Drag a point: move it.  Drag a curve: bend it.\n"
                                "Delete over a point, a curve, a grid: remove it.\n"
                                "Alt: camera.  Ctrl+Z: the net's undo.  Esc: stop.")
        tips.setObjectName("help")
        lay.addWidget(tips)
        lay.addStretch(1)
        self.retopo.status.connect(self.rt_status.setText)
        self.retopo.stopped.connect(lambda: self.rt_btn.setChecked(False))
        self.retopo.changed.connect(self._retopo_count)
        return page

    def _retopo_settings(self, *_):
        t = self.retopo
        t.set_size(self.rt_size.value())
        t.plane_on, t.reach, t.world = self.rt_plane.isChecked(), self.rt_reach.value(), self.rt_world.value()
        if not t.plane_on:
            t.chain_plane = None
        if t.on:
            t._say()

    def _retopo_toggle(self, on):
        if on:
            for b in self.buttons.values():
                b.setChecked(False)
            self._retopo_settings()
            try:
                self.retopo.start()
            except Exception as e:
                traceback.print_exc()
                self.rt_status.setText("Retopo failed to start: %s" % e)
                self.rt_btn.setChecked(False)
        else:
            self.retopo.stop()

    def _retopo_do(self, fn):
        try:
            if not self.retopo.on and fn is not self._retopo_extract:
                self.rt_status.setText("DRAW NET first")
                return
            fn()
        except Exception as e:
            traceback.print_exc()
            self.rt_status.setText(str(e))

    def _retopo_extract(self):
        if self.retopo.on:
            self.retopo.stop()
        got = rt_extract()
        self.rt_status.setText("Copied out as %s" % got.split("|")[-1] if got else "No quads yet")

    def _retopo_count(self):
        grids, quads, bad = self.retopo.counts()
        text = "%d grid%s \u00b7 %d quads" % (grids, "" if grids == 1 else "s", quads)
        if bad:
            text += " \u00b7 %d loop%s in red: facing sides differ" % (bad, "" if bad == 1 else "s")
        self.rt_count.setText(text)

    # ---- the Rebuild tab
    def _rebuild_page(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)
        info = QtWidgets.QLabel("Reads the scan (or the selected mesh) as it would be\n"
                                "rebuilt by hand. First the planes of the world (white\n"
                                "n-gons); then, in what is left, the round walls\n"
                                "(violet) and the tilted planes. Small holding bevels\n"
                                "are kept as green edges for a bevel at the end, form\n"
                                "bevels are rebuilt in blue as a bevel of 8 segments.")
        info.setObjectName("help")
        lay.addWidget(info)
        form = QtWidgets.QGridLayout()
        form.setVerticalSpacing(6)
        self.rb_tol = self._spin(RB_PLANE_TOL, 1.0, 20.0, 0.5)
        self.rb_hold = self._spin(RB_HOLD_R, 0.1, 20.0, 0.5)
        self.rb_seg = QtWidgets.QSpinBox()
        self.rb_seg.setRange(1, 32)
        self.rb_seg.setValue(RB_SEGMENTS)
        self.rb_simp = self._spin(RB_SIMPLIFY, 0.1, 5.0, 0.1)
        self.rb_area = self._spin(RB_MIN_PLANE, 1.0, 10000.0, 5.0)
        self.rb_detail = self._spin(RB_DETAIL, 0.0, 50.0, 0.5)
        for r, (text, wd) in enumerate((("Plane: degrees from the world", self.rb_tol),
                                        ("Holding bevel under (mm)", self.rb_hold),
                                        ("Form bevel segments", self.rb_seg),
                                        ("Outline tolerance (mm)", self.rb_simp),
                                        ("Smallest plane (mm\u00b2)", self.rb_area),
                                        ("Plane runs under details lower than (mm)", self.rb_detail))):
            form.addWidget(QtWidgets.QLabel(text), r, 0)
            form.addWidget(wd, r, 1)
        lay.addLayout(form)
        go = QtWidgets.QPushButton("REBUILD")
        go.setObjectName("tool")
        go.setToolTip("Read the scan (or the selected mesh) and build its planes, edges and bevels "
                      "under Forme_Rebuild (one undo)")
        go.clicked.connect(self._rebuild)
        lay.addWidget(go)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.rb_show = {}
        for part, label in (("closed", "Closed"), ("hold", "Green edges"), ("red", "Missing"),
                            ("planes", "Planes"), ("form", "Blue bevels"), ("round", "Cylinders")):
            if part == "planes":
                lay.addLayout(row)
                row = QtWidgets.QHBoxLayout()
                row.setSpacing(6)
            c = QtWidgets.QPushButton(label)
            c.setObjectName("chip")
            c.setCheckable(True)
            c.setChecked(part in ("closed", "hold"))
            if part == "red":
                c.setToolTip("Show in red, on the scan, what the separate blocks do not draw")
            elif part == "closed":
                c.setToolTip("The whole reconstruction as one closed object (the blocks below are its separate parts)")
            c.toggled.connect(lambda on, p=part: rebuild_show(p, on))
            self.rb_show[part] = c
            row.addWidget(c)
        clear = QtWidgets.QPushButton("Clear")
        clear.setObjectName("chip")
        clear.clicked.connect(lambda *_: rebuild_clear())
        row.addWidget(clear)
        lay.addLayout(row)
        self.rb_status = QtWidgets.QLabel("")
        self.rb_status.setObjectName("status")
        self.rb_status.setWordWrap(True)
        lay.addWidget(self.rb_status)
        lay.addStretch(1)
        return page

    def _rebuild(self):
        def say(text):
            self.rb_status.setText(text)
            QtWidgets.QApplication.processEvents()
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res = rebuild_scan(tol=self.rb_tol.value(), hold_r=self.rb_hold.value(), segments=self.rb_seg.value(),
                               simplify=self.rb_simp.value(), min_area=self.rb_area.value(),
                               detail=self.rb_detail.value(), log=say)
            on = ("closed", "hold") if res.get("closed") else ("planes", "hold", "form", "round")
            for part, c in self.rb_show.items():
                c.setChecked(part in on)
        except Exception as e:
            traceback.print_exc()
            say("Rebuild failed: %s" % e)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _line(self):
        f = QtWidgets.QFrame()
        f.setObjectName("line")
        return f

    def _spin(self, value, lo, hi, step):
        s = QtWidgets.QDoubleSpinBox()
        s.setDecimals(3)
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setValue(value)
        return s

    def _settings(self, *_):
        t = self.tool
        t.grid, t.click_size, t.sides = self.grid.value(), self.csize.value(), self.sides.value()
        t.snap_points, t.read_scans = self.snap.isChecked(), self.scans.isChecked()
        if hasattr(self, "align"):
            t.align = self.align.isChecked()
            i = self.align_step.currentIndex()
            t.align_step = (15.0, 45.0, 90.0)[i] if i < 3 else self.align_deg.value()

    def _pick(self, kind, on):
        for k, b in self.buttons.items():
            b.setChecked(on and k == kind)
        if on:
            self.rt_btn.setChecked(False)
            self._settings()
            self.tool.start(kind)
        else:
            self.tool.stop()

    def _status(self, text):
        self.status.setText(text)

    def _align_step(self, *_):
        self.align_deg.setEnabled(self.align_step.currentIndex() == 3)
        self._settings()

    def _library_toggle(self, on):
        self.lib.setVisible(on)
        self.lib_save.setVisible(on)
        self.lib_opts.setVisible(on)
        if on:
            self._library_fill()
        self.adjustSize()

    def _library_fill(self):
        self.lib.clear()
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            for name, src in library_samples():
                it = QtWidgets.QListWidgetItem(QtGui.QIcon(sample_thumb(name, src)), name)
                it.setData(QtCore.Qt.UserRole, src if not callable(src) else "builtin:" + name)
                it.setToolTip(name if callable(src) else name + " \u00b7 right click: delete")
                self.lib.addItem(it)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

    def _library_source(self, it):
        v = it.data(QtCore.Qt.UserRole)
        if isinstance(v, str) and v.startswith("builtin:"):
            return dict(BUILTIN).get(v[8:])
        return v

    def _library_pressed(self, it):
        if QtWidgets.QApplication.mouseButtons() != QtCore.Qt.LeftButton:
            return
        for b in self.buttons.values():
            b.setChecked(False)
        self.rt_btn.setChecked(False)
        self._settings()
        try:
            self.tool.arm(it.text(), self._library_source(it), drop=True)
        except Exception as e:
            self._status("Sample failed: %s" % e)

    def _library_menu(self, pos):
        it = self.lib.itemAt(pos)
        src = self._library_source(it) if it else None
        if not it or callable(src) or not src:
            return
        menu = QtWidgets.QMenu(self)
        act = menu.addAction("Delete " + it.text())
        if menu.exec_(self.lib.mapToGlobal(pos)) is act:
            delete_sample(src)
            self._library_fill()

    def _library_save(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Save selection", "Sample name:", text="Sample")
        if not ok:
            return
        try:
            save_sample(name)
            self._status("Saved " + name)
        except Exception as e:
            self._status(str(e))
        self._library_fill()

    def _scan_ui(self):
        st = scan_state()
        for k, b in self.scan_chips.items():
            b.setEnabled(st is not None)
        if st is not None:
            for k, on in zip(("shown", "ghost", "locked"), st):
                self.scan_chips[k].setChecked(on)
        else:
            for k in ("shown", "ghost", "locked"):
                self.scan_chips[k].setChecked(False)

    def _import_scan(self, forme=True):
        path = None
        if forme:
            path = forme_scan_path()
            if path is None:
                self._status("Forme has no scan open: pick a file")
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            got = import_scan(path)
        except Exception as e:
            got = None
            self._status("Import failed: %s" % e)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if got:
            n = cmds.polyEvaluate(got, face=True)
            src = cmds.getAttr(got + ".formeScan") if cmds.attributeQuery("formeScan", node=got, exists=True) else ""
            self._status("%s \u00b7 %s faces (\u2715 removes it)" % (os.path.basename(src) or "Scan",
                                                                 n if isinstance(n, int) else "?"))
        self.tool.refresh_meshes()
        self._scan_ui()

    def _scan_chip(self, key, on):
        scan_set(**{key: on})
        self.tool.refresh_meshes()
        self._scan_ui()

    def _remove_scan(self):
        remove_scan()
        self.tool.refresh_meshes()
        self._scan_ui()
        self._status("Scan removed")

    def _orange(self):
        got = orange_shader()
        self._status("Orange on %d mesh(es)" % len(got) if got else "Select meshes (or faces) first")

    def _stopped(self):
        for b in self.buttons.values():
            b.setChecked(False)
        self.status.setText("Pick a tool")

    def closeEvent(self, ev):
        self.retopo.stop()
        self.tool.stop()
        super(Window, self).closeEvent(ev)


_window = None


def show(tool=None):
    """Open the window (one at a time), with a tool picked: "cube" or
    "cylinder"."""
    global _window
    try:
        if _window is not None:
            _window.close()
    except Exception:
        pass
    _window = Window()
    _window.show()
    if tool in ("cube", "cylinder", "slot", "plane"):
        _window._pick(tool, True)
    elif tool == "library":
        _window.lib_btn.setChecked(True)
    elif tool == "retopo":
        _window.tabs.setCurrentIndex(2)
        _window.rt_btn.setChecked(True)
    return _window


# --------------------------------------------------------------------------
# The shelf
# --------------------------------------------------------------------------
SHELF = "Forme"
# label, icon, tooltip, the tool picked
BUTTONS = [
    ("Forme Place", "forme_place", "Forme Place: the window", None),
    ("Cube", "forme_cube", "Forme Place: Cube on a face (drag the base, then the height)", "cube"),
    ("Cylinder", "forme_cylinder",
     "Forme Place: Cylinder on a face (drag the radius, then the height); on a scan, drag across a round part",
     "cylinder"),
    ("Slot", "forme_slot", "Forme Place: Slot (drag end to end, then its width, then its height)", "slot"),
    ("Plane", "forme_plane", "Forme Place: Plane on a face or the grid (drag it)", "plane"),
    ("Library", "forme_library", "Forme Place: Library (click a sample, then click on faces; [ ] turn, "
     "Ctrl turn, Shift scale, Esc done)", "library"),
]


def _command(tool):
    arg = "" if tool is None else repr(tool)
    return "import importlib, forme_place\nimportlib.reload(forme_place)\nforme_place.show(%s)" % arg


def write_install(version_dir, src=None):
    """Writes the script, the icons and the shelf file under a Maya version's
    user folder (Documents/maya/2027): needs no running Maya. The shelf shows
    at Maya's next start."""
    import base64
    import shutil
    src = os.path.abspath(src or __file__)
    if src.endswith((".pyc", ".pyo")):
        src = src[:-1]
    dirs = {k: os.path.join(version_dir, *sub) for k, sub in
            (("scripts", ("scripts",)), ("icons", ("prefs", "icons")), ("shelves", ("prefs", "shelves")))}
    for d in dirs.values():
        if not os.path.isdir(d):
            os.makedirs(d)
    dst = os.path.join(dirs["scripts"], "forme_place.py")
    if os.path.normcase(src) != os.path.normcase(os.path.abspath(dst)):
        shutil.copy(src, dst)
    for name, data in ICONS.items():
        with open(os.path.join(dirs["icons"], name), "wb") as f:
            f.write(base64.b64decode(data))
    mel_lines = ["global proc shelf_%s () {" % SHELF, "    global string $gBuffStr;",
                 "    global string $gBuffStr0;", "    global string $gBuffStr1;", ""]
    for label, icon, tip, tool in BUTTONS:
        cmd = _command(tool).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        mel_lines += [
            "    shelfButton", "        -enableCommandRepeat 1", "        -enable 1",
            '        -width 35', '        -height 35', '        -manage 1', '        -visible 1',
            '        -label "%s"' % label, '        -annotation "%s"' % tip,
            '        -image "%s.png"' % icon, '        -image1 "%s.png"' % icon,
            '        -style "iconOnly"', '        -sourceType "python"',
            '        -command "%s"' % cmd, "    ;"]
    mel_lines.append("}")
    path = os.path.join(dirs["shelves"], "shelf_%s.mel" % SHELF)
    with open(path, "w") as f:
        f.write("\n".join(mel_lines) + "\n")
    return dict(dirs, script=dst, shelf=path)


def install():
    """In a running Maya: the files written (as write_install), the "Forme"
    shelf made again and shown now, the window opened."""
    version_dir = os.path.dirname(os.path.normpath(cmds.internalVar(userPrefDir=True)))
    out = write_install(version_dir)
    top = mel.eval("$formeTmp = $gShelfTopLevel")
    if cmds.shelfLayout(SHELF, exists=True):
        cmds.deleteUI(SHELF, layout=True)
    shelf = cmds.shelfLayout(SHELF, parent=top)
    for label, icon, tip, tool in BUTTONS:
        cmds.shelfButton(parent=shelf, label=label, annotation=tip, image=icon + ".png", image1=icon + ".png",
                         style="iconOnly", sourceType="python", command=_command(tool))
    cmds.tabLayout(top, edit=True, selectTab=SHELF)
    # saved now and at each exit like Maya's own shelves
    cmds.saveShelf(shelf, os.path.join(out["shelves"], "shelf_" + SHELF))
    return out


def onMayaDroppedPythonFile(*_):
    """Dragged onto the viewport: installed (shelf "Forme"), then opened."""
    install()
    show()


# --------------------------------------------------------------------------
# A played session, to check the tool in a real Maya
# --------------------------------------------------------------------------
def lathe(profile, segs=360, step=0.25):
    """A dense mesh turned round Y (a synthetic scan): the profile [(r, y)]
    from the axis out, resampled every `step`. Vertices (n x 3), faces."""
    pr = []
    for (r0, y0), (r1, y1) in zip(profile[:-1], profile[1:]):
        k = max(1, int(round(math.hypot(r1 - r0, y1 - y0) / step)))
        pr += [(r0 + (r1 - r0) * i / float(k), y0 + (y1 - y0) * i / float(k)) for i in range(k)]
    pr.append(profile[-1])
    verts = [(0.0, pr[0][1], 0.0)]
    for r, y in pr[1:]:
        verts += [(r * math.cos(2 * math.pi * a / segs), y, r * math.sin(2 * math.pi * a / segs))
                  for a in range(segs)]
    faces = [[0, 1 + a, 1 + (a + 1) % segs] for a in range(segs)]
    for j in range(len(pr) - 2):
        b0, b1 = 1 + j * segs, 1 + (j + 1) * segs
        faces += [[b0 + a, b0 + (a + 1) % segs, b1 + (a + 1) % segs, b1 + a] for a in range(segs)]
    return verts, faces


def selftest(out_dir, quit_after=False, scan_obj=None):
    """Plays the gestures by their viewport positions on a 10 x 4 x 6 block and
    on two synthetic scans (a stepped boss, a hole), and, given `scan_obj` (an
    OBJ in cm), reads the gun scan's round parts as Forme does. Writes
    selftest.json and pictures in `out_dir`."""
    import json
    log = {"version": VERSION, "maya": cmds.about(version=True), "steps": [], "ok": True}

    def step(name, ok, **info):
        log["steps"].append(dict(name=name, ok=bool(ok), **info))
        log["ok"] = log["ok"] and bool(ok)

    def shot(name):
        cmds.refresh(force=True)
        QtWidgets.QApplication.processEvents()
        try:
            win = _maya_window()
            scr = win.screen() if hasattr(win, "screen") else QtGui.QGuiApplication.primaryScreen()
            g = win.frameGeometry()
            scr.grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(os.path.join(out_dir, name + ".png"))
        except Exception as e:
            log.setdefault("shot_errors", []).append(str(e))

    near = lambda bb, want, tol=1e-3: bb is not None and all(abs(a - b) < tol for a, b in zip(bb, want))
    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        cmds.file(new=True, force=True)
        cmds.polyCube(name="Block", w=10, h=4, d=6, sx=2, sz=2)
        cmds.select(clear=True)
        cmds.viewFit(all=True)
        cmds.refresh(force=True)
        k = _internal(1.0)
        P = lambda x, y, z: om.MPoint(x * k, y * k, z * k)
        w = show()
        w.move(_maya_window().mapToGlobal(QtCore.QPoint(60, 160)))
        tool = w.tool
        step("grid off by default", w.grid.value() == 0.0 and tool.grid == 0.0)
        # the gestures below are replayed on a grid of 0.5
        w.grid.setValue(0.5)
        w._pick("cube", True)
        view = active_view()
        at = lambda p: view.project(p)

        # 1. the top face, cut in 4 polygons, is one face: its centre, 4 corners, 4 middles
        pl, p, kind = tool.hover(view, *at(P(0.05, 2, 0.05)))
        kinds = sorted(kd for _, kd in pl.pts)
        step("detect top face", kind == "Face center" and abs(pl.n.y - 1) < 1e-6
             and kinds.count("End") == 4 and kinds.count("Midpoint") == 4,
             kind=kind, normal=[pl.n.x, pl.n.y, pl.n.z], points=kinds)
        pl, p, kind = tool.hover(view, *at(P(4.95, 2, 2.95)))
        step("catch a corner", kind == "End" and p.distanceTo(P(5, 2, 3)) < 1e-4, kind=kind)
        shot("1-hover-corner")
        # the yellow outline follows the camera (no pointer move)
        tool.overlay.show()
        tool._follow_camera()
        before_px = list(tool.overlay.loops[0][0]) if tool.overlay.loops else None
        cam = cmds.xform("persp", q=True, worldSpace=True, translation=True)
        cmds.xform("persp", worldSpace=True, translation=(cam[0] * 1.3, cam[1] * 0.8, cam[2] * 1.1))
        cmds.viewLookAt("persp", pos=(0, 0, 0))
        cmds.refresh(force=True)
        tool._follow_camera()
        after_px = list(tool.overlay.loops[0][0]) if tool.overlay.loops else None
        want_px = list(view.logical(pl.loops[0][0])) if pl.loops else None
        step("outline follows the camera", before_px is not None and after_px is not None
             and math.hypot(after_px[0] - before_px[0], after_px[1] - before_px[1]) > 5
             and math.hypot(after_px[0] - want_px[0], after_px[1] - want_px[1]) < 1.0,
             before=before_px, after=after_px, expected=want_px)
        cmds.xform("persp", worldSpace=True, translation=cam)
        cmds.viewFit(all=True)
        cmds.refresh(force=True)

        # 2. a cube dragged on the top face, pulled up by 2
        tool.press(view, *at(P(-2, 2, -1)))
        tool.drag(view, *at(P(0, 2, 1)))
        tool.drag(view, *at(P(1, 2, 2)))
        shot("2-base")
        tool.release(view, *at(P(1, 2, 2)))
        tool.height(view, *at(P(-0.5, 4, 0.5)), ctrl=True)
        shot("3-height")
        cube = tool.commit()
        bb = cmds.exactWorldBoundingBox(cube) if cube else None
        want = [-2, 2, -1, 1, 4, 2]
        step("cube on the top face", near(bb, want), bbox=bb, expected=want)
        QtWidgets.QApplication.processEvents()
        step("the tool stops after a shape, the shape selected", tool.kind is None
             and not any(b_.isChecked() for b_ in w.buttons.values())
             and (cmds.ls(selection=True) or [None])[0] == cube.split("|")[-1],
             selected=cmds.ls(selection=True))

        # 3. a cylinder on the +X side face, pushed in by 3: it goes into the
        # block, which is left as it is (no boolean)
        w._pick("cylinder", True)
        before = cmds.polyEvaluate("Block", face=True)
        pl, p, kind = tool.hover(view, *at(P(5, 0, 0)))
        step("detect side face", kind == "Face center" and abs(pl.n.x - 1) < 1e-6, kind=kind)
        tool.press(view, *at(P(5, 0, 0)))
        tool.drag(view, *at(P(5, 0.5, 0.5)))
        tool.drag(view, *at(P(5, 1, 0)))
        tool.release(view, *at(P(5, 1, 0)))
        tool.height(view, *at(P(2, 0, 0)), ctrl=True)
        shot("4-push-in")
        cyl = tool.commit()
        bb = cmds.exactWorldBoundingBox(cyl) if cyl else None
        want = [2, -1, -1, 5, 1, 1]
        hist = [h_ for h_ in (cmds.listHistory(cyl) or []) if cmds.nodeType(h_) == "polyCylinder"]
        caps = (cmds.getAttr(hist[0] + ".subdivisionsCaps"), cmds.getAttr(hist[0] + ".subdivisionsAxis")) if hist else None
        step("cylinder pushed in, no boolean, 38 sides, caps 0", near(bb, want, 0.01) and cmds.objExists("Block")
             and cmds.polyEvaluate("Block", face=True) == before and caps == (0, 38),
             bbox=bb, expected=want, caps_sides=caps)

        # 4. a click on the ground: a shape of the click size, and one undo takes it back
        w._pick("cube", True)
        n0 = len(cmds.ls(type="mesh"))
        tool.press(view, *at(P(8, 0, 4)))
        tool.release(view, *at(P(8, 0, 4)))
        n1 = len(cmds.ls(type="mesh"))
        cmds.undo()
        n2 = len(cmds.ls(type="mesh"))
        step("click and undo", n1 == n0 + 1 and n2 == n0, meshes=[n0, n1, n2])
        cmds.redo()
        cmds.select(clear=True)
        tool.hover(view, *at(P(0, 2, -3)))
        shot("5-final")

        # 4b. a Slot on the top face: end to end, the width, the height
        w._pick("slot", True)
        tool.press(view, *at(P(-4.5, 2, 2.5)), True)
        tool.slot_drag(view, *at(P(-3, 2, 2.5)), ctrl=True)
        tool.slot_drag(view, *at(P(-1.5, 2, 2.5)), ctrl=True)
        tool.slot_release(view, *at(P(-1.5, 2, 2.5)))
        tool.slot_width(view, *at(P(-3, 2, 3.0)))
        shot("5b-slot-width")
        tool.slot_set_width()
        tool.height(view, *at(P(-3, 3, 2.5)), ctrl=True)
        shot("5c-slot-height")
        slot = tool.commit()
        bb = cmds.exactWorldBoundingBox(slot) if slot else None
        want = [-4.5, 2, 2, -1.5, 3, 3]
        step("slot on the top face", near(bb, want, 0.01), bbox=bb, expected=want,
             faces=cmds.polyEvaluate(slot, face=True) if slot else None)
        cmds.undo()
        gone = not cmds.objExists(slot)
        cmds.redo()
        step("slot undo and redo", gone and cmds.objExists(slot))

        # 4c. a Plane dragged on the ground
        w._pick("plane", True)
        tool.press(view, *at(P(7, 0, -3)), True)
        tool.drag(view, *at(P(8, 0, -2)), ctrl=True)
        tool.drag(view, *at(P(9, 0, -1)), ctrl=True)
        tool.release(view, *at(P(9, 0, -1)), ctrl=True)
        plane = cmds.ls(selection=True)
        bb = cmds.exactWorldBoundingBox(plane[0]) if plane else None
        want = [7, 0, -3, 9, 0, -1]
        step("plane on the ground", near(bb, want) and plane[0].startswith("Plane"), bbox=bb, made=plane)
        cmds.select(clear=True)
        shot("5d-slot-plane")

        # 4d. the Library: the tiles, a Boss placed on the +Z face (its up
        # along the normal, caught at the face's centre), [ ] and Shift, the
        # same place refused, undo, Esc; a selection saved as a sample
        w.lib_btn.setChecked(True)
        QtWidgets.QApplication.processEvents()
        names = [w.lib.item(i).text() for i in range(w.lib.count())]
        thumbs = [not w.lib.item(i).icon().isNull() for i in range(w.lib.count())]
        step("library tiles", names[:4] == [b[0] for b in BUILTIN] and all(thumbs), names=names)
        shot("5e-library")
        sizes = {}
        for name, build in BUILTIN:
            g = _load_sample(build)
            sizes[name] = [round(v, 3) for v in cmds.exactWorldBoundingBox(g)]
            _no_undo(cmds.delete, g)
        step("library samples built", near(sizes["Vent"], [-1.0, 0.0, -0.9, 1.0, 0.2, 0.9], 0.01)
             and near(sizes["Boss"], [-0.6, 0.0, -0.6, 0.6, 0.6, 0.6], 0.01)
             and abs(sizes["Socket bolt"][4] - 0.4) < 1e-3 and abs(sizes["Socket bolt"][1]) < 1e-3, sizes=sizes)
        tool.arm("Boss", dict(BUILTIN)["Boss"])
        x0, y0 = at(P(0.05, 0.05, 3))
        tool.place_hover(view, x0, y0)
        p0 = tool._spot[0] if tool._spot else None
        m = cmds.xform(tool.preview, q=True, worldSpace=True, matrix=True)
        step("library: up along the face, caught at its centre", p0 is not None and p0.distanceTo(P(0, 0, 3)) < 1e-4
             and abs(m[6] - 1) < 1e-6 and cmds.getAttr(tool.preview + ".visibility"),
             spot=[p0.x, p0.y, p0.z] if p0 else None, kind=getattr(tool, "_spot_kind", None))
        tool.turn(15.0, view)
        tool.place_hover(view, x0, y0, shift=True)
        tool.place_hover(view, x0 + 250 * view.scale, y0, shift=True)
        s2 = tool.scale
        tool.place_hover(view, x0, y0, shift=True)
        tool.place_hover(view, x0, y0)
        step("library: [ ] and Shift", tool.angle == 15.0 and abs(s2 - 2.0) < 1e-6 and tool.scale == 1.0,
             angle=tool.angle, scale=s2)
        shot("5f-library-preview")
        tool.turn(-15.0, view)
        boss = tool.place_here()
        again = tool.place_here()
        bb = cmds.exactWorldBoundingBox(boss) if boss else None
        want = [-0.6, -0.6, 3, 0.6, 0.6, 3.6]
        step("library: placed, the same place refused", near(bb, want, 0.01) and again is None
             and boss.startswith("Boss"), bbox=bb, expected=want, made=boss)
        cmds.undo()
        gone = not cmds.objExists(boss)
        cmds.redo()
        step("library: undo and redo", gone and cmds.objExists(boss))
        tool.stop()
        step("library: Esc ends", tool.kind is None and not cmds.objExists(PREVIEW))
        r3, c3 = math.radians(3), math.cos
        a40, a45 = math.radians(40), math.radians(45)
        nb = lambda v, w_: (v - om.MVector(*w_)).length() < 1e-6
        mn = tool._mean_normal(P(3, 0, 3), om.MVector(0.1, 0.05, 1).normal(), _internal(0.5))
        step("library: align to world", nb(round_to_world(om.MVector(math.sin(r3), c3(r3), 0), 90), (0, 1, 0))
             and nb(round_to_world(om.MVector(math.sin(a40), c3(a40), 0), 45), (math.sin(a45), c3(a45), 0))
             and nb(round_to_world(om.MVector(0.05, 0.02, 0.998).normal(), 90), (0, 0, 1))
             and nb(round_to_world(om.MVector(0.05, 0.02, 0.998).normal(), 15), (0, 0, 1))
             and nb(mn, (0, 0, 1)), mean=[mn.x, mn.y, mn.z])
        path = save_sample("Selftest boss", [boss])
        own = [n for n, src in library_samples() if n == "Selftest boss"]
        g = _load_sample(path)
        bb = cmds.exactWorldBoundingBox(g)
        _no_undo(cmds.delete, g)
        delete_sample(path)
        step("library: save selection, load, delete", own == ["Selftest boss"] and near(bb, [-0.6, 0, -0.3, 0.6, 1.2, 0.3], 0.01)
             and not os.path.exists(path), bbox=bb)
        w.lib_btn.setChecked(False)
        cmds.select(clear=True)

        # 5. synthetic scans (dense meshes), mm: a button of two steps (Ø 20
        # x 1.2, then Ø 14 up to 3.5) and a hole (Ø 10 x 4), on the ground
        def scan(name, profile, cx, cz):
            verts, faces = lathe(profile)
            pts = om.MPointArray([om.MPoint(cx + x / MM, -2.0 + y / MM, cz + z / MM) for x, y, z in verts])
            tr = om.MFnMesh().create(pts, [len(f) for f in faces], [i for f in faces for i in f])
            node = cmds.rename(om.MFnDagNode(tr).fullPathName(), name)
            cmds.sets(node, edit=True, forceElement="initialShadingGroup")
            return node
        scan("ScanButton", [(0, 3.5), (7, 3.5), (7, 1.2), (10, 1.2), (10, 0), (30, 0)], -10.0, 0.0)
        scan("ScanHole", [(0, -4), (5, -4), (5, 0), (30, 0)], 10.0, 0.0)
        cmds.select(clear=True)
        for name, cx, r, want_tiers in (("ScanButton", -10.0, 10.0, [[-1, -2, -1, 1, -1.88, 1], [-0.7, -1.88, -0.7, 0.7, -1.65, 0.7]]),
                                        ("ScanHole", 10.0, 5.0, [[-0.5, -2.4, -0.5, 0.5, -1.95, 0.5]])):
            cmds.xform("persp", worldSpace=True, translation=(cx, 6.0, 1.5))
            cmds.viewLookAt("persp", pos=(cx, -2.0, 0.0))
            cmds.refresh(force=True)
            view = active_view()
            w._pick("cylinder", True)
            a, b = P(cx - (r + 0.4) / MM, -2, 0.03), P(cx + (r + 0.4) / MM, -2, -0.02)
            pl, p, kind = tool.hover(view, *at(a))
            tool.press(view, *at(a))
            tool.scan_drag(view, *at(om.MPoint((a.x + b.x) * 0.5, a.y, a.z)))
            tool.scan_drag(view, *at(b))
            shot("5-scan-drag-" + name)
            t0 = cmds.timerX()
            dragged = [tool.p0.x, tool.p0.y, tool.p0.z, tool.p1.x, tool.p1.y, tool.p1.z]
            made = tool.scan_release(view, *at(b)) or []
            took = cmds.timerX(startTime=t0)
            got = [cmds.exactWorldBoundingBox(m) for m in made]
            ok = kind == "Scan" and len(got) == len(want_tiers)
            for g, wt in zip(got, want_tiers):
                ok = ok and near(g, [v + (cx if i % 3 == 0 else 0.0) for i, v in enumerate(wt)], 0.012)
            step("scan read: " + name, ok, hover=kind, made=made, bbox=got, seconds=took, drag=dragged,
                 status=w.status.text())
            shot("6-scan-read-" + name)
        n0 = len(cmds.ls("Boss*", type="transform"))
        cmds.undo()
        step("scan read undone in one step", len(cmds.ls("Hole*", type="transform")) == 0
             and len(cmds.ls("Boss*", type="transform")) == n0)
        cmds.redo()

        # 6. the scan buttons: a small OBJ imported as the scan, grey and
        # locked, Ghost, hidden (then not read), replaced, removed; the orange
        # see-through material on a selection
        obj = os.path.join(out_dir, "selftest-scan.obj")
        verts, faces = lathe([(0, -4), (5, -4), (5, 0), (12, 0)], segs=48, step=1.0)
        with open(obj, "w") as fo:
            fo.write("".join("v %f %f %f\n" % (x / MM + 30, y / MM, z / MM) for x, y, z in verts))
            fo.write("".join("f " + " ".join(str(i + 1) for i in f_) + "\n" for f_ in faces))
        # the scan Forme has open: read from its session file here (the app's
        # port pointed elsewhere for this check)
        keep = {k: os.environ.get(k) for k in ("FORME_DOCS", "FORME_NURBS_PORT")}
        fdocs = os.path.join(out_dir, "forme-docs")
        if not os.path.isdir(fdocs):
            os.makedirs(fdocs)
        with open(os.path.join(fdocs, "Session.fnurbs"), "w") as fo:
            json.dump({"version": 1, "features": [], "reference": {"path": obj}}, fo)
        os.environ["FORME_DOCS"], os.environ["FORME_NURBS_PORT"] = fdocs, "1"
        try:
            found = forme_scan_path()
        finally:
            for k_, v_ in keep.items():
                if v_ is None:
                    os.environ.pop(k_, None)
                else:
                    os.environ[k_] = v_
        step("Forme's scan found", found is not None and os.path.normcase(found) == os.path.normcase(obj),
             found=found, app=_forme_app_reference())
        import_scan(found or obj)
        w._scan_ui()
        st = scan_state()
        shapes = cmds.listRelatives(SCAN_GROUP, allDescendents=True, type="mesh", fullPath=True) or []
        sg = cmds.listConnections(shapes[0], type="shadingEngine") if shapes else None
        step("import scan: grey and locked", st == (True, False, True) and bool(sg) and sg[0] == SCAN_MAT + "SG"
             and w.scan_chips["locked"].isChecked(), state=st, shading=sg)
        w._scan_chip("ghost", True)
        cmds.select(clear=True)
        shot("7-scan-ghost")
        st_g = scan_state()
        w._scan_chip("shown", False)
        tool.refresh_meshes()
        hidden_read = any(p_.startswith("|" + SCAN_GROUP) for p_, _f, _h in tool._meshes)
        w._scan_chip("shown", True)
        tool.refresh_meshes()
        shown_read = any(p_.startswith("|" + SCAN_GROUP) for p_, _f, _h in tool._meshes)
        step("scan ghost, hide, show", st_g == (True, True, True) and not hidden_read and shown_read,
             ghost=st_g, read_when_hidden=hidden_read, read_when_shown=shown_read)
        import_scan(obj)
        step("a new scan replaces it", len(cmds.ls(SCAN_GROUP)) == 1 and scan_state() is not None
             and len(cmds.ls("scan*:*", type="mesh")) == 1, meshes=cmds.ls("scan*:*", type="mesh"))
        try:
            cmds.undo()
        except Exception:
            pass
        step("Ctrl+Z after an import keeps the scan whole", cmds.objExists(SCAN_GROUP)
             and len(cmds.listRelatives(SCAN_GROUP, allDescendents=True, type="mesh") or []) == 1)
        remove_scan()
        w._scan_ui()
        step("remove scan", not scan_exists() and not w.scan_chips["ghost"].isEnabled())

        # a Cube on a scan: drawn on the middle plane facing the view, its
        # depth read under the outline, both ways from the scan's middle
        box = os.path.join(out_dir, "selftest-box.obj")
        lo_, hi_ = (28, -1, -0.5), (32, 1, 1.1)
        with open(box, "w") as fo:
            for i in range(8):
                fo.write("v %f %f %f\n" % tuple(hi_[k] if (i >> k) & 1 else lo_[k] for k in range(3)))
            fo.write("f 1 3 4 2\nf 5 6 8 7\nf 1 2 6 5\nf 3 7 8 4\nf 1 5 7 3\nf 2 4 8 6\n")
        import_scan(box)
        w._scan_ui()
        cmds.xform("persp", worldSpace=True, translation=(30.0, 0.0, 20.0))
        cmds.viewLookAt("persp", pos=(30.0, 0.0, 0.3))
        cmds.refresh(force=True)
        view = active_view()
        w._pick("cube", True)
        pl, p, kind = tool.hover(view, *at(P(29, -0.5, 0.3)), True)
        mid_ok = pl is not None and pl.centred and abs(pl.n.z - 1) < 1e-6
        tool.press(view, *at(P(29, -0.5, 0.3)), True)
        tool.drag(view, *at(P(31, 0.5, 0.3)), ctrl=True)
        tool.release(view, *at(P(31, 0.5, 0.3)), ctrl=True)
        fit = tool.fit
        # its depth: the pointer's rise at half speed, caught back at the scan's
        x0, y0 = at(P(31, 0.5, 0.3))
        w.grid.setValue(0.0)              # the depth as it comes, not rounded to the grid
        tool.height(view, x0, y0)
        h0 = tool.h
        c = tool._centre()
        ref = _internal(1.0)
        a_, b_ = view.project(c), view.project(c + tool.plane.ax * ref)
        per_unit = math.hypot(a_[0] - b_[0], a_[1] - b_[1]) / view.scale / ref
        tool.height(view, x0, y0 + 40 * view.scale)
        h1 = tool.h
        tool.height(view, x0, y0 + 2 * view.scale)
        h2 = tool.h
        step("cube depth on the scan, soft", abs(h0 - fit) < 1e-9 and abs((h1 - h0) - 40 / per_unit * DEPTH_GAIN) < 1e-6
             and abs(h2 - fit) < 1e-9, depth=[_ui(h0), _ui(h1), _ui(h2)], per_unit=per_unit,
             expected_rise=_ui(40 / per_unit * DEPTH_GAIN))
        w.grid.setValue(0.5)
        shot("7b-cube-on-scan")
        cube2 = tool.commit()
        bb = cmds.exactWorldBoundingBox(cube2) if cube2 else None
        want = [29, -0.5, -0.5, 31, 0.5, 1.1]
        step("cube on the scan, both ways from its middle", mid_ok and near(bb, want, 0.005),
             bbox=bb, expected=want, fit=_ui(fit) if fit else None)
        remove_scan()
        w._scan_ui()
        cmds.select("Block")
        got = orange_shader()
        osg = cmds.listConnections(cmds.listRelatives("Block", shapes=True, fullPath=True)[0], type="shadingEngine")
        step("orange see-through on the selection", bool(got) and osg == [ORANGE_MAT + "SG"]
             and cmds.nodeType(ORANGE_MAT) == "standardSurface"
             and abs(cmds.getAttr(ORANGE_MAT + ".opacityR") - (1 - ORANGE_SEE)) < 1e-6, shading=osg)
        cmds.select(clear=True)
        cmds.viewFit(all=True)
        shot("8-orange")

        # 7. the gun scan (OBJ in cm, so mm = x 10 as in Forme): the muzzle's
        # holes and the stepped button, read from drags placed as on the PC
        if scan_obj and os.path.exists(scan_obj):
            t0 = cmds.timerX()
            import_scan(scan_obj)
            tool.refresh_meshes()
            new = [(pth, f) for pth, f, _h in tool._meshes if pth.startswith("|" + SCAN_GROUP)]
            V, N, h = tool.scan_data(*new[0])
            log["gun"] = dict(points=len(V), grain=h, load_seconds=cmds.timerX(startTime=t0))

            def hit(o, d):
                o, d = np.array(o, float), np.array(d, float)
                X = V - o
                t = X @ d
                m = (np.linalg.norm(X - t[:, None] * d, axis=1) < 0.25) & (t > 0)
                return None if not m.any() else V[np.argmin(np.where(m, t, 1e9))]

            def out(y, z, way):
                q = z + way * 4
                while abs(q - z) < 12:
                    p = hit((100, y, q), (-1, 0, 0))
                    if p is not None and p[0] >= 58.5:
                        break
                    q += way * 0.25
                return q + way * 0.75
            drags = []
            for y, z, d in ((88.5, 0.2, 9.91), (68.0, -0.3, 9.29)):
                drags.append(("muzzle %.2f" % d, hit((100, y, out(y, z, -1)), (-1, 0, 0)),
                              hit((100, y, out(y, z, 1)), (-1, 0, 0)), [d], "hole"))
            side = lambda x, y: hit((x, y, 100), (0, 0, -1))
            drags.append(("button", side(-30.7, 79.5), side(-19.9, 79.5), [9.99, 7.06], "boss"))
            made_all = []
            for name, a, b, want, want_kind in drags:
                try:
                    res = read_round(V, N, h, a, b)
                except ValueError as e:
                    step("gun: " + name, False, error=str(e))
                    continue
                dia = [2 * t[1] for t in res["tiers"]]
                ok = res["kind"] == want_kind and len(dia) == len(want) and abs(dia[0] - want[0]) < 0.15
                if name == "button":
                    ok = ok and abs(dia[1] - want[1]) < 0.15 and abs(dia[0] - want[0]) < 0.15
                made_all += tool.place_round(res)
                step("gun: " + name, ok, kind=res["kind"], diameters=dia, depth=res["depth"],
                     axis=[float(v) for v in res["axis"]])
            if made_all:
                scan_set(ghost=True)
                bb = cmds.exactWorldBoundingBox(made_all)
                c3 = [(bb[i] + bb[i + 3]) * 0.5 for i in range(3)]
                size = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2], 1.0)
                cmds.xform("persp", worldSpace=True,
                           translation=(c3[0] + size * 1.1, c3[1] + size * 0.8, c3[2] + size * 1.6))
                cmds.viewLookAt("persp", pos=c3)
                cmds.select(clear=True)
                for _ in range(3):
                    cmds.refresh(force=True)
                    QtWidgets.QApplication.processEvents()
                shot("9-gun")
            # the gun rebuilt (planes, green edges, blue bevels), alone in a new scene
            # (the scan kept: a second OBJ import of it may crash Maya's importer)
            keep = set(cmds.ls(["persp", "top", "front", "side", SCAN_GROUP], long=True))
            rest = [n for n in cmds.ls(assemblies=True, long=True) if n not in keep]
            if rest:
                cmds.delete(rest)
            cmds.select(clear=True)
            try:
                got = rebuild_scan()
                step("rebuild: the gun", got["planes"] > 20 and got["form"] > 3 and got["hold"] > 3
                     and got["spread"] < 1e-4 and got["faces"] < 110 and got["cylinders"] >= 4
                     and got["tilted"] >= 5 and got["mirror"] != "", **got)
                # the whole gun as one closed object
                step("rebuild: the gun closed (one object, no open edge)", got["closed"] and got["open_edges"] == 0
                     and got["closed_failed"] == 0, faces=got["closed_faces"], triangles=got["closed_triangles"],
                     open_edges=got["open_edges"], open_read=got["open_read"], failed=got["closed_failed"],
                     nonmanifold=got["nonmanifold"], on_surface=got["on_surface"])
                bb = cmds.exactWorldBoundingBox(SCAN_GROUP)
                c3 = [(bb[i] + bb[i + 3]) * 0.5 for i in range(3)]
                size = max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2])
                for yaw, pitch, name in ((35, 0.3, "10-rebuild-gun"), (0, 0.1, "10-rebuild-gun-side"),
                                         (215, 0.3, "10-rebuild-gun-back")):
                    a_ = math.radians(yaw)
                    cmds.xform("persp", worldSpace=True, translation=(c3[0] + size * 1.5 * math.sin(a_),
                                                                     c3[1] + size * pitch,
                                                                     c3[2] + size * 1.5 * math.cos(a_)))
                    cmds.viewLookAt("persp", pos=c3)
                    for ghost, tail in ((True, ""), (None, "-alone")):
                        if ghost:
                            scan_set(shown=True, ghost=True)
                        else:
                            scan_set(shown=False)
                        for _ in range(3):
                            cmds.refresh(force=True)
                            QtWidgets.QApplication.processEvents()
                        shot(name + tail)
                scan_set(shown=True)
            except Exception:
                step("rebuild: the gun", False, error=traceback.format_exc())
        cmds.select(clear=True)

        # 9. Rebuild on a box made here (mm): 40 x 20 x 24, its 4 upright
        # edges rounded 6 (form bevels), its top edges 1 (holding), its bottom
        # sharp, cut dense as a scan
        cmds.file(new=True, force=True)
        bV, bF = rb_test_box()
        pts = om.MPointArray([om.MPoint(*[float(c) / MM for c in p]) for p in bV])
        tr = om.MFnMesh().create(pts, [3] * len(bF), [int(i) for i in bF.reshape(-1)])
        box = cmds.rename(om.MFnDagNode(tr).fullPathName(), "RbBox")
        cmds.sets(box, edit=True, forceElement="initialShadingGroup")
        cmds.select(box)
        got = rebuild_scan()
        data = json.loads(cmds.getAttr(REBUILD_GROUP + "." + REBUILD_DATA))
        radii = sorted(round(d_["radius_mm"], 1) for d_ in data if not d_.get("rim"))
        bev = REBUILD_GROUP + "|Rebuild_FormBevels"
        step("rebuild: box (6 planes, 4 form bevels, 8 green edges)", got["planes"] == 6 and got["faces"] == 6
             and got["form"] == 4 and got["hold"] == 8 and got["rims"] == 8 and cmds.objExists(bev)
             and got["verts"] == 4 * 4 + 2 * 4 * (RB_SEGMENTS + 1) and got["spread"] < 1e-4
             and cmds.polyEvaluate(bev, face=True) == 4 * RB_SEGMENTS
             and len(radii) == 8 and all(0.5 < r_ < 2.0 for r_ in radii), radii=radii, **got)
        # the same box as one closed object: 6 n-gons and 4 bevels of 8 quads, welded
        shut = REBUILD_GROUP + "|Rebuild_Closed"
        step("rebuild: box closed (6 n-gons, 4 bevels of 8 quads, no open edge)", got["closed"]
             and cmds.objExists(shut) and got["open_edges"] == 0 and got["closed_triangles"] == 0
             and got["closed_faces"] == 6 + 4 * RB_SEGMENTS and not cmds.getAttr(bev + ".visibility"),
             faces=got["closed_faces"], open_edges=got["open_edges"], triangles=got["closed_triangles"],
             failed=got["closed_failed"])
        _no_undo(cmds.setAttr, box + ".visibility", 0)
        cmds.viewFit("persp", REBUILD_GROUP, fitFactor=0.8)
        cmds.refresh(force=True)
        shot("11-rebuild-box")
        _no_undo(cmds.setAttr, box + ".visibility", 1)
        cmds.undo()
        gone = not cmds.objExists(REBUILD_GROUP)
        cmds.redo()
        step("rebuild: one undo", gone and cmds.objExists(REBUILD_GROUP))
        # an n-gon with a hole
        sq = lambda c, h: [dict(pts=np.array([[c[0] - h, 0, c[1] - h], [c[0] + h, 0, c[1] - h], [c[0] + h, 0, c[1] + h],
                                              [c[0] - h, 0, c[1] + h]]) * MM, hole=False, uv=None)]
        face = sq((0, 0), 3.0) + [dict(sq((0, 0), 1.0)[0], hole=True)]
        f = _rb_facet(face, "RbHoleTest")
        step("rebuild: an n-gon with its hole", cmds.polyEvaluate(f, face=True) == 1
             and cmds.polyEvaluate(f, vertex=True) == 8, faces=cmds.polyEvaluate(f, face=True),
             vertices=cmds.polyEvaluate(f, vertex=True))
        cmds.select(clear=True)
        # 10. the second pass, on a part made here (mm): a block with one edge
        # cut at 45 degrees and a round boss on its top
        cmds.file(new=True, force=True)
        bV, bF = rb_test_part()
        pts = om.MPointArray([om.MPoint(*[float(c) / MM for c in p]) for p in bV])
        tr = om.MFnMesh().create(pts, [3] * len(bF), [int(i) for i in bF.reshape(-1)])
        part = cmds.rename(om.MFnDagNode(tr).fullPathName(), "RbPart")
        cmds.sets(part, edit=True, forceElement="initialShadingGroup")
        cmds.select(part)
        got = rebuild_scan()
        tube = REBUILD_GROUP + "|Rebuild_Cylinders"
        step("rebuild: part (a plane at 45 degrees, a round boss)", got["planes"] == 8 and got["tilted"] == 1
             and got["cylinders"] == 1 and got["hold"] == 15 and got["form"] == 0 and cmds.objExists(tube)
             and cmds.polyEvaluate(tube, face=True) == 4 * RB_SEGMENTS and got["explained"] > 95.0, **got)
        # what is left out, kept as a colour set on the part: shown on demand, gone with Clear
        psh = cmds.listRelatives(part, shapes=True, fullPath=True)[0]
        sets = cmds.polyColorSet(psh, query=True, allColorSets=True) or []
        rebuild_show("red", True)
        shown = bool(cmds.getAttr(psh + ".displayColors"))
        cmds.refresh(force=True)
        shot("13-rebuild-missing")
        rebuild_show("red", False)
        step("rebuild: what is missing, in red on the scan", got["red"] and REBUILD_RED_SET in sets and shown
             and not cmds.getAttr(psh + ".displayColors"), sets=sets, shown=shown)
        _no_undo(cmds.setAttr, part + ".visibility", 0)
        cmds.viewFit("persp", REBUILD_GROUP, fitFactor=0.8)
        cmds.refresh(force=True)
        shot("12-rebuild-part")
        rebuild_clear()
        left = cmds.polyColorSet(psh, query=True, allColorSets=True) or []
        step("rebuild: Clear takes the colour set away", REBUILD_RED_SET not in left
             and not cmds.objExists(REBUILD_GROUP), sets=left)
        cmds.select(clear=True)
    except Exception:
        log["ok"] = False
        log["error"] = traceback.format_exc()
    try:
        _selftest_retopo(step, shot)
    except Exception:
        log["ok"] = False
        log["retopo_error"] = traceback.format_exc()
    with open(os.path.join(out_dir, "selftest.json"), "w") as f:
        json.dump(log, f, indent=1)
    if quit_after:
        cmds.evalDeferred("import maya.cmds as c; c.quit(force=True)")
    return log


def _selftest_retopo(step, shot):
    """The Retopo tab played on a dense box of 40 x 20 x 24 mm (its upright
    edges rounded 6, its top and bottom edges 1), by its viewport positions:
    a net of four curves on the top face, its spans, a curve bent, the net
    kept in the scene, the plane constraint on the +X side, Extract mesh."""
    cmds.file(new=True, force=True)
    bV, bF = rb_test_box()
    pts = om.MPointArray([om.MPoint(*[float(c) / MM for c in p]) for p in bV])
    tr = om.MFnMesh().create(pts, [3] * len(bF), [int(i) for i in bF.reshape(-1)])
    box = cmds.rename(om.MFnDagNode(tr).fullPathName(), "RtBox")
    cmds.sets(box, edit=True, forceElement="initialShadingGroup")
    cmds.select(clear=True)
    cmds.viewFit(all=True)
    cmds.refresh(force=True)
    w = show("retopo")
    w.move(_maya_window().mapToGlobal(QtCore.QPoint(60, 160)))
    QtWidgets.QApplication.processEvents()
    rt = w.retopo
    view = active_view()
    at = lambda x, y, z: view.project(om.MPoint(x / MM, y / MM, z / MM))
    mesh = "|" + RT_GROUP + "|" + RT_MESH
    step("retopo: the tab opens with the tool on, the box to draw on", rt.on and w.tabs.currentIndex() == 2
         and len(rt.targets) == 1 and rt.surf is not None, targets=sorted(rt.targets))

    def click(x, y, z):
        px = at(x, y, z)
        rt.hover(view, *px)
        rt.press(view, *px)
        rt.release(view, *px)

    def faces():
        return cmds.polyEvaluate(mesh, face=True) if cmds.objExists(mesh) else 0

    def box_of():
        return [v * MM for v in cmds.exactWorldBoundingBox(mesh)] if cmds.objExists(mesh) else None

    # 1. four clicks on the top face, the fifth on the first point: a grid
    for c in ((-12, 20, -7), (12, 20, -7), (12, 20, 7), (-12, 20, 7), (-12, 20, -7)):
        click(*c)
    spans = sorted(E["n"] for E in rt.net.edges.values())
    grids, quads, bad = rt.counts()
    bb = box_of()
    want = [-12, 20, -7, 12, 20, 7]
    up = None
    try:
        sel = om.MSelectionList()
        sel.add(mesh)
        fn = om.MFnMesh(sel.getDagPath(0))
        up = min(fn.getPolygonNormal(f, om.MSpace.kWorld).y for f in range(fn.numPolygons))
    except Exception:
        pass
    step("retopo: four curves closed on the top face fill with quads", len(rt.net.nodes) == 4
         and len(rt.net.edges) == 4 and rt.chain is None and grids == 1 and bad == 0 and len(spans) == 4
         and spans[0] == spans[1] and spans[2] == spans[3] and quads == spans[0] * spans[2]
         and faces() == quads and bb is not None and all(abs(a - b) < 0.5 for a, b in zip(bb, want))
         and abs(bb[1] - 20.0 - RT_LIFT) < 1e-3 and abs(bb[4] - 20.0 - RT_LIFT) < 1e-3 and up is not None and up > 0.9,
         spans=spans, quads=quads, faces=faces(), bbox=bb, expected=want, normal_y=up)
    shot("rt-1-grid")
    step("retopo: the overlay draws the net", rt.overlay is not None and len(rt.overlay.lines) == 4
         and rt._scr is not None and all(v[2] for v in rt._scr["nodes"].values()),
         lines=len(rt.overlay.lines) if rt.overlay is not None else None)

    # 2. the wheel over a curve: one more span, on the facing curve too
    px = at(0, 20, -7)
    hot = rt.hover(view, *px)
    e = hot[1] if hot is not None and hot[0] == "edge" else None
    n0 = rt.net.edges[e]["n"] if e is not None else None
    used = rt.wheel(view, px[0], px[1], 1)
    spans1 = sorted(E["n"] for E in rt.net.edges.values())
    quads1 = rt.counts()[1]
    step("retopo: the wheel over a curve adds a span to its ring", e is not None and used
         and rt.net.edges[e]["n"] == n0 + 1 and spans1.count(n0 + 1) == 2 and quads1 > quads and faces() == quads1,
         hot=str(hot), spans=spans1, quads=quads1)
    shot("rt-2-spans")
    rt.undo()
    back = rt.counts()[1]
    rt.redo()
    again = rt.counts()[1]
    rt.undo()
    step("retopo: its own undo and redo", back == quads and again == quads1 and rt.counts()[1] == quads
         and faces() == quads, back=back, again=again)

    # 3. a curve dragged: it bends through that point
    a, b = at(0, 20, -7), at(0, 20, -10)
    rt.hover(view, *a)
    rt.press(view, *a)
    rt.drag(view, 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
    rt.drag(view, *b)
    rt.release(view, *b)
    bb = box_of()
    mids = sum(len(E["mid"]) for E in rt.net.edges.values())
    step("retopo: a curve dragged bends", mids == 1 and bb is not None and bb[2] < -8.5 and faces() == quads
         and abs(bb[1] - 20.0 - RT_LIFT) < 1e-3, mids=mids, bbox=bb)
    shot("rt-3-bent")

    # 3b. Shift held along a drag: a straight curve, whatever the path
    a, b = at(-15, 20, 9.5), at(15, 20, 9.5)
    rt.hover(view, *a)
    rt.press(view, *a)
    for t, dz in ((0.25, 1.5), (0.5, -1.0), (0.75, 1.2)):
        q = at(-15 + 30 * t, 20, 9.5 + dz)
        rt.drag(view, q[0], q[1], shift=True)
    rt.drag(view, *b, shift=True)
    rt.release(view, *b, shift=True)
    last = max(rt.net.edges) if rt.net.edges else None
    line = rt.net.curves[last]["line"] if last in rt.net.curves else None
    off = float(np.abs(line[:, 2] - 9.5).max()) if line is not None else None
    step("retopo: Shift held along a drag gives a straight curve", len(rt.net.edges) == 5 and last is not None
         and not rt.net.edges[last]["mid"] and off is not None and off < 0.05, off=off, mids=len(rt.net.edges[last]["mid"]) if last is not None else None)
    rt.undo()
    step("retopo: and its undo", len(rt.net.edges) == 4 and rt.counts()[1] == quads, edges=len(rt.net.edges))

    # 4. the net stays in the scene: tool off, then on
    w.rt_btn.setChecked(False)
    QtWidgets.QApplication.processEvents()
    kept = cmds.getAttr("|" + RT_GROUP + ".formeNet") if cmds.objExists("|" + RT_GROUP) else ""
    off = not rt.on and rt.overlay is None and faces() == quads
    w.rt_btn.setChecked(True)
    QtWidgets.QApplication.processEvents()
    view = active_view()
    step("retopo: the net is kept in the scene and found again", off and bool(kept) and rt.on
         and len(rt.net.nodes) == 4 and len(rt.net.edges) == 4 and rt.counts()[1] == quads
         and len(rt.targets) == 1 and not any(RT_GROUP in t for t in rt.targets),
         saved=len(kept or ""), targets=sorted(rt.targets))

    # 5. plane constraint: a net on the +X side; a point dragged past the
    # face's end (where the scan turns its rounded corner) stays on the plane
    w._retopo_do(rt.clear)
    step("retopo: Clear empties the net and its mesh", not rt.net.nodes and not cmds.objExists(mesh))
    w.rt_plane.setChecked(True)
    for c in ((20, 4, -4), (20, 16, -4), (20, 16, 4), (20, 4, 4), (20, 4, -4)):
        click(*c)
    planes = [[float(v) for v in pl["n"]] for pl in rt.net.planes.values()]
    bb = box_of()
    flat = bb is not None and abs(bb[0] - 20.0 - RT_LIFT) < 1e-3 and abs(bb[3] - 20.0 - RT_LIFT) < 1e-3
    step("retopo: plane constraint, one plane read on the side face, squared to X", rt.plane_on
         and len(planes) == 1 and abs(abs(planes[0][0]) - 1.0) < 1e-9 and rt.counts()[0] == 1 and flat,
         planes=planes, bbox=bb, quads=rt.counts()[1])
    shot("rt-4-plane")
    corner = [i for i, N in rt.net.nodes.items() if N["p"][1] > 10 and N["p"][2] > 0]
    a = at(20, 16, 4)
    b = at(14 + math.sqrt(36 - 16), 16, 10)        # on the rounded corner, 1.5 mm under the plane
    rt.hover(view, *a)
    rt.press(view, *a)
    rt.drag(view, 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
    rt.drag(view, *b)
    rt.release(view, *b)
    bb = box_of()
    moved = rt.net.where(corner[0]) if len(corner) == 1 and corner[0] in rt.net.nodes else None
    step("retopo: a point dragged onto the rounded corner stays on the plane", moved is not None
         and abs(moved[0] - 20.0) < 1e-6 and moved[2] > 6.5 and bb is not None
         and abs(bb[0] - 20.0 - RT_LIFT) < 1e-3 and abs(bb[3] - 20.0 - RT_LIFT) < 1e-3 and rt.counts()[0] == 1,
         point=[float(v) for v in moved] if moved is not None else None, bbox=bb)
    shot("rt-5-plane-held")

    # 6. Extract mesh: a plain object, the tool off
    quads = rt.counts()[1]
    w._retopo_extract()
    QtWidgets.QApplication.processEvents()
    got = (cmds.ls("Retopo1") or [None])[0]
    bb = [v * MM for v in cmds.exactWorldBoundingBox(got)] if got else None
    step("retopo: Extract mesh copies the quads out, back on the plane (no lift)", not rt.on and got is not None
         and cmds.polyEvaluate(got, face=True) == quads and cmds.polyEvaluate(got, triangle=True) == 2 * quads
         and not cmds.listRelatives(got, parent=True) and bb is not None
         and abs(bb[0] - 20.0) < 1e-3 and abs(bb[3] - 20.0) < 1e-3, extracted=got, quads=quads, bbox=bb)
    cmds.select(clear=True)
    w.tabs.setCurrentIndex(0)


def selftest_retopo(out_dir, quit_after=False):
    """The Retopo part of the selftest alone (a new scene): writes
    selftest-retopo.json and the rt-*.png pictures in `out_dir`."""
    log = {"version": VERSION, "maya": cmds.about(version=True), "steps": [], "ok": True}

    def step(name, ok, **info):
        log["steps"].append(dict(name=name, ok=bool(ok), **info))
        log["ok"] = log["ok"] and bool(ok)

    def shot(name):
        cmds.refresh(force=True)
        QtWidgets.QApplication.processEvents()
        try:
            win = _maya_window()
            scr = win.screen() if hasattr(win, "screen") else QtGui.QGuiApplication.primaryScreen()
            g = win.frameGeometry()
            scr.grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(os.path.join(out_dir, name + ".png"))
        except Exception as e:
            log.setdefault("shot_errors", []).append(str(e))

    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        _selftest_retopo(step, shot)
    except Exception:
        log["ok"] = False
        log["error"] = traceback.format_exc()
    try:
        with open(os.path.join(out_dir, "selftest-retopo.json"), "w") as f:
            json.dump(log, f, indent=1, default=str)
    except Exception:
        traceback.print_exc()
    if quit_after:
        cmds.evalDeferred("import maya.cmds as c; c.quit(force=True)")
    return log


# The shelf icons (PNG, 32 / 48 / 64 pixels), written by write_install.
ICONS = {
    'forme_place.png': (
        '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'
    ),
    'forme_place_150.png': (
        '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'
    ),
    'forme_place_200.png': (
        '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'
    ),
    'forme_cube.png': (
        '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'
    ),
    'forme_cube_150.png': (
        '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'
        'cTm9bvMfZM0F1nhDoqcAAAAASUVORK5CYII='
    ),
    'forme_cube_200.png': (
        'iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAANz0lEQVR42u2beXCVVZrGf99yv7svWQBLxhbSpAEVRUB6rLa5'
        'hhEH2mEaxJsw7UYPghAUl9HuUqubYbq6XECbxiJAgq1VU6MEwuKGkqAkjA42CjIiuFEK3TMgSYD75e73W878kdxrpEWbhBuQ'
        '8fyTSr7c+533Oe/yvM85B75+SOFwWAUkvn3jr5r71z2UATv3y8UXj7lAlhlqSfIVIKndHp0lQwaEqQj7bdvmo7173/nzyWz5'
        'RgAikYiydu1aC3BcfOnYf0KSbpYkfiRJslsIcXYvuyQhhJ0SgjcR4t/3vrfjOcDoZtPXAxAOh9WWlhZz2IjRo1TFUSPL8g8N'
        'I0MqkcAwsrZlmfbZDICiqLLDoclurxeHw4lt2380LaP6wz07d+VsOykAuX8YfsmYf1Yd6hLLsvwd0WNmNpuRhBCy1DnOag8Q'
        'QiCEEJIk2ZrmFIFQsaooSsw0zLs/eP+dP5wIgtLd7Tdt2mQNGzH6Vk3Tnk6lks7osXbLsgxVkuRvhfG5EOiaq2xZhpxKJixZ'
        'UV0ul+unRaUDDuzcsf3dSCSi7Nu3T3zhAQsWyCxcaP/gkssv1VTn9kw66YoeP4osyzLnwLBt2w4VleB0edJZM3Plx++/+17O'
        '5tySyhdeeKHmCw7YLoQYebT9c6u7d5wjwyopPU+RJGl3XD9y5cGDB7OALXfVStsbKL1eUdWRun7MFEKca8YjhFB0/ZipqOpI'
        'b6D0esAOh8Oq3NLSXwAykjLLyGaEmc18K2K9J7nBzGYkI5sRSMosQG5p6S8kgCEjRvyNS/Hsj3XoWjIRQ5blcw+BzlwgPF4/'
        '/kAwm7aSQ/bv2fM/MoBqaxdJkqyZRlb01fLLsoyiyF0/lb7yAqnTRllTbe2iHEVEVqTRQgjJsky70PZLkoSqqsQTCTo6YqRS'
        'KaLRKLLcCUah321Zpi2EkGRFGg2gdj1z9MUKqKpKOp2mra2dyZOvY/DgwRw+fJgBAwawcmUtmqbh9/uxLIs+oNyObgBIBX2b'
        'oihYlkVbWzvf/34Zixc9RmVlhGTX6g8pG8R1P5nEI48+xptv/hc+nx+Xy4lpmoX0B5EPgULGuSzLRKNRhBA8+MAveW1LIzNu'
        'vYlsNktJUYghZYOI6jEqKip48YWNPPHEYkKhIMeOHcuDV+gesmBxnkgk6OjooKqyki1Nr7Lg1w/h8/lIpbMEg35eeOll6lY9'
        'jap2OmImk6V6zmy2tWxlXvVcLNNC13UURSlYfpALEeeGYdDW1saYMaPZuGEdq+pWMmRIObF4Er/Pw/79nzBz5mxuuukW7px/'
        'Fz+dMpVt27ZRFAqQTGXw+XwseuxhXnxxI383fjwdHR2kUikcDpXTnaTl0xnnAG1t7fTv35/alct5fuN6Kq6+mo5YDLdLIx6P'
        's/Dffss1EyZSv2Ytfr+f0tJS3n77HabdUMnc6vkcOHCAgN/LcT3GyJEj2bChgadW1VJWNpgjR1qxLCvvMadl3gD9BgwMS5Jc'
        'kUzE7FMFRZZlJElC13U0TePee+5m6e+XcNWPriSZSuPUNGzb4rnV9cy+fS4vvPASbrcbj8eDbdvYto3L5URVHWzfvp2NG5/H'
        'MEz+9odjcblcRKM6o0dfzrRp0/D5fbz33h7a29vxer1d4oc41fC0PV6/LITY2nbk0LZeASBJEslkknQ6TVVlJctrnqQyMg2Q'
        'sG2B1+Nha3Mz8+6Yz7Ka5ZimSTAYwLbtL028q4fH5/ORyWTY3NjI5s1NBAMBRo8eRSaTBWDCNeOZNGkierSDXe++i2maaJrW'
        'KwDk3iS6dDrN2LFXsGF9A6tWrWTYsGEkU5l8nN8263amTJ3GO+/spF+/fjgcjq8tbaZpoigKJSUlfPTRR8y8bTZVVT/jk08+'
        'IRjwkUimKSsr46mnatmwvoGxY68gnU73Ki/0yAMURaGjo4N777mbVXUrGDx4MLFYHMuyOHz4MDU1K5h/1z3s2rWLYDCIpmlY'
        'lnUqnB1N03C5XLy/dy/1a9bS2tbGD8rLcblcpNMZhg0bys0330gmnaG5uQW32/1XhcNp8QAhBLIsM378eGRJIhrVkWUZh8PB'
        'kiVL+fWvHiKZSlFaWooQAts+dRkxlx9KSkpIpdMsevQRlixZisPh6OIWOrIkdc5BlnvMHHtVBdLpNLYQKIqCEIJMJsPjjy9i'
        'c2MTFw0fTltbG4Zh9Chrq6qKZVm0trYyfNhQGtat54knFpHJZBBd77SFIJ1On7ky2KW/IYTA5XIRCvrJZDJUVFSwpfFVHl+8'
        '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'
    ),
    'forme_cylinder.png': (
        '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'
    ),
    'forme_cylinder_150.png': (
        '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'
        'AAAAAElFTkSuQmCC'
    ),
    'forme_cylinder_200.png': (
        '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'
    ),
    'forme_slot.png': (
        'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAESklEQVR4nMWXTWxUVRTH/+e8d9/Me1Nnxka6lcSFhhCgKW1pJYDK'
        '90IXMrVo0JhA0YUxbtSNmTQoEBcSSjR8JBqRjTRs3BiNGxIs1YDT0kqUDQsTMkqxn/PxPu47LtoprZ2PQgv8k7e57+ae3zn3f897'
        'l3BXDCAEACLCtm176vNKSeD7hCXIVHlxfIf270+Nd3R06AWx5g60t7/42NhU9j2vWNjpa/8pCGjOnPuVAIDBnLWizvd2PHk80/fT'
        'LSBlAL2a0uk0d3d3h+vWbVw1WRg/5xYLjb7vQcJwiXHni4iglAVlWVk7lnjp+mD/r0CaCYDR1LS1bmwyeymfm1wdBIHHzCaWnvn/'
        'JSKhBkg5sbrRuvgTW4Yzl4YYgM65Y+96rlsKbmF6S2iZHyZiBSBw3eLjxcLksXQ6TdTU1KXGJn6+nMtNNoqIADCWOfNylYDt1OWT'
        'K1auZk7+Ew90sDIMQ57J/EGLACAMw5jvjT/DhqEEIHkIgReSMIcPI+OqeuQAZq0JRARmxrQ/Fy8igoggrNFPqgIwM4IgwOjoGJSq'
        'yTovuO/7iEajcBwHWuuKcyuuyswoFAqIx+Po6jqALZs3wTBMiAioSosSAQyDMTg4iLNnz+HPGzcQj8crQpQFKGVQX1+Pc998jbYN'
        'LcgXXLiuC+bqtpkGJGzetBF7OzvR0bkXmcwAHMcpux1lAZgZU1NTOHrkMNo2tOCzYz04eeo0tNYgIsx8X8qhAwC01tixfTtO9BzD'
        'iZ4ePP/C1opeWABARPA8Dw0NDdi1ayeGhq/j0MefAACUUjVNVTLtqTNn0NzSjDff2Ie1a9egv/+XsltRtgIiAqUUHMfBzZs34Xke'
        'kslk1cDzFjVNMDNGRkbATIhG7YqnaAGAiMCyLGSzWfT19WH3rh3oSKXw7fnzME1zdk61CgRBgNaWZry+7zVk/76N4aEh2La9eA+U'
        'sjhy9FM0N6/HV1+eRtfBA8jlcjDYQGUP3H3zbHs7IpaJt95+B7dH7iCRKH8SygKEYYhYLIZMJoOX93Tgww/eR2trK0zTnHV5RQAR'
        'MDMGBgbw+RcnceHCBSQSiXs7hsC0kxOJBK5dG8Irna+ioaFhtrvV6gPMjDt3/oXnuUgmk/fXiEoQjuMAACYmJu6pHUciFmw7WjV4'
        'TQAAs8YpGXCxEpGawRcFMHfBB6FSX300PyQgYa19AuTe6rtsEsVGvcozcZaIBA+zEkRFUuZf3N/bW7Ci9ndKWSQitV2zdGlmE5ay'
        'BoYuXxxmAFxXv+K4qazbAJSIBHhglRAdhpqitk2OU/cRiIQwcy9ctbapJT+V+8EtFpNa+1hWCAFAIGYTEduGHXEO/nH9t9OpVMqY'
        '7mmplIHeXr1mfVujmyscLnrFtlDrxLIBAABRMRKxr0RisUO/X+37ETOJz2mq07dVAGh7bveT+YmxpzVIBLKkOyJpLYZhkLLUrSuX'
        'Lw7PDBsANAD8B8i00n56ifYzAAAAAElFTkSuQmCC'
    ),
    'forme_plane.png': (
        'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAEvklEQVR4nLVXXWxURRT+zsydu/fubtn+7Zv8GMy2QRTWtiYQA+0C'
        'iREjUVkSA74I0Ufjo6jZEBNfDa/GHx7Ql0ZNjI3RyNIWpAQqVVqIqSEgICwa7XaXvT9779zxoaV22213S9svuS838833nTPnnMkQ'
        '/gcDEAAAEWHPnv3NlhDK9zzCMqAJS4W9MB05kp48cOCAnKc1+8f27S805O/n3io79rOe9DZCgWateVgoAOCM5XQj/J25pvH4yLkf'
        '7wBpDvRKymQy7NixY8HWrc9sKtqTJ13HTnpeGSoIlqlbCSKCEDqErufMSGzf1V/PXwAyjADwjo7d0Xwxd9YqFTf7vl9mjGlYfuRz'
        'oZQKJEAiHIlORNe0do+NnB1lAGTJzb9Zdt0H4jqmjoRW+GNETADwXddpcuzih5lMhqij43WRL/w0VCoVk0opBYCvcOTVMgEzHLUa'
        '4xs2M9b41xpf+huCIGDTka82CACCIIh45cl2jXOhAFI1WbS8kphK7pw9GQu0WkTGGIIggOd5Dy3OGAPnvKqJRQ0QERzHga7raG5u'
        'gpQBlpIIpQBN02DbNorFIgzDmGdiQQNEBCl9xONxvPvOUbz04j6UPR9EVNdxPBAKAolr167jtcOHcfduDkIIzPawoAHOOSYmJnD0'
        '6Nt49dAruDg8gnw+D01oQJVUVokAvuejLZFAV2cS3Tt34uNPPkVLSwuCQM4sW9CA53mIxWLYvWs3/vl3AgcPHsIfN2/CMAwENaYk'
        'EUEpBaUUzgz2IxIN41Q2i3A4DCllxdqqBhhjsCwL7W1tSCQew+DgWeTu3UM8Hq8pXsFvb8MTmx9H/8AZ3Lp1Gw0NDfP4CxpwHAfd'
        'Pd3QhYZs9vRMF9RtwLaxc8cOaBpHNnsavu/PdFTF2mobSClhmiae37sXrlvGqWwWoVCoLvEZvmFgbx38eQYYY7BtG4lEAl2dT+Hi'
        '8CWMj4/DNM26o18Kv6oB13WxK5VCKKSjr68PtuOA8/quiLn8b/v6YNv2gvx5NRAEATRNQyrVA9+XGBgcRNg0ZzavB0IIpFI9KHs+'
        '+k/3L9o5FQaICK7rYu3aR5BMbsHo2BVcvjwKIkKhUKg6SudG7zgO1q9bh+TWLRgf/x3Xb9xYtH4qDHDOYVkWdqVSaGluQum+ha+/'
        '+nJpw8f30RiLoaWlCSc//wKTk5NobW2F7/u1DUgpEYlE0D8wgIvDI9i48VF0dXXOZKcWHmSICBg6fwGfnTiBSCSyaPFWGFBKQQiB'
        '27f/xMv70zBNE77vL/kC4pyjUCjAdcswzcUn57wiVErBMAw4jgPLsupXnruxptUUn22g4oCVUuCc19161aFq3xkgpUnpEaCqZmL1'
        'oQTjzcJixHJEpDAnE6sKIoeEdoud7+21dcP8RgidlFKyNnPZkIxp0IX+y+jQwBgDwKLN8eOa0P8GIJRSPlYtE0oGgSTDNCkcjr4H'
        'IkWYfhdu2tLxtHW/9L3rOI1SelhREwoAgRjTEDJNmKHwG79dvfRROp3mUx2eTnP09sonO7cl3ZL9gVN2tgVSxlbMAAAQOaGQORyK'
        'RN6/8vO5HzAd+KwRM/VaBYBtPc+ttwr5NglSCmpZDwKSUnHOSejizvDQwNj0bw5AAsB/5fQ87A+8LHUAAAAASUVORK5CYII='
    ),
    'forme_slot_150.png': (
        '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'
    ),
    'forme_plane_150.png': (
        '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'
    ),
    'forme_slot_200.png': (
        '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'
        'H9lmmPAAAAAASUVORK5CYII='
    ),
    'forme_plane_200.png': (
        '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'
    ),
    'forme_library.png': (
        'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAEXElEQVR4nL2X22tcVRTGv7X3PieTOZdkoAlIQEup8VaqtDYJTaKW'
        'iDFNtYIGWtSiLz4J/gP1SXypIKJCL3hBFBVC0wf1RRARhWAmwcaYxr9A6kPizGQuOTNn7+XDXMxkziSTZuIH+2HOfGevtdfa+3fY'
        'hLIEADM4OH4wu5F6qVjceIwNdwMMMBH2ImIGCETIKsv+1Y15XySTPy5XY9LU1JScnp7WRx4efDWfy14qFjcOaB2CmfcUNyITSCVh'
        'Wx3ZWNx7a2Vp7hIASQDw0NGhC7lc+rN8LgMAmkjsbdVNxGXJuOMh7jgXV5YW3qbjw0/evXr7r6V8Lu0SCQYg9yP4JhljtIm7vkgk'
        'eodEYT31SlgKfAD/R3AAEESCSkEgCvns66pYLD6hdchEItItpQRt2YfMDK31HfkAgIiE1iGXwuJJBYMuZiYADX0nIqTTaRSLxbrn'
        'lmXB9/3aRm3Vt3V6sPEUCI0pViYtFAp45swkBgdOgISorWp5+RZmZm7Asm0IIZDP58u+wYG6pDb7okVGgRtXLqVEOp3BmckJfPXl'
        '5wCAIAjAzIjFYgAAz/Nw7aOPoaTE0+NP1Xxb5Xkerly9hkQiEdWO6MYTEYJgAyMjwwCA+x44gonJszh3/mXc1XcP1tb+wdjYKbAx'
        '2AgCjIwMg5nxyLETOHioH/f2P4hDh+/H6uoaxsZORe6DqlSzP4gIWmsEQYC+vj5cn/4ajuPg7HPPI7OegdGm7AOhVCqBiJBKpZBK'
        'rcOyFcJSCcYYlEqlpsG3TaAqZobnukgkugEAXd1dYBNNSaUULEvBUgpgbjgVUYo+e5XAUkrYto255DwmTj+L8y9ewDfffgfXdSFV'
        'GRkMhm1bMMbAGIMwDBGGYe233XQDVpJuFtyybSwu/g4hBG79sYh0Og1mxvvvvYuengNIJucBItiWhZs3y775uVlorUFEMIbR29uD'
        'ZHIeQjRdZ3QCWmt0+T6uz9yA73sYHR2BFOUVG2Pw281FXL5yFa7jQAhR56uKQDWf7/tNNyId7j+azGZTjzKzQURLcrkcjDH1LxHB'
        'cZy6HrfqqxYZADmuf7t5bSoTCCFhmP8bhiGEqCtrq74obXsMC4UCTk+Mb0u4Kgl38u0qgSgSblWbSBh9DDeTcDvC7TsJWyHcvpMQ'
        'aJ1wd0LCpgkwNxKOCA2EiyJhlG9XCVRJuBPh2kNCQsOXJYqEVW0mXLtIOJ/Npo43I2Emk2l4WQgB3/fretyqr1pkAOS43t8KRHki'
        '4mYXkUQiEfl8a7BWffUSBaUsa1YIOaq1NlG7dvsJdu8DAGY2SimhlFoQjud8qmy7WKmA2enlNoiZDVt2jDpc97JYmP3pz3jcvxh3'
        'PGmMJmbWKPeo7YOZtTHadHa6KtYZ/3Ap+csPAoBcWZp7J+54bzquHyplSZTvCG0fUikZd3wZd/wPzr2w8AaA2iVUADDHBh4fyhey'
        'r5WC4CQzd7W18CSylm0txDqcTxYXfv6+khT+BUvczYUyYyD6AAAAAElFTkSuQmCC'
    ),
    'forme_library_150.png': (
        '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'
    ),
    'forme_library_200.png': (
        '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'
        'RU5ErkJggg=='
    ),
}
