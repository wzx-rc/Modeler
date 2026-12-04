//! The polygon mesh: n-gons with holes, each face with a stable id.
//!
//! A face is a list of loops of vertex indices: the first is its outline,
//! counter-clockwise seen from outside (its normal by Newell's rule), the
//! others its holes, clockwise. Nothing else is stored: edges, corners and
//! their neighbours are found from the loops (`Topo`), so a face with a hole
//! is as ordinary as a quad (Maya cannot have one).
//!
//! `Face::id` follows the face through every operation (a boolean, a bevel,
//! an extrusion keep the ids of the faces they keep or cut; new faces get
//! new ids from `Mesh::next_id`): a selection or a material named by id
//! survives the edits.

use glam::DVec3;
use serde::{Deserialize, Serialize};
use crate::HashMap;

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Face {
    pub loops: Vec<Vec<u32>>,
    pub id: u32,
    #[serde(default)]
    pub mat: u16,
}

impl Face {
    pub fn outer(&self) -> &[u32] {
        &self.loops[0]
    }
    pub fn corners(&self) -> impl Iterator<Item = u32> + '_ {
        self.loops.iter().flatten().copied()
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Mesh {
    pub pos: Vec<DVec3>,
    pub faces: Vec<Face>,
    pub next_id: u32,
}

/// A corner: a face, one of its loops, the place in that loop.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Corner {
    pub face: u32,
    pub lp: u32,
    pub i: u32,
}

/// The mesh's connectivity: each directed edge (a → b, as a loop runs) and
/// the corner it leaves from.
pub struct Topo {
    pub half: HashMap<(u32, u32), Corner>,
    /// Undirected edges, (low, high), each once.
    pub edges: Vec<(u32, u32)>,
}

pub fn ekey(a: u32, b: u32) -> (u32, u32) {
    if a < b {
        (a, b)
    } else {
        (b, a)
    }
}

impl Mesh {
    pub fn new() -> Mesh {
        Mesh { pos: Vec::new(), faces: Vec::new(), next_id: 1 }
    }

    pub fn new_id(&mut self) -> u32 {
        let id = self.next_id.max(1);
        self.next_id = id + 1;
        id
    }

    pub fn add_vert(&mut self, p: DVec3) -> u32 {
        self.pos.push(p);
        (self.pos.len() - 1) as u32
    }

    /// Adds a face of these loops with a new id; returns the id.
    pub fn add_face(&mut self, loops: Vec<Vec<u32>>, mat: u16) -> u32 {
        let id = self.new_id();
        self.faces.push(Face { loops, id, mat });
        id
    }

    pub fn face_by_id(&self, id: u32) -> Option<usize> {
        self.faces.iter().position(|f| f.id == id)
    }

    /// Newell's normal of a loop (not unit; its length is twice the area).
    pub fn loop_normal(&self, lp: &[u32]) -> DVec3 {
        let mut n = DVec3::ZERO;
        for i in 0..lp.len() {
            let p = self.pos[lp[i] as usize];
            let q = self.pos[lp[(i + 1) % lp.len()] as usize];
            n += DVec3::new((p.y - q.y) * (p.z + q.z), (p.z - q.z) * (p.x + q.x), (p.x - q.x) * (p.y + q.y));
        }
        n
    }

    pub fn face_normal(&self, f: usize) -> DVec3 {
        let n = self.loop_normal(&self.faces[f].loops[0]);
        n.try_normalize().unwrap_or(DVec3::Z)
    }

    /// The face's area (its outline less its holes).
    pub fn face_area(&self, f: usize) -> f64 {
        let n = self.face_normal(f);
        self.faces[f].loops.iter().map(|l| self.loop_normal(l).dot(n) * 0.5).sum()
    }

    /// The middle of the face's outline points.
    pub fn face_centre(&self, f: usize) -> DVec3 {
        let l = &self.faces[f].loops[0];
        l.iter().map(|&v| self.pos[v as usize]).sum::<DVec3>() / l.len().max(1) as f64
    }

    pub fn topo(&self) -> Topo {
        let mut half = HashMap::with_capacity_and_hasher(self.faces.len() * 4, Default::default());
        let mut edges = Vec::new();
        for (fi, f) in self.faces.iter().enumerate() {
            for (li, l) in f.loops.iter().enumerate() {
                for i in 0..l.len() {
                    let (a, b) = (l[i], l[(i + 1) % l.len()]);
                    if half.insert((a, b), Corner { face: fi as u32, lp: li as u32, i: i as u32 }).is_none() && !half.contains_key(&(b, a)) {
                        edges.push(ekey(a, b));
                    }
                }
            }
        }
        edges.sort_unstable();
        edges.dedup();
        Topo { half, edges }
    }

    /// Every undirected edge, (low, high).
    pub fn edges(&self) -> Vec<(u32, u32)> {
        self.topo().edges
    }

    /// The faces on either side of an edge (by index), the one that runs
    /// a → b first.
    pub fn edge_faces(&self, t: &Topo, a: u32, b: u32) -> (Option<usize>, Option<usize>) {
        (t.half.get(&(a, b)).map(|c| c.face as usize), t.half.get(&(b, a)).map(|c| c.face as usize))
    }

    /// Vertices no face uses are taken out, the others renumbered.
    pub fn compact(&mut self) {
        let mut used = vec![false; self.pos.len()];
        for f in &self.faces {
            for v in f.corners() {
                used[v as usize] = true;
            }
        }
        let mut map = vec![u32::MAX; self.pos.len()];
        let mut pos = Vec::with_capacity(self.pos.len());
        for (i, p) in self.pos.iter().enumerate() {
            if used[i] {
                map[i] = pos.len() as u32;
                pos.push(*p);
            }
        }
        self.pos = pos;
        for f in &mut self.faces {
            for l in &mut f.loops {
                for v in l.iter_mut() {
                    *v = map[*v as usize];
                }
            }
        }
    }

    /// Repeated points in a loop (a → a) are dropped, loops under 3 points
    /// and faces with no outline left are taken away.
    pub fn tidy(&mut self) {
        for f in &mut self.faces {
            for l in &mut f.loops {
                l.dedup();
                while l.len() > 1 && l.first() == l.last() {
                    l.pop();
                }
            }
            let outer_ok = f.loops.first().map(|l| l.len() >= 3).unwrap_or(false);
            if !outer_ok {
                f.loops.clear();
            }
            f.loops.retain(|l| l.len() >= 3);
        }
        self.faces.retain(|f| !f.loops.is_empty());
    }

    /// Points that lie on a straight line between their two neighbours, in
    /// every loop that holds them, with exactly two edges, are dissolved
    /// (a boolean's or a cut's leftovers on a straight edge).
    pub fn dissolve_collinear(&mut self, tol: f64) {
        let n = self.pos.len();
        // for each vertex: the neighbour pairs (prev, next) of its corners
        let mut nb: Vec<Vec<(u32, u32)>> = vec![Vec::new(); n];
        for f in &self.faces {
            for l in &f.loops {
                for i in 0..l.len() {
                    let v = l[i];
                    nb[v as usize].push((l[(i + l.len() - 1) % l.len()], l[(i + 1) % l.len()]));
                }
            }
        }
        let mut gone = vec![false; n];
        for v in 0..n {
            let c = &nb[v];
            if c.is_empty() || c.len() > 2 {
                continue;
            }
            let (a, b) = c[0];
            if a == b {
                continue;
            }
            // every corner between the same two points (either way round)
            if !c.iter().all(|&(p, q)| (p == a && q == b) || (p == b && q == a)) {
                continue;
            }
            // two corners (a closed edge chain) or one on an open border
            let (pa, pb, pv) = (self.pos[a as usize], self.pos[b as usize], self.pos[v]);
            let ab = pb - pa;
            let l2 = ab.length_squared();
            if l2 < 1e-24 {
                continue;
            }
            let t = (pv - pa).dot(ab) / l2;
            if t <= 0.0 || t >= 1.0 {
                continue;
            }
            let off = (pa + ab * t - pv).length();
            if off <= tol * l2.sqrt().max(1.0) {
                gone[v] = true;
            }
        }
        // two neighbours both gone could leave a face short: keep loops ≥ 3
        for f in &mut self.faces {
            for l in &mut f.loops {
                let kept: Vec<u32> = l.iter().copied().filter(|&v| !gone[v as usize]).collect();
                if kept.len() >= 3 {
                    *l = kept;
                }
            }
        }
        self.compact();
    }

    /// Vertices closer than `eps` are made one.
    pub fn weld(&mut self, eps: f64) {
        let cell = eps.max(1e-12) * 2.0;
        let mut grid: HashMap<(i64, i64, i64), Vec<u32>> = HashMap::default();
        let mut map: Vec<u32> = (0..self.pos.len() as u32).collect();
        for i in 0..self.pos.len() {
            let p = self.pos[i];
            let k = ((p.x / cell).floor() as i64, (p.y / cell).floor() as i64, (p.z / cell).floor() as i64);
            let mut found = None;
            'o: for dx in -1..=1 {
                for dy in -1..=1 {
                    for dz in -1..=1 {
                        if let Some(list) = grid.get(&(k.0 + dx, k.1 + dy, k.2 + dz)) {
                            for &j in list {
                                if (self.pos[j as usize] - p).length() <= eps {
                                    found = Some(j);
                                    break 'o;
                                }
                            }
                        }
                    }
                }
            }
            match found {
                Some(j) => map[i] = j,
                None => grid.entry(k).or_default().push(i as u32),
            }
        }
        for f in &mut self.faces {
            for l in &mut f.loops {
                for v in l.iter_mut() {
                    *v = map[*v as usize];
                }
            }
        }
        self.tidy();
        self.compact();
    }

    pub fn translate(&mut self, d: DVec3) {
        for p in &mut self.pos {
            *p += d;
        }
    }

    pub fn bounds(&self) -> Option<(DVec3, DVec3)> {
        let mut it = self.pos.iter();
        let first = *it.next()?;
        Some(it.fold((first, first), |(lo, hi), &p| (lo.min(p), hi.max(p))))
    }

    /// Appends another mesh; its faces get new ids. Returns the new ids.
    pub fn append(&mut self, other: &Mesh) -> Vec<u32> {
        let base = self.pos.len() as u32;
        self.pos.extend_from_slice(&other.pos);
        let mut ids = Vec::new();
        for f in &other.faces {
            let loops = f.loops.iter().map(|l| l.iter().map(|v| v + base).collect()).collect();
            ids.push(self.add_face(loops, f.mat));
        }
        ids
    }

    /// The face indices of these ids.
    pub fn faces_of(&self, ids: &[u32]) -> Vec<usize> {
        self.faces.iter().enumerate().filter(|(_, f)| ids.contains(&f.id)).map(|(i, _)| i).collect()
    }

    /// The volume enclosed (positive for a closed mesh facing out).
    pub fn volume(&self) -> f64 {
        let mut v = 0.0;
        for f in 0..self.faces.len() {
            for t in crate::tess::triangulate(self, f) {
                let (a, b, c) = (self.pos[t[0] as usize], self.pos[t[1] as usize], self.pos[t[2] as usize]);
                v += a.dot(b.cross(c)) / 6.0;
            }
        }
        v
    }
}

/// What is wrong with a mesh, counted (`check`).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Report {
    /// Edges with one face (an open border).
    pub open: usize,
    /// Edges run twice the same way (two faces turned against each other),
    /// or by more than two faces.
    pub bad: usize,
    /// Loops with a repeated point, or under three points.
    pub degenerate: usize,
    /// Edges of no length.
    pub zero: usize,
    /// Faces whose points stray off their plane by more than 1e-6 of
    /// their size.
    pub bent: usize,
    pub faces: usize,
    pub verts: usize,
    pub edges: usize,
}

impl Report {
    /// A closed, well-turned surface (a solid).
    pub fn closed(&self) -> bool {
        self.open == 0 && self.bad == 0 && self.degenerate == 0 && self.zero == 0
    }
}

impl std::fmt::Display for Report {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} faces, {} edges, {} verts", self.faces, self.edges, self.verts)?;
        for (n, s) in [(self.open, "open"), (self.bad, "bad"), (self.degenerate, "degenerate"), (self.zero, "zero-length"), (self.bent, "bent")] {
            if n > 0 {
                write!(f, ", {n} {s}")?;
            }
        }
        Ok(())
    }
}

pub fn check(m: &Mesh) -> Report {
    let mut r = Report { faces: m.faces.len(), verts: m.pos.len(), ..Default::default() };
    let mut count: HashMap<(u32, u32), u32> = HashMap::default();
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    for (fi, f) in m.faces.iter().enumerate() {
        for l in &f.loops {
            let mut s = l.clone();
            s.sort_unstable();
            s.dedup();
            if l.len() < 3 || s.len() != l.len() {
                r.degenerate += 1;
            }
            for i in 0..l.len() {
                let (a, b) = (l[i], l[(i + 1) % l.len()]);
                *count.entry((a, b)).or_default() += 1;
                if (m.pos[a as usize] - m.pos[b as usize]).length() < 1e-9 * size {
                    r.zero += 1;
                }
            }
        }
        let n = m.face_normal(fi);
        let p0 = m.pos[f.loops[0][0] as usize];
        let fsize = f.loops[0].iter().map(|&v| (m.pos[v as usize] - p0).length()).fold(0.0, f64::max).max(1e-12);
        if f.corners().any(|v| (m.pos[v as usize] - p0).dot(n).abs() > 1e-6 * fsize.max(1.0)) {
            r.bent += 1;
        }
    }
    let mut seen = crate::HashSet::default();
    for (&(a, b), &c) in &count {
        let k = ekey(a, b);
        if !seen.insert(k) {
            continue;
        }
        let back = count.get(&(b, a)).copied().unwrap_or(0);
        r.edges += 1;
        if c > 1 || back > 1 {
            r.bad += 1;
        } else if back == 0 || c == 0 {
            r.open += 1;
        }
    }
    r
}

// ---- primitives -----------------------------------------------------------

/// A box of these sizes, its base's centre at the origin, Y up.
pub fn cube(sx: f64, sy: f64, sz: f64) -> Mesh {
    let mut m = Mesh::new();
    let (x, z) = (sx / 2.0, sz / 2.0);
    for &(px, py, pz) in &[(-x, 0.0, -z), (x, 0.0, -z), (x, 0.0, z), (-x, 0.0, z), (-x, sy, -z), (x, sy, -z), (x, sy, z), (-x, sy, z)] {
        m.add_vert(DVec3::new(px, py, pz));
    }
    for l in [[0, 1, 2, 3], [4, 7, 6, 5], [0, 4, 5, 1], [1, 5, 6, 2], [2, 6, 7, 3], [3, 7, 4, 0]] {
        m.add_face(vec![l.to_vec()], 0);
    }
    m
}

/// A cylinder of radius r and height h, n sides, its base's centre at the
/// origin, Y up; its caps are single n-gons.
pub fn cylinder(r: f64, h: f64, n: usize) -> Mesh {
    let n = n.max(3);
    let mut m = Mesh::new();
    for k in 0..2 {
        for i in 0..n {
            let a = i as f64 / n as f64 * std::f64::consts::TAU;
            m.add_vert(DVec3::new(r * a.cos(), h * k as f64, -r * a.sin()));
        }
    }
    let n32 = n as u32;
    m.add_face(vec![(0..n32).rev().collect()], 0);
    m.add_face(vec![(n32..2 * n32).collect()], 0);
    for i in 0..n32 {
        let j = (i + 1) % n32;
        m.add_face(vec![vec![i, j, n32 + j, n32 + i]], 0);
    }
    m
}

/// A flat square sheet in XZ of side s, divided n × n.
pub fn plane(s: f64, n: usize) -> Mesh {
    let n = n.max(1);
    let mut m = Mesh::new();
    for j in 0..=n {
        for i in 0..=n {
            m.add_vert(DVec3::new(-s / 2.0 + s * i as f64 / n as f64, 0.0, s / 2.0 - s * j as f64 / n as f64));
        }
    }
    let w = (n + 1) as u32;
    for j in 0..n as u32 {
        for i in 0..n as u32 {
            m.add_face(vec![vec![j * w + i, j * w + i + 1, (j + 1) * w + i + 1, (j + 1) * w + i]], 0);
        }
    }
    m
}

/// A UV sphere of radius r, its centre at (0, r, 0).
pub fn sphere(r: f64, seg: usize, rings: usize) -> Mesh {
    let (seg, rings) = (seg.max(3), rings.max(2));
    let mut m = Mesh::new();
    let bottom = m.add_vert(DVec3::new(0.0, 0.0, 0.0));
    for k in 1..rings {
        let t = std::f64::consts::PI * k as f64 / rings as f64;
        for i in 0..seg {
            let a = i as f64 / seg as f64 * std::f64::consts::TAU;
            m.add_vert(DVec3::new(r * t.sin() * a.cos(), r - r * t.cos(), -r * t.sin() * a.sin()));
        }
    }
    let top = m.add_vert(DVec3::new(0.0, 2.0 * r, 0.0));
    let s = seg as u32;
    let ring = |k: u32, i: u32| 1 + k * s + i % s;
    for i in 0..s {
        m.add_face(vec![vec![bottom, ring(0, i + 1), ring(0, i)]], 0);
    }
    for k in 0..(rings as u32 - 2) {
        for i in 0..s {
            m.add_face(vec![vec![ring(k, i), ring(k, i + 1), ring(k + 1, i + 1), ring(k + 1, i)]], 0);
        }
    }
    let last = rings as u32 - 2;
    for i in 0..s {
        m.add_face(vec![vec![top, ring(last, i), ring(last, i + 1)]], 0);
    }
    m
}
