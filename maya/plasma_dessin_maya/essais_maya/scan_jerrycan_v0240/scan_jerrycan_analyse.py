import sys, json, os
import maya.standalone; maya.standalone.initialize(name="python")
from maya import cmds
import maya.api.OpenMaya as om
mb, out = sys.argv[1], sys.argv[2]
cmds.file(mb, open=True, force=True)
sl = om.MSelectionList(); sl.add("scan_jerrycan"); fn = om.MFnMesh(sl.getDagPath(0))
acc = fn.autoUniformGridParams()
step = 0.125
xs = [round(-18.5 + i * step, 4) for i in range(int(37.5 / step) + 1)]
ys = [round(-0.5 + j * step, 4) for j in range(int(47 / step) + 1)]
res = {"xs": xs, "ys": ys}
for side, z0, dz in (("+Z", 60, -1), ("-Z", -60, 1)):
    Z = []; N = []
    for y in ys:
        rz = []; rn = []
        for x in xs:
            h = fn.closestIntersection(om.MFloatPoint(x, y, z0), om.MFloatVector(0, 0, dz), om.MSpace.kWorld, 200, False, accelParams=acc)
            if h and h[2] >= 0:
                n = fn.getPolygonNormal(h[2], om.MSpace.kWorld)
                rz.append(round(h[0].z, 3)); rn.append(round(n.z, 3))
            else:
                rz.append(None); rn.append(None)
        Z.append(rz); N.append(rn)
    res[side] = {"z": Z, "nz": N}
json.dump(res, open(out, "w"))
sys.stdout.flush(); os._exit(0)
