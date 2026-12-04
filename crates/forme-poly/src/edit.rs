//! Component edits brought over from Forme's NURBS tab and Maya: Delete
//! Edge / Vertex (the faces round them made one), Fill Hole, Bridge, Merge.
//! Each works on the n-gons as they are and keeps the faces' ids (a face
//! made of two keeps the first one's).

use crate::mesh::{ekey, Mesh};
use glam::DVec3;
use crate::{HashMap, HashSet};

/// The two faces on each side of every edge given made one (Maya's Delete
/// Edge), then the points left on only two edges taken out (they no longer
/// turn a corner of anything). An edge with the same face on both sides,
/// or on a border, is left. Returns how many edges went.
pub fn dissolve_edges(m: &mut Mesh, edges: &[(u32, u32)]) -> usize {
    let mut done = 0;
    let mut ends: HashSet<u32> = HashSet::default();
    for &(a, b) in edges {
        if merge_across(m, a, b) {
            done += 1;
            ends.insert(a);
            ends.insert(b);
        }
    }
    let ends: Vec<u32> = ends.into_iter().collect();
    drop_winged(m, &ends);
    m.tidy();
    done
}

/// The faces round each point given made one, the point taken out (a
/// point on only two edges simply goes). Returns how many went.
pub fn dissolve_verts(m: &mut Mesh, verts: &[u32]) -> usize {
    let mut done = 0;
    for &v in verts {
        let t = m.topo();
        let around: Vec<u32> = t.edges.iter().filter(|e| e.0 == v || e.1 == v).map(|e| if e.0 == v { e.1 } else { e.0 }).collect();
        if around.is_empty() {
            continue;
        }
        for u in around {
            merge_across(m, v, u);
        }
        drop_winged(m, &[v]);
        if !m.faces.iter().any(|f| f.corners().any(|x| x == v)) {
            done += 1;
        }
    }
    m.tidy();
    done
}

/// One face from the two on each side of a → b (their outer loops; the
/// holes of both kept).
fn merge_across(m: &mut Mesh, a: u32, b: u32) -> bool {
    let t = m.topo();
    let (Some(ca), Some(cb)) = (t.half.get(&(a, b)).copied(), t.half.get(&(b, a)).copied()) else { return false };
    if ca.face == cb.face || ca.lp != 0 || cb.lp != 0 {
        return false;
    }
    let (fa, fb) = (ca.face as usize, cb.face as usize);
    let la = &m.faces[fa].loops[0];
    let lb = &m.faces[fb].loops[0];
    // la holds a → b at ca.i: from b round to a
    let na = la.len();
    let ia = ca.i as usize;
    let part_a: Vec<u32> = (0..na).map(|k| la[(ia + 1 + k) % na]).collect(); // b … a
    let nb = lb.len();
    let ib = cb.i as usize;
    let part_b: Vec<u32> = (0..nb).map(|k| lb[(ib + 1 + k) % nb]).collect(); // a … b
    let mut lp: Vec<u32> = part_a.clone();
    lp.extend(part_b[1..nb - 1].iter().copied());
    // the same edge twice (a spike where the faces met along more than
    // one edge): undone, A B A → A
    let mut changed = true;
    while changed && lp.len() > 3 {
        changed = false;
        let n = lp.len();
        for i in 0..n {
            if lp[i] == lp[(i + 2) % n] {
                let j = (i + 1) % n;
                let k = (i + 2) % n;
                let mut keep: Vec<u32> = Vec::with_capacity(n - 2);
                for (q, &x) in lp.iter().enumerate() {
                    if q != j && q != k {
                        keep.push(x);
                    }
                }
                lp = keep;
                changed = true;
                break;
            }
        }
    }
    if lp.len() < 3 {
        return false;
    }
    let holes_b: Vec<Vec<u32>> = m.faces[fb].loops[1..].to_vec();
    m.faces[fa].loops[0] = lp;
    m.faces[fa].loops.extend(holes_b);
    m.faces.remove(fb);
    true
}

/// Points on exactly two edges taken out of every loop (each loop keeping
/// three points at least).
fn drop_winged(m: &mut Mesh, verts: &[u32]) {
    let t = m.topo();
    let mut deg: HashMap<u32, usize> = HashMap::default();
    for &(a, b) in &t.edges {
        *deg.entry(a).or_default() += 1;
        *deg.entry(b).or_default() += 1;
    }
    let gone: HashSet<u32> = verts.iter().copied().filter(|v| deg.get(v).copied() == Some(2)).collect();
    if gone.is_empty() {
        return;
    }
    for f in &mut m.faces {
        for l in &mut f.loops {
            if l.iter().filter(|v| !gone.contains(v)).count() >= 3 {
                l.retain(|v| !gone.contains(v));
            }
        }
    }
}

/// The open borders (each a loop of points, as the faces next to it run
/// them backwards), every one, or those holding one of the edges given.
pub fn borders(m: &Mesh, only: Option<&[(u32, u32)]>) -> Vec<Vec<u32>> {
    let t = m.topo();
    let mut next: HashMap<u32, u32> = HashMap::default();
    for &(a, b) in t.half.keys() {
        if !t.half.contains_key(&(b, a)) {
            // a face runs a → b with nothing across: the fill runs b → a
            next.insert(b, a);
        }
    }
    let want: Option<HashSet<(u32, u32)>> = only.map(|e| e.iter().map(|&(a, b)| ekey(a, b)).collect());
    let mut seen: HashSet<u32> = HashSet::default();
    let mut out = Vec::new();
    let mut starts: Vec<u32> = next.keys().copied().collect();
    starts.sort();
    for s in starts {
        if seen.contains(&s) {
            continue;
        }
        let mut lp = vec![s];
        seen.insert(s);
        let mut v = s;
        let mut ok = false;
        while let Some(&w) = next.get(&v) {
            if w == s {
                ok = true;
                break;
            }
            if !seen.insert(w) {
                break;
            }
            lp.push(w);
            v = w;
        }
        if !ok || lp.len() < 3 {
            continue;
        }
        if let Some(want) = &want {
            let n = lp.len();
            if !(0..n).any(|i| want.contains(&ekey(lp[i], lp[(i + 1) % n]))) {
                continue;
            }
        }
        out.push(lp);
    }
    out
}

/// Maya's Fill Hole: each open border (or those holding the edges given)
/// closed by one n-gon. Returns the new faces' ids.
pub fn fill_holes(m: &mut Mesh, only: Option<&[(u32, u32)]>) -> Vec<u32> {
    let mat = m.faces.first().map(|f| f.mat).unwrap_or(0);
    borders(m, only).into_iter().map(|lp| m.add_face(vec![lp], mat)).collect()
}

/// Maya's Bridge between two faces of one outline each and as many
/// corners: both taken away, their outlines joined by a quad per side
/// (each corner to the one facing it, the pairing that joins nearest).
/// Returns the new faces' ids, or why not.
pub fn bridge(m: &mut Mesh, f1: usize, f2: usize) -> Result<Vec<u32>, String> {
    if f1 == f2 {
        return Err("pick two faces".into());
    }
    let (a, b) = (m.faces[f1].clone(), m.faces[f2].clone());
    if a.loops.len() != 1 || b.loops.len() != 1 {
        return Err("faces with holes cannot be bridged yet".into());
    }
    let (la, lb) = (&a.loops[0], &b.loops[0]);
    let n = la.len();
    if lb.len() != n {
        return Err(format!("the two faces need as many corners ({} and {})", n, lb.len()));
    }
    if la.iter().any(|v| lb.contains(v)) {
        return Err("the two faces touch: nothing to bridge".into());
    }
    // pair(i) = lb[(k - i) mod n]: b runs the other way
    let ca = la.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / n as f64;
    let cb = lb.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / n as f64;
    let shift = cb - ca;
    let mut best = (f64::MAX, 0usize);
    for k in 0..n {
        let s: f64 = (0..n).map(|i| (m.pos[la[i] as usize] + shift - m.pos[lb[(k + n - i) % n] as usize]).length()).sum();
        if s < best.0 {
            best = (s, k);
        }
    }
    let k = best.1;
    let pair = |i: usize| lb[(k + n * 2 - i) % n];
    let mut ids = Vec::new();
    let mut out = m.clone();
    out.faces.retain(|f| f.id != a.id && f.id != b.id);
    for i in 0..n {
        let i1 = (i + 1) % n;
        let q = vec![la[i], la[i1], pair(i1), pair(i)];
        ids.push(out.add_face(vec![q], a.mat));
    }
    let before = crate::mesh::check(m).closed();
    if before && !crate::mesh::check(&out).closed() {
        return Err("the bridge would not close the part".into());
    }
    if out.volume() < 0.0 && m.volume() > 0.0 {
        return Err("the two faces look the same way: a bridge would turn the part inside out".into());
    }
    *m = out;
    Ok(ids)
}

/// Maya's Merge to Center: the points given made one, at their middle;
/// faces left with fewer than three points go. Returns the point kept.
pub fn merge_verts(m: &mut Mesh, verts: &[u32]) -> Option<u32> {
    let vs: Vec<u32> = verts.iter().copied().filter(|&v| (v as usize) < m.pos.len()).collect();
    if vs.len() < 2 {
        return None;
    }
    let c = vs.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / vs.len() as f64;
    let keep = vs[0];
    m.pos[keep as usize] = c;
    let gone: HashSet<u32> = vs[1..].iter().copied().collect();
    for f in &mut m.faces {
        for l in &mut f.loops {
            for v in l.iter_mut() {
                if gone.contains(v) {
                    *v = keep;
                }
            }
        }
    }
    m.tidy();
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
    Some(keep)
}

/// Maya's Mesh > Mirror: the side of the plane (axis = at) holding most
/// of the part kept, its image across the plane added, both made one by a
/// union (the faces of one plane across it made one face).
pub fn mirror(m: &Mesh, axis: usize, at: f64) -> Result<Mesh, String> {
    let (lo, hi) = m.bounds().ok_or("nothing to mirror")?;
    let c = m.pos.iter().map(|p| p[axis]).sum::<f64>() / m.pos.len().max(1) as f64;
    let plus = c >= at;
    let crosses = lo[axis] < at - 1e-9 && hi[axis] > at + 1e-9;
    let kept = if crosses {
        // a box over the kept side, well past the part
        let pad = (hi - lo).length() + 1.0;
        let mut a = lo - DVec3::splat(pad);
        let mut b = hi + DVec3::splat(pad);
        if plus {
            a[axis] = at;
        } else {
            b[axis] = at;
        }
        let mut bx = crate::mesh::cube(b.x - a.x, b.y - a.y, b.z - a.z);
        bx.translate(DVec3::new((a.x + b.x) * 0.5, a.y, (a.z + b.z) * 0.5));
        crate::boolean(m, &bx, crate::Op::Intersect)?.mesh
    } else {
        m.clone()
    };
    let mut img = Mesh::new();
    img.next_id = kept.next_id;
    for p in &kept.pos {
        let mut q = *p;
        q[axis] = 2.0 * at - q[axis];
        img.add_vert(q);
    }
    for f in &kept.faces {
        let loops: Vec<Vec<u32>> = f.loops.iter().map(|l| l.iter().rev().copied().collect()).collect();
        img.add_face(loops, f.mat);
    }
    let mut out = crate::boolean(&kept, &img, crate::Op::Union)?.mesh;
    // the faces of one plane across the mirror's made one (a block's top
    // stays one face, as in the NURBS tab)
    let size = (hi - lo).length().max(1e-9);
    let t = out.topo();
    let on_plane: Vec<(u32, u32)> = t
        .edges
        .iter()
        .copied()
        .filter(|&(a, b)| (out.pos[a as usize][axis] - at).abs() < 1e-6 * size && (out.pos[b as usize][axis] - at).abs() < 1e-6 * size)
        .filter(|&(a, b)| match (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            (Some(x), Some(y)) => x.face != y.face && out.face_normal(x.face as usize).dot(out.face_normal(y.face as usize)) > 1.0 - 1e-9,
            _ => false,
        })
        .collect();
    if !on_plane.is_empty() {
        dissolve_edges(&mut out, &on_plane);
        out.dissolve_collinear(1e-9 * size);
        out.compact();
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mesh::{check, cube};

    #[test]
    fn edges_dissolved() {
        let mut m = cube(20.0, 20.0, 20.0);
        let mut x = m.clone();
        let e0 = x.edges()[0];
        crate::ops::loop_cut(&mut x, e0, 0.5);
        let made = x.faces.len();
        // the loop's edges taken out again: the cube as it was
        let loop_edges: Vec<(u32, u32)> = {
            let t = x.topo();
            t.edges.iter().copied().filter(|&(a, b)| a >= 8 && b >= 8).collect()
        };
        let n = dissolve_edges(&mut x, &loop_edges);
        assert_eq!(n, 4);
        assert_eq!(x.faces.len(), made - 4);
        assert_eq!(x.faces.len(), 6);
        assert!(check(&x).closed());
        assert!((x.volume() - 8000.0).abs() < 1e-6);
        // a cube's edge: two faces made one (bent), still closed
        let e = m.edges()[0];
        assert_eq!(dissolve_edges(&mut m, &[e]), 1);
        assert_eq!(m.faces.len(), 5);
        assert!(check(&m).closed());
    }

    #[test]
    fn holes_filled_and_bridged() {
        let mut m = cube(20.0, 20.0, 20.0);
        let (top, bottom) = {
            let mut fs: Vec<(usize, f64)> = (0..m.faces.len()).map(|f| (f, m.face_normal(f).y)).collect();
            fs.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap());
            (fs[5].0, fs[0].0)
        };
        let id = m.faces[top].id;
        m.faces.retain(|f| f.id != id);
        assert!(!check(&m).closed());
        assert_eq!(borders(&m, None).len(), 1);
        let made = fill_holes(&mut m, None);
        assert_eq!(made.len(), 1);
        assert!(check(&m).closed());
        assert!((m.volume() - 8000.0).abs() < 1e-6);
        let _ = bottom;
        // two blocks, their facing faces bridged: one closed part
        let mut two = cube(10.0, 10.0, 10.0);
        let mut b = cube(10.0, 10.0, 10.0);
        b.translate(DVec3::new(30.0, 0.0, 0.0));
        two.append(&b);
        let facing = |m: &Mesh, x: f64, s: f64| (0..m.faces.len()).find(|&f| m.face_normal(f).x * s > 0.9 && (m.face_centre(f).x - x).abs() < 1e-6).unwrap();
        let fa = facing(&two, 5.0, 1.0);
        let fb = facing(&two, 25.0, -1.0);
        let ids = bridge(&mut two, fa, fb).unwrap();
        assert_eq!(ids.len(), 4);
        assert!(check(&two).closed());
        assert!((two.volume() - (1000.0 * 2.0 + 20.0 * 100.0)).abs() < 1e-6);
    }

    #[test]
    fn mirrored() {
        // a block across the plane, more of it on +X: its +X side twice
        let mut m = cube(20.0, 20.0, 20.0);
        m.translate(DVec3::new(5.0, 0.0, 0.0));
        let r = mirror(&m, 0, 0.0).unwrap();
        assert!(check(&r).closed(), "{}", check(&r));
        assert!((r.volume() - 30.0 * 400.0).abs() < 1e-3, "{}", r.volume());
        // one beside the plane: two blocks
        let mut b = cube(10.0, 10.0, 10.0);
        b.translate(DVec3::new(20.0, 0.0, 0.0));
        let r = mirror(&b, 0, 0.0).unwrap();
        assert!((r.volume() - 2000.0).abs() < 1e-3);
        // the top face one face again across the plane
        let tops = (0..r.faces.len()).filter(|&f| r.face_normal(f).y > 0.9).count();
        assert_eq!(tops, 2);
        let r2 = mirror(&m, 0, 0.0).unwrap();
        assert_eq!((0..r2.faces.len()).filter(|&f| r2.face_normal(f).y > 0.9).count(), 1);
    }

    #[test]
    fn points_merged() {
        let mut m = cube(20.0, 20.0, 20.0);
        let (a, b) = m.edges()[0];
        let v = merge_verts(&mut m, &[a, b]).unwrap();
        assert_eq!(v, a);
        assert!(check(&m).closed(), "{}", check(&m));
        assert_eq!(m.faces.len(), 6);
    }
}
