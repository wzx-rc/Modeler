//! Maya's component tools on the n-gons (Romain, 5 Dec.: "les outils de
//! modélisation polygonale… principalement basés sur un fonctionnement
//! proche de celui de Maya"): Connect (Shift + C), edge Extrude (Ctrl + E
//! on border edges, Shift + drag), Bridge between border edges or faces
//! with divisions (Shift + B), Merge by distance or per connected piece
//! (Shift + M). Each keeps the faces' ids where a face goes on.

use crate::mesh::{ekey, Mesh};
use crate::ops::connect;
use crate::{HashMap, HashSet};
use glam::DVec3;

/// Points put in edge a–b at the fractions given (from a, rising), in every
/// loop that runs along it, either way. Returns them in order from a.
pub fn split_edge_at(m: &mut Mesh, a: u32, b: u32, ts: &[f64]) -> Vec<u32> {
    let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
    let vs: Vec<u32> = ts.iter().map(|&t| m.add_vert(pa.lerp(pb, t))).collect();
    if vs.is_empty() {
        return vs;
    }
    for f in &mut m.faces {
        for l in &mut f.loops {
            let n = l.len();
            let mut at = None;
            for i in 0..n {
                let (x, y) = (l[i], l[(i + 1) % n]);
                if x == a && y == b {
                    at = Some((i, false));
                } else if x == b && y == a {
                    at = Some((i, true));
                }
            }
            if let Some((i, back)) = at {
                let ins: Vec<u32> = if back { vs.iter().rev().copied().collect() } else { vs.clone() };
                for (k, v) in ins.into_iter().enumerate() {
                    l.insert(i + 1 + k, v);
                }
            }
        }
    }
    vs
}

/// The index of a face whose outline holds both points.
fn face_with(m: &Mesh, a: u32, b: u32) -> Option<usize> {
    m.faces.iter().position(|f| f.loops[0].contains(&a) && f.loops[0].contains(&b))
}

/// The fractions of `segs` points along an edge, `slide` (0 to 1) moving
/// them together towards one end (0.5: even).
pub fn fractions(segs: usize, slide: f64) -> Vec<f64> {
    let segs = segs.max(1);
    let gap = 1.0 / (segs + 1) as f64;
    let shift = (slide.clamp(0.0, 1.0) - 0.5) * 2.0 * (gap * 0.9);
    (1..=segs).map(|k| (k as f64 * gap + shift).clamp(0.02, 0.98)).collect()
}

pub struct ConnectOut {
    /// The edges made.
    pub edges: Vec<(u32, u32)>,
    /// The points put in the picked edges.
    pub points: Vec<u32>,
}

/// Maya's Connect on edges: each picked edge cut in `segs` points, joined
/// across every face holding two of them (an edge ring gives a loop); a
/// face holding three or more (one point each) gets a point in its middle
/// joined to each. `only`: the faces (by id) where joins may be made (Face
/// mode: the picked faces), else every face.
pub fn connect_edges(m: &mut Mesh, edges: &[(u32, u32)], segs: usize, slide: f64, only: Option<&HashSet<u32>>) -> Result<ConnectOut, String> {
    let segs = segs.max(1);
    let t = m.topo();
    let picked: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).filter(|&(a, b)| t.half.contains_key(&(a, b)) || t.half.contains_key(&(b, a))).collect();
    if picked.is_empty() {
        return Err("pick edges (two of one face at least)".into());
    }
    // per face (by id): its outline's picked edges as the loop runs them
    let mut per_face: Vec<(u32, Vec<(u32, u32)>)> = Vec::new();
    for f in &m.faces {
        if only.is_some_and(|o| !o.contains(&f.id)) {
            continue;
        }
        let l = &f.loops[0];
        let n = l.len();
        let es: Vec<(u32, u32)> = (0..n).map(|i| (l[i], l[(i + 1) % n])).filter(|&(a, b)| picked.contains(&ekey(a, b))).collect();
        if es.len() >= 2 {
            per_face.push((f.id, es));
        }
    }
    if per_face.is_empty() {
        return Err("no face holds two of the picked edges: pick an edge ring (two edges of one face at least)".into());
    }
    // each edge's way, so that a point at t on one faces the point at t on
    // the next across a quad (the opposite edge runs the other way round)
    let mut way: HashMap<(u32, u32), (u32, u32)> = HashMap::default();
    let mut nbr: HashMap<(u32, u32), Vec<((u32, u32), (u32, u32), (u32, u32))>> = HashMap::default();
    for (_, es) in &per_face {
        if es.len() == 2 {
            nbr.entry(ekey(es[0].0, es[0].1)).or_default().push((es[0], es[1], ekey(es[1].0, es[1].1)));
            nbr.entry(ekey(es[1].0, es[1].1)).or_default().push((es[1], es[0], ekey(es[0].0, es[0].1)));
        }
    }
    let mut keys: Vec<(u32, u32)> = picked.iter().copied().collect();
    keys.sort_unstable();
    for k in keys {
        if way.contains_key(&k) {
            continue;
        }
        way.insert(k, k);
        let mut stack = vec![k];
        while let Some(e) = stack.pop() {
            let we = way[&e];
            for &(here, there, tk) in nbr.get(&e).map(|v| v.as_slice()).unwrap_or(&[]) {
                if way.contains_key(&tk) {
                    continue;
                }
                let along = we == here;
                way.insert(tk, if along { (there.1, there.0) } else { there });
                stack.push(tk);
            }
        }
    }
    let ts = fractions(segs, slide);
    let mut pts: HashMap<(u32, u32), Vec<u32>> = HashMap::default();
    let mut all_pts = Vec::new();
    let mut ks: Vec<(u32, u32)> = way.keys().copied().collect();
    ks.sort_unstable();
    for k in ks {
        let (a, b) = way[&k];
        let vs = split_edge_at(m, a, b, &ts);
        all_pts.extend(vs.iter().copied());
        pts.insert(k, vs);
    }
    let mut made = Vec::new();
    for (id, es) in &per_face {
        if es.len() == 2 {
            let (k1, k2) = (ekey(es[0].0, es[0].1), ekey(es[1].0, es[1].1));
            let (p1, p2) = (&pts[&k1], &pts[&k2]);
            // straight when one runs with its loop and the other against
            let straight = (way[&k1] == es[0]) != (way[&k2] == es[1]);
            for i in 0..segs {
                let (a, b) = (p1[i], if straight { p2[i] } else { p2[segs - 1 - i] });
                if let Some(f) = face_with(m, a, b) {
                    if connect(m, f, a, b).is_some() {
                        made.push((a, b));
                    }
                }
            }
        } else if segs == 1 {
            // a point in the middle joined to each edge's point
            let Some(f) = m.face_by_id(*id) else { continue };
            if m.faces[f].loops.len() != 1 {
                continue;
            }
            let l = m.faces[f].loops[0].clone();
            let mids: Vec<usize> = es.iter().filter_map(|&(a, b)| pts.get(&ekey(a, b)).map(|v| v[0])).filter_map(|v| l.iter().position(|&x| x == v)).collect();
            let mut mids = mids;
            mids.sort_unstable();
            if mids.len() < 3 {
                continue;
            }
            let c = m.face_centre(f);
            let cv = m.add_vert(c);
            let n = l.len();
            let mat = m.faces[f].mat;
            for (j, &s) in mids.iter().enumerate() {
                let e = mids[(j + 1) % mids.len()];
                let mut lp = Vec::new();
                let mut i = s;
                loop {
                    lp.push(l[i]);
                    if i == e {
                        break;
                    }
                    i = (i + 1) % n;
                }
                lp.push(cv);
                if j == 0 {
                    m.faces[f].loops[0] = lp;
                } else {
                    m.add_face(vec![lp], mat);
                }
                made.push((l[s], cv));
            }
        }
    }
    if made.is_empty() {
        return Err("nothing could be joined across the faces".into());
    }
    Ok(ConnectOut { edges: made, points: all_pts })
}

/// Maya's Connect on points: in each face, the picked points of its
/// outline joined in turn (two: one edge; more: each to the next, round),
/// neighbours along the outline left as they are.
pub fn connect_verts(m: &mut Mesh, verts: &[u32]) -> Vec<(u32, u32)> {
    let want: HashSet<u32> = verts.iter().copied().collect();
    let plans: Vec<Vec<u32>> = m
        .faces
        .iter()
        .map(|f| f.loops[0].iter().copied().filter(|v| want.contains(v)).collect::<Vec<u32>>())
        .filter(|vs| vs.len() >= 2)
        .collect();
    let mut made = Vec::new();
    for vs in plans {
        let pairs: Vec<(u32, u32)> = if vs.len() == 2 { vec![(vs[0], vs[1])] } else { (0..vs.len()).map(|i| (vs[i], vs[(i + 1) % vs.len()])).collect() };
        for (a, b) in pairs {
            if let Some(f) = face_with(m, a, b) {
                if connect(m, f, a, b).is_some() {
                    made.push((a, b));
                }
            }
        }
    }
    made
}

pub struct EdgeExtrude {
    pub mesh: Mesh,
    /// The new border edges (the extruded copies), picked after.
    pub edges: Vec<(u32, u32)>,
    pub faces: Vec<u32>,
    /// The new points (what the gizmo moves).
    pub verts: Vec<u32>,
    /// Picked edges that are not on an open border (left).
    pub inner: usize,
}

/// Maya's Extrude on edges: each picked edge of an open border copied out
/// by `d` mm in its face's plane, square to it (0: in place, for the
/// gizmo), joined to it by a quad. An edge with faces on both sides is
/// left (Maya makes it a fin, a non-manifold edge).
pub fn extrude_edges(m: &Mesh, edges: &[(u32, u32)], d: f64) -> Result<EdgeExtrude, String> {
    let t = m.topo();
    let mut halves: Vec<(u32, u32, usize)> = Vec::new();
    let mut inner = 0;
    let mut seen: HashSet<(u32, u32)> = HashSet::default();
    for &(a, b) in edges {
        if !seen.insert(ekey(a, b)) {
            continue;
        }
        match (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            (Some(c), None) => halves.push((a, b, c.face as usize)),
            (None, Some(c)) => halves.push((b, a, c.face as usize)),
            (Some(_), Some(_)) => inner += 1,
            _ => {}
        }
    }
    if halves.is_empty() {
        return Err(if inner > 0 {
            "only open border edges extrude (an inner edge would make a fin): delete a face first".into()
        } else {
            "pick border edges".into()
        });
    }
    halves.sort_unstable();
    // each point's way out: the mean of its edges' outward ways in their
    // faces' planes, lengthened so each edge goes out by d
    let mut outs: HashMap<u32, Vec<DVec3>> = HashMap::default();
    for &(a, b, f) in &halves {
        let n = m.face_normal(f);
        let o = (m.pos[b as usize] - m.pos[a as usize]).cross(n).normalize_or_zero();
        outs.entry(a).or_default().push(o);
        outs.entry(b).or_default().push(o);
    }
    let mut out = m.clone();
    let mut copy: HashMap<u32, u32> = HashMap::default();
    let mut vs: Vec<u32> = outs.keys().copied().collect();
    vs.sort_unstable();
    for v in vs {
        let os = &outs[&v];
        let s = os.iter().sum::<DVec3>().normalize_or(os[0]);
        let c = os.iter().map(|o| o.dot(s)).fold(1.0f64, f64::min).max(0.3);
        copy.insert(v, out.add_vert(m.pos[v as usize] + s * (d / c)));
    }
    let mut faces = Vec::new();
    let mut new_edges = Vec::new();
    for &(a, b, f) in &halves {
        let (a2, b2) = (copy[&a], copy[&b]);
        faces.push(out.add_face(vec![vec![b, a, a2, b2]], m.faces[f].mat));
        new_edges.push(ekey(a2, b2));
    }
    let mut verts: Vec<u32> = copy.values().copied().collect();
    verts.sort_unstable();
    Ok(EdgeExtrude { mesh: out, edges: new_edges, faces, verts, inner })
}

/// The quads between two rows of points (`b[i]` facing `a[i]`), with
/// `div` rows of new points between them; `closed`: round.
fn ring_quads(m: &mut Mesh, a: &[u32], b: &[u32], closed: bool, div: usize, mat: u16) -> Vec<u32> {
    let n = a.len();
    let mut rows = vec![a.to_vec()];
    for j in 1..=div {
        let t = j as f64 / (div + 1) as f64;
        let row: Vec<u32> = (0..n).map(|i| {
            let p = m.pos[a[i] as usize].lerp(m.pos[b[i] as usize], t);
            m.add_vert(p)
        }).collect();
        rows.push(row);
    }
    rows.push(b.to_vec());
    let mut ids = Vec::new();
    let segs = if closed { n } else { n - 1 };
    for r in 0..rows.len() - 1 {
        for i in 0..segs {
            let i1 = (i + 1) % n;
            let q = vec![rows[r][i], rows[r][i1], rows[r + 1][i1], rows[r + 1][i]];
            ids.push(m.add_face(vec![q], mat));
        }
    }
    ids
}

/// Maya's Bridge between two faces: see `bridge_regions`.
pub fn bridge_faces(m: &mut Mesh, f1: usize, f2: usize, div: usize) -> Result<Vec<u32>, String> {
    if f1 == f2 {
        return Err("pick two faces".into());
    }
    bridge_regions(m, &[f1, f2], div)
}

/// The picked faces by connected region (faces sharing an edge are one),
/// each with its border loops run as its faces run (outline first).
fn face_regions(m: &Mesh, faces: &[usize]) -> Result<Vec<(Vec<usize>, Vec<Vec<u32>>)>, String> {
    let mut fs: Vec<usize> = faces.iter().copied().filter(|&f| f < m.faces.len()).collect();
    fs.sort_unstable();
    fs.dedup();
    // the picked faces using each edge
    let mut by_edge: HashMap<(u32, u32), Vec<usize>> = HashMap::default();
    for &f in &fs {
        for l in &m.faces[f].loops {
            for i in 0..l.len() {
                by_edge.entry(ekey(l[i], l[(i + 1) % l.len()])).or_default().push(f);
            }
        }
    }
    let mut parent: HashMap<usize, usize> = fs.iter().map(|&f| (f, f)).collect();
    fn root(p: &mut HashMap<usize, usize>, i: usize) -> usize {
        let mut r = i;
        while p[&r] != r {
            r = p[&r];
        }
        p.insert(i, r);
        r
    }
    for list in by_edge.values() {
        for w in list.windows(2) {
            let (a, b) = (root(&mut parent, w[0]), root(&mut parent, w[1]));
            if a != b {
                parent.insert(b, a);
            }
        }
    }
    let mut groups: Vec<(usize, Vec<usize>)> = Vec::new();
    for &f in &fs {
        let r = root(&mut parent, f);
        match groups.iter_mut().find(|g| g.0 == r) {
            Some(g) => g.1.push(f),
            None => groups.push((r, vec![f])),
        }
    }
    let mut out = Vec::new();
    for (_, region) in groups {
        // the border: each edge of the region used by one of its faces
        let mut next: HashMap<u32, u32> = HashMap::default();
        for &f in &region {
            for l in &m.faces[f].loops {
                for i in 0..l.len() {
                    let (a, b) = (l[i], l[(i + 1) % l.len()]);
                    if by_edge[&ekey(a, b)].len() == 1 && next.insert(a, b).is_some() {
                        return Err("a group of faces pinches at a point: pick faces whose border goes round once".into());
                    }
                }
            }
        }
        let mut loops: Vec<Vec<u32>> = Vec::new();
        let mut starts: Vec<u32> = next.keys().copied().collect();
        starts.sort_unstable();
        let mut used: HashSet<u32> = HashSet::default();
        for s in starts {
            if used.contains(&s) {
                continue;
            }
            let mut lp = vec![s];
            used.insert(s);
            let mut v = next[&s];
            while v != s {
                if !used.insert(v) || lp.len() > next.len() {
                    return Err("a group of faces has a border that does not close".into());
                }
                lp.push(v);
                let Some(&w) = next.get(&v) else { return Err("a group of faces has a border that does not close".into()) };
                v = w;
            }
            loops.push(lp);
        }
        // the outline first, then the holes, longest first
        let len = |l: &Vec<u32>| (0..l.len()).map(|i| (m.pos[l[i] as usize] - m.pos[l[(i + 1) % l.len()] as usize]).length()).sum::<f64>();
        loops.sort_by(|a, b| len(b).total_cmp(&len(a)));
        out.push((region, loops));
    }
    Ok(out)
}

/// Points put in a loop's longest edges (one each, in their middle, in
/// every face along it) until it has `n` points.
fn grow_loop(m: &mut Mesh, lp: &mut Vec<u32>, n: usize) {
    while lp.len() < n {
        let k = lp.len();
        let i = (0..k).max_by(|&i, &j| {
            let li = (m.pos[lp[i] as usize] - m.pos[lp[(i + 1) % k] as usize]).length();
            let lj = (m.pos[lp[j] as usize] - m.pos[lp[(j + 1) % k] as usize]).length();
            li.total_cmp(&lj)
        }).unwrap();
        let v = split_edge_at(m, lp[i], lp[(i + 1) % k], &[0.5])[0];
        lp.insert(i + 1, v);
    }
}

/// The region's normal (its faces' normals by area) and middle.
fn region_frame(m: &Mesh, region: &[usize], outline: &[u32]) -> (DVec3, DVec3) {
    let n: DVec3 = region.iter().map(|&f| m.face_normal(f) * m.face_area(f).abs().max(1e-9)).sum();
    let c = outline.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / outline.len().max(1) as f64;
    (n.try_normalize().unwrap_or(DVec3::Y), c)
}

/// Whether two picked faces (or groups) look at each other: a straight
/// bridge; else it needs rows to bend round (Maya's smooth path).
pub fn bridge_facing(m: &Mesh, faces: &[usize]) -> bool {
    let Ok(regions) = face_regions(m, faces) else { return true };
    if regions.len() != 2 || regions[0].1.is_empty() || regions[1].1.is_empty() {
        return true;
    }
    let (na, ca) = region_frame(m, &regions[0].0, &regions[0].1[0]);
    let (nb, cb) = region_frame(m, &regions[1].0, &regions[1].1[0]);
    let d = (cb - ca).try_normalize().unwrap_or(na);
    na.dot(d) > 0.8 && nb.dot(-d) > 0.8
}

/// Maya's Bridge in Face mode: two faces, or two groups of faces (each a
/// connected region), taken away and their borders joined by quads. The
/// rows follow Maya's smooth path: leaving each group along its normal,
/// the section turned with the path (two faces looking the same way make
/// an arch, a handle); facing each other it is straight. Borders of
/// different counts get points in the shorter one's longest edges; a group
/// with holes bridges each hole to the other group's (as many holes).
pub fn bridge_regions(m: &mut Mesh, faces: &[usize], div: usize) -> Result<Vec<u32>, String> {
    let regions = face_regions(m, faces)?;
    if regions.len() != 2 {
        return Err(if regions.len() < 2 {
            "pick two faces, or two groups of faces apart from each other (these touch along an edge)".into()
        } else {
            format!("pick two faces or two groups of faces ({} groups picked)", regions.len())
        });
    }
    let (ra, rb) = (&regions[0], &regions[1]);
    if ra.1.len() != rb.1.len() {
        return Err(format!("the two groups need as many holes ({} and {})", ra.1.len() - 1, rb.1.len() - 1));
    }
    let va: HashSet<u32> = ra.1.iter().flatten().copied().collect();
    if rb.1.iter().flatten().any(|v| va.contains(v)) {
        return Err("the two faces touch at a point: nothing to bridge".into());
    }
    let (na, ca) = region_frame(m, &ra.0, &ra.1[0]);
    let (nb, cb) = region_frame(m, &rb.0, &rb.1[0]);
    let mat = m.faces[ra.0[0]].mat;
    let ids_a: HashSet<u32> = ra.0.iter().chain(rb.0.iter()).map(|&f| m.faces[f].id).collect();
    let mut out = m.clone();
    // each hole with the other group's nearest one
    let mut pairs: Vec<(Vec<u32>, Vec<u32>)> = vec![(ra.1[0].clone(), rb.1[0].clone())];
    let mut left: Vec<Vec<u32>> = rb.1[1..].to_vec();
    let mid = |l: &[u32]| l.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / l.len() as f64;
    for h in &ra.1[1..] {
        let shift = cb - ca;
        let k = (0..left.len()).min_by(|&i, &j| (mid(h) + shift - mid(&left[i])).length().total_cmp(&(mid(h) + shift - mid(&left[j])).length())).unwrap();
        pairs.push((h.clone(), left.remove(k)));
    }
    let d = (cb - ca).length().max(1e-9);
    // the path's pull at each end: the gap, more when the group looks away
    // from the other, by its reach (a handle clears what lies between)
    let dir = (cb - ca) / d;
    let reach = |l: &[u32], c: DVec3| l.iter().map(|&v| (m.pos[v as usize] - c).length()).fold(0.0, f64::max);
    let ta = na * (d + (1.0 - na.dot(dir)) * reach(&ra.1[0], ca));
    let tb = nb * (d + (1.0 + nb.dot(dir)) * reach(&rb.1[0], cb));
    let mut ids = Vec::new();
    for (mut la, mut lb) in pairs {
        let n = la.len().max(lb.len());
        grow_loop(&mut out, &mut la, n);
        grow_loop(&mut out, &mut lb, n);
        out.faces.retain(|f| !ids_a.contains(&f.id));
        let pb = paired_along(&out, &la, &lb, ca, cb, transport(na, nb, cb - ca));
        // the rows between: on the path from one middle to the other
        let rows: Vec<Vec<DVec3>> = (1..=div).map(|j| {
            let t = j as f64 / (div + 1) as f64;
            let (h00, h10, h01, h11) = (2.0 * t * t * t - 3.0 * t * t + 1.0, t * t * t - 2.0 * t * t + t, -2.0 * t * t * t + 3.0 * t * t, t * t * t - t * t);
            let c = ca * h00 + ta * h10 + cb * h01 - tb * h11;
            let (d00, d10, d01, d11) = (6.0 * t * t - 6.0 * t, 3.0 * t * t - 4.0 * t + 1.0, -6.0 * t * t + 6.0 * t, 3.0 * t * t - 2.0 * t);
            let tan = (ca * d00 + ta * d10 + cb * d01 - tb * d11).try_normalize().unwrap_or(na);
            let qa = glam::DQuat::from_rotation_arc(na, tan);
            let qb = glam::DQuat::from_rotation_arc(-nb, tan);
            (0..n).map(|i| {
                let oa = qa * (out.pos[la[i] as usize] - ca);
                let ob = qb * (out.pos[pb[i] as usize] - cb);
                c + oa * (1.0 - t) + ob * t
            }).collect()
        }).collect();
        ids.extend(rows_quads(&mut out, &la, &pb, &rows, mat));
    }
    let before = crate::mesh::check(m).closed();
    let after = crate::mesh::check(&out);
    if before && !after.closed() {
        return Err(if after.bad > 0 {
            "a side of the bridge would lie on a face already there (bridge walls standing off the part)".into()
        } else {
            "the bridge would not close the part".into()
        });
    }
    if out.volume() < 0.0 && m.volume() > 0.0 {
        return Err("the bridge would turn the part inside out (add divisions so it can bend round)".into());
    }
    *m = out;
    Ok(ids)
}

/// The turn the path from one group to the other gives a section: from
/// leaving the second (against its normal) to leaving the first; two
/// groups looking the same way turn half round across the path.
fn transport(na: DVec3, nb: DVec3, gap: DVec3) -> glam::DQuat {
    let (from, to) = (-nb, na);
    if from.dot(to) < -0.999 {
        let axis = gap.cross(na).try_normalize().unwrap_or_else(|| na.any_orthonormal_vector());
        glam::DQuat::from_axis_angle(axis, std::f64::consts::PI)
    } else {
        glam::DQuat::from_rotation_arc(from, to)
    }
}

/// `b`'s points facing `a`'s (run the other way round), `b`'s section
/// turned by `q` onto `a`'s before the nearest pairing is looked for.
fn paired_along(m: &Mesh, a: &[u32], b: &[u32], ca: DVec3, cb: DVec3, q: glam::DQuat) -> Vec<u32> {
    let n = a.len();
    let mut best = (f64::MAX, 0usize);
    for k in 0..n {
        let s: f64 = (0..n).map(|i| ((m.pos[a[i] as usize] - ca) - q * (m.pos[b[(k + n - i) % n] as usize] - cb)).length()).sum();
        if s < best.0 {
            best = (s, k);
        }
    }
    (0..n).map(|i| b[(best.1 + n * 2 - i) % n]).collect()
}

/// The quads between two closed rows of points through the rows given.
fn rows_quads(m: &mut Mesh, a: &[u32], b: &[u32], mid: &[Vec<DVec3>], mat: u16) -> Vec<u32> {
    let n = a.len();
    let mut rows = vec![a.to_vec()];
    for r in mid {
        rows.push(r.iter().map(|&p| m.add_vert(p)).collect());
    }
    rows.push(b.to_vec());
    let mut ids = Vec::new();
    for r in 0..rows.len() - 1 {
        for i in 0..n {
            let i1 = (i + 1) % n;
            ids.push(m.add_face(vec![vec![rows[r][i], rows[r][i1], rows[r + 1][i1], rows[r + 1][i]]], mat));
        }
    }
    ids
}

/// `b`'s points facing `a`'s, `b` run the other way round (the quads
/// between run with both). Round: the turn that pairs nearest, the rows'
/// centres put on each other first.
fn paired(m: &Mesh, a: &[u32], b: &[u32], round: bool) -> Vec<u32> {
    let n = a.len();
    if !round {
        return (0..n).map(|i| b[n - 1 - i]).collect();
    }
    let ca = a.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / n as f64;
    let cb = b.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / n as f64;
    let shift = cb - ca;
    let mut best = (f64::MAX, 0usize);
    for k in 0..n {
        let s: f64 = (0..n).map(|i| (m.pos[a[i] as usize] + shift - m.pos[b[(k + n - i) % n] as usize]).length()).sum();
        if s < best.0 {
            best = (s, k);
        }
    }
    (0..n).map(|i| b[(best.1 + n * 2 - i) % n]).collect()
}

/// The picked border edges as runs along their borders: (points in the
/// way a fill runs, closed round).
fn border_runs(m: &Mesh, edges: &[(u32, u32)]) -> Result<Vec<(Vec<u32>, bool)>, String> {
    let want: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    let loops = crate::edit::borders(m, None);
    let mut found = 0;
    let mut runs = Vec::new();
    for lp in loops {
        let n = lp.len();
        let on: Vec<bool> = (0..n).map(|i| want.contains(&ekey(lp[i], lp[(i + 1) % n]))).collect();
        let k = on.iter().filter(|&&x| x).count();
        if k == 0 {
            continue;
        }
        found += k;
        if k == n {
            runs.push((lp.clone(), true));
            continue;
        }
        // start after an edge not picked
        let s = (0..n).find(|&i| !on[i]).unwrap();
        let mut i = (s + 1) % n;
        let mut cur: Vec<u32> = Vec::new();
        for _ in 0..n {
            if on[i] {
                if cur.is_empty() {
                    cur.push(lp[i]);
                }
                cur.push(lp[(i + 1) % n]);
            } else if !cur.is_empty() {
                runs.push((std::mem::take(&mut cur), false));
            }
            i = (i + 1) % n;
        }
        if !cur.is_empty() {
            runs.push((cur, false));
        }
    }
    if found < want.len() {
        return Err("pick border edges only (an open border's)".into());
    }
    Ok(runs)
}

/// Maya's Bridge between two runs of border edges (two holes' rims, or two
/// open runs of as many edges): joined by quads, `div` rows between.
pub fn bridge_edges(m: &mut Mesh, edges: &[(u32, u32)], div: usize) -> Result<Vec<u32>, String> {
    let runs = border_runs(m, edges)?;
    if runs.len() != 2 {
        return Err(format!("pick two runs of border edges ({} picked)", runs.len()));
    }
    let ((a, ca), (b, cb)) = (&runs[0], &runs[1]);
    if ca != cb {
        return Err("a whole hole's rim bridges to another whole rim only".into());
    }
    if a.iter().any(|v| b.contains(v)) {
        return Err("the two runs touch: nothing to bridge".into());
    }
    let mat = m.faces.first().map(|f| f.mat).unwrap_or(0);
    let mut out = m.clone();
    // as many points on both: the shorter one's longest edges cut
    let (mut a, mut b) = (a.clone(), b.clone());
    let n = a.len().max(b.len());
    for run in [&mut a, &mut b] {
        if *ca {
            grow_loop(&mut out, run, n);
        } else {
            while run.len() < n {
                let i = (0..run.len() - 1).max_by(|&i, &j| (out.pos[run[i] as usize] - out.pos[run[i + 1] as usize]).length().total_cmp(&(out.pos[run[j] as usize] - out.pos[run[j + 1] as usize]).length())).unwrap();
                let v = split_edge_at(&mut out, run[i], run[i + 1], &[0.5])[0];
                run.insert(i + 1, v);
            }
        }
    }
    let pb = paired(&out, &a, &b, *ca);
    let ids = ring_quads(&mut out, &a, &pb, *ca, div, mat);
    if crate::mesh::check(&out).bad > crate::mesh::check(m).bad {
        return Err(format!("the bridge would turn faces against each other ({})", crate::mesh::check(&out)));
    }
    *m = out;
    Ok(ids)
}

/// The points grouped by distance: two within `tol` are in one group
/// (and so on along a chain). Groups of one are left out.
pub fn clusters(m: &Mesh, verts: &[u32], tol: f64) -> Vec<Vec<u32>> {
    let mut vs: Vec<u32> = verts.iter().copied().filter(|&v| (v as usize) < m.pos.len()).collect();
    vs.sort_unstable();
    vs.dedup();
    let mut parent: Vec<usize> = (0..vs.len()).collect();
    fn root(p: &mut [usize], i: usize) -> usize {
        let mut r = i;
        while p[r] != r {
            r = p[r];
        }
        p[i] = r;
        r
    }
    for i in 0..vs.len() {
        for j in i + 1..vs.len() {
            if (m.pos[vs[i] as usize] - m.pos[vs[j] as usize]).length() <= tol {
                let (a, b) = (root(&mut parent, i), root(&mut parent, j));
                if a != b {
                    parent[b] = a;
                }
            }
        }
    }
    let mut groups: HashMap<usize, Vec<u32>> = HashMap::default();
    for i in 0..vs.len() {
        let r = root(&mut parent, i);
        groups.entry(r).or_default().push(vs[i]);
    }
    let mut out: Vec<Vec<u32>> = groups.into_values().filter(|g| g.len() > 1).collect();
    out.sort();
    out
}

/// The points of the picked edges (or faces) by connected piece: each
/// piece's points are one group.
pub fn pieces(edges: &[(u32, u32)]) -> Vec<Vec<u32>> {
    let mut parent: HashMap<u32, u32> = HashMap::default();
    fn root(p: &mut HashMap<u32, u32>, v: u32) -> u32 {
        let mut r = v;
        while let Some(&q) = p.get(&r) {
            if q == r {
                break;
            }
            r = q;
        }
        p.insert(v, r);
        r
    }
    for &(a, b) in edges {
        parent.entry(a).or_insert(a);
        parent.entry(b).or_insert(b);
        let (x, y) = (root(&mut parent, a), root(&mut parent, b));
        if x != y {
            parent.insert(y, x);
        }
    }
    let keys: Vec<u32> = parent.keys().copied().collect();
    let mut groups: HashMap<u32, Vec<u32>> = HashMap::default();
    for v in keys {
        let r = root(&mut parent, v);
        groups.entry(r).or_default().push(v);
    }
    let mut out: Vec<Vec<u32>> = groups.into_values().map(|mut g| {
        g.sort_unstable();
        g
    }).filter(|g| g.len() > 1).collect();
    out.sort();
    out
}

/// Each group of points made one at its middle (Maya's Merge, Merge to
/// Center); faces left with fewer than three points go, two faces left on
/// the same points both go, a loop that runs through a point twice is
/// parted there. Returns the point kept for each group.
pub fn merge_groups(m: &mut Mesh, groups: &[Vec<u32>]) -> Vec<u32> {
    let mut to: HashMap<u32, u32> = HashMap::default();
    let mut kept = Vec::new();
    for g in groups {
        let g: Vec<u32> = g.iter().copied().filter(|&v| (v as usize) < m.pos.len()).collect();
        if g.len() < 2 {
            continue;
        }
        let c = g.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / g.len() as f64;
        m.pos[g[0] as usize] = c;
        for &v in &g[1..] {
            to.insert(v, g[0]);
        }
        kept.push(g[0]);
    }
    if to.is_empty() {
        return kept;
    }
    for f in &mut m.faces {
        for l in &mut f.loops {
            for v in l.iter_mut() {
                if let Some(&k) = to.get(v) {
                    *v = k;
                }
            }
        }
    }
    m.tidy();
    unpinch(m);
    // two faces left with the same points (a quad squashed both sides)
    let mut seen: HashMap<Vec<u32>, usize> = HashMap::default();
    let mut drop: HashSet<usize> = HashSet::default();
    for (fi, f) in m.faces.iter().enumerate() {
        if f.loops.len() != 1 {
            continue;
        }
        let mut k = f.loops[0].clone();
        k.sort();
        if let Some(&g) = seen.get(&k) {
            drop.insert(g);
            drop.insert(fi);
        } else {
            seen.insert(k, fi);
        }
    }
    if !drop.is_empty() {
        let mut i = 0;
        m.faces.retain(|_| {
            let k = !drop.contains(&i);
            i += 1;
            k
        });
    }
    kept
}

/// Maya's Target Weld: each point `from` put on its target and made one
/// with it (the target does not move). Returns the points kept.
pub fn target_weld(m: &mut Mesh, pairs: &[(u32, u32)]) -> Vec<u32> {
    let n = m.pos.len() as u32;
    let mut groups: Vec<Vec<u32>> = Vec::new();
    for &(from, to) in pairs {
        if from == to || from >= n || to >= n {
            continue;
        }
        m.pos[from as usize] = m.pos[to as usize];
        groups.push(vec![to, from]);
    }
    merge_groups(m, &groups)
}

/// An outline that runs through a point twice (two corners of a face
/// merged) parted there into two faces, each kept when it has three
/// points or more.
fn unpinch(m: &mut Mesh) {
    let mut fi = 0;
    while fi < m.faces.len() {
        if m.faces[fi].loops.len() != 1 {
            fi += 1;
            continue;
        }
        let l = m.faces[fi].loops[0].clone();
        let n = l.len();
        let rep = (0..n).find_map(|i| (i + 1..n).find(|&j| l[j] == l[i]).map(|j| (i, j)));
        let Some((i, j)) = rep else {
            fi += 1;
            continue;
        };
        let p1: Vec<u32> = l[i..j].to_vec();
        let mut p2: Vec<u32> = l[j..].to_vec();
        p2.extend_from_slice(&l[..i]);
        let mat = m.faces[fi].mat;
        let parts: Vec<Vec<u32>> = [p1, p2].into_iter().filter(|p| p.len() >= 3).collect();
        if parts.is_empty() {
            m.faces.remove(fi);
            continue;
        }
        m.faces[fi].loops[0] = parts[0].clone();
        if parts.len() > 1 {
            m.add_face(vec![parts[1].clone()], mat);
        }
        // the same face again: it may run through another point twice
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mesh::{check, cube, plane};

    fn ring_of(m: &Mesh, axis: usize) -> Vec<(u32, u32)> {
        // the cube's four edges along this axis
        m.edges().into_iter().filter(|&(a, b)| {
            let d = m.pos[b as usize] - m.pos[a as usize];
            d[axis].abs() > 1e-9 && (0..3).filter(|&k| k != axis).all(|k| d[k].abs() < 1e-9)
        }).collect()
    }

    #[test]
    fn connect_a_ring_makes_a_loop() {
        let mut m = cube(20.0, 20.0, 20.0);
        let ring = ring_of(&m, 0);
        assert_eq!(ring.len(), 4);
        let r = connect_edges(&mut m, &ring, 1, 0.5, None).unwrap();
        assert_eq!(r.edges.len(), 4);
        assert_eq!(m.faces.len(), 10);
        let c = check(&m);
        assert!(c.closed() && c.bent == 0, "{c}");
        assert!(r.points.iter().all(|&v| m.pos[v as usize].x.abs() < 1e-9));
        // three segments, slid: three loops, all parallel to the YZ plane
        let mut m = cube(20.0, 20.0, 20.0);
        let ring = ring_of(&m, 0);
        let r = connect_edges(&mut m, &ring, 3, 0.3, None).unwrap();
        assert_eq!(r.edges.len(), 12);
        assert!(check(&m).closed());
        let xs: HashSet<i64> = r.points.iter().map(|&v| (m.pos[v as usize].x * 1000.0).round() as i64).collect();
        assert_eq!(xs.len(), 3);
    }

    #[test]
    fn connect_a_face_border_makes_a_cross() {
        let mut m = cube(20.0, 20.0, 20.0);
        let top = (0..6).find(|&f| m.face_normal(f).y > 0.9).unwrap();
        let id = m.faces[top].id;
        let l = m.faces[top].loops[0].clone();
        let es: Vec<(u32, u32)> = (0..4).map(|i| (l[i], l[(i + 1) % 4])).collect();
        let only: HashSet<u32> = [id].into_iter().collect();
        let r = connect_edges(&mut m, &es, 1, 0.5, Some(&only)).unwrap();
        assert_eq!(r.edges.len(), 4);
        // the top in four quads, the sides get a point on their top edge
        assert_eq!(m.faces.len(), 9);
        assert!(check(&m).closed(), "{}", check(&m));
        assert!((m.volume() - 8000.0).abs() < 1e-6);
    }

    #[test]
    fn connect_points() {
        let mut m = cube(20.0, 20.0, 20.0);
        let top = (0..6).find(|&f| m.face_normal(f).y > 0.9).unwrap();
        let l = m.faces[top].loops[0].clone();
        let made = connect_verts(&mut m, &[l[0], l[2]]);
        assert_eq!(made.len(), 1);
        assert_eq!(m.faces.len(), 7);
        assert!(check(&m).closed());
        // two neighbours: nothing
        let made = connect_verts(&mut m, &[l[0], l[1]]);
        assert!(made.is_empty());
    }

    #[test]
    fn border_edges_extruded_and_bridged() {
        let m = plane(20.0, 2);
        let n0 = m.faces.len();
        let b = crate::edit::borders(&m, None);
        assert_eq!(b.len(), 1);
        // one side's two edges out by 5
        let lp = &b[0];
        let side: Vec<(u32, u32)> = (0..lp.len()).map(|i| (lp[i], lp[(i + 1) % lp.len()])).filter(|&(a, c)| m.pos[a as usize].x > 9.99 && m.pos[c as usize].x > 9.99).collect();
        assert_eq!(side.len(), 2);
        let r = extrude_edges(&m, &side, 5.0).unwrap();
        assert_eq!(r.faces.len(), 2);
        assert_eq!(r.mesh.faces.len(), n0 + 2);
        assert!(r.verts.iter().all(|&v| (r.mesh.pos[v as usize].x - 15.0).abs() < 1e-9));
        assert_eq!(check(&r.mesh).bad, 0);
        // inner edges are refused
        let inner: Vec<(u32, u32)> = m.edges().into_iter().filter(|&(a, c)| m.pos[a as usize].x.abs() < 1e-9 && m.pos[c as usize].x.abs() < 1e-9).collect();
        assert!(extrude_edges(&m, &inner, 5.0).is_err());
        // two blocks, their facing faces deleted: the two rims bridged
        let mut t = cube(10.0, 10.0, 10.0);
        let mut o = cube(10.0, 10.0, 10.0);
        o.translate(DVec3::new(30.0, 0.0, 0.0));
        t.append(&o);
        let gone: Vec<u32> = (0..t.faces.len()).filter(|&f| (t.face_centre(f).x - 5.0).abs() < 1e-9 || (t.face_centre(f).x - 25.0).abs() < 1e-9).map(|f| t.faces[f].id).collect();
        assert_eq!(gone.len(), 2);
        t.faces.retain(|f| !gone.contains(&f.id));
        let rims: Vec<(u32, u32)> = crate::edit::borders(&t, None).iter().flat_map(|lp| (0..lp.len()).map(move |i| (lp[i], lp[(i + 1) % lp.len()]))).collect();
        assert_eq!(rims.len(), 8);
        let mut t2 = t.clone();
        let ids = bridge_edges(&mut t2, &rims, 0).unwrap();
        assert_eq!(ids.len(), 4);
        let c = check(&t2);
        assert!(c.closed(), "{c}");
        assert!((t2.volume() - 4000.0).abs() < 1e-6, "{}", t2.volume());
        let ids = bridge_edges(&mut t, &rims, 2).unwrap();
        assert_eq!(ids.len(), 12);
        assert!(check(&t).closed());
        // two open runs: one side's two edges of a plane, the other's
        let mut p = plane(20.0, 2);
        let lp = crate::edit::borders(&p, None)[0].clone();
        let runs: Vec<(u32, u32)> = (0..lp.len()).map(|i| (lp[i], lp[(i + 1) % lp.len()])).filter(|&(a, c)| m.pos[a as usize].x.abs() > 9.99 && m.pos[c as usize].x.abs() > 9.99 && m.pos[a as usize].x * m.pos[c as usize].x > 0.0).collect();
        assert_eq!(runs.len(), 4);
        let ids = bridge_edges(&mut p, &runs, 1).unwrap();
        assert_eq!(ids.len(), 4);
        assert_eq!(check(&p).bad, 0, "{}", check(&p));
    }

    #[test]
    fn faces_bridged_with_divisions() {
        let mut two = cube(10.0, 10.0, 10.0);
        let mut b = cube(10.0, 10.0, 10.0);
        b.translate(DVec3::new(30.0, 0.0, 0.0));
        two.append(&b);
        let facing = |m: &Mesh, x: f64, s: f64| (0..m.faces.len()).find(|&f| m.face_normal(f).x * s > 0.9 && (m.face_centre(f).x - x).abs() < 1e-6).unwrap();
        let (fa, fb) = (facing(&two, 5.0, 1.0), facing(&two, 25.0, -1.0));
        let ids = bridge_faces(&mut two, fa, fb, 3).unwrap();
        assert_eq!(ids.len(), 16);
        assert!(check(&two).closed());
        assert!((two.volume() - (2000.0 + 20.0 * 100.0)).abs() < 1e-6);
    }

    #[test]
    fn an_arch_bridged_on_its_second_storey() {
        // the top cut in three strips along X, the outer two raised twice
        let mut m = cube(30.0, 10.0, 10.0);
        let (lo, hi) = m.bounds().unwrap();
        let top_x: Vec<(u32, u32)> = ring_of(&m, 0).into_iter().filter(|&(a, _)| m.pos[a as usize].y > hi.y - 1e-9).collect();
        assert_eq!(top_x.len(), 2);
        connect_edges(&mut m, &top_x, 2, 0.5, None).unwrap();
        let tops = |m: &Mesh| -> Vec<usize> {
            let up: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.9).collect();
            let l = *up.iter().min_by(|&&a, &&b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
            let r = *up.iter().max_by(|&&a, &&b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
            vec![l, r]
        };
        let ts = tops(&m);
        let r = crate::ops::extrude_plain(&m, &ts, 10.0);
        let mut m = r.mesh;
        let ts = tops(&m);
        let r = crate::ops::extrude_plain(&m, &ts, 10.0);
        m = r.mesh;
        assert!(check(&m).closed());
        let cx = (lo.x + hi.x) * 0.5;
        let walls = |m: &Mesh, y: f64| -> Vec<usize> { (0..m.faces.len()).filter(|&f| m.face_normal(f).x.abs() > 0.9 && (m.face_centre(f).x - cx).abs() < 6.0 && (m.face_centre(f).y - y).abs() < 1e-6).collect() };
        // the first storey's walls stand on the middle strip: refused, said
        let w1 = walls(&m, hi.y + 5.0);
        assert_eq!(w1.len(), 2);
        let mut t = m.clone();
        let e = bridge_faces(&mut t, w1[0], w1[1], 0).unwrap_err();
        assert!(e.contains("already there"), "{e}");
        // the second storey's: an arch, closed, the hollow under it kept
        let w2 = walls(&m, hi.y + 15.0);
        assert_eq!(w2.len(), 2);
        let v0 = m.volume();
        bridge_faces(&mut m, w2[0], w2[1], 2).unwrap();
        let c = check(&m);
        assert!(c.closed() && c.bad == 0, "{c}");
        assert!((m.volume() - (v0 + 10.0 * 10.0 * 10.0)).abs() < 1e-6, "{}", m.volume() - v0);
    }

    #[test]
    fn faces_bridged_as_maya_does() {
        let two = || {
            let mut t = cube(10.0, 10.0, 10.0);
            let mut b = cube(10.0, 10.0, 10.0);
            b.translate(DVec3::new(30.0, 0.0, 0.0));
            t.append(&b);
            t
        };
        let find = |m: &Mesh, n: DVec3, x: f64| (0..m.faces.len()).find(|&f| m.face_normal(f).dot(n) > 0.9 && (m.face_centre(f).x - x).abs() < 5.01).unwrap();
        // two groups (a side and the top of each block): one bridge
        let mut m = two();
        let fs = vec![find(&m, DVec3::X, 0.0), find(&m, DVec3::Y, 0.0), find(&m, -DVec3::X, 30.0), find(&m, DVec3::Y, 30.0)];
        assert!(!bridge_facing(&m, &fs));
        let ids = bridge_regions(&mut m, &fs, 4).unwrap();
        assert_eq!(ids.len(), 6 * 5);
        let c = check(&m);
        assert!(c.closed() && c.bad == 0, "{c}");
        assert!(m.volume() > 2000.0, "{}", m.volume());
        // a face of 4 corners and one of 5: the shorter one gets a point
        let mut m = two();
        let fb = find(&m, -DVec3::X, 30.0);
        let l = m.faces[fb].loops[0].clone();
        split_edge_at(&mut m, l[0], l[1], &[0.5]);
        let fs = vec![find(&m, DVec3::X, 0.0), find(&m, -DVec3::X, 30.0)];
        assert!(bridge_facing(&m, &fs));
        let ids = bridge_regions(&mut m, &fs, 0).unwrap();
        assert_eq!(ids.len(), 5);
        let c = check(&m);
        assert!(c.closed() && c.bad == 0, "{c}");
        assert!((m.volume() - 4000.0).abs() < 1e-6, "{}", m.volume());
        // two tops: a handle arching over the gap
        let mut m = two();
        let fs = vec![find(&m, DVec3::Y, 0.0), find(&m, DVec3::Y, 30.0)];
        assert!(!bridge_facing(&m, &fs));
        bridge_regions(&mut m, &fs, 6).unwrap();
        let c = check(&m);
        assert!(c.closed() && c.bad == 0, "{c}");
        let (_, hi) = m.bounds().unwrap();
        assert!(hi.y > 10.0, "{}", hi.y);
        assert!(m.volume() > 2000.0);
        // one block's top cut in three strips: the outer two make a handle
        // over the middle one, its rows turned along the path
        let mut m = cube(30.0, 10.0, 10.0);
        let (_, hi) = m.bounds().unwrap();
        let top_x: Vec<(u32, u32)> = ring_of(&m, 0).into_iter().filter(|&(a, _)| m.pos[a as usize].y > hi.y - 1e-9).collect();
        connect_edges(&mut m, &top_x, 2, 0.5, None).unwrap();
        let up: Vec<usize> = (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.9).collect();
        let l = *up.iter().min_by(|&&a, &&b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
        let r = *up.iter().max_by(|&&a, &&b| m.face_centre(a).x.total_cmp(&m.face_centre(b).x)).unwrap();
        let v0 = m.volume();
        let ids = bridge_regions(&mut m, &[l, r], 6).unwrap();
        let c = check(&m);
        assert!(c.closed() && c.bad == 0, "{c}");
        assert!(m.volume() > v0, "{} {}", m.volume(), v0);
        // no quad of the handle twisted: each is flat-ish and faces out
        for &id in &ids {
            let f = m.faces.iter().position(|f| f.id == id).unwrap();
            let lp = &m.faces[f].loops[0];
            let d1 = (m.pos[lp[2] as usize] - m.pos[lp[0] as usize]).length();
            let d2 = (m.pos[lp[3] as usize] - m.pos[lp[1] as usize]).length();
            assert!(d1 / d2 < 3.0 && d2 / d1 < 3.0, "a twisted quad: diagonals {d1} {d2}");
        }
        // one group only, or three: refused, said
        let mut m = two();
        let fs = vec![find(&m, DVec3::X, 0.0), find(&m, DVec3::Y, 0.0)];
        assert!(bridge_regions(&mut m, &fs, 0).is_err());
    }

    #[test]
    fn merged_by_distance_and_by_piece() {
        let m0 = cube(20.0, 20.0, 20.0);
        let all: Vec<u32> = (0..8).collect();
        // within 1 mm nothing goes; within 20 everything is one
        assert!(clusters(&m0, &all, 1.0).is_empty());
        assert_eq!(clusters(&m0, &all, 20.0).len(), 1);
        // the top's two front edges' ends by piece: two points merged
        let mut m = m0.clone();
        let es: Vec<(u32, u32)> = ring_of(&m, 2).into_iter().filter(|&(a, _)| m.pos[a as usize].y > 1.0).collect();
        assert_eq!(es.len(), 2);
        let g = pieces(&es);
        assert_eq!(g.len(), 2);
        let kept = merge_groups(&mut m, &g);
        assert_eq!(kept.len(), 2);
        let c = check(&m);
        assert!(c.closed() && c.degenerate == 0, "{c}");
        assert_eq!(m.faces.len(), 5);
        // a quad's two opposite corners made one: parted into two triangles
        let mut m = m0.clone();
        let top = (0..6).find(|&f| m.face_normal(f).y > 0.9).unwrap();
        let l = m.faces[top].loops[0].clone();
        merge_groups(&mut m, &[vec![l[0], l[2]]]);
        assert_eq!(check(&m).degenerate, 0, "{}", check(&m));
    }
}
