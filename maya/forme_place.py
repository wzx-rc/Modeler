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

VERSION = "0.17.3"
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
        """The scan the tools read: the mesh picked in the SCAN slot, else
        the one IMPORT SCAN brought in."""
        root = scan_slot()
        prefix = (root if root else "|" + SCAN_GROUP) + "|"
        return [(p, f) for p, f, _ in self._meshes if p.startswith(prefix)]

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
        bb = cmds.exactWorldBoundingBox(scans)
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
        bb = cmds.exactWorldBoundingBox(scans)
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


SCAN_SLOT_KEY = "formePlaceScan"   # fileInfo: the uuid of the mesh picked as the scan (kept with the scene)


def scan_slot():
    """The node picked as the scan (long name), or None (nothing picked, or
    it is gone)."""
    try:
        got = cmds.fileInfo(SCAN_SLOT_KEY, query=True) or []
    except Exception:
        return None
    if not got or not got[0]:
        return None
    nodes = cmds.ls(got[0], long=True) or []
    return nodes[0] if nodes else None


def pick_scan(nodes=None):
    """The scan slot set to the first mesh of `nodes` (default: the
    selection; a shape or faces count for their object). Its long name, or
    None when there is no mesh in them."""
    if nodes is None:
        nodes = cmds.ls(selection=True, long=True, objectsOnly=True) or []
    for n in cmds.ls(nodes, long=True, objectsOnly=True) or []:
        if cmds.nodeType(n) == "mesh":
            n = (cmds.listRelatives(n, parent=True, fullPath=True) or [n])[0]
        if n.startswith("|" + RT_GROUP):
            continue                              # (the retopo's own net is never the scan)
        if cmds.listRelatives(n, allDescendents=True, type="mesh", fullPath=True):
            cmds.fileInfo(SCAN_SLOT_KEY, cmds.ls(n, uuid=True)[0])
            return n
    return None


def clear_scan_slot():
    try:
        cmds.fileInfo(remove=SCAN_SLOT_KEY)
    except Exception:
        pass


def scan_target():
    """The scan the PLACE options act on: the mesh picked in the SCAN slot,
    else the imported Forme_Scan; None."""
    got = scan_slot()
    if got:
        return got
    return "|" + SCAN_GROUP if scan_exists() else None


def _in_scan_layer(node):
    if not cmds.objExists(SCAN_LAYER):
        return False
    members = cmds.editDisplayLayerMembers(SCAN_LAYER, query=True, fullNames=True) or []
    return any(cmds.ls(m, long=True) == cmds.ls(node, long=True) for m in members)


def scan_state():
    """(shown, ghost, locked) of the scan (scan_target), or None without one."""
    node = scan_target()
    if node is None:
        return None
    if _in_scan_layer(node):
        shown = bool(cmds.getAttr(SCAN_LAYER + ".visibility"))
        locked = cmds.getAttr(SCAN_LAYER + ".displayType") == 2
    else:
        shown, locked = bool(cmds.getAttr(node + ".visibility")), False
    shapes = cmds.listRelatives(node, allDescendents=True, type="mesh", fullPath=True) or []
    sgs = set(cmds.listConnections(shapes, type="shadingEngine") or []) if shapes else set()
    ghost = (cmds.objExists(SCAN_MAT) and (SCAN_MAT + "SG") in sgs
             and cmds.getAttr(SCAN_MAT + ".transparencyR") > 0.01)
    return shown, bool(ghost), bool(locked)


def scan_set(shown=None, ghost=None, locked=None):
    """The scan (scan_target) shown, see-through (its grey material) or
    locked (Reference): an imported scan or any mesh picked in the slot."""
    node = scan_target()
    if node is None:
        return None
    if not cmds.objExists(SCAN_LAYER):
        cmds.createDisplayLayer(name=SCAN_LAYER, empty=True, noRecurse=True)
    if (shown is not None or locked is not None) and not _in_scan_layer(node):
        cmds.editDisplayLayerMembers(SCAN_LAYER, node, noRecurse=True)
        cmds.setAttr(node + ".visibility", 1)
    if shown is not None:
        cmds.setAttr(SCAN_LAYER + ".visibility", int(bool(shown)))
    if ghost is not None:
        sg = _material(SCAN_MAT, SCAN_GREY, GHOST if ghost else 0.0)
        shapes = cmds.listRelatives(node, allDescendents=True, type="mesh", fullPath=True) or []
        if shapes and sg:
            cmds.sets(shapes, edit=True, forceElement=sg)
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
# A test scan made here: a dense box, as a scanner would give it
# --------------------------------------------------------------------------
def test_box(size=(40.0, 20.0, 24.0), r_side=6.0, r_cap=1.0, step=0.5):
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
RT_SIZE = 4.0                # mm: a quad's wanted side (a new curve's spans: its length / this), without a scan
RT_DENSITY_SPANS = 25.0      # at density 1, a quad's side is the scan's diagonal / this (low, whatever the scene's scale)
RT_CORNER = 35.0             # degrees: a loop of more than four points turns at least this much at a corner
RT_STROKE_CORNER = 55.0      # degrees: a freehand stroke turning this much (over 5 % of its length) gets a point there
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


def rt_straight_on(surf, L, up):
    """The points L (a straight line, mm) put on the scan along `up` only:
    each where the line through it along `up` meets the scan, the nearest
    meeting; where none is near, its closest point's height along `up`.
    Seen along `up`, the line stays straight."""
    L = np.array(L, dtype=float).reshape(-1, 3)
    Q, N = surf.closest(L)
    Mc = getattr(surf, "last_mask", None)
    Q, N = np.array(Q, float), np.array(N, float)
    flat = L + ((Q - L) @ up)[:, None] * up        # (the closest point's height, not its side step)
    reach = max(1.0, 0.25 * float(np.linalg.norm(L[-1] - L[0])))
    got = surf.along(L, up, reach) if hasattr(surf, "along") else None
    if got is None:
        return flat, N
    Ma = getattr(surf, "last_mask", None)
    P, Nn = got
    ok = np.isfinite(P).all(axis=1)
    out = np.where(ok[:, None], P, flat)
    if Mc is not None and Ma is not None and len(Mc) == len(Ma) == len(L):
        try:
            surf.last_mask = np.where(ok, Ma, Mc)
        except Exception:
            pass
    return out, np.where(ok[:, None], Nn, N)


def rt_unmask_line(L0, L, M):
    """A line put on the scan (L, from L0) where the points M are on masked
    faces: their offset from L0 taken from the unmasked points round them
    (along the line), as if the scan were smooth there."""
    L0, L = np.array(L0, float), np.array(L, float)
    D = L - L0
    s = _rt_along(L0)
    ok = ~np.asarray(M, bool)
    if not ok.any():
        return L0.copy()
    for k in range(3):
        D[:, k] = np.interp(s, s[ok], D[ok, k])
    return L0 + D


def rt_harmonic(D, fixed, pairs, iters=400, start=True):
    """The values D (n, 3) of the free points (not `fixed`) made smooth
    between the fixed ones: each the mean of its neighbours (`pairs`: the
    edges (i, j)), as a membrane."""
    D = np.array(D, float)
    free = ~np.asarray(fixed, bool)
    if not free.any() or not len(pairs):
        return D
    pairs = np.asarray(pairs, int)
    i = np.concatenate([pairs[:, 0], pairs[:, 1]])
    j = np.concatenate([pairs[:, 1], pairs[:, 0]])
    cnt = np.bincount(i, minlength=len(D)).astype(float)
    if start and (~free).any():
        D[free] = D[~free].mean(axis=0)
    for _ in range(iters):
        S = np.zeros_like(D)
        np.add.at(S, i, D[j])
        avg = S / np.maximum(cnt, 1.0)[:, None]
        D[free & (cnt > 0)] = avg[free & (cnt > 0)]
    return D


def rt_grid_angle(X):
    """A grid's worst quad corner (degrees), -1 when a quad is turned over
    (its normal against the grid's mean one)."""
    X = np.asarray(X, float)
    if X.shape[0] < 2 or X.shape[1] < 2:
        return 90.0
    P = (X[:-1, :-1], X[:-1, 1:], X[1:, 1:], X[1:, :-1])
    n = np.cross(P[2] - P[0], P[3] - P[1])
    mean = n.reshape(-1, 3).sum(0)
    if float(np.linalg.norm(mean)) > 1e-12 and np.any((n.reshape(-1, 3) @ mean) <= 0.0):
        return -1.0
    worst = 180.0
    for k in range(4):
        a, b = P[(k + 1) % 4] - P[k], P[(k - 1) % 4] - P[k]
        la, lb = np.linalg.norm(a, axis=-1), np.linalg.norm(b, axis=-1)
        c = (a * b).sum(-1) / np.maximum(la * lb, 1e-12)
        worst = min(worst, float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))).min()))
    return worst


def rt_grid_better(X):
    """The Coons grid X, or its smoothed inside when that has a wider worst
    corner: a side that turns (a fillet arc, a rounded corner) bends the
    rows next to it, the smoothing spreads the turn over the whole patch."""
    if X.shape[0] < 3 or X.shape[1] < 3:
        return X
    R = rt_relax_grid(X)
    a, b = rt_grid_angle(X), rt_grid_angle(R)
    return R if b > a + RT_RELAX_GAIN else X


def rt_relax_grid(X, iters=None):
    """A grid's inside made smooth (each point the mean of its four
    neighbours), its border kept: in a wide corner the Coons blend throws
    the first points out past the border, this brings them back in."""
    X = np.array(X, float)
    rows, cols = X.shape[0], X.shape[1]
    if rows < 3 or cols < 3:
        return X
    n = iters or min(120, 3 * max(rows, cols))
    for _ in range(n):
        X[1:-1, 1:-1] = 0.25 * (X[:-2, 1:-1] + X[2:, 1:-1] + X[1:-1, :-2] + X[1:-1, 2:])
    return X


def rt_unmask_points(X0, X, M, pairs):
    """Points X0 put on the scan (X); where they are on masked faces (M),
    their offset to the scan made smooth from the points round them."""
    M = np.asarray(M, bool)
    if not M.any():
        return X
    D = rt_harmonic(np.array(X, float) - np.array(X0, float), ~M, pairs)
    return np.array(X0, float) + D


_RT_PLASMA = None


def rt_quads_angle(X, quads, X0=None):
    """The worst corner of the quads (degrees); -1 when one is turned over
    from how it was in X0."""
    if not len(quads):
        return 90.0
    F = np.asarray(quads, int)
    P = [X[F[:, k]] for k in range(4)]
    if X0 is not None:
        P0 = [X0[F[:, k]] for k in range(4)]
        n0 = np.cross(P0[2] - P0[0], P0[3] - P0[1])
        n1 = np.cross(P[2] - P[0], P[3] - P[1])
        if np.any((n0 * n1).sum(axis=1) <= 0.0):
            return -1.0
    worst = 180.0
    for k in range(4):
        a, b = P[(k + 1) % 4] - P[k], P[k - 1] - P[k]
        c = (a * b).sum(axis=1) / np.maximum(np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1), 1e-12)
        worst = min(worst, float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))).min()))
    return worst


def _rt_dense(G, step):
    """A polyline resampled every `step` (its ends kept)."""
    G = np.asarray(G, float)
    s = _rt_along(G)
    if s[-1] <= 1e-9:
        return G[:1].copy()
    return _rt_resample(G, max(2, int(math.ceil(s[-1] / max(step, 1e-9))) + 1))


def rt_guide_pull(X, quads, fixed, G, w, size):
    """A guide curve G laid in a filled loop (points X, `quads`, its border
    `fixed`): the row of inner points that runs along it (an edge loop,
    straight on through the quads, from the point nearest its middle) is drawn onto it
    by `w` (0..1), the other inner points follow smoothly. Moves stay along
    the surface (no push in or out). (new X, the row) or (None, None) when
    no row could be made without turning a quad over."""
    X = np.asarray(X, float)
    fixed = np.asarray(fixed, bool)
    n = len(X)
    inner = np.flatnonzero(~fixed)
    if not len(inner) or len(G) < 2 or w <= 0.0:
        return None, None
    Gd = _rt_dense(G, 0.25 * size)
    sG = _rt_along(Gd)
    near = lambda Q: np.argmin(np.linalg.norm(np.asarray(Q)[:, None, :] - Gd[None], axis=2), axis=1)
    nb = [set() for _ in range(n)]
    faces_of = {}
    for f in quads:
        for k in range(len(f)):
            a, b = int(f[k]), int(f[(k + 1) % len(f)])
            nb[a].add(b)
            nb[b].add(a)
            faces_of.setdefault((min(a, b), max(a, b)), []).append(f)
    tG = np.gradient(Gd, axis=0)
    tG /= np.maximum(np.linalg.norm(tG, axis=1), 1e-12)[:, None]

    def sides(u, frm):
        out = set()
        for f in faces_of.get((min(u, frm), max(u, frm)), []):
            k = list(f).index(u)
            out.update((int(f[k - 1]), int(f[(k + 1) % len(f)])))
        out.discard(frm)
        return out

    def ahead(u, frm, way):
        """The next point of the row from u (coming from frm): straight on
        through the quads (the edge facing the one it came by), else the
        one going most along the guide."""
        cand = [v for v in nb[u] if v != frm]
        if frm >= 0:
            side = sides(u, frm)
            straight = [v for v in cand if v not in side]
            if len(straight) == 1:
                return straight[0]
        if not cand:
            return None
        k = int(near(X[[u]])[0])
        d = [float(_rt_unit(X[v] - X[u]) @ tG[k]) * way for v in cand]
        j = int(np.argmax(d))
        return cand[j] if d[j] > 0.3 else None

    def walk(u, frm, way):
        out, seen = [], {u}
        while True:
            v = ahead(u, frm, way)
            if v is None or fixed[v] or v in seen:
                return out
            k = int(near(X[[v]])[0])
            if k in (0, len(Gd) - 1):
                # past the guide's end: the last point taken only when it is close to that end
                if np.linalg.norm(X[v] - Gd[k]) < 0.6 * size:
                    out.append(v)
                return out
            out.append(v)
            seen.add(v)
            frm, u = u, v
    def row_from(s0):
        """The edge loop through s0 that goes along the guide (both ways)."""
        k0 = int(near(X[[s0]])[0])
        t_here = tG[k0]
        first = [v for v in nb[s0] if not fixed[v]]
        if not first:
            return [s0]
        go = max(first, key=lambda v: float(_rt_unit(X[v] - X[s0]) @ t_here))
        fwd = [go] if float(_rt_unit(X[go] - X[s0]) @ t_here) > 0.3 else []
        if fwd:
            fwd += walk(go, s0, 1.0)
        back = walk(s0, fwd[0] if fwd else -1, -1.0)
        return back[::-1] + [s0] + fwd
    # the row: an edge loop through a point near the guide (near its quarter, middle or three
    # quarters), the one that stays closest along the whole guide
    cand = []
    for f in (0.25, 0.5, 0.75):
        q = Gd[int(round(f * (len(Gd) - 1)))]
        d = np.linalg.norm(X[inner] - q, axis=1)
        cand += [int(inner[j]) for j in np.argsort(d)[:2]]
    row, score = None, np.inf
    for s0 in dict.fromkeys(cand):
        r_ = row_from(s0)
        kk = near(X[r_])
        gap = float(np.linalg.norm(X[r_] - Gd[kk], axis=1).mean())
        cover = (sG[kk.max()] - sG[kk.min()]) / max(sG[-1], 1e-12)
        sc = gap + 2.0 * size * (1.0 - cover)
        if sc < score:
            row, score = r_, sc
    # where each row point goes on the guide: along it as the row is along itself (no bunching)
    t0, t1 = sG[near(X[row[:1]])[0]], sG[near(X[row[-1:]])[0]]
    if len(row) == 1:
        T = Gd[near(X[row])]
    else:
        f_ = _rt_along(X[row])
        f_ = f_ / max(f_[-1], 1e-12)
        at = t0 + f_ * (t1 - t0)
        T = np.stack([np.interp(at, sG, Gd[:, c_]) for c_ in range(3)], axis=1)
    # the surface's normal at each point (its quads'), moves kept along it
    N = np.zeros((n, 3))
    for f in quads:
        q = X[list(f)]
        N[list(f)] += np.cross(q[2] - q[0], q[3] - q[1]) if len(f) == 4 else np.cross(q[1] - q[0], q[2] - q[0])
    N /= np.maximum(np.linalg.norm(N, axis=1), 1e-12)[:, None]
    pairs = np.array(sorted({(min(a, b), max(a, b)) for a in range(n) for b in nb[a]}), int).reshape(-1, 2)
    on_row = np.zeros(n, bool)
    on_row[row] = True
    # near the border (which does not move) the row is drawn less far: its quads there are not crushed
    hop = np.where(fixed, 0, 10 ** 6)
    front = list(np.flatnonzero(fixed))
    while front:
        nxt = []
        for u in front:
            for v in nb[u]:
                if hop[v] > hop[u] + 1:
                    hop[v] = hop[u] + 1
                    nxt.append(v)
        front = nxt
    ease = np.array([{1: 0.5, 2: 0.85}.get(int(hop[v]), 1.0) for v in row])[:, None]
    Q4 = [list(f) for f in quads if len(f) == 4]
    worst0 = rt_quads_angle(X, Q4)
    for _ in range(6):
        D = np.zeros_like(X)
        D[row] = w * ease * (T - X[row])
        D = rt_harmonic(D, fixed | on_row, pairs, iters=min(600, 4 * int(math.sqrt(n)) + 60), start=False)
        D -= (D * N).sum(axis=1)[:, None] * N
        Y = X + D
        worst = rt_quads_angle(Y, Q4, X)
        if worst >= min(RT_GUIDE_ANGLE, worst0):
            return Y, row
        w *= 0.7                                   # (a quad turned over or crushed: drawn less far)
    return None, None


def rt_plasma():
    """PLASMA Dessin's fill (WZX Retopo, its own package plasma_dessin in
    Maya's scripts): its assembly module, or None when it is not there."""
    global _RT_PLASMA
    if _RT_PLASMA is None:
        try:
            from plasma_dessin.core import assembly
            _RT_PLASMA = assembly
        except Exception:
            _RT_PLASMA = False
    return _RT_PLASMA or None


def rt_stroke_corners(L, closed=False, turn=RT_STROKE_CORNER, win=0.05):
    """Where a drawn line turns sharply (a corner, even rounded): indices
    of its points, its ends left out. The turn is read between the line
    `win` of its length before and after each point, so a wobble or a
    smooth round (a circle) has none."""
    L = np.asarray(L, float)
    if len(L) < 5:
        return []
    s = _rt_along(L)
    if s[-1] < 1e-9:
        return []
    n = 240
    t = np.linspace(0.0, s[-1], n + 1)
    R = np.stack([np.interp(t, s, L[:, k]) for k in range(3)], axis=1)
    if closed:
        R, t = R[:-1], t[:-1]
    m = max(2, int(round(win * n)))
    k = len(R)
    idx = np.arange(k)
    if closed:
        A, C = R[(idx - m) % k], R[(idx + m) % k]
    else:
        A, C = R[np.clip(idx - m, 0, k - 1)], R[np.clip(idx + m, 0, k - 1)]
    d0, d1 = R - A, C - R
    d0 /= np.maximum(np.linalg.norm(d0, axis=1), 1e-12)[:, None]
    d1 /= np.maximum(np.linalg.norm(d1, axis=1), 1e-12)[:, None]
    ang = np.degrees(np.arccos(np.clip((d0 * d1).sum(axis=1), -1.0, 1.0)))
    if not closed:
        ang[:m] = ang[k - m:] = 0.0
    out = []
    for i in range(k):
        if ang[i] < turn:
            continue
        near = [(i + j) % k if closed else i + j for j in range(-m, m + 1) if closed or 0 <= i + j < k]
        if ang[i] < max(ang[j] for j in near) or any(ang[j] == ang[i] for j in near if j < i):
            continue                              # (the sharpest of its neighbourhood, the first of a plateau)
        out.append(int(np.argmin(np.abs(s - t[i]))))
    return sorted(set(i for i in out if 0 < i < len(L) - 1))


def rt_shape_outline(kind, x0, y0, x1, y1, per=4):
    """A shape drawn by a drag from (x0, y0) to (x1, y1), on the screen
    (port pixels): its four sides, each a list of points from one of its
    four points to the next. Circle: centre to edge; rectangle and slot:
    corner to corner (the slot's ends round, along its long side). None
    when too small."""
    if kind == "circle":
        r = math.hypot(x1 - x0, y1 - y0)
        if r < 4.0:
            return None
        a0 = math.atan2(y1 - y0, x1 - x0)
        return [[(x0 + r * math.cos(a), y0 + r * math.sin(a))
                 for a in np.linspace(a0 + k * math.pi / 2, a0 + (k + 1) * math.pi / 2, per + 1)] for k in range(4)]
    xa, xb, ya, yb = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    if xb - xa < 4.0 or yb - ya < 4.0:
        return None
    if kind == "rect":
        P = [(xa, ya), (xb, ya), (xb, yb), (xa, yb)]
        return [[P[k], P[(k + 1) % 4]] for k in range(4)]
    if kind != "slot":
        return None
    flip = (yb - ya) > (xb - xa)                  # (a slot standing up: drawn lying, then turned)
    if flip:
        xa, xb, ya, yb = ya, yb, xa, xb
    r = 0.5 * (yb - ya)
    ym, c1, c2 = 0.5 * (ya + yb), xa + r, xb - r
    if c2 - c1 < 1.0:
        c2 = c1 + 1.0
    arc = lambda c, a, b: [(c + r * math.cos(t), ym + r * math.sin(t)) for t in np.linspace(a, b, 2 * per + 1)]
    out = [[(c1, ym - r), (c2, ym - r)], arc(c2, -math.pi / 2, math.pi / 2),
           [(c2, ym + r), (c1, ym + r)], arc(c1, math.pi / 2, 3 * math.pi / 2)]
    if flip:
        out = [[(b, a) for a, b in piece] for piece in out]
    return out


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
    fill = "grid"             # how loops fill, for every net: "grid" (a Coons grid, four corners) / "plasma" (PLASMA's Fill)
    follow = True             # Follow Scan Tension: inside loops of linear curves, the fill lies on the scan (off: stretched)
    """The net: points (nodes) on the scan, curves (edges) between two of
    them through their own middle points, each with a number of spans, and
    the planes some curves are held on. solve() reads its loops and fills
    them; mesh() gives the quads."""

    def __init__(self, size=RT_SIZE):
        self.size = float(size)
        self.nodes = {}       # id: {"p": point, "n": the scan's normal there, "lin": a linear point (square),
                              #      "r": a fillet point's radius (mm, 0: none)}
        self.edges = {}       # id: {"a": node, "b": node, "mid": [points], "n": spans, "planes": [ids]}
        self.planes = {}      # id: {"o": point, "n": normal, "hits": the clicks that made it, "world": degrees}
        self.holes = set()    # loops left empty on purpose: frozenset of their curves
        self._id = 0
        self.pos = {}         # node: where it is (its point put on its planes), by solve()
        self.curves = {}      # edge: {"line": dense points, "pts": spans + 1 points, "nrm": their normals}
        self.patches = []     # the loops with four corners
        self.loops = []       # the other loops: (curves, line, why, the loop's curves in order)
        self._kept = {}
        self.fillet_dots = {}  # fillet point: its arc's points (the mesh's), drawn as small dots
        self._uses = None
        self.guides = {}      # id: {"pts": points on the scan, "n": the scan's normals there, "w": influence 0..1}:
                              #      curves inside a loop that lead its rows (the loop is not cut, the scan kept)
        self.guide_rows = {}  # guide: the mesh points it leads (drawn)

    # ---- kept in the scene
    def dump(self):
        r = lambda v: [round(float(c), 5) for c in v]
        return json.dumps({
            "size": self.size, "id": self._id,
            "nodes": {str(i): dict({"p": r(N["p"]), "n": r(N["n"])},
                                   **({"lin": 1} if N.get("lin") else {}),
                                   **({"r": round(float(N["r"]), 5)} if N.get("r") else {}),
                                   **({"fs": int(N["fs"])} if N.get("fs") else {}),
                                   **({"bv_of": int(N["bv_of"])} if N.get("bv_of") else {}))
                      for i, N in self.nodes.items()},
            "edges": {str(e): dict({"a": E["a"], "b": E["b"], "mid": [r(m) for m in E["mid"]], "n": E["n"],
                                    "planes": list(E["planes"])},
                                   **({"bv": round(float(E["bv"]), 5)} if E.get("bv") else {}),
                                   **({"soft": 1} if E.get("soft") else {}))
                      for e, E in self.edges.items()},
            "planes": {str(k): {"o": r(pl["o"]), "n": r(pl["n"]), "hits": [r(h) for h in pl["hits"]],
                                "nrm": r(pl["nrm"]), "world": pl["world"]} for k, pl in self.planes.items()},
            "holes": [sorted(h) for h in self.holes],
            "guides": {str(g): {"pts": [r(q) for q in G["pts"]], "n": [r(q) for q in G["n"]],
                                "w": round(float(G["w"]), 3)} for g, G in self.guides.items()}})

    @classmethod
    def load(cls, text):
        d = json.loads(text)
        net = cls(d.get("size", RT_SIZE))
        net._id = int(d.get("id", 0))
        a = lambda v: np.array(v, float)
        net.nodes = {int(i): dict({"p": a(N["p"]), "n": a(N["n"]), "lin": bool(N.get("lin")),
                               "r": float(N.get("r", 0.0)), "fs": int(N.get("fs", 0))},
                              **({"bv_of": int(N["bv_of"])} if N.get("bv_of") else {}))
                     for i, N in d.get("nodes", {}).items()}
        net.edges = {int(e): {"a": int(E["a"]), "b": int(E["b"]), "mid": [a(m) for m in E["mid"]],
                              "n": int(E["n"]), "planes": [int(k) for k in E.get("planes", [])],
                              "bv": float(E.get("bv", 0.0)), "soft": bool(E.get("soft"))}
                     for e, E in d.get("edges", {}).items()}
        net.planes = {int(k): {"o": a(pl["o"]), "n": a(pl["n"]), "hits": [a(h) for h in pl.get("hits", [])],
                               "nrm": a(pl.get("nrm", pl["n"])), "world": float(pl.get("world", RT_PLANE_WORLD))}
                      for k, pl in d.get("planes", {}).items()}
        net.holes = set(frozenset(int(e) for e in h) for h in d.get("holes", []))
        # two straight curves between the same two points (left by a deleted point before 0.16.1): one kept
        seen = {}
        for e in sorted(net.edges):
            E = net.edges[e]
            k = (min(E["a"], E["b"]), max(E["a"], E["b"]))
            if not E["mid"] and k in seen:
                del net.edges[e]
            elif not E["mid"]:
                seen[k] = e
        net.guides = {int(g): {"pts": a(G["pts"]).reshape(-1, 3), "n": a(G.get("n", [])).reshape(-1, 3),
                               "w": float(G.get("w", 1.0))} for g, G in d.get("guides", {}).items()}
        for coll in (net.nodes, net.edges, net.planes, net.guides):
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

    def add_node(self, p, n, lin=False):
        i = self._new()
        self.nodes[i] = {"p": np.array(p, float), "n": _rt_unit(np.array(n, float)), "lin": bool(lin), "r": 0.0}
        return i

    def add_guide(self, pts, nrm, w=1.0):
        """A guide curve (points on the scan): it leads the rows of the loop
        it lies in, without cutting it."""
        P = np.asarray(pts, float).reshape(-1, 3)
        if len(P) < 2 or _rt_along(P)[-1] < 1e-6:
            return None
        g = self._new()
        self.guides[g] = {"pts": P, "n": np.asarray(nrm, float).reshape(-1, 3), "w": float(w)}
        return g

    def is_lin(self, e):
        """A curve between two linear points: a straight line in space (not
        laid on the scan), its middle points left out."""
        E = self.edges[e]
        if E.get("soft"):
            return False                             # (a knife loop follows the scan, whatever its ends)
        return bool(self.nodes[E["a"]].get("lin")) and bool(self.nodes[E["b"]].get("lin"))

    def set_lin(self, i, on):
        """A point made linear (or not): its curves to linear points lose
        their middle points (straight)."""
        if i not in self.nodes:
            return
        self.nodes[i]["lin"] = bool(on)
        if on:
            for e in self.edges_at(i):
                if self.is_lin(e):
                    self.edges[e]["mid"] = []

    def fillet_default(self, i):
        """A fillet point's first radius: a quarter of its shorter curve."""
        ln = [_rt_along(self.curves[e]["line"])[-1] for e in self.edges_at(i) if e in self.curves]
        return 0.25 * min(ln) if ln else self.size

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

    def split_edge(self, e, p, n=None, n1=None):
        """A new point on a curve, nearest p: the curve becomes two, its spans
        shared between them. The new node."""
        E = self.edges[e]
        line = self.curves[e]["line"] if e in self.curves else np.array([self.where(E["a"]), self.where(E["b"])])
        s = _rt_along(line)
        p = np.asarray(p, float)
        # the curve's point nearest p, between its dense points (not snapped to one of them)
        A, D = line[:-1], np.diff(line, axis=0)
        tt = np.clip(((p - A) * D).sum(axis=1) / np.maximum((D * D).sum(axis=1), 1e-12), 0.0, 1.0)
        j = int(np.argmin(np.linalg.norm(A + tt[:, None] * D - p, axis=1)))
        at = s[j] + tt[j] * (s[j + 1] - s[j])
        if len(line) > 2:
            at = min(max(at, s[1]), s[-2])
        j = min(int(np.searchsorted(s, at, side="right")) - 1, len(line) - 2)
        q = line[j] + (line[j + 1] - line[j]) * ((at - s[j]) / max(s[j + 1] - s[j], 1e-12))
        k = j if at - s[j] <= s[j + 1] - at else j + 1
        t = at / max(s[-1], 1e-12)
        step = s[-1] / max(len(line) - 1, 1)
        first, second = [], []
        for m in E["mid"]:
            sm = s[int(np.argmin(np.linalg.norm(line - m, axis=1)))]
            if abs(sm - at) <= step:
                continue                          # (the middle point the new one takes the place of)
            (first if sm < at else second).append(m)
        nrm = n if n is not None else (self.curves[e]["dn"][k] if e in self.curves else self.nodes[E["a"]]["n"])
        lin = bool(self.nodes[E["a"]].get("lin")) and bool(self.nodes[E["b"]].get("lin"))
        i = self.add_node(q, nrm, lin)
        if n1 is None:
            n1 = max(1, int(round(E["n"] * t)))
            n1 = min(n1, max(1, E["n"] - 1))
            n2 = max(1, E["n"] - n1)
        else:
            n1, n2 = n1                                 # (given: a knife loop's)
        del self.edges[e]
        for a, b, mid, sp in ((E["a"], i, first, n1), (i, E["b"], second, n2)):
            f = self._new()
            self.edges[f] = {"a": a, "b": b, "mid": mid, "n": sp, "planes": list(E["planes"]),
                             "bv": float(E.get("bv") or 0.0), "soft": bool(E.get("soft"))}
        self.holes = set(h for h in self.holes if e not in h)
        return i

    def merge_node(self, i, j):
        """Point i put onto point j (a point snapped and connected): its
        curves end on j now; a curve between the two goes, and a second
        straight curve between the same two points. j."""
        if i == j or i not in self.nodes or j not in self.nodes:
            return j
        gone = set()
        for e in self.edges_at(i):
            E = self.edges[e]
            E["a"] = j if E["a"] == i else E["a"]
            E["b"] = j if E["b"] == i else E["b"]
            if E["a"] == E["b"]:
                gone.add(e)
        for e in self.edges_at(j):
            E = self.edges[e]
            if e in gone or E["mid"]:
                continue
            for f in self.edges_at(j):
                F = self.edges[f]
                if f != e and f not in gone and not F["mid"] and {F["a"], F["b"]} == {E["a"], E["b"]} and f > e:
                    gone.add(f)
        for e in gone:
            del self.edges[e]
        if self.nodes[i].get("lin"):
            self.nodes[j]["lin"] = True                 # (a linear point moved stays linear)
        if self.nodes[i].get("r") and not self.nodes[j].get("r"):
            self.nodes[j]["r"] = self.nodes[i]["r"]
        del self.nodes[i]
        self.holes = set(h for h in self.holes if not (h & gone))
        self.purge()
        return j

    def remove_node(self, i, keep=(), planes=()):
        """A point taken away. Between two curves only: they become one
        straight curve between the two points left; else its curves go with it."""
        es = self.edges_at(i)
        if len(es) == 2:
            E1, E2 = self.edges[es[0]], self.edges[es[1]]
            x = E1["b"] if E1["a"] == i else E1["a"]
            y = E2["b"] if E2["a"] == i else E2["a"]
            if x != y and self.find_edge(x, y) is not None:
                # the two points left are joined already: no second curve over it (a loop would close on
                # itself between them and the loop beside it would not fill)
                del self.edges[es[0]], self.edges[es[1]]
                self.nodes.pop(i, None)
                self.purge(keep, planes)
                return self.find_edge(x, y)
            if x != y:
                mid = []  # linear: the two points left are joined straight
                both = [k for k in E1["planes"] if k in E2["planes"]]
                # (straight now: its spans from its own length)
                n = max(1, int(round(np.linalg.norm(self.where(y) - self.where(x)) / max(self.size, 1e-6))))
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
        lin = self.is_lin(e)
        key = (pa.tobytes(), pb.tobytes(), b"".join(m.tobytes() for m in E["mid"]), E["n"], tuple(ids),
               tuple((self.planes[k]["o"].tobytes(), self.planes[k]["n"].tobytes()) for k in ids), lin,
               getattr(surf, "mask_version", 0))
        got = self._kept.get(("c", e))
        if got is not None and got[0] == key:
            return got[1]
        if lin:
            # between two linear points: a straight line in space, the scan not followed
            t = np.linspace(0.0, 1.0, max(16, 3 * E["n"]) + 1)[:, None]
            line = pa + t * (pb - pa)
            na, nb = self.nodes[E["a"]]["n"], self.nodes[E["b"]]["n"]
            nn = na + nb
            nn = _rt_unit(nn) if np.linalg.norm(nn) > 1e-6 else _rt_unit(na)
            ts = np.linspace(0.0, 1.0, E["n"] + 1)[:, None]
            c = {"line": line, "dn": np.tile(nn, (len(line), 1)), "pts": pa + ts * (pb - pa),
                 "nrm": np.tile(nn, (E["n"] + 1, 1)), "planes": ids, "lin": True}
            self._kept[("c", e)] = (key, c)
            return c
        pl = self._pl(ids)
        mid = list(rt_on_planes(E["mid"], pl)) if (pl and E["mid"]) else list(E["mid"])
        line = _rt_spline(np.array([pa] + mid + [pb]), per=12 if mid else max(16, 3 * E["n"]))
        # a curve with no middle point stays straight: its points go onto the scan along the ends'
        # normal only (never sideways onto a nearby edge, a fillet or a pocket's rim)
        up = None
        if not mid and not pl:
            up = self.nodes[E["a"]]["n"] + self.nodes[E["b"]]["n"]
            up = _rt_unit(up) if np.linalg.norm(up) > 1e-6 else _rt_unit(self.nodes[E["a"]]["n"])

        def on(L):
            if pl:
                n = _rt_unit(sum(nk if nk @ self.nodes[E["a"]]["n"] >= 0 else -nk for _, nk in pl))
                L = rt_on_planes(L, pl)
                Nn = np.tile(n, (len(L), 1))
            else:
                L0 = np.array(L, float)
                if up is not None:
                    L, Nn = rt_straight_on(surf, L, up)
                else:
                    L, Nn = surf.closest(L)
                    L, Nn = np.array(L, float), np.array(Nn, float)
                M = getattr(surf, "last_mask", None)
                if M is not None and len(M) == len(L) and M.any():
                    # where the scan is masked: as if it were smooth there (the offset to the scan
                    # carried on from the points round it)
                    M = M.copy()
                    M[0] = M[-1] = False
                    L = rt_unmask_line(L0, L, M)
            L[0], L[-1] = pa, pb
            return L, Nn
        line, dn = on(line)
        pts, nrm = on(_rt_resample(line, E["n"]))
        c = {"line": line, "dn": dn, "pts": pts, "nrm": nrm, "planes": ids}
        self._kept[("c", e)] = (key, c)
        return c

    def _fillets(self, surf):
        """Fillet points (a radius): the corner between their two curves is
        rounded (the arc from one curve to the other, the mesh's point on
        it); the handle stays on the corner. The arc is cut in the point's
        segments ("fs"): its points are points of the mesh, each curve
        taking its half (and the rest of its spans after the arc)."""
        self.fillet_dots = {}
        self._uses = None
        fixed = {}  # curve: (fillet point at one end, spans of its arc held there)
        for i, N in self.nodes.items():
            r = float(N.get("r") or 0.0)
            if r <= 0:
                continue
            got = self.fillet_pair(i)
            if got is None:
                continue
            es, inner = got
            runs = []
            for e in es:
                E, c = self.edges[e], self.curves[e]
                L = c["line"] if E["a"] == i else c["line"][::-1]
                runs.append((e, L))
            rr = min([r] + [0.45 * _rt_along(L)[-1] for _, L in runs])
            if rr <= 1e-6:
                continue
            fs = max(2, int(N.get("fs") or RT_FILLET_SEGS))
            half = [fs // 2, fs - fs // 2]
            # each curve keeps one span after its part of the arc at least (and after the
            # arc of a fillet already at its other end)
            held = [fixed.get(e, (None, 0))[1] for e, _ in runs]
            half = [min(h, max(0, self.edges[e]["n"] - 1 - k)) for h, (e, _), k in zip(half, runs, held)]
            fs = half[0] + half[1]
            C = runs[0][1][0]
            T = []
            for _, L in runs:
                sL = _rt_along(L)
                j = min(int(np.searchsorted(sL, rr)), len(L) - 1)
                j = max(j, 1)
                f = (rr - sL[j - 1]) / max(sL[j] - sL[j - 1], 1e-12)
                T.append((L[j - 1] + (L[j] - L[j - 1]) * min(max(f, 0.0), 1.0), j))
            (T1, _), (T2, _) = T
            bez = lambda t: (1 - t) ** 2 * T1 + 2 * t * (1 - t) * C + t ** 2 * T2
            tm = half[0] / float(fs) if fs else 0.5
            dots = []
            for side, ((e, L), (Tk, jk)) in enumerate(zip(runs, T)):
                # from the mesh's point on the arc (tm) to this curve: t down to 0 (the first), up to 1
                end = 0.0 if side == 0 else 1.0
                dense = np.linspace(tm, end, 9)[:, None]
                cut = np.linspace(tm, end, half[side] + 1)[:, None] if half[side] else np.array([[tm]])
                head, arc = bez(dense), bez(cut)
                E, c = self.edges[e], self.curves[e]
                if not c.get("lin") and not c["planes"]:
                    both = np.vstack([head, arc])
                    Q, _ = surf.closest(both)
                    M = getattr(surf, "last_mask", None)
                    Q = np.array(Q, float)
                    if M is not None and len(M) == len(Q) and M.any():
                        Q = np.where(M[:, None], both, Q)
                    head, arc = Q[:len(head)], Q[len(head):]
                elif c["planes"]:
                    head = rt_on_planes(head, self._pl(c["planes"]))
                    arc = rt_on_planes(arc, self._pl(c["planes"]))
                rest = np.vstack([head[-1:], L[jk:]])
                newL = np.vstack([head, L[jk:]])
                n_rest = E["n"] - half[side]
                o, k = fixed.get(e, (None, 0))
                if o is not None and o != i:
                    # a fillet at the other end too: its arc's points kept, the spans between
                    prev = c["pts"] if E["a"] == i else c["pts"][::-1]
                    keep = prev[len(prev) - 1 - k:]
                    To = keep[0]
                    R = L[jk:]
                    m = int(np.argmin(np.linalg.norm(R - To, axis=1))) if len(R) else 0
                    mid = _rt_resample(np.vstack([head[-1:], R[:m], To[None]]), max(1, n_rest - k))
                    pts = np.vstack([arc if half[side] else arc[:1], mid[1:], keep[1:]])
                else:
                    pts = np.vstack([arc, _rt_resample(rest, max(1, n_rest))[1:]]) if half[side] else \
                        np.vstack([arc[:1], _rt_resample(rest, E["n"])[1:]])
                fixed[e] = (i, half[side])
                dots += list(arc) if side == 0 else list(arc[1:])
                if E["a"] != i:
                    newL, pts = newL[::-1], pts[::-1]
                dn = c["dn"]
                pick = np.minimum((np.linspace(0, len(dn) - 1, len(newL))).astype(int), len(dn) - 1)
                nrm = c["nrm"]
                pk = np.minimum((np.linspace(0, len(nrm) - 1, len(pts))).astype(int), len(nrm) - 1)
                self.curves[e] = dict(c, line=newL, dn=dn[pick], pts=pts, nrm=nrm[pk])
            self.fillet_dots[i] = np.array(dots, float).reshape(-1, 3)
            # the curves inside the net that end on the point: their end brought onto the arc
            M = self.curves[es[0]]["pts"][0] if self.edges[es[0]]["a"] == i else self.curves[es[0]]["pts"][-1]
            for e in inner:
                E, c = self.edges[e], self.curves[e]
                L = c["line"] if E["a"] == i else c["line"][::-1]
                sL = _rt_along(L)
                w = np.clip(1.0 - sL / max(3.0 * rr, 1e-9), 0.0, 1.0)
                w = (w * w * (3 - 2 * w))[:, None]
                L2 = L + w * (M - C)
                if c.get("lin"):
                    t = np.linspace(0.0, 1.0, len(L))[:, None]
                    L2 = M + t * (L[-1] - M)
                elif c["planes"]:
                    L2 = rt_on_planes(L2, self._pl(c["planes"]))
                else:
                    Q, _ = surf.closest(L2)
                    Mk = getattr(surf, "last_mask", None)
                    Q = np.array(Q, float)
                    if Mk is not None and len(Mk) == len(Q) and Mk.any():
                        Q = np.where(Mk[:, None], L2, Q)
                    L2 = Q
                L2[0], L2[-1] = M, L[-1]
                pts = _rt_resample(L2, E["n"])
                pts[0], pts[-1] = M, L[-1]
                if E["a"] != i:
                    L2, pts = L2[::-1], pts[::-1]
                self.curves[e] = dict(c, line=L2, pts=pts)

    def _edge_uses(self):
        """How many of the net's loops (inside ones, not the outside) each
        curve bounds: 2 inside the net, 1 on its border."""
        if self._uses is not None:
            return self._uses
        uses = {}
        for face in self._faces():
            key = frozenset(e for e, _ in face)
            nodes = [self.edges[e]["a"] if fwd else self.edges[e]["b"] for e, fwd in face]
            if len(set(nodes)) != len(nodes) or len(key) != len(face):
                continue
            line = self._side(face, "line")
            nrm = self._side(face, "dn").mean(axis=0)
            c = line.mean(axis=0)
            area = 0.5 * np.cross(line[:-1] - c, line[1:] - c).sum(axis=0)
            if area @ nrm <= 0.5 * np.linalg.norm(area):
                continue
            for e in key:
                uses[e] = uses.get(e, 0) + 1
        self._uses = uses
        return uses

    def fillet_pair(self, i):
        """A fillet point's two rounded curves and the others: (two, inner).
        Two curves: both; three or four: the two on the net's border (the
        ones inside end on the arc). None when it cannot be filleted."""
        es = [e for e in self.edges_at(i) if e in self.curves]
        if len(es) != len(self.edges_at(i)) or len(es) < 2 or len(es) > 4:
            return None
        if len(es) == 2:
            return es, []
        b = self.nodes.get(i, {}).get("bv_of")
        if b in es:
            # the end of a bevelled curve: the two curves either side of it are rounded (the others end on the arc)
            two = self._either_side(i, b)
            if two is not None:
                return two, [e for e in es if e not in two]
        uses = self._edge_uses()
        two = [e for e in es if uses.get(e, 0) <= 1]
        if len(two) != 2:
            return None
        return two, [e for e in es if e not in two]

    def _either_side(self, i, e):
        """The two curves next to curve e round point i (by their way out of
        it, flat on the point's normal). None with fewer than three."""
        es = [f for f in self.edges_at(i) if f in self.curves]
        if len(es) < 3 or e not in es:
            return None
        n = _rt_unit(np.asarray(self.nodes[i]["n"], float))
        ang = {}
        for f in es:
            F = self.edges[f]
            L = self.curves[f]["line"] if F["a"] == i else self.curves[f]["line"][::-1]
            d = L[min(len(L) - 1, max(1, (len(L) - 1) // 6))] - L[0]
            d = d - (d @ n) * n
            ang[f] = d
        u = _rt_unit(ang[e])
        v = np.cross(n, u)
        a = {f: math.atan2(float(ang[f] @ v), float(ang[f] @ u)) % (2 * math.pi) for f in es if f != e}
        order = sorted(a, key=lambda f: a[f])
        return [order[0], order[-1]]

    def fillet_spans(self, i):
        """Room on a fillet point's curves for its segments: a curve with too
        few spans for its half of the arc gets more (with its ring). False
        when one cannot."""
        N = self.nodes.get(i)
        got = self.fillet_pair(i) if N is not None else None
        if got is None:
            return False
        es = got[0]
        ok = True
        for e in es:
            E = self.edges.get(e)
            if E is None:
                continue
            o = E["b"] if E["a"] == i else E["a"]
            need = self._fillet_half(i, e) + self._fillet_half(o, e) + 1
            while e in self.edges and self.edges[e]["n"] < need:
                if not self.spans(e, 1):
                    ok = False
                    break
        return ok

    def _fillet_half(self, i, e):
        """The spans of fillet point i's arc on its curve e (0 when i is
        not a fillet point of e)."""
        N = self.nodes.get(i)
        if N is None or not float(N.get("r") or 0.0) > 0:
            return 0
        got = self.fillet_pair(i)
        if got is None or e not in got[0]:
            return 0
        fs = max(2, int(N.get("fs") or RT_FILLET_SEGS))
        return (fs // 2, fs - fs // 2)[got[0].index(e)]

    def fillets_room(self):
        """Every fillet point given the spans its arc needs (fillet_spans):
        True when a curve's count changed."""
        before = {k: E["n"] for k, E in self.edges.items()}
        for i in list(self.nodes):
            if float(self.nodes[i].get("r") or 0.0) > 0:
                self.fillet_spans(i)
        return any(self.edges[k]["n"] != n for k, n in before.items() if k in self.edges)

    # ---- bevel edges (as Maya's): the curve's two ends made fillet points, the curve itself kept in the
    # middle; the mesh links the two arcs' points (rows along the curve), drawn thin and yellow
    def bevel_ends(self, e):
        """The ends of curve e that a bevel rounds: those with three or four
        curves (a T on the border, a point inside the net), the two curves
        either side of e rounded. [] for a curve on the border."""
        E = self.edges.get(e)
        if E is None:
            return []
        if self._edge_uses().get(e, 0) < 2:
            return []
        out = []
        for i in (E["a"], E["b"]):
            if self._either_side(i, e) is not None and len(self.edges_at(i)) <= 4:
                out.append(i)
        return out

    def bevel_default(self, e):
        """A bevel's first radius: half the shorter span of the border
        curves at its ends."""
        sp = []
        for i in self.bevel_ends(e):
            for f in (self._either_side(i, e) or []):
                if f in self.curves:
                    sp.append(_rt_along(self.curves[f]["line"])[-1] / max(self.edges[f]["n"], 1))
        return round(0.5 * min(sp), 3) if sp else 0.3 * self.size

    def set_bevel(self, e, r, fs=None):
        """Curve e bevelled at radius r (0: off): its ends' fillets (same
        radius, same segments, 2 by default), their spans made room for."""
        ends = self.bevel_ends(e)
        if not ends:
            return False
        E = self.edges[e]
        E["bv"] = float(max(r, 0.0))
        for i in ends:
            N = self.nodes[i]
            N["r"] = E["bv"]
            if E["bv"] > 0:
                N["fs"] = int(fs if fs is not None else (N.get("fs") or 2))
                N["bv_of"] = e
            else:
                N.pop("bv_of", None)
        if E["bv"] > 0:
            for i in ends:
                self.fillet_spans(i)
        return True

    def bevel_rows(self):
        """The links between a bevel's two arcs, as the mesh has them (drawn
        thin and yellow): for each bevelled curve and each loop it bounds,
        the grid's rows from it to its arcs' ends."""
        out = []
        for p in self.patches:
            X = p.get("grid")
            if X is None or not p["ok"] or p.get("tri") or p.get("plasma") is not None:
                continue
            for s_, side in enumerate(p["sides"]):
                at = 0
                for e, fwd in side:
                    n = self.edges[e]["n"]
                    E = self.edges[e]
                    if E.get("bv"):
                        fs = max([int(self.nodes[i].get("fs") or RT_FILLET_SEGS) for i in (E["a"], E["b"])
                                  if self.nodes.get(i, {}).get("r")] or [2])
                        idx = np.arange(at, at + n + 1)
                        for h in range(1, max(1, fs // 2) + 1):
                            if s_ == 0 and X.shape[0] > h + 1:
                                out.append(X[h, idx])
                            elif s_ == 2 and X.shape[0] > h + 1:
                                out.append(X[-1 - h, X.shape[1] - 1 - idx])
                            elif s_ == 1 and X.shape[1] > h + 1:
                                out.append(X[idx, -1 - h])
                            elif s_ == 3 and X.shape[1] > h + 1:
                                out.append(X[X.shape[0] - 1 - idx, h])
                    at += n
        return out

    # ---- knife loop: a new ring of curves across the grids
    def _grids(self):
        return [p for p in self.patches if p["ok"] and not p.get("tri") and p.get("grid") is not None
                and p.get("plasma") is None]

    @staticmethod
    def _knife_line(X, mode, c):
        """A grid's line at a fraction c of its columns ("col": from its
        first row to its last) or of its rows ("row")."""
        if mode == "col":
            j = min(int(math.floor(c)), X.shape[1] - 2)
            t = c - j
            return X[:, j] * (1 - t) + X[:, j + 1] * t
        i = min(int(math.floor(c)), X.shape[0] - 2)
        t = c - i
        return X[i] * (1 - t) + X[i + 1] * t

    def knife(self, P, surf, edge=None):
        """A knife loop through P: a new curve across the grid under it, at
        right angles to the grid's line nearest P (or to `edge`, a curve
        under the pointer), on through the grids round it (the ring), each
        side curve cut where it crosses (a T). Its points and curves are
        linear (straight). The curves made, [] when there is no grid there."""
        self.solve(surf)
        got = self.knife_path(P, edge)
        if got is None:
            return []
        seq, closed, cuts = got
        # cut the curves (each in turn, the net solved again after each: a curve cut twice is found again)
        made_nodes = []
        for e, idx, Q in cuts:
            if e not in self.edges:
                cand = [f for f in self.edges if f in self.curves]
                e = min(cand, key=lambda f: float(np.min(np.linalg.norm(self.curves[f]["line"] - Q, axis=1))))
            n = self.edges[e]["n"]
            split = None
            if abs(idx - round(idx)) > 1e-3 and n >= 1:
                split = (max(1, int(math.ceil(idx))), max(1, n - int(math.floor(idx))))
            i = self.split_edge(e, Q, n1=split)
            self.nodes[i]["lin"] = True                 # (the knife's points: linear, its curves straight)
            made_nodes.append(i)
            self.solve(surf)
        if closed:
            made_nodes.append(made_nodes[0])
        made = []
        for k_, (q, line, _, _) in enumerate(seq):
            if k_ + 1 >= len(made_nodes):
                break
            f = self.add_edge(made_nodes[k_], made_nodes[k_ + 1], spans=len(line) - 1)
            if f is not None:
                made.append(f)
        return made

    def knife_preview(self, P, edge=None):
        """The knife loop a click at P would cut: its straight lines (drawn
        while Ctrl + Shift is held). [] when there is no grid there."""
        got = self.knife_path(P, edge)
        if got is None:
            return []
        return [np.array([line[0], line[-1]]) for _, line, _, _ in got[0]]

    def knife_path(self, P, edge=None):
        """The knife loop through P, on the net as solved: (its lines across
        each grid in turn, closed, the cuts (curve, its spans before the
        cut, point)); None when there is no grid there."""
        if not self.patches:
            return None
        grids = self._grids()
        P = np.asarray(P, float)
        best = None
        for p in grids:
            if edge is not None and edge not in p["key"]:
                continue
            X = p["grid"]
            R, C = X.shape[0], X.shape[1]
            for mode in ("col", "row"):
                # "col": segments along a row (G[i, j] -> G[i, j + 1]); the knife across them, a column
                A = X[:, :-1] if mode == "col" else X[:-1, :]
                B = X[:, 1:] if mode == "col" else X[1:, :]
                D = B - A
                t = np.clip(((P - A) * D).sum(-1) / np.maximum((D * D).sum(-1), 1e-12), 0.0, 1.0)
                d = np.linalg.norm(A + t[..., None] * D - P, axis=-1)
                if edge is not None:
                    m = np.zeros_like(d, bool)
                    if mode == "col":
                        m[0, :], m[-1, :] = True, True
                    else:
                        m[:, 0], m[:, -1] = True, True
                    d = np.where(m, d, np.inf)
                k = np.unravel_index(int(np.argmin(d)), d.shape)
                if best is None or d[k] < best[0]:
                    c = (k[1] if mode == "col" else k[0]) + float(t[k])
                    best = (float(d[k]), p, mode, c)
        if best is None or not np.isfinite(best[0]):
            return None
        _, p0, mode0, c0 = best
        X0 = p0["grid"]
        hi = (X0.shape[1] if mode0 == "col" else X0.shape[0]) - 1
        c0 = min(max(c0, 0.15), hi - 0.15)

        def ends(p, mode):
            # the sides a line in this mode starts and ends on: "col" from side 0 to side 2, "row" from 3 to 1
            return (0, 2) if mode == "col" else (3, 1)

        def on_side(p, s_, Q):
            """Where Q is along side s_ of p: (curve, fraction in the side's columns or rows)."""
            X = p["grid"]
            S = {0: X[0], 2: X[-1], 3: X[:, 0], 1: X[:, -1]}[s_]
            A, D = S[:-1], np.diff(S, axis=0)
            t = np.clip(((Q - A) * D).sum(-1) / np.maximum((D * D).sum(-1), 1e-12), 0.0, 1.0)
            d = np.linalg.norm(A + t[:, None] * D - Q, axis=1)
            k = int(np.argmin(d))
            return k + float(t[k])

        def curve_at(p, s_, c):
            """The curve of side s_ of p at a fraction c of the grid's columns or rows (in grid order)."""
            side = p["sides"][s_]
            tot = sum(self.edges[e]["n"] for e, _ in side)
            pos = c if s_ in (0, 1) else tot - c           # (sides 2 and 3 run the grid's way backwards)
            at = 0
            for e, fwd in side:
                n = self.edges[e]["n"]
                if pos <= at + n + 1e-9 or e == side[-1][0]:
                    loc = pos - at                       # (from the curve's start, the side's way)
                    return e, (loc if fwd else n - loc)
                at += n
            return None, 0.0

        def walk(p, mode, c, s_from):
            """From side s_from of p across it: the line's points and the far side's (curve, idx)."""
            X = p["grid"]
            line = self._knife_line(X, mode, c)
            a, b = ends(p, mode)
            if s_from == b:
                line = line[::-1]
                a, b = b, a
            return line, a, b

        chain = []           # [(curve, idx from its a, point)] and the lines between
        lines = []
        # from the start grid both ways
        Lr, a0, b0 = walk(p0, mode0, c0, ends(p0, mode0)[0])
        seq = [(p0, Lr, a0, b0)]
        closed = False
        for direction in (1, -1):
            p, line, a, b = p0, Lr, a0, b0
            if direction == -1:
                line, a, b = line[::-1], b, a
            out = []
            seen = {id(p0)}
            for _ in range(64):
                Q = line[-1]
                e, idx = curve_at(p, b, on_side(p, b, Q))
                nxt = [q for q in grids if q is not p and e in q["key"]]
                if not nxt:
                    break
                q = nxt[0]
                if id(q) in seen:
                    closed = q is p0
                    break
                seen.add(id(q))
                sq = [k_ for k_, sd in enumerate(q["sides"]) if any(x == e for x, _ in sd)]
                if not sq:
                    break
                sq = sq[0]
                cq = on_side(q, sq, Q)
                mq = "col" if sq in (0, 2) else "row"
                line, a, b = walk(q, mq, cq, sq)
                line = line.copy()
                line[0] = Q
                out.append((q, line, a, b))
                p = q
            if direction == 1:
                seq = seq + out
                if closed:
                    break
            else:
                seq = [(q, l[::-1], b_, a_) for q, l, a_, b_ in out[::-1]] + seq
        # the cuts: the start of the first line, then each line's end
        pts = [seq[0][1][0]] + [l[-1] for _, l, _, _ in seq]
        sides = [(seq[0][0], seq[0][2])] + [(q, b) for q, _, _, b in seq]
        cuts = []
        for k_, (Q, (q, s_)) in enumerate(zip(pts, sides)):
            if closed and k_ == len(pts) - 1:
                break
            e, idx = curve_at(q, s_, on_side(q, s_, Q))
            cuts.append((e, idx, Q))
        return seq, closed, cuts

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

    def solve(self, surf, plasma=False):
        """Reads the net: where its points are, its curves on the scan (or on
        their planes), its loops, and the grid of every loop with four
        corners whose facing sides have as many spans."""
        self.pos = {i: self.where(i) for i in self.nodes}
        self.curves = {e: self._curve(e, surf) for e in self.edges}
        self._fillets(surf)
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
            if k < 3:
                self.loops.append((key, line, "%d sides" % k, face))
                continue
            turn = []
            for j in range(k):
                A = self._side([face[j - 1]], "line")
                B = self._side([face[j]], "line")
                # (the way in and out over a sixth of each curve, flat on the loop: a curve's very last step
                # can be a kink on the scan)
                un = _rt_unit(nrm)
                d0, d1 = A[-1] - A[-1 - max(1, (len(A) - 1) // 6)], B[max(1, (len(B) - 1) // 6)] - B[0]
                if self.nodes.get(nodes[j], {}).get("r") and nodes[j] in self.fillet_dots:
                    # a fillet point: its curves end on its arc (they turn there little by little); the turn is
                    # its corner's, from the curves' far ends to the point itself
                    c_ = np.asarray(self.pos.get(nodes[j], self.where(nodes[j])), float)
                    d0, d1 = c_ - A[0], B[-1] - c_
                d0, d1 = _rt_unit(d0 - (d0 @ un) * un), _rt_unit(d1 - (d1 @ un) * un)
                a_ = math.degrees(math.acos(max(-1.0, min(1.0, float(d0 @ d1)))))
                turn.append(a_ if float(np.cross(d0, d1) @ nrm) >= 0 else -a_)    # (< 0: a corner going in)
            # three sides, or three sharp corners and the others nearly flat: a triangle (three grids round
            # a middle point)
            tri = None
            if k == 3:
                tri = [0, 1, 2]
            else:
                by = sorted(range(k), key=lambda j: -turn[j])
                if turn[by[2]] >= RT_TRI_TURN and turn[by[3]] < RT_TRI_FLAT:
                    tri = sorted(by[:3])
            if tri is not None:
                tp = self._tri_patch(face, tri, key, line, surf)
                # (four sides or more with a flat corner: a triangle only when it fills as it is, else the
                # four-corner grid as before)
                if tp["ok"] or tp.get("odd"):
                    self.patches.append(tp)
                    continue
                if k == 3:
                    # one side as long as the two others: a point on it (as before), four corners
                    self.loops.append((key, line, "3 sides", face))
                    continue
            if k == 4:
                corners = [0, 1, 2, 3]
            else:
                # the four corners that turn most outwards; the others (a step, a notch, a corner going
                # in) are kept along the sides
                # (fewer than four turn that much: the four that turn most all the same, so that a closed
                # loop always fills)
                # a corner between two short curves (a little step) counts less than one between long ones
                ln = [_rt_along(self.curves[e]["line"])[-1] for e, _ in face]
                half = 0.125 * max(sum(ln), 1e-9)
                score = [turn[j] * min(1.0, max(ln[j - 1], ln[j]) / half) if turn[j] > 0 else turn[j]
                         for j in range(k)]
                order = sorted(range(k), key=lambda j: -score[j])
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
            p["plasma"] = p["plasma_why"] = None
            if plasma and self.fill == "plasma" and not p["hole"]:
                try:
                    p["plasma"], p["plasma_why"] = self._plasma(face, surf)
                except Exception as exc:
                    p["plasma_why"] = "PLASMA Fill failed: %s" % exc
            self.patches.append(p)
        for k in [k for k in self._kept if k[0] in ("g", "t", "G") and k[1] not in seen]:
            del self._kept[k]
        self._guide(surf)
        return self

    def _guide(self, surf):
        """Each guide drawn into the filled loop it lies in: the row of quads
        that runs along it bent onto it (by its influence), the loop's other
        rows following; the points stay on the scan (or the loop's planes),
        the border does not move."""
        self.guide_rows = {}
        if not self.guides:
            return
        for p in self.patches:
            if p["hole"]:
                continue
            if p.get("plasma") is not None:
                vkeys, X, Q = p["plasma"]
                X, fixed, Q = np.asarray(X, float), np.array([k is not None for k in vkeys]), [list(f) for f in Q]
            elif p.get("grid") is not None and not p.get("tri"):
                G = p["grid"]
                rows, cols = G.shape[0], G.shape[1]
                if rows < 3 or cols < 3:
                    continue
                X = G.reshape(-1, 3)
                fixed = np.ones((rows, cols), bool)
                fixed[1:-1, 1:-1] = False
                fixed = fixed.ravel()
                Q = [[j * cols + i, j * cols + i + 1, (j + 1) * cols + i + 1, (j + 1) * cols + i]
                     for j in range(rows - 1) for i in range(cols - 1)]
            else:
                continue
            # the guides inside this loop, each its longest run inside: its points nearer the loop's
            # inner points than its border (a loop on a curved scan can fold over its mean plane)
            In, Bd = X[~fixed], X[fixed]
            if not len(In):
                continue
            runs = []
            for g in sorted(self.guides):
                Gd = self.guides[g]
                P = np.asarray(Gd["pts"], float)
                if Gd["w"] <= 0.0 or len(P) < 2:
                    continue
                di = np.min(np.linalg.norm(P[:, None] - In[None], axis=2), axis=1)
                db = np.min(np.linalg.norm(P[:, None] - Bd[None], axis=2), axis=1)
                inside = (di < 1.5 * self.size) & (di < db + 0.5 * self.size)
                best, k = None, 0
                while k < len(P):
                    if inside[k]:
                        j = k
                        while j + 1 < len(P) and inside[j + 1]:
                            j += 1
                        if best is None or j - k > best[1] - best[0]:
                            best = (k, j)
                        k = j + 1
                    else:
                        k += 1
                if best is not None and best[1] > best[0]:
                    runs.append((g, P[best[0]:best[1] + 1], Gd["w"]))
            if not runs:
                continue
            key = (X.tobytes(), tuple((g, R.tobytes(), w) for g, R, w in runs), tuple(p["planes"]),
                   getattr(surf, "mask_version", 0))
            got = self._kept.get(("G", p["key"]))
            if got is not None and got[0] == key:
                Y, made = got[1], got[2]
            else:
                Y, made, held = X.copy(), {}, fixed.copy()
                for g, R, w in runs:
                    Z, row = rt_guide_pull(Y, Q, held, R, w, self.size)
                    if Z is None:
                        continue
                    Y = Z
                    held = held.copy()
                    held[row] = True                     # (a second guide does not move the first's row)
                    made[g] = list(row)
                moved = ~fixed & np.any(np.abs(Y - X) > 1e-9, axis=1)
                flat = not self.follow and all(self.is_lin(e) for e in p["key"])
                if moved.any() and not flat:
                    if p["planes"]:
                        Y[moved] = rt_on_planes(Y[moved], self._pl(p["planes"]))
                    else:
                        got3 = np.array(surf.closest(Y[moved])[0], float)
                        M = getattr(surf, "last_mask", None)
                        if M is not None and len(M) == len(got3) and np.any(M):
                            got3[np.asarray(M, bool)] = Y[moved][np.asarray(M, bool)]   # (masked: as moved)
                        Y[moved] = got3
                self._kept[("G", p["key"])] = (key, Y, made)
            for g, row in made.items():
                self.guide_rows.setdefault(g, []).append(Y[row])
            if p.get("plasma") is not None:
                p["plasma"] = (p["plasma"][0], Y, p["plasma"][2])
            else:
                p["grid"] = Y.reshape(p["grid"].shape)

    def _grid(self, p, surf):
        """A patch's points, rows from its first side to the one facing it:
        its sides blended (a Coons patch), then put on the scan, or on the
        plane all its curves are on."""
        B, R = self._side(p["sides"][0]), self._side(p["sides"][1])
        T, L = self._side(p["sides"][2])[::-1], self._side(p["sides"][3])[::-1]
        # every curve linear and Follow Scan Tension off: the grid stays stretched between them (not on the scan)
        flat = not self.follow and all(self.is_lin(e) for e in p["key"])
        key = (B.tobytes(), R.tobytes(), T.tobytes(), L.tobytes(), tuple(p["planes"]), flat,
               getattr(surf, "mask_version", 0))
        got = self._kept.get(("g", p["key"]))
        if got is not None and got[0] == key:
            return got[1]
        par = lambda X: _rt_along(X) / max(_rt_along(X)[-1], 1e-12)
        u = (0.5 * (par(B) + par(T)))[None, :, None]
        v = (0.5 * (par(L) + par(R)))[:, None, None]
        X = ((1 - v) * B[None] + v * T[None] + (1 - u) * L[:, None] + u * R[:, None]
             - ((1 - u) * (1 - v) * B[0] + u * (1 - v) * B[-1] + (1 - u) * v * T[0] + u * v * T[-1]))
        X[0], X[-1], X[:, 0], X[:, -1] = B, T, L, R
        if not any(self.edges[e].get("bv") for e in p["key"] if e in self.edges):
            X = rt_grid_better(X)                    # (not along a bevel: its links stay as the arcs give them)
        if X.shape[0] > 2 and X.shape[1] > 2 and not flat:
            inner = X[1:-1, 1:-1].reshape(-1, 3)
            if p["planes"]:
                inner = rt_on_planes(inner, self._pl(p["planes"]))
                X[1:-1, 1:-1] = inner.reshape(X.shape[0] - 2, X.shape[1] - 2, 3)
            else:
                got3 = np.array(surf.closest(inner)[0], float)
                M = getattr(surf, "last_mask", None)
                X0 = X.copy()
                X[1:-1, 1:-1] = got3.reshape(X.shape[0] - 2, X.shape[1] - 2, 3)
                if M is not None and len(M) == len(inner) and np.any(M):
                    # masked faces: the grid there as if the scan were smooth (its offset to the
                    # scan carried on from the grid round it)
                    rows, cols = X.shape[0], X.shape[1]
                    Mf = np.zeros((rows, cols), bool)
                    Mf[1:-1, 1:-1] = np.asarray(M, bool).reshape(rows - 2, cols - 2)
                    idx = np.arange(rows * cols).reshape(rows, cols)
                    pairs = np.vstack([np.stack([idx[:, :-1].ravel(), idx[:, 1:].ravel()], 1),
                                       np.stack([idx[:-1].ravel(), idx[1:].ravel()], 1)])
                    X = rt_unmask_points(X0.reshape(-1, 3), X.reshape(-1, 3), Mf.ravel(),
                                         pairs).reshape(rows, cols, 3)
        X[0], X[-1], X[:, 0], X[:, -1] = B, T, L, R
        self._kept[("g", p["key"])] = (key, X)
        return X

    def _tri_sides(self, p):
        """A triangle's three sides: their curves."""
        face, n = p["sides"][0], p["spans"]
        out, k_, acc = [[], [], []], 0, 0
        for e, _ in face:
            out[k_].append(e)
            acc += self.edges[e]["n"]
            if k_ < 2 and acc >= sum(n[:k_ + 1]):
                k_ += 1
        return out

    def _tri_patch(self, face, corners, key, line, surf):
        """A loop with three corners: a point in its middle, a curve from it
        to a point of each side, three grids (each side's spans n0, n1, n2:
        the middle curves have S - n spans, S half of them all: an even
        count, each side shorter than the two others)."""
        face = face[corners[0]:] + face[:corners[0]]
        cut = [c_ - corners[0] for c_ in corners] + [len(face)]
        sides = [face[cut[s_]:cut[s_ + 1]] for s_ in range(3)]
        n = [sum(self.edges[e]["n"] for e, _ in sd) for sd in sides]
        N = sum(n)
        p = {"key": key, "sides": [face], "spans": n, "line": line, "hole": key in self.holes, "tri": True,
             "ok": False, "grid": None, "plasma": None, "plasma_why": None, "planes": [], "why": None}
        if N % 2:
            p["why"] = "triangle: %d spans round it (odd): wheel over a curve" % N
            p["odd"] = True
            return p
        S = N // 2
        sp = [S - nk for nk in n]               # the middle curve to side k
        if min(sp) < 1:
            p["why"] = "triangle: a side has as many spans as the two others: wheel over a curve"
            return p
        p["ok"] = True
        if p["hole"]:
            return p
        keys, B = self._border(face)
        flat = not self.follow and all(self.is_lin(e) for e, _ in face)
        ck = (B.tobytes(), tuple(keys), flat, getattr(surf, "mask_version", 0))
        got = self._kept.get(("t", key))
        if got is not None and got[0] == ck:
            p["plasma"] = got[1]
            return p
        c0 = [0, n[0], n[0] + n[1]]              # the corners along the border
        a = [sp[(k_ - 1) % 3] for k_ in range(3)]  # side k: a_k spans from its corner to its middle point
        m = [(c0[k_] + a[k_]) % N for k_ in range(3)]
        mids = [B[j] for j in m]
        ctr = (mids[0] + mids[1] + mids[2]) / 3.0
        cnt = B.mean(axis=0)
        ctr = 0.5 * (ctr + cnt)
        X = [q for q in B]
        vkeys = list(keys)
        spoke = []                               # spoke k: point indices from m_k to the middle
        centre = len(X)
        X.append(ctr)
        vkeys.append(None)
        for k_ in range(3):
            run = [m[k_]]
            for t in range(1, sp[k_]):
                X.append(B[m[k_]] + (ctr - B[m[k_]]) * (t / float(sp[k_])))
                vkeys.append(None)
                run.append(len(X) - 1)
            run.append(centre)
            spoke.append(run)
        quads = []
        inner = []
        for k_ in range(3):
            # the grid at corner k: bottom = the side from the corner to m_k, right = spoke k, top = spoke
            # k-1 (m_(k-1) to the middle), left = the border back from the corner to m_(k-1)
            bot = [(c0[k_] + j) % N for j in range(a[k_] + 1)]
            right = spoke[k_]
            top = spoke[(k_ - 1) % 3]
            left = [(c0[k_] - j) % N for j in range(sp[k_] + 1)]
            rows, cols = len(left), len(bot)
            P = lambda ids: np.array([X[i] for i in ids])
            Bp, Rp, Tp, Lp = P(bot), P(right), P(top), P(left)
            par = lambda Z: _rt_along(Z) / max(_rt_along(Z)[-1], 1e-12)
            u = (0.5 * (par(Bp) + par(Tp)))[None, :, None]
            v = (0.5 * (par(Lp) + par(Rp)))[:, None, None]
            G = ((1 - v) * Bp[None] + v * Tp[None] + (1 - u) * Lp[:, None] + u * Rp[:, None]
                 - ((1 - u) * (1 - v) * Bp[0] + u * (1 - v) * Bp[-1] + (1 - u) * v * Tp[0] + u * v * Tp[-1]))
            I = np.full((rows, cols), -1, int)
            I[0], I[-1], I[:, 0], I[:, -1] = bot, top, left, right
            for j in range(1, rows - 1):
                for i in range(1, cols - 1):
                    I[j, i] = len(X)
                    X.append(G[j, i])
                    vkeys.append(None)
                    inner.append(I[j, i])
            for j in range(rows - 1):
                for i in range(cols - 1):
                    quads.append([int(I[j, i]), int(I[j, i + 1]), int(I[j + 1, i + 1]), int(I[j + 1, i])])
        X = np.array(X, float)
        free = [i for i in range(len(X)) if vkeys[i] is None]
        if free and not flat:
            X0 = X.copy()
            Q, _ = surf.closest(X[free])
            M = getattr(surf, "last_mask", None)
            X[free] = np.array(Q, float)
            if M is not None and len(M) == len(free) and np.any(M):
                Mf = np.zeros(len(X), bool)
                Mf[free] = M
                pairs = [(f[k2], f[(k2 + 1) % 4]) for f in quads for k2 in range(4)]
                X = rt_unmask_points(X0, X, Mf, pairs)
        nrm = self._side(face, "dn").mean(axis=0)
        f0 = quads[0]
        if np.cross(X[f0[1]] - X[f0[0]], X[f0[2]] - X[f0[1]]) @ nrm < 0:
            quads = [f[::-1] for f in quads]     # (facing out of the scan)
        out = (vkeys, X, quads)
        self._kept[("t", key)] = (ck, out)
        p["plasma"] = out
        return p

    def _border(self, face):
        """A loop's border as the mesh has it: the keys its points are
        shared by (curve ends, curve spans) and their places (mm)."""
        keys, pts = [], []
        for e, fwd in face:
            E, P = self.edges[e], self.curves[e]["pts"]
            for q in range(E["n"]):
                k = q if fwd else E["n"] - q
                keys.append(("n", E["a"]) if k == 0 else ("n", E["b"]) if k == E["n"] else ("e", e, k))
                pts.append(P[k])
        return keys, np.array(pts, float)

    def _plasma(self, face, surf):
        """A loop filled by PLASMA's Fill (any shape, its border points kept):
        the border laid flat on the loop's mean plane, filled in 2D, its
        inner points put back on the scan. ((keys, points, quads), None), or
        (None, why)."""
        A = rt_plasma()
        if A is None:
            return None, "PLASMA Fill not found (plasma_dessin in Maya's scripts)"
        keys, B = self._border(face)
        if len(B) % 2:
            return None, "PLASMA Fill: %d border points (odd): wheel over a curve" % len(B)
        flat = not self.follow and all(self.is_lin(e) for e, _ in face)
        key = (B.tobytes(), tuple(keys), flat, getattr(surf, "mask_version", 0))
        got = self._kept.get(("p", frozenset(e for e, _ in face)))
        if got is not None and got[0] == key:
            return got[1], got[2]
        c = B.mean(axis=0)
        n = 0.5 * np.cross(B - c, np.roll(B, -1, axis=0) - c).sum(axis=0)
        n = _rt_unit(n)
        dn = self._side(face, "dn").mean(axis=0)
        if n @ dn < 0:
            n = -n
        e1 = B[0] - c
        e1 = _rt_unit(e1 - (e1 @ n) * n)
        e2 = np.cross(n, e1)
        P2 = [((q - c) @ e1, (q - c) @ e2) for q in B]
        comp = {"id": "rt", "type": "curve", "closed": True, "points": [tuple(map(float, q)) for q in P2], "data": {}}
        res = A.fill_regions([comp], respect_segments=True, lines=True, shared=False)
        V2 = np.array(res.vertices, float).reshape(-1, 2)
        if not len(res.faces):
            out = (None, "PLASMA Fill gave no quad")
            self._kept[("p", frozenset(e for e, _ in face))] = (key, out[0], out[1])
            return out
        # its border vertices are ours (same places): each found again, the others are new points
        span = max(float(np.ptp(np.array(P2), axis=0).max()), 1e-9)
        which = {}
        for i, q in enumerate(P2):
            d = np.linalg.norm(V2 - np.array(q), axis=1)
            j = int(np.argmin(d))
            if d[j] > 1e-6 * span:
                out = (None, "PLASMA Fill moved the border (point %d): grid kept" % i)
                self._kept[("p", frozenset(e for e, _ in face))] = (key, out[0], out[1])
                return out
            which[j] = i
        inner = [j for j in range(len(V2)) if j not in which]
        X = c + V2[:, :1] * e1 + V2[:, 1:2] * e2
        if inner and flat:
            # every curve linear: no scan, but not the mean plane either (a border that turns round the
            # scan would be left far from it): a membrane stretched on the border
            fixed = np.ones(len(X), bool)
            fixed[inner] = False
            pairs = [(f[k2], f[(k2 + 1) % len(f)]) for f in res.faces for k2 in range(len(f))]
            X = rt_harmonic(X, fixed, pairs, iters=600, start=False)
        if inner and not flat:
            Q = X[inner]
            got3 = None
            if hasattr(surf, "along"):
                reach = max(1.0, 0.3 * float(np.linalg.norm(B.max(axis=0) - B.min(axis=0))))
                got3 = surf.along(Q, n, reach)
            Ma = getattr(surf, "last_mask", None) if got3 is not None else None
            near = np.array(surf.closest(Q)[0], float)
            Mc = getattr(surf, "last_mask", None)
            if got3 is not None:
                ok = np.isfinite(got3[0]).all(axis=1)
                Q = np.where(ok[:, None], got3[0], near)
                M = np.where(ok, Ma, Mc) if (Ma is not None and Mc is not None) else None
            else:
                Q, M = near, Mc
            X0 = X.copy()
            X[inner] = Q
            if M is not None and len(M) == len(inner) and np.any(M):
                Mf = np.zeros(len(X), bool)
                Mf[inner] = M
                pairs = [(f[k], f[(k + 1) % len(f)]) for f in res.faces for k in range(len(f))]
                X = rt_unmask_points(X0, X, Mf, pairs)
        quads = [list(f) for f in res.faces]
        a, b, d_ = X[quads[0][0]], X[quads[0][1]], X[quads[0][2]]
        if np.cross(b - a, d_ - b) @ n < 0:
            quads = [f[::-1] for f in quads]       # (facing out of the scan)
        vkeys = [keys[which[j]] if j in which else None for j in range(len(V2))]
        out = ((vkeys, X, quads), None)
        self._kept[("p", frozenset(e for e, _ in face))] = (key, out[0], out[1])
        return out

    def _four_sides(self):
        """A closed loop of fewer than four curves gets a point: on its
        longest curve, where it turns most (a corner drawn round), else at
        its middle. True when a point was added (the net is read again)."""
        for item in self.loops:
            face = item[3]
            e = max((x for x, _ in face), key=lambda x: _rt_along(self.curves[x]["line"])[-1])
            L = self.curves[e]["line"]
            if _rt_along(L)[-1] < 1e-6:
                continue
            got = rt_stroke_corners(L, False, turn=RT_CORNER)
            if got:
                q = L[got[int(np.argmin([abs(i - 0.5 * (len(L) - 1)) for i in got]))]]
            else:
                q = _rt_resample(L, 2)[1]
            self.split_edge(e, q)
            return True
        return False

    def problems(self):
        """What keeps closed loops from filling, said simply: [(line, why)]."""
        out = []
        for item in self.loops:
            out.append((item[1], "%s: add a point on a curve to fill it" % item[2]))
        for p in self.patches:
            if self.fill == "plasma" and not p["hole"]:
                if p["plasma"] is None and p["grid"] is None:
                    out.append((p["line"], p["plasma_why"] or "PLASMA Fill failed"))
                continue
            if p.get("tri"):
                if not p["ok"] and not p["hole"]:
                    out.append((p["line"], p["why"] or "triangle not filled"))
                continue
            if not p["ok"] and not p["hole"]:
                sp = p["spans"]
                a, b = (sp[0], sp[2]) if sp[0] != sp[2] else (sp[1], sp[3])
                out.append((p["line"], "facing sides %d / %d spans: wheel over a curve to match" % (a, b)))
        return out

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
        grids = [p for p in self.patches if p["ok"] and not p.get("tri")]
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

    def settle(self, surf, prefer=(), split=True):
        """solve(), then the loops whose facing sides do not have as many
        spans are made grids when they can be: the curves just drawn
        (`prefer`) follow the ones that were there."""
        prefer = set(prefer)
        roomed = False
        for _ in range(40):
            self.solve(surf)
            if not roomed:
                # the fillets' arcs get the spans they need (a curve rounded at both ends: both)
                roomed = True
                if self.fillets_room():
                    continue
            if split and self._four_sides():
                continue
            moved = False
            for p in self.patches:
                if p.get("tri") and not p["ok"] and not p["hole"]:
                    # a triangle: an even count of spans round it, no side as long as the two others
                    n = p["spans"]
                    big = int(np.argmax(n))
                    want = [] if sum(n) % 2 == 0 and max(n) < sum(n) - max(n) else None
                    es = [x for x, _ in p["sides"][0]]
                    if want is None:
                        per = lambda x: _rt_along(self.curves[x]["line"])[-1] / max(self.edges[x]["n"], 1)
                        bounds = self._tri_sides(p)
                        cand = [x for k_, sd in enumerate(bounds) if k_ != big or sum(n) % 2 for x in sd]
                        if max(n) >= sum(n) - max(n):
                            cand = [x for k_, sd in enumerate(bounds) if k_ != big for x in sd]
                        cand.sort(key=lambda x: -per(x))
                        if any(self.spans(x, 1) for x in cand):
                            moved = True
                            break
                    continue
                if p["ok"] or p["hole"]:
                    continue
                for ax in (0, 1):
                    sa, sb = p["spans"][ax], p["spans"][ax + 2]
                    if sa == sb:
                        continue
                    tries = [(p["sides"][ax], sb - sa), (p["sides"][ax + 2], sa - sb)]
                    tries.sort(key=lambda t: (not any(x in prefer for x, _ in t[0]), -t[1]))
                    for side, d in tries:
                        # (the span goes to the curve with the longest spans, or comes off the shortest: a step's
                        # short curves keep one)
                        per = lambda x: _rt_along(self.curves[x]["line"])[-1] / max(self.edges[x]["n"], 1)
                        es = sorted((x for x, _ in side), key=lambda x: (x not in prefer, -per(x) if d > 0 else per(x)))
                        if any(self.spans(x, d) for x in es):
                            moved = True
                            break
                    if moved:
                        break
                if moved:
                    break
            if not moved:
                break
        else:
            self.solve(surf)                      # (read again after the last change)
        if self.fill == "plasma":
            self.solve(surf, plasma=True)         # (PLASMA's Fill once the spans are settled: not at each step)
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
            if p.get("plasma") is not None:
                vkeys, X, fq = p["plasma"]
                vi = [vid(k, X[j]) if k is not None else None for j, k in enumerate(vkeys)]
                for j in range(len(vi)):
                    if vi[j] is None:
                        vi[j] = len(V)
                        V.append(X[j])
                quads += [[int(vi[i]) for i in f] for f in fq]
                continue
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
RT_SNAP_PX = 16.0            # a point or a curve this near the pointer (pixels) catches it
RT_FILL_VAR = "formePlaceRtFill"   # optionVar: the fill chosen (grid / plasma)
RT_FOLLOW_VAR = "formePlaceRtFollow"  # optionVar: Follow Scan Tension (1 / 0)
RT_TRI_TURN = 35.0                 # a loop with three corners turning this much (or more) ...
RT_TRI_FLAT = 22.0                 # ... and the others less than this: a triangle
RT_RELAX_GAIN = 2.0                # a grid smoothed only when its worst corner gains this (degrees)
RT_FILLET_SEGS = 4                 # a fillet point's arc: its segments at first
RT_GUIDE_ANGLE = 12.0              # a guide is drawn less far when it would close a quad's corner below this
RT_MASK_SG = "Forme_Mask_SG"       # the scan's faces painted black (masked): ignored by the net
RT_MASK_MAT = "Forme_Mask_Mat"
RT_CLOSE_PX = 26.0           # the first point of the line being drawn catches from this far (closing it)
RT_STILL = 0.15              # s: the camera still this long, the net is drawn whole again


class RtSurface(object):
    """The meshes the net lies on, for the net's reading: the closest point
    and its normal, in mm (world)."""

    def __init__(self, meshes):
        self.items = []
        self.masks = []           # per mesh: its masked faces (a bool per face), or None
        self.mask_version = 0     # changes with the mask (the curves and grids are read again)
        self.last_mask = None     # after closest() / along(): which points landed on masked faces
        for _path, fn in meshes:
            self.masks.append(None)
            mi = m = None
            try:
                dag = fn.getPath()
                m = dag.inclusiveMatrix()
                mi = om.MMeshIntersector()
                mi.create(dag.node(), m)
            except Exception:
                mi = None
            self.items.append([mi, m, fn])

    def set_masks(self, masks):
        self.masks = list(masks) + [None] * max(0, len(self.items) - len(masks))
        self.mask_version += 1

    def any_mask(self):
        return any(m is not None and m.any() for m in self.masks)

    def _masked(self, k, face):
        m = self.masks[k] if k < len(self.masks) else None
        return m is not None and 0 <= face < len(m) and bool(m[face])

    def _one(self, item, mp):
        mi, m, fn = item
        if mi is not None:
            try:
                r = mi.getClosestPoint(mp)
                try:
                    face = int(r.face)
                except Exception:
                    face = -1
                return om.MPoint(r.point) * m, om.MVector(r.normal).transformAsNormal(m), face
            except Exception:
                item[0] = None                   # (this Maya's intersector differs: the mesh itself answers)
        q, n, face = fn.getClosestPointAndNormal(mp, om.MSpace.kWorld)
        return om.MPoint(q), om.MVector(n), int(face)

    def closest(self, P):
        Q = np.array(P, dtype=float).reshape(-1, 3)
        N = np.zeros_like(Q)
        N[:, 1] = 1.0
        M = np.zeros(len(Q), bool)
        for k in range(len(Q)):
            mp = om.MPoint(Q[k, 0] / MM, Q[k, 1] / MM, Q[k, 2] / MM)
            best = None
            for t, item in enumerate(self.items):
                try:
                    q, n, face = self._one(item, mp)
                except Exception:
                    continue
                d = q.distanceTo(mp)
                if best is None or d < best[0]:
                    best = (d, q, n, t, face)
            if best is not None:
                Q[k] = (best[1].x * MM, best[1].y * MM, best[1].z * MM)
                N[k] = _rt_unit(np.array([best[2].x, best[2].y, best[2].z]))
                M[k] = self._masked(best[3], best[4])
        self.last_mask = M
        return Q, N

    def along(self, P, d, reach):
        """Where the lines through the points P (mm) along d meet the meshes,
        the meeting nearest each point within `reach` (mm), and its normal:
        NaN where there is none."""
        P = np.array(P, dtype=float).reshape(-1, 3)
        Q = np.full_like(P, np.nan)
        N = np.zeros_like(P)
        N[:, 1] = 1.0
        vec = om.MFloatVector(float(d[0]), float(d[1]), float(d[2]))
        M = np.zeros(len(P), bool)
        self.last_mask = M
        for k in range(len(P)):
            src = om.MFloatPoint(P[k, 0] / MM, P[k, 1] / MM, P[k, 2] / MM)
            best = None
            for t, item in enumerate(self.items):
                fn = item[2]
                try:
                    try:
                        r = fn.closestIntersection(src, vec, om.MSpace.kWorld, reach / MM, True,
                                                   accelParams=fn.autoUniformGridParams())
                    except TypeError:
                        r = fn.closestIntersection(src, vec, om.MSpace.kWorld, reach / MM, True)
                except Exception:
                    continue
                if r and r[2] >= 0 and abs(r[1]) <= reach / MM and (best is None or abs(r[1]) < best[0]):
                    best = (abs(r[1]), r[0], fn, r[2], t)
            if best is None:
                continue
            M[k] = self._masked(best[4], int(best[3]))
            q = best[1]
            Q[k] = (q.x * MM, q.y * MM, q.z * MM)
            try:
                n = best[2].getPolygonNormal(best[3], om.MSpace.kWorld)
                N[k] = _rt_unit(np.array([n.x, n.y, n.z]))
            except Exception:
                pass
        return Q, N


def rt_mask_sg(make=True):
    """The shading group of the masked faces (black), made when asked."""
    if cmds.objExists(RT_MASK_SG):
        return RT_MASK_SG
    if not make:
        return None
    mat = RT_MASK_MAT if cmds.objExists(RT_MASK_MAT) else cmds.shadingNode("lambert", asShader=True, name=RT_MASK_MAT)
    cmds.setAttr(mat + ".color", 0.0, 0.0, 0.0, type="double3")
    cmds.setAttr(mat + ".diffuse", 0.0)
    sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=RT_MASK_SG)
    cmds.connectAttr(mat + ".outColor", sg + ".surfaceShader", force=True)
    return sg


def _rt_shape_of(name):
    try:
        long = cmds.ls(name, long=True) or []
        if not long:
            return None
        if cmds.nodeType(long[0]) == "mesh":
            return long[0]
        sh = cmds.listRelatives(long[0], shapes=True, fullPath=True, noIntermediate=True) or []
        return sh[0] if sh else None
    except Exception:
        return None


def rt_mask_members():
    """The masked faces: {mesh shape (long name): [face ranges (a, b)]}."""
    sg = rt_mask_sg(make=False)
    out = {}
    if sg is None:
        return out
    seen = {}
    for m in cmds.sets(sg, q=True) or []:
        if ".f[" not in m:
            continue
        obj, rng = m.split(".f[", 1)
        if obj not in seen:
            seen[obj] = _rt_shape_of(obj)
        sh = seen[obj]
        if sh is None:
            continue
        rng = rng.rstrip("]")
        a, _, b = rng.partition(":")
        try:
            a = int(a)
            b = int(b) if b else a
        except ValueError:
            continue
        out.setdefault(sh, []).append((a, b))
    return out


def rt_mask_of(fn, members=None):
    """A mesh's masked faces as a bool per face, or None (none masked)."""
    members = rt_mask_members() if members is None else members
    try:
        path = fn.fullPathName()
        count = fn.numPolygons
    except Exception:
        return None
    got = members.get(path)
    if not got:
        return None
    m = np.zeros(int(count), bool)
    for a, b in got:
        m[max(0, a):min(count, b + 1)] = True
    return m if m.any() else None


def rt_shading_of(shape):
    """The mesh's own shading group (not the mask's)."""
    try:
        sgs = cmds.listConnections(shape, type="shadingEngine") or []
    except Exception:
        sgs = []
    sgs = [g for g in dict.fromkeys(sgs) if g != RT_MASK_SG]
    return sgs[0] if sgs else "initialShadingGroup"


def rt_mask_assign(faces, on):
    """Faces (Maya names) masked (black) or given back their own shading."""
    if not faces:
        return
    if on:
        cmds.sets(faces, e=True, forceElement=rt_mask_sg())
        return
    by, seen = {}, {}
    for f in faces:
        o = f.split(".f[", 1)[0]
        if o not in seen:
            seen[o] = _rt_shape_of(o)
        sh = seen[o]
        if sh is not None:
            by.setdefault(sh, []).append(f)
    for sh, fs in by.items():
        cmds.sets(fs, e=True, forceElement=rt_shading_of(sh))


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
    ok = np.nonzero(np.isfinite(S).all(axis=1))[0]
    if not getattr(view, "_rt_checked", False) and len(ok):
        # once per view, on a point in front of the eye: the same as Maya's own projection, else Maya's
        # is used, point by point
        view._rt_checked = True
        k = int(ok[0])
        a = view.logical(om.MPoint(P[k, 0], P[k, 1], P[k, 2]))
        view._rt_slow = not math.hypot(S[k, 0] - a[0], S[k, 1] - a[1]) < 3.0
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
               "band": QtGui.QPen(QtGui.QColor(0xFF, 0xF1, 0xB8), 1.5, QtCore.Qt.DashLine),
               "guide": QtGui.QPen(QtGui.QColor(0xFF, 0x5C, 0xD6), 2.5),
               "guide_hot": QtGui.QPen(QtGui.QColor(0xFF, 0xB8, 0xEE), 3.5),
               "guide_off": QtGui.QPen(QtGui.QColor(0xFF, 0x5C, 0xD6, 140), 1.5, QtCore.Qt.DashLine),
               "bevel": QtGui.QPen(QtGui.QColor(0xFF, 0xE0, 0x3A), 1.0),
               "knife": QtGui.QPen(QtGui.QColor(0x6C, 0xFF, 0x8A), 1.5, QtCore.Qt.DashLine)}
        for pts, kind in self.lines:
            if len(pts) > 1:
                p.setPen(pen[kind])
                p.drawPolyline(poly(pts))
        for knot in self.knots:
            x, y, kind = knot[:3]
            form = knot[3] if len(knot) > 3 else "dot"
            if kind == "seg":
                p.setPen(QtGui.QPen(ink, 1.0))
                p.setBrush(QtGui.QColor(0xFF, 0xF1, 0xB8))
                p.drawEllipse(QtCore.QPointF(x, y), 2.2, 2.2)
                continue
            if kind == "mid":
                p.setPen(QtGui.QPen(ink, 1.0))
                p.setBrush(QtGui.QColor(0xFF, 0x9A, 0x2E))
                p.drawEllipse(QtCore.QPointF(x, y), 3.0, 3.0)
            else:
                p.setPen(QtGui.QPen(QtGui.QColor(0xFF, 0x9A, 0x2E), 1.8))
                p.setBrush({"node": QtGui.QColor(0x17, 0x19, 0x1D, 200), "hot": QtGui.QColor(0xFF, 0xF1, 0xB8),
                            "last": QtGui.QColor(0xFF, 0x9A, 0x2E)}[kind])
                r = 6.0 if kind != "node" else 5.0
                if form == "sq":                        # a linear point: a square
                    p.drawRect(QtCore.QRectF(x - r, y - r, 2 * r, 2 * r))
                else:
                    p.drawEllipse(QtCore.QPointF(x, y), r, r)
                    if form == "fil":                   # a fillet point: a ring round it
                        p.setBrush(QtCore.Qt.NoBrush)
                        p.setPen(QtGui.QPen(QtGui.QColor(0xFF, 0x9A, 0x2E), 1.2, QtCore.Qt.DashLine))
                        p.drawEllipse(QtCore.QPointF(x, y), r + 4.0, r + 4.0)
        p.setBrush(QtCore.Qt.NoBrush)
        # a point or a curve caught by the pointer: it connects there
        for ring in self.rings:
            x, y, r = ring[:3]
            close = len(ring) > 3 and ring[3] == "close"
            p.setPen(QtGui.QPen(QtGui.QColor(0x7C, 0xE3, 0x8B) if close else QtGui.QColor(0xFF, 0xF1, 0xB8),
                                2.5 if close else 2.0))
            p.drawEllipse(QtCore.QPointF(x, y), r, r)
        f = QtGui.QFont(self.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        fm = QtGui.QFontMetrics(f)
        for x, y, text, kind in self.tags:
            if kind == "bad":
                self._tag(p, fm, x - 14, y - 9, text, QtGui.QColor(0xFF, 0x4D, 0x4D), ink)
            elif kind == "close":
                self._tag(p, fm, x + 16, y - 8, text, QtGui.QColor(0x7C, 0xE3, 0x8B), ink)
            elif kind == "snap":
                self._tag(p, fm, x + 14, y - 8, text, QtGui.QColor(0xFF, 0xF1, 0xB8), ink)
            elif kind == "guide":
                self._tag(p, fm, x + 10, y - 22, text, QtGui.QColor(0xFF, 0x5C, 0xD6), ink)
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
        self.density = 1.0        # quads per scan size: 1 = low; the quad's side follows the scan's size
        self._extent = None       # the scan's diagonal (mm)
        self.plane_on = False
        self.reach = RT_PLANE_REACH
        self.world = RT_PLANE_WORLD
        self.overlay = None
        self.surf = None
        self.targets = set()
        self.chain = None         # the point the line being drawn goes on from
        self.shape = None         # a shape drawn by one drag: "circle" / "rect" / "slot" (None: curves)
        self.linear = False       # Linear mode: new points are linear (squares), the curves between them straight
        self.guide = False        # Guide mode: a drag draws a guide curve (it leads a loop's rows, cuts nothing)
        self.painting = None      # painting the scan's mask: "paint" (black, ignored) / "erase"; None
        self._mask_job = None
        self._mask_busy = False
        self._mask_tool = None
        self._mask_timer = QtCore.QTimer(self)
        self._mask_timer.setSingleShot(True)
        self._mask_timer.setInterval(400)
        self._mask_timer.timeout.connect(self._mask_refresh)
        self._mmb = None          # a middle-button press on a point: its fillet
        self._mask_take_timer = QtCore.QTimer(self)
        self._mask_take_timer.setSingleShot(True)
        self._mask_take_timer.setInterval(250)
        self._mask_take_timer.timeout.connect(self._mask_take)
        self.chain_start = None   # the line's first point (clicked again: the line is closed)
        self.chain_edges = 0      # the curves the line has made so far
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
        self._moving = 0.0        # when the camera last moved (0: still)
        self._drawn_light = False
        self._vis = None          # which points were seen, for which camera and net
        self._snap = None         # the point or curve the pointer is caught by: (kind, id, point mm)
        self._render_cbs = []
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
        self._watch_views()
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
        self.read_mask()
        for p, f in scans:
            try:
                self.pl.scan_data(p, f)               # (read now, once: not at the first click)
            except Exception:
                pass
        self._press = None
        self._extent = None
        try:
            bb = cmds.exactWorldBoundingBox(sorted(self.targets)) if self.targets else None
            if isinstance(bb, (list, tuple)) and len(bb) == 6:
                d = math.sqrt(sum((float(bb[k + 3]) - float(bb[k])) ** 2 for k in range(3))) * MM
                self._extent = d if d > 1e-6 else None
        except Exception:
            self._extent = None
        self.set_density(self.density)
        if net:
            got = rt_saved_net()
            self.net = got if got is not None else RtNet(self.size)
            if got is not None and self.surf is not None:
                try:
                    self._mend_rings()
                    self.net.settle(self.surf)        # (a net kept by an older version: its loops filled now)
                except Exception:
                    traceback.print_exc()
            self.net.size = self.size
            self.chain = self.chain_plane = self.hot = None
            self._undo, self._redo = [], []
        if self.targets:
            self.net.settle(self.surf)

    # ---- the scan's mask (faces painted black: the net goes over them as if the scan were smooth)
    def read_mask(self):
        surf = self.surf
        if surf is None or not hasattr(surf, "set_masks"):
            return False
        try:
            members = rt_mask_members()
            surf.set_masks([rt_mask_of(it[2], members) for it in surf.items])
            return True
        except Exception:
            traceback.print_exc()
            return False

    def _mask_shapes(self):
        out = []
        for it in (self.surf.items if self.surf is not None and hasattr(self.surf, "items") else []):
            try:
                out.append(it[2].fullPathName())
            except Exception:
                pass
        return out

    def _net_shown(self, on):
        g = rt_group(make=False)
        if g is not None:
            try:
                _no_undo(cmds.setAttr, g + ".visibility", bool(on))
            except Exception:
                pass
        if self.overlay is not None:
            if on:
                self.overlay.show()
            else:
                self.overlay.hide()

    def paint_mask(self, mode):
        """Maya's Paint Selection tool on the scan's faces: what is painted is
        masked (black), or with "erase" given back. None: back to the net."""
        if mode == self.painting:
            return
        if mode is None:
            self.painting = None
            if self._mask_job is not None:
                try:
                    cmds.scriptJob(kill=self._mask_job, force=True)
                except Exception:
                    pass
                self._mask_job = None
            try:
                cmds.select(clear=True)
                cmds.selectMode(object=True)
                cmds.setToolTo("selectSuperContext")
            except Exception:
                pass
            self._net_shown(True)
            self._mask_refresh()
            try:
                self._draw(active_view())
            except Exception:
                pass
            return
        if not self.on:
            self.start()
        self.end_chain()
        shapes = self._mask_shapes()
        if not shapes:
            self._say("Nothing to paint on: pick or import a scan first")
            return
        self.painting = mode
        self._net_shown(False)                    # (only the scan while painting: lighter, and nothing in the way)
        tr = []
        for sh in shapes:
            par = cmds.listRelatives(sh, parent=True, fullPath=True) or []
            tr += par
        try:
            cmds.select(tr, replace=True)
            cmds.selectMode(component=True)
            cmds.selectType(facet=True)
            cmds.hilite(tr)
            cmds.select(clear=True)
            cmds.setToolTo("artSelectContext")
            try:
                cmds.artSelectCtx("artSelectContext", e=True, selectop="select")
            except Exception:
                pass
        except Exception:
            traceback.print_exc()
        if self._mask_job is None:
            self._mask_job = cmds.scriptJob(event=["SelectionChanged", self._mask_selected])
        self._say("Paint on the scan: %s · click Paint again to go back to the net" %
                  ("masked faces turn black (ignored)" if mode == "paint" else "the black faces painted come back"))

    def _mask_selected(self, *_):
        if self.painting is None or self._mask_busy:
            return
        self._mask_take_timer.start()             # (once the stroke pauses: one assignment for the whole stroke)

    def _mask_take(self):
        if self.painting is None or self._mask_busy:
            return
        shapes = set(self._mask_shapes())
        try:
            sel = [f for f in (cmds.ls(sl=True) or []) if ".f[" in f]
            objs = {}
            for f in sel:
                o = f.split(".f[", 1)[0]
                if o not in objs:
                    objs[o] = _rt_shape_of(o) in shapes    # (one look per object, not per face)
            sel = [f for f in sel if objs[f.split(".f[", 1)[0]]]
        except Exception:
            sel = []
        if not sel:
            return
        self._mask_busy = True
        try:
            rt_mask_assign(sel, self.painting == "paint")
            cmds.select(clear=True)
        except Exception:
            traceback.print_exc()
        finally:
            self._mask_busy = False
        if self.painting is None:
            self._mask_timer.start()              # (while painting, the net waits: read when Paint is let go)

    def _mask_refresh(self):
        """The mask read again, the net laid over it again."""
        if self.surf is None:
            return
        if self.read_mask():
            self.net.settle(self.surf)
            self._commit(save=False)

    def clear_mask(self):
        shapes = set(self._mask_shapes())
        sg = rt_mask_sg(make=False)
        if sg is None:
            return
        seen = {}
        faces = []
        for m in cmds.sets(sg, q=True) or []:
            if ".f[" not in m:
                continue
            o = m.split(".f[", 1)[0]
            if o not in seen:
                seen[o] = _rt_shape_of(o) in shapes
            if seen[o]:
                faces.append(m)
        rt_mask_assign(faces, False)
        self._mask_refresh()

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
        if self.painting is not None:
            self.paint_mask(None)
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
        for cb in self._render_cbs:
            try:
                om.MMessage.removeCallback(cb)
            except Exception:
                pass
        self._render_cbs = []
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
        self._press = self._scr = self.surf = self._vis = self._snap = None
        self.stopped.emit()

    def _say(self, text=None):
        if text is None:
            if not self.targets:
                text = "Nothing to draw on: import a scan (PLACE) or show a mesh"
            elif self.chain is not None:
                text = "Click: next point · on a point or a curve: join and end · Enter / right click: end"
            elif self.shape:
                text = {"circle": "Drag on the scan: a circle, from its centre",
                        "rect": "Drag on the scan: a rectangle, corner to corner",
                        "slot": "Drag on the scan: a slot, its box corner to corner"}[self.shape]
            else:
                text = "Click points or drag a curve on the scan" + (" · plane constraint on" if self.plane_on else "")
            bad = self.net.problems() if self.net is not None else []
            if bad:
                text = "Not filled (%d): %s" % (len(bad), "; ".join(sorted(set(w for _, w in bad))))
        self.status.emit(text)

    def counts(self):
        """(grids, quads, loops that are not grids)."""
        grids = [p for p in self.net.patches if p.get("plasma") is not None or p["grid"] is not None]
        quads = sum(len(p["plasma"][2]) if p.get("plasma") is not None else
                    (p["grid"].shape[0] - 1) * (p["grid"].shape[1] - 1) for p in grids)
        bad = sum(1 for p in self.net.patches if not p["hole"] and p.get("plasma") is None
                  and (not p["ok"] or p["grid"] is None))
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
        for g, S in scr.get("guides", {}).items():
            if len(S) < 2:
                continue
            A, D = S[:-1], np.diff(S, axis=0)
            t = np.clip(((q - A) * D).sum(axis=1) / np.maximum((D * D).sum(axis=1), 1e-12), 0.0, 1.0)
            d = np.linalg.norm(q - (A + t[:, None] * D), axis=1)
            if d.min() < CATCH * 0.7 and (best is None or d.min() < best[0]):
                best = (float(d.min()), ("guide", g))
        if best is not None:
            return best[1]
        for key, S in scr["patches"]:
            if _rt_inside(q, S):
                return ("patch", key)
        return None

    def _catch(self, view, x, y, skip=None):
        """The point or the curve of the net the pointer snaps to: ("node",
        id, point) or ("edge", id, the curve's point nearest the pointer), in
        mm; None. `skip`: a point being dragged (it and its curves are left
        out)."""
        scr = self._scr
        if scr is None:
            return None
        lx, ly = x / view.scale, (view.ph - 1 - y) / view.scale
        own = set(self.net.edges_at(skip)) if skip is not None else set()
        first = self.chain_start if self._closes() else None
        best = None
        for i, (sx, sy, see) in scr["nodes"].items():
            d = math.hypot(sx - lx, sy - ly)
            if i == first:
                d *= RT_SNAP_PX / RT_CLOSE_PX            # (the line's first point reaches farther)
            if see and i != skip and i in self.net.nodes and d < RT_SNAP_PX and (best is None or d < best[0]):
                best = (d, i)
        if best is not None:
            i = best[1]
            return ("node", i, np.array(self.net.pos.get(i, self.net.where(i)), float))
        q = np.array([lx, ly])
        for e, S in scr["edges"].items():
            if e in own or e not in self.net.curves or len(S) < 2:
                continue
            line = self.net.curves[e]["line"]
            L, _ = rt_screen(view, line)
            ok = np.isfinite(L[:-1]).all(axis=1) & np.isfinite(L[1:]).all(axis=1)
            if not ok.any():
                continue
            A, D = np.nan_to_num(L[:-1]), np.nan_to_num(np.diff(L, axis=0))
            t = np.clip(((q - A) * D).sum(axis=1) / np.maximum((D * D).sum(axis=1), 1e-12), 0.0, 1.0)
            d = np.where(ok, np.linalg.norm(A + t[:, None] * D - q, axis=1), np.inf)
            k = int(np.argmin(d))
            if d[k] < RT_SNAP_PX * 0.8 and (best is None or d[k] < best[0]):
                best = (float(d[k]), e, line[k] + (line[k + 1] - line[k]) * t[k])
        if best is not None:
            return ("edge", best[1], np.array(best[2], float))
        return None

    def _closes(self, snap=None):
        """The line being drawn can be closed on its first point (it has two
        curves at least); with `snap`: and the pointer is caught by it."""
        ok = (self.chain is not None and self.chain_start is not None and self.chain_start != self.chain
              and self.chain_start in self.net.nodes and self.chain_edges >= 2)
        if snap is not None:
            ok = ok and snap[0] == "node" and snap[1] == self.chain_start
        return ok

    # ---- the gesture
    def hover(self, view, x, y, knife=False):
        self.hot = self._pick(view, x, y)
        self._snap = None if self.guide else self._catch(view, x, y)
        hit = self._hit(view, x, y)
        # Ctrl + Shift held: the knife loop a click would cut, shown
        self._knife = []
        if knife and hit is not None:
            hot = self.hot
            edge = hot[1] if hot is not None and hot[0] in ("edge", "mid") and hot[1] in self.net.edges else None
            self._knife = self.net.knife_preview(hit[0], edge)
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
        self._press = {"x": x, "y": y, "shift": shift, "ctrl": bool(ctrl), "free": bool(shift or ctrl),
                       "hot": self._pick(view, x, y), "hit": self._hit(view, x, y), "mode": None,
                       "catch": self._catch(view, x, y)}
        return True

    def drag(self, view, x, y, shift=None):
        pr = self._press
        if pr is None:
            return
        if shift is not None:
            pr["shift"] = bool(shift)              # (Shift can be pressed or let go along the drag)
        if self.linear:
            pr["shift"] = True                     # (Linear: a drag draws a straight line, as with Shift)
        if pr["mode"] is None:
            if math.hypot(x - pr["x"], y - pr["y"]) / view.scale < RT_DRAG_PX:
                return
            hot = pr["hot"]
            if self.shape and pr["hit"] is not None:
                pr["mode"] = "shape"
            elif self.guide:
                pr["mode"], pr["pts"] = ("stroke", [pr["hit"][0]]) if pr["hit"] is not None else ("none", None)
            elif hot is not None and hot[0] == "node" and not pr["free"]:
                self._push()
                pr["mode"], pr["node"] = "node", hot[1]
            elif hot is not None and hot[0] == "mid" and not pr["free"]:
                self._push()
                pr["mode"], pr["edge"], pr["k"] = "mid", hot[1], hot[2]
            elif hot is not None and hot[0] in ("edge", "mid") and not pr["free"] and hot[1] in self.net.edges \
                    and self.net.is_lin(hot[1]):
                pr["mode"] = "none"                    # (a curve between linear points stays straight)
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
            # near another point or a curve: caught there, connected when let go
            self._snap = pr["snap"] = self._catch(view, x, y, skip=pr["node"])
            if pr["snap"] is not None:
                p = pr["snap"][2]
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
        if pr["mode"] == "shape":
            pr["end"] = (x, y)
        if pr["mode"] == "stroke":
            # back near where it started (after a round): it closes there; else its end near a point
            # or a curve: caught there (a ring), connected when let go
            lx, ly = pr.get("last", (pr["x"], pr["y"]))
            pr["slen"] = pr.get("slen", 0.0) + math.hypot(x - lx, y - ly) / view.scale
            pr["last"] = (x, y)
            pr["close"] = (not pr["shift"] and not self.guide and pr["slen"] > 3 * RT_CLOSE_PX
                           and math.hypot(x - pr["x"], y - pr["y"]) / view.scale < RT_CLOSE_PX)
            self._snap = pr["snap"] = None if pr["close"] or self.guide else self._catch(view, x, y)
            # Shift: straight as seen, from the press to the pointer, laid on the scan along the view
            pr["line"] = self._seen_line(view, pr["x"], pr["y"], x, y) if pr["shift"] else None
        self._draw(view)

    def release(self, view, x, y, shift=None):
        pr, self._press = self._press, None
        if pr is None:
            return
        if shift is not None:
            pr["shift"] = bool(shift)
        if self.linear and pr["mode"] == "stroke":
            pr["shift"] = True
        if pr["mode"] is None and pr.get("ctrl") and pr["shift"]:
            # Ctrl + Shift + click: a knife loop there (across the grid, on through the grids round it)
            self.knife_at(view, x, y, pr)
            return
        if pr["mode"] is None and pr.get("ctrl") and not pr["shift"] and pr["hot"] is not None \
                and pr["hot"][0] in ("node", "mid", "edge", "guide"):
            # Ctrl + click on a point or a curve: it goes (as Delete over it); Ctrl + drag still draws from it
            self.hot = pr["hot"]
            self.delete(view)
            self.hot = self._pick(view, x, y)
            self._draw(view)
            return
        if pr["mode"] is None and pr["shift"] and not pr.get("ctrl") and pr["hot"] is not None \
                and pr["hot"][0] == "node" and pr["hot"][1] in self.net.nodes:
            # Shift + click on a point: linear (a square) or back to a curve point
            self._push()
            i = pr["hot"][1]
            self.net.set_lin(i, not self.net.nodes[i].get("lin"))
            self.net.settle(self.surf, split=False)
            self._commit(view)
            self.hot = self._pick(view, x, y)
            self._draw(view)
            return
        if pr["mode"] is None and pr["shift"] and not pr.get("ctrl") and pr["hot"] is not None \
                and pr["hot"][0] in ("edge", "mid") and pr["hot"][1] in self.net.edges:
            # Shift + click on a curve: a point added there (the curve becomes two)
            e = pr["hot"][1]
            got = self._catch(view, x, y)
            at_ = got[2] if got is not None and got[0] == "edge" and got[1] == e else \
                (pr["hit"][0] if pr["hit"] is not None else None)
            if at_ is not None:
                self._push()
                self.net.split_edge(e, at_)
                self.net.settle(self.surf, split=False)
                self._commit(view)
            self.hot = self._pick(view, x, y)
            self._draw(view)
            return
        if pr["mode"] is None and self.guide:
            self._say("Guide: drag inside a filled loop (Ctrl+click a guide: delete; middle drag: its influence)")
            return
        if pr["mode"] is None:
            if self.shape:
                self._say("Drag to draw the %s (a click alone does nothing)" % {"circle": "circle", "rect": "rectangle",
                                                                                "slot": "slot"}[self.shape])
                return
            self.click(view, pr["x"], pr["y"], pr["hot"], pr["hit"])
        elif pr["mode"] == "shape":
            self._make_shape(view, pr, x, y)
        elif pr["mode"] in ("node", "mid"):
            snap = pr.get("snap") if pr["mode"] == "node" else None
            if snap is not None and pr["node"] in self.net.nodes:
                to = snap[1] if snap[0] == "node" else None
                if snap[0] == "edge" and snap[1] in self.net.edges:
                    self.net.solve(self.surf)
                    to = self.net.split_edge(snap[1], snap[2]) if snap[1] in self.net.edges else None
                if to is not None and to in self.net.nodes:
                    self.net.merge_node(pr["node"], to)
            self._snap = None
            self.net.settle(self.surf)
            self._commit(view)
        elif pr["mode"] == "stroke" and self.guide:
            self._guide_stroke(view, x, y, pr)
        elif pr["mode"] == "stroke":
            self._stroke(view, x, y, pr)
        self.hot = self._pick(view, x, y)
        self._draw(view)

    # ---- the middle button on a point: a fillet point
    def mmb_press(self, view, x, y, shift=False):
        hot = self._pick(view, x, y)
        if hot is not None and hot[0] == "guide" and hot[1] in self.net.guides:
            self._mmb = {"guide": hot[1], "x": x, "y": y, "moved": False, "before": self.net.dump(),
                         "w": float(self.net.guides[hot[1]]["w"])}
            return True
        if hot is not None and hot[0] in ("edge", "mid") and hot[1] in self.net.edges:
            E = self.net.edges[hot[1]]
            if not self.net.bevel_ends(hot[1]):
                # (a curve on the net's border, or with no T on the border at its ends: no bevel)
                self._say("Bevel edge: its ends need three or four curves each"
                          if self.net._edge_uses().get(hot[1], 0) >= 2 else
                          "Bevel edge: not on a border curve")
                self._draw(view)
                return True
            ends = self.net.bevel_ends(hot[1])
            self._mmb = {"bevel": hot[1], "x": x, "y": y, "moved": False, "before": self.net.dump(),
                         "had": bool(E.get("bv")), "shift": bool(shift),
                         "fs": max([int(self.net.nodes[i].get("fs") or 2) for i in ends] or [2])}
            return True
        if hot is None or hot[0] != "node" or hot[1] not in self.net.nodes:
            return False
        N = self.net.nodes[hot[1]]
        self._mmb = {"node": hot[1], "x": x, "y": y, "moved": False, "before": self.net.dump(), "shift": bool(shift),
                     "fs": max(2, int(N.get("fs") or RT_FILLET_SEGS))}
        return True

    def _set_fillet_segs(self, i, fs):
        N = self.net.nodes[i]
        if self.net.fillet_pair(i) is None:
            return False
        if not N.get("r"):
            self.net.solve(self.surf)
            N["r"] = self.net.fillet_default(i)
        N["fs"] = int(min(max(fs, 2), 24))
        self.net.solve(self.surf)
        self.net.fillet_spans(i)
        self.net.solve(self.surf)
        return True

    def mmb_drag(self, view, x, y):
        """Middle drag from a point: its fillet's radius, the pointer's
        distance to the point on the scan."""
        m = self._mmb
        if m is not None and "bevel" in m:
            e = m["bevel"]
            if e not in self.net.edges:
                return
            if not m["moved"] and math.hypot(x - m["x"], y - m["y"]) / view.scale < RT_DRAG_PX:
                return
            if not m["moved"]:
                self.net.solve(self.surf)
            m["moved"] = True
            if m["shift"]:
                # Shift + middle drag: the bevel's segments (a step every 25 px to the right, fewer to the left)
                fs = int(min(max(m["fs"] + int(round((x - m["x"]) / view.scale / 25.0)), 2), 24))
                self.net.set_bevel(e, self.net.edges[e].get("bv") or self.net.bevel_default(e), fs)
                self.net.solve(self.surf)
                self._say("Bevel edge: %d segments" % fs)
                self._draw(view)
                return
            hit = self._hit(view, x, y)
            if hit is None or e not in self.net.curves:
                return
            # its radius: the pointer's distance to the curve on the scan
            L = self.net.curves[e]["line"]
            A, D = L[:-1], np.diff(L, axis=0)
            t = np.clip(((hit[0] - A) * D).sum(1) / np.maximum((D * D).sum(1), 1e-12), 0.0, 1.0)
            r = float(np.min(np.linalg.norm(A + t[:, None] * D - hit[0], axis=1)))
            self.net.set_bevel(e, max(r, 0.05))
            self.net.solve(self.surf)
            self._say("Bevel edge: %.1f mm" % self.net.edges[e]["bv"])
            self._draw(view)
            return
        if m is not None and "guide" in m:
            if m["guide"] not in self.net.guides:
                return
            if not m["moved"] and math.hypot(x - m["x"], y - m["y"]) / view.scale < RT_DRAG_PX:
                return
            m["moved"] = True
            # a guide: its influence, 0 to 100 % (right: more), a step every 1.5 px
            w = min(1.0, max(0.0, m["w"] + (x - m["x"]) / view.scale / 150.0))
            self.net.guides[m["guide"]]["w"] = round(w, 2)
            self.net.solve(self.surf)
            self._say("Guide: %d %%" % int(round(100 * w)))
            self._draw(view)
            return
        if m is None or m["node"] not in self.net.nodes:
            return
        if not m["moved"] and math.hypot(x - m["x"], y - m["y"]) / view.scale < RT_DRAG_PX:
            return
        m["moved"] = True
        i = m["node"]
        if m["shift"]:
            # Shift + middle drag: the fillet's segments (a step every 25 px to the right, fewer to the left)
            fs = m["fs"] + int(round((x - m["x"]) / view.scale / 25.0))
            if self._set_fillet_segs(i, fs):
                self._say("Fillet: %d segments" % self.net.nodes[i]["fs"])
            self._draw(view)
            return
        hit = self._hit(view, x, y)
        if hit is None:
            return
        self.net.nodes[i]["r"] = float(np.linalg.norm(hit[0] - self.net.pos.get(i, self.net.where(i))))
        self.net.solve(self.surf)
        self._say("Fillet: %.1f mm" % self.net.nodes[i]["r"])
        self._draw(view)

    def mmb_release(self, view, x, y):
        """Middle click on a point: a fillet point (or a corner again)."""
        m, self._mmb = self._mmb, None
        if m is not None and "bevel" in m:
            e = m["bevel"]
            if e not in self.net.edges:
                return
            if not m["moved"]:
                self.net.solve(self.surf)
                if m["shift"]:
                    # Shift + middle click: one segment more (back to 2 after 12)
                    self.net.set_bevel(e, self.net.edges[e].get("bv") or self.net.bevel_default(e),
                                       m["fs"] + 1 if m["fs"] < 12 else 2)
                elif m["had"]:
                    # middle click on a bevelled curve: a plain curve again (its ends sharp)
                    self.net.set_bevel(e, 0.0)
                else:
                    self.net.set_bevel(e, self.net.bevel_default(e))
            self._undo.append(m["before"])
            del self._redo[:]
            self.net.settle(self.surf, split=False)
            self._commit(view)
            bv = self.net.edges[e].get("bv") if e in self.net.edges else 0.0
            fs = max([int(self.net.nodes[i].get("fs") or 2) for i in self.net.bevel_ends(e)] or [2])
            self._say("Bevel edge: %.1f mm, %d segments" % (bv, fs) if bv else "Bevel edge off")
            return
        if m is not None and "guide" in m:
            g = m["guide"]
            if g not in self.net.guides:
                return
            if not m["moved"]:
                # middle click: 100 % -> 50 % -> off -> 100 %
                w = self.net.guides[g]["w"]
                self.net.guides[g]["w"] = 0.5 if w > 0.75 else (0.0 if w > 0.25 else 1.0)
            self._undo.append(m["before"])
            del self._redo[:]
            self.net.settle(self.surf, split=False)
            self._commit(view)
            self._say("Guide: %d %%" % int(round(100 * self.net.guides[g]["w"])))
            return
        if m is None or m["node"] not in self.net.nodes:
            return
        i = m["node"]
        if self.net.fillet_pair(i) is None and (m["shift"] or not m["moved"]):
            self._say("A fillet point needs two curves, or two on the net's border (a T or a cross on it)")
            self._draw(view)
            return
        if m["shift"] and not m["moved"]:
            # Shift + middle click: one segment more (back to 2 after 12)
            self._set_fillet_segs(i, m["fs"] + 1 if m["fs"] < 12 else 2)
        elif not m["moved"]:
            self.net.nodes[i]["r"] = 0.0 if self.net.nodes[i].get("r") else self.net.fillet_default(i)
            if self.net.nodes[i]["r"]:
                self.net.fillet_spans(i)
        self._undo.append(m["before"])
        del self._redo[:]
        self.net.settle(self.surf, split=False)
        self._commit(view)
        self._say()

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
        snap = self._catch(view, x, y)
        if snap is not None and (hot is None or hot[0] == "patch"):
            hot = (snap[0], snap[1])               # (caught a little farther than the pick reaches)
        if snap is not None and snap[0] == "edge" and hot is not None and hot[1] == snap[1]:
            self._pointer_on = snap[2]             # on the curve itself, where the ring showed
        if hit is None and not (hot is not None and (hot[0] == "node" or (hot[0] in ("edge", "mid")
                                                                        and self._pointer_on is not None))):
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
            tid = self.net.add_node(p, n, self.linear)
        made = None
        started = self.chain is None or self.chain not in self.net.nodes
        if not started and tid != self.chain:
            made = self.net.add_edge(self.chain, tid, plane=plane)
        ended = (not free) and not started
        if ended or (self.chain is not None and tid == self.chain):
            self.chain = self.chain_plane = None
            self.net.purge()
        else:
            if started:
                self.chain_start, self.chain_edges = tid, 0
            elif made is not None:
                self.chain_edges += 1
            self.chain, self.chain_plane = tid, (plane if self.plane_on else None)
            self.net.purge([tid], [plane] if plane is not None else [])
        self.net.settle(self.surf, [made] if made is not None else ())
        self._snap = None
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
        start, got = pr["hot"], pr.get("catch")
        if got is not None and (start is None or start[0] == "patch"):
            start = (got[0], got[1])               # (pressed a little farther than the pick reaches)
            if got[0] == "edge":
                self._pointer_on = got[2]
        a = self._join(start)
        if a is None:
            a = self.net.add_node(pts[0], self._smooth_normal(pr["hit"]), self.linear)
        else:
            self.net.solve(self.surf)
            self._draw(view)
        closed = bool(pr.get("close")) and not straight
        if closed:
            pts = np.vstack([pts, pts[:1]])        # (round to where it started: a closed loop)
            b = a
        else:
            hit = self._hit(view, x, y)
            self._pointer_on = pts[-1]
            end, got = self._pick(view, x, y), pr.get("snap")
            if got is not None:
                end = (got[0], got[1])             # where the ring showed
                if got[0] == "edge":
                    self._pointer_on = got[2]
            b = self._join(end)
            if b is None or b == a:
                b = self.net.add_node(pts[-1], self._smooth_normal(hit) if hit is not None else self.net.nodes[a]["n"],
                                      self.linear)
        # the sharp turns of the stroke become points of the net (corners of the loops it makes); a
        # closed loop gets four points at least (the others at even lengths), so that it fills
        cuts = [] if straight else rt_stroke_corners(pts, closed)
        if closed:
            s = _rt_along(pts)
            at = [0.0] + [float(s[i]) for i in cuts]
            while len(at) < 4:
                gaps = [((at[(j + 1) % len(at)] if j + 1 < len(at) else s[-1]) - at[j], j) for j in range(len(at))]
                g, j = max(gaps)
                at.insert(j + 1, at[j] + 0.5 * g)
            cuts = sorted(set(int(np.argmin(np.abs(s - v))) for v in at[1:]))
            cuts = [i for i in cuts if 0 < i < len(pts) - 1]
        ends = [a]
        for i in cuts:
            q = self.surf.closest(pts[i:i + 1])[1][0]
            ends.append(self.net.add_node(pts[i], np.array(q, float), self.linear))
        ends.append(b)
        bounds = [0] + list(cuts) + [len(pts) - 1]
        plane = None
        if self.plane_on:
            k = len(pts) // 2
            ro_hit = (pts[k], pr["hit"][1], pr["hit"][2], pr["hit"][3])
            got = self._fit(ro_hit)
            plane = self.net.add_plane(got[0], got[1], self.world) if got is not None else None
        made = []
        for j in range(len(ends) - 1):
            P = pts[bounds[j]:bounds[j + 1] + 1]
            length = _rt_along(P)[-1]
            mid = [m for m in rt_simplify(P, max(0.3, 0.015 * length))
                   if min(np.linalg.norm(m - P[0]), np.linalg.norm(m - P[-1])) > 0.25 * self.net.size]
            if self.linear:
                mid = []                               # (Linear: straight between its points)
            e = self.net.add_edge(ends[j], ends[j + 1], mid=mid, plane=plane)
            if e is not None:
                made.append(e)
        self.chain = self.chain_plane = None
        self.net.purge()
        self.net.settle(self.surf, made)
        self._commit(view)

    def knife_at(self, view, x, y, pr):
        """Ctrl + Shift + click: a knife loop through the point clicked (at
        right angles to the curve under it, if any), on through the grids."""
        self._knife = []
        hit = pr["hit"]
        hot = pr["hot"]
        edge = hot[1] if hot is not None and hot[0] in ("edge", "mid") and hot[1] in self.net.edges else None
        if hit is None:
            self._say("Knife loop: click on a filled loop (Ctrl+Shift)")
            return
        self._push()
        made = self.net.knife(hit[0], self.surf, edge=edge)
        if not made:
            self._undo.pop()
            self._say("Knife loop: no filled grid there")
            self._draw(view)
            return
        self.net.settle(self.surf, split=False)
        self._commit(view)
        self.hot = self._pick(view, x, y)
        self._say("Knife loop: %d curve%s" % (len(made), "s" if len(made) > 1 else ""))
        self._draw(view)

    def _guide_stroke(self, view, x, y, pr):
        """A guide drawn by a drag (straight with Shift): laid on the scan,
        it leads the rows of the filled loop it lies in."""
        straight = bool(pr.get("shift"))
        if straight and pr.get("line") is None:
            pr["line"] = self._seen_line(view, pr["x"], pr["y"], x, y)
        pts = np.array(pr["line"] if straight and pr.get("line") is not None else pr["pts"], float)
        if len(pts) < 2 or _rt_along(pts)[-1] < 0.5:
            return
        pts = _rt_dense(pts, 0.25 * self.net.size)
        Q, N = self.surf.closest(pts)
        self._push()
        g = self.net.add_guide(np.array(Q, float), np.array(N, float), 1.0)
        self.net.settle(self.surf, split=False)
        self._commit(view)
        if g is not None and g not in self.net.guide_rows:
            self._say("Guide: not inside a filled loop, it leads nothing (yet)")
        else:
            self._say("Guide: the loop's rows follow it (middle drag on it: its influence)")

    def _mend_rings(self):
        """A freehand curve whose two free ends nearly meet (a round drawn
        before strokes closed): closed now, four points along it."""
        net = self.net
        net.solve(self.surf)
        done = False
        for e in list(net.edges):
            E = net.edges.get(e)
            if E is None or not E["mid"]:
                continue
            a, b = E["a"], E["b"]
            if len(net.edges_at(a)) != 1 or len(net.edges_at(b)) != 1:
                continue
            L = net.curves[e]["line"]
            length = _rt_along(L)[-1]
            if length < 1e-6 or np.linalg.norm(L[0] - L[-1]) > max(1.0, 0.08 * length):
                continue
            Q = _rt_resample(L, 4)
            cur = e
            for q in Q[1:4]:
                new = net.split_edge(cur, q)
                net.solve(self.surf)
                cur = net.find_edge(new, b)
                if cur is None:
                    break
            net.merge_node(b, a)
            net.solve(self.surf)
            done = True
        return done

    def _make_shape(self, view, pr, x, y):
        """A circle, a rectangle or a slot drawn by one drag, as seen on the
        screen, laid on the scan: four points and four curves (straight
        sides stay straight, arcs go through their points), a closed loop
        that fills."""
        pieces = rt_shape_outline(self.shape, pr["x"], pr["y"], x, y)
        if not pieces:
            self._say("Too small: drag farther")
            self._draw(view)
            return
        on = []
        for piece in pieces:
            hits = [self._hit(view, px, py) for px, py in piece]
            if any(h is None for h in hits):
                self._say("The shape goes off the scan: draw it over the scan only")
                self._draw(view)
                return
            on.append(hits)
        self._push()
        ends = [self.net.add_node(h[0][0], self._smooth_normal(h[0])) for h in on]
        made = []
        for j, hits in enumerate(on):
            mid = [h[0] for h in hits[1:-1]]
            e = self.net.add_edge(ends[j], ends[(j + 1) % len(ends)], mid=mid)
            if e is not None:
                made.append(e)
        self.chain = self.chain_plane = None
        self.net.purge()
        self.net.settle(self.surf, made)
        self._commit(view)

    def end_chain(self):
        self.chain = self.chain_plane = self._snap = None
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
        elif hot[0] == "guide":
            self.net.guides.pop(hot[1], None)
        elif hot[0] == "patch":
            self.net.holes ^= {hot[1]}
        self.hot = None
        self.net.settle(self.surf, split=False)   # (a point deleted is not put back elsewhere)
        self._commit(view)

    def clear(self):
        self._push()
        self.net = RtNet(self.size)
        self.chain = self.chain_plane = self.hot = None
        self.net.solve(self.surf)
        self._commit()

    def set_size(self, size):
        self.size = self.net.size = float(size)

    def respan(self):
        """Every curve's spans from its length and the quad size (the density
        changed), then the grids made whole again."""
        if not self.net.edges or self.surf is None:
            return
        self._push()
        self.net.solve(self.surf)
        for e, E in self.net.edges.items():
            L = self.net.curves.get(e, {}).get("line")
            if L is not None:
                E["n"] = max(1, int(round(_rt_along(L)[-1] / max(self.size, 1e-6))))
        self.net.settle(self.surf)
        self._commit()

    def set_density(self, density):
        """Density 1: a low count of quads whatever the scene's scale (a
        quad's side = the scan's diagonal / RT_DENSITY_SPANS); 2: twice as
        many along a curve..."""
        self.density = max(0.05, float(density))
        if self._extent:
            self.set_size(self._extent / (RT_DENSITY_SPANS * self.density))
        else:
            self.set_size(RT_SIZE / self.density)

    # ---- its own undo
    def _push(self):
        self._undo.append(self.net.dump())
        del self._undo[:-100]
        del self._redo[:]

    def _restore(self, text):
        self.net = RtNet.load(text)
        self.net.size = self.size
        self.chain = self.chain_plane = self.hot = self._press = None
        self.net.solve(self.surf, plasma=True)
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

    def _watch_views(self):
        """A call after each frame Maya draws in a model panel: the net
        follows the camera in step with the scan, not a frame behind."""
        for cb in self._render_cbs:
            try:
                om.MMessage.removeCallback(cb)
            except Exception:
                pass
        self._render_cbs = []
        for panel in cmds.getPanel(type="modelPanel") or []:
            try:
                self._render_cbs.append(omui.MUiMessage.add3dViewPostRenderMsgCallback(
                    panel, lambda *_: self._follow_camera()))
            except Exception:
                pass

    @staticmethod
    def _cam_key(view):
        v = view.view
        mv, pr = v.modelViewMatrix(), v.projectionMatrix()
        try:
            mv, pr = tuple(float(c) for c in mv), tuple(float(c) for c in pr)
        except Exception:
            mv, pr = str(mv), str(pr)
        return (mv, pr, v.portWidth(), v.portHeight())

    def _follow_camera(self):
        """While the camera moves (Alt + drag, the wheel, a view change),
        the net is drawn light (no test of what the scan hides) at each
        frame; still again, it is drawn whole. The grids stay filled while it
        moves: the mesh alone, 0.1 mm off a dense scan, lets the scan's bumps
        show through."""
        view = self._view
        if view is None or self.overlay is None or not self.overlay.isVisible() or self._press is not None:
            return
        try:
            key = self._cam_key(view)
        except Exception:
            return
        try:
            if self._cam != key:
                first = self._cam is None
                self._cam = key
                if first:
                    return
                v = view.view
                view.scale = float(v.portWidth()) / max(view.widget.width(), 1)
                view.ph = v.portHeight()
                self._moving = time.time()
                self._draw(view, light=True)
            elif self._moving and time.time() - self._moving > RT_STILL:
                self._moving = 0.0
                self._draw(view)
        except Exception:
            self._moving = 0.0
            traceback.print_exc()

    def _seen(self, view, P, S, deep=()):
        """Which points are not behind the scan, from this view (`deep`:
        those held on a plane, which can lie well under the scan's skin).
        Kept while neither the camera nor the points move (a ray per point
        on a dense scan is the slow part of drawing)."""
        try:
            key = (self._cam_key(view), np.asarray(P, float).tobytes(), tuple(sorted(deep)), tuple(self.targets))
        except Exception:
            key = None
        if key is not None and self._vis is not None and self._vis[0] == key:
            return self._vis[1].copy()
        out = self._seen_now(view, P, S, deep)
        self._vis = (key, out.copy(), {})
        return out

    def _seen_now(self, view, P, S, deep=()):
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

    def _draw(self, view=None, light=False):
        ov = self.overlay
        if view is None or ov is None:
            return
        if self.painting is not None:
            ov.hide()                             # (painting the mask: the net is hidden)
            return
        if view is not self._view:
            self._view, self._cam = view, None
        if not light and self._moving:
            light = time.time() - self._moving <= RT_STILL
        self._drawn_light = light
        net = self.net
        ov.cover(view.widget)
        ov.net_clear()
        ov.loops, ov.marker, ov.text, ov.axis, ov.paths, ov.dots, ov.rings, ov.disc = [], None, None, None, [], [], [], None
        scr = {"nodes": {}, "mids": {}, "edges": {}, "patches": []}
        ids = [i for i in net.nodes]
        if ids:
            P = np.array([net.pos.get(i, net.nodes[i]["p"]) for i in ids])
            S, _ = rt_screen(view, P)
            if light:
                # (moving: each point as it was last seen; the scan is not asked again)
                last = self._vis[2] if self._vis is not None else {}
                see = [last.get(i, True) and bool(np.isfinite(s).all()) for i, s in zip(ids, S)]
            else:
                # (deep: points on a plane, and linear points: their straight curves are chords that pass
                # under a rounded scan, a point cut on one can lie well under its skin)
                # (a linear point is seen as its nearest point on the scan: a straight curve's chord can take
                # it far under a rounded scan, a knife's point on such a border most of all)
                Pv = P.copy()
                lk = [k for k, i in enumerate(ids) if net.nodes[i].get("lin")]
                if lk and self.surf is not None:
                    try:
                        Pv[lk] = np.array(self.surf.closest(P[lk])[0], float)
                    except Exception:
                        pass
                see = self._seen(view, Pv, S, set(k for k, i in enumerate(ids)
                                                  if net.node_planes(i) or net.nodes[i].get("lin")))
                self._vis[2].update({i: bool(ok) for i, ok in zip(ids, see)})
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
            if p.get("plasma") is not None:
                ov.fills.append((S, "hot" if is_hot else "grid"))
                vkeys, X, fq = p["plasma"]
                L, _ = rt_screen(view, X)
                seen_e = set()
                for f in fq:
                    for a_, b_ in zip(f, f[1:] + f[:1]):
                        if (b_, a_) in seen_e or (vkeys[a_] is not None and vkeys[b_] is not None):
                            continue                  # (the border is drawn as the curves)
                        seen_e.add((a_, b_))
                        ov.inner.append(L[[a_, b_]])
                continue
            if p.get("tri"):
                ov.fills.append((S, "bad"))
                ov.lines.append((S, "bad"))
                c = S.mean(axis=0)
                ov.tags.append((float(c[0]), float(c[1]), "%d spans" % sum(p["spans"]), "bad"))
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
        scr["guides"] = {}
        for g, G in net.guides.items():           # the guides: pink, their influence shown when not full
            S, eye = rt_screen(view, G["pts"])
            ok = np.isfinite(S).all(axis=1)
            if len(G["n"]) == len(S):
                ok &= np.einsum("ij,ij->i", eye, G["n"]) > -0.2
            S = S[ok]
            if len(S) < 2:
                continue
            scr["guides"][g] = S
            is_hot = hot is not None and hot[0] == "guide" and hot[1] == g
            ov.lines.append((S, "guide_hot" if is_hot else ("guide" if G["w"] > 0 else "guide_off")))
            if is_hot or G["w"] < 1.0:
                m = S[len(S) // 2]
                ov.tags.append((float(m[0]), float(m[1]), "%d %%" % int(round(100 * G["w"])), "guide"))
        for K in getattr(self, "_knife", []) or []:   # (Ctrl + Shift held: the knife loop to come)
            S, _ = rt_screen(view, K)
            S = S[np.isfinite(S).all(axis=1)]
            if len(S) > 1:
                ov.lines.append((S, "knife"))
        for R in net.bevel_rows():                # (a bevel's rows: thin yellow, each side of its curve)
            S, _ = rt_screen(view, R)
            S = S[np.isfinite(S).all(axis=1)]
            if len(S) > 1:
                ov.lines.append((S, "bevel"))
        for item in net.loops:                    # (a closed loop that cannot fill: said where it is)
            S, _ = rt_screen(view, item[1])
            S = S[np.isfinite(S).all(axis=1)]
            if len(S) > 2:
                ov.lines.append((S, "bad"))
                c = S.mean(axis=0)
                ov.tags.append((float(c[0]), float(c[1]), item[2], "bad"))
        for i, (sx, sy, ok) in scr["nodes"].items():
            if ok:
                kind = "last" if i == self.chain else ("hot" if hot == ("node", i) else "node")
                N = net.nodes.get(i, {})
                ov.knots.append((sx, sy, kind, "sq" if N.get("lin") else ("fil" if N.get("r") else "dot")))
                D = getattr(net, "fillet_dots", {}).get(i)
                if D is not None and len(D):
                    S, _ = rt_screen(view, D)
                    for q in S:                   # the fillet's segments: its arc's points
                        if np.isfinite(q).all():
                            ov.knots.append((float(q[0]), float(q[1]), "seg"))
        pr = self._press
        if pr is not None and pr.get("mode") == "shape" and pr.get("end") is not None:
            pieces = rt_shape_outline(self.shape, pr["x"], pr["y"], pr["end"][0], pr["end"][1])
            if pieces:
                for piece in pieces:
                    S = np.array([(px / view.scale, (view.ph - 1 - py) / view.scale) for px, py in piece])
                    ov.lines.append((S, "band"))
                    ov.knots.append((float(S[0, 0]), float(S[0, 1]), "hot"))
        elif pr is not None and pr.get("mode") == "stroke" and len(pr["pts"]) > 1:
            L = pr["line"] if pr.get("shift") and pr.get("line") is not None else np.array(pr["pts"])
            if pr.get("snap") is not None:
                L = np.vstack([L, pr["snap"][2]])         # (on to where it connects)
            elif pr.get("close"):
                L = np.vstack([L, L[:1]])
                c = rt_screen(view, L[:1])[0]
                if np.isfinite(c).all():
                    ov.rings.append((float(c[0, 0]), float(c[0, 1]), 13.0, "close"))
                    ov.tags.append((float(c[0, 0]), float(c[0, 1]), "Close", "close"))
            S, _ = rt_screen(view, L)
            ov.lines.append((S[np.isfinite(S).all(axis=1)], "band"))
        elif self.chain is not None and self.chain in scr["nodes"] and (self._pointer is not None or self._snap):
            end = self._snap[2] if self._snap and self._snap[1] != self.chain else self._pointer
            if end is not None:
                S, _ = rt_screen(view, np.array([net.pos.get(self.chain, net.nodes[self.chain]["p"]), end]))
                if np.isfinite(S).all():
                    ov.lines.append((S, "band"))
                    n = max(1, int(round(np.linalg.norm(end - net.pos.get(self.chain, end)) / max(net.size, 1e-6))))
                    ov.tags.append((float(S[1, 0]), float(S[1, 1]), str(n), "spans"))
        snap = self._snap if pr is None or pr.get("mode") in ("node", "stroke") else None
        if snap and not (snap[0] == "node" and snap[1] == self.chain):
            S, _ = rt_screen(view, np.array([snap[2]]))
            if np.isfinite(S).all():
                x, y = float(S[0, 0]), float(S[0, 1])
                if self._closes(snap) and pr is None:
                    ov.rings.append((x, y, 13.0, "close"))       # the line's first point: it closes there
                    ov.tags.append((x, y, "Close", "close"))
                else:
                    ov.rings.append((x, y, 10.0))
                    if self.chain is not None or pr is not None:
                        ov.tags.append((x, y, "Connect", "snap"))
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
        if self.painting is not None:
            return False                          # (painting the mask: the mouse and the keys are Maya's)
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
        middle = ev.button() == QtCore.Qt.MiddleButton
        if self._mmb is not None:
            if t == E.MouseMove:
                self.mmb_drag(view, x, y)
            elif t == E.MouseButtonRelease and middle:
                self.mmb_release(view, x, y)
            return True
        if t == E.MouseButtonPress and middle and self._press is None and self.chain is None:
            if self.mmb_press(view, x, y, bool(mods & QtCore.Qt.ShiftModifier)):
                return True                       # (middle button on a point: its fillet)
            return False                          # (elsewhere: Maya's)
        if t == E.MouseMove:
            if self._press is not None:
                self.drag(view, x, y, bool(mods & QtCore.Qt.ShiftModifier))
                return True
            if ev.buttons() == QtCore.Qt.NoButton:
                self.hover(view, x, y, bool(mods & QtCore.Qt.ControlModifier) and bool(mods & QtCore.Qt.ShiftModifier))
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
QWidget#formePlace QLineEdit#slot { background: #0F1114; color: #F2F3F5; border: 1px solid #2A2E35;
    border-radius: 6px; padding: 4px 7px; font-size: 11px; }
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
        # the scan the tools work on: a mesh of the scene, picked (kept with the scene)
        slot = QtWidgets.QHBoxLayout()
        slot.setSpacing(6)
        lab = QtWidgets.QLabel("SCAN")
        lab.setObjectName("section")
        slot.addWidget(lab)
        self.slot = QtWidgets.QLineEdit()
        self.slot.setObjectName("slot")
        self.slot.setReadOnly(True)
        self.slot.setPlaceholderText("Select the scan mesh, then PICK")
        self.slot.setToolTip("The mesh the tools work on (Cube, Cylinder, Retopo...). Kept with the scene")
        slot.addWidget(self.slot, 1)
        pick = QtWidgets.QPushButton("PICK")
        pick.setObjectName("chip")
        pick.setToolTip("Load the selected mesh as the scan")
        pick.clicked.connect(self._pick_scan)
        slot.addWidget(pick)
        unpick = QtWidgets.QPushButton("\u2715")
        unpick.setObjectName("chip")
        unpick.setToolTip("Empty the slot (the tools then read Forme's imported scan, or every mesh shown)")
        unpick.clicked.connect(self._clear_scan_slot)
        slot.addWidget(unpick)
        outer.addLayout(slot)
        self._slot_cbs = []
        for ev in ("SceneOpened", "NewSceneOpened", "PostSceneRead"):
            try:
                self._slot_cbs.append(om.MEventMessage.addEventCallback(
                    ev, lambda *_: QtCore.QTimer.singleShot(0, self._slot_ui)))
            except Exception:
                pass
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
        self._slot_ui()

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
        self.tabs.addTab(self._retopo_page(), "RETOPO")

    # ---- the Retopo tab
    def _retopo_shape(self, button):
        kind = button.property("shape") or None
        self.retopo.linear = kind == "linear"
        self.retopo.guide = kind == "guide"
        self.retopo.shape = None if kind in ("linear", "guide") else kind
        if not self.rt_btn.isChecked():
            self.rt_btn.setChecked(True)
        if self.retopo.on:
            self.retopo.end_chain()
            self.retopo._say()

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
        # what one drag draws: curves (clicks and freehand), or a whole closed shape
        shapes = QtWidgets.QGridLayout()
        shapes.setSpacing(6)
        self.rt_shapes = QtWidgets.QButtonGroup(page)
        self.rt_shapes.setExclusive(True)
        for k, (label, kind, tip) in enumerate((("Curves", None, "Clicks: points and curves; drag: a freehand curve"),
                                                ("Circle", "circle", "Drag from the centre: a circle, four sides"),
                                                ("Rect", "rect", "Drag corner to corner: a rectangle"),
                                                ("Slot", "slot", "Drag corner to corner: a slot (round ends)"),
                                                ("Linear", "linear", "Linear points (squares): the curves between two "
                                                 "of them are straight lines, and so is the mesh (the scan is "
                                                 "not followed)"),
                                                ("Guide", "guide", "Guide curves (pink): drag inside a filled loop; its "
                                                 "rows follow the guide, the loop is not cut and the mesh stays on "
                                                 "the scan. Middle click / drag on a guide: its influence"))):
            c = QtWidgets.QPushButton(label)
            c.setObjectName("chip")
            c.setCheckable(True)
            c.setChecked(kind is None)
            c.setToolTip(tip)
            c.setProperty("shape", kind or "")
            self.rt_shapes.addButton(c, k)
            shapes.addWidget(c, k // 4, k % 4)              # (Linear under Curves, Guide beside it)
        self.rt_shapes.buttonClicked.connect(self._retopo_shape)
        lay.addLayout(shapes)
        self.rt_status = QtWidgets.QLabel("Curves drawn on the scan, their loops filled with quads")
        self.rt_status.setObjectName("status")
        self.rt_status.setWordWrap(True)
        lay.addWidget(self.rt_status)
        # the scan's mask: faces painted black are ignored (the net goes over them as if the scan were smooth)
        mask = QtWidgets.QHBoxLayout()
        mask.setSpacing(6)
        mask.addWidget(QtWidgets.QLabel("Mask"))
        self.rt_mask = QtWidgets.QButtonGroup(page)
        self.rt_mask.setExclusive(False)
        for label, mode, tip in (("Paint", "paint", "Paint the scan's faces black: the net ignores them (a screw, "
                                                    "a dent: the mesh goes over as if the scan were smooth there)"),
                                 ("Erase", "erase", "Paint black faces back to the scan")):
            c = QtWidgets.QPushButton(label)
            c.setObjectName("chip")
            c.setCheckable(True)
            c.setToolTip(tip)
            c.setProperty("mode", mode)
            self.rt_mask.addButton(c)
            mask.addWidget(c)
        self.rt_mask.buttonToggled.connect(self._retopo_mask)
        c = QtWidgets.QPushButton("Clear mask")
        c.setObjectName("chip")
        c.setToolTip("Every black face of the scan back to the scan")
        c.clicked.connect(lambda *_: self._retopo_do(self.retopo.clear_mask))
        mask.addWidget(c)
        lay.addLayout(mask)
        lay.addWidget(self._line())
        self.rt_plane = QtWidgets.QCheckBox("Plane constraint")
        self.rt_plane.setToolTip("A curve stays on the plane read on the scan under it: flat faces stay flat, "
                                 "and the curve between two planes is the line where they meet")
        lay.addWidget(self.rt_plane)
        form = QtWidgets.QGridLayout()
        form.setVerticalSpacing(6)
        self.rt_size = self._spin(1.0, 0.1, 20.0, 0.25)
        self.rt_size.setToolTip("Density of the quads: 1 = low, whatever the scene's scale (a quad's side is the "
                                "scan's size / %d); 2 = twice as many along a curve. New curves follow it" %
                                int(RT_DENSITY_SPANS))
        self.rt_reach = self._spin(RT_PLANE_REACH, 0.5, 100.0, 0.5)
        self.rt_world = self._spin(RT_PLANE_WORLD, 0.0, 45.0, 0.5)
        for r, (text, wd) in enumerate((("Density", self.rt_size),
                                        ("Plane: read round the click (mm)", self.rt_reach),
                                        ("Plane: square to the world under (\u00b0)", self.rt_world))):
            form.addWidget(QtWidgets.QLabel(text), r, 0)
            form.addWidget(wd, r, 1)
        lay.addLayout(form)
        for wd in (self.rt_size, self.rt_reach, self.rt_world):
            wd.valueChanged.connect(self._retopo_settings)
        self.rt_size.valueChanged.connect(self._retopo_density)
        # how the loops fill: Forme's grid, or PLASMA's Fill (WZX Retopo's, when it is installed)
        fill_row = QtWidgets.QHBoxLayout()
        fill_row.addWidget(QtWidgets.QLabel("Fill"))
        self.rt_fill = QtWidgets.QComboBox()
        self.rt_fill.addItem("Grid (Forme, 4 corners)", "grid")
        self.rt_fill.addItem("PLASMA Fill (WZX Retopo)", "plasma")
        self.rt_fill.setToolTip("Grid: a Coons grid between the loop's four sharpest corners (facing sides "
                                "with as many spans). PLASMA Fill: the Fill of PLASMA / WZX Retopo, any shape, "
                                "the border points kept (an even count round the loop)")
        if rt_plasma() is None:
            self.rt_fill.model().item(1).setEnabled(False)
            self.rt_fill.setItemText(1, "PLASMA Fill (plasma_dessin not found)")
        try:
            want = cmds.optionVar(q=RT_FILL_VAR) if cmds.optionVar(exists=RT_FILL_VAR) else "grid"
        except Exception:
            want = "grid"
        if want == "plasma" and rt_plasma() is not None:
            self.rt_fill.setCurrentIndex(1)
        RtNet.fill = self.rt_fill.currentData() or "grid"
        self.rt_fill.currentIndexChanged.connect(self._retopo_fill)
        fill_row.addWidget(self.rt_fill, 1)
        lay.addLayout(fill_row)
        self.rt_follow = QtWidgets.QCheckBox("Follow Scan Tension")
        self.rt_follow.setToolTip("Loops of linear curves (squares): on, the fill inside lies on the scan (the curves "
                                  "stay straight); off, it stays stretched between the curves")
        try:
            on = bool(cmds.optionVar(q=RT_FOLLOW_VAR)) if cmds.optionVar(exists=RT_FOLLOW_VAR) else True
        except Exception:
            on = True
        self.rt_follow.setChecked(on)
        RtNet.follow = on
        self.rt_follow.toggled.connect(self._retopo_follow)
        lay.addWidget(self.rt_follow)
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
                                "Ctrl+click a point or a curve: delete it.\n"
                                "Drag a point onto a point or a curve: it snaps (ring), connects.\n"
                                "Enter, right click or a double click: end the line.\n"
                                "Drag back to where a curve started: Close (a loop).\n"
                                "Circle / Rect / Slot: one drag draws the whole shape.\n"
                                "Linear: square points, straight curves (the scan not followed).\n"
                                "Shift+click a point: linear / curve point; on a curve: add a point.\n"
                                "Middle click a point: fillet point; middle drag: its radius.\n"
                                "Shift+middle click / drag on it: its segments (dots).\n"
                                "Guide: drag inside a filled loop, a pink guide its rows follow\n"
                                "(the loop is not cut). Middle click / drag on it: its influence.\n"
                                "Ctrl+Shift held over a grid: the knife loop shown (dashed green);\n"
                                "click: cut it (straight linear curves, on through the grids).\n"
                                "Middle click a curve inside the net (not on its border):\n"
                                "bevel edge, its ends rounded, thin yellow links between the arcs;\n"
                                "middle drag: radius; Shift: segments; click again: off.\n"
                                "Mask Paint: faces painted black are ignored (as if smooth).\n"
                                "A closed loop fills with quads (its four sharpest corners).\n"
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

    def _retopo_mask(self, button, on):
        mode = button.property("mode")
        if on:
            for b in self.rt_mask.buttons():
                if b is not button and b.isChecked():
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
            if not self.rt_btn.isChecked():
                self.rt_btn.setChecked(True)
            self.retopo.paint_mask(None)
            self.retopo.paint_mask(mode)
        elif self.retopo.painting == mode:
            self.retopo.paint_mask(None)
            self.retopo._say()

    def _retopo_density(self, *_):
        """The net's curves take the new density at once (one undo step)."""
        t = self.retopo
        if t.on:
            t.respan()

    def _retopo_fill(self, *_):
        RtNet.fill = self.rt_fill.currentData() or "grid"
        try:
            cmds.optionVar(stringValue=(RT_FILL_VAR, RtNet.fill))
        except Exception:
            pass
        t = self.retopo
        if t.on and t.surf is not None:
            t.net.settle(t.surf)
            t._commit()

    def _retopo_follow(self, on):
        RtNet.follow = bool(on)
        try:
            cmds.optionVar(intValue=(RT_FOLLOW_VAR, int(bool(on))))
        except Exception:
            pass
        t = self.retopo
        if t.on and t.surf is not None:
            t.net.settle(t.surf)
            t._commit()

    def _retopo_settings(self, *_):
        t = self.retopo
        t.set_density(self.rt_size.value())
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
            for b in self.rt_mask.buttons():
                b.blockSignals(True)
                b.setChecked(False)
                b.blockSignals(False)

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

    def _slot_ui(self):
        try:
            root = scan_slot()
        except Exception:
            root = None
        self.slot.setText(root.split("|")[-1] if root else "")
        self.slot.setToolTip(root or "The mesh the tools work on (Cube, Cylinder, Retopo...). Kept with the scene")

    def _scan_changed(self):
        """The tools read the scan again (the Retopo's net stays)."""
        self.tool.refresh_meshes()
        self._slot_ui()
        if hasattr(self, "scan_chips"):
            self._scan_ui()                       # (the PLACE scan options act on the picked scan)
        if self.retopo.on:
            self.retopo._read_scene(net=False)
            self.retopo._commit(save=False)

    def _pick_scan(self, *_):
        got = pick_scan()
        if got is None:
            self._status("Select the scan mesh first")
            self.rt_status.setText("Select the scan mesh first")
            return
        self._scan_changed()
        text = "Scan: %s" % got.split("|")[-1]
        self._status(text)
        self.rt_status.setText(text)

    def _clear_scan_slot(self, *_):
        clear_scan_slot()
        self._scan_changed()

    def _scan_ui(self):
        st = scan_state()
        for k, b in self.scan_chips.items():
            b.setEnabled(st is not None)
        self.scan_chips["remove"].setEnabled(scan_exists())   # (a mesh picked in the slot is never deleted)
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
            pick_scan([got])
            n = cmds.polyEvaluate(got, face=True)
            src = cmds.getAttr(got + ".formeScan") if cmds.attributeQuery("formeScan", node=got, exists=True) else ""
            self._status("%s \u00b7 %s faces (\u2715 removes it)" % (os.path.basename(src) or "Scan",
                                                                 n if isinstance(n, int) else "?"))
        self._scan_changed()
        self._scan_ui()

    def _scan_chip(self, key, on):
        scan_set(**{key: on})
        self.tool.refresh_meshes()
        self._scan_ui()

    def _remove_scan(self):
        remove_scan()
        self.tool.refresh_meshes()
        self._scan_ui()
        self._slot_ui()
        self._status("Scan removed")

    def _orange(self):
        got = orange_shader()
        self._status("Orange on %d mesh(es)" % len(got) if got else "Select meshes (or faces) first")

    def _stopped(self):
        for b in self.buttons.values():
            b.setChecked(False)
        self.status.setText("Pick a tool")

    def closeEvent(self, ev):
        for cb in self._slot_cbs:
            try:
                om.MMessage.removeCallback(cb)
            except Exception:
                pass
        self._slot_cbs = []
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
        _window.tabs.setCurrentIndex(1)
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
            _shot_maya(os.path.join(out_dir, name + ".png"))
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
    bV, bF = test_box()
    pts = om.MPointArray([om.MPoint(*[float(c) / MM for c in p]) for p in bV])
    tr = om.MFnMesh().create(pts, [3] * len(bF), [int(i) for i in bF.reshape(-1)])
    box = cmds.rename(om.MFnDagNode(tr).fullPathName(), "RtBox")
    cmds.sets(box, edit=True, forceElement="initialShadingGroup")
    # another mesh in the scene, away from the box: the scan slot says which one is the scan
    decoy = cmds.polyCube(name="Decoy", width=2.0, height=2.0, depth=2.0)[0]
    cmds.move(20.0, 0.0, 0.0, decoy)
    cmds.select(clear=True)
    cmds.viewFit(box)
    cmds.refresh(force=True)
    w = show("retopo")
    w.move(_maya_window().mapToGlobal(QtCore.QPoint(60, 160)))
    QtWidgets.QApplication.processEvents()
    rt = w.retopo
    view = active_view()
    at = lambda x, y, z: view.project(om.MPoint(x / MM, y / MM, z / MM))
    mesh = "|" + RT_GROUP + "|" + RT_MESH
    both = len(rt.targets)
    cmds.select(box + ".f[0:3]")                   # (faces count for their object)
    w._pick_scan()
    cmds.select(clear=True)
    step("retopo: the tab opens with the tool on; the box picked in the SCAN slot is the only mesh drawn on",
         rt.on and w.tabs.currentIndex() == 1 and both == 2 and len(rt.targets) == 1
         and list(rt.targets)[0].startswith("|RtBox|") and w.slot.text() == "RtBox"
         and scan_slot() == "|RtBox" and rt.surf is not None, before=both, targets=sorted(rt.targets),
         slot=w.slot.text())
    # the PLACE scan options act on the mesh picked in the slot
    w._scan_chip("ghost", True)
    g_on = scan_state()
    w._scan_chip("locked", True)
    l_on = scan_state()
    w._scan_chip("ghost", False)
    w._scan_chip("locked", False)
    step("retopo: the PLACE scan options (ghost, locked) act on the picked scan", g_on is not None and g_on[1]
         and l_on is not None and l_on[2] and scan_state() == (True, False, False)
         and w.scan_chips["ghost"].isEnabled() and not w.scan_chips["remove"].isEnabled(),
         ghost=g_on, locked=l_on, after=scan_state())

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

    # 1b. Ctrl + click on a corner: it goes (the loop open, said in the status), undone
    px = at(12, 20, 7)
    rt.hover(view, *px)
    rt.press(view, *px, False, True)
    rt.release(view, *px)
    gone = len(rt.net.nodes)
    said = w.rt_status.text()
    tri = rt.counts()[0] == 1 and rt.counts()[2] == 0 and bool(rt.net.patches) and bool(rt.net.patches[0].get("tri"))
    rt.undo()
    step("retopo: Ctrl + click on a point deletes it: a triangle left, filled (undo brings it back)", gone == 3
         and tri and len(rt.net.nodes) == 4 and rt.counts()[1] == quads, nodes=gone, status=said, triangle=tri)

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

    # 3c. a point dragged onto a curve: caught (a ring), connected there (a T); onto a point: merged
    depth = len(rt._undo)
    for c in ((2, 20, 11), (2, 20, 9.4)):
        click(*c)
    rt.key("enter", view)
    a, b = at(2, 20, 9.4), at(2.3, 20, 7.4)
    rt.hover(view, *a)
    rt.press(view, *a)
    for t in (0.3, 0.6, 1.0):
        rt.drag(view, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    ring = len(rt.overlay.rings)
    rt.release(view, *b)
    tee = [i for i in rt.net.nodes if len(rt.net.edges_at(i)) == 3]
    on = [float(v) for v in rt.net.where(tee[0])] if len(tee) == 1 else None
    step("retopo: a point dragged onto a curve connects to it (T)", ring == 1 and len(tee) == 1
         and abs(on[2] - 7.0) < 0.05 and len(rt.net.edges) == 6 and rt.counts()[0] == 1, ring=ring, tee=on,
         edges=len(rt.net.edges))
    shot("rt-3c-snap")
    connected = len(rt._undo)
    rt.undo()
    joined_back = len(rt.net.edges) == 5 and not [i for i in rt.net.nodes if len(rt.net.edges_at(i)) == 3]
    while len(rt._undo) > depth:
        rt.undo()                                 # (and the free curve's own steps)
    step("retopo: the connection undone in one step, then the free curve",
         joined_back and connected - depth >= 3 and len(rt.net.edges) == 4 and len(rt.net.nodes) == 4
         and rt.counts()[1] == quads, steps=connected - depth,
         edges=len(rt.net.edges), nodes=len(rt.net.nodes))

    # 3d. the camera turned (as Alt + drag does): the net follows at each frame, drawn light while it
    # moves (no ray on the scan), whole once still
    rt._draw(view)
    rays = [0]
    raycast = rt.pl._raycast

    def counted(*a_, **k_):
        rays[0] += 1
        return raycast(*a_, **k_)
    rt.pl._raycast = counted
    rx = cmds.getAttr("persp.rotateY")
    moved, light, slow = 0, 0, 0.0
    for k in range(1, 9):
        cmds.setAttr("persp.rotateY", rx + 2.0 * k)
        t0 = time.time()
        cmds.refresh(force=True)
        slow = max(slow, time.time() - t0)
        moved += rt._moving > 0
        light += bool(getattr(rt, "_drawn_light", False))
    during = rays[0]
    t0 = time.time()
    while time.time() - t0 < 4 * RT_STILL:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)
    whole = rt._moving == 0.0 and not rt._drawn_light and any(kind == "grid" for _, kind in rt.overlay.fills)
    rt.pl._raycast = raycast
    cmds.setAttr("persp.rotateY", rx)
    cmds.refresh(force=True)
    step("retopo: the camera turned: the net follows light, then whole", moved >= 6 and light >= 6
         and during == 0 and whole, frames_moving=moved, frames_light=light, rays_while_moving=during,
         whole_after=whole, slowest_frame_ms=round(1000 * slow, 1))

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

    # 5b. Linear mode (squares, straight curves off the scan), Shift + click, middle click (fillet), the mask
    w.tabs.setCurrentIndex(1)
    w.rt_btn.setChecked(True)
    QtWidgets.QApplication.processEvents()
    view = active_view()
    w._retopo_do(rt.clear)
    w.rt_plane.setChecked(False)
    lin_chip = [b for b in w.rt_shapes.buttons() if b.property("shape") == "linear"][0]
    lin_chip.click()
    for c in ((-12, 20, -7), (12, 20, -7), (12, 20, 7), (-12, 20, 7), (-12, 20, -7)):
        click(*c)
    lines = [c["line"] for c in rt.net.curves.values()]
    dev = max(float(np.max(np.linalg.norm(np.cross(L - L[0], (L[-1] - L[0]) / np.linalg.norm(L[-1] - L[0])),
                                          axis=1))) for L in lines) if lines else 1.0
    rt._draw(view)
    squares = sum(1 for k in rt.overlay.knots if len(k) > 3 and k[3] == "sq")
    step("retopo: Linear mode: square points, straight curves, one grid", rt.linear and len(rt.net.nodes) == 4
         and all(N.get("lin") for N in rt.net.nodes.values()) and dev < 1e-6 and squares == 4
         and rt.counts()[0] == 1, dev=dev, squares=squares, q=rt.counts())
    shot("rt-6-linear")
    [b for b in w.rt_shapes.buttons() if b.property("shape") == ""][0].click()
    i0 = [i for i, N in rt.net.nodes.items() if N["p"][0] > 0 and N["p"][2] > 0][0]
    px = at(*rt.net.pos[i0])
    rt.hover(view, *px)
    rt.press(view, *px, True, False)
    rt.release(view, *px, True)
    step("retopo: Shift + click a point: back to a curve point (and the line not started)",
         not rt.linear and not rt.net.nodes[i0]["lin"] and rt.chain is None and len(rt.net.nodes) == 4)
    j0 = [i for i, N in rt.net.nodes.items() if N["p"][0] < 0 and N["p"][2] < 0][0]
    pj = at(*rt.net.pos[j0])
    rt.hover(view, *pj)
    took = rt.mmb_press(view, *pj)
    rt.mmb_release(view, *pj)
    r = rt.net.nodes[j0].get("r", 0.0)
    gap = min(float(np.min(np.linalg.norm(rt.net.curves[e]["line"] - rt.net.pos[j0], axis=1)))
              for e in rt.net.edges_at(j0))
    step("retopo: middle click a point: fillet point, the corner rounded", took and r > 0.5 and gap > 0.2 * r
         and rt.counts()[0] == 1 and rt.counts()[2] == 0, r=r, gap=gap, q=rt.counts())
    rt.mmb_press(view, *pj, True)
    rt.mmb_release(view, *pj)
    D = rt.net.fillet_dots.get(j0)
    V_, _q = rt.net.mesh()
    in_mesh = D is not None and all(float(np.min(np.linalg.norm(V_ - d, axis=1))) < 1e-6 for d in D)
    step("retopo: Shift + middle click: one fillet segment more, its points in the mesh",
         rt.net.nodes[j0].get("fs") == RT_FILLET_SEGS + 1 and D is not None and len(D) == RT_FILLET_SEGS + 2
         and in_mesh and rt.counts()[0] == 1 and rt.counts()[2] == 0, fs=rt.net.nodes[j0].get("fs"),
         dots=None if D is None else len(D), q=rt.counts())
    ne = len(rt.net.edges)
    pa = at(0.0, 20.0, 7.0)
    rt.hover(view, *pa)
    rt.press(view, *pa, True, False)
    rt.release(view, *pa, True)
    step("retopo: Shift + click on a curve: a point added", len(rt.net.edges) == ne + 1 and rt.chain is None
         and rt.counts()[0] == 1, edges=len(rt.net.edges), q=rt.counts())
    shot("rt-7-fillet")
    # a guide: drawn across the loop in Guide mode, the grid's rows follow it, the loop is not cut
    [b for b in w.rt_shapes.buttons() if b.property("shape") == "guide"][0].click()
    grid0 = rt.net.patches[0]["grid"].copy() if rt.net.patches and rt.net.patches[0].get("grid") is not None else None
    nn, ne = len(rt.net.nodes), len(rt.net.edges)
    gp = [at(x_, 20.0, 2.5 * math.sin(x_ / 10.0 * math.pi)) for x_ in np.linspace(-9.0, 9.0, 19)]
    rt.hover(view, *gp[0])
    rt.press(view, *gp[0])
    for q in gp[1:]:
        rt.drag(view, *q)
    rt.release(view, *gp[-1])
    g = list(rt.net.guides)[0] if rt.net.guides else None
    X_ = rt.net.patches[0].get("grid") if rt.net.patches else None
    moved = grid0 is not None and X_ is not None and X_.shape == grid0.shape and not np.allclose(X_, grid0)
    step("retopo: Guide: a drag across the loop, its rows follow it, nothing cut", rt.guide and g is not None
         and g in rt.net.guide_rows and moved and len(rt.net.nodes) == nn and len(rt.net.edges) == ne
         and rt.counts()[0] == 1, guides=len(rt.net.guides), q=rt.counts())
    shot("rt-7b-guide")
    gm = gp[9]
    rt.hover(view, *gm)
    took = rt.mmb_press(view, *gm)
    rt.mmb_release(view, *gm)
    step("retopo: middle click on the guide: 50 %", took and g in rt.net.guides
         and abs(rt.net.guides[g]["w"] - 0.5) < 1e-9, w=rt.net.guides.get(g, {}).get("w"))
    rt.hover(view, *gm)
    rt.press(view, *gm, False, True)
    rt.release(view, *gm)
    X_ = rt.net.patches[0].get("grid") if rt.net.patches else None
    step("retopo: Ctrl+click on the guide: deleted, the grid as before", not rt.net.guides and X_ is not None
         and grid0 is not None and np.allclose(X_, grid0))
    [b for b in w.rt_shapes.buttons() if b.property("shape") == ""][0].click()
    # a knife loop (Ctrl + Shift + click in the grid) and a bevel edge on it (middle click), then both undone
    nq, ne = rt.counts(), len(rt.net.edges)
    e_before = set(rt.net.edges)
    kp = at(-4.0, 20.0, 1.3)
    rt.hover(view, *kp, knife=True)
    step("retopo: Ctrl+Shift held over the grid: the knife loop shown", bool(rt._knife), lines=len(rt._knife))
    rt.press(view, *kp, True, True)
    rt.release(view, *kp, True)
    new_e = [e_ for e_ in rt.net.edges if e_ not in e_before and rt.net.is_lin(e_)
             and all(rt.net._edge_uses().get(e_, 0) >= 2 for _ in [0])]
    step("retopo: Ctrl+Shift+click: knife loop, the grid cut in two, a row more, linear", len(new_e) >= 1
         and rt.counts()[0] >= 2 and rt.counts()[1] > nq[1] and not rt._knife, q=rt.counts(), q0=nq, made=len(new_e))
    shot("rt-7c-knife")
    if new_e:
        L_ = rt.net.curves[new_e[0]]["line"]
        bm = at(*L_[len(L_) // 2])
        rt.hover(view, *bm)
        took = rt.mmb_press(view, *bm)
        rt.mmb_release(view, *bm)
        ends = rt.net.bevel_ends(new_e[0])
        bevelled = took and rt.net.edges[new_e[0]].get("bv", 0) > 0 and len(ends) == 2 \
            and all(rt.net.nodes[i].get("r") for i in ends) and len(rt.net.bevel_rows()) >= 2
        step("retopo: middle click on a curve: bevel edge, its ends rounded, two yellow links", bevelled,
             bv=rt.net.edges[new_e[0]].get("bv"), ends=len(ends), rows=len(rt.net.bevel_rows()))
        shot("rt-7d-bevel")
        rt.undo()
    # a border curve: no bevel
    bd = [e_ for e_ in rt.net.edges if rt.net._edge_uses().get(e_, 0) < 2]
    if bd:
        L_ = rt.net.curves[bd[0]]["line"]
        bm = at(*L_[len(L_) // 2])
        rt.hover(view, *bm)
        before_ = rt.net.dump()
        rt.mmb_press(view, *bm)
        rt.mmb_release(view, *bm)
        step("retopo: middle click on a border curve: no bevel, nothing changed", rt.net.dump() == before_)
    rt.undo()
    step("retopo: undo knife and bevel: as before", rt.counts() == nq and len(rt.net.edges) == ne, q=rt.counts(), q0=nq)
    # the mask: faces under the middle of the loop painted (as the Paint Selection tool would select them)
    fn = rt.surf.items[0][2]
    shape = fn.fullPathName()
    pts = np.array([(q.x, q.y, q.z) for q in fn.getPoints(om.MSpace.kWorld)]) * MM
    cnt, ids = fn.getVertices()
    cnt, ids = np.array(cnt), np.array(ids)
    start = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    cen = np.array([pts[ids[a_:a_ + c_]].mean(axis=0) for a_, c_ in zip(start, cnt)])
    pick = np.where((np.hypot(cen[:, 0], cen[:, 2]) < 4.0) & (cen[:, 1] > 19.9))[0]
    w.rt_mask.buttons()[0].setChecked(True)
    QtWidgets.QApplication.processEvents()
    ctx = cmds.currentCtx()
    hidden = not cmds.getAttr("|" + RT_GROUP + ".visibility") and not rt.overlay.isVisible()
    cmds.select(["%s.f[%d]" % (shape, int(f)) for f in pick], replace=True)
    rt._mask_take()
    rt._mask_refresh()
    masked = rt.surf.any_mask() and int(sum(m.sum() for m in rt.surf.masks if m is not None)) == len(pick)
    black = len(cmds.ls(cmds.sets(RT_MASK_SG, q=True) or [], flatten=True)) == len(pick)
    step("retopo: Mask Paint: Maya's paint selection on the scan, painted faces black and read as masked",
         ctx == "artSelectContext" and len(pick) > 0 and masked and black and not cmds.ls(sl=True)
         and rt.counts()[0] == 1 and hidden, ctx=ctx, faces=int(len(pick)), masked=masked, black=black,
         net_hidden=hidden)
    shot("rt-8-mask")
    w.rt_mask.buttons()[0].setChecked(False)
    QtWidgets.QApplication.processEvents()
    back = rt.painting is None and rt.on and cmds.currentCtx() != "artSelectContext" \
        and bool(cmds.getAttr("|" + RT_GROUP + ".visibility"))
    w._retopo_do(rt.clear_mask)
    step("retopo: Paint off: back to the net; Clear mask: no face masked", back
         and not rt.surf.any_mask() and not cmds.sets(RT_MASK_SG, q=True), ctx=cmds.currentCtx())

    w._retopo_do(rt.clear)
    w.rt_btn.setChecked(False)
    cmds.select(clear=True)
    w.tabs.setCurrentIndex(0)


def _shot_maya(path):
    """Maya's window drawn by itself (never a grab of the screen: another
    window in front would be pictured instead), the viewport read from its
    own colour buffer (Viewport 2.0 is not in a widget grab) and the tool's
    overlay drawn over it."""
    win = _maya_window()
    pix = win.grab()
    try:
        v = omui.M3dView.active3dView()
        img = om.MImage()
        v.readColorBuffer(img, True)
        w_, h_ = img.getSize()
        tmp = path + ".vp.png"
        img.writeToFile(tmp, "png")
        vp = QtGui.QImage(tmp)
        os.remove(tmp)
        widget = wrapInstance(int(v.widget()), QtWidgets.QWidget)
        at_ = widget.mapTo(win, QtCore.QPoint(0, 0))
        qp = QtGui.QPainter(pix)
        qp.drawImage(QtCore.QRect(at_, widget.size()), vp)
        for ov in win.findChildren(Overlay):
            if ov.isVisible():
                qp.drawPixmap(ov.mapTo(win, QtCore.QPoint(0, 0)), ov.grab())
        qp.end()
    except Exception:
        traceback.print_exc()
    pix.save(path)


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
            _shot_maya(os.path.join(out_dir, name + ".png"))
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


def selftest_retopo_scan(out_dir, obj, quit_after=False):
    """The Retopo tab on a real scan (an OBJ, imported as a plain mesh of a
    new scene, then picked in the SCAN slot): a loop of four curves drawn
    round the middle of the view, a free curve snapped onto it, the pointer
    moved over the net and the camera turned, each timed (ms). Writes
    selftest-retopo-scan.json and rs-*.png in `out_dir`."""
    log = {"version": VERSION, "maya": cmds.about(version=True), "obj": obj, "steps": [], "ok": True}

    def step(name, ok, **info):
        log["steps"].append(dict(name=name, ok=bool(ok), **info))
        log["ok"] = log["ok"] and bool(ok)

    def shot(name):
        cmds.refresh(force=True)
        QtWidgets.QApplication.processEvents()
        try:
            _shot_maya(os.path.join(out_dir, name + ".png"))
        except Exception as e:
            log.setdefault("shot_errors", []).append(str(e))

    ms = lambda t0: round(1000.0 * (time.time() - t0), 1)
    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        cmds.file(new=True, force=True)
        cmds.loadPlugin("objExport", quiet=True)
        before = set(cmds.ls(assemblies=True, long=True))
        t0 = time.time()
        cmds.file(obj, i=True, type="OBJ", ignoreVersion=True, options="mo=0")
        top = [n for n in cmds.ls(assemblies=True, long=True) if n not in before]
        meshes = [n for n in top if cmds.listRelatives(n, allDescendents=True, type="mesh")]
        faces = sum(cmds.polyEvaluate(m, face=True) for m in meshes) if meshes else 0
        step("scan: the OBJ imported", bool(meshes), meshes=meshes, faces=faces, import_ms=ms(t0))
        cmds.select(meshes[0])
        cmds.viewFit("persp", meshes[0], fitFactor=0.9)
        cmds.select(clear=True)
        cmds.refresh(force=True)
        w = show("retopo")
        w.move(_maya_window().mapToGlobal(QtCore.QPoint(60, 160)))
        QtWidgets.QApplication.processEvents()
        rt = w.retopo
        cmds.select(meshes[0])
        t0 = time.time()
        w._pick_scan()
        pick_ms = ms(t0)
        cmds.select(clear=True)
        step("scan: picked in the SCAN slot, the tool draws on it", rt.on and len(rt.targets) >= 1
             and w.slot.text() == meshes[0].split("|")[-1], slot=w.slot.text(), targets=sorted(rt.targets),
             pick_ms=pick_ms)
        view = active_view()
        rays = [0]
        raycast = rt.pl._raycast

        def counted(*a_, **k_):
            rays[0] += 1
            return raycast(*a_, **k_)
        rt.pl._raycast = counted
        W, H = view.view.portWidth(), view.view.portHeight()
        cx, cy = W * 0.5, H * 0.5
        # warm up (the first ray builds Maya's grid on the scan)
        t0 = time.time()
        first = rt._hit(view, cx, cy)
        warm = ms(t0)

        def on_scan(x, y):
            # the nearest pixel round (x, y) that is on the scan, facing the eye
            for r in (0, 8, 16, 32):
                for dx, dy in ((0, 0), (r, 0), (-r, 0), (0, r), (0, -r)):
                    h = rt._hit(view, x + dx, y + dy)
                    if h is not None:
                        return x + dx, y + dy
            return None
        d = min(W, H) * 0.12
        corners = [on_scan(cx + sx * d, cy + sy * d) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        step("scan: four corners found on the scan round the view's middle", first is not None
             and all(c is not None for c in corners), corners=corners, first_ray_ms=warm)
        times = []
        for c in corners + corners[:1]:
            t0 = time.time()
            rt.hover(view, *c)
            rt.press(view, *c)
            rt.release(view, *c)
            times.append(ms(t0))
        g, q, bad = rt.counts()
        step("scan: a loop of four clicked curves fills with quads", len(rt.net.edges) == 4 and g == 1 and q > 0,
             edges=len(rt.net.edges), grids=g, quads=q, bad=bad, click_ms=times)
        shot("rs-1-grid")
        # a free curve above the loop, its end dragged onto the loop's upper side: a T
        a0 = on_scan(cx, cy + d * 1.9)
        a1 = on_scan(cx, cy + d * 1.35)
        n_e = len(rt.net.edges)
        if a0 and a1:
            for c in (a0, a1):
                rt.hover(view, *c)
                rt.press(view, *c)
                rt.release(view, *c)
            rt.key("enter", view)
            # onto the loop's upper side (corners 2 and 3, the port's y going up), where it is on screen
            ends = [min(rt.net.nodes, key=lambda i: math.hypot(*np.subtract(view.project(om.MPoint(
                *(rt.net.where(i) / MM))), c))) for c in (corners[2], corners[3])]
            up = rt.net.find_edge(*ends)
            line = rt.net.curves[up]["line"] if up in rt.net.curves else None
            b = view.project(om.MPoint(*(line[len(line) // 2] / MM))) if line is not None else \
                (cx + 6, (corners[2][1] + corners[3][1]) * 0.5)
            b = (b[0] + 4.0, b[1] - 4.0)              # (let go a little beside it: the catch puts it on)
            t0 = time.time()
            rt.hover(view, *a1)
            rt.press(view, *a1)
            for t in (0.25, 0.5, 0.75, 1.0):
                rt.drag(view, a1[0] + (b[0] - a1[0]) * t, a1[1] + (b[1] - a1[1]) * t)
            ring = len(rt.overlay.rings)
            rt.release(view, *b)
            tee = [i for i in rt.net.nodes if len(rt.net.edges_at(i)) == 3]
            step("scan: a free end dragged onto a curve connects to it (T)", ring == 1 and len(tee) == 1
                 and len(rt.net.edges) == n_e + 2, ring=ring, tee=len(tee), edges=len(rt.net.edges),
                 drag_ms=ms(t0), start=a1, target=b, side_found=line is not None, scale=view.scale)
        else:
            step("scan: a free end dragged onto a curve connects to it (T)", False, a0=a0, a1=a1)
        shot("rs-2-snap")
        # the pointer moved over the view (each move: a ray, the net drawn, nothing of the scan asked again)
        hov = []
        rays[0] = 0
        for k in range(30):
            x = cx + d * 1.6 * math.cos(k * 0.21)
            y = cy + d * 1.6 * math.sin(k * 0.21)
            t0 = time.time()
            rt.hover(view, x, y)
            hov.append(ms(t0))
        step("scan: the pointer moved over the net (30 moves)", max(hov) < 150.0 and rays[0] <= 60,
             mean_ms=round(sum(hov) / len(hov), 1), max_ms=max(hov), rays=rays[0], nodes=len(rt.net.nodes))
        # the camera turned round the scan
        rt._draw(view)
        rays[0] = 0
        bb = cmds.exactWorldBoundingBox(meshes[0])
        mid = [(bb[i] + bb[i + 3]) * 0.5 for i in range(3)]
        frames, moved, light = [], 0, 0
        for k in range(1, 25):
            # round the scan, as Alt + drag tumbles
            cmds.rotate(0, 1.5, 0, "persp", relative=True, worldSpace=True, pivot=mid)
            t0 = time.time()
            cmds.refresh(force=True)
            frames.append(ms(t0))
            moved += rt._moving > 0
            light += bool(getattr(rt, "_drawn_light", False))
        during = rays[0]
        shot("rs-3-turning")
        t0 = time.time()
        while time.time() - t0 < 4 * RT_STILL:
            QtWidgets.QApplication.processEvents()
            time.sleep(0.01)
        whole = rt._moving == 0.0
        t0 = time.time()
        rt._draw(view)
        full = ms(t0)
        step("scan: the camera turned round the scan (24 frames of 1.5 degrees): the net follows light, then whole", moved >= 20 and light >= 20
             and during == 0 and whole, frames_moving=moved, frames_light=light, rays_while_moving=during,
             frame_ms_max=max(frames), frame_ms_mean=round(sum(frames) / len(frames), 1), full_draw_ms=full)
        shot("rs-4-still")
        rt.pl._raycast = raycast
        rt.stop()
    except Exception:
        log["ok"] = False
        log["error"] = traceback.format_exc()
    try:
        with open(os.path.join(out_dir, "selftest-retopo-scan.json"), "w") as f:
            json.dump(log, f, indent=1, default=str)
    except Exception:
        traceback.print_exc()
    if quit_after:
        cmds.evalDeferred("import maya.cmds as c; c.quit(force=True)")
    return log


def selftest_retopo_net(out_dir, obj, net_json, quit_after=False, plasma_path=None):
    """A net kept by the Retopo tab (its JSON text, in a file) replayed on its
    scan (an OBJ, imported in a new scene, picked in the SCAN slot), seen
    from the front: every closed loop a grid, or what keeps it from filling.
    Then Circle, Rect and Slot drawn by one drag each above the net, and a
    freehand round let go near its start (Close); then the same net filled by
    PLASMA's Fill (`plasma_path`: the folder holding plasma_dessin). Writes
    selftest-retopo-net.json and rn-*.png in `out_dir`."""
    log = {"version": VERSION, "maya": cmds.about(version=True), "obj": obj, "net": net_json,
           "steps": [], "ok": True}

    def step(name, ok, **info):
        log["steps"].append(dict(name=name, ok=bool(ok), **info))
        log["ok"] = log["ok"] and bool(ok)

    def shot(name):
        cmds.refresh(force=True)
        QtWidgets.QApplication.processEvents()
        try:
            _shot_maya(os.path.join(out_dir, name + ".png"))
        except Exception as e:
            log.setdefault("shot_errors", []).append(str(e))

    try:
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        with open(net_json) as f:
            text = f.read()
        cmds.file(new=True, force=True)
        import_scan(obj)                          # (as the PLACE tab's Import Scan does)
        meshes = ["|" + SCAN_GROUP] if cmds.objExists("|" + SCAN_GROUP) else []
        step("net: the scan imported", bool(meshes), meshes=meshes,
             bbox=cmds.exactWorldBoundingBox(meshes[0]) if meshes else None)
        # the camera in front of the net (along +Z, as it was drawn)
        P = np.array([n["p"] for n in json.loads(text)["nodes"].values()], float)
        lo, hi = P.min(axis=0), P.max(axis=0)
        mid = 0.5 * (lo + hi)
        span = float(max(hi[0] - lo[0], hi[1] - lo[1])) * 1.6
        cmds.setAttr("persp.rotate", 0.0, 0.0, 0.0, type="double3")
        cmds.setAttr("persp.translate", mid[0] / MM, mid[1] / MM, (hi[2] + span / (2 * math.tan(math.radians(27)))) / MM,
                     type="double3")
        cmds.refresh(force=True)
        w = show("retopo")
        w.move(_maya_window().mapToGlobal(QtCore.QPoint(60, 160)))
        QtWidgets.QApplication.processEvents()
        rt = w.retopo
        cmds.select(meshes[0])
        w._pick_scan()
        cmds.select(clear=True)
        view = active_view()
        rt._push()
        rt.net = RtNet.load(text)
        rt.net.size = rt.size = float(json.loads(text).get("size", rt.size))
        rt._mend_rings()                          # (as when the net is read from the scene)
        rt.net.settle(rt.surf)
        rt._commit(view)
        g, q, bad = rt.counts()
        loops = []
        for p in rt.net.patches:
            loops.append({"curves": sorted(int(e) for e in p["key"]), "grid": p["grid"] is not None,
                          "spans": [int(v) for v in p["spans"]]})
        probs = [wy for _, wy in rt.net.problems()]
        step("net: every closed loop fills, or says why", bad == 0 and not rt.net.loops, grids=g, quads=q,
             loops=loops, problems=probs, status=w.rt_status.text())
        shot("rn-1-net")
        W, H = view.view.portWidth(), view.view.portHeight()
        top_px = max(view.project(om.MPoint(*(p / MM)))[1] for p in P)
        y0 = min(top_px + 0.12 * H, H * 0.92)
        mended = [i for i in rt.net.nodes if len(rt.net.edges_at(i)) == 1]
        step("net: no free end left (a round drawn open is closed when the net is read)", not mended,
             free_ends=len(mended))
        # the shapes drawn on the scan just above the net, each wholly on it (drawn as a person would)
        px = lambda p: view.project(om.MPoint(*(np.asarray(p, float) / MM)))
        spots = []
        for kind, p0, p1 in (("circle", (12.0, 91.0), (14.5, 91.0)), ("rect", (2.0, 86.0), (8.0, 90.0)),
                             ("slot", (17.0, 86.5), (27.0, 89.5))):
            a, b = px((p0[0], p0[1], mid[2])), px((p1[0], p1[1], mid[2]))
            spots.append((kind, a, b))
        for kind, a, b in spots:
            rt.shape = kind
            g0 = rt.counts()[0]
            rt.hover(view, *a)
            rt.press(view, *a)
            for t in (0.25, 0.5, 0.75, 1.0):
                rt.drag(view, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            rt.release(view, *b)
            step("net: %s drawn by one drag fills" % kind, rt.counts()[0] == g0 + 1, grids=rt.counts()[0],
                 status=w.rt_status.text(), drag=[a, b])
        rt.shape = None
        # a freehand round, let go near where it started: closed, four points, filled
        c = (W * 0.85, y0)
        r = 0.04 * W
        g0, n0 = rt.counts()[0], len(rt.net.nodes)
        pts = [(c[0] + r * math.cos(t), c[1] + r * math.sin(t)) for t in np.linspace(0.0, 2 * math.pi - 0.15, 40)]
        rt.hover(view, *pts[0])
        rt.press(view, *pts[0])
        for x, y in pts[1:]:
            rt.drag(view, x, y)
        close = [t[2] for t in rt.overlay.tags if t[3] == "close"]
        rt.release(view, *pts[-1])
        step("net: a freehand round let go near its start closes (4 points) and fills", close == ["Close"]
             and len(rt.net.nodes) == n0 + 4 and rt.counts()[0] == g0 + 1, close=close,
             nodes=len(rt.net.nodes) - n0, grids=rt.counts()[0])
        shot("rn-2-shapes")
        if plasma_path:
            import sys
            if plasma_path not in sys.path:
                sys.path.insert(0, plasma_path)
            global _RT_PLASMA
            _RT_PLASMA = None
        if rt_plasma() is not None:
            t0 = time.time()
            RtNet.fill = "plasma"
            rt.net.settle(rt.surf)
            rt._commit(view)
            took = round(time.time() - t0, 2)
            per = [{"curves": sorted(int(e) for e in p["key"]), "plasma": p["plasma"] is not None,
                    "quads": len(p["plasma"][2]) if p["plasma"] is not None else 0, "why": p["plasma_why"]}
                   for p in rt.net.patches if not p["hole"]]
            V, Q = rt.net.mesh()
            step("net: PLASMA Fill fills every loop, one mesh", all(x["plasma"] for x in per) and len(Q) > 0,
                 loops=per, quads=len(Q), seconds=took, status=w.rt_status.text())
            shot("rn-3-plasma")
            RtNet.fill = "grid"
        else:
            step("net: PLASMA Fill (plasma_dessin) found", False, plasma_path=plasma_path)
        rt.stop()
    except Exception:
        log["ok"] = False
        log["error"] = traceback.format_exc()
    try:
        with open(os.path.join(out_dir, "selftest-retopo-net.json"), "w") as f:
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
        'iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAALL0lEQVR42u2be4xc1XnAf+ec+5jHPmZ3x6y768UYmzU2wYY4'
        'sSFpGQIB1AaC4rBErSAWBjvEUqNCXk2K5ECbtFUTpSEpCTJxK7UCFNrAH8hSbKx41478AGMb2F3TYOO1gXrNemf2MbMzc+85'
        'p3/MzrAhNg6za2ScOdL9Y3VHd8/5ne91vu878N5DpFIpBxB8+MYfNPf3eikBU/7jsss+1iElC7WQHwfhTHl1jgwJ2FBZ87wx'
        'vNrb+8Kx063ljAC6urrUU089pQH3siXL/xIh7hSCTwoho9bac3vbhcBaM2Etv8Ha/+x9ac8TQDBlTe8NIJVKOd3d3eGlly/7'
        'qKPcR6SUK4KgwEQ2SxAUjdahOZcBKOVI1/VkNB7HdX2MMbtDHaw7+PLeF8trOy2A8g8WfeRjqx3X+Vetdf1oZjgsFgvCWitF'
        'aZzTEmCtxVprhRDG83zbkGh2lFJjYRD+Tf8rL2x8NwQ1Vew3bdqkL7182SrP8/59YiLnZ4aHtNaBI4T8UCy+rAKTc5VaB3Ii'
        'l9VSOZFIJHJrU7L1yN49O/d1dXWpvr4++44ErF8vefBB0/mRK5d4jr+zkM9FMumTSCkl58EwxphEUwt+JJYvhoWr//eVfS+V'
        '11zeUjl37lyvrrF1p7X2ipNDx/VU6ThPhm5JzlZCiP3jI4NXDwwMFAEjJ32liTckVyrHuWJkZDi01p5vi8daq0ZGhkPlOFfE'
        'G5IrAZNKpRynu/sCC0iEWhMUCzYsFmZc18vfK2vU6b5fdrGThoyZdLlCCMJiQQTFghVSrQGe7O6+wAqABZdfPieiYq+NjY54'
        'uewYUsppE5BSIqXEGEMYhoRhSLFYBCAMQ+y7XJC14DgKIQSO4+C6Lo7jVKAZY6YNxBhjY/F66hsai3mdW/Dayy+/4QA4xlss'
        'HOmFQdEKIeR0KEsp0VozNj5OUCziui5NTU0kk0nmXnghUkmWLl2K4zhYaxGABZSU9Pb1MTY6ytDJYd56803SmQwT+TxKSmKx'
        'OJ7nYq3FGFPt/EQYFI0Q0nOMtxgoAZBKLLPWCq1DXS0ApRSFQoFsNktjYyN/+slPkLrmGpYsWcL8+fNpaWkmkUhgrcV1Tv0v'
        'Qm0RAsbHs6TTaY4cOUJvXz+/2bGDnbt2c3xwEN/ziMfjaK2r2iCtQ2OtdaQSy4DNzuQ7d3rRlyKTydDW1sb999/HLTd/hgUL'
        '5hON+ITaEgQBQgjy+Tyu6xJqcUpxttZSLBbxfZ/W1lba29tJpf6ML629h6NHj7Ft2zYee2wj+/bvJ5FI/I7dqGK4AJMAhJ2O'
        'rqfTaW677fN89x8eomNOO4ViWIrJASlLajE0NISUgsHBExw/PojjKCpzF2C0pq6+novnzSMMQ5qbm5FSllTEQltbG3fdtYrb'
        'b7+dH/3oYf7l+z/A932klFVCKK3Zmc7Oe55HOp1m9eq7+MnDP2QiX6QYaKy19Pf3s33HDvr7+jkycJTXX38dYzRjY+OMjo6h'
        '1JSJC4E1Bt/3SSZb0NpwYUcHHR1zWLRoEStWLGfZsmW4bskG/N23v8ns2bP52te/QV1dnDDUVUuCM52dPzbwOjf9+V/w44d/'
        'SGZkDM/zePbZZ3nkp4/S29tLOp1GSolSCt/3K+rS0FB/Wjc4NHQSIQQnTpxg1+7dhKEmHo9xySULuL3rNtauXcNweoS7V6/i'
        '2LE3ePA7D3DB7DlVS4JTnSHRRKNRvv6Nb/LZz95CIV8gGo1w4MDL3Nb1BXzfp6WlhdbWVowxlWeKOzq9YrpuRbqEECglMcby'
        '29++xte+eh/RaIwv37uW8ewEd9zxV7ieyzPPPMOhQ4eJRCLv20MogFmt7Skh5Kdy2TEzmTw4I4D6+nqefOJx5s27iGxuAmM0'
        'TU1NSCE4fPgww8PDZHO5krW2FqVUxU0qpSpxwtSnHCAJIQjDkEKhwPj4ONlsjlgsymduvoUv37sW1/MJw5CGhgY+fd21bN7y'
        'HAcPvko0Gj2jFAghTCxeL621v3578K2eqlXAWsvbb79NMplESkksFqNQKPDQQ9/hnntW09Ozg61bt3Lo0GGODw4yPDyMMQat'
        'NWEY/l40aK1FSonneVhrSSQSJJMtzJs3j09cfTU33PBpFnZ2oo3BdV2EEARBQKEYVrzMB2oDgEqkprWmp6eH5cuXI6Wkra2d'
        'L37xDu688w7GxsbIZDIcOnQYsBx7402ODgzguC5MMYI6DEk0Jbhs8WKCIOSii+bS0tJCIpFAKUEx0Agg5rts697BwoWd1NfX'
        '4zgO0wndpwWgrM/xeIx//Kd/Jgw1DzzwLZZ/fDm+72KMIRKJ0Nraypz29km3KFGnUTILhKGpqED5+0oprNH09R/kpz97lM2b'
        't7C9Z9s0XOAMAijH8Q31Dfzy6ac5cOAlLl3YyfXXX0fq2hSXLFjArFmzEFJSDgCD02TVHEfiOhJjS3ZgeHiYgYEBdu7axa9+'
        'tZn9+w9w8uQwF188rwRlBg5LMwIAQBtNQ0MD8XiMvv5+Xty3nx//5N9IJluYO3cuHR0ddHZ2IqVk6dIluI6LtQYQWEpGsre3'
        'l/GxMd76v+McOnSYo0ePMjg4yPj4ON5kCNzc3DSjJ8UZAwCgtcYYQywWo64ujjGWkZFRnn9+L7t2lXy6ECUXd6oEdRAUKyKv'
        'lMLzPDzPI5lMVk6D1ZwBPjAAU+1C2R2Xj7aTubr3jAOEqJtMa9vfecr24GzkJM8KgFNkac/ZTNF5kfSsAagBqAGoAagBqAGo'
        'AagBqAGoAagBqAGoAagBqAGoAagB+KAAaP1OVbacyDzrE5YSxyll8spJ0umk3KrOCQohaGxsrGR4M5kMo5k0jY2NM9LPc8rJ'
        'Og6jo6PYycUrpfA9p9Ju84EBKBdIt2x5jo9eeSVt7X/C3avvYv7F8/mvxx+nLh6vVHmr7fia2lkmBBhjGRwc5KYbb+Smm27A'
        '931GR0fZvfsg6XS6agjvuzpcnpTWmo0/30gul2Pl527l0kWLufXWmxkfz9Lb20dmssHJTDZClWt4Z6oOlx+tNUEQkMvlyGZz'
        'uI7DjTfewIYNj/Kpa68hHovyi1/8NytXfp58vlBpnvgDwM5MdVhrTVt7O//zy6e56qqruHv1KtKZUf7+oQdZu+Yeenq2z3x1'
        'eGEn+XwBC+zZ8wLf/d73uKC1FSFE1Z1jkwBsVRUHM1mqvu/+r5LNZlm37l5A0NbWdlaqw1hLY0Mdm7ds5Uv3riOTyRCNRqtc'
        'fGnNZQkIqgFQ3rV4PM7ffuvbbHnuOb7ylb/mqhUrzkp1uL+/nw2PbeSJJ55EKUUsFptOqSyoADDa7lVKWKUcGQTF91WCKutd'
        'U1MT27Z1s337DhYvWnRWqsP79u1ndHSMRKKxoobvd8Mcx5VCCGu03QuT3aoz1SpbLlnncjny+QKRiD+j1eFYLIZSqupdP1Wr'
        'rIAuBU/ZxUuWb7VGp4aHBg1CTCuiKVl1gTGlJslCoYjWYdXVYaXU7zVaUZ3O6uZkqxRSdfe9tOd66BJOKnVCdHejsXqD6/nX'
        'Op5vg2JhWpXYs1Udnt7aLa7nW9fzRRgUNgAmlTrh1C5MALB+PQMDA/nABKukUrmGxiZhpi1v584wxpiGxiYhlcoFJlg1MDCQ'
        'Z/36dyJBurttV1eX2r5t6/HmWa1vRiLRzynHEcVCXltr5IfhstSpxd4ghNANiWYVi8VFEAZrXn3lxc1dXV2q75FHDFPFvK+v'
        'z6ZSKWfvnp37mltmH/N9/7pINB4JgyDUOrTWWlGKJD8c1+YA43kR09Qyy/E8fywMwnUHX9n7H6lUytm0aZN+x/S+a/xRX5ws'
        'jz/qq7PvSpac95enzwj0fL8+//8Bv0/579eDpgAAAABJRU5ErkJggg=='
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
