# -*- coding: utf-8 -*-
"""Forme Place for Maya: Forme's way of placing Cubes and Cylinders.

One small window, three tools (Cube, Cylinder, Sketch). The pointer detects
what it is over:
- the flat face under it (the whole flat area, even when it is cut in many
  polygons), which becomes the plane the shape starts on, lined up with the
  face's longest side; nothing under it: the ground grid;
- the points of interest of that face: corners, middles of sides, centres of
  circles (holes, cylinder caps), the face's centre; then the grid step.

Gesture: press and drag the base, release, move for the height, click.
Sketch: click the corners on the face under the first click (a press dragged
a little makes a curve point), close on the first point, with Enter or the
right button, then move for the height and click. Backspace: the last point.
Pulled up it is a new object; pushed into the face it is subtracted from the
object (a boolean of Maya). A click without a drag places a shape of the
default size. Alt: Maya's camera. Ctrl: no points, grid only. Right button or
Esc: cancel.

Install: drag this file onto Maya's viewport (it copies itself to the user
scripts folder and adds a shelf button), or `import forme_place;
forme_place.show()`.
"""
import math
import os
import traceback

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

VERSION = "0.2"
# Screen distance (logical pixels) under which a point of interest catches.
CATCH = 12.0
# Lower wins when two points are as close on screen (Forme's snap.rs).
RANK = {"End": 0.0, "Center": 0.0, "Origin": 0.0, "Close": 0.0, "Point": 1.0, "Midpoint": 2.0,
        "Face center": 4.0}
# Samples per segment next to a curve point of a Sketch.
CURVE_STEPS = 10
# Faces whose normals differ by less than this belong to the same flat area.
FLAT_COS = math.cos(math.radians(1.0))
MAX_TOPO_FACES = 300000
MAX_REGION = 20000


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


def sketch_outline(pts, smooth):
    """The closed outline through a Sketch's points: corners stay sharp,
    curve points get a smooth curve through them (Catmull-Rom tangents)."""
    k = len(pts)
    out = []
    for i in range(k):
        a, b = pts[i], pts[(i + 1) % k]
        if not (smooth[i] or smooth[(i + 1) % k]):
            out.append(om.MPoint(a))
            continue
        ta = om.MVector(pts[(i + 1) % k] - pts[i - 1]) * 0.5 if smooth[i] else om.MVector(b - a) * 0.0
        tb = om.MVector(pts[(i + 2) % k] - pts[i]) * 0.5 if smooth[(i + 1) % k] else om.MVector(b - a) * 0.0
        va, vb = om.MVector(a), om.MVector(b)
        for j in range(CURVE_STEPS):
            t = j / float(CURVE_STEPS)
            t2, t3 = t * t, t * t * t
            v = (va * (2 * t3 - 3 * t2 + 1) + ta * (t3 - 2 * t2 + t)
                 + vb * (-2 * t3 + 3 * t2) + tb * (t3 - t2))
            out.append(om.MPoint(v))
    return out


def ccw(outline, n):
    """The outline turned counter-clockwise seen from n (its face then looks along n)."""
    k = len(outline)
    area = 0.0
    for i in range(k):
        a = om.MVector(outline[i] - outline[0])
        b = om.MVector(outline[(i + 1) % k] - outline[0])
        area += (a ^ b) * n
    return list(outline) if area >= 0 else list(reversed(outline))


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
        self.paths = []      # [[(x, y)]] open lines (a Sketch being drawn)
        self.dots = []       # [(x, y)] a Sketch's points

    def cover(self, widget):
        g = QtCore.QRect(widget.mapToGlobal(QtCore.QPoint(0, 0)), widget.size())
        if self.geometry() != g:
            self.setGeometry(g)
        if not self.isVisible():
            self.show()

    def clear(self):
        self.loops, self.marker, self.text, self.axis = [], None, None, None
        self.paths, self.dots = [], []
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        hot = QtGui.QColor(0xFF, 0xCF, 0x5A)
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
        self.kind = None          # "cube" / "cylinder"
        self.stage = None         # None / "base" / "height"
        self.snap_points = True
        self.grid = 0.5           # in the scene's unit, 0: off
        self.click_size = 2.0
        self.sides = 24
        self.sub_into = True
        self.live = True
        self.overlay = None
        self._filtering = False
        self._nav = False
        self._swallow = False
        self._meshes = []         # (path, MFnMesh)
        self._topos = {}
        self._last = None         # the last plane found on a mesh
        self._chunk = False
        self.plane = None
        self.node = self.hist = None
        self.p0 = self.p1 = None
        self.h = 0.0
        self._press = None
        self.sk = []              # a Sketch's points (MPoint) and which are curve points
        self.sk_smooth = []
        self.outline = []         # its closed outline, counter-clockwise around the plane's normal
        self._preview_fn = None

    # ---- on / off
    def start(self, kind):
        self.cancel()
        self.kind = kind
        self.refresh_meshes()
        if not self._filtering:
            QtWidgets.QApplication.instance().installEventFilter(self)
            self._filtering = True
        if self.overlay is None:
            self.overlay = Overlay(_maya_window())
        self.status.emit("Press and drag on a face or on the grid")

    def stop(self):
        self.cancel()
        self.kind = None
        if self._filtering:
            QtWidgets.QApplication.instance().removeEventFilter(self)
            self._filtering = False
        if self.overlay is not None:
            self.overlay.hide()
            self.overlay.deleteLater()
            self.overlay = None
        self.stopped.emit()

    def refresh_meshes(self):
        self._meshes, self._topos, self._last = [], {}, None
        for path in cmds.ls(type="mesh", noIntermediate=True, visible=True, long=True) or []:
            try:
                sel = om.MSelectionList()
                sel.add(path)
                self._meshes.append((path, om.MFnMesh(sel.getDagPath(0))))
            except Exception:
                pass

    # ---- detection
    def _raycast(self, ro, rd):
        src, vec = om.MFloatPoint(ro.x, ro.y, ro.z), om.MFloatVector(rd.x, rd.y, rd.z)
        best = None
        for path, fn in self._meshes:
            try:
                r = fn.closestIntersection(src, vec, om.MSpace.kWorld, 1.0e7, False)
            except Exception:
                continue
            if r and r[2] >= 0 and (best is None or r[1] < best[1]):
                best = (path, r[1], r[2], om.MPoint(r[0].x, r[0].y, r[0].z), fn)
        return best

    def detect(self, view, x, y):
        """The plane under the pointer: a flat face's, else the ground's."""
        ro, rd = view.ray(x, y)
        hit = self._raycast(ro, rd)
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
        pl = self.detect(view, x, y)
        p, kind = self.snap(view, x, y, pl, ctrl)
        self._draw(view, pl, p, kind, None)
        where = "Face" if pl.mesh else "Grid"
        self.status.emit(where + (" · " + kind if kind else ""))
        return pl, p, kind

    def press(self, view, x, y, ctrl=False):
        self.refresh_meshes()
        pl = self.detect(view, x, y)
        p, kind = self.snap(view, x, y, pl, ctrl)
        if p is None:
            return False
        self.plane, self.p0, self.p1, self.h = pl, p, om.MPoint(p), 0.0
        self._press = (x, y)
        cmds.undoInfo(openChunk=True, chunkName="Forme Place")
        self._chunk = True
        if self.kind == "cube":
            self.node, self.hist = cmds.polyCube(ch=True)
            self.node = cmds.rename(self.node, "Cube#")
        else:
            self.node, self.hist = cmds.polyCylinder(ch=True, subdivisionsAxis=int(self.sides),
                                                     subdivisionsHeight=1, subdivisionsCaps=1)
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
            if self.kind == "cube":
                self.p1 = self.p0 + (pl.ax + pl.az) * (s * 0.5)
                self.p0 = self.p0 - (pl.ax + pl.az) * (s * 0.5)
            else:
                self.p1 = self.p0 + pl.ax * (s * 0.5)
            self.h = s
            cmds.setAttr(self.node + ".visibility", 1)
            self.commit()
            return
        self.stage = "height"
        self.status.emit("Move for the height, click to finish")

    def height(self, view, x, y, ctrl=False):
        """The height: the point of the shape's axis nearest to the pointer."""
        pl = self.plane
        c = self._centre()
        ro, rd = view.ray(x, y)
        n = pl.n
        w0 = om.MVector(c - ro)
        b = n * rd
        den = 1.0 - b * b
        if abs(den) < 1e-9:
            return
        t = (b * (rd * w0) - (n * w0)) / den
        kind = None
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
        if kind is None:
            step = _internal(self.grid)
            if step > 1e-9:
                t = round(t / step) * step
        self.h = t
        self._apply()
        self._draw(view, None, c + n * t, kind, self._sizes(), axis=(c, c + n * t))
        cmds.refresh(currentView=True)

    # ---- the Sketch (x, y in port pixels, y up)
    def sketch_snap(self, view, x, y, ctrl):
        """A Sketch's point: its first point closes, its own points and the
        face's catch, else the grid."""
        if len(self.sk) >= 3:
            sx, sy = view.project(self.sk[0])
            if math.hypot(sx - x, sy - y) / view.scale < CATCH:
                return om.MPoint(self.sk[0]), "Close"
        saved = self.plane.pts
        self.plane.pts = saved + [(q, "Point") for q in self.sk]
        try:
            return self.snap(view, x, y, self.plane, ctrl)
        finally:
            self.plane.pts = saved

    def sketch_press(self, view, x, y, ctrl=False):
        """A press: the first one finds the plane; on the first point, closes."""
        if not self.sk:
            self.refresh_meshes()
            self.plane = self.detect(view, x, y)
            self.stage = "sketch"
        p, kind = self.sketch_snap(view, x, y, ctrl)
        if p is None:
            return
        if kind == "Close":
            self.sketch_close()
            return
        if self.sk and p.distanceTo(self.sk[-1]) < 1e-6:
            return
        self.sk.append(p)
        self.sk_smooth.append(False)
        self._press = (x, y)
        self.sketch_move(view, x, y, ctrl)

    def sketch_drag(self, view, x, y, ctrl=False):
        """The pointer moved with the button held: a curve point past 4 pixels."""
        if self._press and self.sk and math.hypot(x - self._press[0], y - self._press[1]) / view.scale > 4.0:
            self.sk_smooth[-1] = True
        self.sketch_move(view, x, y, ctrl)

    def sketch_move(self, view, x, y, ctrl=False):
        p, kind = self.sketch_snap(view, x, y, ctrl)
        ov = self.overlay
        if ov is None:
            return
        ov.cover(view.widget)
        pts = list(self.sk) + ([p] if p is not None and kind != "Close" else [])
        flags = list(self.sk_smooth) + [False] * (len(pts) - len(self.sk))
        line = []
        if len(pts) >= 2:
            line = sketch_outline(pts, flags)
            if kind != "Close":
                line = line[:len(line) - (CURVE_STEPS if flags[-1] or flags[0] else 1) + 1]
            else:
                line = line + [line[0]]
        ov.paths = [[view.logical(q) for q in line]] if line else []
        ov.dots = [view.logical(q) for q in self.sk]
        ov.loops = [[view.logical(q) for q in loop] for loop in self.plane.loops if len(loop) <= 400] \
            if self.plane.mesh else []
        ov.marker = ov.text = ov.axis = None
        if p is not None:
            lx, ly = view.logical(p)
            if kind:
                ov.marker = (lx, ly, kind)
            if len(self.sk) >= 3:
                ov.text = (lx, ly, "%d points · Enter closes" % len(self.sk))
        ov.update()
        self.status.emit(("Face" if self.plane.mesh else "Grid") + (" · " + kind if kind else "")
                         + " · %d points" % len(self.sk))

    def sketch_back(self, view=None):
        """Backspace: the last point goes."""
        if self.sk:
            self.sk.pop()
            self.sk_smooth.pop()
        if not self.sk:
            self.cancel()
        elif view is not None and self.overlay:
            x, y = view.port(view.widget.mapFromGlobal(QtGui.QCursor.pos()))
            self.sketch_move(view, x, y)

    def sketch_close(self):
        """The outline is closed: a flat preview, then the height."""
        if len(self.sk) < 3:
            self.cancel()
            return False
        pl = self.plane
        self.outline = ccw([pl.on_plane(q) for q in sketch_outline(self.sk, self.sk_smooth)], pl.n)
        self.h = 0.0
        verts, counts, conn = prism(self.outline, pl.n, 0.0, self._eps())

        def make():
            fn = om.MFnMesh()
            tr = fn.create(verts, counts, conn)
            path = om.MFnDagNode(tr).fullPathName()
            name = cmds.rename(path, "Sketch#")
            shape = cmds.listRelatives(name, shapes=True, fullPath=True)[0]
            cmds.sets(shape, edit=True, forceElement="initialShadingGroup")
            cmds.polySoftEdge(name, angle=30, ch=False)
            sel = om.MSelectionList()
            sel.add(shape)
            return name, om.MFnMesh(sel.getDagPath(0))
        self.node, self._preview_fn = _no_undo(make)
        self.stage = "height"
        self.status.emit("Move for the height, click to finish")
        return True

    def _eps(self):
        if self.kind == "sketch":
            ext = max([p.distanceTo(self.outline[0]) for p in self.outline] or [1e-4])
            return max(ext * 0.002, _internal(0.01))
        a, b = self._dims()
        return max(max(a, b, 1e-4) * 0.002, _internal(0.01))  # Maya: sizes >= 0.01

    def _span(self):
        """The shape's bottom and top along the plane's normal."""
        eps = self._eps()
        h = self.h
        if abs(h) < eps:
            return 0.0, eps
        if h > 0:
            return 0.0, h
        # a cutter goes a little above the face: no coplanar faces
        return h, (max(-h * 0.02, eps) if self._is_sub() else 0.0)

    def _commit_sketch(self):
        """The preview (out of the undo queue) replaced by the same prism made
        with commands, in one undo step."""
        lo, hi = self._span()
        n = self.plane.n
        bottom = [p + n * lo for p in self.outline]
        _no_undo(cmds.delete, self.node)
        self._preview_fn = None
        cmds.undoInfo(openChunk=True, chunkName="Forme Sketch")
        self._chunk = True
        f = cmds.polyCreateFacet(point=[(_ui(p.x), _ui(p.y), _ui(p.z)) for p in bottom], ch=False)[0]
        cmds.polyExtrudeFacet(f + ".f[0]", keepFacesTogether=True, localTranslateZ=_ui(hi - lo), ch=False)
        cmds.polyCloseBorder(f, ch=False)
        cmds.polySoftEdge(f, angle=30, ch=False)
        cmds.xform(f, centerPivots=True)
        cmds.sets(f, edit=True, forceElement="initialShadingGroup")
        self.node = cmds.rename(f, "Sketch#")

    def commit(self):
        try:
            if abs(self.h) < 1e-7:
                self.cancel()
                return None
            if self.kind == "sketch":
                self._commit_sketch()
            else:
                self._apply()
            out = self.node
            if self._is_sub():
                out = self._subtract()
            cmds.select(out, replace=True)
        finally:
            self._end_chunk()
        self.stage = self.node = self.hist = None
        self.sk, self.sk_smooth, self.outline = [], [], []
        if self.overlay:
            self.overlay.clear()
        self.refresh_meshes()
        self.status.emit("Done · " + out.split("|")[-1])
        return out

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
        self.sk, self.sk_smooth, self.outline = [], [], []
        self.stage = self.node = self.hist = None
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

    def _is_sub(self):
        return self.h < 0 and self.sub_into and self.plane is not None and self.plane.mesh is not None

    def _centre(self):
        pl = self.plane
        if self.kind == "sketch":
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
        if self.kind == "sketch":
            return "Sketch · H " + f(abs(self.h)) + ("  SUB" if self._is_sub() else "")
        if self.kind == "cylinder":
            s = "R " + f(a)
        else:
            s = f(a) + " × " + f(b)
        if self.stage == "height" or h > 0:
            s += " · H " + f(h) + ("  SUB" if self._is_sub() else "")
        return s

    def _apply(self):
        pl = self.plane
        lo, hi = self._span()
        if self.kind == "sketch":
            verts = prism(self.outline, pl.n, lo, hi)[0]
            self._preview_fn.setPoints(om.MPointArray(verts), om.MSpace.kObject)
            self._preview_fn.updateSurface()
            return
        a, b = self._dims()
        eps = self._eps()
        c = self._centre() + pl.n * ((lo + hi) * 0.5)
        ax, n, az = pl.ax, pl.n, pl.az
        cmds.xform(self.node, worldSpace=True, matrix=[
            ax.x, ax.y, ax.z, 0, n.x, n.y, n.z, 0, az.x, az.y, az.z, 0,
            c.x, c.y, c.z, 1])
        if self.kind == "cube":
            cmds.setAttr(self.hist + ".width", _ui(max(a, eps)))
            cmds.setAttr(self.hist + ".depth", _ui(max(b, eps)))
        else:
            cmds.setAttr(self.hist + ".radius", _ui(max(a, eps)))
        cmds.setAttr(self.hist + ".height", _ui(hi - lo))

    def _subtract(self):
        """The shape cut out of the object it was pushed into."""
        target = cmds.listRelatives(self.plane.mesh, parent=True, fullPath=True)[0]
        short = target.split("|")[-1]
        res = cmds.polyCBoolOp(target, self.node, operation=2, constructionHistory=bool(self.live))[0]
        if cmds.objExists(target):
            try:
                cmds.rename(target, short + "_base")
            except Exception:
                pass
        try:
            res = cmds.rename(res, short)
        except Exception:
            pass
        return res

    # ---- drawing
    def _draw(self, view, plane, p, kind, text, axis=None):
        ov = self.overlay
        if ov is None:
            return
        ov.cover(view.widget)
        ov.loops = []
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

    def _handle(self, obj, ev):
        E = QtCore.QEvent
        t = ev.type()
        if self.kind is None:
            return False
        if t == E.KeyPress:
            if self.stage == "sketch" and ev.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self.sketch_close()
                return True
            if self.stage == "sketch" and ev.key() == QtCore.Qt.Key_Backspace:
                self.sketch_back(view_under_pointer())
                return True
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
                if self.kind == "sketch":
                    self.sketch_press(view, x, y, ctrl)
                    return True
                return self.press(view, x, y, ctrl)
            return False
        if self.stage == "sketch":
            if t == E.MouseMove:
                if ev.buttons() & QtCore.Qt.LeftButton:
                    self.sketch_drag(view, x, y, ctrl)
                    return True
                self.sketch_move(view, x, y, ctrl)
                return False
            if t in (E.MouseButtonPress, E.MouseButtonDblClick):
                if left:
                    self.sketch_press(view, x, y, ctrl)
                else:
                    self.sketch_close()
                    self._swallow = True
                return True
            if t == E.MouseButtonRelease:
                self._press = None
                return True
            return False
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
QWidget#formePlace QDoubleSpinBox, QWidget#formePlace QSpinBox { background: #0F1114; color: #F2F3F5;
    border: 1px solid #2A2E35; border-radius: 6px; padding: 3px 6px; min-width: 64px; }
QWidget#formePlace QCheckBox { color: #E4E7EB; font-size: 11px; spacing: 7px; }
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

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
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
        lay.addLayout(head)

        self.buttons = {}
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        for kind, label in (("cube", "CUBE"), ("cylinder", "CYLINDER"), ("sketch", "SKETCH")):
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
        self.sub = QtWidgets.QCheckBox("Pushed into a face: subtract")
        self.sub.setChecked(True)
        self.live = QtWidgets.QCheckBox("Keep the boolean live")
        self.live.setChecked(True)
        for w in (self.snap, self.sub, self.live):
            lay.addWidget(w)
            w.toggled.connect(self._settings)
        for w in (self.grid, self.csize, self.sides):
            w.valueChanged.connect(self._settings)
        lay.addWidget(self._line())
        tips = QtWidgets.QLabel("Drag the base, release, move for the height, click.\n"
                                "Sketch: click the corners (drag: a curve point),\n"
                                "close on the first point or Enter, then the height.\n"
                                "Click: a shape of the click size.\n"
                                "Alt: camera.  Ctrl: grid only.  Esc: cancel.")
        tips.setObjectName("help")
        lay.addWidget(tips)
        lay.addStretch(1)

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
        t.snap_points, t.sub_into, t.live = self.snap.isChecked(), self.sub.isChecked(), self.live.isChecked()

    def _pick(self, kind, on):
        for k, b in self.buttons.items():
            b.setChecked(on and k == kind)
        if on:
            self._settings()
            self.tool.start(kind)
        else:
            self.tool.stop()

    def _status(self, text):
        self.status.setText(text)

    def _stopped(self):
        for b in self.buttons.values():
            b.setChecked(False)
        self.status.setText("Pick a tool")

    def closeEvent(self, ev):
        self.tool.stop()
        super(Window, self).closeEvent(ev)


_window = None


def show():
    """Open the window (one at a time)."""
    global _window
    try:
        if _window is not None:
            _window.close()
    except Exception:
        pass
    _window = Window()
    _window.show()
    return _window


def onMayaDroppedPythonFile(*_):
    """Dragged onto the viewport: copy to the scripts folder, shelf button, open."""
    import shutil
    dst = os.path.join(cmds.internalVar(userScriptDir=True), "forme_place.py")
    src = os.path.abspath(__file__)
    if os.path.normcase(src) != os.path.normcase(os.path.abspath(dst)):
        shutil.copy(src, dst)
    top = mel.eval("$formeTmp = $gShelfTopLevel")
    shelf = cmds.tabLayout(top, q=True, selectTab=True)
    for b in cmds.shelfLayout(shelf, q=True, childArray=True) or []:
        if cmds.shelfButton(b, q=True, exists=True) and cmds.shelfButton(b, q=True, label=True) == "Forme Place":
            cmds.deleteUI(b)
    cmds.shelfButton(parent=shelf, label="Forme Place", annotation="Forme Place: Cube and Cylinder on faces",
                     image="polyCube.png", imageOverlayLabel="Forme", sourceType="python",
                     command="import forme_place, importlib\nimportlib.reload(forme_place)\nforme_place.show()")
    show()


# --------------------------------------------------------------------------
# A played session, to check the tool in a real Maya
# --------------------------------------------------------------------------
def selftest(out_dir, quit_after=False):
    """Plays the gestures by their viewport positions on a 10 x 4 x 6 block and
    writes selftest.json and pictures in `out_dir`."""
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
        step("cube on the top face", bb is not None and all(abs(a - b) < 1e-3 for a, b in zip(bb, want)),
             bbox=bb, expected=want)

        # 3. a cylinder on the +X side face, pushed in by 3: subtracted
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
        res = tool.commit()
        ok = bool(res) and cmds.objExists("Block")
        info = {}
        if ok:
            bb = cmds.exactWorldBoundingBox("Block")
            info = dict(result=res, faces_before=before, faces_after=cmds.polyEvaluate("Block", face=True), bbox=bb)
            ok = info["faces_after"] != before and all(abs(a - b) < 1e-3 for a, b in zip(bb, [-5, -2, -3, 5, 2, 3]))
        step("cylinder subtracted", ok, **info)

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

        def volume(node):
            sel = om.MSelectionList()
            sel.add(node)
            fn = om.MFnMesh(sel.getDagPath(0))
            pts = fn.getPoints(om.MSpace.kWorld)
            v = 0.0
            for f in range(fn.numPolygons):
                ids = fn.getPolygonVertices(f)
                p0 = om.MVector(pts[ids[0]])
                for i in range(1, len(ids) - 1):
                    v += p0 * (om.MVector(pts[ids[i]]) ^ om.MVector(pts[ids[i + 1]])) / 6.0
            return _ui(_ui(_ui(v)))

        # 5. a Sketch: an L of 6 corners on the top face, closed on its first point, pulled up by 1
        w._pick("sketch", True)
        L = [(2, -2.5), (4.5, -2.5), (4.5, 0), (3.5, 0), (3.5, 2), (2, 2)]
        for x_, z_ in L:
            tool.sketch_press(view, *at(P(x_, 2, z_)), ctrl=True)
            tool.sketch_move(view, *at(P(x_, 2, z_)), ctrl=True)
        tool.sketch_move(view, *at(P(2.6, 2, 1.2)), ctrl=True)
        shot("6-sketch-drawing")
        tool.sketch_press(view, *at(P(2, 2, -2.5)), ctrl=True)
        c_ = tool._centre()  # the height is read on the axis through the outline's centre
        tool.height(view, *at(P(c_.x / k, 3, c_.z / k)), ctrl=True)
        shot("7-sketch-height")
        sk = tool.commit()
        bb = cmds.exactWorldBoundingBox(sk) if sk else None
        want = [2, 2, -2.5, 4.5, 3, 2]
        vol = volume(sk) if sk else 0
        ok = (bb is not None and all(abs(a - b) < 1e-3 for a, b in zip(bb, want))
              and cmds.polyEvaluate(sk, face=True) == 8 and abs(vol - 9.25) < 1e-3)
        step("sketch L on the top face", ok, bbox=bb, expected=want,
             faces=cmds.polyEvaluate(sk, face=True) if sk else None, volume=vol, expected_volume=9.25)
        cmds.undo()
        gone = not cmds.objExists(sk)
        cmds.redo()
        step("sketch undo and redo", gone and cmds.objExists(sk))

        # 6. a Sketch with a curve point on the +Z face, pushed in by 1.5: subtracted
        before = cmds.polyEvaluate("Block", face=True)
        tool.sketch_press(view, *at(P(-4, -1, 3)), ctrl=True)
        tool.sketch_press(view, *at(P(-1, -1, 3)), ctrl=True)
        tool.sketch_press(view, *at(P(-2.5, 1, 3)), ctrl=True)
        tool.sketch_drag(view, *at(P(-2.2, 1.4, 3)), ctrl=True)
        curve = list(tool.sk_smooth)
        tool.sketch_move(view, *at(P(-3.5, 0.5, 3)), ctrl=True)
        tool.sketch_close()
        tool.height(view, *at(P(-2.5, 0, 1.5)), ctrl=True)
        shot("8-sketch-push-in")
        res = tool.commit()
        info = dict(result=res, curve_points=curve, faces_before=before,
                    faces_after=cmds.polyEvaluate("Block", face=True) if cmds.objExists("Block") else None)
        bb = cmds.exactWorldBoundingBox("Block") if cmds.objExists("Block") else None
        ok = (curve == [False, False, True] and bool(res) and bb is not None and info["faces_after"] != before
              and all(abs(a - b) < 1e-3 for a, b in zip(bb, [-5, -2, -3, 5, 2, 3])))
        step("sketch with a curve point subtracted", ok, bbox=bb, **info)
        cmds.select(clear=True)
        w._pick("sketch", True)
        tool.hover(view, *at(P(0, 2, -3)))
        shot("9-final")
    except Exception:
        log["ok"] = False
        log["error"] = traceback.format_exc()
    with open(os.path.join(out_dir, "selftest.json"), "w") as f:
        json.dump(log, f, indent=1)
    if quit_after:
        cmds.evalDeferred("import maya.cmds as c; c.quit(force=True)")
    return log
