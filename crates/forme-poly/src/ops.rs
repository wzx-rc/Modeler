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

/// Maya's Insert Edge Loop: every edge of the ring cut at t (along the
/// start edge's way), the points joined across each quad.
pub fn loop_cut(m: &mut Mesh, start: (u32, u32), t: f64) -> Vec<(u32, u32)> {
    let ring = edge_ring(m, start);
    let pts: Vec<u32> = ring.iter().map(|&(a, b)| split_edge(m, a, b, t)).collect();
    let mut out = Vec::new();
    let mut pairs: Vec<(u32, u32)> = pts.windows(2).map(|w| (w[0], w[1])).collect();
    if pts.len() > 2 {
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
