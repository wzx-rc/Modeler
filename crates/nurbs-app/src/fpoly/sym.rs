//! Live symmetry (Maya's Symmetry, Blender's mesh mirror): with it on, a
//! component picked on one side picks its twin across the plane, and a
//! move of the gizmo moves the twins the mirrored way (the points on the
//! plane stay on it). Romain, 6 Dec. 2026: "Symétrie Live".
//!
//! The plane is square to X, Y or Z, through the world's origin (World) or
//! through the middle of the object's base (Object, so it follows the
//! object when it is moved). Twins are found by place: a point's is the
//! point nearest its mirror image (within a hair of the part's size), a
//! face's the face whose corners are its corners' twins, an edge's the edge
//! between its ends' twins. A mesh that is not symmetric has components
//! with no twin: those are picked and moved alone.

use forme_poly::mesh::{ekey, Mesh};
use glam::DVec3;
use std::collections::{HashMap, HashSet};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SymSpace {
    World,
    Object,
}

impl SymSpace {
    pub fn name(self) -> &'static str {
        match self {
            SymSpace::World => "World",
            SymSpace::Object => "Object",
        }
    }
}

/// The symmetry on: across the plane square to `axis` (0 X, 1 Y, 2 Z).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Symmetry {
    pub axis: usize,
    pub space: SymSpace,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Plane {
    pub p: DVec3,
    pub n: DVec3,
}

impl Plane {
    /// A point's mirror image.
    pub fn mirror(&self, q: DVec3) -> DVec3 {
        q - self.n * (2.0 * (q - self.p).dot(self.n))
    }

    /// A vector's (a move's) mirror image.
    pub fn mirror_vec(&self, v: DVec3) -> DVec3 {
        v - self.n * (2.0 * v.dot(self.n))
    }

    /// How far in front of the plane (along its normal).
    pub fn dist(&self, q: DVec3) -> f64 {
        (q - self.p).dot(self.n)
    }

    /// The side a point is on: 1 in front, -1 behind, 0 on the plane
    /// (within `tol`).
    pub fn side(&self, q: DVec3, tol: f64) -> i8 {
        let d = self.dist(q);
        if d > tol {
            1
        } else if d < -tol {
            -1
        } else {
            0
        }
    }

    /// The point put on the plane.
    pub fn onto(&self, q: DVec3) -> DVec3 {
        q - self.n * self.dist(q)
    }
}

/// How close a point's mirror image must land on another point to be its
/// twin: a hair of the part's size (0.1 µm at least).
pub fn tolerance(m: &Mesh) -> f64 {
    let d = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(1.0);
    (d * 2e-5).max(1e-4)
}

/// Each component's twin across the plane.
pub struct Twins {
    /// By point index (None: no point there, or not used by a face).
    pub vert: Vec<Option<u32>>,
    /// By face id.
    pub face: HashMap<u32, u32>,
    edges: HashSet<(u32, u32)>,
    pub tol: f64,
}

impl Twins {
    pub fn of(m: &Mesh, pl: &Plane) -> Twins {
        let tol = tolerance(m);
        let used: HashSet<u32> = m.faces.iter().flat_map(|f| f.corners()).collect();
        let cell = tol * 4.0;
        let key = |q: DVec3| ((q.x / cell).floor() as i64, (q.y / cell).floor() as i64, (q.z / cell).floor() as i64);
        let mut grid: HashMap<(i64, i64, i64), Vec<u32>> = HashMap::new();
        for &v in &used {
            grid.entry(key(m.pos[v as usize])).or_default().push(v);
        }
        let mut vert = vec![None; m.pos.len()];
        for &v in &used {
            let q = pl.mirror(m.pos[v as usize]);
            let (x, y, z) = key(q);
            let mut best: Option<(f64, u32)> = None;
            for dx in -1..=1 {
                for dy in -1..=1 {
                    for dz in -1..=1 {
                        for &w in grid.get(&(x + dx, y + dy, z + dz)).map(|v| v.as_slice()).unwrap_or(&[]) {
                            let d = (m.pos[w as usize] - q).length();
                            if d <= tol && best.map(|b| d < b.0).unwrap_or(true) {
                                best = Some((d, w));
                            }
                        }
                    }
                }
            }
            vert[v as usize] = best.map(|b| b.1);
        }
        // faces by their corners' sets
        let mut by_set: HashMap<Vec<u32>, u32> = HashMap::new();
        for f in &m.faces {
            let mut s: Vec<u32> = f.corners().collect();
            s.sort_unstable();
            by_set.insert(s, f.id);
        }
        let mut face = HashMap::new();
        for f in &m.faces {
            let tw: Option<Vec<u32>> = f.corners().map(|v| vert[v as usize]).collect();
            if let Some(mut s) = tw {
                s.sort_unstable();
                if let Some(&id) = by_set.get(&s) {
                    face.insert(f.id, id);
                }
            }
        }
        let edges = m.edges().into_iter().collect();
        Twins { vert, face, edges, tol }
    }

    pub fn vert(&self, v: u32) -> Option<u32> {
        self.vert.get(v as usize).copied().flatten()
    }

    pub fn edge(&self, e: (u32, u32)) -> Option<(u32, u32)> {
        let k = ekey(self.vert(e.0)?, self.vert(e.1)?);
        self.edges.contains(&k).then_some(k)
    }

    pub fn face(&self, id: u32) -> Option<u32> {
        self.face.get(&id).copied()
    }
}

/// What a selection change did, made symmetric: each component picked
/// since `before` brings its twin, each one let go takes its twin away
/// (unless that twin was just picked itself).
pub fn follow<T: Copy + PartialEq + Eq + std::hash::Hash>(before: &[T], now: &mut Vec<T>, twin: impl Fn(T) -> Option<T>) {
    let was: HashSet<T> = before.iter().copied().collect();
    let is: HashSet<T> = now.iter().copied().collect();
    let added: Vec<T> = now.iter().copied().filter(|x| !was.contains(x)).collect();
    let removed: Vec<T> = before.iter().copied().filter(|x| !is.contains(x)).collect();
    let added_set: HashSet<T> = added.iter().copied().collect();
    for r in removed {
        if let Some(t) = twin(r) {
            if !added_set.contains(&t) {
                now.retain(|x| *x != t);
            }
        }
    }
    for a in added {
        if let Some(t) = twin(a) {
            if !now.contains(&t) {
                now.push(t);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use forme_poly::mesh;

    #[test]
    fn a_cube_has_its_twins() {
        let m = mesh::cube(20.0, 20.0, 20.0);
        let pl = Plane { p: DVec3::ZERO, n: DVec3::X };
        let t = Twins::of(&m, &pl);
        for (v, p) in m.pos.iter().enumerate() {
            let w = t.vert(v as u32).expect("every corner has a twin");
            assert!((m.pos[w as usize] - pl.mirror(*p)).length() < 1e-9);
        }
        // the +X and -X faces are each other's, the others their own
        let mut own = 0;
        for f in &m.faces {
            let o = t.face(f.id).expect("every face has a twin");
            if o == f.id {
                own += 1;
            }
        }
        assert_eq!(own, 4);
        for e in m.edges() {
            assert!(t.edge(e).is_some());
        }
    }

    #[test]
    fn follow_adds_and_takes_twins() {
        let tw = |x: u32| Some(x ^ 1);
        let mut now = vec![2];
        follow(&[], &mut now, tw);
        assert_eq!(now, vec![2, 3]);
        // a click on 4 alone: 2 and 3 let go, 4 and 5 picked
        let mut now = vec![4];
        follow(&[2, 3], &mut now, tw);
        now.sort();
        assert_eq!(now, vec![4, 5]);
        // Ctrl on 4 takes 5 too
        let mut now = vec![5];
        follow(&[4, 5], &mut now, tw);
        assert!(now.is_empty());
        // a click on the twin of what was picked alone keeps both
        let mut now = vec![3];
        follow(&[2], &mut now, tw);
        now.sort();
        assert_eq!(now, vec![2, 3]);
    }
}
