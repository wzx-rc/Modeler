import json
d = json.load(open("carte2.json")); xs, ys = d["xs"], d["ys"]
for side, sg in (("+Z", 1), ("-Z", -1)):
    Z, N = d[side]["z"], d[side]["nz"]
    zz = sorted(abs(z) for r in Z for z in r if z is not None); print(side, "z median", zz[len(zz)//2], "max", zz[-1])
    def flat(j, i):
        z, n = Z[j][i], N[j][i]
        return z is not None and sg * z > 7.6 and sg * n >= 0.97
    print(" lignes (y: xmin..xmax plat | silhouette)")
    for y in [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 20, 30, 32, 33, 34, 35, 36, 37, 38, 38.5, 39, 39.5, 40, 41, 42, 43, 44, 44.5, 45, 45.5]:
        j = ys.index(y) if y in ys else min(range(len(ys)), key=lambda q: abs(ys[q]-y))
        f = [xs[i] for i in range(len(xs)) if flat(j, i)]; s = [xs[i] for i in range(len(xs)) if Z[j][i] is not None and sg*Z[j][i] > 0]
        print("  y=%5.1f" % y, (min(f), max(f)) if f else None, "|", (min(s), max(s)) if s else None)
    print(" colonnes (x: ymin..ymax plat | silhouette)")
    for x in [-17, -16.5, -16, -15.5, -15, -14, -12, -10, -8, -6, -4, 0, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 15.5, 16, 16.5, 17, 17.5]:
        i = xs.index(x)
        f = [ys[j] for j in range(len(ys)) if flat(j, i)]; s = [ys[j] for j in range(len(ys)) if Z[j][i] is not None and sg*Z[j][i] > 0]
        print("  x=%5.1f" % x, (min(f), max(f)) if f else None, "|", (min(s), max(s)) if s else None)
