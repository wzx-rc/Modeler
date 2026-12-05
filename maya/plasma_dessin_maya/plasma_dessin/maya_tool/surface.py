"""Mesh source (scan) dans Maya : uniquement des lancers de rayon, dans l'axe
de projection choisi (dessus, côté, face...).

Aucune boucle Python sur les sommets du scan : MFnMesh.closestIntersection
avec une grille d'accélération (autoUniformGridParams) construite par Maya en
C++ une fois, puis réutilisée. Le scan n'est ni sélectionné ni modifié.
"""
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
        self.fn = om.MFnMesh(path)
        self.accel = self.fn.autoUniformGridParams()
        bb = cmds.exactWorldBoundingBox(node)
        self.lo, self.hi = bb[:3], bb[3:]
        size = max(self.hi[i] - self.lo[i] for i in range(3)) or 1e-3
        self.margin = 0.01 * size + 1.0
        self.far = 1e7
        self.size = size

    def exists(self):
        return cmds.objExists(self.node)

    def _hit(self, origin, direction, max_param):
        try:
            r = self.fn.closestIntersection(
                om.MFloatPoint(*origin), om.MFloatVector(*direction), om.MSpace.kWorld,
                max_param, False, accelParams=self.accel)
        except RuntimeError:
            return None
        if not r or r[0] is None or (len(r) > 2 and r[2] is not None and r[2] < 0):
            return None
        return r[0]

    def lift(self, frame, u, v):
        """Premier point du scan vu depuis l'observateur, dans l'axe du repère."""
        k = frame.k
        start = self.hi[k] + self.margin if frame.sign > 0 else self.lo[k] - self.margin
        w = frame.w()
        p = self._hit(frame.to3d(u, v, start), (-w[0], -w[1], -w[2]),
                      self.hi[k] - self.lo[k] + 2 * self.margin)
        if p is None:
            return None
        try:
            n = self.fn.getClosestNormal(om.MPoint(p.x, p.y, p.z), om.MSpace.kWorld)[0]
            n = om.MVector(n).normal()
            n = (n.x, n.y, n.z)
            if n[0] * w[0] + n[1] * w[1] + n[2] * w[2] < 0:
                n = (-n[0], -n[1], -n[2])
        except Exception:
            n = w
        return ((p.x, p.y, p.z), n)

    def ray(self, origin, direction):
        p = self._hit(origin, direction, self.far)
        return None if p is None else (p.x, p.y, p.z)

    def ray_near(self, origin, direction, reach):
        """Rayon court (raccords en 3D) : (point, normale tournée vers l'origine) ou None."""
        p = self._hit(origin, direction, reach)
        if p is None:
            return None
        n = (-direction[0], -direction[1], -direction[2])
        try:
            m = self.fn.getClosestNormal(om.MPoint(p.x, p.y, p.z), om.MSpace.kWorld)[0]
            m = om.MVector(m).normal()
            n = (m.x, m.y, m.z)
            if n[0] * direction[0] + n[1] * direction[1] + n[2] * direction[2] > 0:
                n = (-n[0], -n[1], -n[2])
        except Exception:  # noqa: BLE001
            pass
        return ((p.x, p.y, p.z), n)
