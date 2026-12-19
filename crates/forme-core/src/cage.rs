//! A Cube's cage (Romain, 7 Dec. 2026: "prendre une des faces en mode face
//! … et la scale ou déplacer"): the box as six planes. A face moved slides
//! its plane along its own axis (X, Y or Z of the cube, even when it leans);
//! a face scaled turns the four planes round it about their edges on the
//! face across, so its outline grows or shrinks about its middle. The faces
//! stay flat and the shape convex: its distance is the largest of the
//! planes' (exact inside and on the faces, a little under outside near the
//! corners), and the 12 edges keep their own fillet or chamfer.
//!
//! Faces: 0 +X, 1 −X, 2 +Y, 3 −Y, 4 +Z, 5 −Z. Edges as `box_edges`'s: per
//! pair of axes (Y Z, Z X, X Y) four, by the sides they lie on
//! (+ +, − +, − −, + −).

use glam::Vec3;
use serde::{Deserialize, Serialize};

/// A plane: points `p` with `n · p = d` (n unit, pointing out).
pub type Plane = [f32; 4];

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Cage {
    /// Each face's move along its axis (mm, out positive).
    pub moves: [f32; 6],
    /// Each face's scale about its middle (1: as the box).
    pub scales: [f32; 6],
    /// The Knife's loops round the Cube (7 Dec., night: "un Knife et
    /// Extrude tool comme ceux de Poly"): they change nothing of the shape,
    /// they part its faces into regions to extrude.
    #[serde(default, skip_serializing_if = "Cuts::is_empty")]
    pub cuts: Cuts,
}

impl Default for Cage {
    fn default() -> Self {
        Cage { moves: [0.0; 6], scales: [1.0; 6], cuts: Cuts::default() }
    }
}

/// The most loops along one axis.
pub const MAX_CUTS: usize = 8;

/// Loops round a Cube, per axis: each a fraction (0 to 1) of the way from
/// its −axis face to its +axis face, so they follow the faces' moves.
#[derive(Clone, Copy, Debug, PartialEq, Default, Serialize, Deserialize)]
pub struct Cuts {
    pub n: [u8; 3],
    pub t: [[f32; MAX_CUTS]; 3],
}

impl Cuts {
    pub fn is_empty(&self) -> bool {
        self.n == [0; 3]
    }

    /// The loops along axis `a`, in order.
    pub fn along(&self, a: usize) -> Vec<f32> {
        let mut v: Vec<f32> = self.t[a][..self.n[a] as usize].to_vec();
        v.sort_by(f32::total_cmp);
        v
    }

    /// A loop added along axis `a` at fraction `t` (refused next to another
    /// one, at an end, or past `MAX_CUTS`).
    pub fn add(&mut self, a: usize, t: f32) -> bool {
        let k = self.n[a] as usize;
        if k >= MAX_CUTS || !(0.005..=0.995).contains(&t) || self.along(a).iter().any(|x| (x - t).abs() < 0.005) {
            return false;
        }
        self.t[a][k] = t;
        self.n[a] += 1;
        let v = self.along(a);
        self.t[a][..v.len()].copy_from_slice(&v);
        true
    }

    /// The fractions bounding the regions along axis `a`: 0, the loops, 1.
    pub fn bounds(&self, a: usize) -> Vec<f32> {
        let mut v = vec![0.0];
        v.extend(self.along(a));
        v.push(1.0);
        v
    }
}

/// A region of a face between the loops: the face, its place along the
/// face's first axis across (u = (axis + 1) % 3) and its second (v).
/// Encoded with `CELL` set so it is never taken for a face (0 to 5).
pub const CELL: usize = 1 << 12;

pub fn cell(f: usize, iu: usize, iv: usize) -> usize {
    CELL | f | (iu << 3) | (iv << 7)
}

pub fn is_cell(k: usize) -> bool {
    k & CELL != 0
}

/// A cell's face, place along u, place along v.
pub fn cell_parts(k: usize) -> (usize, usize, usize) {
    (k & 7, (k >> 3) & 15, (k >> 7) & 15)
}

/// The two axes across face `f`.
pub fn face_axes(f: usize) -> (usize, usize) {
    let a = f / 2;
    ((a + 1) % 3, (a + 2) % 3)
}

/// The two axes of each pair of edges, as `box_edges`.
pub const PAIRS: [[usize; 2]; 3] = [[1, 2], [2, 0], [0, 1]];

/// The faces' names, for the interface.
pub const FACE_NAMES: [&str; 6] = ["Right", "Left", "Top", "Bottom", "Front", "Back"];

/// The way out of face `f` on the box (its axis, signed).
pub fn axis_of(f: usize) -> Vec3 {
    let mut v = Vec3::ZERO;
    v[f / 2] = if f % 2 == 0 { 1.0 } else { -1.0 };
    v
}

/// The two faces an edge lies between.
pub fn edge_faces(e: usize) -> [usize; 2] {
    let [b, c] = PAIRS[e / 4];
    let k = e % 4;
    [2 * b + if k == 0 || k == 3 { 0 } else { 1 }, 2 * c + if k == 0 || k == 1 { 0 } else { 1 }]
}

/// The edge between two faces (None for faces of one axis).
pub fn edge_between(a: usize, b: usize) -> Option<usize> {
    (0..12).find(|e| {
        let [x, y] = edge_faces(*e);
        (x == a && y == b) || (x == b && y == a)
    })
}

/// An edge's name: "Top / Front".
pub fn edge_name(e: usize) -> String {
    let [a, b] = edge_faces(e);
    format!("{} / {}", FACE_NAMES[a], FACE_NAMES[b])
}

/// The box's own planes.
pub fn box_planes(size: Vec3) -> [Plane; 6] {
    let mut out = [[0.0; 4]; 6];
    for (f, p) in out.iter_mut().enumerate() {
        let n = axis_of(f);
        *p = [n.x, n.y, n.z, size[f / 2]];
    }
    out
}

fn n_of(p: &Plane) -> Vec3 {
    Vec3::new(p[0], p[1], p[2])
}

/// The point where three planes meet.
pub fn meet(a: &Plane, b: &Plane, c: &Plane) -> Option<Vec3> {
    let (na, nb, nc) = (n_of(a), n_of(b), n_of(c));
    let (bc, ca, ab) = (nb.cross(nc), nc.cross(na), na.cross(nb));
    let det = na.dot(bc);
    if det.abs() < 1e-6 {
        return None;
    }
    let p = (bc * a[3] + ca * b[3] + ab * c[3]) / det;
    p.is_finite().then_some(p)
}

/// Corner `i`: bit 0 the −X face, bit 1 −Y, bit 2 −Z.
pub fn corner(pl: &[Plane; 6], i: usize) -> Option<Vec3> {
    meet(&pl[i & 1], &pl[2 + ((i >> 1) & 1)], &pl[4 + ((i >> 2) & 1)])
}

fn corner_of(pl: &[Plane; 6], faces: [usize; 3]) -> Option<Vec3> {
    let mut fx = [0usize; 3];
    for f in faces {
        fx[f / 2] = f;
    }
    meet(&pl[fx[0]], &pl[fx[1]], &pl[fx[2]])
}

/// The 8 corners.
pub fn corners(pl: &[Plane; 6]) -> Option<[Vec3; 8]> {
    let mut out = [Vec3::ZERO; 8];
    for (i, c) in out.iter_mut().enumerate() {
        *c = corner(pl, i)?;
    }
    Some(out)
}

/// A face's 4 corners, in order round it.
pub fn face_corners(pl: &[Plane; 6], f: usize) -> Option<[Vec3; 4]> {
    let a = f / 2;
    let (u, v) = ((a + 1) % 3, (a + 2) % 3);
    let mut out = [Vec3::ZERO; 4];
    for (k, (su, sv)) in [(0, 0), (1, 0), (1, 1), (0, 1)].into_iter().enumerate() {
        out[k] = corner_of(pl, [f, 2 * u + su, 2 * v + sv])?;
    }
    Some(out)
}

/// A face's middle (its corners' mean).
pub fn face_middle(pl: &[Plane; 6], f: usize) -> Option<Vec3> {
    face_corners(pl, f).map(|c| (c[0] + c[1] + c[2] + c[3]) * 0.25)
}

/// An edge's two ends.
pub fn edge_ends(pl: &[Plane; 6], e: usize) -> Option<[Vec3; 2]> {
    let [fb, fc] = edge_faces(e);
    let a = 3 - fb / 2 - fc / 2;
    Some([corner_of(pl, [fb, fc, 2 * a])?, corner_of(pl, [fb, fc, 2 * a + 1])?])
}

/// The way into the shape across an edge (the bisector of its two faces).
pub fn edge_inward(pl: &[Plane; 6], e: usize) -> Vec3 {
    let [a, b] = edge_faces(e);
    -(n_of(&pl[a]) + n_of(&pl[b])).normalize_or_zero()
}

/// A face scaled about its middle: the four planes round it turned about
/// their edges on the face across.
fn scale_face(pl: &[Plane; 6], f: usize, s: f32) -> Option<[Plane; 6]> {
    let c = face_middle(pl, f)?;
    let o = f ^ 1;
    let mut out = *pl;
    for j in 0..6 {
        if j / 2 == f / 2 {
            continue;
        }
        let [a, b] = edge_ends(pl, edge_between(f, j)?)?;
        let [q1, q2] = edge_ends(pl, edge_between(o, j)?)?;
        let m = (a + b) * 0.5;
        let ms = c + (m - c) * s;
        let mut n = (q2 - q1).cross(ms - q1).normalize_or_zero();
        if n == Vec3::ZERO {
            return None;
        }
        if n.dot(n_of(&pl[j])) < 0.0 {
            n = -n;
        }
        out[j] = [n.x, n.y, n.z, n.dot(q1)];
    }
    Some(out)
}

/// A sound cage: its corners found, each inside every plane, each face
/// at least 0.5 mm from the one across.
pub fn valid(pl: &[Plane; 6]) -> bool {
    let Some(cs) = corners(pl) else { return false };
    for c in cs {
        if c.abs().max_element() > 1e5 {
            return false;
        }
        for p in pl {
            if n_of(p).dot(c) - p[3] > 1e-3 {
                return false;
            }
        }
    }
    for a in 0..3 {
        let (Some(x), Some(y)) = (face_middle(pl, 2 * a), face_middle(pl, 2 * a + 1)) else { return false };
        if n_of(&pl[2 * a]).dot(x - y) < 0.5 {
            return false;
        }
    }
    true
}

impl Cage {
    /// No face moved or scaled and no loop: the plain box.
    pub fn is_plain(&self) -> bool {
        self.is_box() && self.cuts.is_empty()
    }

    /// Some face scaled (its sides lean: the loops cannot be laid).
    pub fn leans(&self) -> bool {
        self.scales.iter().any(|s| (s - 1.0).abs() > 1e-6)
    }

    /// The box's extent along each axis, its faces moved (no face scaled).
    pub fn extents(&self, size: Vec3) -> (Vec3, Vec3) {
        let lo = Vec3::new(-(size.x + self.moves[1]), -(size.y + self.moves[3]), -(size.z + self.moves[5]));
        let hi = Vec3::new(size.x + self.moves[0], size.y + self.moves[2], size.z + self.moves[4]);
        (lo, hi)
    }

    /// Whether face `f` is parted by loops (no face scaled).
    pub fn face_parted(&self, f: usize) -> bool {
        let (u, v) = face_axes(f);
        !self.leans() && (self.cuts.n[u] > 0 || self.cuts.n[v] > 0)
    }

    /// A region of a face: its corners' coordinates (lo, hi; the face's
    /// own axis at its plane in both).
    pub fn cell_box(&self, size: Vec3, k: usize) -> Option<(Vec3, Vec3)> {
        let (f, iu, iv) = cell_parts(k);
        let (u, v) = face_axes(f);
        let (bu, bv) = (self.cuts.bounds(u), self.cuts.bounds(v));
        if iu + 1 >= bu.len() || iv + 1 >= bv.len() {
            return None;
        }
        let (lo, hi) = self.extents(size);
        let a = f / 2;
        let plane = if f % 2 == 0 { hi[a] } else { lo[a] };
        let (mut x, mut y) = (Vec3::ZERO, Vec3::ZERO);
        x[a] = plane;
        y[a] = plane;
        x[u] = lo[u] + bu[iu] * (hi[u] - lo[u]);
        y[u] = lo[u] + bu[iu + 1] * (hi[u] - lo[u]);
        x[v] = lo[v] + bv[iv] * (hi[v] - lo[v]);
        y[v] = lo[v] + bv[iv + 1] * (hi[v] - lo[v]);
        Some((x, y))
    }

    /// The region of face `f` holding a point on it.
    pub fn cell_at(&self, size: Vec3, f: usize, p: Vec3) -> usize {
        let (u, v) = face_axes(f);
        let (lo, hi) = self.extents(size);
        let place = |a: usize| {
            let t = (p[a] - lo[a]) / (hi[a] - lo[a]).max(1e-6);
            self.cuts.along(a).iter().filter(|x| **x < t).count()
        };
        cell(f, place(u), place(v))
    }

    /// The four corners of a loop along axis `a` at fraction `t`, in order
    /// round it.
    pub fn loop_corners(&self, size: Vec3, a: usize, t: f32) -> [Vec3; 4] {
        let (lo, hi) = self.extents(size);
        let (u, v) = ((a + 1) % 3, (a + 2) % 3);
        let x = lo[a] + t * (hi[a] - lo[a]);
        let mut out = [Vec3::ZERO; 4];
        for (k, (su, sv)) in [(0, 0), (1, 0), (1, 1), (0, 1)].into_iter().enumerate() {
            out[k][a] = x;
            out[k][u] = if su == 0 { lo[u] } else { hi[u] };
            out[k][v] = if sv == 0 { lo[v] } else { hi[v] };
        }
        out
    }

    pub fn is_box(&self) -> bool {
        self.moves.iter().all(|m| m.abs() < 1e-6) && self.scales.iter().all(|s| (s - 1.0).abs() < 1e-6)
    }

    /// The cage's planes on a box of half sizes `size`: the moves first,
    /// then the scales in face order. None when it folds over.
    pub fn planes(&self, size: Vec3) -> Option<[Plane; 6]> {
        let mut pl = box_planes(size);
        for (f, p) in pl.iter_mut().enumerate() {
            p[3] += self.moves[f];
        }
        if !valid(&pl) {
            return None;
        }
        for f in 0..6 {
            if (self.scales[f] - 1.0).abs() > 1e-6 {
                pl = scale_face(&pl, f, self.scales[f])?;
                if !valid(&pl) {
                    return None;
                }
            }
        }
        Some(pl)
    }

    /// The cage's sizes scaled along the box's axes (R on the shape).
    pub fn scaled(&self, k: Vec3) -> Cage {
        let mut c = *self;
        for f in 0..6 {
            c.moves[f] *= k[f / 2];
        }
        c
    }
}

/// The largest fillet an edge takes: a little under half of each face's
/// reach across from it.
pub fn edge_max(pl: &[Plane; 6], e: usize) -> f32 {
    let Some([a, b]) = edge_ends(pl, e) else { return 0.0 };
    let m = (a + b) * 0.5;
    let [fa, fb] = edge_faces(e);
    let reach = |f: usize| {
        let p = &pl[f ^ 1];
        (n_of(p).dot(m) - p[3]).abs()
    };
    (0.48 * reach(fa).min(reach(fb))).max(0.0)
}

#[inline]
fn wedge(qb: f32, qc: f32, r: f32) -> f32 {
    if r < 0.0 {
        qb.max(qc).max((qb + qc - r) * std::f32::consts::FRAC_1_SQRT_2)
    } else if r == 0.0 {
        qb.max(qc)
    } else {
        let v = glam::Vec2::new(qb + r, qc + r);
        v.max(glam::Vec2::ZERO).length() + v.x.max(v.y).min(0.0) - r
    }
}

#[inline]
fn oct(b: bool, c: bool) -> usize {
    match (b, c) {
        (true, true) => 0,
        (false, true) => 1,
        (false, false) => 2,
        (true, false) => 3,
    }
}

/// The cage's distance with one fillet per edge (negative: chamfer), as
/// `box_edges` with the planes' distances in place of the box's.
pub fn hexa(p: Vec3, pl: &[Plane; 6], er: &dyn Fn(usize) -> f32) -> f32 {
    let mut q = [0.0f32; 3];
    let mut s = [true; 3];
    for a in 0..3 {
        let u = n_of(&pl[2 * a]).dot(p) - pl[2 * a][3];
        let w = n_of(&pl[2 * a + 1]).dot(p) - pl[2 * a + 1][3];
        q[a] = u.max(w);
        s[a] = u >= w;
    }
    let r0 = er(oct(s[1], s[2]));
    let r1 = er(4 + oct(s[2], s[0]));
    let r2 = er(8 + oct(s[0], s[1]));
    let mut d = wedge(q[1], q[2], r0).max(wedge(q[2], q[0], r1)).max(wedge(q[0], q[1], r2));
    let rm = r0.min(r1).min(r2);
    if rm > 0.0 {
        let qs = Vec3::from(q) + Vec3::splat(rm);
        d = d.max(qs.max(Vec3::ZERO).length() + qs.max_element().min(0.0) - rm);
    }
    d
}

/// The face of the cage nearest a point on its surface.
pub fn face_at(pl: &[Plane; 6], p: Vec3) -> usize {
    (0..6).max_by(|a, b| (n_of(&pl[*a]).dot(p) - pl[*a][3]).total_cmp(&(n_of(&pl[*b]).dot(p) - pl[*b][3]))).unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_plain_cage_is_the_box() {
        let s = Vec3::new(10.0, 5.0, 8.0);
        let pl = Cage::default().planes(s).unwrap();
        let cs = corners(&pl).unwrap();
        for c in cs {
            assert!((c.abs() - s).abs().max_element() < 1e-4, "{c:?}");
        }
        let d = hexa(Vec3::new(12.0, 0.0, 0.0), &pl, &|_| 0.0);
        assert!((d - 2.0).abs() < 1e-5);
        // the same as the box with its edges
        for e in 0..12 {
            let [a, b] = edge_faces(e);
            assert_ne!(a / 2, b / 2);
        }
    }

    #[test]
    fn a_face_moved_along_its_axis_and_scaled() {
        let s = Vec3::splat(10.0);
        let mut c = Cage::default();
        c.moves[2] = 5.0; // top up 5
        c.scales[2] = 0.5; // top half as wide
        let pl = c.planes(s).unwrap();
        let top = face_corners(&pl, 2).unwrap();
        for p in top {
            assert!((p.y - 15.0).abs() < 1e-4, "{p:?}");
            assert!((p.x.abs() - 5.0).abs() < 1e-3 && (p.z.abs() - 5.0).abs() < 1e-3, "{p:?}");
        }
        let bottom = face_corners(&pl, 3).unwrap();
        for p in bottom {
            assert!((p.x.abs() - 10.0).abs() < 1e-3, "{p:?}");
        }
        assert!(valid(&pl));
        // inside its middle, outside past the top
        assert!(hexa(Vec3::ZERO, &pl, &|_| 2.0) < 0.0);
        assert!(hexa(Vec3::new(0.0, 16.0, 0.0), &pl, &|_| 0.0) > 0.9);
        // a side face leans: a point at the old box's corner is outside
        assert!(hexa(Vec3::new(9.5, 14.0, 0.0), &pl, &|_| 0.0) > 0.0);
    }

    #[test]
    fn loops_part_the_faces() {
        let s = Vec3::new(10.0, 5.0, 8.0);
        let mut c = Cage::default();
        c.moves[0] = 4.0; // +X out 4: x from −10 to 14
        assert!(c.cuts.add(0, 0.5));
        assert!(!c.cuts.add(0, 0.501));
        assert!(c.cuts.add(0, 0.25));
        assert_eq!(c.cuts.along(0), vec![0.25, 0.5]);
        assert!(c.is_box() == false && !c.is_plain());
        // the top (+Y) is parted along X (its u is Z, its v X)
        assert!(c.face_parted(2));
        assert!(!c.face_parted(0));
        let k = c.cell_at(s, 2, Vec3::new(5.0, 5.0, 0.0));
        assert_eq!(cell_parts(k), (2, 0, 2));
        let (lo, hi) = c.cell_box(s, k).unwrap();
        assert!((lo - Vec3::new(2.0, 5.0, -8.0)).length() < 1e-4, "{lo:?}");
        assert!((hi - Vec3::new(14.0, 5.0, 8.0)).length() < 1e-4, "{hi:?}");
        let l = c.loop_corners(s, 0, 0.5);
        assert!(l.iter().all(|p| (p.x - 2.0).abs() < 1e-4));
        // a loop alone keeps the shape a plain box
        let mut b = Cage::default();
        b.cuts.add(1, 0.5);
        assert!(b.is_box() && !b.is_plain());
        let txt = serde_json::to_string(&Cage::default()).unwrap();
        assert!(!txt.contains("cuts"));
    }

    #[test]
    fn a_cage_that_folds_over_is_refused() {
        let mut c = Cage::default();
        c.moves[0] = -25.0; // +X past −X
        assert!(c.planes(Vec3::splat(10.0)).is_none());
    }

    #[test]
    fn edge_names_and_fillets() {
        assert_eq!(edge_name(0), "Top / Front");
        let pl = Cage::default().planes(Vec3::splat(10.0)).unwrap();
        // a 3 mm fillet on Top / Front only: the corner of that edge is 3(√2−1) in
        let r = |e: usize| if e == 0 { 3.0 } else { 0.0 };
        let p = Vec3::new(0.0, 10.0, 10.0) - Vec3::new(0.0, 1.0, 1.0).normalize() * (3.0 * (2f32.sqrt() - 1.0));
        assert!(hexa(p, &pl, &r).abs() < 1e-4);
        // the other edges stay sharp
        assert!(hexa(Vec3::new(10.0, 10.0, 0.0), &pl, &r).abs() < 1e-4);
        assert!(edge_max(&pl, 0) > 9.0);
    }
}
