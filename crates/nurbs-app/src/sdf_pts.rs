//! The shapes the SDF tab edits by their points (Romain, 12 Dec. 2026,
//! 11 h 55): a Profile's outline points and a Polyhedron's points, edges
//! and faces, with the Cube's gestures (`sdf_cage.rs`):
//! - Profile, Vertex mode (1): its points, drawn on its face towards the
//!   eye; a drag on one moves the picked points in its plane, Ctrl + drag
//!   rounds its corner; the lead one's arrows move them along X or Y.
//! - Polyhedron, Vertex (1), Edge (2), Face (3): its hull's points, edges
//!   and faces; a drag on a point or an edge moves the picked ones in the
//!   plane facing the eye through it, the arrows along its own X, Y, Z; a
//!   face's arrow moves it along its normal, its square scales it. A move
//!   that would sink a point into the shape (no longer a corner of the
//!   hull) stops where it was.

use crate::sdf::{node_world, scene_of};
use crate::sdf_cage::{combo, CageDrag};
use crate::state::{AppState, Handle, SelMode};
use forme_core::poly::{self, Hull};
use forme_core::{NodeId, PrimKind, Shape};
use glam::{DVec3, Mat4, Vec2, Vec3};
use nurbs_kernel::FeatureId;
use std::cell::RefCell;

/// Whether a shape is edited by its points.
pub fn is_pts(sh: &Shape) -> bool {
    match sh.kind {
        PrimKind::Profile => sh.profile.is_some(),
        PrimKind::Poly => !sh.points.is_empty(),
        _ => false,
    }
}

/// A Polyhedron's hull, kept for the last few point sets (the hover, the
/// handles and the drawing ask it every frame).
pub fn hull_of(sh: &Shape) -> Option<Hull> {
    thread_local! {
        static CACHE: RefCell<Vec<(Vec<Vec3>, Option<Hull>)>> = const { RefCell::new(vec![]) };
    }
    CACHE.with(|c| {
        let mut c = c.borrow_mut();
        if let Some((_, h)) = c.iter().find(|(k, _)| *k == sh.points) {
            return h.clone();
        }
        let h = poly::hull(&sh.points);
        if c.len() >= 8 {
            c.remove(0);
        }
        c.push((sh.points.clone(), h.clone()));
        h
    })
}

/// The side of its plane a Profile's points are shown on (local z): its
/// face towards the eye when extruded, its own plane when revolved.
fn profile_z(sh: &Shape, eye: Vec3) -> f32 {
    match sh.profile.as_ref().map(|p| p.mode) {
        Some(forme_core::ProfileMode::Extrude) => sh.size.z * if eye.z >= 0.0 { 1.0 } else { -1.0 },
        _ => 0.0,
    }
}

/// A shape's points (local) as they are drawn and picked.
pub fn points_of(sh: &Shape, eye: Vec3) -> Vec<Vec3> {
    match sh.kind {
        PrimKind::Profile => {
            let z = profile_z(sh, eye);
            sh.profile.as_ref().map(|p| p.points.iter().map(|q| Vec3::new(q.pos.x, q.pos.y, z)).collect()).unwrap_or_default()
        }
        PrimKind::Poly => sh.points.clone(),
        _ => vec![],
    }
}

/// Whether a Polyhedron's point or edge is seen: one of its faces looks at
/// the eye.
fn seen(h: &Hull, eye: Vec3, faces: impl Iterator<Item = usize>) -> bool {
    faces.into_iter().any(|f| {
        let q = h.planes[f];
        Vec3::new(q[0], q[1], q[2]).dot(eye) > q[3]
    })
}

/// The faces holding an edge.
fn edge_faces(h: &Hull, e: [usize; 2]) -> Vec<usize> {
    (0..h.faces.len()).filter(|f| h.faces[*f].contains(&e[0]) && h.faces[*f].contains(&e[1])).collect()
}

/// The edges of a face (as keys).
fn face_edges(h: &Hull, f: usize) -> Vec<usize> {
    let v = &h.faces[f];
    (0..v.len()).map(|i| Hull::edge_key([v[i], v[(i + 1) % v.len()]])).collect()
}

/// The pointer's ray in a shape's frame.
fn local_ray(st: &AppState, m: &Mat4, p: [f32; 2]) -> (Vec3, Vec3) {
    let (o, d) = st.view().ray(p[0], p[1]);
    let inv = m.inverse();
    (inv.transform_point3(o), inv.transform_vector3(d).normalize_or_zero())
}

fn closest_t(o: Vec3, d: Vec3, ro: Vec3, rd: Vec3) -> Option<f32> {
    let w = o - ro;
    let (a, b, c, dd, e) = (d.dot(d), d.dot(rd), rd.dot(rd), d.dot(w), rd.dot(w));
    let den = a * c - b * b;
    (den.abs() > 1e-9).then(|| (b * e - c * dd) / den)
}

fn plane_hit(o: Vec3, n: Vec3, ro: Vec3, rd: Vec3) -> Option<Vec3> {
    let k = rd.dot(n);
    (k.abs() > 1e-6).then(|| ro + rd * ((o - ro).dot(n) / k))
}

/// The face of a hull a ray (local) enters by.
fn face_hit(h: &Hull, ro: Vec3, rd: Vec3) -> Option<usize> {
    let (mut t0, mut t1, mut face) = (f32::MIN, f32::MAX, None);
    for (f, q) in h.planes.iter().enumerate() {
        let n = Vec3::new(q[0], q[1], q[2]);
        let (den, num) = (n.dot(rd), q[3] - n.dot(ro));
        if den.abs() < 1e-9 {
            if num < 0.0 {
                return None;
            }
            continue;
        }
        let t = num / den;
        if den < 0.0 {
            if t > t0 {
                t0 = t;
                face = Some(f);
            }
        } else {
            t1 = t1.min(t);
        }
    }
    (t0 <= t1 && t1 > 0.0).then_some(face).flatten()
}

/// A drag on a Profile's or a Polyhedron's parts: the shape at its start,
/// the points it moves and how.
#[derive(Clone, Debug)]
pub struct PtsDrag {
    pub sh0: Shape,
    pub moved: Vec<usize>,
    pub kind: PtsKind,
}

#[derive(Clone, Copy, Debug)]
pub enum PtsKind {
    /// Along a line (local): `origin` + t `dir`, t at the press.
    Axis { origin: Vec3, dir: Vec3, t0: f32 },
    /// In a plane (local) through `at` with normal `n`.
    Plane { at: Vec3, n: Vec3 },
    /// A Profile's corner rounded: its point (local, its plane).
    Fillet { at: Vec3 },
    /// A face scaled about its middle in its plane.
    Scale { mid: Vec3, n: Vec3, r0: f32 },
}

impl AppState {
    /// The picked shape when it is edited by its points: its object,
    /// node, shape, frame.
    pub fn sdf_pts(&self) -> Option<(FeatureId, NodeId, Shape, Mat4)> {
        let (f, n) = self.sdf_picked()?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        is_pts(&sh).then(|| (f.id, n, sh, node_world(f, scene, n)))
    }

    /// Whether a node is a Profile or a Polyhedron.
    pub fn is_pts_node(&self, id: FeatureId, n: NodeId) -> bool {
        self.doc.feature(id).and_then(scene_of).and_then(|s| s.node(n)).and_then(|x| x.shape()).map(is_pts).unwrap_or(false)
    }

    /// The shape edited by its points under the pointer.
    fn pts_at(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, Shape, Mat4)> {
        let (id, n) = self.sdf_pick_at(p)?;
        let f = self.doc.feature(id)?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        is_pts(&sh).then(|| (id, n, sh.clone(), node_world(f, scene, n)))
    }

    /// The part of the mode nearest the pointer on a shape: a point within
    /// `reach` points on screen (seen ones), an edge within `reach`, the
    /// face the pointer's ray enters by.
    fn pts_near(&self, sh: &Shape, m: &Mat4, p: [f32; 2], reach: f32) -> Option<usize> {
        let eye = m.inverse().transform_point3(self.view().eye);
        let v = self.view();
        let pts = points_of(sh, eye);
        let screen = |q: Vec3| v.project(m.transform_point3(q));
        let hull = if sh.kind == PrimKind::Poly { hull_of(sh) } else { None };
        match self.sel_mode {
            SelMode::Vertex => {
                let mut best: Option<(f32, usize)> = None;
                let ids: Vec<usize> = match &hull {
                    Some(h) => h.vertices().into_iter().filter(|i| seen(h, eye, h.faces_of(*i).into_iter())).collect(),
                    None => (0..pts.len()).collect(),
                };
                for i in ids {
                    let Some(s) = screen(pts[i]) else { continue };
                    let d = (s[0] - p[0]).hypot(s[1] - p[1]);
                    if d < reach && best.map(|b| d < b.0).unwrap_or(true) {
                        best = Some((d, i));
                    }
                }
                best.map(|b| b.1)
            }
            SelMode::Edge => {
                let h = hull?;
                let mut best: Option<(f32, usize)> = None;
                for e in &h.edges {
                    if !seen(&h, eye, edge_faces(&h, *e).into_iter()) {
                        continue;
                    }
                    let (Some(a), Some(b)) = (screen(pts[e[0]]), screen(pts[e[1]])) else { continue };
                    let d = crate::gizmo::dist_seg(egui::pos2(p[0], p[1]), egui::pos2(a[0], a[1]), egui::pos2(b[0], b[1]));
                    if d < reach && best.map(|x| d < x.0).unwrap_or(true) {
                        best = Some((d, Hull::edge_key(*e)));
                    }
                }
                best.map(|b| b.1)
            }
            SelMode::Face => {
                let h = hull?;
                let (ro, rd) = local_ray(self, m, p);
                face_hit(&h, ro, rd).map(|f| h.face_key(f))
            }
            SelMode::Object => None,
        }
    }

    /// The part under the pointer: of the picked Profile or Polyhedron
    /// first (a point within 40 points, an edge within 14), else of the
    /// one under the pointer.
    pub fn pts_part_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        if let Some((id, n, sh, m)) = self.sdf_pts() {
            let reach = if self.sel_mode == SelMode::Vertex { 40.0 } else { 14.0 };
            if let Some(k) = self.pts_near(&sh, &m, p, reach) {
                return Some((id, n, k));
            }
        }
        let (id, n, sh, m) = self.pts_at(p)?;
        self.pts_near(&sh, &m, p, 1e4).map(|k| (id, n, k))
    }

    /// A part picked by a click (Maya's combos).
    pub fn pts_part_pick(&mut self, id: FeatureId, n: NodeId, k: usize, shift: bool, ctrl: bool) {
        if self.sdf_sel != Some((id, n)) {
            self.sdf_verts.clear();
            self.sdf_faces.clear();
            self.sdf_edges.clear();
            self.sdf_cells.clear();
        }
        self.sdf_sel = Some((id, n));
        self.sdf_more.clear();
        self.selection = vec![id];
        self.sdf_extrude = None;
        let set = match self.sel_mode {
            SelMode::Vertex => &mut self.sdf_verts,
            SelMode::Edge => &mut self.sdf_edges,
            _ => &mut self.sdf_faces,
        };
        combo(set, k, shift, ctrl);
    }

    /// What a rectangle takes of the picked shape: points, edges by their
    /// middle, faces by their middle.
    pub fn pts_marquee(&self, inside: &dyn Fn(Vec3) -> bool) -> Vec<usize> {
        let Some((_, _, sh, m)) = self.sdf_pts() else { return vec![] };
        let eye = m.inverse().transform_point3(self.view().eye);
        let pts = points_of(&sh, eye);
        let w = |q: Vec3| m.transform_point3(q);
        match (self.sel_mode, hull_of(&sh)) {
            (SelMode::Vertex, Some(h)) => h.vertices().into_iter().filter(|i| inside(w(pts[*i]))).collect(),
            (SelMode::Vertex, None) => (0..pts.len()).filter(|i| inside(w(pts[*i]))).collect(),
            (SelMode::Edge, Some(h)) => h.edges.iter().filter(|e| inside(w((pts[e[0]] + pts[e[1]]) * 0.5))).map(|e| Hull::edge_key(*e)).collect(),
            (SelMode::Face, Some(h)) => (0..h.faces.len()).filter(|f| inside(w(h.face_middle(&pts, *f)))).map(|f| h.face_key(f)).collect(),
            _ => vec![],
        }
    }

    /// The picked parts made another mode's (Maya's Convert Selection).
    pub fn pts_convert(&self, from: SelMode, to: SelMode) -> Vec<usize> {
        let Some((_, _, sh, _)) = self.sdf_pts() else { return vec![] };
        let mut out: Vec<usize> = vec![];
        let mut add = |k: usize| {
            if !out.contains(&k) {
                out.push(k);
            }
        };
        let Some(h) = hull_of(&sh) else {
            // a Profile: its points only
            if to == SelMode::Vertex {
                let n = sh.profile.as_ref().map(|p| p.points.len()).unwrap_or(0);
                (0..n).for_each(&mut add);
            }
            return out;
        };
        let verts = self.pts_moved_by(&sh, from);
        match (from, to) {
            (SelMode::Object, SelMode::Vertex) => h.vertices().into_iter().for_each(&mut add),
            (SelMode::Object, SelMode::Edge) => h.edges.iter().for_each(|e| add(Hull::edge_key(*e))),
            (SelMode::Object, SelMode::Face) => (0..h.faces.len()).for_each(|f| add(h.face_key(f))),
            (_, SelMode::Vertex) => verts.into_iter().for_each(&mut add),
            (SelMode::Vertex, SelMode::Edge) => h.edges.iter().filter(|e| verts.contains(&e[0]) || verts.contains(&e[1])).for_each(|e| add(Hull::edge_key(*e))),
            (SelMode::Face, SelMode::Edge) => {
                for k in &self.sdf_faces {
                    if let Some(f) = h.face_by_key(*k) {
                        face_edges(&h, f).into_iter().for_each(&mut add);
                    }
                }
            }
            (SelMode::Vertex, SelMode::Face) => (0..h.faces.len()).filter(|f| h.faces[*f].iter().any(|i| verts.contains(i))).for_each(|f| add(h.face_key(f))),
            (SelMode::Edge, SelMode::Face) => {
                for k in &self.sdf_edges {
                    edge_faces(&h, Hull::edge_of_key(*k)).into_iter().for_each(|f| add(h.face_key(f)));
                }
            }
            _ => {}
        }
        out
    }

    /// The points the parts picked in a mode move.
    fn pts_moved_by(&self, sh: &Shape, mode: SelMode) -> Vec<usize> {
        let mut out: Vec<usize> = vec![];
        let mut add = |i: usize| {
            if !out.contains(&i) {
                out.push(i);
            }
        };
        match mode {
            SelMode::Vertex => self.sdf_verts.iter().for_each(|i| add(*i)),
            SelMode::Edge => self.sdf_edges.iter().for_each(|k| Hull::edge_of_key(*k).into_iter().for_each(&mut add)),
            SelMode::Face => {
                if let Some(h) = hull_of(sh) {
                    for k in &self.sdf_faces {
                        if let Some(f) = h.face_by_key(*k) {
                            h.faces[f].iter().for_each(|i| add(*i));
                        }
                    }
                }
            }
            SelMode::Object => {}
        }
        out
    }

    /// The lead part's place (local): a point, an edge's middle, a face's
    /// middle with its normal.
    fn pts_lead(&self, sh: &Shape, eye: Vec3) -> Option<(Vec3, Option<Vec3>)> {
        let pts = points_of(sh, eye);
        match self.sel_mode {
            SelMode::Vertex => pts.get(self.sdf_vert()?).map(|q| (*q, None)),
            SelMode::Edge => {
                let e = Hull::edge_of_key(self.sdf_edge()?);
                Some(((*pts.get(e[0])? + *pts.get(e[1])?) * 0.5, None))
            }
            SelMode::Face => {
                let h = hull_of(sh)?;
                let f = h.face_by_key(self.sdf_face()?)?;
                let q = h.planes[f];
                Some((h.face_middle(&pts, f), Some(Vec3::new(q[0], q[1], q[2]))))
            }
            SelMode::Object => None,
        }
    }

    /// The picked parts' handles (world): the lead point's or edge's arrows
    /// along the shape's axes (a Profile's X and Y), a face's arrow along
    /// its normal and its square.
    pub fn pts_handles(&self) -> Vec<(Handle, DVec3, DVec3)> {
        let mut out = vec![];
        let Some((_, _, sh, m)) = self.sdf_pts() else { return out };
        let eye = m.inverse().transform_point3(self.view().eye);
        let Some((at, nrm)) = self.pts_lead(&sh, eye) else { return out };
        let w = |v: Vec3| m.transform_point3(v).as_dvec3();
        match nrm {
            Some(n) => {
                let axis = m.transform_vector3(n).as_dvec3().normalize_or_zero();
                out.push((Handle::SdfMove, w(at), crate::gizmo::push_tip(&self.view(), w(at), axis)));
                if let Some(h) = hull_of(&sh) {
                    if let Some(f) = self.sdf_face().and_then(|k| h.face_by_key(k)) {
                        let c = sh.points[h.faces[f][0]];
                        out.push((Handle::SdfScale, w(at), w(at + (c - at) * 0.6)));
                    }
                }
            }
            None => {
                let axes = if sh.kind == PrimKind::Profile { 2 } else { 3 };
                for a in 0..axes {
                    let mut d = Vec3::ZERO;
                    d[a] = 1.0;
                    let axis = m.transform_vector3(d).as_dvec3().normalize_or_zero();
                    out.push((Handle::SdfCorner(a as u8), w(at), crate::gizmo::push_tip(&self.view(), w(at), axis)));
                }
            }
        }
        out
    }

    fn pts_drag_start(&mut self, h: Handle, p: [f32; 2], kind: PtsKind, moved: Vec<usize>) {
        let Some((id, n, sh, m)) = self.sdf_pts() else { return };
        if moved.is_empty() {
            return;
        }
        let d = CageDrag {
            handle: h,
            id,
            node: n,
            what: 0,
            m,
            origin: Vec3::ZERO,
            dir: Vec3::ZERO,
            t0: 0.0,
            v0: 0.0,
            cage0: Default::default(),
            edges0: [0.0; 12],
            chamfer: false,
            p0: p,
            sdir: None,
            mm_pt: 0.0,
            cyl: None,
            pts: Some(PtsDrag { sh0: sh, moved, kind }),
        };
        self.begin_live("Move points");
        self.sdf_part_drag = Some(d);
    }

    /// A drag on one of the handles.
    pub fn begin_pts_drag(&mut self, h: Handle, p: [f32; 2]) {
        let Some((_, _, sh, m)) = self.sdf_pts() else { return };
        let eye = m.inverse().transform_point3(self.view().eye);
        let Some((at, nrm)) = self.pts_lead(&sh, eye) else { return };
        let (ro, rd) = local_ray(self, &m, p);
        let moved = self.pts_moved_by(&sh, self.sel_mode);
        let kind = match (h, nrm) {
            (Handle::SdfCorner(a), _) => {
                let mut dir = Vec3::ZERO;
                dir[a as usize] = 1.0;
                let Some(t0) = closest_t(at, dir, ro, rd) else { return };
                PtsKind::Axis { origin: at, dir, t0 }
            }
            (Handle::SdfMove, Some(n)) => {
                let Some(t0) = closest_t(at, n, ro, rd) else { return };
                PtsKind::Axis { origin: at, dir: n, t0 }
            }
            (Handle::SdfScale, Some(n)) => {
                let Some(x) = plane_hit(at, n, ro, rd) else { return };
                PtsKind::Scale { mid: at, n, r0: (x - at).length().max(1e-3) }
            }
            _ => return,
        };
        self.pts_drag_start(h, p, kind, moved);
    }

    /// A press and drag on a point (or a Polyhedron's edge) with no handle
    /// under it: picked (kept with the others when it already is) and moved
    /// in its plane (a Profile's) or the plane facing the eye; Ctrl on a
    /// Profile's point rounds its corner.
    pub fn begin_pts_direct(&mut self, p: [f32; 2], shift: bool, ctrl: bool) -> bool {
        if shift || !matches!(self.sel_mode, SelMode::Vertex | SelMode::Edge) {
            return false;
        }
        let Some((id, n, k)) = self.pts_part_under(p) else { return false };
        // the part must be under the pointer, not only the nearest of the shape
        let Some((_, _, sh, m)) = ({
            let f = self.doc.feature(id);
            f.and_then(|f| scene_of(f).and_then(|s| s.node(n).and_then(|x| x.shape().cloned()).map(|sh| (id, n, sh, node_world(f, s, n)))))
        }) else {
            return false;
        };
        if self.pts_near(&sh, &m, p, if self.sel_mode == SelMode::Vertex { 12.0 } else { 8.0 }) != Some(k) {
            return false;
        }
        let profile = sh.kind == PrimKind::Profile;
        if ctrl && !(profile && self.sel_mode == SelMode::Vertex) {
            return false;
        }
        if self.sdf_sel != Some((id, n)) {
            self.sdf_verts.clear();
            self.sdf_faces.clear();
            self.sdf_edges.clear();
        }
        self.sdf_sel = Some((id, n));
        self.sdf_more.clear();
        self.selection = vec![id];
        let set = if self.sel_mode == SelMode::Vertex { &mut self.sdf_verts } else { &mut self.sdf_edges };
        if set.contains(&k) {
            set.retain(|x| *x != k);
            set.push(k);
        } else {
            set.clear();
            set.push(k);
        }
        let eye = m.inverse().transform_point3(self.view().eye);
        let Some((at, _)) = self.pts_lead(&sh, eye) else { return false };
        let (ro, rd) = local_ray(self, &m, p);
        let kind = if ctrl {
            PtsKind::Fillet { at }
        } else {
            let nrm = if profile { Vec3::Z } else { (eye - at).normalize_or(Vec3::Z) };
            let Some(x) = plane_hit(at, nrm, ro, rd) else { return false };
            PtsKind::Plane { at: x, n: nrm }
        };
        let moved = if ctrl { vec![k] } else { self.pts_moved_by(&sh, self.sel_mode) };
        self.pts_drag_start(Handle::SdfCorner(0), p, kind, moved);
        self.sdf_part_drag.is_some()
    }

    pub fn update_pts_drag(&mut self, p: [f32; 2], ctrl: bool) {
        let Some(d) = self.sdf_part_drag.clone() else { return };
        let Some(pd) = d.pts.as_ref() else { return };
        let (ro, rd) = local_ray(self, &d.m, p);
        let snap = self.settings.snap && !self.snap_off && !ctrl;
        let sn = |v: f32| if snap { self.snap(v as f64) as f32 } else { v };
        let mut sh = pd.sh0.clone();
        let readout;
        match pd.kind {
            PtsKind::Axis { origin, dir, t0 } => {
                let Some(t) = closest_t(origin, dir, ro, rd) else { return };
                let dt = sn(t - t0);
                move_points(&mut sh, &pd.moved, |q| q + dir * dt);
                readout = format!("Move {}{} mm", if dt >= 0.0 { "+" } else { "−" }, crate::widgets::fmt_mm(dt.abs()));
            }
            PtsKind::Plane { at, n } => {
                let Some(x) = plane_hit(at, n, ro, rd) else { return };
                let mut v = x - at;
                if snap {
                    // on the grid along the shape's own axes
                    v = Vec3::new(sn(v.x), sn(v.y), sn(v.z));
                    v -= n * v.dot(n) * if sh.kind == PrimKind::Profile { 1.0 } else { 0.0 };
                }
                move_points(&mut sh, &pd.moved, |q| q + v);
                readout = format!("Move {} mm", crate::widgets::fmt_mm(v.length()));
            }
            PtsKind::Fillet { at } => {
                let Some(x) = plane_hit(at, Vec3::Z, ro, rd) else { return };
                let mut r = Vec2::new(x.x - at.x, x.y - at.y).length();
                if snap {
                    r = (r * 2.0).round() * 0.5;
                }
                if let (Some(pr), Some(i)) = (sh.profile.as_mut(), pd.moved.first()) {
                    if let Some(q) = pr.points.get_mut(*i) {
                        q.smooth = false;
                        q.radius = r;
                    }
                }
                readout = format!("Fillet {} mm", crate::widgets::fmt_mm(r));
            }
            PtsKind::Scale { mid, n, r0 } => {
                let Some(x) = plane_hit(mid, n, ro, rd) else { return };
                let mut k = (x - mid).length() / r0;
                if snap {
                    k = (k * 20.0).round() / 20.0;
                }
                let k = k.max(0.05);
                move_points(&mut sh, &pd.moved, |q| {
                    let off = q - mid;
                    let along = n * off.dot(n);
                    mid + along + (off - along) * k
                });
                readout = format!("Scale {:.0} %", k * 100.0);
            }
        }
        // a Polyhedron's moved points must stay its corners
        if sh.kind == PrimKind::Poly {
            let before = hull_of(&pd.sh0).map(|h| h.vertices().len()).unwrap_or(0);
            let ok = hull_of(&sh).map(|h| {
                let v = h.vertices();
                pd.moved.iter().all(|i| v.contains(i)) && v.len() >= before
            });
            if ok != Some(true) {
                self.gizmo_readout = Some("A point would sink into the shape".into());
                return;
            }
        }
        self.gizmo_readout = Some(readout);
        let (id, n) = (d.id, d.node);
        self.live(|doc| put_shape(doc, id, n, sh));
        self.sdf_tick();
    }

    /// The picked Profile or Polyhedron changed by a control of its window
    /// (live: one undo step when the slider is let go). False when refused
    /// (`f` says no, or a Polyhedron left with no volume).
    pub fn sdf_pts_edit(&mut self, label: &str, live: bool, f: impl FnOnce(&mut Shape) -> bool) -> bool {
        let Some((id, n, mut sh, _)) = self.sdf_pts() else { return false };
        if !f(&mut sh) {
            return false;
        }
        if sh.kind == PrimKind::Poly && hull_of(&sh).is_none() {
            self.toast("The points would be flat: not taken", true);
            return false;
        }
        if live {
            self.begin_live(label);
            self.live(|doc| put_shape(doc, id, n, sh));
        } else {
            self.edit(label, |doc| put_shape(doc, id, n, sh));
        }
        self.sdf_tick();
        true
    }
}

/// The points `moved` of a shape (local, as `points_of` gives them) put
/// through `f`: a Profile's in its plane (their z dropped).
pub fn move_points(sh: &mut Shape, moved: &[usize], f: impl Fn(Vec3) -> Vec3) {
    match sh.kind {
        PrimKind::Profile => {
            if let Some(pr) = sh.profile.as_mut() {
                for i in moved {
                    if let Some(q) = pr.points.get_mut(*i) {
                        let x = f(Vec3::new(q.pos.x, q.pos.y, 0.0));
                        q.pos = Vec2::new(x.x, x.y);
                    }
                }
            }
        }
        PrimKind::Poly => {
            for i in moved {
                if let Some(q) = sh.points.get_mut(*i) {
                    *q = f(*q);
                }
            }
        }
        _ => {}
    }
}

/// A shape written back.
pub fn put_shape(doc: &mut nurbs_kernel::Doc, id: FeatureId, n: NodeId, sh: Shape) {
    if let Some(x) = crate::common::sdf_node_mut(doc, id, n) {
        if let Some(s) = x.shape_mut() {
            *s = sh;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_ray_enters_a_cube_by_its_face() {
        let pts = poly::cube_points(10.0);
        let h = poly::hull(&pts).unwrap();
        // from +Z straight in: the +Z face
        let f = face_hit(&h, Vec3::new(1.0, 2.0, 50.0), Vec3::NEG_Z).unwrap();
        assert!((h.planes[f][2] - 1.0).abs() < 1e-5);
        // beside it: nothing
        assert!(face_hit(&h, Vec3::new(30.0, 2.0, 50.0), Vec3::NEG_Z).is_none());
        // its keys find it again
        assert_eq!(h.face_by_key(h.face_key(f)), Some(f));
    }

    #[test]
    fn profile_points_move_in_their_plane() {
        let mut sh = crate::sdf::new_shape(PrimKind::Profile);
        let pts = [(-5.0, -5.0), (5.0, -5.0), (5.0, 5.0), (-5.0, 5.0)];
        sh.profile = Some(forme_core::Profile { points: pts.iter().map(|(x, y)| forme_core::ProfilePoint::new(Vec2::new(*x, *y))).collect(), mode: forme_core::ProfileMode::Extrude });
        sh.size.z = 2.0;
        move_points(&mut sh, &[2], |q| q + Vec3::new(1.0, 2.0, 9.0));
        assert_eq!(sh.profile.as_ref().unwrap().points[2].pos, Vec2::new(6.0, 7.0));
        // shown on the face towards the eye
        let shown = points_of(&sh, Vec3::new(0.0, 0.0, -40.0));
        assert!((shown[0].z + 2.0).abs() < 1e-6);
    }
}
