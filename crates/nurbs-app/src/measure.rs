//! Measure (the list of 18 Dec.: "mesure"): the Measure tool reads the
//! part without changing it. Hovered, what is under the pointer says what
//! it is: a point of interest its place, an edge its length (a circle its
//! diameter and radius), a face its area (a round one its radius). Two
//! clicks make a measure between two points: the distance, its run along
//! X, Y and Z, and between two flat faces the gap square to them (parallel)
//! or the angle between them (points taken on faces). Points of interest catch the clicks (a
//! corner, an edge's middle, a circle's centre, a face's centre), else a
//! point on an edge, else the face under the pointer, else the ground; Ctrl
//! held: no catching. The measures stay drawn until cleared (the tool's
//! window, or Delete with the tool); they are not in the document.

use crate::snap::SnapKind;
use crate::state::*;
use glam::{DVec3, Vec3};
use nurbs_kernel::model::{EdgeKind, SurfKind};

/// One end of a measure.
#[derive(Clone, Debug, PartialEq)]
pub struct MeasureEnd {
    pub at: DVec3,
    /// What it was taken on ("corner", "edge middle", "face"…).
    pub what: &'static str,
    /// The flat face it lies on (a point on it and its normal), for the gap
    /// and the angle between two faces.
    pub plane: Option<(DVec3, DVec3)>,
}

/// A measure between two points.
#[derive(Clone, Debug, PartialEq)]
pub struct Measure {
    pub a: MeasureEnd,
    pub b: MeasureEnd,
}

/// Between two flat faces: parallel ones the gap square to them, else the
/// angle between them.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Faces {
    Gap(f64),
    Angle(f64),
}

impl Measure {
    pub fn distance(&self) -> f64 {
        self.a.at.distance(self.b.at)
    }

    pub fn delta(&self) -> DVec3 {
        self.b.at - self.a.at
    }

    pub fn faces(&self) -> Option<Faces> {
        let ((_, na), (_, nb)) = (self.a.plane?, self.b.plane?);
        let c = na.dot(nb).clamp(-1.0, 1.0);
        if c.abs() > (0.5f64).to_radians().cos() {
            Some(Faces::Gap(self.delta().dot(na).abs()))
        } else {
            // the angle between the faces themselves (two sides of a box:
            // 90°), from their outward normals
            Some(Faces::Angle(180.0 - c.acos().to_degrees()))
        }
    }

    /// The text by its line: the distance, and the gap or the angle.
    pub fn label(&self) -> String {
        let mut s = format!("{} mm", fmt2(self.distance()));
        match self.faces() {
            Some(Faces::Gap(g)) if g > 5e-3 && (g - self.distance()).abs() > 5e-3 => s += &format!(" · gap {} mm", fmt2(g)),
            Some(Faces::Angle(a)) => s += &format!(" · {}°", fmt1(a)),
            _ => {}
        }
        s
    }
}

/// 12,35 (two decimals, French comma).
pub fn fmt2(v: f64) -> String {
    let s = format!("{:.2}", v);
    let s = if s == "-0.00" { "0.00".to_string() } else { s };
    s.replace('.', ",")
}

/// 12,4 (one decimal, French comma).
pub fn fmt1(v: f64) -> String {
    let s = format!("{:.1}", v);
    let s = if s == "-0.0" { "0.0".to_string() } else { s };
    s.replace('.', ",")
}

/// What the pointer is over, read with the Measure tool and no point taken.
#[derive(Clone, Debug, PartialEq)]
pub enum Reading {
    Point { at: DVec3, what: &'static str },
    Edge { edge: usize, text: String },
    Face { face: usize, text: String },
}

impl Reading {
    pub fn text(&self) -> String {
        match self {
            Reading::Point { at, what } => {
                let mut w = what.to_string();
                if let Some(c) = w.get_mut(0..1) {
                    c.make_ascii_uppercase();
                }
                format!("{w} · X {} · Y {} · Z {}", fmt2(at.x), fmt2(at.y), fmt2(at.z))
            }
            Reading::Edge { text, .. } | Reading::Face { text, .. } => text.clone(),
        }
    }
}

fn snap_what(k: SnapKind) -> &'static str {
    match k {
        SnapKind::End => "corner",
        SnapKind::Mid => "edge middle",
        SnapKind::Center => "centre",
        SnapKind::FaceCenter => "face centre",
        SnapKind::Origin => "origin",
        _ => "point",
    }
}

/// The length of a polyline.
pub fn length(pts: &[[f32; 3]]) -> f64 {
    pts.windows(2).map(|w| Vec3::from(w[0]).as_dvec3().distance(Vec3::from(w[1]).as_dvec3())).sum()
}

/// The radius of the circle through a polyline sampled on one (its first,
/// a third and two thirds along, or its first, middle and last points).
pub fn circle_radius(pts: &[[f32; 3]]) -> Option<f64> {
    let n = pts.len();
    if n < 3 {
        return None;
    }
    let p = |i: usize| Vec3::from(pts[i]).as_dvec3();
    let closed = p(0).distance(p(n - 1)) < 1e-4;
    let (a, b, c) = if closed && n >= 4 { (p(0), p(n / 3), p(2 * n / 3)) } else { (p(0), p(n / 2), p(n - 1)) };
    let (ab, ac) = (b - a, c - a);
    let cr = ab.cross(ac);
    let d = 2.0 * cr.length_squared();
    if d < 1e-18 {
        return None;
    }
    // the circumcentre's offset from a
    let o = (ab.length_squared() * ac.cross(cr) + ac.length_squared() * cr.cross(ab)) / d;
    Some(o.length())
}

impl AppState {
    /// Arms the Measure tool.
    pub fn arm_measure(&mut self) {
        self.abort_gestures();
        self.tool = Tool::Measure;
    }

    /// The point of interest under the pointer whatever the Snap setting
    /// (a measure always catches them), none with Ctrl held.
    fn measure_snap(&self, p: [f32; 2], free: bool) -> Option<MeasureEnd> {
        if free {
            return None;
        }
        let s = self.nearest_snap(p, &[])?;
        // a face's centre lies on that face; a corner or a middle on
        // several: no plane (a gap or an angle from them says nothing)
        let face = (s.kind == SnapKind::FaceCenter).then(|| self.snap_face(s, self.pick_at(p).map(|h| h.face))).flatten();
        Some(MeasureEnd { at: s.pos, what: snap_what(s.kind), plane: face.and_then(|f| self.flat_plane(f)) })
    }

    /// A flat face's plane: its point and outward normal.
    fn flat_plane(&self, f: usize) -> Option<(DVec3, DVec3)> {
        let m = self.model.as_ref()?;
        let x = m.faces.get(f)?;
        (x.kind == SurfKind::Plane).then(|| (DVec3::from(x.point), DVec3::from(x.normal).normalize_or(DVec3::Y)))
    }

    /// The point of an edge's polyline nearest the pointer on screen.
    fn edge_point_near(&self, e: usize, p: [f32; 2]) -> Option<DVec3> {
        let m = self.model.as_ref()?;
        let v = self.view();
        let mut best: Option<(f32, Vec3)> = None;
        for w in m.edges.get(e)?.pts.windows(2) {
            let (a, b) = (Vec3::from(w[0]), Vec3::from(w[1]));
            let (Some(sa), Some(sb)) = (v.project(a), v.project(b)) else { continue };
            let ab = [sb[0] - sa[0], sb[1] - sa[1]];
            let len2 = (ab[0] * ab[0] + ab[1] * ab[1]).max(1e-6);
            let t = (((p[0] - sa[0]) * ab[0] + (p[1] - sa[1]) * ab[1]) / len2).clamp(0.0, 1.0);
            let d = ((sa[0] + ab[0] * t - p[0]).powi(2) + (sa[1] + ab[1] * t - p[1]).powi(2)).sqrt();
            if best.map(|b| d < b.0).unwrap_or(true) {
                best = Some((d, a.lerp(b, t)));
            }
        }
        best.map(|b| b.1.as_dvec3())
    }

    /// Where a measure's point goes for the pointer at `p`: a point of
    /// interest (not with `free`), else on the edge under it, else on the
    /// face under it, else on the ground.
    pub fn measure_point_at(&self, p: [f32; 2], free: bool) -> Option<MeasureEnd> {
        if let Some(s) = self.measure_snap(p, free) {
            return Some(s);
        }
        let hit = self.pick_at(p);
        if let Some(e) = self.pick_edge(p) {
            if let Some(at) = self.edge_point_near(e, p) {
                return Some(MeasureEnd { at, what: "edge", plane: None });
            }
        }
        if let Some(h) = hit {
            return Some(MeasureEnd { at: h.point.as_dvec3(), what: "face", plane: self.flat_plane(h.face) });
        }
        let (ro, rd) = self.ray(p);
        BasePlane::ground().hit(ro, rd).map(|at| MeasureEnd { at, what: "ground", plane: Some((DVec3::ZERO, DVec3::Y)) })
    }

    /// What the pointer is over, with no point taken yet: a point of
    /// interest, an edge (its length; a circle's diameter), a face (its
    /// area; a round one's radius).
    pub fn measure_reading(&self, p: [f32; 2], free: bool) -> Option<Reading> {
        if let Some(s) = self.measure_snap(p, free) {
            return Some(Reading::Point { at: s.at, what: s.what });
        }
        let m = self.model.as_ref()?;
        if let Some(e) = self.pick_edge(p) {
            let x = &m.edges[e];
            let len = length(&x.pts);
            let text = match (x.kind, circle_radius(&x.pts)) {
                (EdgeKind::Circle, Some(r)) => {
                    let closed = x.pts.len() > 2 && Vec3::from(x.pts[0]).distance(Vec3::from(*x.pts.last().unwrap())) < 1e-4;
                    if closed {
                        format!("Circle · Ø {} · R {} mm", fmt2(r * 2.0), fmt2(r))
                    } else {
                        let angle = (len / r).to_degrees();
                        format!("Arc · R {} mm · {}° · length {} mm", fmt2(r), fmt1(angle), fmt2(len))
                    }
                }
                (EdgeKind::Line, _) => format!("Edge · length {} mm", fmt2(len)),
                _ => format!("Curve · length {} mm", fmt2(len)),
            };
            return Some(Reading::Edge { edge: e, text });
        }
        let h = self.pick_at(p)?;
        let f = &m.faces[h.face];
        let area = self.face_area(h.face);
        let text = match f.kind {
            SurfKind::Plane => format!("Flat face · area {} mm²", fmt1(area)),
            SurfKind::Cylinder => format!("Cylinder · Ø {} · R {} mm · area ≈ {} mm²", fmt2(f.radius * 2.0), fmt2(f.radius), fmt1(area)),
            SurfKind::Sphere => format!("Sphere · R {} mm · area ≈ {} mm²", fmt2(f.radius), fmt1(area)),
            SurfKind::Torus => format!("Torus · R {} mm · area ≈ {} mm²", fmt2(f.radius), fmt1(area)),
            SurfKind::Cone => format!("Cone · area ≈ {} mm²", fmt1(area)),
            SurfKind::Other => format!("Face · area ≈ {} mm²", fmt1(area)),
        };
        Some(Reading::Face { face: h.face, text })
    }

    /// A face's area from the kernel's triangles (exact on a flat face, a
    /// little under on a round one).
    pub fn face_area(&self, f: usize) -> f64 {
        let Some(m) = self.model.as_ref() else { return 0.0 };
        let p = |i: u32| Vec3::from(m.positions[i as usize]).as_dvec3();
        m.triangles
            .iter()
            .zip(&m.tri_face)
            .filter(|(_, tf)| **tf as usize == f)
            .map(|(t, _)| (p(t[1]) - p(t[0])).cross(p(t[2]) - p(t[0])).length() * 0.5)
            .sum()
    }

    /// A click with the Measure tool: the first point, or the second one,
    /// which makes the measure.
    pub fn measure_click(&mut self, p: [f32; 2], free: bool) {
        let Some(q) = self.measure_point_at(p, free) else { return };
        match self.measure_from.take() {
            None => self.measure_from = Some(q),
            Some(a) if a.at.distance(q.at) < 1e-6 => self.measure_from = Some(a),
            Some(a) => {
                let m = Measure { a, b: q };
                self.toast(&format!("Measure {}: {}", self.measures.len() + 1, m.label()), false);
                self.measures.push(m);
            }
        }
    }

    /// The measure under way: from its first point to the pointer's.
    pub fn measure_pending(&self, p: Option<[f32; 2]>, free: bool) -> Option<Measure> {
        let a = self.measure_from.clone()?;
        let b = self.measure_point_at(p?, free)?;
        Some(Measure { a, b })
    }

    /// Every measure taken away.
    pub fn clear_measures(&mut self) {
        self.measures.clear();
        self.measure_from = None;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn end(at: DVec3, n: Option<DVec3>) -> MeasureEnd {
        MeasureEnd { at, what: "face", plane: n.map(|n| (at, n)) }
    }

    #[test]
    fn distances_gaps_and_angles() {
        let m = Measure { a: end(DVec3::new(0.0, 0.0, 0.0), Some(DVec3::Y)), b: end(DVec3::new(3.0, 10.0, 4.0), Some(-DVec3::Y)) };
        assert!((m.distance() - 125f64.sqrt()).abs() < 1e-9);
        assert_eq!(m.faces(), Some(Faces::Gap(10.0)));
        assert!(m.label().contains("gap 10,00"), "{}", m.label());
        // a box's top and side: 90°
        let m = Measure { a: end(DVec3::ZERO, Some(DVec3::Y)), b: end(DVec3::X, Some(DVec3::X)) };
        match m.faces() {
            Some(Faces::Angle(a)) => assert!((a - 90.0).abs() < 1e-9),
            other => panic!("{other:?}"),
        }
        // a 45° chamfer against the top it leaves: 135°
        let n = DVec3::new(1.0, 1.0, 0.0).normalize();
        let m = Measure { a: end(DVec3::ZERO, Some(DVec3::Y)), b: end(DVec3::X, Some(n)) };
        match m.faces() {
            Some(Faces::Angle(a)) => assert!((a - 135.0).abs() < 1e-9, "{a}"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn circles_read_from_their_samples() {
        let ring: Vec<[f32; 3]> = (0..=48).map(|i| {
            let t = i as f32 / 48.0 * std::f32::consts::TAU;
            [5.0 + 7.5 * t.cos(), 2.0, 7.5 * t.sin()]
        }).collect();
        assert!((circle_radius(&ring).unwrap() - 7.5).abs() < 1e-4);
        assert!((length(&ring) - 2.0 * std::f64::consts::PI * 7.5).abs() < 0.05);
        let arc = &ring[0..13];
        assert!((circle_radius(arc).unwrap() - 7.5).abs() < 1e-4);
        assert_eq!(fmt2(-0.001), "0,00");
    }
}
