//! Slide, Solidify, Circularize and Array (Romain, 6 Dec. 2026: "Slide à
//! la Maya / Solidify / Circulize / Array à la Blender"). Each is a step of
//! the object's history (`history::EditOp`); these are the operations on a
//! mesh, the steps name their points by `VRef`s.

use crate::mesh::{ekey, Mesh};
use crate::{HashMap, HashSet};
use glam::{DMat3, DQuat, DVec3};

// ---- Slide ---------------------------------------------------------------

/// A point's rails: the points it slides towards, one each way (Maya's
/// Slide Edge: the edges leaving the picked loop on either side).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rail {
    pub v: u32,
    pub plus: Option<u32>,
    pub minus: Option<u32>,
}

/// The picked edges' rails: each run of edges walked in order, on its left
/// (the face that runs along it the same way) the edge leaving each point
/// there, on its right the other face's. A point where two runs meet takes
/// the first rail found on each side.
pub fn edge_rails(m: &Mesh, edges: &[(u32, u32)]) -> Vec<Rail> {
    let t = m.topo();
    let set: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    let mut nb: HashMap<u32, Vec<u32>> = HashMap::default();
    for &(a, b) in &set {
        nb.entry(a).or_default().push(b);
        nb.entry(b).or_default().push(a);
    }
    for l in nb.values_mut() {
        l.sort_unstable();
    }
    // the runs, each in order: from an end (one neighbour) first, then the
    // loops left
    let mut used: HashSet<(u32, u32)> = HashSet::default();
    let mut runs: Vec<Vec<u32>> = Vec::new();
    let mut starts: Vec<u32> = nb.iter().filter(|(_, l)| l.len() != 2).map(|(v, _)| *v).collect();
    starts.sort_unstable();
    let mut rest: Vec<u32> = nb.keys().copied().collect();
    rest.sort_unstable();
    starts.extend(rest);
    for s in starts {
        loop {
            let Some(&n0) = nb[&s].iter().find(|&&n| !used.contains(&ekey(s, n))) else { break };
            let mut run = vec![s, n0];
            used.insert(ekey(s, n0));
            loop {
                let cur = *run.last().unwrap();
                let l = &nb[&cur];
                if l.len() != 2 {
                    break;
                }
                let Some(&nx) = l.iter().find(|&&n| !used.contains(&ekey(cur, n))) else { break };
                used.insert(ekey(cur, nx));
                run.push(nx);
            }
            runs.push(run);
        }
    }
    let next_in = |a: u32, b: u32| -> Option<(u32, u32)> {
        // the face running a → b: the corner after b and the one before a
        let c = t.half.get(&(a, b))?;
        let l = &m.faces[c.face as usize].loops[c.lp as usize];
        let i = c.i as usize;
        let n = l.len();
        Some((l[(i + 2) % n], l[(i + n - 1) % n]))
    };
    let mut plus: HashMap<u32, u32> = HashMap::default();
    let mut minus: HashMap<u32, u32> = HashMap::default();
    let mut order: Vec<u32> = Vec::new();
    for run in &runs {
        for w in run.windows(2) {
            let (a, b) = (w[0], w[1]);
            for v in [a, b] {
                if !order.contains(&v) {
                    order.push(v);
                }
            }
            // left: the face a → b
            if let Some((after_b, before_a)) = next_in(a, b) {
                plus.entry(b).or_insert(after_b);
                plus.entry(a).or_insert(before_a);
            }
            // right: the face b → a
            if let Some((after_a, before_b)) = next_in(b, a) {
                minus.entry(a).or_insert(after_a);
                minus.entry(b).or_insert(before_b);
            }
        }
    }
    // a rail onto a point of the run itself is no rail (a triangle's
    // corner on the loop)
    order
        .into_iter()
        .map(|v| {
            let keep = |x: Option<&u32>| x.copied().filter(|&w| w != v && !set.contains(&ekey(v, w)));
            Rail { v, plus: keep(plus.get(&v)), minus: keep(minus.get(&v)) }
        })
        .collect()
}

/// The points joined to `v` by an edge.
pub fn neighbours(m: &Mesh, v: u32) -> Vec<u32> {
    let mut out = Vec::new();
    for f in &m.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                if l[i] == v {
                    for w in [l[(i + 1) % l.len()], l[(i + l.len() - 1) % l.len()]] {
                        if w != v && !out.contains(&w) {
                            out.push(w);
                        }
                    }
                }
            }
        }
    }
    out.sort_unstable();
    out
}

/// The points slid: `t` in [-1, 1], towards `plus` (> 0) or `minus` (< 0)
/// by that share of the rail (Maya's relative slide); every point from
/// where it was (a rail's end that slides too is read before it moved).
pub fn slide(m: &mut Mesh, rails: &[Rail], t: f64) {
    let t = t.clamp(-1.0, 1.0);
    let old = m.pos.clone();
    for r in rails {
        let to = if t >= 0.0 { r.plus } else { r.minus };
        if let Some(w) = to {
            let (p, q) = (old[r.v as usize], old[w as usize]);
            m.pos[r.v as usize] = p + (q - p) * t.abs();
        }
    }
}

// ---- Solidify --------------------------------------------------------------

/// What Solidify made: the inner copies' and the rims' new face ids.
pub struct Solid {
    pub inner: Vec<u32>,
    pub rims: Vec<u32>,
}

/// Each point's way out, long enough that the faces round it move by one
/// along their normals (Blender's Even Thickness): the least squares of
/// n·d = 1 over its faces, kept under 3.
fn even_dirs(m: &Mesh) -> Vec<DVec3> {
    let mut acc: Vec<(DMat3, DVec3, usize)> = vec![(DMat3::ZERO, DVec3::ZERO, 0); m.pos.len()];
    for (fi, f) in m.faces.iter().enumerate() {
        let n = m.face_normal(fi);
        let mut seen: Vec<u32> = Vec::new();
        for v in f.corners() {
            if seen.contains(&v) {
                continue;
            }
            seen.push(v);
            let a = &mut acc[v as usize];
            a.0 += DMat3::from_cols(n * n.x, n * n.y, n * n.z);
            a.1 += n;
            a.2 += 1;
        }
    }
    acc.into_iter()
        .map(|(mm, s, k)| {
            if k == 0 {
                return DVec3::ZERO;
            }
            let lam = 1e-9 * k as f64;
            let a = mm + DMat3::IDENTITY * lam;
            let d = if a.determinant().abs() > 1e-24 { a.inverse() * s } else { s.normalize_or_zero() };
            let len = d.length();
            if len > 3.0 {
                d * (3.0 / len)
            } else if len < 1e-9 {
                s.normalize_or_zero()
            } else {
                d
            }
        })
        .collect()
}

/// The surface given a thickness `t` (Blender's Solidify): its faces moved
/// out by `t (offset + 1) / 2`, a copy of them turned over at `t (offset −
/// 1) / 2` (offset −1: the thickness behind the faces, 1: in front, 0: half
/// each way), each open border closed by a rim of quads. A closed part
/// becomes a shell with a hollow inside. The faces keep their ids.
pub fn solidify(m: &mut Mesh, t: f64, offset: f64) -> Result<Solid, String> {
    if m.faces.is_empty() {
        return Err("no faces".into());
    }
    if t.abs() < 1e-9 {
        return Err("no thickness".into());
    }
    let topo = m.topo();
    let dirs = even_dirs(m);
    let off = offset.clamp(-1.0, 1.0);
    let (up, lo) = (t * (off + 1.0) * 0.5, t * (off - 1.0) * 0.5);
    let n = m.pos.len();
    let used: HashSet<u32> = m.faces.iter().flat_map(|f| f.corners()).collect();
    let old = m.pos.clone();
    let mut low = vec![u32::MAX; n];
    for v in 0..n as u32 {
        if used.contains(&v) {
            low[v as usize] = m.add_vert(old[v as usize] + dirs[v as usize] * lo);
        }
    }
    for v in 0..n {
        if used.contains(&(v as u32)) {
            m.pos[v] = old[v] + dirs[v] * up;
        }
    }
    let faces = m.faces.clone();
    let mut inner = Vec::new();
    for f in &faces {
        let loops: Vec<Vec<u32>> = f.loops.iter().map(|l| l.iter().rev().map(|&v| low[v as usize]).collect()).collect();
        inner.push(m.add_face(loops, f.mat));
    }
    // the open borders: an edge a → b with no face running b → a
    let mut rims = Vec::new();
    let mut half: Vec<((u32, u32), u16)> = topo.half.iter().filter(|(&(a, b), _)| !topo.half.contains_key(&(b, a))).map(|(&k, c)| (k, faces[c.face as usize].mat)).collect();
    half.sort_unstable_by_key(|x| x.0);
    for ((a, b), mat) in half {
        let quad = vec![b, a, low[a as usize], low[b as usize]];
        rims.push(m.add_face(vec![quad], mat));
    }
    Ok(Solid { inner, rims })
}

// ---- Circularize -------------------------------------------------------------

/// The points of each loop put on a circle (Maya's Circularize): in the
/// loop's own plane (its Newell normal, through its middle), at their mean
/// distance from the middle times `scale`, evenly round in the loop's
/// order, turned to move them least. The points inside (`inner`) follow the
/// loops' moves, each by the moves of the loop points nearest it.
pub fn circularize(m: &mut Mesh, loops: &[Vec<u32>], inner: &[u32], scale: f64) -> Result<(), String> {
    if loops.iter().all(|l| l.len() < 3) {
        return Err("a circle needs 3 points or more in a loop".into());
    }
    let old = m.pos.clone();
    let mut moves: Vec<(DVec3, DVec3)> = Vec::new();
    for lp in loops.iter().filter(|l| l.len() >= 3) {
        let k = lp.len();
        let c = lp.iter().map(|&v| old[v as usize]).sum::<DVec3>() / k as f64;
        let mut nn = DVec3::ZERO;
        for i in 0..k {
            let (p, q) = (old[lp[i] as usize] - c, old[lp[(i + 1) % k] as usize] - c);
            nn += p.cross(q);
        }
        let Some(n) = nn.try_normalize() else { return Err("its points lie on a line".into()) };
        let flat = |p: DVec3| {
            let d = p - c;
            d - n * d.dot(n)
        };
        let r = lp.iter().map(|&v| flat(old[v as usize]).length()).sum::<f64>() / k as f64 * scale.max(1e-3);
        if r < 1e-9 {
            return Err("its points meet at one place".into());
        }
        let u = flat(old[lp[0] as usize]).try_normalize().unwrap_or_else(|| n.any_orthonormal_vector());
        let w = n.cross(u);
        // the turn that moves them least: the mean of each point's angle
        // less its place round the circle
        let step = std::f64::consts::TAU / k as f64;
        let (mut sx, mut sy) = (0.0, 0.0);
        for (i, &v) in lp.iter().enumerate() {
            let d = flat(old[v as usize]);
            let a = d.dot(w).atan2(d.dot(u)) - step * i as f64;
            sx += a.cos();
            sy += a.sin();
        }
        let a0 = sy.atan2(sx);
        for (i, &v) in lp.iter().enumerate() {
            let a = a0 + step * i as f64;
            let to = c + (u * a.cos() + w * a.sin()) * r;
            moves.push((old[v as usize], to - old[v as usize]));
            m.pos[v as usize] = to;
        }
    }
    let on: HashSet<u32> = loops.iter().flatten().copied().collect();
    for &v in inner {
        if on.contains(&v) {
            continue;
        }
        let p = old[v as usize];
        let (mut sw, mut sd) = (0.0, DVec3::ZERO);
        for (q, d) in &moves {
            let w = 1.0 / ((p - *q).length_squared() + 1e-12);
            sw += w;
            sd += *d * w;
        }
        if sw > 0.0 {
            m.pos[v as usize] = p + sd / sw;
        }
    }
    Ok(())
}

/// The picked edges' closed loops, each in order (a run that does not
/// close is left out).
pub fn edge_cycles(m: &Mesh, edges: &[(u32, u32)]) -> Vec<Vec<u32>> {
    let _ = m;
    let mut nb: HashMap<u32, Vec<u32>> = HashMap::default();
    for &(a, b) in edges {
        let (a, b) = ekey(a, b);
        if a == b {
            continue;
        }
        for (x, y) in [(a, b), (b, a)] {
            let l = nb.entry(x).or_default();
            if !l.contains(&y) {
                l.push(y);
            }
        }
    }
    let mut keys: Vec<u32> = nb.keys().copied().collect();
    keys.sort_unstable();
    let mut seen: HashSet<u32> = HashSet::default();
    let mut out = Vec::new();
    for s in keys {
        if seen.contains(&s) || nb[&s].len() != 2 {
            continue;
        }
        let mut lp = vec![s];
        let mut prev = s;
        let mut cur = nb[&s][0].min(nb[&s][1]);
        let mut ok = false;
        while nb.get(&cur).map(|l| l.len() == 2).unwrap_or(false) {
            if cur == s {
                ok = true;
                break;
            }
            lp.push(cur);
            let l = &nb[&cur];
            let nx = if l[0] == prev { l[1] } else { l[0] };
            prev = cur;
            cur = nx;
            if lp.len() > nb.len() + 1 {
                break;
            }
        }
        for &v in &lp {
            seen.insert(v);
        }
        if ok && lp.len() >= 3 {
            out.push(lp);
        }
    }
    out
}

/// A region of faces (by index): its border loops, each running as the
/// region's faces do round it, and the points inside it.
pub fn region_loops(m: &Mesh, faces: &[usize]) -> (Vec<Vec<u32>>, Vec<u32>) {
    let t = m.topo();
    let inside: HashSet<usize> = faces.iter().copied().collect();
    let mut next: HashMap<u32, u32> = HashMap::default();
    let mut on: HashSet<u32> = HashSet::default();
    for &f in faces {
        for l in &m.faces[f].loops {
            for i in 0..l.len() {
                let (a, b) = (l[i], l[(i + 1) % l.len()]);
                let other = t.half.get(&(b, a)).map(|c| c.face as usize);
                if other.map(|o| !inside.contains(&o)).unwrap_or(true) {
                    next.insert(a, b);
                    on.insert(a);
                    on.insert(b);
                }
            }
        }
    }
    let mut keys: Vec<u32> = next.keys().copied().collect();
    keys.sort_unstable();
    let mut seen: HashSet<u32> = HashSet::default();
    let mut loops = Vec::new();
    for s in keys {
        if seen.contains(&s) {
            continue;
        }
        let mut lp = vec![s];
        seen.insert(s);
        let mut cur = next[&s];
        while cur != s {
            if !seen.insert(cur) {
                break;
            }
            lp.push(cur);
            match next.get(&cur) {
                Some(&n) => cur = n,
                None => break,
            }
        }
        if cur == s && lp.len() >= 3 {
            loops.push(lp);
        }
    }
    let mut inner: Vec<u32> = faces.iter().flat_map(|&f| m.faces[f].corners().collect::<Vec<_>>()).filter(|v| !on.contains(v)).collect();
    inner.sort_unstable();
    inner.dedup();
    (loops, inner)
}

/// Points with no loop of their own, put in order round their middle (in
/// their best plane) to make one.
pub fn order_round(m: &Mesh, verts: &[u32]) -> Vec<u32> {
    let k = verts.len();
    if k < 3 {
        return verts.to_vec();
    }
    let c = verts.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / k as f64;
    // the plane: the largest of the triangles from the middle, summed the
    // same way round
    let mut n = DVec3::ZERO;
    let p0 = m.pos[verts[0] as usize] - c;
    for &v in &verts[1..] {
        let x = p0.cross(m.pos[v as usize] - c);
        n += if x.dot(n) < 0.0 { -x } else { x };
    }
    let n = n.try_normalize().unwrap_or(DVec3::Y);
    let u = (p0 - n * p0.dot(n)).try_normalize().unwrap_or_else(|| n.any_orthonormal_vector());
    let w = n.cross(u);
    let mut out: Vec<(f64, u32)> = verts.iter().map(|&v| {
        let d = m.pos[v as usize] - c;
        (d.dot(w).atan2(d.dot(u)), v)
    }).collect();
    out.sort_by(|a, b| a.0.total_cmp(&b.0));
    out.into_iter().map(|x| x.1).collect()
}

// ---- Array -------------------------------------------------------------------

/// How the copies are laid: one after the other along a way, or round an
/// axis.
#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
pub enum ArrayKind {
    Linear,
    Radial,
}

/// Blender's Array modifier, as a step: `count` copies in all (the source
/// is the first). Linear: each the one before moved along `axis` by `rel`
/// times the part's size along it plus `gap` mm (Blender's relative and
/// constant offsets). Radial: each turned round `axis` through `centre` by
/// `angle` over the copies (360: evenly all round; else the last at
/// `angle`). `merge`: the points the copies share made one.
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct Array {
    pub kind: ArrayKind,
    pub count: usize,
    pub axis: [f64; 3],
    pub rel: f64,
    pub gap: f64,
    pub angle: f64,
    pub centre: [f64; 3],
    pub merge: bool,
}

pub const ARRAY_MAX: usize = 200;

impl Array {
    /// Each copy's move (the first the identity): a linear map and a
    /// translation, x ↦ lin x + t.
    pub fn moves(&self, m: &Mesh) -> Vec<(DMat3, DVec3)> {
        let n = self.count.clamp(1, ARRAY_MAX);
        let ax = DVec3::from_array(self.axis).normalize_or(DVec3::X);
        match self.kind {
            ArrayKind::Linear => {
                let (lo, hi) = m.pos.iter().fold((f64::MAX, f64::MIN), |(l, h), p| (l.min(p.dot(ax)), h.max(p.dot(ax))));
                let size = if lo <= hi { hi - lo } else { 0.0 };
                let step = ax * (self.rel * size + self.gap);
                (0..n).map(|k| (DMat3::IDENTITY, step * k as f64)).collect()
            }
            ArrayKind::Radial => {
                let full = self.angle.abs() >= 360.0 - 1e-6;
                let each = if full || n < 2 { self.angle / n as f64 } else { self.angle / (n - 1) as f64 };
                let c = DVec3::from_array(self.centre);
                (0..n)
                    .map(|k| {
                        let q = DQuat::from_axis_angle(ax, (each * k as f64).to_radians());
                        let lin = DMat3::from_quat(q);
                        (lin, c - lin * c)
                    })
                    .collect()
            }
        }
    }
}

/// What an Array made: each copy's move and the source's face middles by
/// id, so a component picked on a copy is named on the source (an edit made
/// on any copy is made on the source, every copy following).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct ArrayMade {
    pub moves: Vec<(DMat3, DVec3)>,
    pub src: HashMap<u32, DVec3>,
}

impl ArrayMade {
    /// The copy a point next to these faces is on: the one whose move
    /// taken back puts it nearest those faces' middles on the source.
    pub fn copy_of(&self, q: DVec3, faces: &[u32]) -> usize {
        let cs: Vec<DVec3> = faces.iter().filter_map(|id| self.src.get(id).copied()).collect();
        let mut best = (f64::MAX, 0);
        for (k, (lin, t)) in self.moves.iter().enumerate() {
            let inv = lin.inverse();
            let p = inv * (q - *t);
            let d = if cs.is_empty() {
                self.src.values().map(|c| (p - *c).length()).fold(f64::MAX, f64::min)
            } else {
                cs.iter().map(|c| (p - *c).length()).fold(f64::MAX, f64::min)
            };
            if d < best.0 - 1e-9 {
                best = (d, k);
            }
        }
        best.1
    }

    /// A point of copy `k` taken back onto the source.
    pub fn back(&self, k: usize, q: DVec3) -> DVec3 {
        let (lin, t) = self.moves.get(k).copied().unwrap_or((DMat3::IDENTITY, DVec3::ZERO));
        lin.inverse() * (q - t)
    }

    /// A move (a vector) on copy `k` as made on the source.
    pub fn back_vec(&self, k: usize, d: DVec3) -> DVec3 {
        let lin = self.moves.get(k).map(|x| x.0).unwrap_or(DMat3::IDENTITY);
        lin.inverse() * d
    }
}

/// The copies made: each copy's faces keep the source's ids (as the pieces
/// of a cut do), so a face picked on any copy names the source's.
pub fn array(m: &mut Mesh, a: &Array) -> Result<ArrayMade, String> {
    if m.faces.is_empty() {
        return Err("no faces".into());
    }
    if a.count < 2 {
        return Err("it needs 2 copies or more".into());
    }
    let moves = a.moves(m);
    let mut src: HashMap<u32, DVec3> = HashMap::default();
    for (i, f) in m.faces.iter().enumerate() {
        src.entry(f.id).or_insert_with(|| m.face_centre(i));
    }
    let source = m.clone();
    let n = source.pos.len() as u32;
    for (k, (lin, t)) in moves.iter().enumerate().skip(1) {
        let base = n * k as u32;
        m.pos.extend(source.pos.iter().map(|p| *lin * *p + *t));
        for f in &source.faces {
            let loops = f.loops.iter().map(|l| l.iter().map(|v| v + base).collect()).collect();
            m.faces.push(crate::mesh::Face { loops, id: f.id, mat: f.mat });
        }
    }
    if a.merge {
        let d = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(1.0);
        m.weld((d * 1e-6).max(1e-5));
    }
    Ok(ArrayMade { moves, src })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mesh::{check, cube, cylinder, plane};

    #[test]
    fn a_loop_slid_both_ways() {
        // a cube's middle loop round its sides, cut by a loop cut
        let mut m = cube(20.0, 20.0, 20.0);
        let side = (0..m.faces.len()).find(|&f| m.face_normal(f).x > 0.9).unwrap();
        let l = m.faces[side].loops[0].clone();
        let lp = crate::ops::loop_cut(&mut m, (l[0], l[1]), 0.5);
        assert!(!lp.is_empty());
        let rails = edge_rails(&m, &lp);
        assert_eq!(rails.len(), 4);
        assert!(rails.iter().all(|r| r.plus.is_some() && r.minus.is_some()));
        let ys: Vec<f64> = rails.iter().map(|r| m.pos[r.v as usize].y).collect();
        let mut a = m.clone();
        slide(&mut a, &rails, 0.5);
        let mut b = m.clone();
        slide(&mut b, &rails, -0.5);
        for (r, y) in rails.iter().zip(&ys) {
            let (ya, yb) = (a.pos[r.v as usize].y, b.pos[r.v as usize].y);
            // one way up, the other down, each a quarter of the side
            assert!(((ya - y).abs() - 5.0).abs() < 1e-9, "{ya} {y}");
            assert!(((yb - y).abs() - 5.0).abs() < 1e-9);
            assert!((ya - y) * (yb - y) < 0.0);
        }
        assert!(check(&a).closed());
    }

    #[test]
    fn a_plane_made_solid() {
        let mut m = plane(30.0, 2);
        let n = m.faces.len();
        let s = solidify(&mut m, 2.0, -1.0).unwrap();
        assert_eq!(s.inner.len(), n);
        assert_eq!(s.rims.len(), 8);
        let r = check(&m);
        assert!(r.closed(), "{r:?}");
        assert!((m.volume() - 30.0 * 30.0 * 2.0).abs() < 1e-4, "{}", m.volume());
        // the plane faces up: the thickness under it
        let (lo, hi) = m.bounds().unwrap();
        assert!((hi.y - 0.0).abs() < 1e-6 && (lo.y + 2.0).abs() < 1e-6);
    }

    #[test]
    fn a_box_without_its_top_made_solid_evenly() {
        let mut m = cube(20.0, 20.0, 20.0);
        let top = (0..m.faces.len()).find(|&f| m.face_normal(f).y > 0.9).unwrap();
        m.faces.remove(top);
        m.compact();
        solidify(&mut m, 2.0, -1.0).unwrap();
        assert!(check(&m).closed());
        // walls of 2 everywhere: 20³ − 16 × 16 × 18
        let want = 8000.0 - 16.0 * 16.0 * 18.0;
        assert!((m.volume() - want).abs() < 1e-4, "{} {}", m.volume(), want);
    }

    #[test]
    fn a_square_made_a_circle() {
        let mut m = plane(20.0, 1);
        let lp = m.faces[0].loops[0].clone();
        circularize(&mut m, &[lp.clone()], &[], 1.0).unwrap();
        let c = lp.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / 4.0;
        let r0 = (m.pos[lp[0] as usize] - c).length();
        for &v in &lp {
            assert!(((m.pos[v as usize] - c).length() - r0).abs() < 1e-9);
        }
        // a square's corners are on a circle already: nothing moves far
        assert!((r0 - 200f64.sqrt()).abs() < 1e-9);
    }

    #[test]
    fn a_region_border_made_round() {
        let mut m = plane(30.0, 3);
        let all: Vec<usize> = (0..m.faces.len()).collect();
        let (loops, inner) = region_loops(&m, &all);
        assert_eq!(loops.len(), 1);
        assert_eq!(loops[0].len(), 12);
        assert_eq!(inner.len(), 4);
        circularize(&mut m, &loops, &inner, 1.0).unwrap();
        let c = DVec3::ZERO;
        let r = (m.pos[loops[0][0] as usize] - c).length();
        for &v in &loops[0] {
            assert!(((m.pos[v as usize] - c).length() - r).abs() < 1e-6);
        }
        assert!(check(&m).bad == 0);
    }

    #[test]
    fn arrays_laid_and_found_back() {
        let mut m = cube(10.0, 10.0, 10.0);
        let a = Array { kind: ArrayKind::Linear, count: 4, axis: [1.0, 0.0, 0.0], rel: 1.0, gap: 2.0, angle: 360.0, centre: [0.0; 3], merge: false };
        let made = array(&mut m, &a).unwrap();
        assert_eq!(m.faces.len(), 24);
        assert!((m.volume() - 4000.0).abs() < 1e-6);
        let (lo, hi) = m.bounds().unwrap();
        assert!((hi.x - lo.x - (4.0 * 10.0 + 3.0 * 2.0)).abs() < 1e-9);
        // a point of the third copy is named on the source
        let q = DVec3::new(5.0 + 24.0, 10.0, 5.0);
        let top = m.faces.iter().find(|f| f.id > 0).map(|f| f.id).unwrap();
        let _ = top;
        let ids: Vec<u32> = m.faces.iter().map(|f| f.id).take(6).collect();
        assert_eq!(made.copy_of(q, &ids), 2);
        assert!((made.back(2, q) - DVec3::new(5.0, 10.0, 5.0)).length() < 1e-9);
        // round: 6 cylinders round the Y axis, merged where they touch
        let mut c = cylinder(3.0, 10.0, 16);
        c.translate(DVec3::new(20.0, 0.0, 0.0));
        let r = Array { kind: ArrayKind::Radial, count: 6, axis: [0.0, 1.0, 0.0], rel: 0.0, gap: 0.0, angle: 360.0, centre: [0.0; 3], merge: true };
        let made = array(&mut c, &r).unwrap();
        assert_eq!(made.moves.len(), 6);
        assert!(check(&c).closed());
        let one = cylinder(3.0, 10.0, 16).volume();
        assert!((c.volume() - 6.0 * one).abs() < 1e-6);
    }

    #[test]
    fn copies_merged_where_they_meet() {
        let mut m = cube(10.0, 10.0, 10.0);
        let x = (0..m.faces.len()).find(|&f| m.face_normal(f).x > 0.9).unwrap();
        let mx = (0..m.faces.len()).find(|&f| m.face_normal(f).x < -0.9).unwrap();
        // an open tube along X: its ends taken off, copies end to end
        let (a, b) = (x.max(mx), x.min(mx));
        m.faces.remove(a);
        m.faces.remove(b);
        m.compact();
        let a = Array { kind: ArrayKind::Linear, count: 3, axis: [1.0, 0.0, 0.0], rel: 1.0, gap: 0.0, angle: 360.0, centre: [0.0; 3], merge: true };
        array(&mut m, &a).unwrap();
        assert_eq!(m.pos.len(), 16);
        let r = check(&m);
        assert_eq!(r.bad, 0, "{r:?}");
    }
}
