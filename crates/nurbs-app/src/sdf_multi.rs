//! Several SDF shapes picked at once in the object entered (Romain 12 Dec.,
//! 11 h 55: "Plusieurs formes prises en même temps dans un objet SDF"):
//! Maya's combos on its shapes (Shift toggles, Ctrl takes away, Ctrl +
//! Shift adds, the common `select.rs`), the rectangle over them, the gizmo
//! moving, turning and scaling them all about their middle, Delete,
//! Duplicate, Add / Carve / Intersect, the blend, the material, Mirror and
//! Array on all of them. `sdf_sel` stays the lead (the last picked: the
//! window's rows, its parts in Vertex / Edge / Face mode); `sdf_more` holds
//! the others, kept only while the lead is the one they were picked with
//! (`sdf_more_lead`): anything that picks one shape on its own drops them.

use crate::sdf::{frame_matrix, node_world, scale_shape, scene_of, shapes, SdfDrag};
use crate::state::{AppState, Handle, SelMode};
use forme_core::{Node, NodeId, NodeKind};
use glam::{DQuat, DVec3, Vec3};
#[cfg(test)]
use glam::Mat4;
#[cfg(test)]
use nurbs_kernel::Feature;
use nurbs_kernel::FeatureId;

impl AppState {
    /// Every shape picked, the lead first. In Vertex, Edge or Face mode the
    /// lead alone (its parts are worked on).
    pub fn sdf_all(&self) -> Vec<(FeatureId, NodeId)> {
        let Some((f, n)) = self.sdf_picked() else { return vec![] };
        let id = f.id;
        let mut out = vec![(id, n)];
        if self.sel_mode != SelMode::Object || self.sdf_more_lead != Some((id, n)) {
            return out;
        }
        let Some(scene) = scene_of(f) else { return out };
        for &(g, m) in &self.sdf_more {
            if g == id && scene.node(m).and_then(|x| x.shape()).is_some() && !out.contains(&(g, m)) {
                out.push((g, m));
            }
        }
        out
    }

    /// More than one shape picked.
    pub fn sdf_many(&self) -> bool {
        self.sdf_all().len() > 1
    }

    /// The others dropped once the lead is no longer the one they were
    /// picked with, or their shapes are gone (once per frame).
    pub(crate) fn sdf_more_clean(&mut self) {
        if self.sdf_more.is_empty() {
            return;
        }
        if self.sdf_sel.is_none() || self.sdf_sel != self.sdf_more_lead {
            self.sdf_more.clear();
            self.sdf_more_lead = None;
            return;
        }
        let keep: Vec<(FeatureId, NodeId)> = self.sdf_all().into_iter().skip(1).collect();
        if self.sel_mode == SelMode::Object {
            self.sdf_more = keep;
        }
    }

    /// The shapes picked in one object: the last is the lead, the others
    /// go with it; none: the object whole again.
    pub fn sdf_set_picked(&mut self, id: FeatureId, list: &[NodeId]) {
        match list.split_last() {
            Some((lead, rest)) => {
                self.sdf_sel = Some((id, *lead));
                self.sdf_more = rest.iter().map(|n| (id, *n)).collect();
                self.sdf_more_lead = if rest.is_empty() { None } else { Some((id, *lead)) };
                self.selection = vec![id];
                self.group_sel = None;
            }
            None => {
                self.sdf_sel = None;
                self.sdf_more.clear();
                self.sdf_more_lead = None;
                self.selection = vec![id];
            }
        }
    }

    /// The picked shapes of the object `id`, in the order they were picked
    /// (the lead last).
    fn picked_in(&self, id: FeatureId) -> Vec<NodeId> {
        let mut all: Vec<NodeId> = self.sdf_all().into_iter().filter(|(f, _)| *f == id).map(|(_, n)| n).collect();
        // the lead is first in `sdf_all`: last here
        if !all.is_empty() {
            all.rotate_left(1);
        }
        all
    }

    /// A Shift / Ctrl click on a shape of the object entered.
    pub fn sdf_pick_combo(&mut self, id: FeatureId, n: NodeId, shift: bool, ctrl: bool) {
        let mut list = self.picked_in(id);
        crate::select::combo(&mut list, n, shift, ctrl);
        self.sdf_set_picked(id, &list);
    }

    /// The rectangle in Object mode with an object entered: its shapes seen
    /// in the rectangle (rays through a grid of it) or whose middle is in
    /// it (a Carve shows no face of its own), with Maya's combos. False
    /// when no object is entered, or a plain rectangle takes none of its
    /// shapes (the objects then, as before).
    pub fn sdf_marquee(&mut self, a: [f32; 2], b: [f32; 2], shift: bool, ctrl: bool) -> bool {
        if self.sel_mode != SelMode::Object || !self.sdf_comp() {
            return false;
        }
        let Some((f, _)) = self.sdf_picked() else { return false };
        let id = f.id;
        let (lo, hi) = ([a[0].min(b[0]), a[1].min(b[1])], [a[0].max(b[0]), a[1].max(b[1])]);
        let mut got: Vec<NodeId> = vec![];
        let (w, h) = (hi[0] - lo[0], hi[1] - lo[1]);
        let (nx, ny) = (((w / 6.0).ceil() as usize).clamp(1, 120), ((h / 6.0).ceil() as usize).clamp(1, 120));
        for j in 0..=ny {
            for i in 0..=nx {
                let s = [lo[0] + w * i as f32 / nx as f32, lo[1] + h * j as f32 / ny as f32];
                if let Some((g, m)) = self.sdf_pick_at(s) {
                    if g == id && !got.contains(&m) {
                        got.push(m);
                    }
                }
            }
        }
        if let Some(f) = self.doc.feature(id) {
            if let Some(scene) = scene_of(f) {
                let v = self.view();
                let built = crate::sdf::built_shapes(f);
                for m in shapes(scene).into_iter().filter(|m| built.contains(m)) {
                    let c = node_world(f, scene, m).transform_point3(Vec3::ZERO);
                    if v.project(c).is_some_and(|s| s[0] >= lo[0] && s[0] <= hi[0] && s[1] >= lo[1] && s[1] <= hi[1]) && !got.contains(&m) {
                        got.push(m);
                    }
                }
            }
        }
        if got.is_empty() && !shift && !ctrl {
            return false;
        }
        let mut list = self.picked_in(id);
        crate::select::combo_all(&mut list, &got, shift, ctrl);
        self.sdf_set_picked(id, &list);
        true
    }

    /// The picked shapes' box in the lead's frame (R's cage, the pivot):
    /// each shape's own box, its corners carried into that frame.
    pub fn sdf_many_cage(&self) -> Option<crate::cage::CageBox> {
        let all = self.sdf_all();
        let (f, lead) = self.sdf_picked()?;
        let scene = scene_of(f)?;
        let (_, rot, _) = node_world(f, scene, lead).to_scale_rotation_translation();
        let frame = rot.as_dquat();
        let back = frame.inverse();
        let mut l = DVec3::splat(f64::MAX);
        let mut h = DVec3::splat(f64::MIN);
        for (_, n) in all {
            let Some(sh) = scene.node(n).and_then(|x| x.shape()) else { continue };
            let m = node_world(f, scene, n);
            let (lo, hi) = sh.local_bounds();
            for i in 0..8 {
                let c = Vec3::new(if i & 1 == 0 { lo.x } else { hi.x }, if i & 2 == 0 { lo.y } else { hi.y }, if i & 4 == 0 { lo.z } else { hi.z });
                let q = back * m.transform_point3(c).as_dvec3();
                l = l.min(q);
                h = h.max(q);
            }
        }
        (l.x <= h.x).then_some(crate::cage::CageBox { frame, lo: l, hi: h })
    }

    /// The gizmo's place for several shapes: the middle of their box.
    pub fn sdf_many_pivot(&self) -> Option<DVec3> {
        let c = self.sdf_many_cage()?;
        Some(c.frame * ((c.lo + c.hi) * 0.5))
    }

    /// The picked shapes changed together (one undo step, or live).
    pub fn sdf_edit_all(&mut self, label: &str, live: bool, f: impl Fn(&mut Node)) {
        let ts = self.sdf_all();
        if ts.is_empty() {
            return;
        }
        let apply = |d: &mut nurbs_kernel::Doc| {
            for (id, n) in &ts {
                if let Some(node) = crate::common::sdf_node_mut(d, *id, *n) {
                    f(node);
                }
            }
        };
        if live {
            self.begin_live(label);
            self.live(apply);
        } else {
            self.edit(label, apply);
        }
    }

    /// Del with several shapes picked: all of them leave their object in
    /// one step (all its shapes: the object goes).
    pub fn sdf_delete_many(&mut self) -> bool {
        let all = self.sdf_all();
        if all.len() < 2 {
            return false;
        }
        let id = all[0].0;
        let total = self.doc.feature(id).and_then(scene_of).map(|s| shapes(s).len()).unwrap_or(0);
        let drop_picks = |st: &mut AppState| {
            st.sdf_sel = None;
            st.sdf_more.clear();
            st.sdf_more_lead = None;
        };
        if all.len() >= total {
            drop_picks(self);
            self.selection = vec![id];
            self.delete_selected();
            return true;
        }
        let ns: Vec<NodeId> = all.iter().map(|x| x.1).collect();
        self.edit(&format!("Delete {} shapes", ns.len()), |d| {
            if let Some(md) = crate::common::sdf_model_mut(d, id) {
                for n in &ns {
                    let at = md.shapes().iter().position(|x| x == n);
                    md.scene.remove(*n);
                    // the marker stays after the same shapes
                    if let (Some(m), Some(at)) = (md.marker, at) {
                        if at < m {
                            md.marker = Some(m - 1);
                        }
                    }
                }
            }
        });
        // after the edit, so its undo gives the shapes back picked
        drop_picks(self);
        self.selection = vec![id];
        self.toast(&format!("{} shapes deleted", ns.len()), false);
        true
    }

    /// Ctrl + D with several shapes picked: each copied in place, the
    /// copies picked (one undo step).
    pub fn sdf_duplicate_many(&mut self) -> bool {
        let all = self.sdf_all();
        if all.len() < 2 {
            return false;
        }
        let id = all[0].0;
        let order = self.picked_in(id);
        let mut made: Vec<(NodeId, NodeId)> = vec![];
        self.edit(&format!("Duplicate {} shapes", order.len()), |d| {
            if let Some(md) = crate::common::sdf_model_mut(d, id) {
                for n in &order {
                    let at = md.shapes().iter().position(|x| x == n);
                    if let Some(m) = md.scene.duplicate(*n) {
                        made.push((*n, m));
                        if let (Some(k), Some(at)) = (md.marker, at) {
                            if at < k {
                                md.marker = Some(k + 1);
                            }
                        }
                    }
                }
            }
        });
        if made.is_empty() {
            return true;
        }
        let copies: Vec<NodeId> = order.iter().filter_map(|n| made.iter().find(|x| x.0 == *n).map(|x| x.1)).collect();
        self.sdf_set_picked(id, &copies);
        self.set_gizmo(crate::state::GizmoMode::Move);
        true
    }

    /// A material given to every shape picked (one undo step).
    pub fn sdf_material_many(&mut self, m: u32) -> bool {
        let all = self.sdf_all();
        if all.len() < 2 {
            return false;
        }
        let name = crate::materials::get(m).name;
        self.sdf_edit_all("Material", false, |x| x.material = m + 1);
        self.toast(&format!("{name} on {} shapes", all.len()), false);
        true
    }

    /// The others' nodes as they were when a drag began (`SdfDrag.others`).
    pub(crate) fn sdf_drag_others(&self) -> Vec<NodeId> {
        self.sdf_all().into_iter().skip(1).map(|x| x.1).collect()
    }

    /// A gizmo drag on several shapes: the move, the turn about the pivot
    /// (their middle), the scale of their box by R's side squares or its
    /// white cube, each shape's frame and sizes worked out from where it was
    /// when the drag began.
    pub(crate) fn update_sdf_drag_many(&mut self, d: &SdfDrag, p: [f32; 2]) {
        let Some(now) = self.handle_param(d.handle, d.pivot, p) else { return };
        let Some(scene0) = scene_of(&d.before).cloned() else { return };
        let mut nodes: Vec<NodeId> = vec![d.node];
        nodes.extend(d.others.iter().copied());
        enum Way {
            Move(DVec3),
            Turn(DQuat),
            Scale(DVec3, DVec3, DQuat),
        }
        let way = match d.handle {
            Handle::Rot(a) => {
                let ax = DVec3::AXES[a];
                let (u, w) = (d.grab - d.pivot, now - d.pivot);
                let (u, w) = (u - ax * u.dot(ax), w - ax * w.dot(ax));
                let mut ang = u.cross(w).dot(ax).atan2(u.dot(w));
                if self.settings.snap {
                    let st = 15f64.to_radians();
                    ang = (ang / st).round() * st;
                }
                self.gizmo_readout = Some(format!("{:.0}° · {} shapes", ang.to_degrees(), nodes.len()));
                Way::Turn(DQuat::from_axis_angle(ax, ang))
            }
            Handle::Cage(g) => {
                let Some(c) = d.cage else { return };
                let Some((k, about)) = self.cage_scale(&c, g, p, &[]) else { return };
                Way::Scale(k, about, c.frame)
            }
            Handle::ScaleAll => {
                let mut k = 2f64.powf((now.x - d.grab.x) / 120.0);
                if self.settings.snap {
                    k = (k * 100.0).round() / 100.0;
                }
                let k = k.clamp(0.02, 100.0);
                self.gizmo_readout = Some(format!("× {k:.2} · {} shapes", nodes.len()));
                Way::Scale(DVec3::splat(k), d.pivot, DQuat::IDENTITY)
            }
            h => {
                let Some(mask) = crate::state::move_mask(h) else { return };
                let mut delta = (now - d.grab) * mask;
                if self.settings.snap && !self.snap_off {
                    delta = delta.map(|x| self.snap(x));
                }
                // the pointer on a point of interest (not one of the moved
                // shapes' own): their middle lined up with it
                let own: Vec<DVec3> = nodes
                    .iter()
                    .flat_map(|n| {
                        let m = node_world(&d.before, &scene0, *n);
                        let h0 = scene0.node(*n).and_then(|x| x.shape()).map(|s| s.local_half_extents().y).unwrap_or(0.0);
                        [Vec3::ZERO, Vec3::Y * h0, -Vec3::Y * h0].map(|q| m.transform_point3(q).as_dvec3())
                    })
                    .collect();
                let caught = self.pick_snap(p, &[]).filter(|s| own.iter().all(|m| s.pos.distance(*m) > 1e-3)).map(|s| (s.pos, s.kind));
                if let Some((pos, kind)) = caught {
                    delta = (pos - d.pivot) * mask;
                    self.gizmo_readout = Some(format!("{} · {} mm · {} shapes", kind.label(), crate::widgets::fmt_mm(delta.length() as f32), nodes.len()));
                } else {
                    self.gizmo_readout = Some(format!("{} mm · {} shapes", crate::widgets::fmt_mm(delta.length() as f32), nodes.len()));
                }
                Way::Move(delta)
            }
        };
        let mut out: Vec<(NodeId, Node)> = vec![];
        for n in nodes {
            let Some(node0) = scene0.node(n).cloned() else { continue };
            let parent = frame_matrix(&d.before) * scene0.parent_matrix(n);
            let (_, prot, _) = parent.to_scale_rotation_translation();
            let w0 = node_world(&d.before, &scene0, n);
            let (_, wrot, wpos) = w0.to_scale_rotation_translation();
            let wpos = wpos.as_dvec3();
            let mut node = node0.clone();
            let pos = match way {
                Way::Move(delta) => wpos + delta,
                Way::Turn(q) => {
                    node.transform.rot = (prot.inverse() * q.as_quat() * wrot).normalize();
                    d.pivot + q * (wpos - d.pivot)
                }
                Way::Scale(k, about, frame) => {
                    // each own axis grows by how much the box's scale
                    // stretches it (exact when it lies along the box's axes)
                    if let NodeKind::Shape(sh) = &mut node.kind {
                        let back = frame.inverse();
                        let f = Vec3::new(
                            ((back * (wrot.as_dquat() * DVec3::X)) * k).length() as f32,
                            ((back * (wrot.as_dquat() * DVec3::Y)) * k).length() as f32,
                            ((back * (wrot.as_dquat() * DVec3::Z)) * k).length() as f32,
                        );
                        scale_shape(sh, f);
                    }
                    about + frame * ((frame.inverse() * (wpos - about)) * k)
                }
            };
            node.transform.pos = parent.inverse().transform_point3(pos.as_vec3());
            out.push((n, node));
        }
        let id = d.id;
        self.live(|doc| {
            for (n, node) in &out {
                if let Some(x) = crate::common::sdf_node_mut(doc, id, *n) {
                    *x = node.clone();
                }
            }
        });
        self.sdf_tick();
    }
}

#[cfg(test)]
fn world_of(f: &Feature, n: NodeId) -> Option<Mat4> {
    scene_of(f).map(|s| node_world(f, s, n))
}

#[cfg(test)]
mod tests {
    use super::*;
    use forme_core::PrimKind;
    use nurbs_kernel::client::Kernel;
    use nurbs_kernel::Doc;

    fn three() -> (AppState, FeatureId, Vec<NodeId>) {
        let mut st = AppState::new(Doc::default(), "t", Kernel::start(None));
        st.set_workspace(crate::workspace::Workspace::Sdf);
        st.sdf_add(PrimKind::Box);
        st.sdf_add(PrimKind::Sphere);
        st.sdf_add(PrimKind::Cylinder);
        let id = st.sdf_sel.unwrap().0;
        let ns = shapes(scene_of(st.doc.feature(id).unwrap()).unwrap());
        (st, id, ns)
    }

    #[test]
    fn combos_pick_several_shapes() {
        let (mut st, id, ns) = three();
        st.sdf_set_picked(id, &[ns[0]]);
        st.sdf_pick_combo(id, ns[1], true, false);
        assert_eq!(st.sdf_all(), vec![(id, ns[1]), (id, ns[0])], "the last picked leads");
        st.sdf_pick_combo(id, ns[2], true, true);
        assert_eq!(st.sdf_all().len(), 3);
        st.sdf_pick_combo(id, ns[1], false, true);
        assert_eq!(st.sdf_all(), vec![(id, ns[2]), (id, ns[0])], "Ctrl takes away");
        st.sdf_pick_combo(id, ns[0], true, false);
        assert_eq!(st.sdf_all(), vec![(id, ns[2])], "Shift toggles");
        // one shape picked on its own drops the others
        st.sdf_set_picked(id, &[ns[0], ns[1]]);
        st.sdf_sel = Some((id, ns[2]));
        st.sdf_more_clean();
        assert_eq!(st.sdf_all(), vec![(id, ns[2])]);
    }

    #[test]
    fn several_shapes_edited_deleted_and_copied_together() {
        let (mut st, id, ns) = three();
        st.sdf_set_picked(id, &[ns[0], ns[2]]);
        st.sdf_edit_all("Make it Carve", false, |n| n.combine.mode = forme_core::CombineMode::Carve);
        let s = scene_of(st.doc.feature(id).unwrap()).unwrap().clone();
        assert_eq!(s.node(ns[0]).unwrap().combine.mode, forme_core::CombineMode::Carve);
        assert_eq!(s.node(ns[2]).unwrap().combine.mode, forme_core::CombineMode::Carve);
        assert_eq!(s.node(ns[1]).unwrap().combine.mode, forme_core::CombineMode::Add);
        assert!(st.sdf_duplicate_many());
        let s = scene_of(st.doc.feature(id).unwrap()).unwrap();
        assert_eq!(shapes(s).len(), 5);
        assert_eq!(st.sdf_all().len(), 2, "the copies are picked");
        assert!(!st.sdf_all().iter().any(|x| ns.contains(&x.1)));
        assert!(st.sdf_delete_many());
        assert_eq!(shapes(scene_of(st.doc.feature(id).unwrap()).unwrap()).len(), 3);
        st.undo();
        assert_eq!(shapes(scene_of(st.doc.feature(id).unwrap()).unwrap()).len(), 5);
    }

    #[test]
    fn several_shapes_moved_and_turned_about_their_middle() {
        let (mut st, id, ns) = three();
        st.screen = [1600.0, 900.0];
        // apart along X
        st.sdf_set_picked(id, &[ns[1]]);
        st.sdf_edit_node("Move", |n| n.transform.pos = Vec3::new(30.0, 0.0, 0.0));
        st.sdf_set_picked(id, &[ns[0], ns[1]]);
        st.sel_mode = SelMode::Object;
        let w = |st: &AppState, n| world_of(st.doc.feature(id).unwrap(), n).unwrap().transform_point3(Vec3::ZERO);
        let (a0, b0) = (w(&st, ns[0]), w(&st, ns[1]));
        let pivot = st.pivot().expect("a pivot for several shapes");
        assert!((pivot - st.sdf_many_pivot().unwrap()).length() < 1e-6, "the gizmo sits on their middle");
        assert!((pivot.x as f32 - (a0.x + b0.x) * 0.5).abs() < 3.0);
        // the Y arrow pulled 7 mm up: both go up 7
        let v = st.view();
        let at = |q: DVec3| v.project(q.as_vec3()).unwrap();
        st.begin_sdf_drag(Handle::Axis(1), at(pivot));
        st.update_sdf_drag(at(pivot + DVec3::Y * 7.0));
        st.end_sdf_drag();
        let (a1, b1) = (w(&st, ns[0]), w(&st, ns[1]));
        assert!((a1 - a0 - Vec3::Y * 7.0).length() < 0.6, "{a0} -> {a1}");
        assert!((b1 - b0 - (a1 - a0)).length() < 1e-3, "both by the same");
        // a turn of 90 degrees round Y about their middle: they swap sides
        let mid = st.pivot().unwrap();
        let r = 20.0;
        st.begin_sdf_drag(Handle::Rot(1), at(mid + DVec3::X * r));
        st.update_sdf_drag(at(mid - DVec3::Z * r));
        st.end_sdf_drag();
        let (a2, b2) = (w(&st, ns[0]), w(&st, ns[1]));
        assert!(((a2 + b2) * 0.5 - (a1 + b1) * 0.5).length() < 0.5, "turned about their middle");
        assert!((a2 - b2).x.abs() < 1.5 && (a2 - b2).z.abs() > 25.0, "now apart along Z: {a2} {b2}");
        // one undo step each
        st.undo();
        st.undo();
        assert!((w(&st, ns[0]) - a0).length() < 1e-3);
    }
}
