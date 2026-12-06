import json, math
d = json.load(open("carte2.json")); xs, ys = d["xs"], d["ys"]
for side, sg in (("+Z", 1), ("-Z", -1)):
    Z = d[side]["z"]
    ref = 8.19 if sg > 0 else 8.73
    pts = [(xs[i], ys[j]) for j in range(len(ys)) for i in range(len(xs))
           if Z[j][i] is not None and 2.5 < ys[j] < 37 and -14.5 < xs[i] < 15.5 and ref - 0.6 < sg * Z[j][i] < ref - 0.2]
    print(side, len(pts), "points de rainure")
    if not pts: continue
    ring = [p for p in pts if -6.5 <= p[0] <= 7.5 and 13.5 <= p[1] <= 27.5]
    print(" anneau bbox", min(p[0] for p in ring), max(p[0] for p in ring), min(p[1] for p in ring), max(p[1] for p in ring))
    out = [p for p in pts if p not in set(ring)]
    quads = {"HD": [p for p in out if p[0] > 6 and p[1] > 24], "HG": [p for p in out if p[0] < -4 and p[1] > 24],
             "BG": [p for p in out if p[0] < -4 and p[1] < 17], "BD": [p for p in out if p[0] > 6 and p[1] < 17]}
    for k, q in quads.items():
        if len(q) < 5: print(k, len(q)); continue
        mx = sum(p[0] for p in q) / len(q); my = sum(p[1] for p in q) / len(q)
        sxx = sum((p[0]-mx)**2 for p in q); syy = sum((p[1]-my)**2 for p in q); sxy = sum((p[0]-mx)*(p[1]-my) for p in q)
        a = 0.5 * math.atan2(2*sxy, sxx-syy); ux, uy = math.cos(a), math.sin(a)
        t = [(p[0]-mx)*ux + (p[1]-my)*uy for p in q]; w = [abs(-(p[0]-mx)*uy + (p[1]-my)*ux) for p in q]
        print(" ", k, len(q), "de (%.2f, %.2f) a (%.2f, %.2f)" % (mx+min(t)*ux, my+min(t)*uy, mx+max(t)*ux, my+max(t)*uy), "demi-largeur %.2f" % max(w))
