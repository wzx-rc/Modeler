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

Install: drag this file onto Maya's viewport: it copies itself to the user
scripts folder, writes its icons and a "Forme" shelf (Forme Place, Cube,
Cylinder, Sketch), kept between sessions. Without Maya running:
`forme_place.write_install(r"C:/Users/me/Documents/maya/2027")` from mayapy.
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


def show(tool=None):
    """Open the window (one at a time), with a tool picked: "cube",
    "cylinder" or "sketch"."""
    global _window
    try:
        if _window is not None:
            _window.close()
    except Exception:
        pass
    _window = Window()
    _window.show()
    if tool in ("cube", "cylinder", "sketch"):
        _window._pick(tool, True)
    return _window


# --------------------------------------------------------------------------
# The shelf
# --------------------------------------------------------------------------
SHELF = "Forme"
# label, icon, tooltip, the tool picked
BUTTONS = [
    ("Forme Place", "forme_place", "Forme Place: the window", None),
    ("Cube", "forme_cube", "Forme Place: Cube on a face (drag the base, then the height)", "cube"),
    ("Cylinder", "forme_cylinder", "Forme Place: Cylinder on a face (drag the radius, then the height)", "cylinder"),
    ("Sketch", "forme_sketch", "Forme Place: Sketch on a face (click the corners, then the height)", "sketch"),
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
        'iFAodEqsLtchtre343a5WPivC9jStJmpU6aQSmUIBv24XC6EEPn3n1EeYFkCn8/L6tX1LH2yBq/XgyRJGKbJnDmz2Naylerq'
        'Odi2ja7rJ+36cuwxFouTSqX4+YwZvPLKy/zi/nsxTIusYRAK+qir+wPPPvscPp8Xy+p9C9NrAIQQOFSFzz77jLvmzyNSOZ1t'
        '27YRCvpJpTL4/X4WP/YIW5o2M2niRGKxOMlkEkVR8qvXnT1eMWYM6xrWsLxmKYMGDaIjlqAo6Gf37t1cf0MVt8+exYEDB3Co'
        'ymnpGE8bE3Q6nXj8RWzd2vwlVuf3edA74pSXl1Nf/yz1q/+D4cOHcfz4cUzTRJIk2o8e/YI9Pr+ecePGcTzagcftJB6Pc/8v'
        'HmDy5Cm89trruH0B3G732UeFhRBYpkkwGMTtdvP0M8/wk+v+gd8+/CiGkcXt0tD1DiZMmMCWxs08vngRgUAA0zS5Y141r21p'
        '5NZbbsI0rS5ANWpW1DIuXMGymuUoqkIoFMK2rB5VlZMm29OuPXdNsLS0lGQyxcKFv2HDhueZf+c8qqqq8vlh7pxZXHvtBHRd'
        'Z9TllxGLJ0mmMgQCfl5/fSsPP/JoXhsoLi7GNM1T4hJntB3uzur69+/Pp59+yuzbq7khUpnPD4lkmvPPP58RI0bQEUvg93n4'
        '058OMnPm7Dx7LC0txeFQCyqMqBRwCCEwTROXy4XH42Hr1mbeeONNpk+vYv6dd/C9711AKmWQSqVYtqyGFStraW1tpbi4OP/Z'
        'gouzfSRHdzVCQXw+HytqnqS+fg1ejxu3283u3f/Ngw88SDqdpqSkJB9GfaJO96UunxM7Pb4QTqfzSy11qLgYVVX7ZNXPGAAn'
        'AvFNfztnATibxncA9DbLd+fyfbHF1Z1CnziHPgdAVVUURc5L2sl4tGBAKEqn9piMR/MSmaLIvRZIe/zpnBCq6zoOh4OqqghH'
        'Wo+wenU9hmF00tYuUaO3LXdOgVIUhTnVd1JVFSGeSGIYBrqu96ol7pEH2LaN1+tlbvU83nprBz6vh4EDB7J82VLWNayhouJq'
        '2tuPkk6nUdWea/lf2SUuW8rAgQPxeT289dYO5lbPw+v19hhouTfxn8lkaGxs4vMjrQT8XqJ6jHHjxtGwdg21K2soKyujtfXU'
        'tfxcCJ2sSwz4vXx+pJXGxqa8QtTnOSCnAtXW1XHVj69m+Yo6HKqKEIJkMsktN9/Iq6+8xIIFv8LjcdPe3v6NZwFyz3Vdx7Zt'
        '7qiee9Iu8aofX01tXV1eHTpjVSAUChGNRvmX++7nmmv/nqamJoLBAKl0FodD46EHfsmml1/i5zNmkEqlOvf6TgiLnBqUTCbR'
        'dZ1JEyeypWkzixc9gtfrzXeJzc3NTP7HKdx7733ouk4oFDqzVSDH4BwOB0VFRXzwwYdUTb/xS1p+LJ5k0KBBLK/5Ij8kY8fJ'
        'ZDJ5403T5PjRowwdOpSnVtVSX/8s5eXl6B1xAn7vV3aJOdG019WlJ/sCJ/MGTdNwOjX27t3Lc6vrOdLayuhRoygqCqLrMcrL'
        'y6mM3EBp6QDOO+88Lrn4YgSCtrY2LrjgAmprl3PZZZcSjer4/V7i8QS/+/1S7rnnPv64YwdFRUU4HI5eGX5at8a+CgQhRF6y'
        'euONN2lYtx7NoTHq8pEoikIikWDcuKsYPvwi0ukslmUxcOBArp0wnmSqc5fH6/XQ0LCOOXOrWbOmAVVVT9vJkdO2NfZNYQFQ'
        'XFz8F/nB7/eTyRgkkklA5KtJLJ4kGPCxe/dupk69gZm3zebTTz9jwID+KIpSsC6xoL2AaZp/kR+mT/8ZH3/8McWhAJqmoWka'
        'RaEAsVjsC/Hz9dcJBDrFT8MwC9oldhVnUbCjYUIILMvC4/EA8Mqrr9Lc0sKMGbdwR3U1lm2zeXMjjz/xOw4dOkQgECAYDBZE'
        '/zthZlJ3Kmz0hSoEEAwGMU2TZctW0NCwHiEE7e3tOJ3OgoqfXzGMPAC2JXYqiiQURZUNI0shzwpaloUsyxQVhUgkEnlQcrJZ'
        'oTVKVXXIkiQJ2xI78znAlLP7hLCzqkOTRB/IMrmwUBQlf4SuL9QgIYTotNHOmnJ2XxcAEWX/nj2HbFts93i8yJLUZ1dicmWz'
        'z8QPSbI9Hi+2Lbbv37PnEEQUORxulQAbYdU5NKekak5xtl+M6rH7a07h0JwSwqoD7HC4VfruwgQACxZw8ODBtGEbt8qKkgwE'
        'iyS7r4T5Phi2bduBYJEkK0rSsI1bDx48mGbBgi96AVpaRCQSUf6z+bXPi/sN+F+Xyz1VUVUpm0lbQtjyt/UChRA2kiRZgVCx'
        '4vF4JcM0Zn30/q7GSCSi7Kupsenu5vv27RPhcFjduWP7u8Ul5/3Z6XSOd7m9LtMwTMsyhRBC6qTS345rc4CtaS67qKSfqmnO'
        'mGmY1R++v/OZcDisbtq0KU80vrs4+VVf8v/66uwJjdI5f3n6GwE916/P/x+d22YTAeksMwAAAABJRU5ErkJggg=='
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
    'forme_sketch.png': (
        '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'
        'Oqw5B94EAAAAAElFTkSuQmCC'
    ),
    'forme_sketch_150.png': (
        'iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAYAAABXAvmHAAAH2klEQVR42t2aW3BVVxnHf2utvfc5JyfJSQghJURKGGCcFkoF'
        'AoQAjs1Aq6MIyIGntjrSOtjKZdSOlxlvQ9sHwT7VVuswVUdBZKoFam0pl7QYLm0K6bFYKLRCI4FcCUnOyTl777V8yIUAuQFJ'
        'DH4z+2E/rNn///ou/299e8H1JqLRqGKEWQcmcR3YHt4NwF0zZ45XxlmG0fN8bT4tDMNKygh8JcUHCFnui9RfTlRUnLsW47UE'
        'JKABe+r0uU8ZYdb4nhtOJZN4bgrTE/2hAt/xLct2cAIBlGW3CiOe+2fl4R8AbjesXZgkoCdNujc3mB58yfe9+U2X6nFTKQ+M'
        'EAgxbOi7sTAYA8LYjmNFsnJQyjrY1tK2/PTp47WdmEUHCTFz5kzV5lllrpssbqyvTQkhbCGEGAnxb9rNzc7JdWw7cChoeZ+t'
        'qKjwASOj0agEdNKXG7X2ixvra1NSSmekgAcQQggppdNYX5vS2i9O+nIjoKPRqBQA06bNLvAFH11qqFWe54qRBP5aT1iWbbJG'
        '5frKMDEWO1ol2zNArtDas103pUcq+E5PuG5Ka+3ZSLmiM3kx6PmpZNJwm1gqmTQGPb8bAaZ4bkoI0f7eA3OUUkgpkVIO+EOd'
        'a5RSg+gFpOemhIEpAFZHyeoTldaa5ubmLvDhcBhjDL1FmzHtzmxqakJKidaGjIwwxgxqmZVdHhhA8vCTH/+IXTv/yrJlS4nH'
        'W9EGkkmXZOrqJ5V0McaQSqVYt/ZbvLLrZR59ZDXxeOKGvDdQs/oLgcbGRp544rt859vr0QaKioq4fKmBNQ/PJnfsaIzrdWmc'
        '1gaZHuLYoRj/OB7nyY0/xfM1CxaUUH2hml27dhOJRPB9f3gIdIbPlMmTAaivryd3dA75+fnM/kwhWXdOApLdBF0DmSQbGvik'
        'IdWxpoG8MaOZWFiI67oMdpGz+gudUCjEs798jhkzZjBhwp3seGknr72+h/NVHyCE6Ir3riRTinhLK+drEjxw/2Km3zONsjfL'
        '2f7nHWRmZg7q7vdLQGtNKBQiFovx+GOrmVBYyOFDR6mpbWRv2SW0Nj1ml7IstHbZsH4Nd919N5XHK7l4sYb09DBa60ElIAdQ'
        'tgDF46tL2bzpIUoXTsP1NNmRMJFIWg9PmEhmCM8TPLiyhM2bvsqKJbNJuRopxfAmcaf5vsayLCKRbHytMcbga43v694UE601'
        'QkgikWyM4bpQGzYPdM8HY24sfm9mzZARuBJON0ZAd3hsRBC4UfDBoINSEQIBZ0AkhBBYlnVDrYc1VOAdx+bDM1W8+vdXOXuu'
        'GsexkVJgWaqnBWgDruvS0NCIUpJIJDIg0kNEAAQesZOthLNbOXGmFYFPQ2Mrruted7qWQmDbgrFj81i/bi3VFy6wdes2LMvq'
        'V/gGnYCUktbWVhYuXMD27VtJCwX55mNrWLVyFSWz7iBv3BhM6ooiGwAl+cO2Mn62cTOln1sAwLj8fJ586ul+W48hIZBIJFi0'
        'aBFpoSDnqs4zviCf4uISHlo+lonTFwLN3dJPAnHeP1HH3Dlzqa2rJzMzwpIlX+Lnmzb3K3yDTkBrTVpaGrt3v8LXHn6Q8QX5'
        'XLhYR1nZfhJNeeTkHQPXuyqMhKV4u6KS/Qf288UvLAZg25+247ouoVBoeD3QSeDIkSMsXb6C+SUl7Nu3n/diMd55V+G5Xkc9'
        'NldVH8eWbFi/jrIDS6mrq+PlnbsIh8P99k5DksRaazIyMjh27Djl5YdIS0sjIyMDIegxKaUQNLckKMjPYvnSAmrOBtjzRgjP'
        '8/83Vai7J9LT09Fa9xnLUkp8X2PbFsXz5nA+5/SAwA8pgU4SN9J9GmPQfist8bahUeKhbAk69UNrjdFm8AlIKRHCYajGRsZA'
        'wFFYdoScUekDbr2tgey6Uop4PEF19X8wxnSMSiSD6Q/HUZz8qJ7v//B5mmovk0hqgo7od5IxgBwQGOPxq98dZM/BasrLT2Ap'
        'qG9sQfv6FmfuAozBcSyUZfPl4iD3FZ6hJU9z9sNM3qpsIj1N9XLyGwABKSXxeJyiolls2bKFgoJ8Xnt9Lxs2rGXWvROQUnEr'
        'wx5jDCpgcfJUDdMKEmzeeA8kNNiSxXPvYN7X36bqYhuOLXv9jNVfe5tIJPjGo48w/lP5XKyp5fP3l/K30lKe/t5C0sdNBtq4'
        'eTf4QBa/ef6PZDQdwE1qzKUkxkB4lEPprFE8u6OK3IDC883NhZBSiuPHK1m18ivkjcml6XIrH//7Y94oyyF7THV7W3CT+LWv'
        'UZlh3nv/LIUhDzukcAHLliDgbHUC2+o7D6y+z8I+mZmZ/PqFF3Acm6KiWbz429/z5luHKD/8bkdbcIuzzvZZDAV5Ie6bM4bp'
        'UyOg4cWtn7CvopGMNIXfbw4I+lQb27bZtPkXGAOWpQiHwwAEA4Ong9V1SR5Ye4zZ0yK0tHi8869mgk7vsd+J2erYhVOW7Uw1'
        'ibjubUKdlZV11Tm3s3YPlgUdiW9g7+EGlBKEg5KeNt4YtGU7QsCpLiETyINOICD6Cyff9wd9MNWVD6YdTCTdIhxS9CXGTiAg'
        'BPLgFSXWeoeUlmvbjjRD3S/0OTEHX5te674xxti2I6W0XLTeASCj0aiKxY5WSWmeiWTnSGOMywg1Y4wbyc6RUppnYrGjVdFo'
        'VN32v1n/L350d+9Mb9urBt115ba67NGjRNxO123+Czah59J9hCo6AAAAAElFTkSuQmCC'
    ),
    'forme_sketch_200.png': (
        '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'
    ),
}
