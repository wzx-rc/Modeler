//! Full quad mesh (Romain, 4 déc. 2026, 12 h 46: "garder la topo existante
//! et… quadranguler les n-gones… de façon intelligente et propre…
//! horizontaux et verticaux si possible", no remesh; 12 h 47: automatic,
//! the best result, the topology round them may change).
//!
//! The quads stay as they are. The other faces (n-gons, with or without
//! holes, triangles) are filled with quads, in three steps:
//!
//! 1. **Pairs of triangles** that make a good convex quad across a soft
//!    edge are joined.
//! 2. **Parity**: a region can be all quads only when its border has an
//!    even number of edges. The faces left odd are paired, each pair joined
//!    by the cheapest path through the faces between them: an n-gon on the
//!    way gets a point on each edge the path crosses (its parity kept), a
//!    quad is cut in two along the path (a loop through a ring of quads,
//!    Maya's Insert Edge Loop), the two ends get one point each and become
//!    even. Points go in the middle of their edge: the shape never changes.
//! 3. **Fill**: each face is laid flat on its plane, in a frame turned to
//!    its own edges' main directions (so the quads run along them: the
//!    "horizontal and vertical" rows). A hole is opened by two cuts from
//!    its rim to the outline. A region with four corners whose opposite
//!    sides have as many edges is a grid (a Coons patch, relaxed); a round
//!    region with no corner gets four corners chosen on it (a grid fill);
//!    anything else is cut by the best straight cut between two of its
//!    points (through new points spaced as its edges: from a concave
//!    corner, square to the edges, along the main directions, leaving
//!    pieces that are grids) and each piece filled again. The new points
//!    are relaxed in the face's plane, then put on the face (its own
//!    triangles), so a face's shape never changes either.
//!
//! What could not be made a quad (a region no cut fits) is cut into
//! triangles paired into quads, and counted in `QuadReport::left`.

use crate::mesh::{ekey, Face, Mesh};
use crate::tess::plane_axes;
use crate::{HashMap, HashSet};
use glam::{DVec2, DVec3};

#[derive(Clone, Debug, Default, PartialEq)]
pub struct QuadReport {
    /// Faces filled (were not quads).
    pub filled: usize,
    /// Paths added to pair the odd faces.
    pub paths: usize,
    /// Pairs of triangles joined.
    pub joined: usize,
    /// Faces that are still not quads.
    pub left: usize,
}

/// The mesh with every face a quad, as far as it goes.
pub fn full_quad(m: &Mesh) -> (Mesh, QuadReport) {
    let mut m = m.clone();
    m.tidy();
    let mut rep = QuadReport::default();
    rep.joined = join_triangles(&mut m);
    // Matching sides may leave an n-gon odd, pairing the odd ones may leave a
    // four-sided face's sides unmatched: again until neither adds anything.
    for _ in 0..4 {
        let k = match_sides(&mut m) + pair_odd_faces(&mut m);
        rep.paths += k;
        if k == 0 {
            break;
        }
    }
    let todo: Vec<usize> = (0..m.faces.len()).filter(|&f| !is_quad(&m.faces[f])).collect();
    rep.filled = todo.len();
    let mut out_faces: Vec<Face> = Vec::with_capacity(m.faces.len() * 2);
    let mut fills: HashMap<usize, Vec<Vec<u32>>> = HashMap::default();
    let dbg = std::env::var("FORME_QUAD_DEBUG").is_ok();
    for &f in &todo {
        let desc = if dbg { format!("face {} ({} loops, {} points)", m.faces[f].id, m.faces[f].loops.len(), count(&m.faces[f])) } else { String::new() };
        STATS.with(|s| *s.borrow_mut() = [0; 4]);
        if let Some(q) = fill_face(&mut m, f) {
            if dbg {
                let st = STATS.with(|s| *s.borrow());
                eprintln!("{desc}: {} quads, grids {} cuts {} fallbacks {} holes {}", q.len(), st[0], st[1], st[2], st[3]);
            }
            fills.insert(f, q);
        }
    }
    let old = std::mem::take(&mut m.faces);
    for (fi, face) in old.into_iter().enumerate() {
        match fills.remove(&fi) {
            Some(qs) => {
                for (k, l) in qs.into_iter().enumerate() {
                    let id = if k == 0 { face.id } else { m.new_id() };
                    out_faces.push(Face { loops: vec![l], id, mat: face.mat });
                }
            }
            None => out_faces.push(face),
        }
    }
    m.faces = out_faces;
    m.compact();
    rep.left = m.faces.iter().filter(|f| !is_quad(f)).count();
    (m, rep)
}

thread_local! {
    /// grids, cuts, fallbacks, holes opened (FORME_QUAD_DEBUG)
    static STATS: std::cell::RefCell<[usize; 4]> = const { std::cell::RefCell::new([0; 4]) };
}

fn stat(k: usize) {
    STATS.with(|s| s.borrow_mut()[k] += 1);
}

fn is_quad(f: &Face) -> bool {
    f.loops.len() == 1 && f.loops[0].len() == 4
}

fn count(f: &Face) -> usize {
    f.loops.iter().map(|l| l.len()).sum()
}

// ---------------------------------------------------------------- triangles

/// Adjacent triangles joined into convex quads across edges where they
/// meet nearly flat (within 20°), best quads first.
fn join_triangles(m: &mut Mesh) -> usize {
    let t = m.topo();
    let tri = |f: &Face| f.loops.len() == 1 && f.loops[0].len() == 3;
    let mut cand: Vec<(f64, usize, usize, Vec<u32>)> = Vec::new();
    for (fi, f) in m.faces.iter().enumerate() {
        if !tri(f) {
            continue;
        }
        let l = &f.loops[0];
        for i in 0..3 {
            let (a, b, c) = (l[i], l[(i + 1) % 3], l[(i + 2) % 3]);
            let Some(o) = t.half.get(&(b, a)) else { continue };
            let gi = o.face as usize;
            if gi <= fi || !tri(&m.faces[gi]) {
                continue;
            }
            let gl = &m.faces[gi].loops[0];
            let d = *gl.iter().find(|&&v| v != a && v != b).unwrap();
            let (n1, n2) = (m.face_normal(fi), m.face_normal(gi));
            if n1.dot(n2) < 20f64.to_radians().cos() {
                continue;
            }
            let q = vec![b, c, a, d];
            let s = quad_quality(&q.iter().map(|&v| m.pos[v as usize]).collect::<Vec<_>>(), (n1 + n2).normalize_or_zero());
            if s > 0.2 {
                cand.push((s, fi, gi, q));
            }
        }
    }
    cand.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap());
    let mut used: HashSet<usize> = HashSet::default();
    let mut gone: HashSet<usize> = HashSet::default();
    let mut n = 0;
    for (_, a, b, q) in cand {
        if used.contains(&a) || used.contains(&b) {
            continue;
        }
        used.insert(a);
        used.insert(b);
        m.faces[a].loops = vec![q];
        gone.insert(b);
        n += 1;
    }
    let mut k = 0;
    m.faces.retain(|_| {
        k += 1;
        !gone.contains(&(k - 1))
    });
    n
}

/// 0 (folded) to 1 (a square): the smallest of the corners' sines.
fn quad_quality(p: &[DVec3], n: DVec3) -> f64 {
    let mut q: f64 = 1.0;
    for i in 0..4 {
        let a = (p[(i + 3) % 4] - p[i]).normalize_or_zero();
        let b = (p[(i + 1) % 4] - p[i]).normalize_or_zero();
        q = q.min(b.cross(a).dot(n));
    }
    q
}

// ---------------------------------------------------------------- rows

/// A face's four corners (turns past 35°, none concave) and its sides, as
/// runs of its outline's points from corner to corner; None when it has
/// holes or not four corners.
/// The largest turn a corner left out of a four-sided face may have.
const MAX_BEND: f64 = 70.0;

fn four_sides(m: &Mesh, f: usize) -> Option<[Vec<u32>; 4]> {
    let face = &m.faces[f];
    if face.loops.len() != 1 {
        return None;
    }
    let l = &face.loops[0];
    let n = l.len();
    if n < 5 {
        return None;
    }
    let nr = m.face_normal(f);
    let mut cs = Vec::new();
    for i in 0..n {
        let a = m.pos[l[(i + n - 1) % n] as usize];
        let b = m.pos[l[i] as usize];
        let c = m.pos[l[(i + 1) % n] as usize];
        let (d1, d2) = (b - a, c - b);
        let t = d1.cross(d2).dot(nr).atan2(d1.dot(d2));
        if t < -35f64.to_radians() {
            return None;
        }
        if t > 35f64.to_radians() {
            cs.push((i, t));
        }
    }
    // More than four corners: the four that turn most are the corners, the
    // others become bends of their sides, as long as each bends gently.
    if cs.len() > 4 {
        let mut by = cs.clone();
        by.sort_by(|a, b| b.1.total_cmp(&a.1));
        if by[4..].iter().any(|c| c.1 > MAX_BEND.to_radians()) {
            return None;
        }
        cs.retain(|c| by[..4].iter().any(|k| k.0 == c.0));
    }
    if cs.len() != 4 {
        return None;
    }
    let cs: Vec<usize> = cs.into_iter().map(|c| c.0).collect();
    let side = |a: usize, b: usize| -> Vec<u32> {
        let k = (b + n - a) % n;
        (0..=k).map(|j| l[(a + j) % n]).collect()
    };
    Some([side(cs[0], cs[1]), side(cs[1], cs[2]), side(cs[2], cs[3]), side(cs[3], cs[0])])
}

/// Arc-length fractions of a run's points.
fn fractions(m: &Mesh, run: &[u32]) -> Vec<f64> {
    let mut c = vec![0.0];
    for w in run.windows(2) {
        c.push(c.last().unwrap() + (m.pos[w[1] as usize] - m.pos[w[0] as usize]).length());
    }
    let t = c.last().copied().unwrap_or(1.0).max(1e-18);
    c.iter().map(|x| x / t).collect()
}

/// Rows that end on a side of a four-cornered face (a bevel's rows
/// stopping in a T) carried on across it: where a side has fewer edges
/// than the one across, points go on it facing the other side's, and each
/// runs on through the quads behind it (a loop, cut ring after ring) to
/// the next face that is not a quad. The face is then a grid. Returns the
/// loops made.
fn match_sides(m: &mut Mesh) -> usize {
    let mut made = 0;
    for _round in 0..8 {
        let mut changed = false;
        let mut f = 0;
        while f < m.faces.len() {
            if is_quad(&m.faces[f]) {
                f += 1;
                continue;
            }
            let Some(sides) = four_sides(m, f) else {
                f += 1;
                continue;
            };
            let mut did = false;
            for k in 0..2 {
                let (s, t) = (&sides[k], &sides[k + 2]);
                let (short, long) = if s.len() < t.len() { (s, t) } else { (t, s) };
                if short.len() == long.len() {
                    continue;
                }
                // the long side's points, seen from the short one (the two
                // run opposite ways)
                let want: Vec<f64> = fractions(m, long).iter().rev().map(|x| 1.0 - x).collect();
                let have = fractions(m, short);
                let mut add: Vec<f64> = Vec::new();
                for _ in 0..(long.len() - short.len()) {
                    let pick = want[1..want.len() - 1]
                        .iter()
                        .copied()
                        .max_by(|a, b| {
                            let d = |x: f64| have.iter().chain(&add).map(|h| (h - x).abs()).fold(f64::MAX, f64::min);
                            d(*a).partial_cmp(&d(*b)).unwrap()
                        });
                    match pick {
                        Some(x) => add.push(x),
                        None => break,
                    }
                }
                add.sort_by(|a, b| a.partial_cmp(b).unwrap());
                // the points grouped by the short side's edge they fall on
                let short = short.clone();
                let fr = fractions(m, &short);
                let mut by_edge: Vec<Vec<f64>> = vec![Vec::new(); short.len() - 1];
                for &x in &add {
                    let Some(e) = (0..short.len() - 1).find(|&e| x >= fr[e] && x <= fr[e + 1]) else { continue };
                    by_edge[e].push(((x - fr[e]) / (fr[e + 1] - fr[e]).max(1e-18)).clamp(0.02, 0.98));
                }
                for (e, ws) in by_edge.into_iter().enumerate() {
                    if ws.is_empty() {
                        continue;
                    }
                    let (a, b) = (short[e], short[e + 1]);
                    let pts: Vec<u32> = ws.iter().map(|&w| m.add_vert(m.pos[a as usize].lerp(m.pos[b as usize], w))).collect();
                    insert_many(m, a, b, &pts);
                    reduce_through(m, a, b, pts);
                    made += 1;
                    did = true;
                }
                if did {
                    break;
                }
            }
            changed |= did;
            if !did {
                f += 1;
            }
            // a face changed is looked at again (its other pair of sides)
        }
        if !changed {
            break;
        }
    }
    made
}

/// Points (in order from a to b) put on edge a b in every loop along it.
fn insert_many(m: &mut Mesh, a: u32, b: u32, pts: &[u32]) {
    for f in &mut m.faces {
        for l in &mut f.loops {
            let n = l.len();
            if let Some(i) = (0..n).find(|&i| l[i] == a && l[(i + 1) % n] == b) {
                for (k, &v) in pts.iter().enumerate() {
                    l.insert(i + 1 + k, v);
                }
            } else if let Some(i) = (0..n).find(|&i| l[i] == b && l[(i + 1) % n] == a) {
                for (k, &v) in pts.iter().rev().enumerate() {
                    l.insert(i + 1 + k, v);
                }
            }
        }
    }
}

/// Rings a run of new points may cross before it is left as it is.
const MAX_REDUCE: usize = 6;

/// New points on edge a → b (in order from a to b) carried into the quads
/// on the other side, and ended there: in each quad crossed, its edges'
/// row is brought down three into one (two points inside, four quads:
/// the usual way rows end in a quad mesh), what is left of the row
/// passing straight to the quad's far edge and on to the next; until no
/// point is left or a face that is not a quad takes them.
fn reduce_through(m: &mut Mesh, a: u32, b: u32, pts: Vec<u32>) {
    let (mut a, mut b, mut pts) = (a, b, pts);
    let Some(from) = m.faces.iter().position(|f| f.loops.iter().any(|l| {
        let n = l.len();
        (0..n).any(|i| l[i] == a && l[(i + 1) % n] == pts[0])
    })) else {
        return;
    };
    let from_id = m.faces[from].id;
    for _ in 0..MAX_REDUCE {
        if pts.is_empty() {
            return;
        }
        let last = *pts.last().unwrap();
        // the face across holds b → last … first → a
        let Some(g) = m.faces.iter().position(|f| {
            f.loops.len() == 1 && {
                let l = &f.loops[0];
                let n = l.len();
                (0..n).any(|i| l[i] == b && l[(i + 1) % n] == last)
            }
        }) else {
            return;
        };
        let c = pts.len();
        let l = m.faces[g].loops[0].clone();
        if l.len() != 4 + c || m.faces[g].id == from_id {
            return;
        }
        let i = l.iter().position(|&z| z == b).unwrap();
        let at = |k: usize| l[(i + k) % l.len()];
        // bottom: b, the points (last first), a; then p, q
        let bottom: Vec<u32> = (0..c + 2).map(at).collect();
        let (p, q) = (at(c + 2), at(c + 3));
        if bottom[c + 1] != a {
            return;
        }
        let pos = |v: u32| m.pos[v as usize];
        let (c00, c10, c11, c01) = (pos(bottom[0]), pos(a), pos(p), pos(q));
        let bil = |u: f64, v: f64| (c00.lerp(c10, u)).lerp(c01.lerp(c11, u), v);
        let us = fractions(m, &bottom);
        let n = c + 1;
        // the row's groups: threes brought to one, the rest straight on,
        // the threes spread along the row
        let blocks = n / 3;
        let mut groups: Vec<usize> = Vec::new();
        {
            let pass = n - 3 * blocks;
            let mut left_pass = pass;
            for k in 0..blocks {
                groups.push(3);
                // a straight one between blocks, evenly
                if left_pass > 0 && (k + 1) * pass / blocks.max(1) > (pass - left_pass) {
                    groups.push(1);
                    left_pass -= 1;
                }
            }
            for _ in 0..left_pass {
                groups.push(1);
            }
        }
        // the far edge's new points, from q towards p
        let mut ends: Vec<usize> = vec![0];
        for g in &groups {
            ends.push(ends.last().unwrap() + g);
        }
        let mut top: Vec<u32> = Vec::new(); // q, new…, p
        top.push(q);
        for &e in &ends[1..ends.len() - 1] {
            top.push(m.add_vert(c01.lerp(c11, us[e])));
        }
        top.push(p);
        let new_top: Vec<u32> = top[1..top.len() - 1].to_vec();
        let mat = m.faces[g].mat;
        let mut faces: Vec<Vec<u32>> = Vec::new();
        for (k, &gs) in groups.iter().enumerate() {
            let s0 = ends[k];
            let (ts, te) = (top[k], top[k + 1]);
            if gs == 1 {
                faces.push(vec![bottom[s0], bottom[s0 + 1], te, ts]);
            } else {
                let pa = m.add_vert(bil(us[s0 + 1], 0.5));
                let pb = m.add_vert(bil(us[s0 + 2], 0.5));
                faces.push(vec![bottom[s0], bottom[s0 + 1], pa, ts]);
                faces.push(vec![bottom[s0 + 1], bottom[s0 + 2], pb, pa]);
                faces.push(vec![bottom[s0 + 2], bottom[s0 + 3], te, pb]);
                faces.push(vec![pa, pb, te, ts]);
            }
        }
        // the far edge q → p gets the new points (from q), its other face too
        insert_many(m, q, p, &new_top);
        m.faces[g].loops = vec![faces[0].clone()];
        for f in faces.into_iter().skip(1) {
            let id = m.new_id();
            m.faces.push(Face { loops: vec![f], id, mat });
        }
        // on: the next face holds p → … → q
        a = p;
        b = q;
        pts = new_top.into_iter().rev().collect();
    }
}


// ---------------------------------------------------------------- parity

/// The faces left with an odd border paired by paths through the mesh
/// (see the module's notes). Returns the paths made.
fn pair_odd_faces(m: &mut Mesh) -> usize {
    let mut made = 0;
    let mut stuck: HashSet<u32> = HashSet::default();
    loop {
        let t = m.topo();
        let odd: Vec<usize> = (0..m.faces.len()).filter(|&f| !is_quad(&m.faces[f]) && count(&m.faces[f]) % 2 == 1 && !stuck.contains(&m.faces[f].id)).collect();
        let Some(&start) = odd.first() else { break };
        let targets: HashSet<usize> = odd.iter().copied().filter(|&f| f != start).collect();
        match odd_path(m, &t, start, &targets) {
            Some(edges) => {
                apply_path(m, &edges);
                made += 1;
            }
            None => {
                stuck.insert(m.faces[start].id);
            }
        }
    }
    made
}

/// The cheapest path from `start` to one of `targets`: the edges it
/// crosses, in order. A quad is crossed from one edge to the one across.
fn odd_path(m: &Mesh, t: &crate::mesh::Topo, start: usize, targets: &HashSet<usize>) -> Option<Vec<(u32, u32)>> {
    use std::cmp::Ordering;
    use std::collections::BinaryHeap;
    #[derive(PartialEq)]
    struct St(f64, usize, Option<(u32, u32)>);
    impl Eq for St {}
    impl PartialOrd for St {
        fn partial_cmp(&self, o: &Self) -> Option<Ordering> {
            Some(self.cmp(o))
        }
    }
    impl Ord for St {
        fn cmp(&self, o: &Self) -> Ordering {
            o.0.partial_cmp(&self.0).unwrap_or(Ordering::Equal)
        }
    }
    // a state: a face and the edge it was entered by (None for n-gons:
    // any edge leaves them)
    type Key = (usize, Option<(u32, u32)>);
    let mut dist: HashMap<Key, f64> = HashMap::default();
    let mut from: HashMap<Key, (Key, (u32, u32))> = HashMap::default();
    let mut heap = BinaryHeap::new();
    let k0: Key = (start, None);
    dist.insert(k0, 0.0);
    heap.push(St(0.0, start, None));
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let mut steps = 0usize;
    while let Some(St(d, f, entry)) = heap.pop() {
        steps += 1;
        if steps > 400_000 {
            break;
        }
        let key: Key = (f, entry);
        if dist.get(&key).is_some_and(|&x| x < d) {
            continue;
        }
        let face = &m.faces[f];
        let mut exits: Vec<(u32, u32)> = Vec::new();
        if is_quad(face) && f != start {
            let l = &face.loops[0];
            let e = entry.unwrap();
            let i = (0..4).find(|&i| ekey(l[i], l[(i + 1) % 4]) == e)?;
            exits.push((l[(i + 2) % 4], l[(i + 3) % 4]));
        } else {
            for l in &face.loops {
                for i in 0..l.len() {
                    let e = (l[i], l[(i + 1) % l.len()]);
                    if Some(ekey(e.0, e.1)) != entry {
                        exits.push(e);
                    }
                }
            }
        }
        for (a, b) in exits {
            let Some(c) = t.half.get(&(b, a)) else { continue };
            let g = c.face as usize;
            if g == start {
                continue;
            }
            // a little for the edge's length (a shorter edge is a finer
            // place to add a point), the rest per face changed
            let len = (m.pos[a as usize] - m.pos[b as usize]).length() / size;
            let gface = &m.faces[g];
            let step = if is_quad(gface) { 1.0 } else { 0.25 } + len;
            let nd = d + step;
            if targets.contains(&g) {
                // reached: the path back
                let mut edges = vec![ekey(a, b)];
                let mut k = key;
                while let Some(&(pk, e)) = from.get(&k) {
                    edges.push(e);
                    k = pk;
                }
                edges.reverse();
                return Some(edges);
            }
            let nk: Key = if is_quad(gface) { (g, Some(ekey(a, b))) } else { (g, None) };
            if dist.get(&nk).is_none_or(|&x| nd < x) {
                dist.insert(nk, nd);
                from.insert(nk, (key, ekey(a, b)));
                heap.push(St(nd, nk.0, nk.1));
            }
        }
    }
    None
}

/// A point in the middle of each edge of the path; each quad it went
/// through cut in two between its two new points.
fn apply_path(m: &mut Mesh, edges: &[(u32, u32)]) {
    let mut mids: Vec<u32> = Vec::new();
    for &(a, b) in edges {
        mids.push(split_edge(m, a, b));
    }
    for w in mids.windows(2) {
        let (p, q) = (w[0], w[1]);
        // the quad (now six points) holding both
        let Some(fi) = m.faces.iter().position(|f| f.loops.len() == 1 && f.loops[0].len() == 6 && f.loops[0].contains(&p) && f.loops[0].contains(&q)) else { continue };
        let l = m.faces[fi].loops[0].clone();
        let i = l.iter().position(|&v| v == p).unwrap();
        let j = l.iter().position(|&v| v == q).unwrap();
        let n = l.len();
        let a: Vec<u32> = (0..=((j + n - i) % n)).map(|k| l[(i + k) % n]).collect();
        let b: Vec<u32> = (0..=((i + n - j) % n)).map(|k| l[(j + k) % n]).collect();
        if a.len() != 4 || b.len() != 4 {
            continue;
        }
        let mat = m.faces[fi].mat;
        m.faces[fi].loops = vec![a];
        let id = m.new_id();
        m.faces.push(Face { loops: vec![b], id, mat });
    }
}

/// A point in the middle of edge a b, put in every loop that runs along it.
fn split_edge(m: &mut Mesh, a: u32, b: u32) -> u32 {
    let p = (m.pos[a as usize] + m.pos[b as usize]) * 0.5;
    let v = m.add_vert(p);
    for f in &mut m.faces {
        for l in &mut f.loops {
            let n = l.len();
            if let Some(i) = (0..n).find(|&i| {
                let (x, y) = (l[i], l[(i + 1) % n]);
                (x == a && y == b) || (x == b && y == a)
            }) {
                l.insert(i + 1, v);
            }
        }
    }
    v
}

// ---------------------------------------------------------------- fill

/// A face being filled: its points flat on its plane (the old ones first,
/// then the new ones), which of them are the mesh's.
struct Flat {
    p: Vec<DVec2>,
    old: Vec<Option<u32>>,
    /// Length of an edge here (the border's mean).
    h: f64,
    /// The main direction of the face's edges (an angle, its quarter turns
    /// the same).
    dir: f64,
}

impl Flat {
    fn add(&mut self, q: DVec2) -> usize {
        self.p.push(q);
        self.old.push(None);
        self.p.len() - 1
    }
}

/// The face's quads, as loops of the mesh's points (new points added to
/// the mesh), or None when it is left as it is.
fn fill_face(m: &mut Mesh, f: usize) -> Option<Vec<Vec<u32>>> {
    let face = m.faces[f].clone();
    let n = m.face_normal(f);
    let (u0, v0) = plane_axes(n);
    let o = m.pos[face.loops[0][0] as usize];
    let flat_of = |p: DVec3| DVec2::new((p - o).dot(u0), (p - o).dot(v0));
    let mut fl = Flat { p: Vec::new(), old: Vec::new(), h: 0.0, dir: 0.0 };
    let mut loops: Vec<Vec<usize>> = Vec::new();
    let (mut s4, mut c4, mut per, mut ne) = (0.0, 0.0, 0.0, 0usize);
    for l in &face.loops {
        let mut ll = Vec::new();
        for &v in l {
            fl.p.push(flat_of(m.pos[v as usize]));
            fl.old.push(Some(v));
            ll.push(fl.p.len() - 1);
        }
        for i in 0..ll.len() {
            let d = fl.p[ll[(i + 1) % ll.len()]] - fl.p[ll[i]];
            let len = d.length();
            let a = d.y.atan2(d.x);
            s4 += len * (4.0 * a).sin();
            c4 += len * (4.0 * a).cos();
            per += len;
            ne += 1;
        }
        loops.push(ll);
    }
    fl.h = per / ne.max(1) as f64;
    fl.dir = s4.atan2(c4) / 4.0;
    // edges with no main direction (a round face): the world's axis lying
    // most in the face's plane
    if (s4 * s4 + c4 * c4).sqrt() < 0.35 * per {
        let ax = [DVec3::X, DVec3::Y, DVec3::Z].into_iter().map(|a| a - n * a.dot(n)).max_by(|a, b| a.length().partial_cmp(&b.length()).unwrap()).unwrap();
        fl.dir = ax.dot(v0).atan2(ax.dot(u0));
    }
    if fl.h <= 0.0 {
        return None;
    }
    if std::env::var("FORME_QUAD_FACE").ok().and_then(|x| x.parse::<u32>().ok()) == Some(face.id) {
        eprintln!("face {} h {:.4} dir {:.1}°", face.id, fl.h, fl.dir.to_degrees());
        for (k, ll) in loops.iter().enumerate() {
            for (i, &q) in ll.iter().enumerate() {
                let (t, a) = corner(&fl, ll, i);
                eprintln!("  loop {k} [{i}] ({:.4}, {:.4}) turn {:.1} inside {:.1}", fl.p[q].x, fl.p[q].y, t.to_degrees(), a.to_degrees());
            }
        }
    }
    // the face's own triangles, to put the new points back on it
    let tris = crate::tess::triangulate(m, f);
    let mut quads: Vec<Vec<usize>> = Vec::new();
    fill_region(&mut fl, loops, &mut quads, 0);
    if quads.is_empty() {
        return None;
    }
    relax(&mut fl, &quads);
    // into the mesh
    let mut idx: Vec<u32> = Vec::with_capacity(fl.p.len());
    for i in 0..fl.p.len() {
        match fl.old[i] {
            Some(v) => idx.push(v),
            None => {
                let q = lift(m, &tris, &flat_of, fl.p[i]).unwrap_or(o + u0 * fl.p[i].x + v0 * fl.p[i].y);
                idx.push(m.add_vert(q));
            }
        }
    }
    Some(quads.into_iter().map(|q| q.into_iter().map(|i| idx[i]).collect()).collect())
}

/// A point of the plane put on the face: the face's triangle under it
/// (or the nearest), by its barycentric weights.
fn lift(m: &Mesh, tris: &[[u32; 3]], flat_of: &impl Fn(DVec3) -> DVec2, q: DVec2) -> Option<DVec3> {
    let mut best: Option<(f64, DVec3)> = None;
    for t in tris {
        let p3 = t.map(|v| m.pos[v as usize]);
        let p2 = p3.map(flat_of);
        let (a, b, c) = (p2[0], p2[1], p2[2]);
        let d = (b - a).perp_dot(c - a);
        if d.abs() < 1e-18 {
            continue;
        }
        let w1 = (q - a).perp_dot(c - a) / d;
        let w2 = (b - a).perp_dot(q - a) / d;
        let w0 = 1.0 - w1 - w2;
        let out = (-w0).max(0.0) + (-w1).max(0.0) + (-w2).max(0.0);
        let (w0c, w1c, w2c) = if out > 0.0 {
            let (x, y, z) = (w0.max(0.0), w1.max(0.0), w2.max(0.0));
            let s = (x + y + z).max(1e-12);
            (x / s, y / s, z / s)
        } else {
            (w0, w1, w2)
        };
        let p = p3[0] * w0c + p3[1] * w1c + p3[2] * w2c;
        if best.is_none_or(|(o, _)| out < o) {
            best = Some((out, p));
            if out == 0.0 {
                break;
            }
        }
    }
    best.map(|b| b.1)
}

/// A region (an outline, ccw, and its holes, cw) filled.
fn fill_region(fl: &mut Flat, mut loops: Vec<Vec<usize>>, quads: &mut Vec<Vec<usize>>, depth: usize) {
    if loops.len() == 1 {
        let l = loops.pop().unwrap();
        fill_poly(fl, l, quads, depth);
        return;
    }
    // the biggest hole opened to the outline by two cuts
    let hi = (1..loops.len()).max_by(|&a, &b| area(fl, &loops[a]).abs().partial_cmp(&area(fl, &loops[b]).abs()).unwrap()).unwrap();
    let hole = loops.remove(hi);
    let outer = loops.remove(0);
    let others = loops;
    match open_hole(fl, &outer, &hole, &others) {
        Some((p1, p2)) => {
            stat(3);
            for p in [p1, p2] {
                // the other holes go with the piece that holds them
                let mut ls = vec![p.clone()];
                for h in &others {
                    if inside(fl, &p, fl.p[h[0]]) {
                        ls.push(h.clone());
                    }
                }
                fill_region(fl, ls, quads, depth + 1);
            }
        }
        None => {
            // a fan of triangles paired into quads, over the whole region
            let mut all = vec![outer, hole];
            all.extend(others);
            fallback(fl, &all, quads);
        }
    }
}

fn area(fl: &Flat, l: &[usize]) -> f64 {
    let mut a = 0.0;
    for i in 0..l.len() {
        a += fl.p[l[i]].perp_dot(fl.p[l[(i + 1) % l.len()]]);
    }
    a * 0.5
}

fn inside(fl: &Flat, l: &[usize], q: DVec2) -> bool {
    let mut c = false;
    for i in 0..l.len() {
        let (a, b) = (fl.p[l[i]], fl.p[l[(i + 1) % l.len()]]);
        if (a.y > q.y) != (b.y > q.y) && q.x < a.x + (q.y - a.y) / (b.y - a.y) * (b.x - a.x) {
            c = !c;
        }
    }
    c
}

/// Whether segment a b crosses any edge of these loops other than those
/// at its own ends.
fn crosses(fl: &Flat, loops: &[&[usize]], ia: usize, ib: usize, extra: &[(DVec2, DVec2)]) -> bool {
    let (a, b) = (fl.p[ia], fl.p[ib]);
    let len = (b - a).length();
    let eps = len * 1e-9;
    let seg = |c: DVec2, d: DVec2| -> bool {
        let r = b - a;
        let s = d - c;
        let den = r.perp_dot(s);
        if den.abs() < 1e-18 {
            // parallel: crossing only if collinear and overlapping
            if (c - a).perp_dot(r).abs() > eps * len {
                return false;
            }
            let t0 = (c - a).dot(r) / (len * len);
            let t1 = (d - a).dot(r) / (len * len);
            let (lo, hi) = (t0.min(t1), t0.max(t1));
            return hi > 1e-9 && lo < 1.0 - 1e-9;
        }
        let t = (c - a).perp_dot(s) / den;
        let w = (c - a).perp_dot(r) / den;
        t > 1e-9 && t < 1.0 - 1e-9 && w > -1e-9 && w < 1.0 + 1e-9
    };
    for l in loops {
        for i in 0..l.len() {
            let (c, d) = (l[i], l[(i + 1) % l.len()]);
            if c == ia || c == ib || d == ia || d == ib {
                continue;
            }
            if seg(fl.p[c], fl.p[d]) {
                return true;
            }
        }
        // a point of the loop lying on the segment
        for &c in l.iter() {
            if c == ia || c == ib {
                continue;
            }
            let q = fl.p[c];
            let t = (q - a).dot(b - a) / (len * len);
            if t > 1e-9 && t < 1.0 - 1e-9 && (q - a).perp_dot(b - a).abs() < eps * len.max(1e-12) * 10.0 {
                return true;
            }
        }
    }
    extra.iter().any(|&(c, d)| seg(c, d))
}

/// The turn of loop l at its i-th point (ccw positive), and the inside
/// angle there (between the edge back and the edge on).
fn corner(fl: &Flat, l: &[usize], i: usize) -> (f64, f64) {
    let n = l.len();
    let a = fl.p[l[(i + n - 1) % n]];
    let b = fl.p[l[i]];
    let c = fl.p[l[(i + 1) % n]];
    let d1 = b - a;
    let d2 = c - b;
    let turn = d1.perp_dot(d2).atan2(d1.dot(d2));
    (turn, std::f64::consts::PI - turn)
}

/// The inside angle at point i of loop l split by a cut leaving towards
/// `to`: the part from the edge on to the cut, and the rest.
fn split_angle(fl: &Flat, l: &[usize], i: usize, to: DVec2) -> (f64, f64) {
    let n = l.len();
    let b = fl.p[l[i]];
    let prev = fl.p[l[(i + n - 1) % n]] - b;
    let next = fl.p[l[(i + 1) % n]] - b;
    let cut = to - b;
    let ang = |x: DVec2, y: DVec2| -> f64 {
        // ccw angle from x to y, 0..2π
        let a = x.perp_dot(y).atan2(x.dot(y));
        if a < 0.0 {
            a + std::f64::consts::TAU
        } else {
            a
        }
    };
    let whole = ang(next, prev);
    let first = ang(next, cut);
    (first, whole - first)
}

/// How far an angle part is from a clean one (90°, 180°, 270°): 0 good;
/// under 45° very bad.
fn angle_pen(a: f64) -> f64 {
    let d = a.to_degrees();
    if d < 1.0 {
        return 1e6;
    }
    if d < 45.0 {
        return 4.0 + (45.0 - d) / 10.0;
    }
    let near = [90.0, 180.0, 270.0].iter().map(|t| (d - t).abs()).fold(f64::MAX, f64::min);
    near / 45.0
}

/// How far a direction is from the face's main ones (0 along, 1 at 45°).
fn dir_pen(fl: &Flat, d: DVec2) -> f64 {
    let a = d.y.atan2(d.x) - fl.dir;
    (1.0 - (4.0 * a).cos()) * 0.5
}

/// Points along a cut from a to b, k of them evenly, made in `fl`.
fn cut_points(fl: &mut Flat, a: usize, b: usize, k: usize) -> Vec<usize> {
    let (pa, pb) = (fl.p[a], fl.p[b]);
    (1..=k).map(|i| fl.add(pa.lerp(pb, i as f64 / (k + 1) as f64))).collect()
}

/// How many points a cut of this length takes, with the parity asked.
fn cut_count(len: f64, h: f64, odd: bool) -> usize {
    let want = (len / h - 1.0).max(0.0);
    let mut best = usize::MAX;
    for k in 0..=(want.ceil() as usize + 2) {
        if (k % 2 == 1) == odd && (best == usize::MAX || (k as f64 - want).abs() < (best as f64 - want).abs()) {
            best = k;
        }
    }
    best
}

/// A hole opened by two cuts from its rim to the outline: the two pieces,
/// each an outline (ccw).
fn open_hole(fl: &mut Flat, outer: &[usize], hole: &[usize], others: &[Vec<usize>]) -> Option<(Vec<usize>, Vec<usize>)> {
    let mut all: Vec<&[usize]> = vec![outer, hole];
    for h in others {
        all.push(h);
    }
    // candidate cuts: from each rim point to each outline point
    let mut cuts: Vec<(f64, usize, usize)> = Vec::new();
    for hi in 0..hole.len() {
        for oi in 0..outer.len() {
            let (a, b) = (hole[hi], outer[oi]);
            if crosses(fl, &all, a, b, &[]) {
                continue;
            }
            let d = fl.p[b] - fl.p[a];
            let len = d.length();
            // the cut must leave the hole into the region and come into it
            let (h1, h2) = split_angle(fl, hole, hi, fl.p[b]);
            let (o1, o2) = split_angle(fl, outer, oi, fl.p[a]);
            if h1 <= 0.01 || h2 <= 0.01 || o1 <= 0.01 || o2 <= 0.01 {
                continue;
            }
            let s = len / fl.h * 0.5 + angle_pen(h1) + angle_pen(h2) + angle_pen(o1) + angle_pen(o2) + 2.0 * dir_pen(fl, d);
            cuts.push((s, hi, oi));
        }
    }
    cuts.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap());
    let nh = hole.len();
    for &(_, h1, o1) in cuts.iter().take(12) {
        // the second cut: from the rim's other side
        let mut best: Option<(f64, usize, usize)> = None;
        for &(s, h2, o2) in &cuts {
            if o2 == o1 || h2 == h1 {
                continue;
            }
            let off = (h2 + nh - h1) % nh;
            let half = (off as f64 / nh as f64 - 0.5).abs();
            if half > 0.3 {
                continue;
            }
            let (a1, b1) = (fl.p[hole[h1]], fl.p[outer[o1]]);
            if crosses(fl, &[], hole[h2], outer[o2], &[(a1, b1)]) {
                continue;
            }
            let sc = s + half * 6.0;
            if best.is_none_or(|b| sc < b.0) {
                best = Some((sc, h2, o2));
            }
        }
        let Some((_, h2, o2)) = best else { continue };
        let (len1, len2) = ((fl.p[outer[o1]] - fl.p[hole[h1]]).length(), (fl.p[outer[o2]] - fl.p[hole[h2]]).length());
        // piece 1: outer o1 → o2, cut o2 → h2, hole h2 → h1, cut h1 → o1
        let no = outer.len();
        let arc_o = (o2 + no - o1) % no + 1;
        let arc_h = (h1 + nh - h2) % nh + 1;
        let odd = (arc_o + arc_h) % 2 == 1;
        let k1 = cut_count(len1, fl.h, false);
        let k2 = cut_count(len2, fl.h, odd != (k1 % 2 == 1));
        let c1 = cut_points(fl, outer[o1], hole[h1], k1); // o1 → h1
        let c2 = cut_points(fl, outer[o2], hole[h2], k2); // o2 → h2
        let mut p1: Vec<usize> = (0..arc_o).map(|i| outer[(o1 + i) % no]).collect();
        p1.extend(c2.iter().copied());
        p1.extend((0..arc_h).map(|i| hole[(h2 + i) % nh]));
        p1.extend(c1.iter().rev().copied());
        let arc_o2 = (o1 + no - o2) % no + 1;
        let arc_h2 = (h2 + nh - h1) % nh + 1;
        let mut p2: Vec<usize> = (0..arc_o2).map(|i| outer[(o2 + i) % no]).collect();
        p2.extend(c1.iter().copied());
        p2.extend((0..arc_h2).map(|i| hole[(h1 + i) % nh]));
        p2.extend(c2.iter().rev().copied());
        if area(fl, &p1) > 0.0 && area(fl, &p2) > 0.0 {
            return Some((p1, p2));
        }
    }
    None
}

/// A simple outline (ccw) filled.
fn fill_poly(fl: &mut Flat, l: Vec<usize>, quads: &mut Vec<Vec<usize>>, depth: usize) {
    let n = l.len();
    if n < 4 || n % 2 == 1 {
        fallback(fl, &[l], quads);
        return;
    }
    if n == 4 {
        quads.push(l);
        return;
    }
    if let Some(cs) = grid_corners(fl, &l) {
        if grid(fl, &l, cs, quads) {
            stat(0);
            return;
        }
    }
    if let Some(qs) = diagonal_quads(fl, &l) {
        stat(0);
        quads.extend(qs);
        return;
    }
    if depth < 64 {
        if let Some((a, b)) = best_cut(fl, &l) {
            stat(1);
            fill_poly(fl, a, quads, depth + 1);
            fill_poly(fl, b, quads, depth + 1);
            return;
        }
    }
    fallback(fl, &[l], quads);
}

/// Four corners that make the outline a grid (opposite sides with as many
/// edges), the outline's own corners among them, the best placed.
fn grid_corners(fl: &Flat, l: &[usize]) -> Option<[usize; 4]> {
    let n = l.len();
    let turns: Vec<(f64, f64)> = (0..n).map(|i| corner(fl, l, i)).collect();
    // a concave corner: no grid
    if turns.iter().any(|t| t.0 < -35f64.to_radians()) {
        return None;
    }
    let mut real: Vec<usize> = (0..n).filter(|&i| turns[i].0 > 35f64.to_radians()).collect();
    if real.len() > 4 {
        // the four that turn most, the others gentle bends (as `four_sides`)
        real.sort_by(|&a, &b| turns[b].0.total_cmp(&turns[a].0));
        if real[4..].iter().any(|&i| turns[i].0 > MAX_BEND.to_radians()) {
            return None;
        }
        real.truncate(4);
    }
    let half = n / 2;
    let mut best: Option<(f64, [usize; 4])> = None;
    let len = |i: usize| (fl.p[l[(i + 1) % n]] - fl.p[l[i]]).length();
    let mut cum = vec![0.0; n + 1];
    for i in 0..n {
        cum[i + 1] = cum[i] + len(i);
    }
    let side_len = |a: usize, s: usize| -> f64 {
        let b = a + s;
        if b <= n {
            cum[b] - cum[a]
        } else {
            cum[n] - cum[a] + cum[b - n]
        }
    };
    for i0 in 0..n {
        for s0 in 1..half {
            let s1 = half - s0;
            let cs = [i0, (i0 + s0) % n, (i0 + half) % n, (i0 + half + s0) % n];
            if !real.iter().all(|r| cs.contains(r)) {
                continue;
            }
            let mut pen = 0.0;
            for &c in &cs {
                let inside = turns[c].1.to_degrees();
                pen += ((inside - 90.0) / 90.0).powi(2);
            }
            // each side's edges about as long as the one across
            let ls = [side_len(cs[0], s0), side_len(cs[1], s1), side_len(cs[2], s0), side_len(cs[3], s1)];
            let r0 = (ls[0] / ls[2]).ln().abs();
            let r1 = (ls[1] / ls[3]).ln().abs();
            // the cells about square: the distance across over the count
            let mid = |c: usize, s: usize| -> DVec2 {
                let a = fl.p[l[(c + s / 2) % n]];
                if s % 2 == 0 {
                    a
                } else {
                    (a + fl.p[l[(c + s / 2 + 1) % n]]) * 0.5
                }
            };
            let w = (mid(cs[1], s1) - mid(cs[3], s1)).length() / s0 as f64;
            let h = (mid(cs[0], s0) - mid(cs[2], s0)).length() / s1 as f64;
            let cell = (w.max(1e-18) / h.max(1e-18)).ln().abs();
            // and the sides about straight (a round outline's corners
            // spread evenly round it)
            let mut bend = 0.0;
            for (c, s) in [(cs[0], s0), (cs[1], s1), (cs[2], s0), (cs[3], s1)] {
                let t: f64 = (1..s).map(|k| turns[(c + k) % n].0).sum();
                bend += t * t;
            }
            // and along the face's main directions
            let mut along = 0.0;
            for k in 0..4 {
                along += dir_pen(fl, fl.p[l[cs[(k + 1) % 4]]] - fl.p[l[cs[k]]]);
            }
            pen += r0 + r1 + cell + bend + along;
            if best.is_none_or(|b| pen < b.0) {
                best = Some((pen, cs));
            }
        }
    }
    best.map(|b| b.1)
}

/// The outline made a grid between its four corners (Coons, then relaxed);
/// false when a cell folds.
fn grid(fl: &mut Flat, l: &[usize], cs: [usize; 4], quads: &mut Vec<Vec<usize>>) -> bool {
    let n = l.len();
    let s0 = (cs[1] + n - cs[0]) % n;
    let s1 = (cs[2] + n - cs[1]) % n;
    let at = |k: usize| l[k % n];
    // the sides: bottom i = 0..s0, right j = 0..s1, top i (left to right),
    // left j (bottom to top)
    let bottom: Vec<usize> = (0..=s0).map(|i| at(cs[0] + i)).collect();
    let right: Vec<usize> = (0..=s1).map(|j| at(cs[1] + j)).collect();
    let top: Vec<usize> = (0..=s0).map(|i| at(cs[3] + n - i)).collect();
    let left: Vec<usize> = (0..=s1).map(|j| at(cs[0] + n - j)).collect();
    let frac = |pts: &[usize], fl: &Flat| -> Vec<f64> {
        let mut c = vec![0.0];
        for w in pts.windows(2) {
            c.push(c.last().unwrap() + (fl.p[w[1]] - fl.p[w[0]]).length());
        }
        let t = c.last().copied().unwrap_or(1.0).max(1e-18);
        c.iter().map(|x| x / t).collect()
    };
    let (ub, ut, vl, vr) = (frac(&bottom, fl), frac(&top, fl), frac(&left, fl), frac(&right, fl));
    let p = |k: usize, fl: &Flat| fl.p[k];
    let (c00, c10, c11, c01) = (p(bottom[0], fl), p(bottom[s0], fl), p(top[s0], fl), p(top[0], fl));
    let mut g = vec![vec![usize::MAX; s1 + 1]; s0 + 1];
    for i in 0..=s0 {
        g[i][0] = bottom[i];
        g[i][s1] = top[i];
    }
    for j in 0..=s1 {
        g[0][j] = left[j];
        g[s0][j] = right[j];
    }
    for i in 1..s0 {
        for j in 1..s1 {
            let v = (1.0 - (i as f64 / s0 as f64)) * vl[j] + (i as f64 / s0 as f64) * vr[j];
            let u = (1.0 - v) * ub[i] + v * ut[i];
            let q = p(bottom[i], fl) * (1.0 - v) + p(top[i], fl) * v + p(left[j], fl) * (1.0 - u) + p(right[j], fl) * u
                - (c00 * (1.0 - u) * (1.0 - v) + c10 * u * (1.0 - v) + c11 * u * v + c01 * (1.0 - u) * v);
            g[i][j] = fl.add(q);
        }
    }
    let mut cells: Vec<Vec<usize>> = Vec::new();
    for i in 0..s0 {
        for j in 0..s1 {
            cells.push(vec![g[i][j], g[i + 1][j], g[i + 1][j + 1], g[i][j + 1]]);
        }
    }
    let inner: Vec<usize> = (1..s0).flat_map(|i| (1..s1).map(move |j| (i, j))).map(|(i, j)| g[i][j]).collect();
    let keep: Vec<DVec2> = fl.p.clone();
    relax_points(fl, &cells, &inner, 30);
    if cells.iter().any(|c| !cell_ok(fl, c)) {
        // the Coons points as they were, if those hold
        fl.p = keep;
        if cells.iter().any(|c| !cell_ok(fl, c)) {
            return false;
        }
    }
    quads.extend(cells);
    true
}

/// A cell that does not fold: each corner turns the same way (a straight
/// corner allowed).
fn cell_ok(fl: &Flat, c: &[usize]) -> bool {
    let k = c.len();
    let mut a = 0.0;
    for i in 0..k {
        a += fl.p[c[i]].perp_dot(fl.p[c[(i + 1) % k]]);
    }
    if a <= 0.0 {
        return false;
    }
    let scale = a.abs();
    (0..k).all(|i| {
        let p = fl.p[c[(i + k - 1) % k]];
        let q = fl.p[c[i]];
        let r = fl.p[c[(i + 1) % k]];
        (q - p).perp_dot(r - q) > -1e-6 * scale
    })
}

/// The best straight cut across the outline (see the module's notes): the
/// two pieces, ccw.
fn best_cut(fl: &mut Flat, l: &[usize]) -> Option<(Vec<usize>, Vec<usize>)> {
    let n = l.len();
    let lp: &[usize] = l;
    let turns: Vec<(f64, f64)> = (0..n).map(|i| corner(fl, l, i)).collect();
    let mut best: Option<(f64, usize, usize, usize)> = None;
    let stride = if n > 160 { n / 80 } else { 1 };
    for i in (0..n).step_by(stride) {
        for j in (i + 2..n).step_by(stride) {
            if i == 0 && j == n - 1 {
                continue;
            }
            let (a, b) = (l[i], l[j]);
            let d = fl.p[b] - fl.p[a];
            let len = d.length();
            if len < 1e-12 {
                continue;
            }
            // the cut leaves into the region at both ends
            let (ai1, ai2) = split_angle(fl, lp, i, fl.p[b]);
            let (aj1, aj2) = split_angle(fl, lp, j, fl.p[a]);
            if ai1 <= 1e-3 || ai2 <= 1e-3 || aj1 <= 1e-3 || aj2 <= 1e-3 {
                continue;
            }
            if ai1 + ai2 > turns[i].1 + 1e-6 && (ai1 + ai2 - turns[i].1).abs() > 1e-6 {
                continue;
            }
            if crosses(fl, &[lp], a, b, &[]) || !inside(fl, l, (fl.p[a] + fl.p[b]) * 0.5) {
                continue;
            }
            // piece one: i..=j and the cut's points, piece two: j..=i
            let na = j - i + 1;
            let k = cut_count(len, fl.h, na % 2 == 1);
            let nb = n - (j - i) + 1;
            let (pa, pb) = (na + k, nb + k);
            if pa < 4 || pb < 4 {
                continue;
            }
            let seg = len / (k + 1) as f64;
            let mut s = 0.5 * k as f64 + 2.0 * (angle_pen(ai1) + angle_pen(ai2) + angle_pen(aj1) + angle_pen(aj2));
            s += 1.5 * dir_pen(fl, d);
            s += (seg / fl.h).ln().abs();
            s += 0.02 * len / fl.h;
            // pieces that will be grids or quads
            for (ps, idx) in [(pa, 0), (pb, 1)] {
                if ps == 4 {
                    s -= 1.0;
                } else if piece_grid(fl, l, i, j, k, idx).is_some() {
                    s -= 1.5;
                }
            }
            if best.is_none_or(|b| s < b.0) {
                best = Some((s, i, j, k));
            }
        }
    }
    let (_, i, j, k) = best?;
    let pts = cut_points(fl, l[j], l[i], k); // j → i
    let mut a: Vec<usize> = (i..=j).map(|x| l[x]).collect();
    a.extend(pts.iter().copied());
    let mut b: Vec<usize> = (j..n).chain(0..=i).map(|x| l[x]).collect();
    b.extend(pts.iter().rev().copied());
    Some((a, b))
}

/// A quad's cost: 0 a square, more as its corners close or open or it
/// gets long; None when it folds.
fn quad_cost(fl: &Flat, q: [usize; 4]) -> Option<(f64, f64)> {
    let p = q.map(|i| fl.p[i]);
    let mut worst: f64 = 1.0;
    let mut c = 0.0;
    for k in 0..4 {
        let a = (p[(k + 3) % 4] - p[k]).normalize_or_zero();
        let b = (p[(k + 1) % 4] - p[k]).normalize_or_zero();
        let s = b.perp_dot(a);
        if s < 0.05 {
            return None;
        }
        worst = worst.min(s);
        c += (1.0 - s) * (1.0 - s);
    }
    c += 0.3 * (dir_pen(fl, p[1] - p[0]) + dir_pen(fl, p[2] - p[1]));
    Some((c, worst))
}

/// The outline cut into quads by chords between its own points only (no
/// new point), the best of all ways (the sum of the quads' costs, by
/// dynamic programming over the outline's runs); None when the best has a
/// corner under 27° or over 153°, or a chord much longer than an edge.
fn diagonal_quads(fl: &Flat, l: &[usize]) -> Option<Vec<Vec<usize>>> {
    let n = l.len();
    if n > 40 {
        return None;
    }
    let lp: &[usize] = l;
    let reach = f64::INFINITY;
    // chords that lie inside
    let mut ok = vec![vec![false; n]; n];
    for i in 0..n {
        ok[i][(i + 1) % n] = true;
        ok[(i + 1) % n][i] = true;
    }
    for i in 0..n {
        for j in i + 2..n {
            if i == 0 && j == n - 1 {
                continue;
            }
            let (a, b) = (l[i], l[j]);
            if (fl.p[b] - fl.p[a]).length() > reach {
                continue;
            }
            let (s1, s2) = split_angle(fl, lp, i, fl.p[b]);
            let (t1, t2) = split_angle(fl, lp, j, fl.p[a]);
            if s1 <= 1e-3 || s2 <= 1e-3 || t1 <= 1e-3 || t2 <= 1e-3 {
                continue;
            }
            if crosses(fl, &[lp], a, b, &[]) || !inside(fl, l, (fl.p[a] + fl.p[b]) * 0.5) {
                continue;
            }
            ok[i][j] = true;
            ok[j][i] = true;
        }
    }
    // best[i][j]: the run i..=j closed by chord j → i
    const INF: f64 = f64::INFINITY;
    let mut best = vec![vec![INF; n]; n];
    let mut how: Vec<Vec<(usize, usize, f64)>> = vec![vec![(0, 0, 0.0); n]; n];
    for i in 0..n - 1 {
        best[i][i + 1] = 0.0;
        how[i][i + 1].2 = 1.0;
    }
    for len in (3..n).step_by(2) {
        for i in 0..n - len {
            let j = i + len;
            if !ok[i][j] {
                continue;
            }
            for a in (i + 1..j).step_by(2) {
                if !ok[i][a] || best[i][a] == INF {
                    continue;
                }
                for b in (a + 1..j).step_by(2) {
                    if !ok[a][b] || !ok[b][j] || best[a][b] == INF || best[b][j] == INF {
                        continue;
                    }
                    let Some((c, w)) = quad_cost(fl, [l[i], l[a], l[b], l[j]]) else { continue };
                    let total = c + best[i][a] + best[a][b] + best[b][j];
                    if total < best[i][j] {
                        best[i][j] = total;
                        let worst = w.min(how[i][a].2).min(how[a][b].2).min(how[b][j].2);
                        how[i][j] = (a, b, worst);
                    }
                }
            }
        }
    }
    if best[0][n - 1] == INF || how[0][n - 1].2 < 0.3 {
        return None;
    }
    let mut out = Vec::new();
    let mut stack = vec![(0usize, n - 1)];
    while let Some((i, j)) = stack.pop() {
        if j == i + 1 {
            continue;
        }
        let (a, b, _) = how[i][j];
        out.push(vec![l[i], l[a], l[b], l[j]]);
        stack.push((i, a));
        stack.push((a, b));
        stack.push((b, j));
    }
    Some(out)
}

/// Whether piece `which` of the cut i j (with k points) would be a grid:
/// its outline's turns read without making the points.
fn piece_grid(fl: &Flat, l: &[usize], i: usize, j: usize, k: usize, which: usize) -> Option<[usize; 4]> {
    if k > 0 {
        // the cut's points are new: the check is made on a copy
        let mut t = Flat { p: fl.p.clone(), old: fl.old.clone(), h: fl.h, dir: fl.dir };
        let n = l.len();
        let pts = cut_points(&mut t, l[j], l[i], k);
        let piece: Vec<usize> = if which == 0 {
            (i..=j).map(|x| l[x]).chain(pts.iter().copied()).collect()
        } else {
            (j..n).chain(0..=i).map(|x| l[x]).chain(pts.iter().rev().copied()).collect()
        };
        return grid_corners(&t, &piece);
    }
    let n = l.len();
    let piece: Vec<usize> = if which == 0 { (i..=j).map(|x| l[x]).collect() } else { (j..n).chain(0..=i).map(|x| l[x]).collect() };
    grid_corners(fl, &piece)
}

/// Triangles (ear clipping, holes joined by bridges) paired into quads:
/// what no cut could do.
fn fallback(fl: &mut Flat, loops: &[Vec<usize>], quads: &mut Vec<Vec<usize>>) {
    stat(2);
    if std::env::var("FORME_QUAD_DEBUG").is_ok() {
        eprintln!("  fallback: {} loops, sizes {:?}", loops.len(), loops.iter().map(|l| l.len()).collect::<Vec<_>>());
    }
    // one outline: holes bridged to it at their nearest points
    let mut poly = loops[0].clone();
    for h in &loops[1..] {
        let (mut bi, mut bj, mut bd) = (0, 0, f64::MAX);
        for (i, &a) in poly.iter().enumerate() {
            for (j, &b) in h.iter().enumerate() {
                let d = (fl.p[a] - fl.p[b]).length_squared();
                if d < bd {
                    (bi, bj, bd) = (i, j, d);
                }
            }
        }
        let mut np: Vec<usize> = poly[..=bi].to_vec();
        np.extend((0..=h.len()).map(|k| h[(bj + k) % h.len()]));
        np.extend(poly[bi..].iter().copied());
        poly = np;
    }
    let mut tris: Vec<[usize; 3]> = Vec::new();
    let mut idx = poly.clone();
    let mut guard = 0;
    while idx.len() > 3 && guard < 10_000 {
        guard += 1;
        let k = idx.len();
        let mut cut = None;
        for i in 0..k {
            let (a, b, c) = (idx[(i + k - 1) % k], idx[i], idx[(i + 1) % k]);
            if (fl.p[b] - fl.p[a]).perp_dot(fl.p[c] - fl.p[b]) <= 0.0 {
                continue;
            }
            let ear = idx.iter().all(|&q| {
                if q == a || q == b || q == c {
                    return true;
                }
                let p = fl.p[q];
                let s1 = (fl.p[b] - fl.p[a]).perp_dot(p - fl.p[a]);
                let s2 = (fl.p[c] - fl.p[b]).perp_dot(p - fl.p[b]);
                let s3 = (fl.p[a] - fl.p[c]).perp_dot(p - fl.p[c]);
                !(s1 > 0.0 && s2 > 0.0 && s3 > 0.0)
            });
            if ear {
                cut = Some(i);
                break;
            }
        }
        let i = cut.unwrap_or(0);
        let k = idx.len();
        tris.push([idx[(i + k - 1) % k], idx[i], idx[(i + 1) % k]]);
        idx.remove(i);
    }
    if idx.len() == 3 {
        tris.push([idx[0], idx[1], idx[2]]);
    }
    // pairs across shared edges, convex quads only
    let mut used = vec![false; tris.len()];
    for a in 0..tris.len() {
        if used[a] {
            continue;
        }
        let mut done = false;
        for b in a + 1..tris.len() {
            if used[b] {
                continue;
            }
            for e in 0..3 {
                let (x, y) = (tris[a][e], tris[a][(e + 1) % 3]);
                if let Some(f) = (0..3).find(|&f| tris[b][f] == y && tris[b][(f + 1) % 3] == x) {
                    let z = tris[b][(f + 2) % 3];
                    let q = vec![x, z, y, tris[a][(e + 2) % 3]];
                    if cell_ok(fl, &q) {
                        quads.push(q);
                        used[a] = true;
                        used[b] = true;
                        done = true;
                        break;
                    }
                }
            }
            if done {
                break;
            }
        }
        if !done {
            used[a] = true;
            quads.push(tris[a].to_vec());
        }
    }
}

/// The new points of the face relaxed (each towards its neighbours'
/// middle), a step taken back where a cell would fold.
fn relax(fl: &mut Flat, quads: &[Vec<usize>]) {
    let inner: Vec<usize> = (0..fl.p.len()).filter(|&i| fl.old[i].is_none()).collect();
    relax_points(fl, quads, &inner, 40);
}

fn relax_points(fl: &mut Flat, cells: &[Vec<usize>], inner: &[usize], iters: usize) {
    if inner.is_empty() {
        return;
    }
    let mut nb: HashMap<usize, Vec<usize>> = HashMap::default();
    let free: HashSet<usize> = inner.iter().copied().collect();
    let mut by_point: HashMap<usize, Vec<usize>> = HashMap::default();
    for (ci, c) in cells.iter().enumerate() {
        let k = c.len();
        for i in 0..k {
            let (a, b) = (c[i], c[(i + 1) % k]);
            if free.contains(&a) {
                nb.entry(a).or_default().push(b);
            }
            if free.contains(&b) {
                nb.entry(b).or_default().push(a);
            }
            if free.contains(&a) {
                by_point.entry(a).or_default().push(ci);
            }
        }
    }
    for v in nb.values_mut() {
        v.sort_unstable();
        v.dedup();
    }
    for _ in 0..iters {
        for &v in inner {
            let Some(ns) = nb.get(&v) else { continue };
            if ns.is_empty() {
                continue;
            }
            let target = ns.iter().map(|&q| fl.p[q]).sum::<DVec2>() / ns.len() as f64;
            let old = fl.p[v];
            let was_ok = by_point.get(&v).is_none_or(|cs| cs.iter().all(|&c| cell_ok(fl, &cells[c])));
            fl.p[v] = old.lerp(target, 0.5);
            // a step that folds a cell that held is taken back
            if was_ok && by_point.get(&v).is_some_and(|cs| cs.iter().any(|&c| !cell_ok(fl, &cells[c]))) {
                fl.p[v] = old;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mesh::{check, cube, cylinder};

    fn all_quads(m: &Mesh) -> bool {
        m.faces.iter().all(is_quad)
    }

    #[test]
    fn a_cylinder_s_caps_become_grids() {
        let c = cylinder(10.0, 20.0, 32);
        let (q, r) = full_quad(&c);
        eprintln!("{r:?}, {}", check(&q));
        dump(&q, "cyl32");
        assert!(all_quads(&q), "{r:?}");
        assert!(check(&q).closed());
        assert!((q.volume() - c.volume()).abs() < 1e-6 * c.volume());
        // 32 sides, each cap an 8 × 8 grid
        assert_eq!(q.faces.len(), 32 + 2 * 64);
    }

    fn dump(m: &Mesh, name: &str) {
        if let Ok(dir) = std::env::var("FORME_OBJ") {
            let mut s = String::new();
            for q in &m.pos {
                s += &format!("v {} {} {}\n", q.x, q.y, q.z);
            }
            for f in &m.faces {
                s += "f";
                for v in &f.loops[0] {
                    s += &format!(" {}", v + 1);
                }
                s += "\n";
            }
            std::fs::write(format!("{dir}/{name}.obj"), s).unwrap();
        }
    }

    #[test]
    fn odd_caps_are_paired_through_the_side() {
        let c = cylinder(10.0, 20.0, 15);
        let (q, r) = full_quad(&c);
        eprintln!("{r:?}, {}", check(&q));
        dump(&q, "cyl15");
        assert_eq!(r.paths, 1);
        assert!(all_quads(&q), "{r:?}");
        assert!(check(&q).closed());
        assert!((q.volume() - c.volume()).abs() < 1e-6 * c.volume());
    }

    #[test]
    fn a_box_with_a_hole_through_a_face() {
        // a cube's top face with a square hole (a face of two loops),
        // its walls down to a bottom: built by a boolean
        let b = cube(20.0, 10.0, 20.0);
        let mut tool = cylinder(4.0, 30.0, 24);
        tool.translate(DVec3::new(0.0, -10.0, 0.0));
        let m = crate::boolean(&b, &tool, crate::Op::Sub).unwrap().mesh;
        let (q, r) = full_quad(&m);
        eprintln!("{r:?}, {}", check(&q));
        dump(&q, "boxhole");
        assert!(check(&q).closed());
        assert!((q.volume() - m.volume()).abs() < 1e-6 * m.volume());
        assert_eq!(r.left, 0, "{r:?}");
    }
}
