//! The SDF tab's Cylinder, face by face and rim by rim (Romain, 8 Dec.
//! 2026, 10 h 08: "implémente le mode component présent sur le Cube sur le
//! Cylindre aussi"). The same gestures as the Cube's (`sdf_cage.rs`):
//! - Face mode: its Top, Bottom (the caps) and Side. A cap's arrow moves it
//!   along the Cylinder's axis (the other cap stays), its square scales it
//!   (a cone: the engine's taper); the Side's arrow sets the radius.
//! - Edge mode: its two rims; the dot dragged in (or the rim itself) gives
//!   that rim its own Bevel or Chamfer (Ctrl swaps them).
//! A Cylinder has no corners (Vertex mode picks nothing on it), and no
//! Knife or Extrude yet.

use crate::sdf::{node_world, scene_of};
use crate::sdf_cage::{combo, CageDrag};
use crate::state::{AppState, Handle, SelMode};
use forme_core::{NodeId, PrimKind, Shape, Transform};
use glam::{DVec3, Mat4, Vec3};
use nurbs_kernel::FeatureId;

pub const FACE_NAMES: [&str; 3] = ["Top", "Bottom", "Side"];
pub const RIM_NAMES: [&str; 2] = ["Top rim", "Bottom rim"];
const SEGS: usize = 48;

/// The radius of a Cylinder at height `y` (its taper: the top's radius is
/// the bottom's × (1 − taper)).
pub fn radius_at(sh: &Shape, y: f32) -> f32 {
    let hy = sh.size.y.max(1e-3);
    let t = (y / (2.0 * hy) + 0.5).clamp(0.0, 1.0);
    sh.size.x * (1.0 - sh.taper * t).max(0.05)
}

/// The radii of its bottom and top.
pub fn radii(sh: &Shape) -> (f32, f32) {
    (radius_at(sh, -sh.size.y), radius_at(sh, sh.size.y))
}

/// The points round a rim (local): 0 the top, 1 the bottom.
pub fn rim(sh: &Shape, e: usize) -> Vec<Vec3> {
    let y = if e == 0 { sh.size.y } else { -sh.size.y };
    let r = radius_at(sh, y);
    (0..SEGS).map(|i| {
        let a = i as f32 / SEGS as f32 * std::f32::consts::TAU;
        Vec3::new(r * a.cos(), y, r * a.sin())
    }).collect()
}

/// Whether a rim's point is seen: its cap or the side there faces the eye.
pub fn rim_seen(eye: Vec3, p: Vec3, top: bool) -> bool {
    let radial = Vec3::new(p.x, 0.0, p.z);
    radial.dot(eye - p) > 0.0 || (if top { 1.0 } else { -1.0 }) * (eye.y - p.y) > 0.0
}

/// The way across the axis towards the eye (local; +X seen from straight
/// above or below).
fn towards(eye: Vec3) -> Vec3 {
    let v = Vec3::new(eye.x, 0.0, eye.z);
    if v.length() < 1e-4 { Vec3::X } else { v.normalize() }
}

/// The largest bevel a rim takes.
pub fn rim_max(sh: &Shape, e: usize) -> f32 {
    let y = if e == 0 { sh.size.y } else { -sh.size.y };
    radius_at(sh, y).min(sh.size.y) * 0.98
}

/// The rim's dot: its point facing the eye and its way in (local).
pub fn rim_dot(sh: &Shape, e: usize, eye: Vec3) -> (Vec3, Vec3) {
    let y = if e == 0 { sh.size.y } else { -sh.size.y };
    let d = towards(eye);
    let at = d * radius_at(sh, y) + Vec3::Y * y;
    let inward = (-d + Vec3::Y * if e == 0 { -1.0 } else { 1.0 }).normalize();
    (at, inward)
}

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

/// A Cylinder's shape and its node's place written back.
pub fn put_cyl(doc: &mut nurbs_kernel::Doc, id: FeatureId, n: NodeId, sh: Shape, xf: Transform) {
    if let Some(x) = crate::common::sdf_node_mut(doc, id, n) {
        x.transform = xf;
        if let Some(s) = x.shape_mut() {
            *s = sh;
        }
    }
}

impl AppState {
    /// The picked shape when it is a Cylinder: its object, node, shape,
    /// node's place and frame.
    pub fn sdf_cyl(&self) -> Option<(FeatureId, NodeId, Shape, Transform, Mat4)> {
        let (f, n) = self.sdf_picked()?;
        let scene = scene_of(f)?;
        let nd = scene.node(n)?;
        let sh = nd.shape()?.clone();
        (sh.kind == PrimKind::Cylinder).then(|| (f.id, n, sh, nd.transform, node_world(f, scene, n)))
    }

    /// The Cylinder under the pointer, with the hit point (local).
    fn cyl_at(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, Shape, Mat4, Option<Vec3>)> {
        let (id, n) = self.sdf_pick_at(p)?;
        let f = self.doc.feature(id)?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        (sh.kind == PrimKind::Cylinder).then_some(())?;
        let m = node_world(f, scene, n);
        let hit = self.pick_mesh(p, None).map(|h| m.inverse().transform_point3(h.point));
        Some((id, n, sh, m, hit))
    }

    /// The Cylinder's face under the pointer: 0 Top, 1 Bottom, 2 Side.
    pub fn cyl_face_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let (id, n, sh, _, hit) = self.cyl_at(p)?;
        let q = hit?;
        let dy = q.y.abs() - sh.size.y;
        let dr = Vec3::new(q.x, 0.0, q.z).length() - radius_at(&sh, q.y);
        Some((id, n, if dy > dr { if q.y > 0.0 { 0 } else { 1 } } else { 2 }))
    }

    /// The rim nearest the pointer on screen (seen parts only): of the
    /// picked Cylinder within 14 points, else of the one under it.
    pub fn cyl_edge_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let near = |sh: &Shape, m: &Mat4, reach: f32| -> Option<(f32, usize)> {
            let eye = m.inverse().transform_point3(self.view().eye);
            let mut best: Option<(f32, usize)> = None;
            for e in 0..2 {
                let pts = rim(sh, e);
                for i in 0..SEGS {
                    let (a, b) = (pts[i], pts[(i + 1) % SEGS]);
                    if !rim_seen(eye, (a + b) * 0.5, e == 0) {
                        continue;
                    }
                    let (Some(sa), Some(sb)) = (self.view().project(m.transform_point3(a)), self.view().project(m.transform_point3(b))) else { continue };
                    let d = crate::gizmo::dist_seg(egui::pos2(p[0], p[1]), egui::pos2(sa[0], sa[1]), egui::pos2(sb[0], sb[1]));
                    if d < reach && best.map(|x| d < x.0).unwrap_or(true) {
                        best = Some((d, e));
                    }
                }
            }
            best
        };
        if let Some((id, n, sh, _, m)) = self.sdf_cyl() {
            if let Some((_, e)) = near(&sh, &m, 14.0) {
                return Some((id, n, e));
            }
        }
        let (id, n, sh, m, _) = self.cyl_at(p)?;
        near(&sh, &m, 40.0).map(|(_, e)| (id, n, e))
    }

    /// A Cylinder's parts converted (Maya's Convert Selection): faces to
    /// their rims, rims to their faces; Object mode: all of them.
    pub fn cyl_convert(&mut self, from: SelMode, to: SelMode) -> Vec<usize> {
        let mut out: Vec<usize> = vec![];
        let mut add = |k: usize| {
            if !out.contains(&k) {
                out.push(k);
            }
        };
        match (from, to) {
            (SelMode::Object, SelMode::Face) | (SelMode::Vertex, SelMode::Face) => (0..3).for_each(&mut add),
            (SelMode::Object, SelMode::Edge) | (SelMode::Vertex, SelMode::Edge) => (0..2).for_each(&mut add),
            (SelMode::Face, SelMode::Edge) => {
                for f in self.sdf_faces.clone() {
                    match f {
                        0 => add(0),
                        1 => add(1),
                        _ => {
                            add(0);
                            add(1);
                        }
                    }
                }
            }
            (SelMode::Edge, SelMode::Face) => {
                for e in self.sdf_edges.clone() {
                    add(e);
                    add(2);
                }
            }
            _ => {}
        }
        out
    }

    /// The picked Cylinder's handles in the world: (handle, from, to).
    pub fn cyl_handles(&self) -> Vec<(Handle, DVec3, DVec3)> {
        let mut out = vec![];
        let Some((_, _, sh, _, m)) = self.sdf_cyl() else { return out };
        let w = |v: Vec3| m.transform_point3(v).as_dvec3();
        let eye = m.inverse().transform_point3(self.view().eye);
        match self.sel_mode {
            SelMode::Face => {
                let Some(f) = self.sdf_face().filter(|f| *f < 3) else { return out };
                if f < 2 {
                    let y = if f == 0 { sh.size.y } else { -sh.size.y };
                    let mid = Vec3::Y * y;
                    let axis = m.transform_vector3(Vec3::Y * if f == 0 { 1.0 } else { -1.0 }).as_dvec3().normalize_or_zero();
                    out.push((Handle::SdfMove, w(mid), crate::gizmo::push_tip(&self.view(), w(mid), axis)));
                    // the square across the view, on the cap's rim side
                    let v = towards(eye);
                    let across = Vec3::new(-v.z, 0.0, v.x);
                    out.push((Handle::SdfScale, w(mid), w(mid + across * radius_at(&sh, y) * 0.6)));
                } else {
                    let d = towards(eye);
                    let at = d * radius_at(&sh, 0.0);
                    let axis = m.transform_vector3(d).as_dvec3().normalize_or_zero();
                    out.push((Handle::SdfMove, w(at), crate::gizmo::push_tip(&self.view(), w(at), axis)));
                }
            }
            SelMode::Edge => {
                let Some(e) = self.sdf_edge().filter(|e| *e < 2) else { return out };
                let (at, inward) = rim_dot(&sh, e, eye);
                let r = sh.edge_radius(e).abs().min(rim_max(&sh, e));
                out.push((Handle::SdfEdge, w(at), w(at + inward * r)));
            }
            _ => {}
        }
        out
    }

    /// A drag on a handle of the picked Cylinder.
    pub fn begin_cyl_drag(&mut self, h: Handle, p: [f32; 2]) {
        let Some((id, n, sh, xf, m)) = self.sdf_cyl() else { return };
        let (ro, rd) = local_ray(self, &m, p);
        let eye = m.inverse().transform_point3(self.view().eye);
        let base = |what: usize, origin: Vec3, dir: Vec3, t0: f32, v0: f32| CageDrag {
            handle: h,
            id,
            node: n,
            what,
            m,
            origin,
            dir,
            t0,
            v0,
            cage0: Default::default(),
            edges0: [0.0; 12],
            chamfer: false,
            p0: p,
            sdir: None,
            mm_pt: 0.0,
            cyl: Some((sh.clone(), xf)),
            pts: None,
        };
        let d = match h {
            Handle::SdfMove => {
                let Some(f) = self.sdf_face().filter(|f| *f < 3) else { return };
                let (mid, dir, v0) = if f < 2 {
                    let s = if f == 0 { 1.0 } else { -1.0 };
                    (Vec3::Y * s * sh.size.y, Vec3::Y * s, 0.0)
                } else {
                    let d = towards(eye);
                    (d * radius_at(&sh, 0.0), d, sh.size.x)
                };
                let Some(t0) = closest_t(mid, dir, ro, rd) else { return };
                base(f, mid, dir, t0, v0)
            }
            Handle::SdfScale => {
                let Some(f) = self.sdf_face().filter(|f| *f < 2) else { return };
                let y = if f == 0 { sh.size.y } else { -sh.size.y };
                if rd.y.abs() < 1e-5 {
                    return;
                }
                let mid = Vec3::Y * y;
                let x = ro + rd * ((y - ro.y) / rd.y);
                base(f, mid, Vec3::Y, (x - mid).length().max(1e-3), 1.0)
            }
            Handle::SdfEdge => {
                let Some(e) = self.sdf_edge().filter(|e| *e < 2) else { return };
                let (at, dir) = rim_dot(&sh, e, eye);
                let r = sh.edge_radius(e);
                let chamfer = if r != 0.0 { r < 0.0 } else { self.sdf_chamfer };
                let v = self.view();
                let (wm, wd) = (m.transform_point3(at), m.transform_vector3(dir));
                let scale = wd.length().max(1e-6);
                let mm_pt = v.pixel_size_at((wm - v.eye).length()) / scale;
                let sdir = match (v.project(wm), v.project(wm + wd / scale * mm_pt * 20.0)) {
                    (Some(a), Some(b)) => {
                        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                        let l = dx.hypot(dy);
                        (l > 20.0 / 3.0).then(|| [dx / l, dy / l])
                    }
                    _ => None,
                };
                CageDrag { chamfer, sdir, mm_pt, ..base(e, at, dir, 0.0, r.abs().min(rim_max(&sh, e))) }
            }
            _ => return,
        };
        let many = match self.sel_mode {
            SelMode::Edge => self.sdf_edges.len(),
            _ => self.sdf_faces.len(),
        } > 1;
        self.begin_live(match h {
            Handle::SdfMove if d.what == 2 => "Cylinder radius",
            Handle::SdfMove if many => "Move faces",
            Handle::SdfMove => "Move face",
            Handle::SdfScale => "Scale face",
            _ if d.chamfer => if many { "Chamfer rims" } else { "Chamfer rim" },
            _ => if many { "Bevel rims" } else { "Bevel rim" },
        });
        self.sdf_part_drag = Some(d);
    }

    pub fn update_cyl_drag(&mut self, p: [f32; 2], ctrl: bool) {
        let Some(d) = self.sdf_part_drag.clone() else { return };
        let Some((sh0, xf0)) = d.cyl.clone() else { return };
        let (ro, rd) = local_ray(self, &d.m, p);
        let snap = self.settings.snap && !self.snap_off;
        let mut sh = sh0.clone();
        let mut xf = xf0;
        let (rb0, rt0) = radii(&sh0);
        match d.handle {
            Handle::SdfMove if d.what == 2 => {
                // the Side: the radius (the cone's ratio kept)
                let Some(t) = closest_t(d.origin, d.dir, ro, rd) else { return };
                let r0 = radius_at(&sh0, 0.0);
                let mut r = (r0 + t - d.t0).max(0.25);
                if snap {
                    r = ((r * 2.0).round() * 0.5).max(0.25);
                }
                sh.size.x = sh0.size.x * r / r0.max(1e-4);
                self.gizmo_readout = Some(format!("Ø {} mm", crate::widgets::fmt_mm(r * 2.0)));
            }
            Handle::SdfMove => {
                let Some(t) = closest_t(d.origin, d.dir, ro, rd) else { return };
                let mut dv = t - d.t0;
                if snap {
                    dv = (dv * 2.0).round() * 0.5;
                }
                // each picked cap out along its own way by as much; the
                // other cap stays
                let caps: Vec<usize> = self.sdf_faces.iter().copied().filter(|f| *f < 2).collect();
                let hy = sh0.size.y + dv * 0.5 * caps.len() as f32;
                if hy < 0.25 {
                    return;
                }
                let mut shift = 0.0;
                for f in &caps {
                    shift += if *f == 0 { dv * 0.5 } else { -dv * 0.5 };
                }
                sh.size.y = hy;
                xf.pos = xf0.pos + xf0.rot * (Vec3::Y * shift * xf0.scale);
                self.gizmo_readout = Some(format!("Move {}{} mm", if dv >= 0.0 { "+" } else { "−" }, crate::widgets::fmt_mm(dv.abs())));
            }
            Handle::SdfScale => {
                if rd.y.abs() < 1e-5 {
                    return;
                }
                let x = ro + rd * ((d.origin.y - ro.y) / rd.y);
                let mut s = ((x - d.origin).length() / d.t0).clamp(0.05, 4.0);
                if snap {
                    s = (s * 100.0).round() / 100.0;
                }
                let top = self.sdf_faces.contains(&0);
                let bottom = self.sdf_faces.contains(&1);
                let (rb, rt) = match (top, bottom) {
                    (true, true) => (rb0 * s, rt0 * s),
                    (true, false) => (rb0, rt0 * s),
                    _ => (rb0 * s, rt0),
                };
                set_radii(&mut sh, rb, rt);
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
                let mut r = (d.v0 + travel * d.mm_pt).clamp(0.0, rim_max(&sh0, d.what));
                if self.settings.snap {
                    r = (r * 10.0).round() / 10.0;
                }
                let chamfer = d.chamfer != ctrl;
                self.sdf_chamfer = chamfer;
                for e in self.sdf_edges.clone().into_iter().filter(|e| *e < 2) {
                    let r = r.min(rim_max(&sh0, e));
                    sh.set_edge(e, if chamfer { -r } else { r });
                }
                self.gizmo_readout = Some(format!("{} {} mm", if chamfer { "Chamfer" } else { "Bevel" }, crate::widgets::fmt_mm(r)));
            }
            _ => return,
        }
        let (id, nid) = (d.id, d.node);
        self.live(|doc| put_cyl(doc, id, nid, sh, xf));
        self.sdf_tick();
    }

    /// The picked Cylinder changed by its window (live: one undo step when
    /// the slider is let go).
    pub fn sdf_cyl_edit(&mut self, label: &str, live: bool, f: impl FnOnce(&mut Shape, &mut Transform)) -> bool {
        let Some((id, n, mut sh, mut xf, _)) = self.sdf_cyl() else { return false };
        f(&mut sh, &mut xf);
        if live {
            self.begin_live(label);
            self.live(|doc| put_cyl(doc, id, n, sh, xf));
        } else {
            self.edit(label, |doc| put_cyl(doc, id, n, sh, xf));
        }
        true
    }

    /// A click on a Cylinder's part (Face or Edge mode, Maya's combos).
    pub fn cyl_part_pick(&mut self, id: FeatureId, n: NodeId, k: usize, shift: bool, ctrl: bool) {
        if self.sdf_sel != Some((id, n)) {
            self.sdf_verts.clear();
            self.sdf_faces.clear();
            self.sdf_edges.clear();
            self.sdf_cells.clear();
        }
        self.sdf_sel = Some((id, n));
        self.selection = vec![id];
        self.sdf_extrude = None;
        self.sdf_cells.clear();
        let set = if self.sel_mode == SelMode::Edge { &mut self.sdf_edges } else { &mut self.sdf_faces };
        combo(set, k, shift, ctrl);
        if self.sel_mode == SelMode::Edge {
            self.sdf_chamfer = self.sdf_cyl().map(|c| c.2.edge_radius(k) < 0.0).unwrap_or(self.sdf_chamfer);
        }
    }
}

/// A Cylinder's bottom and top radii set (the taper follows).
pub fn set_radii(sh: &mut Shape, rb: f32, rt: f32) {
    let rb = rb.max(0.1);
    let rt = rt.max(rb * 0.05);
    sh.size.x = rb;
    sh.taper = 1.0 - rt / rb;
    if sh.taper.abs() < 1e-4 {
        sh.taper = 0.0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use nurbs_kernel::client::Kernel;
    use nurbs_kernel::Doc;

    fn cyl() -> (AppState, FeatureId) {
        let mut st = AppState::new(Doc::default(), "t", Kernel::start(None));
        st.set_workspace(crate::workspace::Workspace::Sdf);
        st.sdf_add(PrimKind::Cylinder);
        let id = st.sdf_sel.unwrap().0;
        (st, id)
    }

    #[test]
    fn a_cap_moved_a_cap_scaled_a_rim_bevelled() {
        let (mut st, _) = cyl();
        let (_, _, sh, xf, _) = st.sdf_cyl().unwrap();
        let (h0, y0) = (sh.size.y, xf.pos.y);
        st.set_sel_mode(SelMode::Face);
        st.sdf_faces = vec![0];
        // the top up by 4 from the window's rule: the bottom stays
        st.sdf_cyl_edit("Move face", false, |s, x| {
            s.size.y += 2.0;
            x.pos += x.rot * (Vec3::Y * 2.0 * x.scale);
        });
        let (_, _, sh, xf, _) = st.sdf_cyl().unwrap();
        assert!((sh.size.y - h0 - 2.0).abs() < 1e-4);
        assert!(((xf.pos.y - sh.size.y) - (y0 - h0)).abs() < 1e-3, "the bottom stays");
        // the top made half as wide: a cone
        st.sdf_cyl_edit("Scale face", false, |s, _| {
            let (rb, rt) = radii(s);
            set_radii(s, rb, rt * 0.5);
        });
        let (_, _, sh, _, _) = st.sdf_cyl().unwrap();
        let (rb, rt) = radii(&sh);
        assert!((rt - rb * 0.5).abs() < 1e-3);
        // the top rim chamfered, the bottom left sharp
        st.sdf_cyl_edit("Chamfer rim", false, |s, _| s.set_edge(0, -1.5));
        let (_, _, sh, _, _) = st.sdf_cyl().unwrap();
        assert!((sh.edge_radius(0) + 1.5).abs() < 1e-4 && sh.edge_radius(1) == 0.0);
        st.undo();
        let (_, _, sh, _, _) = st.sdf_cyl().unwrap();
        assert_eq!(sh.edge_radius(0), 0.0);
    }

    #[test]
    fn faces_and_rims_converted() {
        let (mut st, _) = cyl();
        st.set_sel_mode(SelMode::Face);
        st.sdf_faces = vec![2];
        assert_eq!(st.cyl_convert(SelMode::Face, SelMode::Edge), vec![0, 1]);
        st.sdf_edges = vec![1];
        assert_eq!(st.cyl_convert(SelMode::Edge, SelMode::Face), vec![1, 2]);
    }
}
