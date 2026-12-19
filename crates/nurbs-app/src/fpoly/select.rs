//! Edge selection after booleans: the hard edges (faces meeting past an
//! angle), the booleans' seams (between faces of the part and of a tool),
//! a hard edge's run (on along the hard edge going straightest at each
//! point: a hole's rim in one click), grow and shrink along hard edges.

use forme_poly::mesh::{ekey, Mesh, Topo};
use glam::DVec3;
use std::collections::{HashMap, HashSet};

/// The angle between the faces on either side of each edge (degrees, 0 =
/// flat), open edges left out.
pub fn edge_angles(m: &Mesh) -> HashMap<(u32, u32), f64> {
    let t = m.topo();
    let nrm: Vec<DVec3> = (0..m.faces.len()).map(|f| m.face_normal(f)).collect();
    let mut out = HashMap::new();
    for &(a, b) in &t.edges {
        if let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            let cos = nrm[c.face as usize].dot(nrm[d.face as usize]).clamp(-1.0, 1.0);
            out.insert(ekey(a, b), cos.acos().to_degrees());
        }
    }
    out
}

/// The edges whose faces meet past `angle` degrees.
pub fn hard_edges(m: &Mesh, angle: f64) -> Vec<(u32, u32)> {
    let mut v: Vec<(u32, u32)> = edge_angles(m).into_iter().filter(|(_, a)| *a > angle).map(|(e, _)| e).collect();
    v.sort_unstable();
    v
}

/// The booleans' seams: edges between faces that came from different
/// objects (`origin`: face id → object). With `tool`, only the seams of
/// that tool's faces.
pub fn boolean_edges(m: &Mesh, origin: &HashMap<u32, u32>, tool: Option<u32>) -> Vec<(u32, u32)> {
    let t = m.topo();
    let mut v = Vec::new();
    for &(a, b) in &t.edges {
        let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) else { continue };
        let (Some(&x), Some(&y)) = (origin.get(&m.faces[c.face as usize].id), origin.get(&m.faces[d.face as usize].id)) else { continue };
        if x != y && tool.map(|t| x == t || y == t).unwrap_or(true) {
            v.push(ekey(a, b));
        }
    }
    v.sort_unstable();
    v
}

fn adjacency(t: &Topo) -> HashMap<u32, Vec<u32>> {
    let mut adj: HashMap<u32, Vec<u32>> = HashMap::new();
    for &(a, b) in &t.edges {
        adj.entry(a).or_default().push(b);
        adj.entry(b).or_default().push(a);
    }
    adj
}

/// A hard edge's run: from each end, on along the hard edge that goes
/// straightest (turning less than 75°, and clearly straighter than the
/// next best when the point has three hard edges or more), until the
/// run closes or stops. A hole's rim, a boolean's seam round a boss, a
/// block's top border.
pub fn hard_run(m: &Mesh, start: (u32, u32), angle: f64) -> Vec<(u32, u32)> {
    let ang = edge_angles(m);
    let hard = |a: u32, b: u32| ang.get(&ekey(a, b)).map(|x| *x > angle).unwrap_or(false);
    let t = m.topo();
    let adj = adjacency(&t);
    let mut out = vec![ekey(start.0, start.1)];
    let mut seen: HashSet<(u32, u32)> = out.iter().copied().collect();
    for (from, to) in [(start.0, start.1), (start.1, start.0)] {
        let (mut p, mut v) = (from, to);
        for _ in 0..100_000 {
            let dir = (m.pos[v as usize] - m.pos[p as usize]).normalize_or_zero();
            let mut cands: Vec<(f64, u32)> = adj[&v]
                .iter()
                .copied()
                .filter(|&w| w != p && hard(v, w))
                .map(|w| ((m.pos[w as usize] - m.pos[v as usize]).normalize_or_zero().dot(dir), w))
                .collect();
            cands.sort_by(|a, b| b.0.total_cmp(&a.0));
            let Some(&(best, w)) = cands.first() else { break };
            if best < 0.26 {
                break;
            }
            // a corner of three hard edges or more: go on only when one is
            // clearly the straight one
            if cands.len() > 1 && best - cands[1].0 < 0.3 {
                break;
            }
            if !seen.insert(ekey(v, w)) {
                break;
            }
            out.push(ekey(v, w));
            p = v;
            v = w;
        }
    }
    out
}

/// The hard edges touching the selection's points added (Maya's grow).
pub fn grow(m: &Mesh, sel: &[(u32, u32)], angle: f64) -> Vec<(u32, u32)> {
    let ang = edge_angles(m);
    let pts: HashSet<u32> = sel.iter().flat_map(|&(a, b)| [a, b]).collect();
    let mut out: Vec<(u32, u32)> = sel.to_vec();
    let have: HashSet<(u32, u32)> = sel.iter().copied().collect();
    for (&(a, b), &x) in &ang {
        if x > angle && (pts.contains(&a) || pts.contains(&b)) && !have.contains(&(a, b)) {
            out.push((a, b));
        }
    }
    out
}

/// The selection less its ends: edges with a point no other picked edge
/// shares (Maya's shrink); a closed run stays as it is.
pub fn shrink(sel: &[(u32, u32)]) -> Vec<(u32, u32)> {
    let mut count: HashMap<u32, usize> = HashMap::new();
    for &(a, b) in sel {
        *count.entry(a).or_default() += 1;
        *count.entry(b).or_default() += 1;
    }
    sel.iter().copied().filter(|&(a, b)| count[&a] > 1 && count[&b] > 1).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use forme_poly::mesh::{cube, cylinder};
    use forme_poly::{boolean, Op};

    #[test]
    fn rim_in_one_go() {
        let base = cube(40.0, 20.0, 40.0);
        let mut c = cylinder(6.0, 40.0, 32);
        c.translate(DVec3::new(0.0, -10.0, 0.0));
        let r = boolean(&base, &c, Op::Sub).unwrap();
        let m = r.mesh;
        // a rim edge on the top
        let rim = m
            .edges()
            .into_iter()
            .find(|&(a, b)| (m.pos[a as usize].y - 20.0).abs() < 1e-9 && (m.pos[b as usize].y - 20.0).abs() < 1e-9 && m.pos[a as usize].length() < 30.0 && (m.pos[a as usize] - DVec3::new(0.0, 20.0, 0.0)).length() < 7.0)
            .unwrap();
        let run = hard_run(&m, rim, 30.0);
        assert_eq!(run.len(), 32, "the top rim: its 32 edges");
        // the block's top border: 4 edges, stops at the corners
        let top = m.edges().into_iter().find(|&(a, b)| (m.pos[a as usize].y - 20.0).abs() < 1e-9 && (m.pos[b as usize].y - 20.0).abs() < 1e-9 && m.pos[a as usize].x.abs() > 19.9 && m.pos[b as usize].x.abs() > 19.9).unwrap();
        assert_eq!(hard_run(&m, top, 30.0).len(), 1, "a cube's corner has three hard edges at right angles: stops");
        // seams: both rims, 64 edges
        let origin: HashMap<u32, u32> = m.faces.iter().map(|f| (f.id, if r.from_tool.contains(&f.id) { 2 } else { 1 })).collect();
        assert_eq!(boolean_edges(&m, &origin, None).len(), 64);
        // hard: 12 + 64
        assert_eq!(hard_edges(&m, 30.0).len(), 76);
        let g = grow(&m, &[top], 30.0);
        assert!(g.len() > 1);
        assert_eq!(shrink(&run).len(), 32, "a closed rim does not shrink");
    }
}
