//! Mirror and repeat on SDF shapes through the common tools (Romain 12
//! Dec.: "Groupe / Répétition miroir … ces systèmes doivent être communs
//! dans l'UX / UI à tous les espaces"): the Mirror icon, Alt + M and the
//! Mirror bar, the Array icon, Ctrl + Shift + D and the Array's grips (the
//! Forme tab's, `array.rs`) act on the picked shape, or on every shape of
//! the SDF objects selected whole. The engine keeps them on each shape
//! (`Node.mirror`, `Node.repeat`), in its parent's frame (the object's for
//! a shape at the top): the planes and the copies pass through the
//! object's own origin and follow its transform.

use crate::sdf::{frame_matrix, is_sdf, scene_of, shapes};
use crate::state::AppState;
use forme_core::{Axis, Node, NodeId, Repeat};
use glam::{DQuat, DVec3, Mat4, Vec3};
use nurbs_kernel::{Array, ArrayKind, FeatureId};

impl AppState {
    /// The SDF shapes the common Mirror and Array work on: the picked shape,
    /// else every shape of the SDF objects selected whole.
    pub fn sdf_rep_targets(&self) -> Vec<(FeatureId, NodeId)> {
        if let Some((f, n)) = self.sdf_picked() {
            return vec![(f.id, n)];
        }
        let mut out = vec![];
        for id in &self.selection {
            let Some(f) = self.doc.feature(*id).filter(|f| is_sdf(f)) else { continue };
            if let Some(s) = scene_of(f) {
                out.extend(shapes(s).into_iter().map(|n| (f.id, n)));
            }
        }
        out
    }

    fn rep_node(&self, t: (FeatureId, NodeId)) -> Option<&Node> {
        scene_of(self.doc.feature(t.0)?)?.node(t.1)
    }

    /// A shape's parent frame in the world (its object's for a shape at the
    /// top): where its mirror planes and copies are made.
    pub fn sdf_parent_frame(&self, t: (FeatureId, NodeId)) -> Option<Mat4> {
        let f = self.doc.feature(t.0)?;
        let s = scene_of(f)?;
        let p = s.parent_of(t.1).map(|p| s.world_matrix(p)).unwrap_or(Mat4::IDENTITY);
        Some(frame_matrix(f) * p)
    }

    /// The targets' nodes changed, one undo step (`live`: a slider's or a
    /// grip's, ended by `end_live`).
    pub fn sdf_edit_nodes(&mut self, label: &str, live: bool, f: impl Fn(&mut Node)) {
        let ts = self.sdf_rep_targets();
        if ts.is_empty() {
            return;
        }
        let apply = |d: &mut nurbs_kernel::Doc| {
            for (id, n) in &ts {
                if let Some(node) = d.feature_mut(*id).and_then(|ft| ft.mesh.as_mut()).and_then(|m| m.make_mut().sdf.as_mut()).and_then(|md| md.scene.node_mut(*n)) {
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

    /// The axes the targets are mirrored across (each axis on when every
    /// target has it).
    pub fn sdf_mirror_axes(&self) -> Option<[bool; 3]> {
        let ts = self.sdf_rep_targets();
        if ts.is_empty() {
            return None;
        }
        let mut on = [true; 3];
        for t in &ts {
            let m = self.rep_node(*t).map(|n| n.mirror).unwrap_or_default();
            on[0] &= m.x;
            on[1] &= m.y;
            on[2] &= m.z;
        }
        Some(on)
    }

    /// One axis of the targets' mirror on or off (the Mirror bar's X Y Z).
    pub fn sdf_toggle_mirror(&mut self, axis: usize) {
        let Some(on) = self.sdf_mirror_axes() else { return };
        let v = !on[axis];
        let name = ["X", "Y", "Z"][axis.min(2)];
        self.sdf_edit_nodes(&format!("Mirror {name}"), false, |n| match axis {
            0 => n.mirror.x = v,
            1 => n.mirror.y = v,
            _ => n.mirror.z = v,
        });
    }

    /// Alt + M, the Mirror icon on SDF shapes: mirrored across their
    /// object's X (all off when any axis is on), the Mirror bar opened.
    pub fn sdf_mirror(&mut self) -> bool {
        let Some(on) = self.sdf_mirror_axes() else { return false };
        if on.iter().any(|x| *x) {
            self.sdf_edit_nodes("Mirror off", false, |n| n.mirror = Default::default());
            self.toast("Mirror off", false);
        } else {
            self.sdf_edit_nodes("Mirror X", false, |n| n.mirror.x = true);
            self.toast("Mirrored across its object's X plane · the Mirror bar: Y, Z, the plane", false);
        }
        if !self.settings.mirror_bar {
            self.settings.mirror_bar = true;
            self.save_settings();
        }
        true
    }

    /// The planes the targets are mirrored across, to draw: (axis, its
    /// four corners, its normal), each once.
    pub fn sdf_mirror_panes(&self) -> Vec<(u8, [DVec3; 4], DVec3)> {
        let mut out: Vec<(u8, [DVec3; 4], DVec3)> = vec![];
        let ts = self.sdf_rep_targets();
        let Some(f) = ts.first().and_then(|t| self.doc.feature(t.0)) else { return out };
        let reach = crate::meshes::world_bounds(f).map(|(lo, hi)| ((hi - lo).length() as f64 * 0.62).max(8.0)).unwrap_or(20.0);
        for t in &ts {
            let Some(m) = self.rep_node(*t).map(|n| n.mirror) else { continue };
            let Some(pm) = self.sdf_parent_frame(*t) else { continue };
            let (_, rot, pos) = pm.to_scale_rotation_translation();
            let (q, c) = (rot.as_dquat(), pos.as_dvec3());
            for (a, set) in [m.x, m.y, m.z].into_iter().enumerate() {
                if !set {
                    continue;
                }
                let n = q * [DVec3::X, DVec3::Y, DVec3::Z][a];
                let u = q * [DVec3::Y, DVec3::Z, DVec3::X][a] * reach;
                let v = q * [DVec3::Z, DVec3::X, DVec3::Y][a] * reach;
                let quad = [c - u - v, c + u - v, c + u + v, c - u + v];
                if !out.iter().any(|(b, p, _)| *b == a as u8 && (p[0] - quad[0]).length() < 1e-3) {
                    out.push((a as u8, quad, n));
                }
            }
        }
        out
    }

    /// Ctrl + Shift + D, the Array icon on SDF shapes: 3 along their
    /// object's X, a step of their width and a half (a repeat already
    /// there is kept: its grips show).
    pub fn sdf_array(&mut self) -> bool {
        let ts = self.sdf_rep_targets();
        if ts.is_empty() {
            return false;
        }
        if ts.iter().all(|t| self.rep_node(*t).map(|n| n.repeat != Repeat::None).unwrap_or(false)) {
            self.toast("Array: drag its square (the step) or its arrow (the count)", false);
            return true;
        }
        // their width along the object's X, in the object's frame
        let mut lo = f32::MAX;
        let mut hi = f32::MIN;
        for t in &ts {
            let Some(f) = self.doc.feature(t.0) else { continue };
            let Some(s) = scene_of(f) else { continue };
            let Some(sh) = s.node(t.1).and_then(|n| n.shape()) else { continue };
            let m = s.world_matrix(t.1);
            let (a, b) = sh.local_bounds();
            for i in 0..8 {
                let c = Vec3::new(if i & 1 == 0 { a.x } else { b.x }, if i & 2 == 0 { a.y } else { b.y }, if i & 4 == 0 { a.z } else { b.z });
                let x = m.transform_point3(c).x;
                lo = lo.min(x);
                hi = hi.max(x);
            }
        }
        let w = if lo <= hi { hi - lo } else { 10.0 };
        let step = (w * 1.5).max(2.0).round();
        self.sdf_edit_nodes("Array", false, |n| n.repeat = Repeat::Linear { count: 3, step: Vec3::new(step, 0.0, 0.0) });
        self.toast("Array: 3 along its object's X · its square: the step · its arrow: the count", false);
        true
    }

    /// The targets' repeat as the Forme tab's Array (in the world), with
    /// the places of the original and its copies: what its grips and its
    /// marks are drawn from. None when they are not repeated.
    pub fn sdf_array_marks(&self) -> Option<(Array, Vec<DVec3>)> {
        if self.selected_array().is_some() {
            return None;
        }
        let ts = self.sdf_rep_targets();
        let t = *ts.first()?;
        let r = self.rep_node(t)?.repeat;
        if r == Repeat::None {
            return None;
        }
        let pm = self.sdf_parent_frame(t)?;
        let f = self.doc.feature(t.0)?;
        let s = scene_of(f)?;
        // the original: the shapes' middle
        let mut sum = DVec3::ZERO;
        let mut k = 0.0f64;
        for (id, n) in &ts {
            if *id != t.0 {
                continue;
            }
            sum += (frame_matrix(f) * s.world_matrix(*n)).transform_point3(Vec3::ZERO).as_dvec3();
            k += 1.0;
        }
        let o = sum / k.max(1.0);
        let pmd = pm.as_dmat4();
        let mut a = Array { sources: vec![t.0], kind: ArrayKind::Line, count: r.count(), step: DVec3::ZERO, count2: 1, step2: DVec3::ZERO, axis: 1, centre: DVec3::ZERO, angle: 360.0 };
        let mut pts = vec![o];
        match r {
            Repeat::Linear { count, step } => {
                a.step = pmd.transform_vector3(step.as_dvec3());
                for i in 1..count.max(1) {
                    pts.push(o + a.step * i as f64);
                }
            }
            Repeat::Radial { count, axis } => {
                let c = pmd.transform_point3(DVec3::ZERO);
                let dir = pmd.transform_vector3(axis.vec().as_dvec3()).normalize_or_zero();
                a.kind = ArrayKind::Circle;
                a.centre = c;
                a.axis = nearest_axis(dir);
                for i in 1..count.max(1) {
                    pts.push(c + DQuat::from_axis_angle(dir, i as f64 * std::f64::consts::TAU / count as f64) * (o - c));
                }
            }
            Repeat::None => {}
        }
        Some((a, pts))
    }

    /// An Array dragged by its grips put back into the targets' repeat (in
    /// their parent's frame), live.
    pub fn sdf_set_array(&mut self, a: &Array) {
        let Some(t) = self.sdf_rep_targets().first().copied() else { return };
        let Some(pm) = self.sdf_parent_frame(t) else { return };
        let Some(r0) = self.rep_node(t).map(|n| n.repeat) else { return };
        let r = match r0 {
            Repeat::Linear { .. } => Repeat::Linear { count: a.count.clamp(1, 200), step: pm.inverse().transform_vector3(a.step.as_vec3()) },
            Repeat::Radial { axis, .. } => Repeat::Radial { count: a.count.clamp(1, 200), axis },
            Repeat::None => return,
        };
        if r == r0 {
            return;
        }
        self.sdf_edit_nodes("Array", true, |n| n.repeat = r);
    }

    /// The targets' repeat taken away.
    pub fn sdf_array_off(&mut self) {
        self.sdf_edit_nodes("Array off", false, |n| n.repeat = Repeat::None);
    }

    /// The targets' repeat set (the docked card's controls).
    pub fn sdf_set_repeat(&mut self, label: &str, live: bool, r: Repeat) {
        self.sdf_edit_nodes(label, live, |n| n.repeat = r);
    }

    /// The first target's repeat.
    pub fn sdf_repeat(&self) -> Option<Repeat> {
        let t = *self.sdf_rep_targets().first()?;
        self.rep_node(t).map(|n| n.repeat)
    }
}

fn nearest_axis(d: DVec3) -> u8 {
    let a = d.abs();
    if a.x >= a.y && a.x >= a.z {
        0
    } else if a.y >= a.z {
        1
    } else {
        2
    }
}

/// The engine's axis by index.
pub fn axis_of(i: u8) -> Axis {
    match i {
        0 => Axis::X,
        1 => Axis::Y,
        _ => Axis::Z,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::workspace::Workspace;
    use forme_core::PrimKind;
    use nurbs_kernel::client::Kernel;
    use nurbs_kernel::Doc;

    fn app() -> AppState {
        let mut st = AppState::new(Doc::default(), "t", Kernel::start(None));
        st.set_workspace(Workspace::Sdf);
        st
    }

    /// Mirror and Array on a whole SDF object (every shape) and on one
    /// shape; the grips' Array read back the same; undo.
    #[test]
    fn mirror_and_array_on_sdf_shapes() {
        let mut st = app();
        st.sdf_add(PrimKind::Box);
        st.sdf_add(PrimKind::Sphere);
        let id = st.sdf_target().unwrap();
        st.sdf_sel = None;
        st.selection = vec![id];
        assert_eq!(st.sdf_rep_targets().len(), 2);
        assert!(st.sdf_mirror());
        assert_eq!(st.sdf_mirror_axes(), Some([true, false, false]));
        assert_eq!(st.sdf_mirror_panes().len(), 1);
        st.sdf_toggle_mirror(2);
        assert_eq!(st.sdf_mirror_axes(), Some([true, false, true]));
        assert!(st.sdf_mirror());
        assert_eq!(st.sdf_mirror_axes(), Some([false, false, false]));
        assert!(st.sdf_array());
        let (a, pts) = st.sdf_array_marks().expect("marks");
        assert_eq!(a.count, 3);
        assert_eq!(pts.len(), 3);
        assert!(a.step.x > 1.0, "{:?}", a.step);
        let grips = st.array_grips();
        assert_eq!(grips.len(), 2, "a square and an arrow");
        let mut b = a.clone();
        b.count = 5;
        b.step = a.step * 2.0;
        st.sdf_set_array(&b);
        st.end_live();
        let (c, pts) = st.sdf_array_marks().unwrap();
        assert_eq!(c.count, 5);
        assert_eq!(pts.len(), 5);
        assert!((c.step - b.step).length() < 1e-3);
        st.undo();
        assert_eq!(st.sdf_array_marks().unwrap().0.count, 3);
        // one shape only
        let n = shapes(scene_of(st.doc.feature(id).unwrap()).unwrap())[1];
        st.sdf_sel = Some((id, n));
        assert_eq!(st.sdf_rep_targets(), vec![(id, n)]);
        st.sdf_set_repeat("Repeat", false, Repeat::Radial { count: 6, axis: Axis::Y });
        let (r, pts) = st.sdf_array_marks().unwrap();
        assert_eq!(r.kind, ArrayKind::Circle);
        assert_eq!(pts.len(), 6);
    }

    /// Groups are common: two SDF objects grouped with Ctrl + G, the group
    /// moved, ungrouped.
    #[test]
    fn sdf_objects_grouped() {
        let mut st = app();
        st.sdf_add(PrimKind::Box);
        let a = st.sdf_target().unwrap();
        st.sdf_sel = None;
        st.selection.clear();
        st.sdf_add(PrimKind::Sphere);
        let b = st.sdf_target().unwrap();
        assert_ne!(a, b);
        st.sdf_sel = None;
        st.selection = vec![a, b];
        assert!(st.can_group());
        st.group_selection();
        assert_eq!(st.doc.groups.len(), 1);
        assert_eq!(st.doc.groups[0].members.len(), 2);
        st.ungroup_selection();
        assert!(st.doc.groups.is_empty());
    }
}
