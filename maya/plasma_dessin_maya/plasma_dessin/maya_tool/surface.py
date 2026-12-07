"""Mesh source (scan) dans Maya : uniquement des lancers de rayon, dans l'axe
de projection choisi (dessus, côté, face...).

Aucune boucle Python sur les sommets du scan : MFnMesh.closestIntersection
avec une grille d'accélération (autoUniformGridParams) construite par Maya en
C++ une fois, puis réutilisée. Le scan n'est ni sélectionné ni modifié.
"""
import time

import maya.api.OpenMaya as om
from maya import cmds


def mesh_from_selection():
    """Premier mesh de la sélection (transform ou shape), ou None."""
    for node in cmds.ls(selection=True, long=True) or []:
        if cmds.objectType(node) == "mesh":
            node = (cmds.listRelatives(node, parent=True, fullPath=True) or [node])[0]
        shapes = cmds.listRelatives(node, shapes=True, type="mesh", fullPath=True, noIntermediate=True) or []
        if shapes:
            return node
    return None


class MayaMeshSurface:
    def __init__(self, node):
        sel = om.MSelectionList()
        sel.add(node)
        path = sel.getDagPath(0)
        path.extendToShape()
        self.node = node
        self._path = path
        self.fn = om.MFnMesh(path)
        self.accel = self.fn.autoUniformGridParams()
        self.far = 1e7
        self._normals = {}   # face -> normale monde
        self._m = None
        self._moved = False
        self.fit_cache = {}      # face -> [neighbours, corners, normal] read by the fits
        self.face_reads = 0      # faces read by the fits (bench, diagnostics)
        self.face_read_s = 0.0
        self._sync()

    def exists(self):
        return cmds.objExists(self.node)

    def _sync(self):
        """World matrix and bounds of the scan, read again when its transform
        moved. True when it moved since the last read."""
        m = self._path.inclusiveMatrix()
        if self._m is not None and m.isEquivalent(self._m, 1e-10):
            return False
        moved = self._m is not None
        self._moved = self._moved or moved
        self._m, self._mi = m, self._path.inclusiveMatrixInverse()
        bb = cmds.exactWorldBoundingBox(self.node)
        self.lo, self.hi = bb[:3], bb[3:]
        size = max(self.hi[i] - self.lo[i] for i in range(3)) or 1e-3
        self.margin = 0.01 * size + 1.0
        self.size = size
        self._normals.clear()
        self.fit_cache.clear()
        return moved

    def moved(self):
        """Called once per redraw: the scan was moved, rotated or scaled since the
        last call (also when a click already read the new place)."""
        try:
            self._sync()
        except Exception:  # noqa: BLE001 - deleted: exists() says so
            return False
        moved, self._moved = self._moved, False
        return moved

    def _hit(self, origin, direction, max_param):
        """(point touché, indice de la face) ou None.

        The ray is cast in the scan's object space (then the hit goes back to
        world space): a scan whose transform is moved, turned or scaled without
        freezing is hit where it is seen."""
        try:
            o = om.MPoint(*origin) * self._mi
            d = om.MVector(*direction) * self._mi
            r = self.fn.closestIntersection(
                om.MFloatPoint(o.x, o.y, o.z), om.MFloatVector(d.x, d.y, d.z), om.MSpace.kObject,
                max_param, False, accelParams=self.accel)
        except RuntimeError:
            return None
        if not r or r[0] is None or (len(r) > 2 and r[2] is not None and r[2] < 0):
            return None
        p = r[0]
        return om.MPoint(p.x, p.y, p.z) * self._m, (r[2] if len(r) > 2 else None)

    def _face_normal(self, face, point):
        """Normale de la face touchée. Lue une fois par face puis gardée : pas de
        recherche du point le plus proche (getClosestNormal parcourt le scan,
        c'était le gros du temps de chaque mouvement de souris)."""
        n = self._normals.get(face) if face is not None else None
        if n is None:
            try:
                v = self.fn.getPolygonNormal(int(face), om.MSpace.kWorld)
                n = (v.x, v.y, v.z)
            except Exception:  # noqa: BLE001 - repli : l'ancienne méthode, plus lente
                m = self.fn.getClosestNormal(om.MPoint(point.x, point.y, point.z), om.MSpace.kWorld)[0]
                m = om.MVector(m).normal()
                n = (m.x, m.y, m.z)
            if len(self._normals) > 200000:
                self._normals.clear()
            if face is not None:
                self._normals[face] = n
        return n

    def lift(self, frame, u, v):
        """Premier point du scan vu depuis l'observateur, dans l'axe du repère."""
        c0, c1 = frame.coord_range(self.lo, self.hi)     # v0.41.0: any direction
        start = c1 + self.margin if frame.sign > 0 else c0 - self.margin
        w = frame.w()
        hit = self._hit(frame.to3d(u, v, start), (-w[0], -w[1], -w[2]),
                        c1 - c0 + 2 * self.margin)
        if hit is None:
            return None
        p, face = hit
        try:
            n = self._face_normal(face, p)
            if n[0] * w[0] + n[1] * w[1] + n[2] * w[2] < 0:
                n = (-n[0], -n[1], -n[2])
        except Exception:
            n = w
        return ((p.x, p.y, p.z), n)

    def ray_hit_near(self, origin, direction, reach):
        """v0.38.0 (core/pose3d): (point, normal) of the scan within reach
        along the ray (unit direction), or None. Short rays: fast."""
        hit = self._hit(origin, direction, float(reach))
        if hit is None:
            return None
        p, face = hit
        try:
            n = self._face_normal(face, p)
        except Exception:  # noqa: BLE001
            n = (-direction[0], -direction[1], -direction[2])
        return ((p.x, p.y, p.z), n)

    def ray(self, origin, direction):
        self._sync()
        hit = self._hit(origin, direction, self.far)
        if hit is None:
            return None
        p = hit[0]
        return (p.x, p.y, p.z)

    def ray_hit(self, origin, direction):
        """Classic tool (v0.20): (point, normal of the face) under the mouse ray, or None."""
        self._sync()
        hit = self._hit(origin, direction, self.far)
        if hit is None:
            return None
        p, face = hit
        n = (-direction[0], -direction[1], -direction[2])
        try:
            if face is not None:
                n = self._face_normal(face, p)
        except Exception:  # noqa: BLE001
            pass
        return ((p.x, p.y, p.z), n)

    def edge_length(self):
        """Mean edge length (world), read once on about 2000 edges (Classic tool)."""
        got = getattr(self, "_edge_len", None)
        if got is not None:
            return got
        total, count = 0.0, 0
        try:
            n = self.fn.numEdges
            step = max(1, n // 2000)
            for e in range(0, n, step):
                a, b = self.fn.getEdgeVertices(e)
                pa = self.fn.getPoint(a, om.MSpace.kWorld)
                pb = self.fn.getPoint(b, om.MSpace.kWorld)
                total += (pa - pb).length()
                count += 1
        except Exception:  # noqa: BLE001
            pass
        self._edge_len = total / count if count else None
        return self._edge_len

    def ray_near(self, origin, direction, reach):
        """Rayon court (raccords en 3D) : (point, normale tournée vers l'origine) ou None."""
        hit = self._hit(origin, direction, reach)
        if hit is None:
            return None
        p, face = hit
        n = (-direction[0], -direction[1], -direction[2])
        try:
            n = self._face_normal(face, p)
            if n[0] * direction[0] + n[1] * direction[1] + n[2] * direction[2] > 0:
                n = (-n[0], -n[1], -n[2])
        except Exception:  # noqa: BLE001
            pass
        return ((p.x, p.y, p.z), n)

    # ---- faces (one-click fits: Circle, Arc, Bevel on the scan). Read face by
    # face around the clicked one only: never a loop over the whole scan.
    def pick_face(self, origin, direction):
        self._sync()
        hit = self._hit(origin, direction, self.far)
        if hit is None or hit[1] is None:
            return None
        return int(hit[1])

    def _poly_iter(self):
        it = getattr(self, "_it", None)
        if it is None:
            sel = om.MSelectionList()
            sel.add(self.node)
            path = sel.getDagPath(0)
            path.extendToShape()
            it = self._it = om.MItMeshPolygon(path)
        return it

    def face_info(self, f):
        """Neighbours, corners (world) and normal (world) of one face, read with
        a single setIndex: what a fit needs of each face it meets."""
        t0 = time.perf_counter()
        it = self._poly_iter()
        it.setIndex(int(f))
        nb = list(it.getConnectedFaces())
        pts = [(p.x, p.y, p.z) for p in it.getPoints(om.MSpace.kWorld)]
        v = it.getNormal(om.MSpace.kWorld)
        self.face_reads += 1
        self.face_read_s += time.perf_counter() - t0
        return nb, pts, (v.x, v.y, v.z)

    def face_neighbours(self, f):
        it = self._poly_iter()
        it.setIndex(int(f))
        return list(it.getConnectedFaces())

    def face_normal(self, f):
        n = self._normals.get(f)
        if n is None:
            v = self.fn.getPolygonNormal(int(f), om.MSpace.kWorld)
            n = (v.x, v.y, v.z)
            if len(self._normals) > 200000:
                self._normals.clear()
            self._normals[f] = n
        return n

    def face_points(self, f):
        it = self._poly_iter()
        it.setIndex(int(f))
        return [(p.x, p.y, p.z) for p in it.getPoints(om.MSpace.kWorld)]
