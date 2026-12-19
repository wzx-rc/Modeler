//! Extrude, inset, multicut: on n-gons with holes.
//!
//! Extrude on a closed mesh is a boolean (Romain: "tu fais un shift, tu peux
//! extruder vers l'intérieur. Ça va soustraire de façon naturelle"): the
//! faces swept out are added (Union), swept in are taken away (Sub), so a
//! push that goes through the part or into another part of it stays a clean
//! solid. The swept faces keep their ids (the pushed face is still "the
//! face", out at its top or down at the pocket's floor). On an open mesh
//! (a sheet) it is the plain extrusion with side walls.

use crate::boolean::{boolean_keep, Op};
use crate::mesh::{check, Face, Mesh};
use glam::DVec3;
use crate::{HashMap, HashSet};

/// Each vertex of the region: the way it moves (unit), scaled so faces stay
/// parallel to themselves (Maya's Keep Faces Together).
fn region_dirs(m: &Mesh, faces: &[usize]) -> HashMap<u32, DVec3> {
    let mut acc: HashMap<u32, Vec<DVec3>> = HashMap::default();
    for &f in faces {
        let n = m.face_normal(f);
        for v in m.faces[f].corners() {
            let e = acc.entry(v).or_default();
            if !e.iter().any(|x| x.dot(n) > 1.0 - 1e-9) {
                e.push(n);
            }
        }
    }
    acc.into_iter()
        .map(|(v, ns)| {
            let s: DVec3 = ns.iter().sum();
            let d = s.normalize_or_zero();
            let c = ns.iter().map(|n| n.dot(d)).fold(1.0, f64::min).max(0.3);
            (v, d / c)
        })
        .collect()
}

/// The region's border half-edges (a → b in a region face, b → a not).
fn region_border(m: &Mesh, faces: &[usize]) -> Vec<(u32, u32)> {
    let set: HashSet<usize> = faces.iter().copied().collect();
    let t = m.topo();
    let mut out = Vec::new();
    for &f in faces {
        for l in &m.faces[f].loops {
            for i in 0..l.len() {
                let (a, b) = (l[i], l[(i + 1) % l.len()]);
                let other = t.half.get(&(b, a)).map(|c| c.face as usize);
                if other.map(|o| !set.contains(&o)).unwrap_or(true) {
                    out.push((a, b));
                }
            }
        }
    }
    out
}

/// The solid the region sweeps from 0 to `d` along its normals (d < 0:
/// into the part). Its faces: the far end (the region's ids), the near end
/// (`near_id`, turned back), the walls (new ids from `next`).
fn swept(m: &Mesh, faces: &[usize], d: f64, next: &mut u32) -> Mesh {
    let dirs = region_dirs(m, faces);
    let mut t = Mesh::new();
    let mut near: HashMap<u32, u32> = HashMap::default();
    let mut far: HashMap<u32, u32> = HashMap::default();
    let mut vs: Vec<u32> = dirs.keys().copied().collect();
    vs.sort_unstable();
    for v in vs {
        let p = m.pos[v as usize];
        near.insert(v, t.add_vert(p));
        far.insert(v, t.add_vert(p + dirs[&v] * d));
    }
    let out = d > 0.0;
    for &f in faces {
        let src = &m.faces[f];
        let far_loops: Vec<Vec<u32>> = src.loops.iter().map(|l| l.iter().map(|v| far[v]).collect()).collect();
        let mut near_loops: Vec<Vec<u32>> = src.loops.iter().map(|l| l.iter().map(|v| near[v]).collect()).collect();
        for l in &mut near_loops {
            l.reverse();
        }
        // out: far end faces out, near end turned back; in: the other way
        let (mut a, mut b) = (far_loops, near_loops);
        if !out {
            for l in a.iter_mut().chain(b.iter_mut()) {
                l.reverse();
            }
        }
        t.faces.push(Face { loops: a, id: src.id, mat: src.mat });
        let id = *next;
        *next += 1;
        t.faces.push(Face { loops: b, id, mat: src.mat });
    }
    let mat = faces.first().map(|&f| m.faces[f].mat).unwrap_or(0);
    for (a, b) in region_border(m, faces) {
        let mut w = vec![near[&a], near[&b], far[&b], far[&a]];
        if !out {
            w.reverse();
        }
        let id = *next;
        *next += 1;
        t.faces.push(Face { loops: vec![w], id, mat });
    }
    t.next_id = *next;
    t
}

pub struct ExtrudeOut {
    pub mesh: Mesh,
    /// The pushed faces (same ids as before) and the new walls.
    pub tops: Vec<u32>,
    pub walls: Vec<u32>,
    /// Made by a boolean (a closed part) or by the plain extrusion.
    pub boolean: bool,
}

/// The plain extrusion: the region's points moved, walls along its border.
pub fn extrude_plain(m: &Mesh, faces: &[usize], d: f64) -> ExtrudeOut {
    let dirs = region_dirs(m, faces);
    let mut out = m.clone();
    let mut moved: HashMap<u32, u32> = HashMap::default();
    let mut vs: Vec<u32> = dirs.keys().copied().collect();
    vs.sort_unstable();
    for v in vs {
        moved.insert(v, out.add_vert(m.pos[v as usize] + dirs[&v] * d));
    }
    let border = region_border(m, faces);
    let mut tops = Vec::new();
    for &f in faces {
        for l in &mut out.faces[f].loops {
            for v in l.iter_mut() {
                *v = moved[v];
            }
        }
        tops.push(out.faces[f].id);
    }
    let mat = faces.first().map(|&f| m.faces[f].mat).unwrap_or(0);
    let mut walls = Vec::new();
    for (a, b) in border {
        let w = vec![a, b, moved[&b], moved[&a]];
        walls.push(out.add_face(vec![w], mat));
    }
    ExtrudeOut { mesh: out, tops, walls, boolean: false }
}

/// Extrude these faces by `d` (mm along their normals; negative: in).
pub fn extrude(m: &Mesh, faces: &[usize], d: f64) -> ExtrudeOut {
    if faces.is_empty() || d.abs() < 1e-12 {
        return ExtrudeOut { mesh: m.clone(), tops: vec![], walls: vec![], boolean: false };
    }
    let closed = check(m).closed();
    if closed {
        let mut next = m.next_id.max(1);
        let tool = swept(m, faces, d, &mut next);
        let ids: HashSet<u32> = faces.iter().map(|&f| m.faces[f].id).collect();
        // the part without the pushed faces' old ids clashing: the tool's
        // far end carries them; the part's own copies vanish in the boolean
        let op = if d > 0.0 { Op::Union } else { Op::Sub };
        if let Ok(mut r) = boolean_keep(m, &tool, op) {
            r.next_id = r.next_id.max(next);
            let tops: Vec<u32> = ids.iter().copied().filter(|id| r.faces.iter().any(|f| f.id == *id)).collect();
            let walls: Vec<u32> = r.faces.iter().map(|f| f.id).filter(|&id| id >= m.next_id).collect();
            return ExtrudeOut { mesh: r, tops, walls, boolean: true };
        }
    }
    extrude_plain(m, faces, d)
}

/// Maya's Extrude Offset (Forme's inset dot): the region's border points
/// moved in along its faces by `w` mm, each by the mitre of its two border
/// edges (the faces kept together: the points inside stay), so the top is
/// made smaller and the walls lean in. Clamped where a border edge would
/// turn over or a point pass the next one inside; returns the width made.
pub fn offset_region(m: &mut Mesh, faces: &[usize], w: f64) -> f64 {
    if faces.is_empty() || w <= 0.0 {
        return 0.0;
    }
    let border = region_border(m, faces);
    let face_of: HashMap<(u32, u32), usize> = faces
        .iter()
        .flat_map(|&f| m.faces[f].loops.iter().flat_map(move |l| (0..l.len()).map(move |i| ((l[i], l[(i + 1) % l.len()]), f))))
        .collect();
    let mut inc: HashMap<u32, Vec<u32>> = HashMap::default();
    let mut out: HashMap<u32, Vec<u32>> = HashMap::default();
    for &(a, b) in &border {
        out.entry(a).or_default().push(b);
        inc.entry(b).or_default().push(a);
    }
    let on_border: HashSet<u32> = border.iter().flat_map(|&(a, b)| [a, b]).collect();
    let mut dirs: HashMap<u32, DVec3> = HashMap::default();
    let mut vs: Vec<u32> = out.keys().copied().collect();
    vs.sort_unstable();
    for v in vs {
        // a point the border passes twice (a pinch) stays
        let (Some([a]), Some([b])) = (inc.get(&v).map(|x| x.as_slice()), out.get(&v).map(|x| x.as_slice())) else { continue };
        let (a, b) = (*a, *b);
        let p = |x: u32| m.pos[x as usize];
        let na = face_of.get(&(a, v)).map(|&f| m.face_normal(f)).unwrap_or(DVec3::Z);
        let nb = face_of.get(&(v, b)).map(|&f| m.face_normal(f)).unwrap_or(na);
        let n1 = na.cross(p(v) - p(a)).normalize_or_zero();
        let n2 = nb.cross(p(b) - p(v)).normalize_or_zero();
        let mi = (n1 + n2).normalize_or(n1);
        let c = mi.dot(n1).max(0.2);
        dirs.insert(v, mi / c);
    }
    // the clamp
    let mut tmax = f64::MAX;
    for &(a, b) in &border {
        let (Some(da), Some(db)) = (dirs.get(&a), dirs.get(&b)) else { continue };
        let e = m.pos[b as usize] - m.pos[a as usize];
        let s = -(*db - *da).dot(e);
        if s > 1e-12 {
            tmax = tmax.min(0.98 * e.length_squared() / s);
        }
    }
    for &f in faces {
        for l in &m.faces[f].loops {
            let k = l.len();
            for i in 0..k {
                let v = l[i];
                let Some(d) = dirs.get(&v) else { continue };
                for u in [l[(i + 1) % k], l[(i + k - 1) % k]] {
                    if on_border.contains(&u) {
                        continue;
                    }
                    // a point inside: not passed
                    let reach = (m.pos[u as usize] - m.pos[v as usize]).dot(*d) / d.length_squared().max(1e-12);
                    if reach > 1e-9 {
                        tmax = tmax.min(0.9 * reach);
                    }
                }
            }
        }
    }
    let w = w.min(tmax);
    for (v, d) in dirs {
        m.pos[v as usize] += d * w;
    }
    w
}

pub struct InsetOut {
    pub mesh: Mesh,
    /// The inner faces (same ids) and the rings' faces.
    pub inner: Vec<u32>,
    pub ring: Vec<u32>,
    pub width: f64,
    pub clamped: bool,
}

/// Each face inset on its own by `t` (its outline in, its holes out).
pub fn inset(m: &Mesh, faces: &[usize], t: f64) -> InsetOut {
    // the moves, per (face, vertex): mitre in the face's plane, per unit
    let mut plans: Vec<(usize, Vec<Vec<DVec3>>)> = Vec::new();
    let mut tmax = f64::MAX;
    for &f in faces {
        let n = m.face_normal(f);
        let mut lps = Vec::new();
        for l in &m.faces[f].loops {
            let k = l.len();
            let p = |i: usize| m.pos[l[i % k] as usize];
            let mut ds = Vec::with_capacity(k);
            for i in 0..k {
                let (a, v, b) = (p(i + k - 1), p(i), p(i + 1));
                let n1 = n.cross(v - a).normalize_or_zero();
                let n2 = n.cross(b - v).normalize_or_zero();
                let mi = (n1 + n2).normalize_or(n1);
                let c = mi.dot(n1).max(0.2);
                ds.push(mi / c);
            }
            // clamp: no edge turned over
            for i in 0..k {
                let e = p(i + 1) - p(i);
                let de = ds[(i + 1) % k] - ds[i];
                let s = -de.dot(e);
                if s > 1e-12 {
                    tmax = tmax.min(0.98 * e.length_squared() / s);
                }
            }
            lps.push(ds);
        }
        plans.push((f, lps));
    }
    let w = t.min(tmax).max(0.0);
    let mut out = m.clone();
    let mut inner = Vec::new();
    let mut ring = Vec::new();
    for (f, lps) in plans {
        let src = m.faces[f].clone();
        let mut new_loops = Vec::new();
        for (l, ds) in src.loops.iter().zip(&lps) {
            let nl: Vec<u32> = l.iter().zip(ds).map(|(&v, d)| out.add_vert(m.pos[v as usize] + *d * w)).collect();
            for i in 0..l.len() {
                let j = (i + 1) % l.len();
                ring.push(out.add_face(vec![vec![l[i], l[j], nl[j], nl[i]]], src.mat));
            }
            new_loops.push(nl);
        }
        out.faces[f].loops = new_loops;
        inner.push(src.id);
    }
    InsetOut { mesh: out, inner, ring, width: w, clamped: w < t }
}

/// A point put on edge a–b at fraction t (from a), in every loop that runs
/// along it. Returns the new vertex (or a or b when t is at an end).
pub fn split_edge(m: &mut Mesh, a: u32, b: u32, t: f64) -> u32 {
    if t <= 1e-9 {
        return a;
    }
    if t >= 1.0 - 1e-9 {
        return b;
    }
    let p = m.pos[a as usize].lerp(m.pos[b as usize], t);
    let v = m.add_vert(p);
    for f in &mut m.faces {
        for l in &mut f.loops {
            let mut i = 0;
            while i < l.len() {
                let (x, y) = (l[i], l[(i + 1) % l.len()]);
                if (x == a && y == b) || (x == b && y == a) {
                    l.insert(i + 1, v);
                    i += 1;
                }
                i += 1;
            }
        }
    }
    v
}

/// The face holding both points (by index), if any.
pub fn common_face(m: &Mesh, a: u32, b: u32) -> Option<usize> {
    m.faces.iter().position(|f| {
        let mut has = (false, false);
        for v in f.corners() {
            has.0 |= v == a;
            has.1 |= v == b;
        }
        has.0 && has.1
    })
}

/// The face split by a new edge a–b. Both on its outline (or on one hole):
/// two faces, the first keeping the id, the holes going where they lie.
/// One on the outline and one on a hole: the hole opened into the outline
/// (one face, its edge a–b run both ways). Returns the new face's id.
pub fn connect(m: &mut Mesh, f: usize, a: u32, b: u32) -> Option<u32> {
    if a == b {
        return None;
    }
    let face = m.faces[f].clone();
    let find = |v: u32| -> Option<(usize, usize)> {
        face.loops.iter().enumerate().find_map(|(li, l)| l.iter().position(|&x| x == v).map(|i| (li, i)))
    };
    let (la, ia) = find(a)?;
    let (lb, ib) = find(b)?;
    let n = m.face_normal(f);
    if la == lb {
        let l = &face.loops[la];
        let k = l.len();
        // already neighbours: nothing to cut
        if (ia + 1) % k == ib || (ib + 1) % k == ia {
            return None;
        }
        let walk = |from: usize, to: usize| -> Vec<u32> {
            let mut v = Vec::new();
            let mut i = from;
            loop {
                v.push(l[i]);
                if i == to {
                    break;
                }
                i = (i + 1) % k;
            }
            v
        };
        let p1 = walk(ia, ib);
        let p2 = walk(ib, ia);
        if la != 0 {
            // a cut across a hole's ring: the hole parts into a face of its
            // own? No: the material is outside the hole; a chord of a hole
            // runs through the void. Refused.
            return None;
        }
        let mut f1 = Face { loops: vec![p1], id: face.id, mat: face.mat };
        let id2 = m.new_id();
        let mut f2 = Face { loops: vec![p2], id: id2, mat: face.mat };
        // the chord must run inside the face: its middle inside the outline
        // less the holes
        let mid = (m.pos[a as usize] + m.pos[b as usize]) * 0.5;
        if !inside_face(m, &face, n, mid) {
            return None;
        }
        for h in face.loops.iter().skip(1) {
            let c = m.pos[h[0] as usize];
            if inside_loop(m, &f1.loops[0], n, c) {
                f1.loops.push(h.clone());
            } else {
                f2.loops.push(h.clone());
            }
        }
        m.faces[f] = f1;
        m.faces.push(f2);
        Some(id2)
    } else {
        // the hole opened into the other loop: a → hole round from b → b → a
        let (lo, io, lh, ih) = if la == 0 { (la, ia, lb, ib) } else if lb == 0 { (lb, ib, la, ia) } else { return None };
        let outer = &face.loops[lo];
        let hole = &face.loops[lh];
        let mut nl = Vec::new();
        for k in 0..=outer.len() {
            nl.push(outer[(io + k) % outer.len()]);
        }
        for k in 0..=hole.len() {
            nl.push(hole[(ih + k) % hole.len()]);
        }
        let mut loops = vec![nl];
        for (li, l) in face.loops.iter().enumerate() {
            if li != lo && li != lh {
                loops.push(l.clone());
            }
        }
        m.faces[f].loops = loops;
        Some(face.id)
    }
}

fn inside_loop(m: &Mesh, l: &[u32], n: DVec3, p: DVec3) -> bool {
    let (u, v) = crate::tess::plane_axes(n);
    let q = glam::DVec2::new(p.dot(u), p.dot(v));
    let mut c = false;
    for i in 0..l.len() {
        let a = m.pos[l[i] as usize];
        let b = m.pos[l[(i + 1) % l.len()] as usize];
        let (a, b) = (glam::DVec2::new(a.dot(u), a.dot(v)), glam::DVec2::new(b.dot(u), b.dot(v)));
        if (a.y > q.y) != (b.y > q.y) && q.x < (b.x - a.x) * (q.y - a.y) / (b.y - a.y) + a.x {
            c = !c;
        }
    }
    c
}

fn inside_face(m: &Mesh, f: &Face, n: DVec3, p: DVec3) -> bool {
    inside_loop(m, &f.loops[0], n, p) && !f.loops.iter().skip(1).any(|h| inside_loop(m, h, n, p))
}

/// One step of a multicut: from a point on an edge to another; both are
/// put in their edges, then joined across the face they share.
pub fn cut_between(m: &mut Mesh, a: (u32, u32, f64), b: (u32, u32, f64)) -> Option<(u32, u32)> {
    let va = split_edge(m, a.0, a.1, a.2);
    let vb = split_edge(m, b.0, b.1, b.2);
    let f = (0..m.faces.len()).find(|&f| {
        let face = &m.faces[f];
        face.corners().any(|x| x == va) && face.corners().any(|x| x == vb)
    })?;
    connect(m, f, va, vb)?;
    Some((va, vb))
}

/// The ring of edges across quads from a start edge (for an edge loop).
pub fn edge_ring(m: &Mesh, start: (u32, u32)) -> Vec<(u32, u32)> {
    let t = m.topo();
    let mut ring = vec![start];
    let mut seen: HashSet<(u32, u32)> = HashSet::default();
    seen.insert(crate::mesh::ekey(start.0, start.1));
    for dir in 0..2 {
        let mut e = if dir == 0 { start } else { (start.1, start.0) };
        loop {
            let Some(c) = t.half.get(&e) else { break };
            let face = &m.faces[c.face as usize];
            if face.loops.len() != 1 || face.loops[0].len() != 4 {
                break;
            }
            let l = &face.loops[0];
            let i = c.i as usize;
            // the opposite edge of the quad, run the other way
            let opp = (l[(i + 3) % 4], l[(i + 2) % 4]);
            if !seen.insert(crate::mesh::ekey(opp.0, opp.1)) {
                break;
            }
            if dir == 0 {
                ring.push(opp);
            } else {
                ring.insert(0, (opp.1, opp.0));
            }
            e = opp;
        }
    }
    ring
}

/// One crossing of an edge loop: a point at fraction t along the edge
/// a → b, or a point already there (where the loop ends on a corner).
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Cross {
    Edge(u32, u32, f64),
    Vert(u32),
}

/// The way an edge loop goes from `start` (a point at t along it), both
/// ways, in order, and whether it comes back to its first edge. Across a
/// quad: to the opposite edge at the same fraction (Maya's Insert Edge
/// Loop). Across a triangle or an n-gon it does not stop (3ds Max's Swift
/// Loop): straight on the way it came (square to the edge it came in by
/// when that way does not go into the face), to the first border it meets
/// inside the face; one within 2 % of a corner ends the loop on that
/// corner. It stops at an open border, a face with holes or a face it has
/// crossed already.
pub fn loop_path(m: &Mesh, start: (u32, u32), t: f64) -> (Vec<Cross>, bool) {
    let topo = m.topo();
    let start_key = crate::mesh::ekey(start.0, start.1);
    let mut seen: HashSet<usize> = HashSet::default();
    let walk = |e: (u32, u32), s: f64, seen: &mut HashSet<usize>| -> (Vec<Cross>, bool) {
        let mut out = Vec::new();
        let (mut e, mut s) = (e, s);
        // the way the last face was crossed
        let mut dir: Option<DVec3> = None;
        for _ in 0..100_000 {
            let Some(c) = topo.half.get(&e) else { break };
            let f = c.face as usize;
            if !seen.insert(f) {
                break;
            }
            let face = &m.faces[f];
            if face.loops.len() != 1 {
                break;
            }
            let l = &face.loops[0];
            let k = l.len();
            let i = c.i as usize;
            let (x, y, u) = if k == 4 {
                (l[(i + 2) % 4], l[(i + 3) % 4], 1.0 - s)
            } else {
                match across(m, f, l, i, s, dir) {
                    Some(h) => h,
                    None => break,
                }
            };
            let from = m.pos[l[i] as usize].lerp(m.pos[l[(i + 1) % k] as usize], s);
            let to = m.pos[x as usize].lerp(m.pos[y as usize], u);
            dir = Some(to - from).filter(|d| d.length() > 1e-12);
            if crate::mesh::ekey(x, y) == start_key {
                return (out, true);
            }
            if k != 4 && (u < 0.02 || u > 0.98) {
                out.push(Cross::Vert(if u < 0.5 { x } else { y }));
                return (out, false);
            }
            out.push(Cross::Edge(x, y, u));
            e = (y, x);
            s = 1.0 - u;
        }
        (out, false)
    };
    let (ahead, closed) = walk(start, t, &mut seen);
    let mut path: Vec<Cross> = Vec::new();
    if !closed {
        let (back, _) = walk((start.1, start.0), 1.0 - t, &mut seen);
        path.extend(back.into_iter().rev());
    }
    path.push(Cross::Edge(start.0, start.1, t));
    path.extend(ahead);
    (path, closed)
}

/// Across face `f` (its outline `l`) from the point at s along its edge i
/// (l[i] → l[i + 1]): the line on along `dir` (else square to that edge),
/// in the face, to the first other edge it meets: that edge's ends and the
/// fraction along it.
fn across(m: &Mesh, f: usize, l: &[u32], i: usize, s: f64, dir: Option<DVec3>) -> Option<(u32, u32, f64)> {
    let k = l.len();
    let n = m.face_normal(f);
    let (a, b) = (m.pos[l[i] as usize], m.pos[l[(i + 1) % k] as usize]);
    let e = b - a;
    if e.length() < 1e-12 || n.length() < 0.5 {
        return None;
    }
    let u = e.normalize();
    let w = n.cross(u).normalize();
    let to2 = |p: DVec3| glam::DVec2::new(p.dot(u), p.dot(w));
    let p = to2(a.lerp(b, s));
    let d = dir
        .map(|v| glam::DVec2::new(v.dot(u), v.dot(w)))
        .filter(|v| v.length() > 1e-12 && v.y > 0.25 * v.length())
        .map(|v| v.normalize())
        .unwrap_or(glam::DVec2::new(0.0, 1.0));
    let mut best: Option<(f64, usize, f64)> = None;
    for j in 0..k {
        if j == i {
            continue;
        }
        let (q0, q1) = (to2(m.pos[l[j] as usize]), to2(m.pos[l[(j + 1) % k] as usize]));
        let r = q1 - q0;
        let den = d.perp_dot(r);
        if den.abs() < 1e-12 {
            continue;
        }
        let qp = q0 - p;
        let lam = qp.perp_dot(r) / den;
        let mu = qp.perp_dot(d) / den;
        if lam > 1e-9 && (-1e-9..=1.0 + 1e-9).contains(&mu) && best.map(|x| lam < x.0).unwrap_or(true) {
            best = Some((lam, j, mu.clamp(0.0, 1.0)));
        }
    }
    best.map(|(_, j, mu)| (l[j], l[(j + 1) % k], mu))
}

/// Maya's Insert Edge Loop: every edge of the loop's way cut (`loop_path`:
/// through quads at t along the start edge's way, and on through
/// triangles and n-gons), the points joined across each face.
pub fn loop_cut(m: &mut Mesh, start: (u32, u32), t: f64) -> Vec<(u32, u32)> {
    let (path, closed) = loop_path(m, start, t);
    let pts: Vec<u32> = path
        .iter()
        .map(|c| match *c {
            Cross::Edge(a, b, u) => split_edge(m, a, b, u),
            Cross::Vert(v) => v,
        })
        .collect();
    let mut out = Vec::new();
    let mut pairs: Vec<(u32, u32)> = pts.windows(2).map(|w| (w[0], w[1])).collect();
    if closed && pts.len() > 2 {
        pairs.push((pts[pts.len() - 1], pts[0]));
    }
    for (a, b) in pairs {
        if a == b {
            continue;
        }
        if let Some(f) = (0..m.faces.len()).find(|&f| m.faces[f].loops[0].contains(&a) && m.faces[f].loops[0].contains(&b)) {
            if connect(m, f, a, b).is_some() {
                out.push((a, b));
            }
        }
    }
    out
}
