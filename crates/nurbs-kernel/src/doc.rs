//! The document: features applied in order. Add = union with what is
//! there, Carve = subtraction. A feature is a primitive standing on its base:
//! `origin` is the centre of its base, it rises along its local +Y (the
//! rotation `rot` turns local into world). Millimetres, Y up.
//!
//! A sketched feature (`Prim::Profile`) is a closed outline of corners and
//! curve points (`Profile`) drawn on a plane, pulled to a height.
//!
//! A feature can also be a fillet or a chamfer (`round`) of edges of what is
//! built before it. Its edges are named by the tags of the two faces each
//! one joins (`EdgeRef`), so they are found again when a shape moves.

use glam::{DMat4, DQuat, DVec3};
use serde::{Deserialize, Serialize};

pub type FeatureId = u32;

/// Format version written in the file.
pub const VERSION: u32 = 1;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum Op {
    Add,
    /// Shown as "Sub" (Romain 24 nov.: "Appelle SUB à la place de CARVE");
    /// saved as "Carve".
    Carve,
    /// What the part and the shape share (Romain 24 nov., 6 h 45: "Il y
    /// avait pas un mode Boolean Intersection?"): everything outside the
    /// shape goes.
    Intersect,
}

impl Op {
    pub fn label(self) -> &'static str {
        match self {
            Op::Add => "Add",
            Op::Carve => "Sub",
            Op::Intersect => "Intersect",
        }
    }
    pub fn other(self) -> Op {
        match self {
            Op::Add => Op::Carve,
            Op::Carve | Op::Intersect => Op::Add,
        }
    }
}

/// The primitives (sizes in mm, full sizes).
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind")]
pub enum Prim {
    /// Width (local X), height (local Y), depth (local Z).
    Box { x: f64, y: f64, z: f64 },
    Cylinder { radius: f64, height: f64 },
    /// A ball (18 Dec.): its base is its lowest point, its centre one
    /// radius up its local Y. One face.
    Sphere { radius: f64 },
    /// A cylinder closed by two half spheres: its radius, its full height
    /// with both caps (never under two radii: then it is the sphere).
    Capsule { radius: f64, height: f64 },
    /// A ring lying flat round its local Y: the radius of the ring (to the
    /// tube's middle) and of the tube (always under the ring's, `tube()`).
    /// Its height is the tube's diameter. One face.
    Torus { radius: f64, tube: f64 },
    /// A cone or a taper: the radius of its base, of its top (0: a point;
    /// it may be the wider one), its height. Faces as the cylinder's.
    Cone { radius: f64, top: f64, height: f64 },
    /// A sketched outline (`Feature::profile`) pulled to a height: the
    /// outline's box width (local X), the height (local Y), its box depth
    /// (local Z). Resizing it stretches the outline.
    Profile { x: f64, y: f64, z: f64 },
    /// A path (Romain 18 nov.: "un path sans épaisseur"): a curve of
    /// corners and curve points (`Feature::profile`, open or closed) with
    /// no thickness, its box width (local X) and depth (local Z). The
    /// kernel builds nothing from it.
    Path { x: f64, z: f64 },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum PrimKind {
    Box,
    Cylinder,
    Sphere,
    Capsule,
    Torus,
    Cone,
    /// The Sketch tool's outlines.
    Profile,
    /// The Path tool's curves.
    Path,
    /// The Surface tool's sheets (a closed outline filled, no thickness).
    Surface,
}

impl PrimKind {
    pub fn label(self) -> &'static str {
        match self {
            PrimKind::Box => "Cube",
            PrimKind::Cylinder => "Cylinder",
            PrimKind::Sphere => "Sphere",
            PrimKind::Capsule => "Capsule",
            PrimKind::Torus => "Torus",
            PrimKind::Cone => "Cone",
            PrimKind::Profile => "Sketch",
            PrimKind::Path => "Path",
            PrimKind::Surface => "Surface",
        }
    }
    /// Drawn from its centre out (its radius), not corner to corner.
    pub fn is_round(self) -> bool {
        matches!(self, PrimKind::Cylinder | PrimKind::Sphere | PrimKind::Capsule | PrimKind::Torus | PrimKind::Cone)
    }
    /// Default primitive: 20 mm.
    pub fn default_prim(self) -> Prim {
        match self {
            PrimKind::Box => Prim::Box { x: 20.0, y: 20.0, z: 20.0 },
            PrimKind::Cylinder => Prim::Cylinder { radius: 10.0, height: 20.0 },
            PrimKind::Sphere => Prim::Sphere { radius: 10.0 },
            PrimKind::Capsule => Prim::Capsule { radius: 5.0, height: 20.0 },
            PrimKind::Torus => Prim::Torus { radius: 7.5, tube: 2.5 },
            PrimKind::Cone => Prim::Cone { radius: 10.0, top: 0.0, height: 20.0 },
            PrimKind::Profile => Prim::Profile { x: 20.0, y: 20.0, z: 20.0 },
            PrimKind::Path | PrimKind::Surface => Prim::Path { x: 20.0, z: 20.0 },
        }
    }
}

impl Prim {
    pub fn kind(&self) -> PrimKind {
        match self {
            Prim::Box { .. } => PrimKind::Box,
            Prim::Cylinder { .. } => PrimKind::Cylinder,
            Prim::Sphere { .. } => PrimKind::Sphere,
            Prim::Capsule { .. } => PrimKind::Capsule,
            Prim::Torus { .. } => PrimKind::Torus,
            Prim::Cone { .. } => PrimKind::Cone,
            Prim::Profile { .. } => PrimKind::Profile,
            Prim::Path { .. } => PrimKind::Path,
        }
    }
    pub fn height(&self) -> f64 {
        match *self {
            Prim::Box { y, .. } | Prim::Profile { y, .. } => y,
            Prim::Cylinder { height, .. } | Prim::Cone { height, .. } => height,
            Prim::Sphere { radius } => radius * 2.0,
            Prim::Capsule { radius, height } => height.max(radius * 2.0),
            Prim::Torus { .. } => self.tube() * 2.0,
            Prim::Path { .. } => 0.0,
        }
    }
    /// A torus's tube as it is built: under its ring's radius (a tube as
    /// wide as its ring would close its hole and cross itself). 0 for any
    /// other shape.
    pub fn tube(&self) -> f64 {
        match *self {
            Prim::Torus { radius, tube } => tube.min(radius * 0.99).max(0.005),
            _ => 0.0,
        }
    }
    /// Whether it is round about its local Y (its size across is a radius).
    pub fn is_round(&self) -> bool {
        matches!(self, Prim::Cylinder { .. } | Prim::Sphere { .. } | Prim::Capsule { .. } | Prim::Torus { .. } | Prim::Cone { .. })
    }
    /// A round shape's radius (a torus's ring, a cone's base).
    pub fn radius(&self) -> Option<f64> {
        match *self {
            Prim::Cylinder { radius, .. } | Prim::Sphere { radius } | Prim::Capsule { radius, .. } | Prim::Torus { radius, .. } | Prim::Cone { radius, .. } => Some(radius),
            _ => None,
        }
    }
    /// A round shape's radius set (a sphere's is its height too).
    pub fn set_radius(&mut self, r: f64) {
        match self {
            Prim::Cylinder { radius, .. } | Prim::Sphere { radius } | Prim::Capsule { radius, .. } | Prim::Torus { radius, .. } | Prim::Cone { radius, .. } => *radius = r,
            _ => {}
        }
    }
    pub fn set_height(&mut self, h: f64) {
        match self {
            Prim::Box { y, .. } | Prim::Profile { y, .. } => *y = h,
            Prim::Cylinder { height, .. } | Prim::Capsule { height, .. } | Prim::Cone { height, .. } => *height = h,
            Prim::Sphere { radius } => *radius = h * 0.5,
            Prim::Torus { tube, .. } => *tube = h * 0.5,
            Prim::Path { .. } => {}
        }
    }
    /// Half extents in the local frame, around the base centre: x, height, z.
    pub fn half_xz(&self) -> (f64, f64) {
        match *self {
            Prim::Box { x, z, .. } | Prim::Profile { x, z, .. } | Prim::Path { x, z } => (x * 0.5, z * 0.5),
            Prim::Cylinder { radius, .. } | Prim::Sphere { radius } | Prim::Capsule { radius, .. } => (radius, radius),
            Prim::Torus { radius, .. } => (radius + self.tube(), radius + self.tube()),
            Prim::Cone { radius, top, .. } => (radius.max(top), radius.max(top)),
        }
    }
}

/// A circle of 64 sides round `c` in the plane of `u` and `v` (their
/// lengths its radii), taken through `m`: a round shape's outline.
fn round_ring(m: &DMat4, c: DVec3, u: DVec3, v: DVec3) -> Vec<DVec3> {
    let n = 64;
    (0..=n)
        .map(|i| {
            let a = std::f64::consts::TAU * i as f64 / n as f64;
            m.transform_point3(c + u * a.cos() + v * a.sin())
        })
        .collect()
}

fn is_false(b: &bool) -> bool {
    !*b
}

fn yes() -> bool {
    true
}

/// A sketched outline: its points in the unit square [-0.5, 0.5]² of the
/// feature's local X and Z (scaled by the profile's box), each a corner or
/// a curve point. A curve point rounds the outline into a quadratic curve
/// from the middle of its incoming side to the middle of its outgoing one.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Profile {
    pub points: Vec<[f64; 2]>,
    pub smooth: Vec<bool>,
    /// Each corner's cut (Romain 18 nov.: "Bevel fillet sur un path"): a
    /// fillet radius (> 0) or a chamfer distance (< 0, its size along each
    /// side), in mm; 0 or missing: a sharp corner. Curve points ignore it.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub corner: Vec<f64>,
    /// Each fillet corner's tension (Romain 19 nov.: "SHIFT maintenu :
    /// tension set"): the conic's rho in (0, 1), the cut's middle at
    /// M + rho (corner − M), M the middle of its two ends; fuller towards 1,
    /// flatter towards 0; 0 or missing: a circular arc. On a curve point:
    /// its curve the conic of that rho (0: the quadratic, rho 0.5).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tension: Vec<f64>,
    /// An open path (`Prim::Path` only): no side from the last point back
    /// to the first, and its two ends are plain points.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub open: bool,
    /// A curve through its points (Romain 20 nov., 13 h 05: "créer
    /// proprement une courbe… fermée, et que ça puisse faire une surface"):
    /// the uniform Catmull-Rom of SplitIt's spec (the Surface tool's CURVE),
    /// each span an exact cubic (`spline_spans`); `smooth[i]` false makes
    /// point i sharp (the reflected control there). Corners are not cut.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub spline: bool,
}

/// A corner of an outline cut by a fillet (an arc) or a chamfer (a straight
/// side): where the cut leaves the incoming side, its middle, where it
/// joins the outgoing side.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Cut {
    pub chamfer: bool,
    pub a: [f64; 2],
    pub m: [f64; 2],
    pub b: [f64; 2],
    /// The size it is made at (smaller than asked when the sides are too short).
    pub size: f64,
    /// The largest size the sides allow.
    pub max: f64,
    /// The outline's corner (the conic's middle control point).
    pub corner: [f64; 2],
    /// A conic (rho in (0, 1)) instead of the circular arc; 0: the arc.
    pub rho: f64,
}

/// The rho of the circular arc at a corner whose sides meet at `theta`
/// (radians): the arc as a conic.
pub fn circle_rho(theta: f64) -> f64 {
    let w = (theta * 0.5).sin();
    w / (1.0 + w)
}

impl Cut {
    /// The conic's rho, the circle's when it is a plain arc.
    pub fn rho_or_circle(&self) -> f64 {
        if self.rho > 0.0 {
            return self.rho;
        }
        let mid = [(self.a[0] + self.b[0]) * 0.5, (self.a[1] + self.b[1]) * 0.5];
        let full = (self.corner[0] - mid[0]).hypot(self.corner[1] - mid[1]);
        if full < 1e-12 { 0.5 } else { (self.m[0] - mid[0]).hypot(self.m[1] - mid[1]) / full }
    }
}

/// The cut of corner `i` of an outline (points already scaled, mm). It
/// takes at most half of each side, so cuts and curve points never cross.
pub fn corner_cut(p: &[[f64; 2]], smooth: &[bool], corner: &[f64], i: usize) -> Option<Cut> {
    let n = p.len();
    let c = corner.get(i).copied().unwrap_or(0.0);
    if n < 3 || c.abs() < 1e-9 || smooth.get(i).copied().unwrap_or(false) {
        return None;
    }
    let q = p[i];
    let (prev, next) = (p[(i + n - 1) % n], p[(i + 1) % n]);
    let u = [prev[0] - q[0], prev[1] - q[1]];
    let w = [next[0] - q[0], next[1] - q[1]];
    let (lu, lw) = ((u[0] * u[0] + u[1] * u[1]).sqrt(), (w[0] * w[0] + w[1] * w[1]).sqrt());
    if lu < 1e-9 || lw < 1e-9 {
        return None;
    }
    let (du, dw) = ([u[0] / lu, u[1] / lu], [w[0] / lw, w[1] / lw]);
    let theta = (du[0] * dw[0] + du[1] * dw[1]).clamp(-1.0, 1.0).acos();
    if theta < 1e-3 || std::f64::consts::PI - theta < 1e-3 {
        return None;
    }
    // at most half of each side: two corners at their most on one side
    // meet at its middle (a slot's round end), the side between them gone
    // (`pieces_t` and `focc_prism_cut` join the two cuts there)
    let tmax = 0.5 * lu.min(lw);
    let at = |t: f64| ([q[0] + du[0] * t, q[1] + du[1] * t], [q[0] + dw[0] * t, q[1] + dw[1] * t]);
    if c < 0.0 {
        let t = (-c).min(tmax);
        let (a, b) = at(t);
        return Some(Cut { chamfer: true, a, m: [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5], b, size: t, max: tmax, corner: q, rho: 0.0 });
    }
    let half = (theta * 0.5).tan();
    let t = (c / half).min(tmax);
    let r = t * half;
    let (a, b) = at(t);
    let bl = ((du[0] + dw[0]).powi(2) + (du[1] + dw[1]).powi(2)).sqrt();
    let bis = [(du[0] + dw[0]) / bl, (du[1] + dw[1]) / bl];
    let d = r / (theta * 0.5).sin();
    let centre = [q[0] + bis[0] * d, q[1] + bis[1] * d];
    let m = [centre[0] - bis[0] * r, centre[1] - bis[1] * r];
    Some(Cut { chamfer: false, a, m, b, size: r, max: tmax * half, corner: q, rho: 0.0 })
}

/// The cut with its tension (`Profile::tension`): a fillet becomes the
/// conic of that rho between the same two ends.
pub fn corner_cut_t(p: &[[f64; 2]], smooth: &[bool], corner: &[f64], tension: &[f64], i: usize, open: bool) -> Option<Cut> {
    let mut c = corner_cut_open(p, smooth, corner, i, open)?;
    let rho = tension.get(i).copied().unwrap_or(0.0);
    if !c.chamfer && rho > 1e-6 {
        let rho = rho.clamp(0.02, 0.98);
        let mid = [(c.a[0] + c.b[0]) * 0.5, (c.a[1] + c.b[1]) * 0.5];
        c.m = [mid[0] + rho * (c.corner[0] - mid[0]), mid[1] + rho * (c.corner[1] - mid[1])];
        c.rho = rho;
    }
    Some(c)
}

/// The same on an outline that may be open: its two ends have no cut.
pub fn corner_cut_open(p: &[[f64; 2]], smooth: &[bool], corner: &[f64], i: usize, open: bool) -> Option<Cut> {
    if open && (i == 0 || i + 1 >= p.len()) {
        return None;
    }
    corner_cut(p, smooth, corner, i)
}

/// Points along a cut: the arc through a, m, b, or the straight chamfer.
fn cut_points(c: &Cut) -> Vec<[f64; 2]> {
    if c.chamfer {
        return vec![c.a, c.b];
    }
    if c.rho > 0.0 {
        // the rational quadratic through a, b, with the corner as its
        // middle control point, weight rho / (1 − rho)
        let w = c.rho / (1.0 - c.rho);
        let k = 16;
        return (0..=k)
            .map(|j| {
                let t = j as f64 / k as f64;
                let (u, v, x) = ((1.0 - t) * (1.0 - t), 2.0 * t * (1.0 - t) * w, t * t);
                let s = u + v + x;
                [(u * c.a[0] + v * c.corner[0] + x * c.b[0]) / s, (u * c.a[1] + v * c.corner[1] + x * c.b[1]) / s]
            })
            .collect();
    }
    // the circle through the three points
    let (a, m, b) = (c.a, c.m, c.b);
    let d = 2.0 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]));
    if d.abs() < 1e-12 {
        return vec![a, b];
    }
    let sq = |p: [f64; 2]| p[0] * p[0] + p[1] * p[1];
    let ux = (sq(a) * (m[1] - b[1]) + sq(m) * (b[1] - a[1]) + sq(b) * (a[1] - m[1])) / d;
    let uy = (sq(a) * (b[0] - m[0]) + sq(m) * (a[0] - b[0]) + sq(b) * (m[0] - a[0])) / d;
    let r = ((a[0] - ux).powi(2) + (a[1] - uy).powi(2)).sqrt();
    let ang = |p: [f64; 2]| (p[1] - uy).atan2(p[0] - ux);
    let (t0, tm, t1) = (ang(a), ang(m), ang(b));
    // the way round from a to b that passes m
    let wrap = |x: f64| x.rem_euclid(std::f64::consts::TAU);
    let sweep = if wrap(tm - t0) <= wrap(t1 - t0) { wrap(t1 - t0) } else { wrap(t1 - t0) - std::f64::consts::TAU };
    let k = 16;
    (0..=k).map(|j| { let t = t0 + sweep * j as f64 / k as f64; [ux + r * t.cos(), uy + r * t.sin()] }).collect()
}

/// One piece of an outline: a curve around a curve point, or a straight
/// side between two pieces.
#[derive(Clone, Debug, PartialEq)]
pub struct Piece {
    /// 2 i for the curve around point i, 2 i + 1 for the side after it.
    pub id: usize,
    pub pts: Vec<[f64; 2]>,
}

impl Profile {
    /// The unit square, sharp corners (a text's cage).
    pub fn rect() -> Profile {
        Profile { points: vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]], smooth: vec![false; 4], corner: vec![], tension: vec![], open: false, spline: false }
    }
    /// The points scaled to a box of `w` × `d`.
    pub fn scaled(&self, w: f64, d: f64) -> Vec<[f64; 2]> {
        self.points.iter().map(|p| [p[0] * w, p[1] * d]).collect()
    }
    /// Its pieces, in a box of `w` × `d`, curves sampled (as the kernel
    /// builds them: a curve between the middles of the two sides; a
    /// spline's spans).
    pub fn pieces(&self, w: f64, d: f64) -> Vec<Piece> {
        let p = self.scaled(w, d);
        if self.spline {
            return spline_pieces(&p, &self.smooth, self.open);
        }
        pieces_t(&p, &self.smooth, &self.corner, &self.tension, self.open)
    }
    /// Each point's cut, in a box of `w` × `d` (none on a spline).
    pub fn cuts(&self, w: f64, d: f64) -> Vec<Option<Cut>> {
        let p = self.scaled(w, d);
        if self.spline {
            return vec![None; p.len()];
        }
        (0..p.len()).map(|i| corner_cut_t(&p, &self.smooth, &self.corner, &self.tension, i, self.open)).collect()
    }
    /// A spline's spans in a box of `w` × `d`: span i (point i to the next)
    /// as its two inner Bezier controls.
    pub fn spans(&self, w: f64, d: f64) -> Vec<([f64; 2], [f64; 2])> {
        spline_spans(&self.scaled(w, d), &self.smooth, self.open)
    }
    /// The outline as one polyline (closed: last point = first).
    pub fn polyline(&self, w: f64, d: f64) -> Vec<[f64; 2]> {
        let mut out: Vec<[f64; 2]> = vec![];
        for piece in self.pieces(w, d) {
            for p in piece.pts {
                if out.last().map(|q| (q[0] - p[0]).abs() + (q[1] - p[1]).abs() > 1e-9).unwrap_or(true) {
                    out.push(p);
                }
            }
        }
        if !self.open {
            if let Some(f) = out.first().copied() {
                out.push(f);
            }
        }
        out
    }
    /// Mirrored across local X (the feature turned over to grow downwards).
    /// Mirrored across its local Z axis (x → −x): with the frame turned
    /// half round its Z, the outline stays in place.
    pub fn mirrored(&self) -> Profile {
        Profile { points: self.points.iter().map(|p| [-p[0], p[1]]).collect(), smooth: self.smooth.clone(), corner: self.corner.clone(), tension: self.tension.clone(), open: self.open, spline: self.spline }
    }
    pub fn flipped(&self) -> Profile {
        Profile { points: self.points.iter().map(|p| [p[0], -p[1]]).collect(), smooth: self.smooth.clone(), corner: self.corner.clone(), tension: self.tension.clone(), open: self.open, spline: self.spline }
    }
}

/// The uniform Catmull-Rom through `p` (`Profile::spline`, SplitIt's
/// spec, as the app's `catmull_rom`): for span i (point i to point i + 1)
/// its cubic Bezier's two inner controls, P1 + (P2 − P0) / 6 and
/// P2 − (P3 − P1) / 6; at a sharp point (`smooth[i]` false) and an open
/// curve's ends the reflected control (P0 = 2 P1 − P2), so the curve leaves
/// it along the chord.
pub fn spline_spans(p: &[[f64; 2]], smooth: &[bool], open: bool) -> Vec<([f64; 2], [f64; 2])> {
    let n = p.len();
    if n < 2 || (!open && n < 3) {
        return vec![];
    }
    let sharp = |i: usize| !smooth.get(i).copied().unwrap_or(true);
    let spans = if open { n - 1 } else { n };
    let (add, sub, mul) = (|a: [f64; 2], b: [f64; 2]| [a[0] + b[0], a[1] + b[1]], |a: [f64; 2], b: [f64; 2]| [a[0] - b[0], a[1] - b[1]], |a: [f64; 2], k: f64| [a[0] * k, a[1] * k]);
    (0..spans)
        .map(|i| {
            let (p1, p2) = (p[i], p[(i + 1) % n]);
            let mut p0 = if open { p[i.saturating_sub(1)] } else { p[(i + n - 1) % n] };
            let mut p3 = if open { p[(i + 2).min(n - 1)] } else { p[(i + 2) % n] };
            if sharp(i) || (open && i == 0) {
                p0 = sub(mul(p1, 2.0), p2);
            }
            if sharp((i + 1) % n) || (open && i + 2 == n) {
                p3 = sub(mul(p2, 2.0), p1);
            }
            (add(p1, mul(sub(p2, p0), 1.0 / 6.0)), sub(p2, mul(sub(p3, p1), 1.0 / 6.0)))
        })
        .collect()
}

/// A cubic Bezier at t.
pub fn bezier3(a: [f64; 2], b: [f64; 2], c: [f64; 2], d: [f64; 2], t: f64) -> [f64; 2] {
    let u = 1.0 - t;
    let (k0, k1, k2, k3) = (u * u * u, 3.0 * u * u * t, 3.0 * u * t * t, t * t * t);
    [k0 * a[0] + k1 * b[0] + k2 * c[0] + k3 * d[0], k0 * a[1] + k1 * b[1] + k2 * c[1] + k3 * d[1]]
}

/// A spline's pieces: span i is piece 2 i + 1 (a side), sampled.
pub fn spline_pieces(p: &[[f64; 2]], smooth: &[bool], open: bool) -> Vec<Piece> {
    let n = p.len();
    spline_spans(p, smooth, open)
        .into_iter()
        .enumerate()
        .map(|(i, (c1, c2))| {
            let (a, d) = (p[i], p[(i + 1) % n]);
            Piece { id: 2 * i + 1, pts: (0..=24).map(|k| bezier3(a, c1, c2, d, k as f64 / 24.0)).collect() }
        })
        .collect()
}

/// The pieces of a closed outline of points (corners or curve points).
pub fn pieces(p: &[[f64; 2]], smooth: &[bool]) -> Vec<Piece> {
    pieces_cut(p, smooth, &[])
}

/// The same with the corners cut (`corner_cut`): the cut is the corner's
/// piece (id 2 i).
pub fn pieces_cut(p: &[[f64; 2]], smooth: &[bool], corner: &[f64]) -> Vec<Piece> {
    pieces_open(p, smooth, corner, false)
}

/// The same on an outline that may be open (a path): no closing side, and
/// its two ends are plain points.
pub fn pieces_open(p: &[[f64; 2]], smooth: &[bool], corner: &[f64], open: bool) -> Vec<Piece> {
    pieces_t(p, smooth, corner, &[], open)
}

/// The same with each fillet corner's tension.
pub fn pieces_t(p: &[[f64; 2]], smooth: &[bool], corner: &[f64], tension: &[f64], open: bool) -> Vec<Piece> {
    let n = p.len();
    let end = |i: usize| open && (i == 0 || i + 1 == n);
    let mut out = vec![];
    if n < 2 {
        return out;
    }
    let mid = |a: [f64; 2], b: [f64; 2]| [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5];
    let far = |a: [f64; 2], b: [f64; 2]| (a[0] - b[0]).abs() + (a[1] - b[1]).abs() > 1e-9;
    let round = |i: usize| !end(i) && smooth.get(i).copied().unwrap_or(false) && far(p[(i + n - 1) % n], p[i]) && far(p[i], p[(i + 1) % n]);
    let cuts: Vec<Option<Cut>> = (0..n).map(|i| corner_cut_t(p, smooth, corner, tension, i, open)).collect();
    // where each point's piece starts and ends (the point itself at a corner)
    let ends = |i: usize| {
        if round(i) {
            (mid(p[(i + n - 1) % n], p[i]), mid(p[i], p[(i + 1) % n]))
        } else if let Some(c) = &cuts[i] {
            (c.a, c.b)
        } else {
            (p[i], p[i])
        }
    };
    for i in 0..n {
        let (a, b) = ends(i);
        if round(i) {
            // a quadratic; with a tension, the conic of that rho (an
            // ellipse's quarter at the circle's rho, `Curve`)
            let rho = tension.get(i).copied().unwrap_or(0.0);
            let wm = if rho > 1e-6 { let r = rho.clamp(0.02, 0.98); r / (1.0 - r) } else { 1.0 };
            let k = 16;
            let pts = (0..=k)
                .map(|j| {
                    let t = j as f64 / k as f64;
                    let (u, v, w) = ((1.0 - t) * (1.0 - t), 2.0 * t * (1.0 - t) * wm, t * t);
                    let s = u + v + w;
                    [(u * a[0] + v * p[i][0] + w * b[0]) / s, (u * a[1] + v * p[i][1] + w * b[1]) / s]
                })
                .collect();
            out.push(Piece { id: 2 * i, pts });
        } else if let Some(c) = &cuts[i] {
            out.push(Piece { id: 2 * i, pts: cut_points(c) });
        }
        if open && i + 1 == n {
            break;
        }
        let (next, _) = ends((i + 1) % n);
        if far(b, next) {
            out.push(Piece { id: 2 * i + 1, pts: vec![b, next] });
        }
    }
    out
}

/// The Curves set (Romain, 20 nov., 8 h 08: "tout un set de composant
/// « curves »… dans le feeling de 3dsMax"): a path made from settings, as
/// 3ds Max's Shapes. Its size is its box (`Prim::Path { x, z }`, the W / D
/// handles, Scale); its outline (`Feature::profile`) is made again from its
/// settings and that box at every change (`Doc::regen_curves`). An edit of
/// its points or corners by hand makes it a plain path (3ds Max's Convert
/// to Editable Spline).
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Curve {
    pub kind: CurveKind,
    /// Rectangle, Polygon, Star (its outer corners): the corners' fillet
    /// radius in mm (< 0: a chamfer of that size); 0 sharp.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub corner: f64,
    /// Star: its inner corners' fillet.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub corner2: f64,
    /// Polygon: its sides; Star: its points.
    #[serde(default, skip_serializing_if = "is_zero_u")]
    pub sides: u32,
    /// Star: the inner radius over the outer one.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub inner: f64,
}

/// The Curves set's 2D booleans (step 2, 3ds Max's Shape Boolean): closed
/// curves on one plane combined, kept live (a curve changed, the result
/// follows). The first operand is the base: Subtract takes the others away
/// from it. The kernel makes it exactly (`build::region`) and sends its
/// edges back (`Model.curves`); the operands stay, drawn dimmer.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ShapeBool {
    pub op: CurveOp,
    pub operands: Vec<FeatureId>,
    /// Its own corners rounded or cut (Romain 23 nov., 7 h 12: "Il faut
    /// créer des points à fillet aux intersections"): where its curves
    /// cross, in its own frame (`Feature::origin`, `rot`).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub corners: Vec<BoolCorner>,
}

/// How far a 2D boolean's corner may have gone from where it was rounded
/// and still be found (mm).
pub const BOOL_CORNER_TOL: f64 = 0.5;

/// A corner of a 2D boolean's result: its point (in the boolean's frame)
/// and its cut, a fillet's radius (> 0) or a chamfer's distance (< 0).
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct BoolCorner {
    pub at: DVec3,
    pub size: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum CurveOp {
    Union,
    Subtract,
    Intersect,
}

impl CurveOp {
    pub fn label(self) -> &'static str {
        match self {
            CurveOp::Union => "Union",
            CurveOp::Subtract => "Subtract",
            CurveOp::Intersect => "Intersect",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum CurveKind {
    Rectangle,
    Circle,
    Ellipse,
    Polygon,
    Star,
}

fn is_zero_u(x: &u32) -> bool {
    *x == 0
}

impl CurveKind {
    pub fn label(self) -> &'static str {
        match self {
            CurveKind::Rectangle => "Rectangle",
            CurveKind::Circle => "Circle",
            CurveKind::Ellipse => "Ellipse",
            CurveKind::Polygon => "Polygon",
            CurveKind::Star => "Star",
        }
    }
    /// Drawn from its centre out (Circle, Polygon, Star), else corner to
    /// corner (as 3ds Max).
    pub fn from_centre(self) -> bool {
        matches!(self, CurveKind::Circle | CurveKind::Polygon | CurveKind::Star)
    }
    /// Its settings when made.
    pub fn new_curve(self) -> Curve {
        let (sides, inner) = match self {
            CurveKind::Polygon => (6, 0.0),
            CurveKind::Star => (5, 0.5),
            _ => (0, 0.0),
        };
        Curve { kind: self, corner: 0.0, corner2: 0.0, sides, inner }
    }
}

impl Curve {
    /// Points or sides as used (3 to 100; a star 3 to 100 points).
    pub fn n(&self) -> usize {
        (self.sides.max(3) as usize).min(100)
    }
    /// The star's inner radius over its outer one, kept in (0.02, 0.98).
    pub fn ratio(&self) -> f64 {
        if self.inner > 0.0 { self.inner.clamp(0.02, 0.98) } else { 0.5 }
    }
    /// Its corners at radius 1 round its centre, in the plane's (x, z): a
    /// polygon with a flat side towards +z, a star with a point towards −z.
    /// None: a box (Rectangle, Circle, Ellipse).
    pub fn star_points(&self) -> Option<Vec<[f64; 2]>> {
        use std::f64::consts::{FRAC_PI_2, PI, TAU};
        let n = self.n();
        match self.kind {
            CurveKind::Polygon => Some((0..n).map(|k| { let a = FRAC_PI_2 + PI / n as f64 + TAU * k as f64 / n as f64; [a.cos(), a.sin()] }).collect()),
            CurveKind::Star => {
                let r2 = self.ratio();
                Some((0..2 * n).map(|k| { let a = -FRAC_PI_2 + PI * k as f64 / n as f64; let r = if k % 2 == 0 { 1.0 } else { r2 }; [r * a.cos(), r * a.sin()] }).collect())
            }
            _ => None,
        }
    }
    /// At radius 1: its box's size and where its centre lies from the
    /// box's centre (a pentagon's centre is not its box's).
    pub fn unit_box(&self) -> ([f64; 2], [f64; 2]) {
        let Some(p) = self.star_points() else { return ([2.0, 2.0], [0.0, 0.0]) };
        let (mut lo, mut hi) = ([f64::MAX; 2], [f64::MIN; 2]);
        for q in &p {
            for k in 0..2 {
                lo[k] = lo[k].min(q[k]);
                hi[k] = hi[k].max(q[k]);
            }
        }
        ([hi[0] - lo[0], hi[1] - lo[1]], [-(lo[0] + hi[0]) * 0.5, -(lo[1] + hi[1]) * 0.5])
    }
    /// Its radius in a box of `x` × `z` (a circle's half width, a polygon's
    /// or star's outer radius; its box stretched: the mean).
    pub fn radius(&self, x: f64, z: f64) -> f64 {
        let (b, _) = self.unit_box();
        0.5 * (x / b[0] + z / b[1])
    }
    /// The largest fillet its outer corners (`inner`: a star's inner
    /// ones) take in a box of `x` × `z` (a polygon's at its most: a circle).
    pub fn corner_max(&self, x: f64, z: f64, inner: bool) -> f64 {
        let mut big = *self;
        big.corner = 1e9;
        big.corner2 = 1e9;
        let pr = big.profile(x, z);
        pr.cuts(x, z).iter().enumerate().filter(|(i, _)| self.kind != CurveKind::Star || (i % 2 == 1) == inner).filter_map(|(_, c)| c.map(|c| c.max)).fold(f64::MAX, f64::min).min(1e6)
    }
    /// The outline in a box of `x` × `z` (the unit square stretched).
    pub fn profile(&self, x: f64, z: f64) -> Profile {
        let square = vec![[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]];
        let plain = |points: Vec<[f64; 2]>, corner: Vec<f64>| { let n = points.len(); Profile { points, smooth: vec![false; n], corner, tension: vec![], open: false, spline: false } };
        match self.kind {
            CurveKind::Rectangle => plain(square, vec![self.corner; 4]),
            CurveKind::Circle | CurveKind::Ellipse => {
                if (x - z).abs() <= 1e-9 * x.abs().max(z.abs()).max(1.0) {
                    // a circle: four exact quarter arcs meeting at the sides' middles
                    plain(square, vec![0.5 * x.min(z); 4])
                } else {
                    // an ellipse: four curve points, each a conic quarter
                    // between the sides' middles (a circle's, stretched)
                    Profile { points: square, smooth: vec![true; 4], corner: vec![], tension: vec![circle_rho(std::f64::consts::FRAC_PI_2); 4], open: false, spline: false }
                }
            }
            CurveKind::Polygon | CurveKind::Star => {
                let p = self.star_points().unwrap_or_default();
                let (b, c) = self.unit_box();
                let points = p.iter().map(|q| [(q[0] + c[0]) / b[0], (q[1] + c[1]) / b[1]]).collect::<Vec<_>>();
                let corner = (0..points.len()).map(|i| if self.kind == CurveKind::Star && i % 2 == 1 { self.corner2 } else { self.corner }).collect();
                plain(points, corner)
            }
        }
    }
}

/// An edge of the part, found again at every build: the packed tags
/// (`model::FaceTag::pack`) of the two faces it joins, in any order, and a
/// point on it to choose between edges joining the same two faces.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct EdgeRef {
    pub faces: [i64; 2],
    pub at: DVec3,
}

impl EdgeRef {
    /// The two tags in increasing order.
    pub fn key(&self) -> [i64; 2] {
        let [a, b] = self.faces;
        if a <= b { [a, b] } else { [b, a] }
    }
}

/// A fillet (or a chamfer) of edges of what is built before it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Round {
    /// Fillet radius, or chamfer distance (mm).
    pub size: f64,
    #[serde(default)]
    pub chamfer: bool,
    pub edges: Vec<EdgeRef>,
    /// Blend corners: made in one operation with the fillets just before it
    /// that it touches, so they meet in a rounded corner instead of each
    /// ending on its own (fillets only).
    #[serde(default)]
    pub blend: bool,
    /// Tension (Romain 19 nov.): a fillet's section a conic of this rho in
    /// (0, 1) instead of a circular arc (fuller towards 1); 0: circular.
    /// Straight fillets between flat ends only (`build::round`).
    #[serde(default, skip_serializing_if = "is_zero")]
    pub tension: f64,
    /// Only Selected (Romain 20 nov., 10 h 54): the picked edges alone,
    /// not the edges tangent to them OpenCascade carries the fillet along
    /// (it ends square where the edge ends); not blended.
    #[serde(default, skip_serializing_if = "is_false")]
    pub only: bool,
    /// How many of its last edges are its edges' images across a symmetry
    /// (set by the kernel only, `local_doc`, `mirrored_doc`): one of those
    /// not found (an image another shape covers) is no error.
    #[serde(default, skip_serializing_if = "is_none_usize")]
    pub images: usize,
    /// A second size (Romain's list of 18 Dec.): a fillet's radius at the
    /// far end of its run (a variable radius, `size` at its end nearest
    /// `from`), a chamfer's distance on its edges' other face (`size` on
    /// the face `flip` names). 0: none, one size.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub size2: f64,
    /// Where a variable fillet starts at `size`: the end of its run
    /// nearest it (a point, carried as the edges' are).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub from: Option<DVec3>,
    /// A chamfer of two distances: `size` on each edge's second face
    /// (`EdgeRef.faces[1]`) instead of its first.
    #[serde(default, skip_serializing_if = "is_false")]
    pub flip: bool,
}

fn is_none_usize(x: &usize) -> bool {
    *x == 0
}

fn is_zero(x: &f64) -> bool {
    *x == 0.0
}

impl Round {
    pub fn label(&self) -> &'static str {
        if self.chamfer { "Chamfer" } else { "Fillet" }
    }
    /// A fillet whose radius varies, or a chamfer of two distances.
    pub fn two_sizes(&self) -> bool {
        self.size2 > 1e-9
    }
}

/// A face of the part, found again at every build: its packed tag and a
/// point on it (to choose between faces with the same tag).
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct FaceRef {
    pub tag: i64,
    pub at: DVec3,
}

/// A flat face pushed or pulled (the Inset and Extrude tools): its
/// outline moved in by `inset` (0: the whole face), then moved along its
/// normal by `depth`: out (> 0, material added), in (< 0, carved), or not
/// at all (0: the inset is only drawn on the face).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Push {
    pub face: FaceRef,
    #[serde(default)]
    pub inset: f64,
    #[serde(default)]
    pub depth: f64,
    /// An extrusion out keeps its face's outline as a line on the faces
    /// round it (Maya's polygon Extrude; Romain 24 nov., 10 h 21): the
    /// union's clean-up no longer makes its sides one with them.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub keep: bool,
    /// A draft on an extrusion of a flat face (Romain's list of 18 Dec.):
    /// its sides lean in by this angle in degrees as they go (out, the end
    /// narrower; in, the pocket's floor); < 0 they lean out. 0: straight.
    #[serde(default, skip_serializing_if = "is_zero")]
    pub draft: f64,
}

impl Push {
    pub fn label(&self) -> &'static str {
        if self.inset > 0.0 { "Inset" } else { "Extrude" }
    }
}

/// A component of the part (Vertex, Edge and Face modes): found again at
/// every build, a face by its tag and a point, an edge by the tags of its
/// two faces and its middle, a vertex by its point.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub enum Comp {
    Face(FaceRef),
    Edge(EdgeRef),
    Vertex(DVec3),
}

/// A component moved by `delta` (direct modelling, Romain 18 nov.:
/// "Manipulation de component"): its vertices move, the faces round them
/// follow.
/// The Knife (Romain 19 nov., "like the Maya Multicut tool") and Point
/// on edge: points cut into the part's edges, and straight lines between
/// pairs of them (indices into `pts`) cut into the flat faces they cross.
/// Both halves of a face keep its tag.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Knife {
    pub pts: Vec<KnifePoint>,
    #[serde(default)]
    pub segs: Vec<[usize; 2]>,
    /// Delete (Del in Face or Edge mode, Romain 19 nov. 23 h 22): faces
    /// taken out (the part left open), edges taken out (their two faces made
    /// one). A step of its own, with no points.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub remove_faces: Vec<FaceRef>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub remove_edges: Vec<EdgeRef>,
    /// Fill Hole (Romain 23 nov., 14 h 52, Maya's): the open border nearest
    /// each of these is closed by a face (`faces[0]`: the tag of the face
    /// beside it, `faces[1]` −1; `at` on or by the border). A step of its
    /// own; its faces tagged `(step, 1…)`.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub fill: Vec<EdgeRef>,
}

/// A point of the Knife: on an edge, at a fraction of its curve counted
/// from the end nearer `at` (where it was put).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct KnifePoint {
    pub edge: EdgeRef,
    pub f: f64,
    pub at: DVec3,
}

impl Knife {
    pub fn label(&self) -> &'static str {
        if !self.fill.is_empty() {
            "Fill hole"
        } else if !self.remove_faces.is_empty() {
            "Delete faces"
        } else if !self.remove_edges.is_empty() {
            "Delete edges"
        } else if self.segs.is_empty() {
            "Points"
        } else {
            "Knife"
        }
    }
    /// A Delete step.
    pub fn is_delete(&self) -> bool {
        !self.remove_faces.is_empty() || !self.remove_edges.is_empty()
    }
    /// A Fill hole step.
    pub fn is_fill(&self) -> bool {
        !self.fill.is_empty()
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Tweak {
    pub comp: Comp,
    pub delta: DVec3,
    /// More components moved with it (a multiple selection, 19 nov.).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub more: Vec<Comp>,
    /// Scaled along X, Y, Z round their vertices' centre (the R gizmo in
    /// a component mode), before the move.
    #[serde(default = "one3", skip_serializing_if = "is_one3")]
    pub scale: DVec3,
    /// Duplicate faces (Ctrl + D in Face mode, 20 nov.): the picked faces
    /// copied as a piece (closed by flat faces where they are open), moved
    /// and scaled as a move would, then fused with the part; the part
    /// itself does not change.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub copy: bool,
    /// The point it is scaled about (the scale cage, R, 20 nov.: the side
    /// facing the handle dragged stays): else its vertices' centre.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub about: Option<DVec3>,
    /// A face that cannot be moved is swept into new walls instead
    /// (`build::tweak_swept`). Set on the moves made since 23 nov.: a move
    /// saved before, refused then, stays refused, else the steps after it
    /// (made on the part without it) no longer find what they name
    /// (Romain's scene: a Move face of 20 nov. swept lost a Loop cut, four
    /// Knife cuts, an Extrude and four fillets).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub sweep: bool,
    /// Made the Maya way when nothing exact can (`build::tweak_deformed`,
    /// 23 nov., 21 h 03): its faces bent into smooth surfaces. Only for the
    /// moves made since (absent from older saves), as `sweep`.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub bend: bool,
}

fn one3() -> DVec3 {
    DVec3::ONE
}
fn is_one3(v: &DVec3) -> bool {
    *v == DVec3::ONE
}

impl Tweak {
    pub fn label(&self) -> &'static str {
        if self.copy {
            return "Duplicate faces";
        }
        if self.scale != DVec3::ONE {
            return match self.comp {
                Comp::Face(_) => "Scale faces",
                Comp::Edge(_) => "Scale edges",
                Comp::Vertex(_) => "Scale vertices",
            };
        }
        match self.comp {
            Comp::Face(_) => "Move face",
            Comp::Edge(_) => "Move edge",
            Comp::Vertex(_) => "Move vertex",
        }
    }
    /// A move of these components (the first one, then the others).
    pub fn new(comps: Vec<Comp>) -> Option<Tweak> {
        let mut it = comps.into_iter();
        let comp = it.next()?;
        Some(Tweak { comp, delta: DVec3::ZERO, more: it.collect(), scale: DVec3::ONE, copy: false, about: None, sweep: true, bend: true })
    }
    /// All its components.
    pub fn comps(&self) -> impl Iterator<Item = &Comp> {
        std::iter::once(&self.comp).chain(self.more.iter())
    }
    /// Where the components were before the move (their points' mean).
    pub fn at(&self) -> DVec3 {
        let pt = |c: &Comp| match c {
            Comp::Face(f) => f.at,
            Comp::Edge(e) => e.at,
            Comp::Vertex(p) => *p,
        };
        let n = 1 + self.more.len();
        self.comps().map(pt).sum::<DVec3>() / n as f64
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Feature {
    pub id: FeatureId,
    pub name: String,
    pub op: Op,
    pub prim: Prim,
    /// Centre of the base (world).
    pub origin: DVec3,
    /// Local to world rotation (the primitive rises along local +Y).
    pub rot: DQuat,
    #[serde(default = "yes")]
    pub visible: bool,
    #[serde(default)]
    pub material: u32,
    /// Past its element's history marker (the history strip went back
    /// before it): left out of the build, kept in the document, back when
    /// the marker moves past it again. (An operation turned off by hand is
    /// `visible: false`.)
    #[serde(default, skip_serializing_if = "is_false")]
    pub suspended: bool,
    /// A fillet or chamfer step: `op`, `prim` and `rot` are not used (a box
    /// of size 0), `origin` is the middle of its edges.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub round: Option<Round>,
    /// A sketched feature's outline (`Prim::Profile`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profile: Option<Profile>,
    /// A face pushed or pulled: like `round`, a step on what is built
    /// before it (`origin` is the face point).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub push: Option<Push>,
    /// A face, edge or vertex moved: like `round`, a step on what is built
    /// before it (`origin` is where the component was).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tweak: Option<Tweak>,
    /// The Knife or Point on edge (from Forme Rectify): like `round`, a
    /// step on what is built before it (`origin` is its first point).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cut: Option<Knife>,
    /// A surface with no thickness (the Surface tool, Romain 19 nov.,
    /// 21 h 29: "tracer tout un contour comme avec le Sketch et ensuite ça
    /// remplit une surface"): `prim` is a `Path` of its box.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sheet: Option<Sheet>,
    /// A curve made from settings (`Prim::Path`, the Curves set): its
    /// outline follows them (`Doc::regen_curves`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub curve: Option<Curve>,
    /// A 2D boolean of closed curves (`Prim::Path` of its first operand's
    /// box, at its place): its outline is the kernel's (`Model.curves`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub shape_bool: Option<ShapeBool>,
    /// A sculpted or polygonal mesh (the Sculpt and Poly tabs, Romain 20
    /// nov.): `prim` is a `Prim::Box` whose sizes scale its unit box (see
    /// `mesh.rs`). The kernel builds nothing from it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mesh: Option<crate::mesh::MeshRef>,
    /// A closed curve filled with a flat face (Fill; Romain 20 nov.,
    /// 13 h 05: "une courbe… fermée, et que ça puisse faire une surface"):
    /// still a curve to edit, its face built beside the part.
    #[serde(default, skip_serializing_if = "is_false")]
    pub fill: bool,
    /// The curve turned round an axis in its plane (Revolve, 3ds Max's
    /// Lathe): closed, or open with both ends on the axis, a solid (Add /
    /// Carve); else a sheet.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub revolve: Option<Revolve>,
    /// A loft through curves (`Prim::Path` of their box, in the first
    /// one's frame, as a 2D boolean): all closed, a solid; else a sheet.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub loft: Option<Loft>,
    /// A form sculpted with brushes (Forms; Romain 20 nov., 13 h 05: "le
    /// feeling… d'un Nomad ou un ZBrush… avec la propriété nurbs"): one
    /// smooth BSpline surface, its poles in the unit box of `prim`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub form: Option<Form>,
    /// A mirror step (Romain 20 nov., 15 h 42, a tool missing: a live
    /// Mirror): what is built before it is cut at its plane and made
    /// symmetric, and every step after it is made on both sides.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mirror: Option<Mirror>,
    /// A Pattern / Array step (Romain 20 nov., 16 h 44, chosen among the
    /// tools proposed: "une forme et ses opérations répétées en ligne ou en
    /// cercle"): its shapes and their operations before it, made again at
    /// each copy's place (`Doc::array_pattern`, the kernel's `arrayed_doc`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub array: Option<Array>,
    /// A Shell step (Romain 20 nov., 20 h 58: "Continue les shell", the
    /// tool proposed with Mirror and Array): what is built before it
    /// hollowed to a wall thickness, the faces named left open.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub shell: Option<Shell>,
    /// A Bridge step (Romain 23 nov., 7 h 04: "Il faut un Bridge tool", as
    /// Maya's): two faces of the part joined by a solid lofted between
    /// their outlines.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bridge: Option<Bridge>,
    /// Made on this side only after a Mirror (Romain 23 nov., 7 h 07: an
    /// Extrude on the left leg also made on the right one, "sans raison"):
    /// no image across the plane.
    #[serde(default, skip_serializing_if = "is_false")]
    pub one_side: bool,
    /// An element whose history was deleted (Romain 23 nov., 18 h 39:
    /// "Transform + Delete History"): its solid as it was, in its own frame
    /// (its box's base centre at the origin), kept as BRep text; its prim a
    /// Box of that solid's size (scaling it scales the solid, by the mean
    /// of the three ratios: the same in all directions).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub frozen: Option<Frozen>,
    /// Asked by the app: freeze this element with these operations at the
    /// next fine build (the kernel sends the solid in `Model.baked`).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub bake: Vec<FeatureId>,
    /// A shape's own symmetry (Romain 23 nov., 21 h 03: "Chaque objet doit
    /// avoir sa symétrie en local"): a plane through its centre square to
    /// one of its own axes, which moves and turns with it; its operations
    /// are made on both sides of it, it alone (the scene's Mirror is for
    /// the whole part).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sym: Option<Sym>,
    /// A cable (Romain 24 nov., 8 h 21: "un premier système de Câble"): a
    /// round section swept along a smooth curve through the points clicked,
    /// sagging between them; its points in the unit box of its `Prim::Box`
    /// (as a form's poles), its radius in mm. Always an Object of its own
    /// (no boolean with what it lies on).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cable: Option<Cable>,
    /// A scale step (Romain 24 nov., 13 h 09: "Si je rajoute un cylindre
    /// APRES il prend le scale value coef… Reprend le tool de zéro"): its
    /// Object as built before it taken through an affine map (a scale not
    /// the same along every axis, as a mesh's), what comes after it built
    /// as it is on what it gives. `op`, `prim`, `rot` unused, `origin` the
    /// point it was scaled about.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stretch: Option<Stretch>,
    /// Project curve (Romain 24 nov., 19 h 03, Maya's Project Curve on
    /// Mesh): a curve projected along its own normal onto its Object, to
    /// draw on its faces or cut it. `op`, `prim`, `rot` unused.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub project: Option<Project>,
    /// Blend (Romain 18 Dec., what the Forme tab lacked next to SDF: "une
    /// option sur Add / Sub"): a shape's boolean with the part rounded where
    /// they meet, at this radius (mm; 0: sharp). Only the edges the boolean
    /// makes (between one of its faces and one of the part's), never its
    /// own edges; too big, the largest that works (`Model.limits`).
    #[serde(default, skip_serializing_if = "is_zero")]
    pub blend: f64,
    /// Text (the list of 18 Dec., what NURBS lacked): the shape is a
    /// `Prim::Profile` whose outline is its letters (`crate::text`): its
    /// height `z` the line box's, its width `x` taken from it by
    /// `regen_curves`, its depth `y`; built as the letters' faces extruded.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<crate::text::Text>,
}

/// What a Project curve step does: `cut` false, the faces the curve meets
/// first (seen from its side, its normal's) are split along it, both pieces
/// keeping their tag (as the Knife's), so one of them can be extruded or
/// moved; true, the part is cut through along it: a closed curve takes its
/// inside away (`flip`: keeps only its inside), an open one, its ends
/// carried on along their tangents, the smaller side (`flip`: the other).
/// `shapes`: the shapes of its Object when it was made (it acts there).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Project {
    pub curve: FeatureId,
    #[serde(default)]
    pub cut: bool,
    #[serde(default)]
    pub flip: bool,
    #[serde(default)]
    pub shapes: Vec<FeatureId>,
    /// The symmetries it is made across too (world affine maps' rows): set
    /// by the kernel only, for a projection on a shape with its own
    /// symmetry (`local_doc`) or after a Mirror (`mirrored_doc`), never
    /// saved by the app (Romain 25 nov., 6 h 17: "j'ai cut avec la spline
    /// mais ça ne prend pas le miroir").
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub images: Vec<[[f64; 4]; 3]>,
}

impl Project {
    /// Another symmetry added: the maps it is made across become the group
    /// they make with it (each image, the new one, and each image after the
    /// new one), at most 7 (three planes).
    pub fn add_image(&mut self, r: [[f64; 4]; 3]) {
        let m = rows_to_mat(r);
        let mut more = vec![r];
        for x in &self.images {
            more.push(mat_to_rows(m * rows_to_mat(*x)));
        }
        for y in more {
            let my = rows_to_mat(y);
            let same = |x: &[[f64; 4]; 3]| rows_to_mat(*x).abs_diff_eq(my, 1e-9);
            if !my.abs_diff_eq(DMat4::IDENTITY, 1e-9) && !self.images.iter().any(same) && self.images.len() < 7 {
                self.images.push(y);
            }
        }
    }
    pub fn label(&self) -> &'static str {
        if self.cut {
            "Project cut"
        } else {
            "Project"
        }
    }
}

/// A scale step's map (world, an affine map's rows) and the shapes of its
/// Object when it was made (it acts in their Object).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Stretch {
    pub rows: [[f64; 4]; 3],
    pub shapes: Vec<FeatureId>,
}

impl Stretch {
    pub fn matrix(&self) -> DMat4 {
        rows_to_mat(self.rows)
    }
    /// Its scale along each world axis (the columns' lengths).
    pub fn factors(&self) -> DVec3 {
        let m = self.matrix();
        DVec3::new(m.x_axis.truncate().length(), m.y_axis.truncate().length(), m.z_axis.truncate().length())
    }
}

/// A cable's points (x and z from −0.5 to 0.5, y from 0 to 1 in its box),
/// its radius and how much it sags between two points (0: taut; the extra
/// length over the straight run, 0.05 = 5 %).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Cable {
    pub points: Vec<[f64; 3]>,
    pub radius: f64,
    #[serde(default)]
    pub slack: f64,
}

impl Cable {
    /// The curve it follows through world points `pts`: between two
    /// points a hanging run (down the world's −Y by its slack, about
    /// (1 + slack) times the straight run's length; a sin² bump, so the
    /// curve leaves each point without a kink), points closer than a tenth
    /// of the radius dropped.
    pub fn spine(pts: &[DVec3], radius: f64, slack: f64) -> Vec<DVec3> {
        let mut p: Vec<DVec3> = vec![];
        for q in pts {
            if p.last().map(|l: &DVec3| l.distance(*q) > (radius * 0.1).max(1e-3)).unwrap_or(true) {
                p.push(*q);
            }
        }
        if p.len() < 2 || (p.len() < 3 && slack <= 1e-6) {
            return p;
        }
        // a smooth curve through the points (Hermite, each point's tangent
        // the chord across it weighed by the runs on either side), then each
        // run hung down by its slack
        let n = p.len();
        let tan = |i: usize, run: f64| -> DVec3 {
            if i == 0 {
                return p[1] - p[0];
            }
            if i == n - 1 {
                return p[n - 1] - p[n - 2];
            }
            let (l0, l1) = (p[i].distance(p[i - 1]), p[i + 1].distance(p[i]));
            (p[i + 1] - p[i - 1]) * (run / (l0 + l1).max(1e-9))
        };
        let mut out = vec![p[0]];
        for i in 0..n - 1 {
            let (a, b) = (p[i], p[i + 1]);
            let l = a.distance(b);
            let (ta, tb) = (tan(i, l), tan(i + 1, l));
            let d = b - a;
            // a hanging run's sag: its length L (1 + s) ≈ L + 8 h² / 3 L
            // along the horizontal part of the run
            let horiz = DVec3::new(d.x, 0.0, d.z).length();
            let sag = if slack > 1e-6 { horiz * (3.0 * slack / 8.0).sqrt() } else { 0.0 };
            let k = ((l / (radius * 4.0).max(1.0)).ceil() as usize).clamp(3, 12);
            for j in 1..=k {
                let t = j as f64 / k as f64;
                let (t2, t3) = (t * t, t * t * t);
                let q = a * (2.0 * t3 - 3.0 * t2 + 1.0) + ta * (t3 - 2.0 * t2 + t) + b * (-2.0 * t3 + 3.0 * t2) + tb * (t3 - t2);
                out.push(q - DVec3::Y * (sag * (std::f64::consts::PI * t).sin().powi(2)));
            }
        }
        out
    }
}

/// A shape's own symmetry: planes through its centre, square to its own
/// axes. `axis` (0 X, 1 Y, 2 Z) is the first of them, `more` the others
/// (bits: 1 X, 2 Y, 4 Z), so a shape symmetric across one axis is saved as
/// before.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Sym {
    pub axis: u8,
    /// A shape not symmetric already is cut at the plane and made so from
    /// its +axis side; this keeps the −axis side.
    #[serde(default, skip_serializing_if = "is_false")]
    pub flip: bool,
    /// The other axes it is symmetric across too (bits 1 X, 2 Y, 4 Z).
    #[serde(default, skip_serializing_if = "is_zero_u8")]
    pub more: u8,
    /// Of those, the ones whose −axis side is kept.
    #[serde(default, skip_serializing_if = "is_zero_u8")]
    pub more_flip: u8,
}

fn is_zero_u8(x: &u8) -> bool {
    *x == 0
}

impl Sym {
    /// Symmetric across one axis.
    pub fn across(axis: u8) -> Sym {
        Sym { axis: axis.min(2), ..Default::default() }
    }
    /// Its axes as bits (1 X, 2 Y, 4 Z).
    pub fn mask(&self) -> u8 {
        (1 << self.axis.min(2)) | (self.more & 7)
    }
    /// The axes whose −axis side is kept, as bits.
    pub fn flips(&self) -> u8 {
        ((self.flip as u8) << self.axis.min(2)) | (self.more_flip & self.more & 7 & !(1 << self.axis.min(2)))
    }
    /// From its axes and flips as bits (None: no axis).
    pub fn of(mask: u8, flips: u8) -> Option<Sym> {
        let mask = mask & 7;
        let axis = (0..3u8).find(|a| mask & (1 << a) != 0)?;
        let more = mask & !(1 << axis);
        Some(Sym { axis, flip: flips & (1 << axis) != 0, more, more_flip: flips & more })
    }
    pub fn has(&self, axis: u8) -> bool {
        self.mask() & (1 << axis.min(2)) != 0
    }
    pub fn flipped(&self, axis: u8) -> bool {
        self.flips() & (1 << axis.min(2)) != 0
    }
    /// That axis taken in or out (None: no axis left).
    pub fn toggled(&self, axis: u8) -> Option<Sym> {
        Sym::of(self.mask() ^ (1 << axis.min(2)), self.flips())
    }
    /// That axis's kept side turned.
    pub fn flip_toggled(&self, axis: u8) -> Sym {
        Sym::of(self.mask(), self.flips() ^ (1 << axis.min(2))).unwrap_or(*self)
    }
    /// Its planes, X first: (axis, −axis side kept).
    pub fn planes(&self) -> Vec<(u8, bool)> {
        (0..3u8).filter(|a| self.has(*a)).map(|a| (a, self.flipped(a))).collect()
    }
    /// Each image of a point it makes, as the axes it is mirrored across
    /// (one plane: 1; two: 3; three: 7).
    pub fn images(&self) -> Vec<u8> {
        let m = self.mask();
        (1..8u8).filter(|x| x & !m == 0).collect()
    }
    /// "X", "X + Z"…
    pub fn axis_name(&self) -> String {
        self.planes().iter().map(|(a, _)| ["X", "Y", "Z"][*a as usize]).collect::<Vec<_>>().join(" + ")
    }
}

/// A frozen element's solid (Delete History).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Frozen {
    pub brep: String,
    /// Its size when frozen (x, y, z of its box in its frame).
    pub size: [f64; 3],
}

/// Bridge's settings: the two faces joined (their outer outlines lofted,
/// straight between them, the solid fused with the part).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Bridge {
    pub faces: [FaceRef; 2],
}

/// Shell's settings: the faces taken away (the openings; none: a closed
/// cavity inside) and the walls' thickness.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Shell {
    #[serde(default)]
    pub faces: Vec<FaceRef>,
    /// The walls' thickness (mm).
    pub thickness: f64,
    /// The walls grow out of the part's faces (it gets bigger), not into it.
    #[serde(default, skip_serializing_if = "is_false")]
    pub outward: bool,
}

/// Mirror's settings: a plane square to a world axis.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Mirror {
    /// The plane's normal: 0 X, 1 Y, 2 Z.
    pub axis: u8,
    /// Where the plane passes along that axis (mm).
    #[serde(default)]
    pub offset: f64,
    /// Keeps the side below the plane (towards −axis) instead of above.
    #[serde(default, skip_serializing_if = "is_false")]
    pub flip: bool,
    /// The steps after it are made on their own side only, none doubled
    /// (Romain 23 nov., 8 h 20: "On dirait toujours que les deux morceaux
    /// sont en symétrie ou instanciés"); each step's own `one_side` too.
    #[serde(default, skip_serializing_if = "is_false")]
    pub single: bool,
}

impl Mirror {
    pub fn normal(&self) -> DVec3 {
        match self.axis {
            0 => DVec3::X,
            1 => DVec3::Y,
            _ => DVec3::Z,
        }
    }
    /// How far `p` lies on the kept side (negative: the other side).
    pub fn side(&self, p: DVec3) -> f64 {
        let d = p.dot(self.normal()) - self.offset;
        if self.flip {
            -d
        } else {
            d
        }
    }
    /// `p` mirrored across the plane.
    pub fn reflect(&self, p: DVec3) -> DVec3 {
        let n = self.normal();
        p - n * (2.0 * (p.dot(n) - self.offset))
    }
    /// The mirror as an affine map (3 rows of 4).
    pub fn rows(&self) -> [[f64; 4]; 3] {
        let n = self.normal();
        let t = n * (2.0 * self.offset);
        [
            [1.0 - 2.0 * n.x * n.x, -2.0 * n.x * n.y, -2.0 * n.x * n.z, t.x],
            [-2.0 * n.y * n.x, 1.0 - 2.0 * n.y * n.y, -2.0 * n.y * n.z, t.y],
            [-2.0 * n.z * n.x, -2.0 * n.z * n.y, 1.0 - 2.0 * n.z * n.z, t.z],
        ]
    }
    pub fn axis_name(&self) -> &'static str {
        ["X", "Y", "Z"][self.axis.min(2) as usize]
    }
}

fn one_u() -> u32 {
    1
}
fn is_one_u(x: &u32) -> bool {
    *x == 1
}
fn full_turn() -> f64 {
    360.0
}
fn up_axis() -> u8 {
    1
}

/// How an Array lays its copies out.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum ArrayKind {
    /// In a line, `step` apart.
    Line,
    /// In rows: `count` along `step`, `count2` rows along `step2`.
    Grid,
    /// Round a world axis.
    Circle,
}

/// Pattern / Array's settings.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Array {
    /// The shapes repeated, each with its operations made before the step.
    pub sources: Vec<FeatureId>,
    pub kind: ArrayKind,
    /// How many along the line or round the circle, the original counted.
    pub count: u32,
    /// From one to the next (Line, Grid).
    #[serde(default)]
    pub step: DVec3,
    /// Grid: how many rows, the first counted, and from one to the next.
    #[serde(default = "one_u", skip_serializing_if = "is_one_u")]
    pub count2: u32,
    #[serde(default)]
    pub step2: DVec3,
    /// Circle: the world axis turned round (0 X, 1 Y, 2 Z) and a point on it.
    #[serde(default = "up_axis")]
    pub axis: u8,
    #[serde(default)]
    pub centre: DVec3,
    /// Circle: the angle the copies spread over (360: evenly all round).
    #[serde(default = "full_turn")]
    pub angle: f64,
}

/// At most this many copies (the booleans take time).
pub const ARRAY_MAX: usize = 200;

impl Array {
    pub fn axis_dir(&self) -> DVec3 {
        match self.axis {
            0 => DVec3::X,
            1 => DVec3::Y,
            _ => DVec3::Z,
        }
    }
    /// The angle from one copy to the next round the circle (degrees).
    pub fn step_angle(&self) -> f64 {
        let n = self.count.max(1) as f64;
        if self.angle.abs() >= 359.999 {
            self.angle / n
        } else if n > 1.0 {
            self.angle / (n - 1.0)
        } else {
            0.0
        }
    }
    /// The copies' places (the original's left out): each its index along
    /// the line or circle and its row, and the move from the original (a
    /// move, or a turn round the axis).
    pub fn copies(&self) -> Vec<([u32; 2], DMat4)> {
        let mut out = vec![];
        let n = self.count.clamp(1, ARRAY_MAX as u32);
        match self.kind {
            ArrayKind::Line | ArrayKind::Grid => {
                let rows = if self.kind == ArrayKind::Grid { self.count2.clamp(1, ARRAY_MAX as u32) } else { 1 };
                for j in 0..rows {
                    for i in 0..n {
                        if (i, j) != (0, 0) && out.len() < ARRAY_MAX {
                            out.push(([i, j], DMat4::from_translation(self.step * i as f64 + self.step2 * j as f64)));
                        }
                    }
                }
            }
            ArrayKind::Circle => {
                let d = self.step_angle().to_radians();
                for i in 1..n {
                    let r = DMat4::from_axis_angle(self.axis_dir(), d * i as f64);
                    out.push(([i, 0], DMat4::from_translation(self.centre) * r * DMat4::from_translation(-self.centre)));
                }
            }
        }
        out
    }
    pub fn kind_name(&self) -> &'static str {
        match self.kind {
            ArrayKind::Line => "Line",
            ArrayKind::Grid => "Grid",
            ArrayKind::Circle => "Circle",
        }
    }
}

/// Revolve's settings.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Revolve {
    /// Degrees (360: a full turn).
    pub angle: f64,
    /// The axis along the curve's local X (else its local Z).
    #[serde(default, skip_serializing_if = "is_false")]
    pub along_x: bool,
    /// Where the axis lies across the curve's box: −1 its min side, 0 its
    /// middle, 1 its max side.
    #[serde(default)]
    pub align: i8,
}

impl Default for Revolve {
    fn default() -> Self {
        Revolve { angle: 360.0, along_x: false, align: -1 }
    }
}

/// Loft's settings: the curves in order (each a Path of the document).
/// With a `path` it is a Sweep (19 Dec., the list of 18 Dec.): its curves
/// (one or more) swept along that curve, in the order given.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Loft {
    pub sections: Vec<FeatureId>,
    /// Straight between the curves (else smooth through them).
    #[serde(default, skip_serializing_if = "is_false")]
    pub ruled: bool,
    /// The curve the sections are swept along (a Sweep).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub path: Option<FeatureId>,
}

impl Loft {
    /// Its sections, then its path.
    pub fn curves(&self) -> Vec<FeatureId> {
        self.sections.iter().copied().chain(self.path).collect()
    }
    /// How many sections it needs at least: a Sweep one, a loft two.
    pub fn least(&self) -> usize {
        if self.path.is_some() { 1 } else { 2 }
    }
}

/// What a form started as.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum FormKind {
    Sphere,
    Cylinder,
}

/// A sculpted form: a bicubic BSpline surface, periodic round (u, `nu`
/// columns) and clamped from bottom to top (v, `nv` rows; its first and
/// last rows each one point: the poles of a sphere, the middles of a
/// cylinder's ends). `poles[j * nu + i]` in the unit box of its
/// `Prim::Box` (x and z from −0.5 to 0.5, y from 0 to 1).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Form {
    pub kind: FormKind,
    pub nu: usize,
    pub nv: usize,
    pub poles: Vec<[f64; 3]>,
}

impl Form {
    /// The v parameters of each row's pole (Greville), from 0 to 1, of a
    /// clamped cubic with `nv` poles and uniform knots.
    fn greville(nv: usize) -> Vec<f64> {
        let l = (nv - 3) as f64;
        let mut t = vec![0.0; 4];
        for k in 1..nv - 3 {
            t.push(k as f64);
        }
        t.extend([l; 4]);
        (0..nv).map(|j| (t[j + 1] + t[j + 2] + t[j + 3]) / 3.0 / l).collect()
    }

    /// How much a ring of `nu` poles shrinks on the periodic cubic through
    /// it (its points at the poles' parameters).
    fn shrink(nu: usize) -> f64 {
        (4.0 + 2.0 * (std::f64::consts::TAU / nu as f64).cos()) / 6.0
    }

    /// A ring of poles round the axis at height y: a circle of radius r
    /// (`square`: the square of half side r), its curve that size.
    fn ring(nu: usize, r: f64, y: f64, square: bool) -> Vec<[f64; 3]> {
        let k = 1.0 / Self::shrink(nu);
        (0..nu)
            .map(|i| {
                let a = std::f64::consts::TAU * i as f64 / nu as f64;
                let (c, s) = (a.cos(), a.sin());
                let f = if square { 1.0 / c.abs().max(s.abs()) } else { k };
                [r * c * f, y, r * s * f]
            })
            .collect()
    }

    /// A sphere in the unit box (radius 0.5, from y 0 to 1): rows at the
    /// Greville angles, the second and last but one in the poles' tangent
    /// planes (smooth at the poles).
    pub fn sphere(nu: usize, nv: usize) -> Form {
        let nv = nv.max(5);
        let g = Self::greville(nv);
        let mut poles = vec![];
        for (j, gj) in g.iter().enumerate() {
            let phi = std::f64::consts::PI * gj;
            let (r, y) = if j == 1 || j + 2 == nv {
                // in the tangent plane at the pole
                (0.5 * std::f64::consts::PI * g[1], if j == 1 { 0.0 } else { 1.0 })
            } else {
                (0.5 * phi.sin(), 0.5 - 0.5 * phi.cos())
            };
            poles.extend(Self::ring(nu, r.max(0.0), y, false));
        }
        Form { kind: FormKind::Sphere, nu, nv, poles }
    }

    /// A cylinder in the unit box (radius 0.5, from y 0 to 1), flat ends,
    /// its rims rounded a little (`square`: a box, its sides and edges
    /// soft).
    pub fn cylinder(nu: usize, square: bool) -> Form {
        let rows: [(f64, f64); 13] = [(0.0, 0.0), (0.2, 0.0), (0.42, 0.0), (0.5, 0.0), (0.5, 0.08), (0.5, 0.3), (0.5, 0.5), (0.5, 0.7), (0.5, 0.92), (0.5, 1.0), (0.42, 1.0), (0.2, 1.0), (0.0, 1.0)];
        let mut poles = vec![];
        for (r, y) in rows {
            poles.extend(Self::ring(nu, r, y, square));
        }
        Form { kind: FormKind::Cylinder, nu, nv: rows.len(), poles }
    }

    /// Pole (i, j), i round (wrapping), j from bottom to top.
    pub fn at(&self, i: i64, j: usize) -> [f64; 3] {
        let i = i.rem_euclid(self.nu as i64) as usize;
        self.poles[j * self.nu + i]
    }

    /// The parameters' ranges: u from 0 to `nu` (round), v from 0 to
    /// `nv − 3` (bottom to top), as the kernel's surface has them.
    pub fn range(&self) -> (f64, f64) {
        (self.nu as f64, (self.nv - 3) as f64)
    }

    /// The 16 poles that make the point (u, v) and their weights (the
    /// kernel's periodic cubic round: span [i, i + 1] from poles i to
    /// i + 3; clamped cubic up).
    pub fn basis(nu: usize, nv: usize, u: f64, v: f64) -> [(usize, f64); 16] {
        let u = u.rem_euclid(nu as f64);
        let i = (u.floor() as usize).min(nu - 1);
        let t = u - i as f64;
        let bu = [(1.0 - t).powi(3) / 6.0, (3.0 * t * t * t - 6.0 * t * t + 4.0) / 6.0, (-3.0 * t * t * t + 3.0 * t * t + 3.0 * t + 1.0) / 6.0, t * t * t / 6.0];
        // clamped: knots 0 0 0 0 1 2 … L L L L
        let l = (nv - 3) as f64;
        let v = v.clamp(0.0, l);
        let knot = |k: i64| -> f64 { ((k - 3).max(0) as f64).min(l) };
        let span = ((v.floor() as i64).min(nv as i64 - 4) + 3) as i64;
        // Cox-de Boor, degree 3 (The NURBS Book A2.2)
        let mut n = [0.0f64; 4];
        let (mut left, mut right) = ([0.0f64; 4], [0.0f64; 4]);
        n[0] = 1.0;
        for j in 1..=3usize {
            left[j] = v - knot(span + 1 - j as i64);
            right[j] = knot(span + j as i64) - v;
            let mut saved = 0.0;
            for r in 0..j {
                let den = right[r + 1] + left[j - r];
                let tmp = if den.abs() < 1e-12 { 0.0 } else { n[r] / den };
                n[r] = saved + right[r + 1] * tmp;
                saved = left[j - r] * tmp;
            }
            n[j] = saved;
        }
        let j0 = (span - 3) as usize;
        let mut out = [(0usize, 0.0f64); 16];
        for a in 0..4 {
            for b in 0..4 {
                out[a * 4 + b] = ((j0 + a) * nu + (i + b) % nu, n[a] * bu[b]);
            }
        }
        out
    }

    /// The surface's point at (u, v) from poles (unit or world: the box is
    /// affine).
    pub fn point(poles: &[DVec3], nu: usize, nv: usize, u: f64, v: f64) -> DVec3 {
        Self::basis(nu, nv, u, v).iter().map(|(k, w)| poles[*k] * *w).sum()
    }

    /// The same surface with twice the poles round and about twice up
    /// (exact: the periodic cubic split at its knots' middles, the clamped
    /// one by knot insertion), for finer brushes.
    pub fn refined(&self) -> Form {
        let (nu, nv) = (self.nu, self.nv);
        let p = |i: usize, j: usize| DVec3::from(self.poles[j * nu + i % nu]);
        // round: Q(2k − 1) = (P(k−1) + 6 P(k) + P(k+1)) / 8, Q(2k) = (P(k) + P(k+1)) / 2
        let nu2 = nu * 2;
        let mut rows: Vec<Vec<DVec3>> = vec![];
        for j in 0..nv {
            let mut r = vec![DVec3::ZERO; nu2];
            for k in 0..nu {
                r[(2 * k + nu2 - 1) % nu2] = (p(k + nu - 1, j) + p(k, j) * 6.0 + p(k + 1, j)) / 8.0;
                r[2 * k] = (p(k, j) + p(k + 1, j)) / 2.0;
            }
            rows.push(r);
        }
        // up: each span's middle inserted (Boehm), then the knots doubled
        let l = nv - 3;
        let mut knots: Vec<f64> = vec![0.0; 4];
        knots.extend((1..l).map(|k| k as f64));
        knots.extend([l as f64; 4]);
        let mut cols: Vec<Vec<DVec3>> = (0..nu2).map(|i| rows.iter().map(|r| r[i]).collect()).collect();
        for s in 0..l {
            let t = s as f64 + 0.5;
            let k = knots.iter().rposition(|x| *x <= t).unwrap();
            for c in cols.iter_mut() {
                let mut q = Vec::with_capacity(c.len() + 1);
                for i in 0..=c.len() {
                    if i + 3 <= k {
                        q.push(c[i]);
                    } else if i <= k {
                        let a = (t - knots[i]) / (knots[i + 3] - knots[i]);
                        q.push(c[i - 1] * (1.0 - a) + c[i] * a);
                    } else {
                        q.push(c[i - 1]);
                    }
                }
                *c = q;
            }
            knots.insert(k + 1, t);
        }
        let nv2 = nv + l;
        let mut poles = Vec::with_capacity(nu2 * nv2);
        for j in 0..nv2 {
            for c in &cols {
                poles.push(c[j].to_array());
            }
        }
        Form { kind: self.kind, nu: nu2, nv: nv2, poles }
    }
}

/// What the kernel makes of a feature.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Makes {
    /// A path: nothing.
    Nothing,
    /// A solid (or a step) in the chain of booleans.
    Solid,
    /// A surface with no thickness, beside the part.
    Sheet,
}

/// A surface's closed outline (straight sides) and the scan points it
/// passes near inside (none: on its plane), both local to the feature.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Sheet {
    pub pts: Vec<DVec3>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub inner: Vec<DVec3>,
    /// On the scan: `inner` is a grid of nx × nz points (x major) over the
    /// outline's box, the surface follows its heights.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub grid: Option<[usize; 2]>,
}

impl Feature {
    /// A primitive (Add / Carve), not a step on the part (fillet,
    /// chamfer, inset, extrude).
    pub fn is_solid(&self) -> bool {
        self.round.is_none() && self.push.is_none() && self.tweak.is_none() && self.cut.is_none() && self.mirror.is_none() && self.array.is_none() && self.shell.is_none() && self.bridge.is_none() && self.stretch.is_none() && self.project.is_none()
    }
    /// An operation (a fillet, an inset, a move, the Knife, a Mirror)
    /// with its points mapped by `m` (an affine map, a mirror allowed):
    /// its edges', face's, components' and knife points; a move's delta
    /// as a vector.
    pub fn carried_by(&self, m: &dyn Fn(DVec3) -> DVec3) -> Feature {
        let mut f = self.clone();
        let lin = |v: DVec3| m(v) - m(DVec3::ZERO);
        if let Some(r) = f.round.as_mut() {
            for e in &mut r.edges {
                e.at = m(e.at);
            }
            r.from = r.from.map(m);
        }
        if let Some(p) = f.push.as_mut() {
            p.face.at = m(p.face.at);
        }
        if let Some(t) = f.tweak.as_mut() {
            let c = |c: &mut Comp| match c {
                Comp::Face(r) => r.at = m(r.at),
                Comp::Edge(e) => e.at = m(e.at),
                Comp::Vertex(v) => *v = m(*v),
            };
            c(&mut t.comp);
            t.more.iter_mut().for_each(c);
            t.delta = lin(t.delta);
            t.about = t.about.map(m);
        }
        if let Some(sh) = f.shell.as_mut() {
            for r in &mut sh.faces {
                r.at = m(r.at);
            }
        }
        if let Some(b) = f.bridge.as_mut() {
            for r in &mut b.faces {
                r.at = m(r.at);
            }
        }
        if let Some(k) = f.cut.as_mut() {
            for p in &mut k.pts {
                p.at = m(p.at);
                p.edge.at = m(p.edge.at);
            }
            for r in &mut k.remove_faces {
                r.at = m(r.at);
            }
            for e in k.remove_edges.iter_mut().chain(k.fill.iter_mut()) {
                e.at = m(e.at);
            }
        }
        f
    }
    /// Moved, turned and scaled by a similarity, as a mesh would be: a
    /// shape's base, frame and sizes (its outline, poles and sheet points
    /// are in its own frame: their sizes in mm scaled), an operation's
    /// points and sizes (a fillet's, an inset's, a shell's wall). An
    /// Object's transform carries all of its features this way.
    pub fn similar_by(&self, m: &Sim) -> Feature {
        let k = m.s;
        let mut f = self.carried_by(&|p| m.apply(p));
        f.origin = m.apply(self.origin);
        f.rot = (m.q * self.rot).normalize();
        f.prim = match self.prim {
            Prim::Box { x, y, z } => Prim::Box { x: x * k, y: y * k, z: z * k },
            Prim::Cylinder { radius, height } => Prim::Cylinder { radius: radius * k, height: height * k },
            Prim::Sphere { radius } => Prim::Sphere { radius: radius * k },
            Prim::Capsule { radius, height } => Prim::Capsule { radius: radius * k, height: height * k },
            Prim::Torus { radius, tube } => Prim::Torus { radius: radius * k, tube: tube * k },
            Prim::Cone { radius, top, height } => Prim::Cone { radius: radius * k, top: top * k, height: height * k },
            Prim::Profile { x, y, z } => Prim::Profile { x: x * k, y: y * k, z: z * k },
            Prim::Path { x, z } => Prim::Path { x: x * k, z: z * k },
        };
        // a scale step seen from where the move takes it: T S T⁻¹
        if let Some(st) = f.stretch.as_mut() {
            let t = m.matrix();
            st.rows = mat_to_rows(t * st.matrix() * t.inverse());
        }
        // the symmetries a projection is made across too, seen likewise
        if let Some(p) = f.project.as_mut() {
            let t = m.matrix();
            for r in &mut p.images {
                *r = mat_to_rows(t * rows_to_mat(*r) * t.inverse());
            }
        }
        if (k - 1.0).abs() < 1e-15 {
            return f;
        }
        if let Some(p) = f.profile.as_mut() {
            p.corner.iter_mut().for_each(|c| *c *= k);
        }
        if let Some(c) = f.curve.as_mut() {
            c.corner *= k;
            c.corner2 *= k;
        }
        if let Some(b) = f.shape_bool.as_mut() {
            for c in &mut b.corners {
                c.at *= k;
                c.size *= k;
            }
        }
        if let Some(sh) = f.sheet.as_mut() {
            sh.pts.iter_mut().chain(sh.inner.iter_mut()).for_each(|p| *p *= k);
        }
        if let Some(c) = f.cable.as_mut() {
            c.radius *= k;
        }
        if let Some(r) = f.round.as_mut() {
            r.size *= k;
            r.size2 *= k;
        }
        f.blend *= k;
        if let Some(p) = f.push.as_mut() {
            p.inset *= k;
            p.depth *= k;
        }
        if let Some(s) = f.shell.as_mut() {
            s.thickness *= k;
        }
        if let Some(a) = f.array.as_mut() {
            a.step = m.q * a.step * k;
            a.step2 = m.q * a.step2 * k;
            a.centre = m.apply(a.centre);
        }
        f
    }
    /// Whether an affine map takes this shape to a shape of its own kind
    /// exactly (Freeze Transform, Romain 24 nov., 12 h 24: "il manque un
    /// FreezeTransform"): its frame's axes stay square to each other (the
    /// map is a scale along them, no shear), a cylinder's section and a
    /// profile's corner cuts in mm grow the same both ways across. An
    /// operation is never such a shape.
    pub fn absorbs(&self, m: DMat4) -> bool {
        if !self.is_solid() || self.frozen.is_some() || self.sheet.is_some() || self.cable.is_some() || self.revolve.is_some() || self.loft.is_some() || self.shape_bool.is_some() {
            return false;
        }
        let l = glam::DMat3::from_mat4(m);
        let r = glam::DMat3::from_quat(self.rot);
        let a = r.transpose() * l * r;
        let k = DVec3::new(a.x_axis.x, a.y_axis.y, a.z_axis.z);
        let big = k.abs().max_element().max(1e-12);
        let off = [a.x_axis.y, a.x_axis.z, a.y_axis.x, a.y_axis.z, a.z_axis.x, a.z_axis.y];
        if k.min_element() <= 0.0 || off.iter().any(|v| v.abs() > 1e-9 * big) {
            return false;
        }
        let same_across = (k.x - k.z).abs() <= 1e-9 * big;
        let cuts = self.text.is_some() || self.profile.as_ref().is_some_and(|p| p.corner.iter().any(|c| c.abs() > 1e-12)) || self.curve.as_ref().is_some_and(|c| c.corner.abs() > 1e-12 || c.corner2.abs() > 1e-12);
        match self.prim {
            Prim::Cylinder { .. } | Prim::Cone { .. } => same_across,
            // a ball, a capsule's caps, a ring's tube: round every way
            Prim::Sphere { .. } | Prim::Capsule { .. } | Prim::Torus { .. } => same_across && (k.x - k.y).abs() <= 1e-9 * big,
            _ => !cuts || same_across,
        }
    }
    /// Taken through an affine map (an Object's stretch, or its inverse):
    /// an operation's points; a shape's base, its frame's axes as the map
    /// takes them (made square again from its up), its sizes by how much
    /// each axis grows (a box turned against the map stays a box: what is
    /// asked is near enough for a shape added to a stretched Object).
    pub fn affine_by(&self, m: DMat4) -> Feature {
        let mut f = self.carried_by(&|p| m.transform_point3(p));
        if let Some(st) = f.stretch.as_mut() {
            st.rows = mat_to_rows(m * st.matrix() * m.inverse());
        }
        if let Some(p) = f.project.as_mut() {
            for r in &mut p.images {
                *r = mat_to_rows(m * rows_to_mat(*r) * m.inverse());
            }
        }
        if !self.is_solid() {
            return f;
        }
        let l = |v: DVec3| m.transform_vector3(self.rot * v);
        let (x, y, z) = (l(DVec3::X), l(DVec3::Y), l(DVec3::Z));
        let (kx, ky, kz) = (x.length(), y.length(), z.length());
        f.origin = m.transform_point3(self.origin);
        if let (Some(yn), Some(xn)) = (y.try_normalize(), x.try_normalize()) {
            let zn = xn.cross(yn).try_normalize().unwrap_or(DVec3::Z);
            let xn = yn.cross(zn);
            f.rot = DQuat::from_mat3(&glam::DMat3::from_cols(xn, yn, zn)).normalize();
        }
        f.prim = match self.prim {
            Prim::Box { x, y, z } => Prim::Box { x: x * kx, y: y * ky, z: z * kz },
            Prim::Cylinder { radius, height } => Prim::Cylinder { radius: radius * (kx + kz) * 0.5, height: height * ky },
            Prim::Sphere { radius } => Prim::Sphere { radius: radius * (kx + ky + kz) / 3.0 },
            Prim::Capsule { radius, height } => Prim::Capsule { radius: radius * (kx + kz) * 0.5, height: height * ky },
            Prim::Torus { radius, tube } => Prim::Torus { radius: radius * (kx + kz) * 0.5, tube: tube * ky },
            Prim::Cone { radius, top, height } => Prim::Cone { radius: radius * (kx + kz) * 0.5, top: top * (kx + kz) * 0.5, height: height * ky },
            Prim::Profile { x, y, z } => Prim::Profile { x: x * kx, y: y * ky, z: z * kz },
            Prim::Path { x, z } => Prim::Path { x: x * kx, z: z * kz },
        };
        f
    }
    /// A shape moved rigidly by `m` (a move and a turn): its base and
    /// frame (its outline, poles and sheet points are in its own frame).
    pub fn moved_by(&self, m: DMat4) -> Feature {
        let mut f = self.clone();
        let (_, q, _) = m.to_scale_rotation_translation();
        f.origin = m.transform_point3(self.origin);
        f.rot = (q * self.rot).normalize();
        f
    }
    /// Every face tag it names mapped by `t` (a fillet's edges, a pushed
    /// face, a move's components, the Knife's points, a bridge's faces).
    pub fn map_tags(&mut self, t: &dyn Fn(i64) -> i64) {
        let e = |e: &mut EdgeRef| e.faces.iter_mut().for_each(|x| *x = t(*x));
        if let Some(r) = self.round.as_mut() {
            r.edges.iter_mut().for_each(e);
        }
        if let Some(p) = self.push.as_mut() {
            p.face.tag = t(p.face.tag);
        }
        if let Some(tw) = self.tweak.as_mut() {
            let c = |c: &mut Comp| match c {
                Comp::Face(r) => r.tag = t(r.tag),
                Comp::Edge(x) => e(x),
                Comp::Vertex(_) => {}
            };
            c(&mut tw.comp);
            tw.more.iter_mut().for_each(c);
        }
        if let Some(k) = self.cut.as_mut() {
            k.pts.iter_mut().for_each(|p| e(&mut p.edge));
            k.remove_faces.iter_mut().for_each(|r| r.tag = t(r.tag));
            k.remove_edges.iter_mut().chain(k.fill.iter_mut()).for_each(e);
        }
        if let Some(b) = self.bridge.as_mut() {
            b.faces.iter_mut().for_each(|r| r.tag = t(r.tag));
        }
    }
    /// Its own face across its own symmetry planes `mask` (bits 1 X, 2 Y,
    /// 4 Z, of `sym`): a box's or a cylinder's other end across them (their
    /// faces keep their own tags; any other shape is made from one side,
    /// `sym_tool`, its image faces carrying the same tags).
    pub fn sym_tag(&self, mask: u8, tag: i64) -> i64 {
        let (Some(s), Some(mut ft)) = (self.sym, crate::model::FaceTag::unpack(tag)) else { return tag };
        if ft.feature != self.id || self.frozen.is_some() {
            return tag;
        }
        for a in (0..3u8).filter(|a| mask & (1 << a) != 0 && s.has(*a)) {
            let pair = match (self.prim, a) {
                (Prim::Box { .. }, 0) => (0, 1),
                (Prim::Box { .. }, 1) => (2, 3),
                (Prim::Box { .. }, _) => (4, 5),
                (Prim::Cylinder { .. } | Prim::Capsule { .. }, 1) => (1, 2),
                _ => continue,
            };
            ft.sub = if ft.sub == pair.0 { pair.1 } else if ft.sub == pair.1 { pair.0 } else { ft.sub };
        }
        ft.pack()
    }
    /// Its own symmetry planes (`sym`), X first: a point on each, its
    /// normal and its axis.
    pub fn sym_planes(&self) -> Vec<(DVec3, DVec3, u8)> {
        let Some(s) = self.sym else { return vec![] };
        let c = self.centre();
        s.planes().into_iter().map(|(a, _)| (c, (self.rot * [DVec3::X, DVec3::Y, DVec3::Z][a as usize]).normalize(), a)).collect()
    }
    /// `p` mirrored across its own symmetry planes `mask`.
    pub fn sym_point(&self, mask: u8, p: DVec3) -> DVec3 {
        self.sym_planes().into_iter().filter(|(_, _, a)| mask & (1 << a) != 0).fold(p, |p, (c, n, _)| p - n * (2.0 * (p - c).dot(n)))
    }
    /// Its own symmetry across the planes `mask` as an affine map (3 rows
    /// of 4).
    pub fn sym_rows(&self, mask: u8) -> Option<[[f64; 4]; 3]> {
        let planes: Vec<_> = self.sym_planes().into_iter().filter(|(_, _, a)| mask & (1 << a) != 0).collect();
        if planes.is_empty() {
            return None;
        }
        let m = planes.iter().fold(DMat4::IDENTITY, |m, (c, n, _)| {
            let t = *n * (2.0 * c.dot(*n));
            let r = DMat4::from_cols_array_2d(&[
                [1.0 - 2.0 * n.x * n.x, -2.0 * n.y * n.x, -2.0 * n.z * n.x, 0.0],
                [-2.0 * n.x * n.y, 1.0 - 2.0 * n.y * n.y, -2.0 * n.z * n.y, 0.0],
                [-2.0 * n.x * n.z, -2.0 * n.y * n.z, 1.0 - 2.0 * n.z * n.z, 0.0],
                [t.x, t.y, t.z, 1.0],
            ]);
            r * m
        });
        Some(mat_to_rows(m))
    }
    /// How far `p` lies from its box (0 inside).
    pub fn box_distance(&self, p: DVec3) -> f64 {
        let (hx, hz) = self.prim.half_xz();
        let h = self.prim.height();
        let l = self.matrix().inverse().transform_point3(p);
        let d = DVec3::new((l.x.abs() - hx).max(0.0), (l.y - h).max(-l.y).max(0.0), (l.z.abs() - hz).max(0.0));
        d.length()
    }
    /// A sculpted or polygonal mesh (nothing for the kernel).
    pub fn is_mesh(&self) -> bool {
        self.mesh.is_some()
    }
    /// A path: a curve with no thickness, nothing for the kernel.
    pub fn is_path(&self) -> bool {
        matches!(self.prim, Prim::Path { .. }) && self.sheet.is_none() && self.loft.is_none()
    }
    /// The axis a Revolve turns round, in the curve's frame (a point on it
    /// and its direction, in its plane).
    pub fn revolve_axis(&self) -> Option<(DVec3, DVec3)> {
        let r = self.revolve?;
        let Prim::Path { x, z } = self.prim else { return None };
        let a = r.align.clamp(-1, 1) as f64 * 0.5;
        Some(if r.along_x { (DVec3::new(0.0, 0.0, a * z), DVec3::X) } else { (DVec3::new(a * x, 0.0, 0.0), DVec3::Z) })
    }
    /// A form's poles in the world (its unit box scaled and placed).
    pub fn form_poles(&self) -> Vec<DVec3> {
        let (Some(fm), Prim::Box { x, y, z }) = (&self.form, self.prim) else { return vec![] };
        let m = self.matrix();
        fm.poles.iter().map(|p| m.transform_point3(DVec3::new(p[0] * x, p[1] * y, p[2] * z))).collect()
    }
    /// A form's poles set from world points, its box made the one round
    /// them, centred on its axis as before (its turn kept, its base moved
    /// up or down only): the middle a brush's symmetry mirrors across
    /// stays where it was.
    pub fn set_form_poles(&mut self, world: &[DVec3]) {
        if self.form.is_none() || world.is_empty() {
            return;
        }
        let inv = self.matrix().inverse();
        let local: Vec<DVec3> = world.iter().map(|w| inv.transform_point3(*w)).collect();
        let lo = local.iter().fold(DVec3::splat(f64::MAX), |a, b| a.min(*b));
        let hi = local.iter().fold(DVec3::splat(f64::MIN), |a, b| a.max(*b));
        let half = lo.abs().max(hi.abs());
        let size = DVec3::new(half.x * 2.0, hi.y - lo.y, half.z * 2.0).max(DVec3::splat(0.01));
        let base = DVec3::new(0.0, lo.y, 0.0);
        self.origin = self.matrix().transform_point3(base);
        self.prim = Prim::Box { x: size.x, y: size.y, z: size.z };
        if let Some(fm) = self.form.as_mut() {
            fm.poles = local.iter().map(|q| [(q.x - base.x) / size.x, (q.y - base.y) / size.y, (q.z - base.z) / size.z]).collect();
        }
    }
    /// A cable's points in the world (its unit box scaled and placed).
    pub fn cable_points(&self) -> Vec<DVec3> {
        let (Some(c), Prim::Box { x, y, z }) = (&self.cable, self.prim) else { return vec![] };
        let m = self.matrix();
        c.points.iter().map(|p| m.transform_point3(DVec3::new(p[0] * x, p[1] * y, p[2] * z))).collect()
    }
    /// The curve a cable follows (world), with its sag.
    pub fn cable_spine(&self) -> Vec<DVec3> {
        let Some(c) = &self.cable else { return vec![] };
        Cable::spine(&self.cable_points(), c.radius, c.slack)
    }
    /// A cable's points set from world points: its box the one round its
    /// curve grown by its radius (its turn kept), its base the box's.
    pub fn set_cable_points(&mut self, world: &[DVec3]) {
        let Some(c) = self.cable.clone() else { return };
        if world.is_empty() {
            return;
        }
        let inv = self.matrix().inverse();
        let local: Vec<DVec3> = world.iter().map(|w| inv.transform_point3(*w)).collect();
        let spine: Vec<DVec3> = Cable::spine(world, c.radius, c.slack).iter().map(|w| inv.transform_point3(*w)).collect();
        let lo = local.iter().chain(spine.iter()).fold(DVec3::splat(f64::MAX), |a, b| a.min(*b)) - DVec3::splat(c.radius);
        let hi = local.iter().chain(spine.iter()).fold(DVec3::splat(f64::MIN), |a, b| a.max(*b)) + DVec3::splat(c.radius);
        let size = (hi - lo).max(DVec3::splat(0.01));
        let base = DVec3::new((lo.x + hi.x) * 0.5, lo.y, (lo.z + hi.z) * 0.5);
        self.origin = self.matrix().transform_point3(base);
        self.prim = Prim::Box { x: size.x, y: size.y, z: size.z };
        if let Some(cb) = self.cable.as_mut() {
            cb.points = local.iter().map(|q| [(q.x - base.x) / size.x, (q.y - base.y) / size.y, (q.z - base.z) / size.z]).collect();
        }
    }
    /// An open curve turned whose two ends lie on the axis (2 % of its
    /// box across it, at least 0.05 mm): it closes into a solid.
    pub fn revolve_closes(&self) -> bool {
        let (Some((o, d)), Some(pr), Prim::Path { x, z }) = (self.revolve_axis(), &self.profile, self.prim) else { return false };
        if !pr.open || pr.points.len() < 2 {
            return false;
        }
        let p = pr.scaled(x, z);
        let across = if d.x.abs() > 0.5 { z } else { x };
        let tol = (across * 0.02).max(0.05);
        let off = |q: [f64; 2]| if d.x.abs() > 0.5 { (q[1] - o.z).abs() } else { (q[0] - o.x).abs() };
        off(p[0]) < tol && off(p[p.len() - 1]) < tol
    }
    /// A curve of the Curves set (or a 2D boolean) pulled into a solid
    /// (step 3, 3ds Max's Extrude): a Profile that keeps its curve.
    pub fn is_extruded_curve(&self) -> bool {
        matches!(self.prim, Prim::Profile { .. }) && (self.curve.is_some() || self.shape_bool.is_some())
    }
    /// A surface with no thickness (built apart, next to the part).
    pub fn is_sheet(&self) -> bool {
        self.sheet.is_some()
    }
    /// What it is: "Cube", "Cylinder", "Fillet", "Chamfer", "Inset", "Extrude".
    pub fn kind_label(&self) -> &'static str {
        if let Some(m) = &self.mesh {
            if m.patch.is_some() {
                return "Linked surface";
            }
            return m.kind.label();
        }
        if self.frozen.is_some() {
            return "Solid";
        }
        if self.mirror.is_some() {
            return "Mirror";
        }
        if self.array.is_some() {
            return "Array";
        }
        if self.shell.is_some() {
            return "Shell";
        }
        if self.stretch.is_some() {
            return "Scale";
        }
        if let Some(p) = &self.project {
            return p.label();
        }
        if self.bridge.is_some() {
            return "Bridge";
        }
        if let Some(k) = &self.cut {
            return k.label();
        }
        if self.sheet.is_some() {
            return "Surface";
        }
        if self.form.is_some() {
            return "Form";
        }
        if self.cable.is_some() {
            return "Cable";
        }
        if self.text.is_some() {
            return "Text";
        }
        if let Some(l) = &self.loft {
            return if l.path.is_some() { "Sweep" } else { "Loft" };
        }
        if self.revolve.is_some() {
            return "Revolve";
        }
        if let Some(c) = &self.curve {
            return c.kind.label();
        }
        if let Some(b) = &self.shape_bool {
            return b.op.label();
        }
        match (&self.round, &self.push, &self.tweak) {
            (Some(r), _, _) => r.label(),
            (_, Some(p), _) => p.label(),
            (_, _, Some(t)) => t.label(),
            _ => self.prim.kind().label(),
        }
    }
    /// Local (base centre at 0, height along +Y) to world.
    pub fn matrix(&self) -> DMat4 {
        DMat4::from_rotation_translation(self.rot, self.origin)
    }
    pub fn axis(&self) -> DVec3 {
        self.rot * DVec3::Y
    }
    /// Centre of the volume (world).
    pub fn centre(&self) -> DVec3 {
        self.origin + self.axis() * self.prim.height() * 0.5
    }
    /// The 8 corners of its box (world).
    pub fn corners(&self) -> [DVec3; 8] {
        let (hx, hz) = self.prim.half_xz();
        let h = self.prim.height();
        let m = self.matrix();
        let mut out = [DVec3::ZERO; 8];
        for (i, c) in out.iter_mut().enumerate() {
            let l = DVec3::new(if i & 1 == 0 { -hx } else { hx }, if i & 2 == 0 { 0.0 } else { h }, if i & 4 == 0 { -hz } else { hz });
            *c = m.transform_point3(l);
        }
        out
    }
    /// World bounds.
    pub fn bounds(&self) -> (DVec3, DVec3) {
        let c = self.corners();
        let lo = c.iter().fold(DVec3::splat(f64::MAX), |a, b| a.min(*b));
        let hi = c.iter().fold(DVec3::splat(f64::MIN), |a, b| a.max(*b));
        (lo, hi)
    }
    /// Its outline as polylines (world): a box's 12 edges, a cylinder's two
    /// rims and four lines between them. Drawn over the part for the
    /// selected cutter and while it is being created.
    pub fn outline(&self) -> Vec<Vec<DVec3>> {
        let m = self.matrix();
        let h = self.prim.height();
        match self.prim {
            Prim::Path { .. } if self.sheet.is_some() => {
                let sh = self.sheet.as_ref().unwrap();
                let mut l: Vec<DVec3> = sh.pts.iter().map(|q| m.transform_point3(*q)).collect();
                if let Some(f) = l.first().copied() {
                    l.push(f);
                }
                vec![l]
            }
            Prim::Path { x, z } => {
                let Some(pr) = &self.profile else { return vec![] };
                vec![pr.polyline(x, z).iter().map(|q| m.transform_point3(DVec3::new(q[0], 0.0, q[1]))).collect()]
            }
            Prim::Profile { x, z, .. } => {
                let Some(pr) = &self.profile else { return vec![] };
                let line = pr.polyline(x, z);
                let ring = |y: f64| -> Vec<DVec3> { line.iter().map(|q| m.transform_point3(DVec3::new(q[0], y, q[1]))).collect() };
                let mut out = vec![ring(0.0), ring(h)];
                // the corners' uprights
                let cuts = pr.cuts(x, z);
                for (i, q) in pr.scaled(x, z).iter().enumerate() {
                    if !pr.smooth.get(i).copied().unwrap_or(false) && cuts[i].is_none() {
                        let b = m.transform_point3(DVec3::new(q[0], 0.0, q[1]));
                        out.push(vec![b, b + self.axis() * h]);
                    }
                }
                out
            }
            Prim::Box { .. } => {
                let c = self.corners();
                let pairs = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)];
                pairs.iter().map(|(a, b)| vec![c[*a], c[*b]]).collect()
            }
            Prim::Cylinder { radius, .. } => {
                let n = 64;
                let ring = |y: f64| -> Vec<DVec3> {
                    (0..=n)
                        .map(|i| {
                            let a = std::f64::consts::TAU * i as f64 / n as f64;
                            m.transform_point3(DVec3::new(radius * a.cos(), y, radius * a.sin()))
                        })
                        .collect()
                };
                let mut out = vec![ring(0.0), ring(h)];
                for k in 0..4 {
                    let a = std::f64::consts::FRAC_PI_2 * k as f64;
                    let p = DVec3::new(radius * a.cos(), 0.0, radius * a.sin());
                    out.push(vec![m.transform_point3(p), m.transform_point3(p + DVec3::Y * h)]);
                }
                out
            }
            Prim::Sphere { radius } => {
                // its equator and two meridians
                let c = DVec3::Y * radius;
                vec![round_ring(&m, c, DVec3::X * radius, DVec3::Z * radius), round_ring(&m, c, DVec3::X * radius, DVec3::Y * radius), round_ring(&m, c, DVec3::Z * radius, DVec3::Y * radius)]
            }
            Prim::Capsule { radius, .. } => {
                // the two rims of its straight part, and its outline seen
                // from the front and from the side
                let r = radius.min(h * 0.5);
                let (lo, hi) = (DVec3::Y * r, DVec3::Y * (h - r));
                let mut out = vec![round_ring(&m, lo, DVec3::X * r, DVec3::Z * r), round_ring(&m, hi, DVec3::X * r, DVec3::Z * r)];
                for across in [DVec3::X, DVec3::Z] {
                    let n = 32;
                    let mut l = Vec::with_capacity(2 * n + 3);
                    for i in 0..=n {
                        let a = std::f64::consts::PI * i as f64 / n as f64;
                        l.push(m.transform_point3(hi + across * (r * a.cos()) + DVec3::Y * (r * a.sin())));
                    }
                    for i in 0..=n {
                        let a = std::f64::consts::PI * i as f64 / n as f64;
                        l.push(m.transform_point3(lo - across * (r * a.cos()) - DVec3::Y * (r * a.sin())));
                    }
                    l.push(l[0]);
                    out.push(l);
                }
                out
            }
            Prim::Torus { radius, .. } => {
                // its outer and inner equators, its top circle, and the
                // tube's section at four places
                let t = self.prim.tube();
                let c = DVec3::Y * t;
                let mut out = vec![round_ring(&m, c, DVec3::X * (radius + t), DVec3::Z * (radius + t)), round_ring(&m, c, DVec3::X * (radius - t), DVec3::Z * (radius - t)), round_ring(&m, c + DVec3::Y * t, DVec3::X * radius, DVec3::Z * radius)];
                for k in 0..4 {
                    let a = std::f64::consts::FRAC_PI_2 * k as f64;
                    let d = DVec3::new(a.cos(), 0.0, a.sin());
                    out.push(round_ring(&m, c + d * radius, d * t, DVec3::Y * t));
                }
                out
            }
            Prim::Cone { radius, top, .. } => {
                let mut out = vec![];
                if radius > 1e-9 {
                    out.push(round_ring(&m, DVec3::ZERO, DVec3::X * radius, DVec3::Z * radius));
                }
                if top > 1e-9 {
                    out.push(round_ring(&m, DVec3::Y * h, DVec3::X * top, DVec3::Z * top));
                }
                for k in 0..4 {
                    let a = std::f64::consts::FRAC_PI_2 * k as f64;
                    let d = DVec3::new(a.cos(), 0.0, a.sin());
                    out.push(vec![m.transform_point3(d * radius), m.transform_point3(d * top + DVec3::Y * h)]);
                }
                out
            }
        }
    }
    /// A curve given new settings (sides, points) and radius, its centre
    /// kept where it was (a pentagon's box is not round its centre).
    pub fn reshape_curve(&mut self, c: Curve, r: f64) {
        let (Prim::Path { x, z } | Prim::Profile { x, z, .. }, Some(old)) = (self.prim, self.curve) else { return };
        let r0 = old.radius(x, z);
        let (_, off0) = old.unit_box();
        let (b, off) = c.unit_box();
        let centre = self.origin + self.rot * DVec3::new(off0[0] * r0, 0.0, off0[1] * r0);
        self.origin = centre - self.rot * DVec3::new(off[0] * r, 0.0, off[1] * r);
        let (nx, nz) = ((r * b[0]).max(0.01), (r * b[1]).max(0.01));
        self.prim = match self.prim {
            Prim::Profile { y, .. } => Prim::Profile { x: nx, y, z: nz },
            _ => Prim::Path { x: nx, z: nz },
        };
        self.curve = Some(c);
    }
    /// Content hash (the kernel's caches, and the name of a step to skip).
    pub fn hash(&self) -> u64 {
        let json = serde_json::to_vec(self).unwrap_or_default();
        fnv(&json)
    }
}

/// A packed face tag made by one of `ids`.
fn tag_in(tag: i64, ids: &[FeatureId]) -> bool {
    tag >= 0 && ids.contains(&((tag >> 16) as FeatureId))
}

/// The features whose faces an operation names.
pub(crate) fn named_features(f: &Feature) -> Vec<FeatureId> {
    let mut tags: Vec<i64> = vec![];
    if let Some(r) = &f.round {
        tags.extend(r.edges.iter().flat_map(|e| e.faces));
    }
    if let Some(p) = &f.push {
        tags.push(p.face.tag);
    }
    if let Some(t) = &f.tweak {
        for c in t.comps() {
            match c {
                Comp::Face(r) => tags.push(r.tag),
                Comp::Edge(e) => tags.extend(e.faces),
                Comp::Vertex(_) => {}
            }
        }
    }
    if let Some(sh) = &f.shell {
        tags.extend(sh.faces.iter().map(|r| r.tag));
    }
    if let Some(b) = &f.bridge {
        tags.extend(b.faces.iter().map(|r| r.tag));
    }
    if let Some(k) = &f.cut {
        tags.extend(k.pts.iter().flat_map(|p| p.edge.faces));
        tags.extend(k.remove_faces.iter().map(|r| r.tag));
        tags.extend(k.remove_edges.iter().chain(&k.fill).flat_map(|e| e.faces));
    }
    let mut ids: Vec<FeatureId> = tags.iter().filter(|t| **t >= 0).map(|t| (*t >> 16) as FeatureId).collect();
    if let Some(st) = &f.stretch {
        ids.extend(st.shapes.iter().copied());
    }
    if let Some(p) = &f.project {
        ids.extend(p.shapes.iter().copied());
    }
    ids.sort_unstable();
    ids.dedup();
    ids
}

/// An operation as an Array repeats it, when it works on what the Array
/// repeats (`ids`: its shapes and the operations taken so far): a fillet
/// with only its edges touching them; an inset, a move or a Knife when all
/// it names lies on them (a vertex inside one of the shapes' boxes).
pub(crate) fn pattern_op(f: &Feature, ids: &[FeatureId], srcs: &[&Feature]) -> Option<Feature> {
    if f.mirror.is_some() || f.array.is_some() || f.shell.is_some() || f.stretch.is_some() || f.project.is_some() {
        return None;
    }
    if let Some(r) = &f.round {
        let edges: Vec<EdgeRef> = r.edges.iter().filter(|e| e.faces.iter().any(|t| tag_in(*t, ids))).cloned().collect();
        if edges.is_empty() {
            return None;
        }
        let mut g = f.clone();
        g.round.as_mut().unwrap().edges = edges;
        return Some(g);
    }
    if let Some(p) = &f.push {
        return tag_in(p.face.tag, ids).then(|| f.clone());
    }
    if let Some(t) = &f.tweak {
        let on = |c: &Comp| match c {
            Comp::Face(r) => tag_in(r.tag, ids),
            Comp::Edge(e) => e.faces.iter().any(|t| tag_in(*t, ids)),
            Comp::Vertex(v) => srcs.iter().any(|s| s.box_distance(*v) < 1e-3),
        };
        return t.comps().all(on).then(|| f.clone());
    }
    if let Some(k) = &f.cut {
        let all = k.pts.iter().all(|p| p.edge.faces.iter().any(|t| tag_in(*t, ids))) && k.remove_faces.iter().all(|r| tag_in(r.tag, ids)) && k.remove_edges.iter().chain(&k.fill).all(|e| e.faces.iter().any(|t| tag_in(*t, ids)));
        let some = !k.pts.is_empty() || !k.remove_faces.is_empty() || !k.remove_edges.is_empty() || !k.fill.is_empty();
        return (all && some).then(|| f.clone());
    }
    None
}

/// FNV-1a over bytes.
pub fn fnv(bytes: &[u8]) -> u64 {
    let mut h = 0xcbf29ce484222325u64;
    for b in bytes {
        h ^= *b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    h
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Doc {
    #[serde(default)]
    pub version: u32,
    pub features: Vec<Feature>,
    pub next_id: FeatureId,
    /// Faces given their own material (Face mode, or a ball dropped on a
    /// face), by their packed tag. The kernel does not use it.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub paint: Vec<Paint>,
    /// A mesh shown in the view as a reference (a scan, an AI-made mesh) to
    /// model on, in its own coordinates (millimetres, Y up). The kernel does
    /// not use it; the app loads it and its tools read it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reference: Option<RefMesh>,
    /// The material balls changed from how they come (Romain, 20 nov.,
    /// 15 h 42: base colour, specular, transparency under the balls). The
    /// kernel does not use it.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub looks: Vec<MaterialLook>,
    /// The groups (Romain, 21 nov., 12 h 37: "des groupes avec le meilleur
    /// de Maya et de 3ds Max"). The kernel does not use them.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub groups: Vec<Group>,
    /// The Objects (Romain, 24 nov., 6 h 01: "un UBER Object afin de
    /// hiérarchiser"): each a result of its own, its shapes combined in
    /// their order (Add, Sub, Intersect) with their operations; a boolean
    /// acts only within its Object. A shape in none is built with the
    /// others in none, as before (older documents until `settle_objects`).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub objects: Vec<Object>,
    /// Pictures shown in the view to model from (Maya's image planes,
    /// Plasticity's reference images; the list of 18 Dec.). The kernel does
    /// not use them.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub images: Vec<RefImage>,
}

/// An Object: the shapes whose booleans act on each other (Blender's
/// object with its Boolean modifiers, 3ds Max's ProBoolean, ZBrush's Live
/// Boolean folder). Its operations are those made on its shapes' faces.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Object {
    /// From the document's `next_id`: no feature has it.
    pub id: FeatureId,
    pub name: String,
    /// Its shapes (solids in the chain); built in the document's order.
    pub members: Vec<FeatureId>,
    /// Its own transform (Maya's transform node; Romain 24 nov., 10 h 03:
    /// "une seule entité comme si je scale un mesh"): the move, turn and
    /// even scale applied to it as a whole since it was made. Its shapes
    /// and operations are kept in the document where this puts them (the
    /// app carries them all at once, `Feature::similar_by`), so every tool
    /// reads them as before; the kernel builds them brought back by its
    /// inverse, so the same history is found in its cache, then puts the
    /// result where this says (`build::build_objects`).
    #[serde(default, skip_serializing_if = "Sim::is_identity")]
    pub frame: Sim,
    /// Older documents only (24 nov., 10 h to 13 h): a scale applied to
    /// its whole result. Made a scale step by `Doc::migrate_stretches`
    /// (`Feature.stretch`); the kernel no longer reads it.
    pub stretch: Option<[[f64; 4]; 3]>,
    /// Older documents only (with `stretch`).
    pub stretched: Vec<FeatureId>,
    /// Its modifiers (Romain 19 Dec., 10 h 55: "un vrai modifier qui
    /// affecte tout en permanence, différent d'un history modifier", as
    /// Blender's and 3ds Max's stacks): applied in order to its whole
    /// result after its history, so what is made later takes them too.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub mods: Vec<Modifier>,
}

/// What a modifier does.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum ModKind {
    /// Every hard edge rounded (or cut): the edges whose two faces meet at
    /// more than `angle` degrees.
    Bevel,
}

/// One modifier of an Object's stack.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Modifier {
    pub kind: ModKind,
    /// Off: kept in the stack, not applied.
    pub on: bool,
    /// The bevel's radius (a chamfer's distance), in mm in the world.
    pub size: f64,
    /// Only the edges whose faces meet at more than this, in degrees.
    pub angle: f64,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub chamfer: bool,
    /// Drawn only (the shader bends the shading near the hard edges; the
    /// geometry, its edges and picking unchanged): the kernel skips it.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub look: bool,
}

impl Modifier {
    pub fn bevel(size: f64) -> Modifier {
        Modifier { kind: ModKind::Bevel, on: true, size, angle: 30.0, chamfer: false, look: false }
    }
    /// Made by the kernel (on, and not a look).
    pub fn real(&self) -> bool {
        self.on && !self.look && self.size > 1e-6
    }
    pub fn label(&self) -> &'static str {
        match self.kind {
            ModKind::Bevel => "Bevel",
        }
    }
}

impl Object {
    pub fn new(id: FeatureId, name: String, members: Vec<FeatureId>) -> Object {
        Object { id, name, members, frame: Sim::default(), stretch: None, stretched: vec![], mods: vec![] }
    }
    /// Its stretch as a matrix (the identity when none).
    pub fn stretch_matrix(&self) -> DMat4 {
        self.stretch.map(rows_to_mat).unwrap_or(DMat4::IDENTITY)
    }
}

/// An affine map's three rows as a matrix.
pub fn rows_to_mat(r: [[f64; 4]; 3]) -> DMat4 {
    DMat4::from_cols_array(&[r[0][0], r[1][0], r[2][0], 0.0, r[0][1], r[1][1], r[2][1], 0.0, r[0][2], r[1][2], r[2][2], 0.0, r[0][3], r[1][3], r[2][3], 1.0])
}

/// A matrix's first three rows.
pub fn mat_to_rows(m: DMat4) -> [[f64; 4]; 3] {
    let r = |i: usize| [m.col(0)[i], m.col(1)[i], m.col(2)[i], m.col(3)[i]];
    [r(0), r(1), r(2)]
}

/// A similarity: a move, a turn and one scale (`p ↦ t + q (s p)`).
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Sim {
    pub t: DVec3,
    pub q: DQuat,
    pub s: f64,
}

impl Default for Sim {
    fn default() -> Sim {
        Sim { t: DVec3::ZERO, q: DQuat::IDENTITY, s: 1.0 }
    }
}

impl Sim {
    pub fn is_identity(&self) -> bool {
        self.t.length() < 1e-9 && self.q.abs_diff_eq(DQuat::IDENTITY, 1e-12) && (self.s - 1.0).abs() < 1e-12
    }
    pub fn apply(&self, p: DVec3) -> DVec3 {
        self.t + self.q * (p * self.s)
    }
    /// `self` after `b`.
    pub fn after(&self, b: &Sim) -> Sim {
        Sim { t: self.apply(b.t), q: (self.q * b.q).normalize(), s: self.s * b.s }
    }
    pub fn inverse(&self) -> Sim {
        let qi = self.q.inverse();
        Sim { t: -(qi * self.t) / self.s, q: qi, s: 1.0 / self.s }
    }
    pub fn matrix(&self) -> DMat4 {
        DMat4::from_scale_rotation_translation(DVec3::splat(self.s), self.q, self.t)
    }
    /// A turn of `q` and a scale of `s` about `pivot`.
    pub fn about(pivot: DVec3, q: DQuat, s: f64) -> Sim {
        Sim { t: pivot - q * (pivot * s), q, s }
    }
}

/// A group: shapes put in a transform of their own (Maya), closed or open
/// (3ds Max). Closed, as it is made, a click on one of its shapes takes
/// them all; open, they are picked one by one. Its shapes keep their own
/// places in the document: moving, turning or scaling the group changes
/// them and its transform together.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Group {
    /// From the document's `next_id`, as a feature's: no feature has it.
    pub id: FeatureId,
    pub name: String,
    /// Its shapes (elements: their operations follow them).
    pub members: Vec<FeatureId>,
    /// Its pivot: where its gizmo sits, what its Position shows.
    pub origin: DVec3,
    pub rot: DQuat,
    #[serde(default = "group_scale")]
    pub scale: DVec3,
    #[serde(default)]
    pub open: bool,
    /// The group it is in (Maya's hierarchy: groups of groups), None at the
    /// top. Its shapes are all in that one's `members` too: `members` is
    /// every shape under a group, its subgroups' included.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub parent: Option<FeatureId>,
}

fn group_scale() -> DVec3 {
    DVec3::ONE
}

impl Group {
    /// Its frame: its own space to the world (no scale).
    pub fn matrix(&self) -> DMat4 {
        DMat4::from_rotation_translation(self.rot, self.origin)
    }
}

/// A material ball's look as the document has it.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct MaterialLook {
    pub material: u32,
    /// sRGB 0..1.
    pub color: [f32; 3],
    /// The highlights' strength, 0..1 (0.5: as the ball comes).
    pub specular: f32,
    /// 0 opaque .. 1 clear.
    pub transparency: f32,
    /// One of the document's own balls (past the six the app comes with):
    /// the ball it was copied from, whose metal and roughness it keeps.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub like: Option<u32>,
}

/// A reference image: a picture laid on a plane square to a world axis,
/// seen from that axis's + side (Front: from +Z, Right: from +X, Top: from
/// +Y), to model from.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct RefImage {
    /// From the document's `next_id`: no feature has it.
    pub id: FeatureId,
    pub name: String,
    /// Its file (.png, .jpg).
    pub path: String,
    /// The axis it is seen along: 0 Right (from +X), 1 Top (from +Y), 2
    /// Front (from +Z).
    pub axis: u8,
    /// Its middle (mm).
    pub centre: DVec3,
    /// Its width (mm); its height is `width × aspect`.
    pub width: f64,
    /// Its picture's height / width.
    pub aspect: f64,
    /// Turned in its plane (degrees, counter-clockwise as seen).
    #[serde(default, skip_serializing_if = "is_zero")]
    pub turn: f64,
    /// 0 to 1.
    pub opacity: f32,
    /// Drawn over the part (else hidden behind it where the part is in
    /// front).
    #[serde(default, skip_serializing_if = "is_false")]
    pub over: bool,
    /// Mirrored left to right.
    #[serde(default, skip_serializing_if = "is_false")]
    pub flip: bool,
    #[serde(default, skip_serializing_if = "is_false")]
    pub hidden: bool,
}

impl RefImage {
    /// Its right, up and normal (towards the eye that sees it), turned.
    pub fn frame(&self) -> (DVec3, DVec3, DVec3) {
        let (u, v, n) = match self.axis.min(2) {
            0 => (DVec3::NEG_Z, DVec3::Y, DVec3::X),
            1 => (DVec3::X, DVec3::NEG_Z, DVec3::Y),
            _ => (DVec3::X, DVec3::Y, DVec3::Z),
        };
        let (s, c) = self.turn.to_radians().sin_cos();
        (u * c + v * s, v * c - u * s, n)
    }
    /// Its corners: bottom left, bottom right, top right, top left (as
    /// seen; flipped, the picture's left is on the right).
    pub fn corners(&self) -> [DVec3; 4] {
        let (u, v, _) = self.frame();
        let (hu, hv) = (u * self.width * 0.5, v * self.width * self.aspect * 0.5);
        let c = self.centre;
        [c - hu - hv, c + hu - hv, c + hu + hv, c - hu + hv]
    }
    pub fn view_name(&self) -> &'static str {
        ["Right", "Top", "Front"][self.axis.min(2) as usize]
    }
}

/// The reference mesh: its file (.obj).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct RefMesh {
    pub path: String,
}

/// A face's own material.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Paint {
    pub tag: i64,
    pub material: u32,
}

impl Default for Doc {
    fn default() -> Self {
        Doc { version: VERSION, features: vec![], next_id: 1, paint: vec![], reference: None, looks: vec![], groups: vec![], objects: vec![], images: vec![] }
    }
}

impl Doc {
    pub fn feature(&self, id: FeatureId) -> Option<&Feature> {
        self.features.iter().find(|f| f.id == id)
    }
    pub fn feature_mut(&mut self, id: FeatureId) -> Option<&mut Feature> {
        self.features.iter_mut().find(|f| f.id == id)
    }
    pub fn index_of(&self, id: FeatureId) -> Option<usize> {
        self.features.iter().position(|f| f.id == id)
    }
    /// Adds a feature at the end, with a fresh id and a name like "Cube 2".
    pub fn add(&mut self, op: Op, prim: Prim, origin: DVec3, rot: DQuat) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name(prim.kind().label());
        self.features.push(Feature { id, name, op, prim, origin, rot, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// Adds a sculpted or polygonal mesh: its points in millimetres in the
    /// frame (`origin`, `rot`), standing anywhere; the feature's box is
    /// fitted to them (see `mesh.rs`).
    pub fn add_mesh(&mut self, kind: crate::mesh::MeshKind, pts: &[glam::Vec3], faces: Vec<Vec<u32>>, origin: DVec3, rot: DQuat, name: &str) -> FeatureId {
        let (unit, size, base) = crate::mesh::normalize(pts);
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name(name);
        let mesh = crate::mesh::MeshRef::new(crate::mesh::MeshData { kind, verts: unit, faces, smooth: false, angle: crate::mesh::DEFAULT_ANGLE, patch: None, sdf: None, ngon: None });
        let prim = Prim::Box { x: size.x as f64, y: size.y as f64, z: size.z as f64 };
        let origin = origin + rot * base.as_dvec3();
        self.features.push(Feature { id, name, op: Op::Add, prim, origin, rot, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: Some(mesh) });
        id
    }
    /// The document as the kernel needs it: without the meshes (it builds
    /// nothing from them, and they are big).
    pub fn for_kernel(&self) -> Doc {
        let mut d = Doc { version: self.version, features: Vec::with_capacity(self.features.len()), next_id: self.next_id, paint: self.paint.clone(), reference: self.reference.clone(), looks: self.looks.clone(), groups: self.groups.clone(), objects: self.objects.clone(), images: vec![] };
        d.features.extend(self.features.iter().filter(|f| !f.is_mesh()).cloned());
        // the Objects without the meshes (they are never in one, but a
        // file may say so)
        d.objects = self.objects.iter().cloned().map(|mut o| {
            o.members.retain(|id| d.features.iter().any(|f| f.id == *id));
            o
        }).filter(|o| !o.members.is_empty()).collect();
        d
    }
    /// Adds a fillet (or chamfer) of these edges at the end.
    pub fn add_round(&mut self, size: f64, chamfer: bool, edges: Vec<EdgeRef>) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let round = Round { size, chamfer, edges, blend: !chamfer, tension: 0.0, only: false, images: 0, size2: 0.0, from: None, flip: false };
        let name = self.fresh_name(round.label());
        let origin = round.edges.iter().map(|e| e.at).sum::<DVec3>() / round.edges.len().max(1) as f64;
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: Some(round), profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// Adds an inset or extrusion of a face at the end.
    pub fn add_push(&mut self, push: Push) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name(push.label());
        let origin = push.face.at;
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: Some(push), tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// Adds a move of a face, edge or vertex at the end.
    pub fn add_tweak(&mut self, tweak: Tweak) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name(tweak.label());
        let origin = tweak.at();
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: Some(tweak), cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// Adds a Mirror step at the end.
    pub fn add_mirror(&mut self, mirror: Mirror) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name("Mirror");
        let origin = mirror.normal() * mirror.offset;
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: Some(mirror), array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// Adds a Pattern / Array step at the end.
    pub fn add_array(&mut self, array: Array) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name("Array");
        let origin = array.sources.iter().filter_map(|s| self.feature(*s)).map(|f| f.centre()).next().unwrap_or(DVec3::ZERO);
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: Some(array), shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// Adds a Shell step at the end (`origin`: where its thickness handle
    /// starts, on the part).
    /// Adds a Bridge between two faces at the end; its id.
    /// Its two faces in two Objects: the second Object's shapes go into the
    /// first's (a bridge makes one solid, and booleans act only inside an
    /// Object).
    pub fn add_bridge(&mut self, faces: [FaceRef; 2]) -> FeatureId {
        if !self.objects.is_empty() {
            let refs: Vec<&Feature> = self.features.iter().collect();
            let part = self.partition(&refs);
            let of = |tag: i64| {
                let fid = (tag >> 16) as FeatureId;
                refs.iter().zip(&part).find(|(f, _)| f.id == fid).and_then(|(_, p)| p.flatten())
            };
            if let (Some(a), Some(b)) = (of(faces[0].tag), of(faces[1].tag)) {
                if a != b {
                    let ms = self.object(b).map(|o| o.members.clone()).unwrap_or_default();
                    self.move_to_object(&ms, Some(a));
                }
            }
        }
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name("Bridge");
        let origin = (faces[0].at + faces[1].at) * 0.5;
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: Some(Bridge { faces }), one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }

    pub fn add_shell(&mut self, shell: Shell, origin: DVec3) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name("Shell");
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: Some(shell), bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// A scale step on Object `o` (its shapes now), `m` in the world,
    /// scaled about `at`. Goes last in the history.
    pub fn add_stretch(&mut self, o: FeatureId, m: DMat4, at: DVec3) -> Option<FeatureId> {
        let shapes = self.object(o)?.members.clone();
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name("Scale");
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin: at, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: Some(Stretch { rows: mat_to_rows(m), shapes }), project: None, blend: 0.0, text: None, mesh: None });
        Some(id)
    }
    /// A Project curve step (plan point 54): `curve` projected along its
    /// normal onto the shapes `shapes` (its Object's), drawn on its faces
    /// or cut through (`cut`).
    pub fn add_project(&mut self, curve: FeatureId, cut: bool, shapes: Vec<FeatureId>) -> Option<FeatureId> {
        let c = self.feature(curve).filter(|c| c.is_path())?;
        let at = c.origin;
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name(if cut { "Project cut" } else { "Project" });
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin: at, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: None, sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: Some(Project { curve, cut, flip: false, shapes, images: vec![] }), blend: 0.0, text: None, mesh: None });
        Some(id)
    }
    /// The shape with its own symmetry (`sym`) that the Carve at `at` cuts
    /// (its pocket is made on both sides of it): of the visible added shapes
    /// whose box meets the Carve's, the last made before it, when it has
    /// one.
    pub fn sym_host(&self, at: usize) -> Option<&Feature> {
        let c = self.features.get(at).filter(|f| f.op == Op::Carve && f.is_solid() && f.sym.is_none())?;
        let (a, b) = c.bounds();
        self.features[..at]
            .iter()
            .rev()
            .find(|f| {
                f.op == Op::Add && f.is_solid() && !f.is_path() && f.visible && !f.suspended && {
                    let (lo, hi) = f.bounds();
                    a.cmple(hi + 0.01).all() && b.cmpge(lo - 0.01).all()
                }
            })
            .filter(|f| f.sym.is_some())
    }
    /// What the Array at `at` makes again at each copy's place, in history
    /// order: its shapes, then the operations made before it on them (or
    /// on those operations' faces): a fillet's or chamfer's edges that
    /// touch them (the others left out), an inset or extrude of one of
    /// their faces, a move or a Knife whose components all lie on them. A
    /// 2D boolean or a loft is left out (its curves are elsewhere).
    pub fn array_pattern(&self, at: usize) -> Vec<Feature> {
        let Some(a) = self.features.get(at).and_then(|f| f.array.as_ref()) else { return vec![] };
        let srcs: Vec<&Feature> = self.features[..at].iter().filter(|f| a.sources.contains(&f.id) && f.visible && !f.suspended && f.is_solid() && f.shape_bool.is_none() && f.loft.is_none()).collect();
        let mut ids: Vec<FeatureId> = srcs.iter().map(|f| f.id).collect();
        let mut out: Vec<Feature> = vec![];
        for f in &self.features[..at] {
            if !f.visible || f.suspended {
                continue;
            }
            if f.is_solid() {
                if ids.contains(&f.id) {
                    out.push(f.clone());
                }
                continue;
            }
            if let Some(g) = pattern_op(f, &ids, &srcs) {
                ids.push(f.id);
                out.push(g);
            }
        }
        out
    }
    /// An operation made after an Array on what it repeats (a click on a
    /// copy names the original's faces): moved just before the Array, its
    /// points brought back from the copy they were picked on to the
    /// original, so every copy takes it. Not one that names a step made
    /// after the Array. True when one moved.
    pub fn keep_arrays(&mut self) -> bool {
        let mut moved = false;
        for _ in 0..64 {
            let mut change: Option<(usize, usize, Feature)> = None;
            'arrays: for (a, fa) in self.features.iter().enumerate() {
                let Some(arr) = fa.array.as_ref().filter(|_| fa.visible && !fa.suspended) else { continue };
                let pat = self.array_pattern(a);
                let ids: Vec<FeatureId> = pat.iter().map(|f| f.id).collect();
                let srcs: Vec<&Feature> = pat.iter().filter(|f| f.is_solid()).collect();
                if srcs.is_empty() {
                    continue;
                }
                let before: Vec<FeatureId> = self.features[..a].iter().map(|f| f.id).collect();
                for (o, f) in self.features.iter().enumerate().skip(a + 1) {
                    if !f.visible || f.suspended || f.is_solid() || f.mirror.is_some() || f.array.is_some() || f.shell.is_some() || f.stretch.is_some() || f.project.is_some() {
                        continue;
                    }
                    let named = named_features(f);
                    if named.is_empty() || !named.iter().all(|n| before.contains(n)) || pattern_op(f, &ids, &srcs).is_none() {
                        continue;
                    }
                    // each point back to the original: of the copies' moves
                    // undone, the one that brings it nearest the shapes
                    let back = |p: DVec3| -> DMat4 {
                        let mut best = (srcs.iter().map(|s| s.box_distance(p)).fold(f64::MAX, f64::min), DMat4::IDENTITY);
                        for (_, m) in arr.copies() {
                            let inv = m.inverse();
                            let q = inv.transform_point3(p);
                            let d = srcs.iter().map(|s| s.box_distance(q)).fold(f64::MAX, f64::min);
                            if d < best.0 - 1e-6 {
                                best = (d, inv);
                            }
                        }
                        best.1
                    };
                    let mut g = f.clone();
                    if let Some(r) = g.round.as_mut() {
                        for e in r.edges.iter_mut().filter(|e| e.faces.iter().any(|t| tag_in(*t, &ids))) {
                            e.at = back(e.at).transform_point3(e.at);
                        }
                        r.from = r.from.map(|p| back(p).transform_point3(p));
                    } else {
                        let p = g.push.as_ref().map(|p| p.face.at).or(g.tweak.as_ref().map(|t| t.at())).or(g.cut.as_ref().and_then(|k| k.pts.first().map(|p| p.at).or(k.remove_faces.first().map(|r| r.at)).or(k.remove_edges.first().map(|e| e.at)).or(k.fill.first().map(|e| e.at))));
                        if let Some(p) = p {
                            let m = back(p);
                            g = g.carried_by(&|q| m.transform_point3(q));
                        }
                    }
                    change = Some((o, a, g));
                    break 'arrays;
                }
            }
            let Some((o, a, g)) = change else { break };
            self.features.remove(o);
            self.features.insert(a, g);
            moved = true;
        }
        moved
    }
    /// Adds a Knife step (its first point) at the end.
    pub fn add_knife(&mut self, cut: Knife, name: &str) -> FeatureId {
        let id = self.next_id;
        self.next_id += 1;
        let name = self.fresh_name(name);
        let origin = cut.pts.first().map(|p| p.at).or(cut.remove_faces.first().map(|r| r.at)).or(cut.remove_edges.first().map(|e| e.at)).or(cut.fill.first().map(|e| e.at)).unwrap_or(DVec3::ZERO);
        self.features.push(Feature { id, name, op: Op::Add, prim: Prim::Box { x: 0.0, y: 0.0, z: 0.0 }, origin, rot: DQuat::IDENTITY, visible: true, material: 0, round: None, profile: None, push: None, tweak: None, cut: Some(cut), sheet: None, curve: None, shape_bool: None, suspended: false, fill: false, revolve: None, loft: None, form: None, mirror: None, array: None, shell: None, bridge: None, one_side: false, frozen: None, bake: vec![], sym: None, cable: None, stretch: None, project: None, blend: 0.0, text: None, mesh: None });
        id
    }
    /// The curves' outlines made again from their settings and boxes (a
    /// circle stretched becomes an ellipse). True when one changed.
    pub fn regen_curves(&mut self) -> bool {
        let mut changed = false;
        for f in self.features.iter_mut() {
            // a text: its width from its height and its letters, its
            // outline (cage, picking) the plain box
            if let (Some(t), Prim::Profile { x, y, z }) = (&f.text, f.prim) {
                let w = (z * crate::text::layout(t).map(|l| l.aspect()).unwrap_or(1.0)).max(0.01);
                let pr = Profile::rect();
                if (w - x).abs() > 1e-9 * w.max(1.0) || f.profile.as_ref() != Some(&pr) {
                    f.prim = Prim::Profile { x: w, y, z };
                    f.profile = Some(pr);
                    changed = true;
                }
                continue;
            }
            // flat, or extruded (step 3: a Profile of its height)
            let (x, z) = match f.prim {
                Prim::Path { x, z } | Prim::Profile { x, z, .. } => (x, z),
                _ => continue,
            };
            let Some(c) = f.curve.as_mut() else { continue };
            if c.kind == CurveKind::Circle && (x - z).abs() > 1e-9 * x.abs().max(z.abs()).max(1.0) {
                c.kind = CurveKind::Ellipse;
                changed = true;
            }
            let pr = c.profile(x, z);
            if f.profile.as_ref() != Some(&pr) {
                f.profile = Some(pr);
                changed = true;
            }
        }
        // a 2D boolean's frame is its first operand's, its box all of its
        // operands' (its operands come before it; twice for one of another);
        // a loft's likewise, its middle half-way up its curves
        for _ in 0..2 {
            for k in 0..self.features.len() {
                let loft = self.features[k].loft.is_some();
                let list = match (&self.features[k].shape_bool, &self.features[k].loft) {
                    (Some(b), _) => b.operands.clone(),
                    (_, Some(l)) => l.curves(),
                    _ => continue,
                };
                let ops: Vec<&Feature> = list.iter().filter_map(|id| self.feature(*id)).collect();
                let Some(first) = ops.first() else { continue };
                // extruded down: turned over round its own Z (its curves
                // stay where they are)
                let flip = self.features[k].axis().dot(first.axis()) < 0.0;
                let rot = if flip { first.rot * DQuat::from_rotation_z(std::f64::consts::PI) } else { first.rot };
                let inv = first.matrix().inverse();
                let (mut lo, mut hi) = (DVec3::splat(f64::MAX), DVec3::splat(f64::MIN));
                for g in &ops {
                    for c in g.corners() {
                        let q = inv.transform_point3(c);
                        lo = lo.min(q);
                        hi = hi.max(q);
                    }
                }
                let mid = first.matrix().transform_point3(DVec3::new((lo.x + hi.x) * 0.5, if loft { (lo.y + hi.y) * 0.5 } else { 0.0 }, (lo.z + hi.z) * 0.5));
                let (bx, bz) = ((hi.x - lo.x).max(0.01), (hi.z - lo.z).max(0.01));
                let prim = match self.features[k].prim {
                    Prim::Profile { y, .. } => Prim::Profile { x: bx, y, z: bz },
                    _ => Prim::Path { x: bx, z: bz },
                };
                let f = &mut self.features[k];
                if f.rot != rot || f.origin.distance(mid) > 1e-9 || f.prim != prim {
                    f.rot = rot;
                    f.origin = mid;
                    f.prim = prim;
                    changed = true;
                }
            }
        }
        changed
    }
    /// The 2D boolean that takes this curve in (the first, when several).
    pub fn boolean_of(&self, id: FeatureId) -> Option<FeatureId> {
        self.features.iter().find(|f| f.shape_bool.as_ref().map(|b| b.operands.contains(&id)).unwrap_or(false)).map(|f| f.id)
    }
    /// A closed curve, or a 2D boolean: what a 2D boolean can take in.
    pub fn is_closed_curve(&self, id: FeatureId) -> bool {
        self.feature(id).map(|f| f.is_path() && (f.shape_bool.is_some() || f.profile.as_ref().map(|p| !p.open && p.points.len() >= 3).unwrap_or(false))).unwrap_or(false)
    }
    /// What the kernel makes of it: nothing (a path), a solid in the chain
    /// (primitives, steps, a curve turned closed, a loft of closed curves),
    /// or a sheet beside the part (a surface, a curve filled, a curve
    /// turned open, a loft of open curves).
    pub fn makes(&self, f: &Feature) -> Makes {
        if f.array.is_some() || f.is_mesh() {
            return Makes::Nothing;
        }
        if f.sheet.is_some() {
            return Makes::Sheet;
        }
        if let Some(l) = &f.loft {
            let closed = l.sections.len() >= l.least() && l.sections.iter().all(|s| self.is_closed_curve(*s));
            return if closed { Makes::Solid } else { Makes::Sheet };
        }
        if f.is_path() {
            if f.revolve.is_some() {
                return if self.is_closed_curve(f.id) || f.revolve_closes() { Makes::Solid } else { Makes::Sheet };
            }
            return if f.fill { Makes::Sheet } else { Makes::Nothing };
        }
        Makes::Solid
    }
    /// The loft that takes this curve in (the first, when several).
    pub fn loft_of(&self, id: FeatureId) -> Option<FeatureId> {
        self.features.iter().find(|f| f.loft.as_ref().map(|l| l.curves().contains(&id)).unwrap_or(false)).map(|f| f.id)
    }
    /// "Cube", then "Cube 2", "Cube 3"…
    pub fn fresh_name(&self, base: &str) -> String {
        if !self.features.iter().any(|f| f.name == base) {
            return base.to_string();
        }
        (2..).map(|i| format!("{base} {i}")).find(|n| !self.features.iter().any(|f| &f.name == n)).unwrap()
    }
    /// The operations left by shapes that are gone: each names faces, and
    /// every feature it names is no longer in the document (or is one of
    /// these). A shape deleted takes its operations with it since 20 nov.;
    /// a document from before keeps them, failing at every build ("its
    /// face is gone").
    pub fn orphans(&self) -> Vec<FeatureId> {
        let mut dead: Vec<FeatureId> = vec![];
        loop {
            let more: Vec<FeatureId> = self
                .features
                .iter()
                .filter(|f| !dead.contains(&f.id) && !f.is_solid() && f.mirror.is_none() && f.array.is_none() && f.shell.is_none())
                .filter(|f| {
                    let named = named_features(f);
                    !named.is_empty() && named.iter().all(|n| dead.contains(n) || self.feature(*n).is_none())
                })
                .map(|f| f.id)
                .collect();
            if more.is_empty() {
                return dead;
            }
            dead.extend(more);
        }
    }
    /// Takes these features out. A 2D boolean takes its operands with it
    /// (those no other boolean left takes in); an operand taken out leaves
    /// its boolean's list, a boolean left with none goes too.
    pub fn remove(&mut self, ids: &[FeatureId]) {
        let mut out: Vec<FeatureId> = ids.to_vec();
        // (a loft keeps its curves: they are the user's)
        let booleans: Vec<FeatureId> = ids.iter().copied().filter(|id| self.feature(*id).map(|f| f.loft.is_none()).unwrap_or(false)).collect();
        for id in self.with_operands(&booleans) {
            let others = self.features.iter().any(|f| !out.contains(&f.id) && f.shape_bool.as_ref().map(|b| b.operands.contains(&id)).unwrap_or(false));
            if !others && !out.contains(&id) {
                out.push(id);
            }
        }
        self.features.retain(|f| !out.contains(&f.id));
        loop {
            for f in self.features.iter_mut() {
                if let Some(b) = f.shape_bool.as_mut() {
                    b.operands.retain(|o| !out.contains(o));
                }
                if let Some(l) = f.loft.as_mut() {
                    l.sections.retain(|o| !out.contains(o));
                    if l.path.is_some_and(|o| out.contains(&o)) {
                        l.path = None;
                    }
                }
                if let Some(a) = f.array.as_mut() {
                    a.sources.retain(|o| !out.contains(o));
                }
            }
            // (a projection goes with its curve)
            let empty: Vec<FeatureId> = self.features.iter().filter(|f| f.shape_bool.as_ref().map(|b| b.operands.is_empty()).unwrap_or(false) || f.loft.as_ref().map(|l| l.sections.len() < l.least()).unwrap_or(false) || f.array.as_ref().map(|a| a.sources.is_empty()).unwrap_or(false) || f.project.as_ref().is_some_and(|p| out.contains(&p.curve))).map(|f| f.id).collect();
            if empty.is_empty() {
                break;
            }
            out.extend(empty.iter().copied());
            self.features.retain(|f| !empty.contains(&f.id));
        }
        self.clean_groups();
    }
    pub fn group(&self, id: FeatureId) -> Option<&Group> {
        self.groups.iter().find(|g| g.id == id)
    }
    pub fn group_mut(&mut self, id: FeatureId) -> Option<&mut Group> {
        self.groups.iter_mut().find(|g| g.id == id)
    }
    /// The group a shape is in: the outermost one (a group at the top holds
    /// every shape of its subgroups).
    pub fn group_of(&self, member: FeatureId) -> Option<&Group> {
        self.groups.iter().find(|g| g.parent.is_none() && g.members.contains(&member)).or_else(|| self.groups.iter().find(|g| g.members.contains(&member)))
    }
    /// The innermost group a shape is in.
    pub fn inner_group_of(&self, member: FeatureId) -> Option<&Group> {
        self.group_chain(member).into_iter().last()
    }
    /// The groups a shape is in, the outermost first.
    pub fn group_chain(&self, member: FeatureId) -> Vec<&Group> {
        let mut gs: Vec<&Group> = self.groups.iter().filter(|g| g.members.contains(&member)).collect();
        gs.sort_by_key(|g| self.group_depth(g.id));
        gs
    }
    /// How many groups a group is in (0 at the top).
    pub fn group_depth(&self, id: FeatureId) -> usize {
        let mut n = 0;
        let mut at = self.group(id).and_then(|g| g.parent);
        while let Some(p) = at {
            n += 1;
            if n > self.groups.len() {
                break;
            }
            at = self.group(p).and_then(|g| g.parent);
        }
        n
    }
    /// The groups a group is in, its parent first.
    pub fn group_ancestors(&self, id: FeatureId) -> Vec<FeatureId> {
        let mut out = vec![];
        let mut at = self.group(id).and_then(|g| g.parent);
        while let Some(p) = at {
            if out.contains(&p) || out.len() > self.groups.len() {
                break;
            }
            out.push(p);
            at = self.group(p).and_then(|g| g.parent);
        }
        out
    }
    /// The groups right inside a group (None: those at the top), in the
    /// document's order.
    pub fn child_groups(&self, id: Option<FeatureId>) -> Vec<&Group> {
        self.groups.iter().filter(|g| g.parent == id).collect()
    }
    /// The shapes gone leave their groups; a group left with none goes, its
    /// subgroups then in the group it was in.
    pub fn clean_groups(&mut self) {
        if self.groups.is_empty() {
            return;
        }
        let ids: Vec<FeatureId> = self.features.iter().map(|f| f.id).collect();
        for g in self.groups.iter_mut() {
            g.members.retain(|m| ids.contains(m));
        }
        loop {
            let Some(gone) = self.groups.iter().position(|g| g.members.is_empty()) else { break };
            let g = self.groups.remove(gone);
            for c in self.groups.iter_mut().filter(|c| c.parent == Some(g.id)) {
                c.parent = g.parent;
            }
        }
        // a parent that is no longer there (an older file, a group taken
        // away by hand): its subgroups at the top
        let gids: Vec<FeatureId> = self.groups.iter().map(|g| g.id).collect();
        for g in self.groups.iter_mut() {
            if g.parent.is_some_and(|p| p == g.id || !gids.contains(&p)) {
                g.parent = None;
            }
        }
    }
    /// The box round a group's shapes in its own frame (lo, hi), from the
    /// shapes' own boxes.
    pub fn group_box(&self, g: &Group) -> Option<(DVec3, DVec3)> {
        let inv = g.matrix().inverse();
        g.members.iter().filter_map(|m| self.feature(*m)).flat_map(|f| f.corners()).map(|c| inv.transform_point3(c)).fold(None, |b: Option<(DVec3, DVec3)>, p| Some(b.map_or((p, p), |(lo, hi)| (lo.min(p), hi.max(p)))))
    }
    /// These shapes made a group, closed, its pivot at the middle of their
    /// box, square to the world (Maya's Ctrl + G). Groups nest: a group
    /// whose shapes are all among these goes inside the new one (when the
    /// group it was in is not wholly among them too: that one does), the
    /// smallest group holding more than these is the new one's parent, and
    /// a group holding some of these and not all lets them go. None when no
    /// shape of these is in the document.
    pub fn add_group(&mut self, members: &[FeatureId]) -> Option<FeatureId> {
        let mut ms: Vec<FeatureId> = vec![];
        for m in members {
            if self.feature(*m).is_some_and(|f| f.is_solid()) && !ms.contains(m) {
                ms.push(*m);
            }
        }
        if ms.is_empty() {
            return None;
        }
        let (lo, hi) = ms.iter().filter_map(|m| self.feature(*m)).map(|f| f.bounds()).reduce(|a, b| (a.0.min(b.0), a.1.max(b.1)))?;
        let inside = |g: &Group| g.members.iter().all(|m| ms.contains(m));
        let holds = |g: &Group| ms.iter().all(|m| g.members.contains(m)) && g.members.len() > ms.len();
        // the new group's parent: the smallest holding more than these
        let parent = self.groups.iter().filter(|g| holds(g)).min_by_key(|g| (g.members.len(), usize::MAX - self.group_depth(g.id))).map(|g| g.id);
        let id = self.next_id;
        self.next_id += 1;
        let within: Vec<FeatureId> = self.groups.iter().filter(|g| inside(g)).map(|g| g.id).collect();
        let snap = self.groups.clone();
        for g in self.groups.iter_mut() {
            if within.contains(&g.id) {
                // the outermost of those inside goes in the new one
                if !g.parent.is_some_and(|p| within.contains(&p)) {
                    g.parent = Some(id);
                }
            } else if !snap.iter().find(|x| x.id == g.id).is_some_and(holds) {
                // some of these only: they leave it
                g.members.retain(|m| !ms.contains(m));
            }
        }
        let name = self.fresh_group_name();
        self.groups.push(Group { id, name, members: ms, origin: (lo + hi) * 0.5, rot: DQuat::IDENTITY, scale: DVec3::ONE, open: false, parent });
        self.clean_groups();
        Some(id)
    }
    /// "Group", "Group 2"…: the first no group has.
    pub fn fresh_group_name(&self) -> String {
        (1..).map(|i| if i == 1 { "Group".to_string() } else { format!("Group {i}") }).find(|n| !self.groups.iter().any(|g| &g.name == n)).unwrap()
    }
    /// Takes a group away; its shapes stay where they are (and in the group
    /// it was in), its subgroups go into that one. Returns its shapes.
    pub fn ungroup(&mut self, id: FeatureId) -> Vec<FeatureId> {
        let Some(g) = self.group(id).cloned() else { return vec![] };
        self.groups.retain(|x| x.id != id);
        for c in self.groups.iter_mut().filter(|c| c.parent == Some(id)) {
            c.parent = g.parent;
        }
        g.members
    }
    // ------------------------------------------------------------ objects

    /// A shape an Object holds: a solid of the chain (a primitive, a sketch,
    /// a curve extruded or turned, a loft, a form, a frozen solid).
    pub fn is_member(&self, f: &Feature) -> bool {
        f.is_solid() && self.makes(f) == Makes::Solid
    }
    pub fn object(&self, id: FeatureId) -> Option<&Object> {
        self.objects.iter().find(|o| o.id == id)
    }
    pub fn object_mut(&mut self, id: FeatureId) -> Option<&mut Object> {
        self.objects.iter_mut().find(|o| o.id == id)
    }
    /// The Object a shape is in.
    pub fn object_of(&self, shape: FeatureId) -> Option<FeatureId> {
        self.objects.iter().find(|o| o.members.contains(&shape)).map(|o| o.id)
    }
    /// "Cube", "Cube 2"…: the first no Object has.
    pub fn fresh_object_name(&self, base: &str) -> String {
        (1..).map(|i| if i == 1 { base.to_string() } else { format!("{base} {i}") }).find(|n| !self.objects.iter().any(|o| &o.name == n)).unwrap()
    }
    /// For each of `feats` (in the order they are built), the Object it is
    /// built in: a shape its own, an operation that of the first feature it
    /// names (an Array the first shape it repeats, a move of vertices the
    /// shape whose box holds one of them), else of the shape added last
    /// before it. `None` for a Mirror (every Object's); `Some(None)` for a
    /// feature in no Object. A copy (the same id) goes with the first.
    pub fn partition(&self, feats: &[&Feature]) -> Vec<Option<Option<FeatureId>>> {
        let mut of: std::collections::HashMap<FeatureId, Option<FeatureId>> = std::collections::HashMap::new();
        let mut last: Option<FeatureId> = None;
        let mut seen: Vec<((DVec3, DVec3), Option<FeatureId>)> = vec![];
        feats
            .iter()
            .map(|f| {
                if f.mirror.is_some() {
                    return None;
                }
                if let Some(&o) = of.get(&f.id) {
                    return Some(o);
                }
                let o = if f.is_solid() {
                    self.object_of(f.id)
                } else if let Some(a) = &f.array {
                    a.sources.iter().find_map(|s| of.get(s).copied()).unwrap_or(last)
                } else {
                    let named = named_features(f);
                    let by_name = named.iter().find_map(|id| of.get(id).copied());
                    let by_vertex = || {
                        let pts: Vec<DVec3> = f.tweak.iter().flat_map(|t| t.comps()).filter_map(|c| if let Comp::Vertex(p) = c { Some(*p) } else { None }).collect();
                        pts.iter().find_map(|p| seen.iter().rev().find(|(b, _)| p.cmpge(b.0 - 1.0).all() && p.cmple(b.1 + 1.0).all()).map(|(_, o)| *o))
                    };
                    by_name.or_else(by_vertex).unwrap_or(last)
                };
                of.insert(f.id, o);
                if f.is_solid() {
                    seen.push((f.bounds(), o));
                    if f.op == Op::Add {
                        last = o;
                    }
                }
                Some(o)
            })
            .collect()
    }
    /// The shapes each operation acts on, through the operations it names.
    fn shapes_named(&self) -> std::collections::HashMap<FeatureId, Vec<FeatureId>> {
        let mut map: std::collections::HashMap<FeatureId, Vec<FeatureId>> = std::collections::HashMap::new();
        for f in &self.features {
            if f.is_solid() {
                map.insert(f.id, vec![f.id]);
                continue;
            }
            let mut v: Vec<FeatureId> = vec![];
            let named = if let Some(a) = &f.array { a.sources.clone() } else { named_features(f) };
            for id in named {
                for s in map.get(&id).cloned().unwrap_or_default() {
                    if !v.contains(&s) {
                        v.push(s);
                    }
                }
            }
            map.insert(f.id, v);
        }
        map
    }
    /// Every shape in exactly one Object: shapes gone or no longer shapes
    /// leave theirs, an Object left empty goes; a shape in none joins the
    /// Object of the shapes its box comes within 1 mm of, or that an
    /// operation joins it to (`prefer` first, else the first such Object),
    /// else a new Object with those in none it touches. An older document
    /// is so split as its parts are built apart (the same part). Returns
    /// whether anything changed.
    pub fn settle_objects(&mut self, prefer: Option<FeatureId>) -> bool {
        let migrated = self.objects.iter().any(|o| o.stretch.is_some()) && self.migrate_stretches();
        let before = self.objects.clone();
        let members: Vec<FeatureId> = self.features.iter().filter(|f| self.is_member(f)).map(|f| f.id).collect();
        let mut taken: Vec<FeatureId> = vec![];
        for o in self.objects.iter_mut() {
            o.members.retain(|m| members.contains(m) && !taken.contains(m));
            taken.extend(o.members.iter().copied());
        }
        self.objects.retain(|o| !o.members.is_empty());
        // a cable is an Object of its own (it lies on the part, never fused
        // with it)
        let cables: Vec<(FeatureId, String)> = self.features.iter().filter(|f| f.cable.is_some() && members.contains(&f.id) && !taken.contains(&f.id)).map(|f| (f.id, f.name.clone())).collect();
        for (c, name) in cables {
            let id = self.next_id;
            self.next_id += 1;
            let name = self.fresh_object_name(&name);
            self.objects.push(Object::new(id, name, vec![c]));
            taken.push(c);
        }
        let free: Vec<FeatureId> = members.iter().copied().filter(|m| !taken.contains(m)).collect();
        if !free.is_empty() {
            let n = free.len();
            let all_boxes: std::collections::HashMap<FeatureId, (DVec3, DVec3)> = self.features.iter().filter(|f| members.contains(&f.id)).map(|f| (f.id, f.bounds())).collect();
            let bx = |id: FeatureId| all_boxes.get(&id).copied().unwrap_or((DVec3::ZERO, DVec3::ZERO));
            let near = |a: (DVec3, DVec3), b: (DVec3, DVec3)| (a.0 - 1.0).cmple(b.1).all() && (b.0 - 1.0).cmple(a.1).all();
            let named = self.shapes_named();
            let mut parent: Vec<usize> = (0..n).collect();
            fn find(p: &mut Vec<usize>, i: usize) -> usize {
                let mut i = i;
                while p[i] != i {
                    p[i] = p[p[i]];
                    i = p[i];
                }
                i
            }
            let boxes: Vec<(DVec3, DVec3)> = free.iter().map(|id| bx(*id)).collect();
            for i in 0..n {
                for j in i + 1..n {
                    if near(boxes[i], boxes[j]) {
                        let (a, b) = (find(&mut parent, i), find(&mut parent, j));
                        parent[a] = b;
                    }
                }
            }
            // an operation on shapes in none and in Objects
            let mut links: Vec<(usize, FeatureId)> = vec![];
            for f in self.features.iter().filter(|f| !f.is_solid() && f.mirror.is_none()) {
                let shapes = named.get(&f.id).cloned().unwrap_or_default();
                let fi: Vec<usize> = shapes.iter().filter_map(|s| free.iter().position(|x| x == s)).collect();
                for w in fi.windows(2) {
                    let (a, b) = (find(&mut parent, w[0]), find(&mut parent, w[1]));
                    parent[a] = b;
                }
                if let Some(&i) = fi.first() {
                    for s in &shapes {
                        if let Some(o) = self.object_of(*s) {
                            links.push((i, o));
                        }
                    }
                }
            }
            let root: Vec<usize> = (0..n).map(|i| find(&mut parent, i)).collect();
            let mut groups: Vec<Vec<usize>> = vec![];
            let mut roots: Vec<usize> = vec![];
            for i in 0..n {
                let r = root[i];
                match roots.iter().position(|x| *x == r) {
                    Some(k) => groups[k].push(i),
                    None => {
                        roots.push(r);
                        groups.push(vec![i]);
                    }
                }
            }
            for g in groups {
                let mut touched: Vec<FeatureId> = vec![];
                for o in &self.objects {
                    // a cable's Object takes nothing else
                    if o.members.iter().all(|m| self.feature(*m).is_some_and(|f| f.cable.is_some())) {
                        continue;
                    }
                    let hit = o.members.iter().any(|m| g.iter().any(|&i| near(bx(*m), boxes[i]))) || links.iter().any(|(i, lo)| *lo == o.id && root[*i] == root[g[0]]);
                    if hit {
                        touched.push(o.id);
                    }
                }
                let ids: Vec<FeatureId> = g.iter().map(|&i| free[i]).collect();
                // a Sub or an Intersect touching nothing yet waits (it
                // would cut nothing in an Object of its own)
                if touched.is_empty() && !ids.iter().any(|id| self.feature(*id).is_some_and(|f| f.op == Op::Add)) {
                    continue;
                }
                let target = prefer.filter(|p| touched.contains(p)).or_else(|| touched.first().copied());
                match target.and_then(|t| self.object_mut(t)) {
                    Some(o) => o.members.extend(ids),
                    None => {
                        // named after its first shape added (else its first)
                        let first = ids.iter().filter_map(|id| self.feature(*id)).find(|f| f.op == Op::Add).or_else(|| self.feature(ids[0])).map(|f| f.name.clone()).unwrap_or_else(|| "Object".into());
                        let id = self.next_id;
                        self.next_id += 1;
                        let name = self.fresh_object_name(&first);
                        self.objects.push(Object::new(id, name, ids));
                    }
                }
            }
        }
        migrated || self.objects != before
    }
    /// These shapes put in Object `to` (None: a new one, named after the
    /// first of them), out of their own. Returns the Object.
    pub fn move_to_object(&mut self, shapes: &[FeatureId], to: Option<FeatureId>) -> Option<FeatureId> {
        // (the others in an Object first, or they would follow it)
        self.settle_objects(None);
        let ms: Vec<FeatureId> = shapes.iter().copied().filter(|id| self.feature(*id).is_some_and(|f| self.is_member(f))).collect();
        if ms.is_empty() {
            return None;
        }
        for o in self.objects.iter_mut() {
            o.members.retain(|m| !ms.contains(m));
        }
        let id = match to.filter(|t| self.object(*t).is_some()) {
            Some(t) => {
                self.object_mut(t).unwrap().members.extend(ms.iter().copied());
                t
            }
            None => {
                let id = self.next_id;
                self.next_id += 1;
                let base = self.feature(ms[0]).map(|f| f.name.clone()).unwrap_or_else(|| "Object".into());
                let name = self.fresh_object_name(&base);
                self.objects.push(Object::new(id, name, ms));
                id
            }
        };
        self.objects.retain(|o| !o.members.is_empty());
        Some(id)
    }
    /// The shapes of the Objects these shapes are in (a shape in none: itself).
    /// The features of each Object (its shapes and their operations, by
    /// `partition`; a Mirror is no Object's).
    pub fn object_features(&self, o: FeatureId) -> Vec<FeatureId> {
        let refs: Vec<&Feature> = self.features.iter().collect();
        let part = self.partition(&refs);
        refs.iter().zip(&part).filter(|(_, p)| **p == Some(Some(o))).map(|(f, _)| f.id).collect()
    }

    /// Freeze Transform (Maya's): an Object's scale steps put into its
    /// features (each into those made before it), so it is built of
    /// shapes of its own kind again. Its shapes must take each exactly
    /// (`Feature::absorbs`: else refused with the shape's name), its
    /// operations' points and moves go with it, their sizes stay as they
    /// are (a fillet is round again at its size; `depth` gives an
    /// extrusion's growth along its normal under a step's map, from the
    /// app, which knows the faces). Its frame becomes the identity (its
    /// features are kept where it puts them already).
    pub fn freeze_object(&mut self, o: FeatureId, depth: &dyn Fn(&Feature, DMat4) -> f64) -> Result<(), String> {
        self.object(o).ok_or("no such Object")?;
        let ids = self.object_features(o);
        let mut fs: Vec<Feature> = ids.iter().filter_map(|id| self.feature(*id).cloned()).collect();
        if !fs.iter().any(|f| f.stretch.is_some()) {
            return Ok(());
        }
        for f in &fs {
            if f.mirror.is_some() || f.array.is_some() || f.sym.is_some() {
                return Err(format!("{} cannot be frozen with it yet: Delete History keeps the look", f.name));
            }
        }
        let mut i = 0;
        while i < fs.len() {
            let Some(st) = fs[i].stretch.clone() else {
                i += 1;
                continue;
            };
            if !fs[i].visible || fs[i].suspended {
                i += 1;
                continue;
            }
            let s = st.matrix();
            for f in &fs[..i] {
                if f.is_solid() && !f.absorbs(s) {
                    let why = match f.prim {
                        _ if f.frozen.is_some() => "is one solid already",
                        Prim::Cylinder { .. } | Prim::Cone { .. } => "would no longer be round (scaled across its axis)",
                        Prim::Sphere { .. } | Prim::Capsule { .. } | Prim::Torus { .. } => "would no longer be round",
                        _ => "is turned across the scale, or has rounded corners",
                    };
                    return Err(format!("{} {why}: Delete History (Alt+Shift+D) keeps the look", f.name));
                }
            }
            for j in 0..i {
                let k = depth(&fs[j], s);
                let mut f = fs[j].affine_by(s);
                if let Some(p) = f.push.as_mut() {
                    p.depth *= k;
                }
                fs[j] = f;
            }
            fs.remove(i);
        }
        let kept: Vec<FeatureId> = fs.iter().map(|f| f.id).collect();
        self.features.retain(|f| !ids.contains(&f.id) || kept.contains(&f.id));
        for f in fs {
            if let Some(g) = self.feature_mut(f.id) {
                *g = f;
            }
        }
        let ob = self.object_mut(o).unwrap();
        ob.stretch = None;
        ob.stretched.clear();
        ob.frame = Sim::default();
        Ok(())
    }

    /// An older document's Object stretch (24 nov., 10 h to 13 h: applied
    /// to the whole Object's result, also to what was made after it) made a
    /// scale step after the Object's last feature: the same part.
    pub fn migrate_stretches(&mut self) -> bool {
        let olds: Vec<(FeatureId, [[f64; 4]; 3])> = self.objects.iter().filter_map(|o| Some((o.id, o.stretch?))).collect();
        for (o, rows) in &olds {
            let ids = self.object_features(*o);
            let at = self.features.iter().rposition(|f| ids.contains(&f.id)).map_or(self.features.len(), |i| i + 1);
            let m = rows_to_mat(*rows);
            let c = self.object(*o).and_then(|ob| ob.members.first()).and_then(|m| self.feature(*m)).map(|f| f.centre()).unwrap_or(DVec3::ZERO);
            if let Some(id) = self.add_stretch(*o, m, m.transform_point3(c)) {
                let f = self.features.pop().unwrap();
                let _ = id;
                self.features.insert(at.min(self.features.len()), f);
            }
            if let Some(ob) = self.object_mut(*o) {
                ob.stretch = None;
                ob.stretched.clear();
            }
        }
        // a list left from before
        for ob in self.objects.iter_mut() {
            ob.stretched.clear();
        }
        !olds.is_empty()
    }

    /// The scale steps made after this feature in its Object, composed
    /// (the last one's on the left): where the eye sees what it keeps.
    /// None when there is none.
    pub fn seen_map(&self, id: FeatureId) -> Option<DMat4> {
        if !self.features.iter().any(|f| f.stretch.is_some()) {
            return None;
        }
        let refs: Vec<&Feature> = self.features.iter().collect();
        let part = self.partition(&refs);
        let i = self.features.iter().position(|f| f.id == id)?;
        let o = part[i]?;
        let mut m = DMat4::IDENTITY;
        let mut any = false;
        for j in i + 1..self.features.len() {
            let g = &self.features[j];
            if part[j] == Some(o) && g.visible && !g.suspended {
                if let Some(st) = &g.stretch {
                    m = st.matrix() * m;
                    any = true;
                }
            }
        }
        any.then_some(m)
    }

    /// An Object's last feature when it is a scale step (what the Scale
    /// tool goes on with: a scale again just after one).
    pub fn last_stretch(&self, o: FeatureId) -> Option<FeatureId> {
        let ids = self.object_features(o);
        let last = self.features.iter().rev().find(|f| ids.contains(&f.id))?;
        last.stretch.as_ref().map(|_| last.id)
    }
    /// Whether an Object has scale steps.
    pub fn is_stretched(&self, o: FeatureId) -> bool {
        self.features.iter().any(|f| f.stretch.as_ref().is_some_and(|s| s.shapes.iter().any(|m| self.object_of(*m) == Some(o))))
    }

    pub fn whole_objects(&self, ids: &[FeatureId]) -> Vec<FeatureId> {
        let mut out: Vec<FeatureId> = vec![];
        for id in ids {
            match self.object_of(*id).and_then(|o| self.object(o)) {
                Some(o) => out.extend(o.members.iter().copied()),
                None => out.push(*id),
            }
        }
        let mut seen = std::collections::HashSet::new();
        out.retain(|x| seen.insert(*x));
        out
    }

    /// Copies of the shapes (after the last feature), with fresh ids; returns
    /// the new ids. Fillets and chamfers are not copied (their edges belong
    /// to the original).
    pub fn duplicate(&mut self, ids: &[FeatureId], offset: DVec3) -> Vec<FeatureId> {
        // a 2D boolean takes its operands with it
        let all = self.with_operands(ids);
        let src: Vec<Feature> = self.features.iter().filter(|f| all.contains(&f.id) && f.is_solid()).cloned().collect();
        let mut out = vec![];
        let mut map = std::collections::HashMap::new();
        for mut f in src {
            let old = f.id;
            f.id = self.next_id;
            self.next_id += 1;
            map.insert(old, f.id);
            f.name = self.fresh_name(f.kind_label());
            f.origin += offset;
            if ids.contains(&old) {
                out.push(f.id);
            }
            self.features.push(f);
        }
        for f in self.features.iter_mut().filter(|f| map.values().any(|v| *v == f.id)) {
            if let Some(b) = f.shape_bool.as_mut() {
                for o in b.operands.iter_mut() {
                    if let Some(n) = map.get(o) {
                        *o = *n;
                    }
                }
            }
            if let Some(l) = f.loft.as_mut() {
                for o in l.sections.iter_mut().chain(l.path.as_mut()) {
                    if let Some(n) = map.get(o) {
                        *o = *n;
                    }
                }
            }
        }
        out
    }
    /// The features with the operands of the 2D booleans among them (and
    /// theirs), each once.
    pub fn with_operands(&self, ids: &[FeatureId]) -> Vec<FeatureId> {
        let mut out: Vec<FeatureId> = ids.to_vec();
        let mut k = 0;
        while k < out.len() {
            if let Some(f) = self.feature(out[k]) {
                let ops = f.shape_bool.iter().flat_map(|b| b.operands.iter()).copied().chain(f.loft.iter().flat_map(|l| l.curves()));
                for o in ops {
                    if !out.contains(&o) {
                        out.push(o);
                    }
                }
            }
            k += 1;
        }
        out
    }
    /// Bounds of the visible features (None when empty).
    pub fn bounds(&self) -> Option<(DVec3, DVec3)> {
        self.features.iter().filter(|f| f.visible).map(|f| f.bounds()).reduce(|a, b| (a.0.min(b.0), a.1.max(b.1)))
    }
    pub fn to_json(&self) -> String {
        serde_json::to_string_pretty(self).unwrap_or_default()
    }
    pub fn from_json(s: &str) -> Result<Doc, String> {
        let d: Doc = serde_json::from_str(s).map_err(|e| e.to_string())?;
        Ok(d)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Groups (21 nov.): made closed with their pivot at the middle of
    /// their shapes, a shape in one group only, cleaned when shapes go,
    /// kept by the file, absent from a file that has none.
    #[test]
    fn groups_made_cleaned_and_ungrouped() {
        let mut d = Doc::default();
        let a = d.add(Op::Add, Prim::Box { x: 10.0, y: 10.0, z: 10.0 }, DVec3::ZERO, DQuat::IDENTITY);
        let b = d.add(Op::Add, Prim::Box { x: 10.0, y: 20.0, z: 10.0 }, DVec3::new(30.0, 0.0, 0.0), DQuat::IDENTITY);
        let c = d.add(Op::Add, Prim::Cylinder { radius: 5.0, height: 10.0 }, DVec3::new(0.0, 0.0, 40.0), DQuat::IDENTITY);
        assert!(!d.to_json().contains("groups"), "no groups: the file as before");
        let fillet = d.add_round(1.0, false, vec![]);
        assert_eq!(d.add_group(&[fillet]), None, "an operation alone is no group");
        let g = d.add_group(&[a, b, a]).expect("a group");
        let gr = d.group(g).unwrap().clone();
        assert_eq!((gr.name.as_str(), gr.members.clone(), gr.open), ("Group", vec![a, b], false));
        assert!(gr.origin.distance(DVec3::new(15.0, 10.0, 0.0)) < 1e-9, "its pivot at the middle of its shapes' box: {:?}", gr.origin);
        assert_eq!(d.group_of(b).map(|x| x.id), Some(g));
        let (lo, hi) = d.group_box(&gr).unwrap();
        assert!(lo.distance(DVec3::new(-20.0, -10.0, -5.0)) < 1e-9 && hi.distance(DVec3::new(20.0, 10.0, 5.0)) < 1e-9, "its box in its own frame: {lo:?} {hi:?}");
        // b goes to a new group: it leaves the first
        let g2 = d.add_group(&[b, c]).expect("a second group");
        assert_eq!(d.group(g).unwrap().members, vec![a]);
        assert_eq!(d.group(g2).unwrap().name, "Group 2");
        // the file keeps them
        let back = Doc::from_json(&d.to_json()).unwrap();
        assert_eq!(back.groups, d.groups);
        // a shape deleted leaves its group; a group left empty goes
        d.remove(&[a]);
        assert!(d.group(g).is_none() && d.groups.len() == 1);
        d.remove(&[b]);
        assert_eq!(d.group(g2).unwrap().members, vec![c]);
        assert_eq!(d.ungroup(g2), vec![c]);
        assert!(d.groups.is_empty() && d.feature(c).is_some(), "ungrouped: the shape stays");
    }

    /// Groups of groups (19 Dec.): a group put in a new one goes inside it,
    /// a group grouped again is wrapped, a group holding the new shapes
    /// holds the new group, one holding some lets them go; ungrouped, its
    /// subgroups go up a level; a group left empty goes, its subgroups up.
    #[test]
    fn groups_nested() {
        let mut d = Doc::default();
        let s: Vec<FeatureId> = (0..5).map(|i| d.add(Op::Add, Prim::Box { x: 10.0, y: 10.0, z: 10.0 }, DVec3::new(30.0 * i as f64, 0.0, 0.0), DQuat::IDENTITY)).collect();
        let g1 = d.add_group(&[s[0], s[1]]).unwrap();
        let g2 = d.add_group(&[s[0], s[1], s[2]]).unwrap();
        assert_eq!(d.group(g1).unwrap().parent, Some(g2), "the first group inside the second");
        assert_eq!(d.group(g2).unwrap().parent, None);
        assert_eq!(d.group_of(s[0]).map(|g| g.id), Some(g2), "a shape's group: the outermost");
        assert_eq!(d.inner_group_of(s[0]).map(|g| g.id), Some(g1));
        assert_eq!(d.group_chain(s[1]).iter().map(|g| g.id).collect::<Vec<_>>(), vec![g2, g1]);
        // grouped again: wrapped
        let g3 = d.add_group(&[s[0], s[1], s[2]]).unwrap();
        assert_eq!((d.group(g2).unwrap().parent, d.group(g3).unwrap().parent), (Some(g3), None));
        assert_eq!(d.group_depth(g1), 2);
        // a group made inside an open one: held by it
        let g4 = d.add_group(&[s[2]]).unwrap();
        assert_eq!(d.group(g4).unwrap().parent, Some(g2), "held by the smallest group holding more");
        // some of a group's shapes with another: they leave it
        let g5 = d.add_group(&[s[1], s[3]]).unwrap();
        assert_eq!(d.group(g1).unwrap().members, vec![s[0]]);
        assert!(!d.group(g2).unwrap().members.contains(&s[1]) && !d.group(g3).unwrap().members.contains(&s[1]));
        assert_eq!(d.group(g5).unwrap().parent, None);
        // the file keeps them; a file of no nesting writes no parent
        let back = Doc::from_json(&d.to_json()).unwrap();
        assert_eq!(back.groups, d.groups);
        // ungrouped: its subgroups go up a level
        d.ungroup(g2);
        assert_eq!((d.group(g1).unwrap().parent, d.group(g4).unwrap().parent), (Some(g3), Some(g3)));
        // a shape gone: its group left empty goes, its subgroups up
        d.remove(&[s[0]]);
        assert!(d.group(g1).is_none());
        assert_eq!(d.child_groups(Some(g3)).iter().map(|g| g.id).collect::<Vec<_>>(), vec![g4]);
        let mut e = Doc::default();
        let a = e.add(Op::Add, Prim::Box { x: 10.0, y: 10.0, z: 10.0 }, DVec3::ZERO, DQuat::IDENTITY);
        e.add_group(&[a]);
        assert!(!e.to_json().contains("parent"), "no nesting: the file as before");
    }

    #[test]
    fn json_round_trip() {
        let mut d = Doc::default();
        let a = d.add(Op::Add, PrimKind::Box.default_prim(), DVec3::ZERO, DQuat::IDENTITY);
        let b = d.add(Op::Carve, Prim::Cylinder { radius: 4.0, height: 30.0 }, DVec3::new(0.0, -5.0, 0.0), DQuat::IDENTITY);
        assert_eq!((a, b), (1, 2));
        assert_eq!(d.features[1].name, "Cylinder");
        assert_eq!(d.fresh_name("Cube"), "Cube 2");
        let r = d.add_round(2.0, false, vec![EdgeRef { faces: [65538, 65536], at: DVec3::new(10.0, 20.0, 0.0) }]);
        assert_eq!(d.feature(r).unwrap().name, "Fillet");
        assert_eq!(d.feature(r).unwrap().round.as_ref().unwrap().edges[0].key(), [65536, 65538]);
        assert!(d.feature(1).unwrap().round.is_none() && !d.to_json().contains("\"round\": null"));
        let back = Doc::from_json(&d.to_json()).unwrap();
        assert_eq!(back, d);
        let (lo, hi) = d.feature(1).unwrap().bounds();
        assert!((lo - DVec3::new(-10.0, 0.0, -10.0)).length() < 1e-9 && (hi - DVec3::new(10.0, 20.0, 10.0)).length() < 1e-9);
    }

    #[test]
    fn orphans_of_a_shape_that_is_gone() {
        // a document from before 20 nov.: a shape deleted left its
        // operations (Romain's scene of 21 nov.: 16 of its 19 errors)
        let tag = |f: FeatureId, sub: i64| ((f as i64) << 16) | sub;
        let mut d = Doc::default();
        let a = d.add(Op::Add, PrimKind::Box.default_prim(), DVec3::ZERO, DQuat::IDENTITY);
        let b = d.add(Op::Add, PrimKind::Box.default_prim(), DVec3::new(40.0, 0.0, 0.0), DQuat::IDENTITY);
        let on_a = d.add_round(2.0, false, vec![EdgeRef { faces: [tag(a, 2), tag(a, 0)], at: DVec3::ZERO }]);
        let on_b = d.add_round(2.0, false, vec![EdgeRef { faces: [tag(b, 2), tag(b, 0)], at: DVec3::ZERO }]);
        // on the fillet's own face, then on that step's
        let push = d.add_push(Push { face: FaceRef { tag: tag(on_b, 0), at: DVec3::ZERO }, inset: 0.0, depth: 1.0, keep: false, draft: 0.0 });
        let knife = d.add_knife(Knife { pts: vec![KnifePoint { edge: EdgeRef { faces: [tag(push, 1), tag(b, 2)], at: DVec3::ZERO }, f: 0.5, at: DVec3::ZERO }], segs: vec![], remove_faces: vec![], remove_edges: vec![], fill: vec![] }, "Knife");
        // between both shapes: it keeps a face that is there
        let both = d.add_round(1.0, false, vec![EdgeRef { faces: [tag(a, 0), tag(b, 1)], at: DVec3::ZERO }]);
        let vertex = d.add_tweak(Tweak { comp: Comp::Vertex(DVec3::ZERO), delta: DVec3::X, more: vec![], scale: DVec3::ONE, copy: false, about: None, sweep: true, bend: true });
        assert!(d.orphans().is_empty());
        d.features.retain(|f| f.id != b);
        assert_eq!(d.orphans(), vec![on_b, push, knife]);
        let dead = d.orphans();
        d.remove(&dead);
        assert_eq!(d.features.iter().map(|f| f.id).collect::<Vec<_>>(), vec![a, on_a, both, vertex]);
        assert!(d.orphans().is_empty());
    }
}
