//! An SDF shape drawn on the scan (Romain, 8 Dec. 2026, 10 h 08:
//! "possibilité de Interactive Draw a primitive sur un mesh scan
//! directement, un peu comme NURBS mais plus simple, sans la détection
//! auto de volume"). With a scan shown, B C O P T (or the rail's buttons)
//! arm the shape instead of adding it at once: a press on the scan sets its
//! base on the plane there (the scan's flat face, else its tangent plane,
//! square to a world axis within 5°, `scan_plane_at`), the drag sets its
//! size across, the release makes it: an Add standing on the scan along
//! that normal, a Carve or an Intersect centred on it. A click without a
//! drag makes it at its usual size. Nothing of the scan is read beyond
//! that plane. Esc or a right click disarm it; the same key again too.

use crate::sdf::{frame_matrix, prim_label};
use crate::state::AppState;
use forme_core::{CombineMode, NodeSpec, PrimKind};
use glam::{DQuat, DVec3, Quat};
use nurbs_kernel::mesh::MeshKind;

#[derive(Clone, Debug)]
pub struct SdfDraw {
    pub kind: PrimKind,
    /// The press: its point on the scan, the plane's normal and its two
    /// ways across (world).
    pub base: Option<(DVec3, DVec3, DVec3, DVec3)>,
    /// The size across (mm, half: a radius), from the drag.
    pub r: f64,
    /// Where the pointer meets the scan's plane while hovering (the ring).
    pub hover: Option<(DVec3, DVec3)>,
}

/// The shape of a kind at a size across `r` (its half width): the usual
/// shape scaled so its footprint is that wide.
pub fn sized(k: PrimKind, r: f32) -> forme_core::Shape {
    let mut sh = crate::sdf::new_shape(k);
    let he = sh.local_half_extents().x - 0.5;
    if r > 0.05 && he > 1e-3 {
        sh.size *= r / he;
    }
    sh
}

impl AppState {
    /// A shape key or button: armed for drawing on the scan when one is
    /// shown, else added at once as before.
    pub fn sdf_arm_or_add(&mut self, k: PrimKind) {
        let scan = self.reference.is_some() && self.ref_shown;
        if !scan {
            self.sdf_add(k);
            return;
        }
        if self.sdf_draw.as_ref().map(|d| d.kind == k).unwrap_or(false) {
            self.sdf_draw = None;
            return;
        }
        self.commit_gestures(self.principal());
        self.sdf_draw = Some(SdfDraw { kind: k, base: None, r: 0.0, hover: None });
        self.toast(&format!("{}: drag on the scan from its middle out (Esc: stop)", prim_label(k)), false);
    }

    /// The plane under the pointer on the scan: its point and normal.
    fn sdf_scan_spot(&self, p: [f32; 2], hover: bool) -> Option<(DVec3, DVec3, DVec3, DVec3)> {
        let (pl, q) = self.scan_plane_at(p, hover)?;
        Some((q, pl.n, pl.u, pl.v))
    }

    pub fn sdf_draw_hover(&mut self, p: Option<[f32; 2]>) {
        let spot = p.and_then(|p| self.sdf_scan_spot(p, true)).map(|s| (s.0, s.1));
        if let Some(d) = self.sdf_draw.as_mut() {
            d.hover = spot;
        }
    }

    /// The press: the base on the scan (none: nothing, the press is lost).
    pub fn sdf_draw_press(&mut self, p: [f32; 2]) -> bool {
        let spot = self.sdf_scan_spot(p, false);
        let Some(d) = self.sdf_draw.as_mut() else { return false };
        match spot {
            Some(s) => {
                d.base = Some(s);
                d.r = 0.0;
                true
            }
            None => {
                self.toast("Press on the scan", false);
                false
            }
        }
    }

    /// The drag: the size across, on the base's plane.
    pub fn sdf_draw_drag(&mut self, p: [f32; 2]) {
        let (o, dir) = self.ray(p);
        let snap = self.settings.snap && !self.snap_off;
        let Some(d) = self.sdf_draw.as_mut() else { return };
        let Some((b, n, _, _)) = d.base else { return };
        let k = dir.dot(n);
        if k.abs() < 1e-6 {
            return;
        }
        let x = o + dir * ((b - o).dot(n) / k);
        let mut r = (x - b).length();
        if snap {
            r = (r * 2.0).round() * 0.5;
        }
        d.r = r;
        self.gizmo_readout = Some(format!("{} Ø {} mm", prim_label(d.kind), crate::widgets::fmt_mm((r * 2.0) as f32)));
    }

    /// The release: the shape made there (one undo step), the tool kept
    /// armed for the next one.
    pub fn sdf_draw_release(&mut self) {
        self.gizmo_readout = None;
        let Some(d) = self.sdf_draw.as_mut() else { return };
        let Some((b, n, _, _)) = d.base.take() else { return };
        let (k, r) = (d.kind, d.r);
        let sh = if r > 0.25 { sized(k, r as f32) } else { crate::sdf::new_shape(k) };
        self.sdf_place(k, sh, b, n);
        self.toast = None;
    }

    /// A shape put with its base at `at`, its up along `n` (world): into
    /// the SDF object worked on, else a new one there.
    pub fn sdf_place(&mut self, k: PrimKind, sh: forme_core::Shape, at: DVec3, n: DVec3) {
        let mode = self.sdf.mode;
        let hh = crate::sdf::half_height(&sh);
        let up = n.normalize_or(DVec3::Y);
        // an Add stands on the scan, a Carve or an Intersect sits across it
        let centre = if mode == CombineMode::Add { at + up * hh as f64 } else { at };
        let rot = DQuat::from_rotation_arc(DVec3::Y, up);
        let into = self.sdf_target();
        self.sdf_put(prim_label(k), sh, centre, rot, at, into);
    }

    /// A shape put with its centre at `centre` turned by `rot` (world):
    /// into the SDF object `into`, else a new SDF object whose frame's base
    /// is `base`. The shape is picked (one undo step).
    pub fn sdf_put(&mut self, name: &str, sh: forme_core::Shape, centre: DVec3, rot: DQuat, base: DVec3, into: Option<nurbs_kernel::FeatureId>) {
        let mode = self.sdf.mode;
        let blend = self.sdf.blend;
        let at = base;
        if let Some(id) = into {
            let mut made = 0;
            self.edit(&format!("Draw {name}"), |d| {
                let Some(f) = d.feature_mut(id) else { return };
                let inv = frame_matrix(f).inverse();
                let pos = inv.transform_point3(centre.as_vec3());
                let (_, frot, _) = inv.to_scale_rotation_translation();
                let q = (frot * rot.as_quat()).normalize();
                let Some(md) = f.mesh.as_mut().and_then(|m| m.make_mut().sdf.as_mut()) else { return };
                let s = &mut md.scene;
                let label = crate::sdf::d_name(s, name);
                let mut spec = NodeSpec::shape(&label, sh.clone()).at(pos).mode(mode).blend(if matches!(mode, CombineMode::Add | CombineMode::Carve) { blend } else { blend.min(1.0) });
                spec.transform.rot = q;
                made = s.add(s.root, spec);
            });
            if made != 0 {
                self.sdf_sel = Some((id, made));
                self.selection = vec![id];
            }
            self.sdf_tick();
            return;
        }
        // a new object, its frame's base where the shape stands
        let mut fid = 0;
        let mut node = 0;
        self.edit(&format!("New SDF {}", name.to_lowercase()), |d| {
            fid = d.add_mesh(MeshKind::Sdf, &[], vec![], at, DQuat::IDENTITY, "SDF object");
            if let Some(f) = d.feature_mut(fid) {
                f.origin = at;
                if let Some(m) = f.mesh.as_mut() {
                    let mut model = nurbs_kernel::mesh::SdfModel::new();
                    let mut spec = NodeSpec::shape(name, sh.clone()).at((centre - at).as_vec3());
                    spec.transform.rot = Quat::from(rot.as_quat());
                    node = model.scene.add(model.scene.root, spec);
                    m.make_mut().sdf = Some(model);
                }
            }
        });
        self.sdf_sel = Some((fid, node));
        self.selection = vec![fid];
        self.sdf_tick();
    }
}
