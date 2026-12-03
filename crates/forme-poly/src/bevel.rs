//! Bevel: edges cut by a width, rounded in segments (or a flat chamfer),
//! on any polygons, n-gons and faces with holes alike.
//!
//! The work is done vertex by vertex, round the fan of faces about each
//! point (found from the loops, so a hole's rim is a fan like any other).
//! Each point's new places are written `v + w · d` (d fixed for the point),
//! so the width is clamped exactly where two of them would meet:
//! - an edge not bevelled next to a bevelled one: a point slid along it,
//!   where the bevelled edge's offset line crosses it;
//! - between two bevelled edges in one face: their offset lines' crossing.
//! Each bevelled edge becomes a strip of `segments` faces whose profile
//! across is a circular arc (a rational quadratic tangent to both faces) or
//! a straight line (chamfer). At a point where the strips meet: two in line
//! share their profile (a mitre), one ending against one face lays its
//! profile in that face, otherwise a corner face closes the gap (an n-gon;
//! with several segments its middle is filled round a centre put on the
//! round: quads when the count is even, else triangles).

use crate::mesh::{ekey, Corner, Face, Mesh};
use glam::DVec3;
use std::collections::{HashMap, HashSet};

#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct BevelOptions {
    pub width: f64,
    pub segments: usize,
    /// Flat rows instead of a round profile.
    pub chamfer: bool,
}

impl Default for BevelOptions {
    fn default() -> Self {
        BevelOptions { width: 1.0, segments: 1, chamfer: false }
    }
}

pub struct BevelOut {
    pub mesh: Mesh,
    /// The width made (smaller than asked when clamped).
    pub width: f64,
    pub clamped: bool,
    /// The new faces' ids: strips, then corners.
    pub new_faces: Vec<u32>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Item {
    /// The point on edge i (or v itself when nothing slides it).
    Slot(usize),
    /// The point between bevelled edges i and i + 1 in corner i's face.
    Q(usize),
}

/// One fan of faces round a point.
struct Fan {
    v: u32,
    /// Corner i: in face F_i, between edge i (v → a_i, a_i before v in
    /// F_i's loop) and edge i + 1 (v → b_i, after v).
    corners: Vec<Corner>,
    /// a_i for each edge i (u_i: the edge's other end).
    ends: Vec<u32>,
    normals: Vec<DVec3>,
}

/// The fans round each point (a point where two solids touch has two).
fn fans(m: &Mesh) -> Vec<Fan> {
    let mut at: HashMap<u32, Vec<Corner>> = HashMap::new();
    for (fi, f) in m.faces.iter().enumerate() {
        for (li, l) in f.loops.iter().enumerate() {
            for i in 0..l.len() {
                at.entry(l[i]).or_default().push(Corner { face: fi as u32, lp: li as u32, i: i as u32 });
            }
        }
    }
    let prev_next = |c: &Corner| -> (u32, u32) {
        let l = &m.faces[c.face as usize].loops[c.lp as usize];
        let n = l.len();
        (l[(c.i as usize + n - 1) % n], l[(c.i as usize + 1) % n])
    };
    let mut out = Vec::new();
    let mut keys: Vec<u32> = at.keys().copied().collect();
    keys.sort_unstable();
    for v in keys {
        let cs = &at[&v];
        let mut by_prev: HashMap<u32, usize> = HashMap::new();
        for (k, c) in cs.iter().enumerate() {
            by_prev.insert(prev_next(c).0, k);
        }
        let mut used = vec![false; cs.len()];
        for start in 0..cs.len() {
            if used[start] {
                continue;
            }
            let mut order = Vec::new();
            let mut k = start;
            let mut closed = false;
            loop {
                if used[k] {
                    closed = k == start;
                    break;
                }
                used[k] = true;
                order.push(k);
                let (_, b) = prev_next(&cs[k]);
                match by_prev.get(&b) {
                    Some(&n) => k = n,
                    None => break,
                }
            }
            let corners: Vec<Corner> = order.iter().map(|&k| cs[k]).collect();
            let ends: Vec<u32> = corners.iter().map(|c| prev_next(c).0).collect();
            let normals = corners.iter().map(|c| m.face_normal(c.face as usize)).collect();
            if closed {
                out.push(Fan { v, corners, ends, normals });
            } else {
                // an open fan (a border): marked by no normals; left as it is
                out.push(Fan { v, corners, ends, normals: Vec::new() });
            }
        }
    }
    out
}

fn profile_points(l: DVec3, r: DVec3, mid: DVec3, seg: usize, chamfer: bool) -> Vec<DVec3> {
    if seg <= 1 {
        return vec![l, r];
    }
    if chamfer {
        return (0..=seg).map(|k| l.lerp(r, k as f64 / seg as f64)).collect();
    }
    let (a, b) = (l - mid, r - mid);
    let beta = a.angle_between(b);
    if !beta.is_finite() || a.length() < 1e-12 || b.length() < 1e-12 || beta > std::f64::consts::PI - 1e-6 {
        return (0..=seg).map(|k| l.lerp(r, k as f64 / seg as f64)).collect();
    }
    let w = (beta * 0.5).sin();
    let eval = |t: f64| {
        let (b0, b1, b2) = ((1.0 - t) * (1.0 - t), 2.0 * t * (1.0 - t) * w, t * t);
        (l * b0 + mid * b1 + r * b2) / (b0 + b1 + b2)
    };
    // even steps along the arc
    let n = 96;
    let dense: Vec<DVec3> = (0..=n).map(|k| eval(k as f64 / n as f64)).collect();
    let mut acc = vec![0.0];
    for k in 1..=n {
        acc.push(acc[k - 1] + (dense[k] - dense[k - 1]).length());
    }
    let total = acc[n].max(1e-300);
    let mut out = vec![l];
    let mut j = 0;
    for k in 1..seg {
        let s = total * k as f64 / seg as f64;
        while j + 1 < n && acc[j + 1] < s {
            j += 1;
        }
        let f = ((s - acc[j]) / (acc[j + 1] - acc[j]).max(1e-300)).clamp(0.0, 1.0);
        out.push(dense[j].lerp(dense[j + 1], f));
    }
    out.push(r);
    out
}

/// Bevels these edges (pairs of vertex indices, either way round).
pub fn bevel(m: &Mesh, edges: &[(u32, u32)], opt: BevelOptions) -> Result<BevelOut, String> {
    let seg = opt.segments.clamp(1, 64);
    let sel: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    if sel.is_empty() || opt.width <= 0.0 {
        return Err("nothing to bevel".into());
    }
    let topo = m.topo();
    // only edges with a face on each side (two different faces)
    let sel: HashSet<(u32, u32)> = sel
        .into_iter()
        .filter(|&(a, b)| match (topo.half.get(&(a, b)), topo.half.get(&(b, a))) {
            (Some(c), Some(d)) => c.face != d.face || c.lp != d.lp,
            _ => false,
        })
        .collect();
    if sel.is_empty() {
        return Err("those edges are open borders".into());
    }
    let all = fans(m);
    // per fan: unit displacement of each item
    struct Plan {
        fan: usize,
        bev: Vec<bool>,
        dirs: Vec<DVec3>,
        slot_d: Vec<Option<DVec3>>,
        q_d: Vec<Option<DVec3>>,
    }
    let mut plans: Vec<Plan> = Vec::new();
    for (fi, fan) in all.iter().enumerate() {
        let k = fan.corners.len();
        let bev: Vec<bool> = fan.ends.iter().map(|&u| sel.contains(&ekey(fan.v, u))).collect();
        if !bev.iter().any(|&b| b) {
            continue;
        }
        if fan.normals.is_empty() {
            return Err("a bevelled edge ends on an open border".into());
        }
        let pv = m.pos[fan.v as usize];
        let dirs: Vec<DVec3> = fan.ends.iter().map(|&u| (m.pos[u as usize] - pv).normalize_or_zero()).collect();
        let nx = |i: usize| (i + 1) % k;
        let pr = |i: usize| (i + k - 1) % k;
        let mut slot_d = vec![None; k];
        let mut q_d = vec![None; k];
        for i in 0..k {
            if !bev[i] && (bev[pr(i)] || bev[nx(i)]) {
                let mut ts = Vec::new();
                if bev[pr(i)] {
                    // corner i-1's face holds a_{i-1} → v: inward = dir × N
                    let n = dirs[pr(i)].cross(fan.normals[pr(i)]);
                    ts.push(dirs[i].dot(n));
                }
                if bev[nx(i)] {
                    // corner i's face holds v → a_{i+1}: inward = N × dir
                    let n = fan.normals[i].cross(dirs[nx(i)]);
                    ts.push(dirs[i].dot(n));
                }
                let t = ts.iter().map(|&c| 1.0 / c.max(0.05)).sum::<f64>() / ts.len() as f64;
                slot_d[i] = Some(dirs[i] * t.min(20.0));
            }
            if bev[i] && bev[nx(i)] {
                let n = fan.normals[i];
                let na = dirs[i].cross(n);
                let nb = n.cross(dirs[nx(i)]);
                let den = dirs[i].dot(nb);
                let x = if den.abs() < 1e-9 { 0.0 } else { (1.0 - na.dot(nb)) / den };
                q_d[i] = Some(dirs[i] * x.clamp(-20.0, 20.0) + na);
            }
        }
        plans.push(Plan { fan: fi, bev, dirs, slot_d, q_d });
    }
    // the clamp: along every edge, the two ends' advance
    let mut adv: HashMap<(u32, u32), f64> = HashMap::new(); // (v, u): v-end advance along v→u per unit width
    for p in &plans {
        let fan = &all[p.fan];
        let k = fan.corners.len();
        for i in 0..k {
            let u = fan.ends[i];
            let mut a: f64 = 0.0;
            if let Some(d) = p.slot_d[i] {
                a = a.max(d.dot(p.dirs[i]));
            }
            if p.bev[i] {
                let l = if p.bev[(i + k - 1) % k] { p.q_d[(i + k - 1) % k] } else { p.slot_d[(i + k - 1) % k] };
                let r = if p.bev[(i + 1) % k] { p.q_d[i] } else { p.slot_d[(i + 1) % k] };
                for d in [l, r].into_iter().flatten() {
                    a = a.max(d.dot(p.dirs[i]));
                }
            }
            let e = adv.entry((fan.v, u)).or_insert(0.0);
            *e = e.max(a);
        }
    }
    // each point its own width (Maya's clamp is local too): a short edge
    // somewhere (two holes crossing) holds back only its own ends; along
    // every edge the two ends' advances still stay short of meeting
    let mut wv: HashMap<u32, f64> = HashMap::new();
    for (&(v, u), &a) in &adv {
        let b = adv.get(&(u, v)).copied().unwrap_or(0.0);
        let lim = if a + b > 1e-12 { 0.98 * (m.pos[u as usize] - m.pos[v as usize]).length() / (a + b) } else { f64::MAX };
        for x in [v, u] {
            let e = wv.entry(x).or_insert(opt.width);
            *e = e.min(lim);
        }
    }
    let w = wv.values().copied().fold(opt.width, f64::min);
    let clamped = w < opt.width;
    if w <= 1e-9 {
        return Err("no room to bevel there".into());
    }
    let width_at = |v: u32| wv.get(&v).copied().unwrap_or(opt.width);

    // build
    let mut out = m.clone();
    let mut new_faces = Vec::new();
    // replacements of corners, and each bevelled half-edge's profile at its start
    let mut repl: HashMap<Corner, Vec<u32>> = HashMap::new();
    let mut prof: HashMap<(u32, u32), Vec<u32>> = HashMap::new();
    let mut patches: Vec<(Vec<u32>, DVec3, u16, u32, Option<Vec<Vec<u32>>>)> = Vec::new();
    let normals_of = |_m: &Mesh, v: u32| -> Vec<DVec3> { all.iter().filter(|f| f.v == v).flat_map(|f| f.normals.iter().copied()).collect() };
    for p in &plans {
        let fan = &all[p.fan];
        let k = fan.corners.len();
        let v = fan.v;
        let w = width_at(v);
        let pv = m.pos[v as usize];
        let nx = |i: usize| (i + 1) % k;
        let pr = |i: usize| (i + k - 1) % k;
        let mut slot = vec![v; k];
        let mut q = vec![u32::MAX; k];
        for i in 0..k {
            if let Some(d) = p.slot_d[i] {
                slot[i] = out.add_vert(pv + d * w);
            }
            if let Some(d) = p.q_d[i] {
                q[i] = out.add_vert(pv + d * w);
            }
        }
        let nb = p.bev.iter().filter(|&&b| b).count();
        let items: Vec<Item> = (0..k).flat_map(|i| {
            let mut it = Vec::new();
            if !p.bev[i] {
                it.push(Item::Slot(i));
            }
            if p.bev[i] && p.bev[nx(i)] {
                it.push(Item::Q(i));
            }
            it
        }).collect();
        let vid = |it: Item| match it {
            Item::Slot(i) => slot[i],
            Item::Q(i) => q[i],
        };
        let mitre = nb == 2 && items.len() == 2;
        let endcap = nb == 1 && k == 3;
        // profiles of the bevelled edges at v, from L to R
        let mut shared: HashMap<(u32, u32), Vec<u32>> = HashMap::new();
        for i in 0..k {
            if !p.bev[i] {
                continue;
            }
            let l = if p.bev[pr(i)] { q[pr(i)] } else { slot[pr(i)] };
            let r = if p.bev[nx(i)] { q[i] } else { slot[nx(i)] };
            let ids = if let Some(s) = shared.get(&(r, l)) {
                s.iter().rev().copied().collect()
            } else {
                let (pl, prr) = (out.pos[l as usize], out.pos[r as usize]);
                let pts = end_profile(pv, p.dirs[i], pl, prr, seg, opt.chamfer, mitre || endcap);
                let mut ids = vec![l];
                for &pt in &pts[1..pts.len() - 1] {
                    ids.push(out.add_vert(pt));
                }
                ids.push(r);
                if mitre {
                    shared.insert((l, r), ids.clone());
                }
                ids
            };
            prof.insert((v, fan.ends[i]), ids);
        }
        // the faces' corners
        for i in 0..k {
            let seq: Vec<u32> = match (p.bev[i], p.bev[nx(i)]) {
                (true, true) => vec![q[i]],
                (true, false) => vec![slot[nx(i)]],
                (false, true) => vec![slot[i]],
                (false, false) => {
                    let mut s = vec![slot[i]];
                    if endcap {
                        // the one bevelled edge's profile, laid in this face
                        let j = (0..k).find(|&j| p.bev[j]).unwrap();
                        let pf = &prof[&(v, fan.ends[j])];
                        // from R (slot j+1 = slot i here) back to L
                        for &x in pf[1..pf.len() - 1].iter().rev() {
                            s.push(x);
                        }
                    }
                    if slot[nx(i)] != slot[i] {
                        s.push(slot[nx(i)]);
                    }
                    s
                }
            };
            repl.insert(fan.corners[i], seq);
        }
        // the corner face
        if !mitre && !endcap {
            let mut lp: Vec<u32> = Vec::new();
            for i in 0..k {
                if p.bev[i] {
                    let pf = &prof[&(v, fan.ends[i])];
                    lp.extend_from_slice(&pf[1..pf.len() - 1]);
                } else {
                    lp.push(slot[i]);
                }
                if p.bev[i] && p.bev[nx(i)] {
                    lp.push(q[i]);
                }
            }
            lp.dedup();
            while lp.len() > 1 && lp.first() == lp.last() {
                lp.pop();
            }
            let _ = &items;
            let _ = vid;
            if lp.len() >= 3 {
                let around: DVec3 = fan.normals.iter().sum();
                let mat = m.faces[fan.corners[0].face as usize].mat;
                // every edge there bevelled: the patch's sides are the
                // profiles, side i from q[i-1] to q[i]
                let sides = (nb == k && k >= 3).then(|| (0..k).map(|i| prof[&(v, fan.ends[i])].clone()).collect::<Vec<_>>());
                patches.push((lp, around, mat, v, sides));
            }
        }
    }
    // the faces, their corners replaced
    for (fi, f) in m.faces.iter().enumerate() {
        let mut loops = Vec::new();
        for (li, l) in f.loops.iter().enumerate() {
            let mut nl = Vec::with_capacity(l.len() + 4);
            for (i, &v) in l.iter().enumerate() {
                match repl.get(&Corner { face: fi as u32, lp: li as u32, i: i as u32 }) {
                    Some(s) => nl.extend_from_slice(s),
                    None => nl.push(v),
                }
            }
            nl.dedup();
            while nl.len() > 1 && nl.first() == nl.last() {
                nl.pop();
            }
            loops.push(nl);
        }
        out.faces[fi] = Face { loops, id: f.id, mat: f.mat };
    }
    // strips
    let mut done: HashSet<(u32, u32)> = HashSet::new();
    for &(a, b) in &sel {
        if !done.insert((a, b)) {
            continue;
        }
        let (Some(pa), Some(pb)) = (prof.get(&(a, b)), prof.get(&(b, a))) else {
            return Err("a bevelled edge's end was not found".into());
        };
        let mat = topo.half.get(&(a, b)).map(|c| m.faces[c.face as usize].mat).unwrap_or(0);
        let s = pa.len() - 1;
        for kk in 0..s {
            let quad = vec![pa[kk], pa[kk + 1], pb[s - kk - 1], pb[s - kk]];
            let mut q2 = quad.clone();
            q2.dedup();
            if q2.first() == q2.last() {
                q2.pop();
            }
            if q2.len() >= 3 {
                let id = out.new_id();
                out.faces.push(Face { loops: vec![q2], id, mat });
                new_faces.push(id);
            }
        }
    }
    // corners, turned to face out
    for (mut lp, around, mat, v, sides) in patches {
        let pv = m.pos[v as usize];
        let w = width_at(v);
        if let Some(sides) = sides.filter(|s| seg >= 2 && s.iter().all(|x| x.len() == seg + 1)) {
            corner_grid(&mut out, &sides, seg, around, mat, if opt.chamfer { None } else { round_centre(&normals_of(m, v), pv, w) }, &mut new_faces);
            continue;
        }
        let n = out.loop_normal(&lp);
        if n.dot(around) < 0.0 {
            lp.reverse();
        }
        if seg >= 2 && lp.len() >= 5 {
            // an irregular corner: a fan round its middle, put on the
            // round's sphere when there is one
            let pts: Vec<DVec3> = lp.iter().map(|&i| out.pos[i as usize]).collect();
            let c = pts.iter().copied().sum::<DVec3>() / pts.len() as f64;
            let mut centre = c;
            if !opt.chamfer {
                if let Some(o) = round_centre(&normals_of(m, v), pv, w) {
                    let r = pts.iter().map(|p| (*p - o).length()).sum::<f64>() / pts.len() as f64;
                    if let Some(d) = (c - o).try_normalize() {
                        centre = o + d * r;
                    }
                }
            }
            let ci = out.add_vert(centre);
            let n = lp.len();
            for i in 0..n {
                let tri = vec![lp[i], lp[(i + 1) % n], ci];
                let id = out.new_id();
                out.faces.push(Face { loops: vec![tri], id, mat });
                new_faces.push(id);
            }
        } else {
            let id = out.new_id();
            out.faces.push(Face { loops: vec![lp], id, mat });
            new_faces.push(id);
        }
    }
    out.tidy();
    out.compact();
    Ok(BevelOut { mesh: out, width: w, clamped, new_faces })
}

/// A corner where k bevelled edges meet, filled as Maya does: n even, k
/// grids of (n / 2)² quads round a pole in the middle; n odd, k grids of
/// ((n - 1) / 2)², a strip between each two and a k-sided face in the
/// middle. `sides[i]` runs from corner q(i-1) to q(i), n segments. The
/// inside points are put on the round's sphere (about `o`) when there is
/// one, else left on the Coons patch of the sides (a chamfer: flat).
fn corner_grid(out: &mut Mesh, sides: &[Vec<u32>], n: usize, around: DVec3, mat: u16, o: Option<DVec3>, new_faces: &mut Vec<u32>) {
    let k = sides.len();
    let bpts: Vec<DVec3> = sides.iter().flatten().map(|&i| out.pos[i as usize]).collect();
    let mid = bpts.iter().copied().sum::<DVec3>() / bpts.len() as f64;
    // the sphere's radius from the corners q (they lie in the faces, at the
    // width from the centre; the profiles between them are on the edges'
    // rounds, a little outside it)
    let r = o.map(|o| sides.iter().map(|x| (out.pos[x[n] as usize] - o).length()).sum::<f64>() / k as f64);
    let onto = |p: DVec3| -> DVec3 {
        match (o, r) {
            (Some(o), Some(r)) => match (p - o).try_normalize() {
                Some(d) => o + d * r,
                None => p,
            },
            _ => p,
        }
    };
    let pos = |out: &Mesh, i: u32| out.pos[i as usize];
    let m = n / 2;
    let odd = n % 2 == 1;
    let qpt = |out: &Mesh, i: usize| pos(out, sides[i][n]); // corner q(i)
    // a line of `segs` from a to b, its inner points new (on the sphere)
    let line = |out: &mut Mesh, a: u32, b: u32, segs: usize| -> Vec<u32> {
        let (pa, pb) = (pos(out, a), pos(out, b));
        let mut ids = vec![a];
        for j in 1..segs {
            let t = j as f64 / segs as f64;
            ids.push(out.add_vert(onto(pa.lerp(pb, t))));
        }
        ids.push(b);
        ids
    };
    // every face below runs the sides' way round; turned over all
    // together when that loop faces in (one by one, a saddle's would not
    // agree)
    let lp: Vec<u32> = sides.iter().flat_map(|x| x[..n].iter().copied()).collect();
    let flip = out.loop_normal(&lp).dot(around) < 0.0;
    let mut face = |out: &mut Mesh, mut l: Vec<u32>| {
        l.dedup();
        if l.len() > 1 && l.first() == l.last() {
            l.pop();
        }
        if l.len() < 3 {
            return;
        }
        if flip {
            l.reverse();
        }
        let id = out.new_id();
        out.faces.push(Face { loops: vec![l], id, mat });
        new_faces.push(id);
    };
    // the grid between four sides: g[a][b], a = 0..p, b = 0..q;
    // bottom g[a][0], top g[a][q], left g[0][b], right g[p][b]
    let grid = |out: &mut Mesh, bottom: &[u32], top: &[u32], left: &[u32], right: &[u32], face: &mut dyn FnMut(&mut Mesh, Vec<u32>)| {
        let (p, q) = (bottom.len() - 1, left.len() - 1);
        let c00 = pos(out, bottom[0]);
        let cp0 = pos(out, bottom[p]);
        let c0q = pos(out, top[0]);
        let cpq = pos(out, top[p]);
        let mut g = vec![vec![0u32; q + 1]; p + 1];
        for a in 0..=p {
            for b in 0..=q {
                g[a][b] = if b == 0 {
                    bottom[a]
                } else if b == q {
                    top[a]
                } else if a == 0 {
                    left[b]
                } else if a == p {
                    right[b]
                } else {
                    let (s, t) = (a as f64 / p as f64, b as f64 / q as f64);
                    let x = pos(out, left[b]) * (1.0 - s) + pos(out, right[b]) * s + pos(out, bottom[a]) * (1.0 - t) + pos(out, top[a]) * t
                        - (c00 * (1.0 - s) * (1.0 - t) + cp0 * s * (1.0 - t) + c0q * (1.0 - s) * t + cpq * s * t);
                    out.add_vert(onto(x))
                };
            }
        }
        for a in 0..p {
            for b in 0..q {
                face(out, vec![g[a][b], g[a + 1][b], g[a + 1][b + 1], g[a][b + 1]]);
            }
        }
    };
    if !odd {
        // the pole, and a spoke from each side's middle to it
        let c = out.add_vert(onto(mid));
        let spokes: Vec<Vec<u32>> = (0..k).map(|i| line(out, sides[i][m], c, m)).collect(); // M_i → C
        for i in 0..k {
            let j = (i + 1) % k;
            // corners C, M_i, q_i, M_j: bottom C → M_i, right M_i → q_i,
            // left C → M_j, top M_j → q_i
            let bottom: Vec<u32> = spokes[i].iter().rev().copied().collect();
            let right: Vec<u32> = sides[i][m..=n].to_vec();
            let left: Vec<u32> = spokes[j].iter().rev().copied().collect();
            let top: Vec<u32> = sides[j][..=m].iter().rev().copied().collect();
            grid(out, &bottom, &top, &left, &right, &mut face);
        }
    } else {
        // the middle face's corners, one towards each corner q
        let f = 0.5 / (m as f64 + 0.5);
        let d: Vec<u32> = (0..k).map(|i| {
            let q = qpt(out, i);
            out.add_vert(onto(mid.lerp(q, f)))
        }).collect();
        // spokes A_i = side i's [m + 1] → D_i, B_i = side i+1's [m] → D_i
        let sa: Vec<Vec<u32>> = (0..k).map(|i| line(out, sides[i][m + 1], d[i], m)).collect();
        let sb: Vec<Vec<u32>> = (0..k).map(|i| line(out, sides[(i + 1) % k][m], d[i], m)).collect();
        for i in 0..k {
            let j = (i + 1) % k;
            if m >= 1 {
                // corners D_i, A_i, q_i, B_i
                let bottom: Vec<u32> = sa[i].iter().rev().copied().collect(); // D → A
                let right: Vec<u32> = sides[i][m + 1..=n].to_vec(); // A → q
                let left: Vec<u32> = sb[i].iter().rev().copied().collect(); // D → B
                let top: Vec<u32> = sides[j][..=m].iter().rev().copied().collect(); // B → q
                grid(out, &bottom, &top, &left, &right, &mut face);
            }
            // the strip on side j: between B_i (side j's [m] → D_i) and
            // A_j (side j's [m + 1] → D_j)
            for t in 0..m {
                face(out, vec![sb[i][t], sa[j][t], sa[j][t + 1], sb[i][t + 1]]);
            }
        }
        face(out, d.clone());
    }
}

/// The point `w` inside every plane through `p` with these outward normals
/// (least squares); None when they do not hold it (all parallel).
fn round_centre(normals: &[DVec3], p: DVec3, w: f64) -> Option<DVec3> {
    let mut a = glam::DMat3::ZERO;
    let mut b = DVec3::ZERO;
    let mut uniq: Vec<DVec3> = Vec::new();
    for &n in normals {
        if uniq.iter().any(|u| u.dot(n) > 1.0 - 1e-6) {
            continue;
        }
        uniq.push(n);
        a += glam::DMat3::from_cols(n * n.x, n * n.y, n * n.z);
        b += n * -w;
    }
    if a.determinant().abs() < 1e-6 {
        return None;
    }
    Some(p + a.inverse() * b)
}

/// The profile at an edge's end: the round's cross-section square to the
/// edge (an arc about the edge's line, so tangent to both faces), each of
/// its points pushed along the edge onto the end's plane (through the old
/// point and the profile's two ends). So the strip's rows run straight
/// along the edge and its quads stay flat, at a mitre or against a face.
///
/// At a corner where three or more rounds meet (`through_v` false), the
/// end's plane is the one through the profile's ends as square to the
/// edge as it can be: through the old point it would lean back towards
/// it and the corner patch between the three profiles became a star.
fn end_profile(v: DVec3, dir: DVec3, l: DVec3, r: DVec3, seg: usize, chamfer: bool, through_v: bool) -> Vec<DVec3> {
    if chamfer || seg <= 1 {
        return profile_points(l, r, v, seg, true);
    }
    let lp = l - dir * (l - v).dot(dir);
    let rp = r - dir * (r - v).dot(dir);
    let cross = profile_points(lp, rp, v, seg, false);
    let mut nm = (l - v).cross(r - v);
    if nm.length() < 1e-9 * ((l - v).length() * (r - v).length()).max(1e-30) {
        nm = dir;
    }
    let mut at = v;
    if !through_v {
        let c = r - l;
        nm = if c.length_squared() > 1e-18 { dir - c * (dir.dot(c) / c.length_squared()) } else { dir };
        at = l;
    }
    let den = dir.dot(nm);
    let mut out: Vec<DVec3> = cross
        .iter()
        .map(|&q| if den.abs() < 1e-12 { q } else { q - dir * ((q - at).dot(nm) / den) })
        .collect();
    out[0] = l;
    *out.last_mut().unwrap() = r;
    out
}
