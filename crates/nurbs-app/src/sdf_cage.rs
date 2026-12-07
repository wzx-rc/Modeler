//! The SDF tab's Cube, face by face and edge by edge (Romain, 7 Dec. 2026,
//! 21 h 12 – 21 h 44, after the mock-up "Cube SDF : cage et arêtes"):
//! - Face mode (3): a click picks one of the Cube's 6 faces; its arrow moves
//!   it along the Cube's own axis (not its normal: 21 h 23, "la flèche
//!   indique un axe droit et non une normale"), its square scales it about
//!   its middle (the faces round it turn about their far edges). The faces
//!   stay flat (`forme_core::cage`).
//! - Edge mode (2): a click picks one of its 12 edges; its dot, dragged in
//!   along the bisector, sets that edge's own Bevel (round) or Chamfer
//!   (flat), Ctrl swaps them while dragging.
//! Only Cubes have faces and edges here; the other shapes stay whole.

use crate::sdf::{node_world, scene_of};
use crate::state::{AppState, Handle, SelMode};
use crate::workspace::Workspace;
use forme_core::cage::{self, Cage, Plane};
use forme_core::{NodeId, PrimKind, Shape};
use glam::{DVec3, Mat4, Vec3};
use nurbs_kernel::FeatureId;

/// A drag on a face's arrow or square, or an edge's dot.
#[derive(Clone, Debug)]
pub struct CageDrag {
    pub handle: Handle,
    pub id: FeatureId,
    pub node: NodeId,
    /// The face or edge.
    pub what: usize,
    /// The shape's frame: world from local.
    pub m: Mat4,
    /// The line or plane the pointer is read on (local).
    pub origin: Vec3,
    pub dir: Vec3,
    /// Where the pointer was on it when the drag began, and the value then.
    pub t0: f32,
    pub v0: f32,
    pub chamfer: bool,
    /// An edge's dot: the press on screen, the way "in" on screen (None
    /// until the pointer has gone 4 points when the bisector is seen end
    /// on), and mm per point there: the size follows the travel on screen.
    pub p0: [f32; 2],
    pub sdir: Option<[f32; 2]>,
    pub mm_pt: f32,
}

/// The pointer's ray in a shape's own frame.
fn local_ray(st: &AppState, m: &Mat4, p: [f32; 2]) -> (Vec3, Vec3) {
    let (o, d) = st.view().ray(p[0], p[1]);
    let inv = m.inverse();
    (inv.transform_point3(o), inv.transform_vector3(d).normalize_or_zero())
}

/// The parameter along a line nearest a ray.
fn closest_t(o: Vec3, d: Vec3, ro: Vec3, rd: Vec3) -> Option<f32> {
    let w = o - ro;
    let (a, b, c, dd, e) = (d.dot(d), d.dot(rd), rd.dot(rd), d.dot(w), rd.dot(w));
    let den = a * c - b * b;
    (den.abs() > 1e-9).then(|| (b * e - c * dd) / den)
}

/// The cage's planes of a Cube (its plain box when it has no cage).
pub fn planes_of(sh: &Shape) -> [Plane; 6] {
    sh.cage_planes().unwrap_or_else(|| cage::box_planes(sh.size))
}

impl AppState {
    /// The SDF tab in Face or Edge mode: the picked Cube's faces or edges.
    pub fn sdf_parts_mode(&self) -> bool {
        self.workspace == Workspace::Sdf && matches!(self.sel_mode, SelMode::Face | SelMode::Edge)
    }

    /// The picked shape when it is a Cube: its object, node, shape, frame.
    pub fn sdf_cube(&self) -> Option<(FeatureId, NodeId, Shape, Mat4)> {
        let (f, n) = self.sdf_picked()?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        (sh.kind == PrimKind::Box).then(|| (f.id, n, sh, node_world(f, scene, n)))
    }

    /// The Cube under the pointer (a shape picked there that is a Cube).
    fn cube_at(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, Shape, Mat4, Option<Vec3>)> {
        let (id, n) = self.sdf_pick_at(p)?;
        let f = self.doc.feature(id)?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        let m = node_world(f, scene, n);
        let hit = self.pick_mesh(p, None).map(|h| m.inverse().transform_point3(h.point));
        Some((id, n, sh, m, hit))
    }

    /// The face of a Cube under the pointer.
    fn face_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let (id, n, sh, _, hit) = self.cube_at(p)?;
        (sh.kind == PrimKind::Box).then_some(())?;
        Some((id, n, cage::face_at(&planes_of(&sh), hit?)))
    }

    /// The edge of a Cube nearest the pointer on screen (seen edges only),
    /// within 14 points: on the picked Cube first, else the Cube under it.
    fn edge_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let near = |id: FeatureId, n: NodeId, sh: &Shape, m: &Mat4, reach: f32| -> Option<(f32, usize)> {
            let pl = planes_of(sh);
            let eye = m.inverse().transform_point3(self.view().eye);
            let mut best: Option<(f32, usize)> = None;
            for e in 0..12 {
                let [a, b] = cage::edge_faces(e);
                let [x, y] = cage::edge_ends(&pl, e)?;
                let mid = (x + y) * 0.5;
                let seen = |f: usize| Vec3::new(pl[f][0], pl[f][1], pl[f][2]).dot(eye - mid) > 0.0;
                if !seen(a) && !seen(b) {
                    continue;
                }
                let (Some(sa), Some(sb)) = (self.view().project(m.transform_point3(x)), self.view().project(m.transform_point3(y))) else { continue };
                let d = crate::gizmo::dist_seg(egui::pos2(p[0], p[1]), egui::pos2(sa[0], sa[1]), egui::pos2(sb[0], sb[1]));
                if d < reach && best.map(|b| d < b.0).unwrap_or(true) {
                    best = Some((d, e));
                }
            }
            let _ = (id, n);
            best
        };
        if let Some((id, n, sh, m)) = self.sdf_cube() {
            if let Some((_, e)) = near(id, n, &sh, &m, 14.0) {
                return Some((id, n, e));
            }
        }
        let (id, n, sh, m, _) = self.cube_at(p)?;
        (sh.kind == PrimKind::Box).then_some(())?;
        near(id, n, &sh, &m, 40.0).map(|(_, e)| (id, n, e))
    }

    /// A click in Face or Edge mode: the face or edge under the pointer
    /// (its Cube picked), else nothing.
    pub fn sdf_part_click(&mut self, p: [f32; 2]) {
        let got = if self.sel_mode == SelMode::Face { self.face_under(p) } else { self.edge_under(p) };
        match got {
            Some((id, n, k)) => {
                self.sdf_sel = Some((id, n));
                self.selection = vec![id];
                if self.sel_mode == SelMode::Face {
                    self.sdf_face = Some(k);
                } else {
                    self.sdf_edge = Some(k);
                    self.sdf_chamfer = self.sdf_cube().map(|c| c.2.edge_radius(k) < 0.0).unwrap_or(self.sdf_chamfer);
                }
            }
            None => {
                if let Some((id, n)) = self.sdf_pick_at(p) {
                    // a shape with no faces or edges of its own here
                    self.sdf_sel = Some((id, n));
                    self.selection = vec![id];
                    self.toast("Faces and edges: on a Cube only", false);
                }
                self.sdf_face = None;
                self.sdf_edge = None;
            }
        }
    }

    /// The face or edge under the pointer (drawn lit).
    pub fn sdf_part_hover(&mut self, p: Option<[f32; 2]>) {
        let h = p.and_then(|p| if self.sel_mode == SelMode::Face { self.face_under(p) } else { self.edge_under(p) });
        self.sdf_hover_part = h.map(|(id, n, k)| (id, n, k));
    }

    /// The picked face's or edge's handles in the world: (handle, from, to).
    pub fn sdf_part_handles(&self) -> Vec<(Handle, DVec3, DVec3)> {
        let mut out = vec![];
        if !self.sdf_parts_mode() {
            return out;
        }
        let Some((_, _, sh, m)) = self.sdf_cube() else { return out };
        let pl = planes_of(&sh);
        let w = |v: Vec3| m.transform_point3(v).as_dvec3();
        if self.sel_mode == SelMode::Face {
            if let Some(f) = self.sdf_face {
                let (Some(mid), Some(cs)) = (cage::face_middle(&pl, f), cage::face_corners(&pl, f)) else { return out };
                let axis = m.transform_vector3(cage::axis_of(f)).as_dvec3().normalize_or_zero();
                let tip = crate::gizmo::push_tip(&self.view(), w(mid), axis);
                out.push((Handle::SdfMove, w(mid), tip));
                out.push((Handle::SdfScale, w(mid), w(mid + (cs[0] - mid) * 0.6)));
            }
        } else if let Some(e) = self.sdf_edge {
            let Some([a, b]) = cage::edge_ends(&pl, e) else { return out };
            let mid = (a + b) * 0.5;
            let r = sh.edge_radius(e).abs().min(cage::edge_max(&pl, e));
            out.push((Handle::SdfEdge, w(mid), w(mid + cage::edge_inward(&pl, e) * r)));
        }
        out
    }

    pub fn begin_sdf_part_drag(&mut self, h: Handle, p: [f32; 2]) {
        let Some((id, n, sh, m)) = self.sdf_cube() else { return };
        let pl = planes_of(&sh);
        let (ro, rd) = local_ray(self, &m, p);
        let c = sh.cage.unwrap_or_default();
        let d = match h {
            Handle::SdfMove => {
                let Some(f) = self.sdf_face else { return };
                let Some(mid) = cage::face_middle(&pl, f) else { return };
                let dir = cage::axis_of(f);
                let Some(t0) = closest_t(mid, dir, ro, rd) else { return };
                CageDrag { handle: h, id, node: n, what: f, m, origin: mid, dir, t0, v0: c.moves[f], chamfer: false, p0: p, sdir: None, mm_pt: 0.0 }
            }
            Handle::SdfScale => {
                let Some(f) = self.sdf_face else { return };
                let Some(mid) = cage::face_middle(&pl, f) else { return };
                let nrm = Vec3::new(pl[f][0], pl[f][1], pl[f][2]);
                let k = nrm.dot(rd);
                if k.abs() < 1e-5 {
                    return;
                }
                let x = ro + rd * ((pl[f][3] - nrm.dot(ro)) / k);
                CageDrag { handle: h, id, node: n, what: f, m, origin: mid, dir: nrm, t0: (x - mid).length().max(1e-3), v0: c.scales[f], chamfer: false, p0: p, sdir: None, mm_pt: 0.0 }
            }
            Handle::SdfEdge => {
                let Some(e) = self.sdf_edge else { return };
                let Some([a, b]) = cage::edge_ends(&pl, e) else { return };
                let mid = (a + b) * 0.5;
                let dir = cage::edge_inward(&pl, e);
                let r = sh.edge_radius(e);
                let chamfer = if r != 0.0 { r < 0.0 } else { self.sdf_chamfer };
                // the bisector on screen: 1 mm in, in points
                let v = self.view();
                let (wm, wd) = (m.transform_point3(mid), m.transform_vector3(dir));
                let scale = wd.length().max(1e-6);
                let mm_pt = v.pixel_size_at((wm - v.eye).length()) / scale;
                let sdir = match (v.project(wm), v.project(wm + wd / scale * mm_pt * 20.0)) {
                    (Some(a), Some(b)) => {
                        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                        let l = dx.hypot(dy);
                        // seen end on (under a third of the travel): the
                        // pointer's first way is "in"
                        (l > 20.0 / 3.0).then(|| [dx / l, dy / l])
                    }
                    _ => None,
                };
                CageDrag { handle: h, id, node: n, what: e, m, origin: mid, dir, t0: 0.0, v0: r.abs().min(cage::edge_max(&pl, e)), chamfer, p0: p, sdir, mm_pt }
            }
            _ => return,
        };
        self.begin_live(match h {
            Handle::SdfMove => "Move face",
            Handle::SdfScale => "Scale face",
            _ if d.chamfer => "Chamfer edge",
            _ => "Bevel edge",
        });
        self.sdf_part_drag = Some(d);
    }

    pub fn update_sdf_part_drag(&mut self, p: [f32; 2], ctrl: bool) {
        let Some(d) = self.sdf_part_drag.clone() else { return };
        let (ro, rd) = local_ray(self, &d.m, p);
        let snap = self.settings.snap && !self.snap_off;
        let Some(sh0) = self.sdf_cube().map(|c| c.2) else { return };
        let mut sh = sh0.clone();
        match d.handle {
            Handle::SdfMove => {
                let Some(t) = closest_t(d.origin, d.dir, ro, rd) else { return };
                let mut v = d.v0 + t - d.t0;
                if snap {
                    v = (v * 2.0).round() * 0.5;
                }
                let mut c = sh.cage.unwrap_or_default();
                c.moves[d.what] = v;
                if c.planes(sh.size).is_none() {
                    return;
                }
                sh.cage = Some(c);
                self.gizmo_readout = Some(format!("Move {}{} mm", if v >= 0.0 { "+" } else { "−" }, crate::widgets::fmt_mm(v.abs())));
            }
            Handle::SdfScale => {
                let k = d.dir.dot(rd);
                if k.abs() < 1e-5 {
                    return;
                }
                // on the face's plane as it is when the drag began
                let pd = d.dir.dot(d.origin);
                let x = ro + rd * ((pd - d.dir.dot(ro)) / k);
                let mut s = (d.v0 * (x - d.origin).length() / d.t0).clamp(0.05, 4.0);
                if snap {
                    s = (s * 100.0).round() / 100.0;
                }
                let mut c = sh.cage.unwrap_or_default();
                c.scales[d.what] = s;
                if c.planes(sh.size).is_none() {
                    return;
                }
                sh.cage = Some(c);
                self.gizmo_readout = Some(format!("Scale {:.0} %", s * 100.0));
            }
            Handle::SdfEdge => {
                let (dx, dy) = (p[0] - d.p0[0], p[1] - d.p0[1]);
                let sdir = match d.sdir {
                    Some(s) => s,
                    None if dx.hypot(dy) > 4.0 => {
                        let l = dx.hypot(dy);
                        let s = [dx / l, dy / l];
                        if let Some(x) = self.sdf_part_drag.as_mut() {
                            x.sdir = Some(s);
                        }
                        s
                    }
                    None => [0.0, 0.0],
                };
                let travel = dx * sdir[0] + dy * sdir[1];
                let max = cage::edge_max(&planes_of(&sh), d.what);
                let mut r = (d.v0 + travel * d.mm_pt).clamp(0.0, max);
                // Ctrl is the chamfer here, not "no snapping"
                if self.settings.snap {
                    r = (r * 10.0).round() / 10.0;
                }
                let chamfer = d.chamfer != ctrl;
                self.sdf_chamfer = chamfer;
                sh.set_edge(d.what, if chamfer { -r } else { r });
                self.gizmo_readout = Some(format!("{} {} mm", if chamfer { "Chamfer" } else { "Bevel" }, crate::widgets::fmt_mm(r)));
            }
            _ => return,
        }
        if sh.cage.map(|c| c.is_box()).unwrap_or(false) {
            sh.cage = None;
        }
        let (id, nid) = (d.id, d.node);
        self.live(|doc| put_shape(doc, id, nid, sh));
        self.sdf_tick();
    }

    pub fn end_sdf_part_drag(&mut self) {
        if self.sdf_part_drag.take().is_none() {
            return;
        }
        self.gizmo_readout = None;
        self.end_live();
        self.mesh_gen += 1;
    }

    /// The picked Cube changed by a control of its window (live: one undo
    /// step when the slider is let go).
    pub fn sdf_cube_edit(&mut self, label: &str, live: bool, f: impl FnOnce(&mut Shape)) -> bool {
        let Some((id, n, mut sh, _)) = self.sdf_cube() else { return false };
        f(&mut sh);
        if let Some(c) = sh.cage {
            if c.is_box() {
                sh.cage = None;
            } else if c.planes(sh.size).is_none() {
                self.toast("The faces would cross: not taken", true);
                return false;
            }
        }
        if live {
            self.begin_live(label);
            self.live(|doc| put_shape(doc, id, n, sh));
        } else {
            self.edit(label, |doc| put_shape(doc, id, n, sh));
        }
        true
    }
}

fn put_shape(doc: &mut nurbs_kernel::Doc, id: FeatureId, n: NodeId, sh: Shape) {
    if let Some(s) = doc.feature_mut(id).and_then(|ft| ft.mesh.as_mut()).and_then(|m| m.make_mut().sdf.as_mut()).and_then(|md| md.scene.node_mut(n)).and_then(|x| x.shape_mut()) {
        *s = sh;
    }
}

/// The face's corners and the edges' ends in the world, for drawing.
pub fn cube_lines(sh: &Shape, m: &Mat4) -> ([[DVec3; 4]; 6], [[DVec3; 2]; 12]) {
    let pl = planes_of(sh);
    let w = |v: Vec3| m.transform_point3(v).as_dvec3();
    let faces = std::array::from_fn(|f| cage::face_corners(&pl, f).map(|c| c.map(w)).unwrap_or([DVec3::ZERO; 4]));
    let edges = std::array::from_fn(|e| cage::edge_ends(&pl, e).map(|c| c.map(w)).unwrap_or([DVec3::ZERO; 2]));
    (faces, edges)
}

/// A Cube's cage, moves and scales left as they are (for `Cage` users
/// outside this module).
pub fn cage_of(sh: &Shape) -> Cage {
    sh.cage.unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use nurbs_kernel::client::Kernel;
    use nurbs_kernel::Doc;

    fn cube() -> (AppState, FeatureId) {
        let mut st = AppState::new(Doc::default(), "t", Kernel::start(None));
        st.set_workspace(Workspace::Sdf);
        st.sdf_add(PrimKind::Box);
        let id = st.sdf_target().unwrap();
        st.sdf_tick();
        (st, id)
    }

    fn top_y(st: &AppState, id: FeatureId) -> f32 {
        crate::meshes::world_bounds(st.doc.feature(id).unwrap()).expect("meshed").1.y
    }

    /// The top face moved up from the window: the mesh grows by as much,
    /// stays a Cube, comes back with one undo; the 12 edges' lines follow.
    #[test]
    fn a_face_moved_and_undone() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Face);
        assert_eq!(st.selection, vec![id], "the SDF object stays selected in Face mode");
        st.sdf_face = Some(2);
        let y0 = top_y(&st, id);
        assert!(st.sdf_cube_edit("Move face", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            c.moves[2] = 6.0;
            s.cage = Some(c);
        }));
        st.sdf_tick();
        let y1 = top_y(&st, id);
        assert!((y1 - y0 - 6.0).abs() < 0.6, "top {y0} → {y1}");
        let (_, _, sh, m) = st.sdf_cube().unwrap();
        let (_, edges) = cube_lines(&sh, &m);
        let high = edges.iter().flatten().map(|p| p.y as f32).fold(f32::MIN, f32::max);
        assert!((high - y1).abs() < 0.6, "the lines reach {high}, the mesh {y1}");
        // a face that would cross the one across is refused
        assert!(!st.sdf_cube_edit("Move face", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            c.moves[2] = -40.0;
            s.cage = Some(c);
        }));
        st.undo();
        st.sdf_tick();
        assert!((top_y(&st, id) - y0).abs() < 0.3, "undone");
        assert!(st.sdf_cube().unwrap().2.cage.is_none(), "back to the plain box");
    }

    /// The top face scaled to 50 %: its corners come in, the bottom stays.
    #[test]
    fn a_face_scaled() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Face);
        let (lo0, hi0) = crate::meshes::world_bounds(st.doc.feature(id).unwrap()).unwrap();
        assert!(st.sdf_cube_edit("Scale face", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            c.scales[2] = 0.5;
            s.cage = Some(c);
        }));
        st.sdf_tick();
        let (_, _, sh, m) = st.sdf_cube().unwrap();
        let (faces, _) = cube_lines(&sh, &m);
        let w = faces[2].iter().map(|p| p.x as f32).fold(f32::MIN, f32::max) - faces[2].iter().map(|p| p.x as f32).fold(f32::MAX, f32::min);
        assert!((w - (hi0.x - lo0.x) * 0.5).abs() < 0.3, "the top's width {w}");
        let (lo1, hi1) = crate::meshes::world_bounds(st.doc.feature(id).unwrap()).unwrap();
        assert!((lo1.y - lo0.y).abs() < 0.3 && (hi1.y - hi0.y).abs() < 0.3, "same height");
        assert!((hi1.x - hi0.x).abs() < 0.4, "the bottom keeps the width");
    }

    /// One edge bevelled, another chamfered: their values, the others sharp,
    /// and the distance at the bevelled corner of the box is outside.
    #[test]
    fn an_edge_bevelled_and_one_chamfered() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Edge);
        st.sdf_edge = Some(0);
        assert!(st.sdf_cube_edit("Bevel edge", false, |s| s.set_edge(0, 3.0)));
        let e = cage::edge_between(0, 4).unwrap();
        assert!(st.sdf_cube_edit("Chamfer edge", false, |s| s.set_edge(e, -2.0)));
        st.sdf_tick();
        let (_, _, sh, _) = st.sdf_cube().unwrap();
        let r: Vec<f32> = (0..12).map(|k| sh.edge_radius(k)).collect();
        assert_eq!(r[0], 3.0);
        assert_eq!(r[e], -2.0);
        assert_eq!(r.iter().filter(|v| **v == 0.0).count(), 10, "{r:?}");
        let f = st.doc.feature(id).unwrap();
        let model = crate::sdf::model_of(f).unwrap();
        let prog = forme_core::compile(&model.built_scene());
        let n = crate::sdf::shapes(&model.scene)[0];
        let nd = model.scene.node(n).unwrap();
        let s = sh.size;
        // the top / front edge's sharp corner point is cut off
        let at = nd.transform.pos + nd.transform.rot * Vec3::new(0.0, s.y, s.z);
        assert!(prog.dist(at) > 0.5, "bevelled: {}", prog.dist(at));
        // the top / back one is not
        let at = nd.transform.pos + nd.transform.rot * Vec3::new(0.0, s.y, -s.z);
        assert!(prog.dist(at).abs() < 0.05, "sharp: {}", prog.dist(at));
    }
}
