//! A 2D profile drawn in the SDF tab, then extruded or revolved (Romain,
//! 12 Dec. 2026, 11 h 55: "Profils 2D : tracer un contour (polygone à
//! congés, Bézier) puis Extrude ou Revolve, comme MagicaCSG").
//!
//! L (or the rail's PROFILE card) arms it. The plane is taken at the first
//! click: the face of an SDF object under the pointer (square to a world
//! axis within 5°), else the world plane facing the view most, through the
//! origin. Clicks put points (snapped as the Forme tab's sketch: points of
//! interest, the grid; Shift locks the side to 45° steps); a click on the
//! first point, Enter or a right click closes it; Backspace takes the last
//! point off; Esc drops it. While drawing, Shift + click on a point makes
//! it a curve point (a Bézier through the sides' middles) or sharp again, a
//! drag moves a point, Ctrl + drag from a point rounds that corner.
//! Closed, the outline is one Profile shape: extruded both ways from the
//! plane (an Add drawn on a face or the ground seen from above stands on
//! it), Revolve in its window.

use crate::state::{AppState, BasePlane};
use forme_core::{PrimKind, Profile, ProfileMode, ProfilePoint};
use glam::{DMat3, DQuat, DVec3, Vec2};
use nurbs_kernel::FeatureId;

/// The plane a profile is drawn on.
#[derive(Clone, Copy, Debug)]
pub struct ProfilePlane {
    /// `u` the profile's X, `v` its Y, `n` its Z (towards the eye).
    pub base: BasePlane,
    /// An Add made on it stands on it (a face, the ground from above).
    pub stand: bool,
    /// The SDF object whose face it lies on.
    pub on: Option<FeatureId>,
}

impl ProfilePlane {
    fn new(origin: DVec3, n: DVec3, stand: bool, on: Option<FeatureId>) -> ProfilePlane {
        let n = n.normalize();
        // the profile's Y: the world's up on the plane, else −Z (seen from
        // above, a top view's up)
        let up = if n.y.abs() < 0.9 { DVec3::Y } else { -DVec3::Z };
        let v = (up - n * up.dot(n)).normalize();
        let u = v.cross(n).normalize();
        let mut base = BasePlane::new(origin, n, None);
        base.u = u;
        base.v = v;
        ProfilePlane { base, stand, on }
    }
    pub fn at(&self, q: Vec2) -> DVec3 {
        self.base.at([q.x as f64, q.y as f64])
    }
    /// The profile's frame: its X, Y, Z as the plane's u, v, n.
    pub fn rot(&self) -> DQuat {
        DQuat::from_mat3(&DMat3::from_cols(self.base.u, self.base.v, self.base.n)).normalize()
    }
}

/// A profile being drawn.
#[derive(Clone, Debug, Default)]
pub struct ProfileDraw {
    pub plane: Option<ProfilePlane>,
    /// Before the first point: the plane under the pointer (drawn as a hint).
    pub preview: Option<ProfilePlane>,
    /// The points so far (plane coordinates, mm).
    pub pts: Vec<ProfilePoint>,
    /// Where the next point would go, and whether it closes the outline.
    pub hover: Option<Vec2>,
    pub close: bool,
    /// A point dragged: its index and whether its corner is being rounded
    /// (Ctrl) rather than moved.
    pub grab: Option<(usize, bool)>,
}

/// The catch round the first point that closes the outline (points).
const CLOSE_PX: f32 = 12.0;
/// The catch round a point placed (a drag or Shift + click on it).
const POINT_PX: f32 = 10.0;

impl AppState {
    /// L: the profile tool armed (again: dropped).
    pub fn arm_sdf_profile(&mut self) {
        if self.sdf_profile.is_some() {
            self.sdf_profile = None;
            return;
        }
        self.commit_gestures(self.principal());
        self.sdf_draw = None;
        if self.sdf_knife {
            self.end_sdf_knife();
        }
        if self.sel_mode != crate::state::SelMode::Object {
            self.set_sel_mode(crate::state::SelMode::Object);
        }
        self.sdf_profile = Some(ProfileDraw::default());
        self.toast("Profile: click its points, the first again (or Enter) to close it", false);
    }

    /// The plane under the pointer: an SDF object's face, else the world
    /// plane facing the view most, through the origin.
    pub fn profile_plane_at(&self, p: [f32; 2]) -> ProfilePlane {
        if let Some(h) = self.pick_mesh(p, Some(nurbs_kernel::mesh::MeshKind::Sdf)) {
            let n = crate::scan::snap_axis(h.normal.as_dvec3().normalize_or(DVec3::Y));
            // its origin the world's foot on it, so the grid lines up
            let o = n * h.point.as_dvec3().dot(n);
            return ProfilePlane::new(o, n, true, Some(h.id));
        }
        let eye = self.view().eye.as_dvec3();
        let target = self.camera.target.as_dvec3();
        let look = (target - eye).normalize_or(DVec3::NEG_Z);
        let axes = [DVec3::X, DVec3::Y, DVec3::Z];
        let a = (0..3).max_by(|i, j| look.dot(axes[*i]).abs().total_cmp(&look.dot(axes[*j]).abs())).unwrap_or(1);
        let n = axes[a] * -look.dot(axes[a]).signum();
        // the ground seen from above: an Add stands on it
        ProfilePlane::new(DVec3::ZERO, n, a == 1 && n.y > 0.0, None)
    }

    /// The pointer on the drawing's plane, snapped; whether it closes.
    fn profile_point(&self, d: &ProfileDraw, plane: &ProfilePlane, p: [f32; 2]) -> Option<(Vec2, bool)> {
        // the first point caught (on screen) closes the outline
        let skip = d.grab.map(|g| g.0);
        if d.pts.len() >= 3 && skip != Some(0) {
            if let Some(s) = self.view().project(plane.at(d.pts[0].pos).as_vec3()) {
                if (s[0] - p[0]).hypot(s[1] - p[1]) < CLOSE_PX {
                    return Some((d.pts[0].pos, true));
                }
            }
        }
        let (q, _) = self.snap_on_plane(&plane.base, p, &[])?;
        let mut q = Vec2::new(q[0] as f32, q[1] as f32);
        // Shift: the side from the point before locked level, upright or at
        // 45°, its length on the grid step
        let before = match d.grab {
            Some((i, _)) if i > 0 => d.pts.get(i - 1).map(|x| x.pos),
            Some(_) => None,
            None => d.pts.last().map(|x| x.pos),
        };
        if let (true, Some(last)) = (self.shift_held, before) {
            let w = q - last;
            if w.length() > 1e-6 {
                let step = std::f32::consts::FRAC_PI_4;
                let a = (w.y.atan2(w.x) / step).round() * step;
                let u = Vec2::new(a.cos(), a.sin());
                let len = self.snap(w.dot(u).max(0.0) as f64) as f32;
                q = last + u * len;
            }
        }
        Some((q, false))
    }

    /// The point placed nearest the pointer on screen (within 10 points).
    pub fn profile_point_at(&self, p: [f32; 2]) -> Option<usize> {
        let d = self.sdf_profile.as_ref()?;
        let plane = d.plane?;
        let mut best: Option<(f32, usize)> = None;
        for (i, q) in d.pts.iter().enumerate() {
            let Some(s) = self.view().project(plane.at(q.pos).as_vec3()) else { continue };
            let dd = (s[0] - p[0]).hypot(s[1] - p[1]);
            if dd < POINT_PX && best.map(|b| dd < b.0).unwrap_or(true) {
                best = Some((dd, i));
            }
        }
        best.map(|b| b.1)
    }

    /// The pointer moved: where the next point goes (or the plane before
    /// the first one).
    pub fn sdf_profile_hover(&mut self, p: Option<[f32; 2]>) {
        let Some(d) = self.sdf_profile.clone() else { return };
        let Some(p) = p else {
            if let Some(d) = self.sdf_profile.as_mut() {
                d.hover = None;
            }
            return;
        };
        let plane = d.plane.unwrap_or_else(|| self.profile_plane_at(p));
        let at = self.profile_point(&d, &plane, p);
        if let Some(d) = self.sdf_profile.as_mut() {
            if d.plane.is_none() {
                d.preview = Some(plane);
            }
            d.hover = at.map(|a| a.0);
            d.close = at.map(|a| a.1).unwrap_or(false);
        }
    }

    /// A click: a point (the plane taken at the first one), or the first
    /// point again: closed. Shift + click on a point placed: a curve point
    /// or sharp again.
    pub fn sdf_profile_click(&mut self, p: [f32; 2], shift: bool) {
        let Some(mut d) = self.sdf_profile.clone() else { return };
        if shift {
            if let Some(i) = self.profile_point_at(p) {
                let q = &mut d.pts[i];
                q.smooth = !q.smooth;
                q.radius = 0.0;
                self.sdf_profile = Some(d);
                return;
            }
        }
        let plane = *d.plane.get_or_insert_with(|| self.profile_plane_at(p));
        d.preview = None;
        let Some((q, close)) = self.profile_point(&d, &plane, p) else { return };
        if close {
            self.sdf_profile = Some(d);
            self.sdf_profile_finish();
            return;
        }
        if d.pts.last().map(|l| l.pos.distance(q) < 1e-3).unwrap_or(false) {
            return;
        }
        d.pts.push(ProfilePoint::new(q));
        d.hover = Some(q);
        self.sdf_profile = Some(d);
    }

    /// A press and drag: a point placed is moved (Ctrl: its corner
    /// rounded); elsewhere a point is put there and moved with the drag.
    pub fn sdf_profile_press(&mut self, p: [f32; 2], ctrl: bool) {
        if let Some(i) = self.profile_point_at(p) {
            if let Some(d) = self.sdf_profile.as_mut() {
                d.grab = Some((i, ctrl));
            }
            return;
        }
        if ctrl {
            return;
        }
        self.sdf_profile_click(p, false);
        if let Some(d) = self.sdf_profile.as_mut() {
            if !d.pts.is_empty() {
                d.grab = Some((d.pts.len() - 1, false));
            }
        }
    }

    pub fn sdf_profile_drag(&mut self, p: [f32; 2]) {
        let Some(d) = self.sdf_profile.clone() else { return };
        let (Some((i, round)), Some(plane)) = (d.grab, d.plane) else { return };
        if round {
            // the corner's radius: how far the pointer is from the point
            let (ro, rd) = self.ray(p);
            let Some(x) = plane.base.hit(ro, rd) else { return };
            let q = plane.base.to_plane(x);
            let mut r = Vec2::new(q[0] as f32, q[1] as f32).distance(d.pts[i].pos);
            if self.settings.snap && !self.snap_off {
                r = (r * 2.0).round() * 0.5;
            }
            if let Some(dd) = self.sdf_profile.as_mut() {
                dd.pts[i].radius = r;
                dd.pts[i].smooth = false;
            }
            self.gizmo_readout = Some(format!("Fillet {} mm", crate::widgets::fmt_mm(r)));
            return;
        }
        let Some((q, _)) = self.profile_point(&d, &plane, p) else { return };
        if let Some(dd) = self.sdf_profile.as_mut() {
            dd.pts[i].pos = q;
            dd.hover = None;
        }
    }

    pub fn sdf_profile_release(&mut self) {
        self.gizmo_readout = None;
        if let Some(d) = self.sdf_profile.as_mut() {
            d.grab = None;
        }
    }

    /// Backspace: the last point taken off (none left: the plane too).
    pub fn sdf_profile_back(&mut self) {
        if let Some(d) = self.sdf_profile.as_mut() {
            d.pts.pop();
            if d.pts.is_empty() {
                d.plane = None;
            }
        }
    }

    /// Enter or a right click: closed when it has three points, else dropped.
    pub fn sdf_profile_enter(&mut self) {
        let n = self.sdf_profile.as_ref().map(|d| d.pts.len()).unwrap_or(0);
        if n >= 3 {
            self.sdf_profile_finish();
        } else {
            self.sdf_profile = None;
        }
    }

    /// The outline closed: one Profile shape, extruded (one undo step).
    pub fn sdf_profile_finish(&mut self) {
        let Some(d) = self.sdf_profile.take() else { return };
        let Some(plane) = d.plane else { return };
        let Some((sh, c)) = profile_shape(&d.pts, ProfileMode::Extrude) else {
            self.toast("The outline is too thin to be a profile", true);
            return;
        };
        let half = sh.size.z as f64;
        let add = self.sdf.mode == forme_core::CombineMode::Add;
        let base = plane.at(c);
        let centre = if plane.stand && add { base + plane.base.n * half } else { base };
        let into = plane.on.filter(|id| self.doc.feature(*id).is_some()).or_else(|| self.sdf_target());
        self.sdf_put("Profile", sh, centre, plane.rot(), base, into);
        self.set_gizmo(crate::state::GizmoMode::Move);
        self.toast("Profile extruded · its window: Revolve, thickness, round · 1: its points", false);
    }
}

/// A Profile shape from points drawn (plane coordinates): the points put
/// round their box's middle (returned), extruded half as deep as a sixth of
/// its size (1 to 25 mm, on 0.5 mm). None when the outline has no area.
pub fn profile_shape(pts: &[ProfilePoint], mode: ProfileMode) -> Option<(forme_core::Shape, Vec2)> {
    if pts.len() < 3 {
        return None;
    }
    let prof = Profile { points: pts.to_vec(), mode };
    let hp = prof.hull_points();
    let (lo, hi) = hp.iter().fold((Vec2::splat(f32::MAX), Vec2::splat(f32::MIN)), |(lo, hi), q| (lo.min(*q), hi.max(*q)));
    let size = hi - lo;
    // its area (the points' polygon): nothing flat
    let n = pts.len();
    let area = (0..n).map(|i| pts[i].pos.perp_dot(pts[(i + 1) % n].pos)).sum::<f32>().abs() * 0.5;
    if size.min_element() < 0.05 || area < 0.01 {
        return None;
    }
    let c = (lo + hi) * 0.5;
    let mut sh = crate::sdf::new_shape(PrimKind::Profile);
    let half = ((size.max_element() * 0.15 * 2.0).round() * 0.5).clamp(1.0, 25.0);
    sh.size = glam::Vec3::new(size.x * 0.5, size.y * 0.5, half);
    sh.profile = Some(Profile { points: pts.iter().map(|q| ProfilePoint { pos: q.pos - c, ..*q }).collect(), mode });
    Some((sh, c))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_profile_is_centred_on_its_box() {
        let pts: Vec<ProfilePoint> = [(10.0, 10.0), (30.0, 10.0), (30.0, 20.0), (10.0, 20.0)].iter().map(|(x, y)| ProfilePoint::new(Vec2::new(*x, *y))).collect();
        let (sh, c) = profile_shape(&pts, ProfileMode::Extrude).unwrap();
        assert!((c - Vec2::new(20.0, 15.0)).length() < 1e-5);
        let p = sh.profile.unwrap();
        assert!((p.points[0].pos - Vec2::new(-10.0, -5.0)).length() < 1e-5);
        // 20 mm wide: 3 mm deep each way
        assert!((sh.size.z - 3.0).abs() < 1e-5);
        // three points on a line: no profile
        let flat: Vec<ProfilePoint> = [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0)].iter().map(|(x, y)| ProfilePoint::new(Vec2::new(*x, *y))).collect();
        assert!(profile_shape(&flat, ProfileMode::Extrude).is_none());
    }

    #[test]
    fn the_profile_plane_is_right_handed() {
        for n in [DVec3::Y, DVec3::NEG_Y, DVec3::X, DVec3::NEG_X, DVec3::Z, DVec3::NEG_Z] {
            let pl = ProfilePlane::new(DVec3::ZERO, n, false, None);
            assert!((pl.base.u.cross(pl.base.v) - n).length() < 1e-9, "{n}");
            let r = pl.rot();
            assert!((r * DVec3::Z - n).length() < 1e-9);
        }
        // the ground from above: X along u, −Z along v (a top view)
        let g = ProfilePlane::new(DVec3::ZERO, DVec3::Y, true, None);
        assert!((g.base.u - DVec3::X).length() < 1e-9 && (g.base.v + DVec3::Z).length() < 1e-9);
    }
}
