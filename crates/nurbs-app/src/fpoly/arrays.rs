//! The Poly tab's Array handled as Plasticity's (Romain, 6 Dec. 2026,
//! 15 h 48: "Pour array fait comme Plasticity, il faut des gizmo interactif
//! et un pop up attribute editor"): while the Array is open (just made, or
//! its step clicked in the Sub Outliner) the view shows its copies' middles
//! and grips in place of the manipulator, and a small window beside it
//! holds its attributes (`ui::array_pop`).
//!
//! Linear: a square on the first copy (dragged along the axis: the step,
//! the copies follow) and an arrow past the last copy (pulled out: one more
//! copy per step). Radial: a square on the first copy (round the axis: the
//! angle to it sets how many), an arrow at the end of the arc (the angle,
//! the count kept) and the centre's dot (dragged on the plane square to the
//! axis: the circle's centre). Each drag is one undo step "Array".

use crate::fpoly::state::{AppState, Drag, Last, Tool};
use forme_poly::tools::{Array, ArrayKind, ARRAY_MAX};
use glam::{DQuat, DVec3, Vec2};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Grip {
    /// Linear: the first copy (the step).
    Step,
    /// Linear: the arrow past the last copy; Radial: the first copy.
    Count,
    /// Radial: the arrow at the end of the arc.
    Angle,
    /// Radial: the circle's centre.
    Centre,
}

/// A grip where it is: a square or a dot at `at`, an arrow from `from` to
/// `at`.
#[derive(Clone, Copy, Debug)]
pub struct GripAt {
    pub grip: Grip,
    pub at: DVec3,
    pub from: Option<DVec3>,
}

/// At most this many copies by a grip (the card goes to `ARRAY_MAX`).
const GRIP_MAX: usize = 100;
/// How near a grip the pointer catches it, in points.
const CATCH: f32 = 9.0;

/// The circle a Radial Array turns round, at the source's height along its
/// axis: its centre there, the way out to the source's middle, the axis.
pub fn radial_frame(a: &Array, mid: DVec3) -> (DVec3, DVec3, DVec3) {
    let n = DVec3::from_array(a.axis).normalize_or(DVec3::Y);
    let c0 = DVec3::from_array(a.centre);
    let c = c0 + n * (mid - c0).dot(n);
    (c, mid - c, n)
}

/// The turn from one copy to the next, in degrees (360 evenly all round,
/// else the last at the angle).
pub fn each_angle(a: &Array) -> f64 {
    let n = a.count.max(1) as f64;
    if a.angle.abs() >= 360.0 - 1e-6 || a.count < 2 {
        a.angle / n
    } else {
        a.angle / (n - 1.0)
    }
}

/// The parameter along the line (p0, u) of its point nearest the ray
/// (o, d); None when they run side by side.
fn closest_on_line(p0: DVec3, u: DVec3, o: DVec3, d: DVec3) -> Option<f64> {
    let w = p0 - o;
    let (a, b, c) = (u.dot(u), u.dot(d), d.dot(d));
    let (dd, e) = (u.dot(w), d.dot(w));
    let den = a * c - b * b;
    if den.abs() < 1e-9 {
        return None;
    }
    Some((b * e - c * dd) / den)
}

impl AppState {
    /// The Array open (its pop-up and grips show): just made or reopened,
    /// what is picked still what it was then.
    pub fn open_array(&self) -> Option<(u32, u32, Array)> {
        if !self.last_open() || matches!(self.tool, Tool::Cut | Tool::Create(_)) {
            return None;
        }
        match &self.last {
            Some(Last::Array { obj, key, a, .. }) => Some((*obj, *key, a.clone())),
            _ => None,
        }
    }

    /// The open Array's places: the source's middle first, then each
    /// copy's, in order.
    pub fn array_marks(&self) -> Option<(Array, Vec<DVec3>)> {
        let (obj, key, a) = self.open_array()?;
        let made = self.edit_made(obj, key).ok()?;
        let am = made.array?;
        let (mid, _) = self.array_source()?;
        Some((a, am.moves.iter().map(|(lin, t)| *lin * mid + *t).collect()))
    }

    /// A Linear Array's step (from the source to the first copy) and the
    /// source's size along the axis (the Relative offset's unit).
    fn linear_step(&self, a: &Array, pts: &[DVec3]) -> (DVec3, f64) {
        let ax = DVec3::from_array(a.axis).normalize_or(DVec3::X);
        let size_mesh = || {
            let (obj, _, _) = self.open_array()?;
            let (l, h) = self.mesh_of(obj)?.bounds()?;
            Some((h - l).dot(ax).abs())
        };
        if pts.len() >= 2 {
            let s = (pts[1] - pts[0]).dot(ax);
            let size = if a.rel.abs() > 1e-9 { (s - a.gap) / a.rel } else { size_mesh().unwrap_or(0.0) };
            (ax * s, size)
        } else {
            let size = size_mesh().unwrap_or(0.0);
            (ax * (a.rel * size + a.gap), size)
        }
    }

    /// The open Array's grips (none while a gesture of another kind lasts).
    pub fn array_grips(&self) -> Vec<GripAt> {
        let Some((a, pts)) = self.array_marks() else { return vec![] };
        let Some(&mid) = pts.first() else { return vec![] };
        let view = self.view();
        let px = |at: DVec3| crate::gizmo::length_at(&view, at, 1.0);
        let mut out = vec![];
        match a.kind {
            ArrayKind::Linear => {
                let (step, _) = self.linear_step(&a, &pts);
                let ax = DVec3::from_array(a.axis).normalize_or(DVec3::X);
                let dir = if step.dot(ax) < 0.0 { -ax } else { ax };
                out.push(GripAt { grip: Grip::Step, at: mid + step, from: None });
                let last = mid + step * (a.count.max(1) - 1) as f64;
                out.push(GripAt { grip: Grip::Count, at: last + dir * px(last) * 46.0, from: Some(last) });
            }
            ArrayKind::Radial => {
                let (c, r0, n) = radial_frame(&a, mid);
                if r0.length() > 1e-6 {
                    let each = if a.count >= 2 { each_angle(&a) } else { 30.0 };
                    out.push(GripAt { grip: Grip::Count, at: c + DQuat::from_axis_angle(n, each.to_radians()) * r0, from: None });
                    // the arrow: out of the arc by 26 points, along it
                    let end = if a.angle.abs() >= 360.0 - 1e-6 { 360.0 } else { a.angle };
                    let q = DQuat::from_axis_angle(n, end.to_radians());
                    let on = c + q * r0;
                    let k = 1.0 + px(on) * 26.0 / r0.length();
                    let foot = c + q * r0 * k;
                    let along = n.cross(q * r0).normalize_or_zero() * if end < 0.0 { -1.0 } else { 1.0 };
                    out.push(GripAt { grip: Grip::Angle, at: foot + along * px(foot) * 34.0, from: Some(foot) });
                }
                out.push(GripAt { grip: Grip::Centre, at: c, from: None });
            }
        }
        out
    }

    /// The grip under the pointer (an arrow along its line, a square or a
    /// dot within a few points).
    pub fn array_grip_at(&self, p: Vec2) -> Option<Grip> {
        let q = egui::pos2(p.x, p.y);
        let mut best: Option<(f32, Grip)> = None;
        for g in self.array_grips() {
            let Some(s) = self.screen_of(g.at) else { continue };
            let s = egui::pos2(s.x, s.y);
            let d = match g.from.and_then(|f| self.screen_of(f)) {
                Some(f) => {
                    // the head is past the tip (11 points on)
                    let f = egui::pos2(f.x, f.y);
                    let tip = s + (s - f).normalized() * 11.0;
                    crate::gizmo::dist_seg(q, f, tip)
                }
                None => (s - q).length(),
            };
            if d <= CATCH && best.map(|b| d < b.0).unwrap_or(true) {
                best = Some((d, g.grip));
            }
        }
        best.map(|b| b.1)
    }

    /// The pointer's ray in the world.
    fn ray_of(&self, p: Vec2) -> (DVec3, DVec3) {
        let (o, d) = self.view().ray(p.x, p.y);
        (o.as_dvec3(), d.as_dvec3())
    }

    /// Where the pointer is round a Radial Array's axis, in degrees from the
    /// source (on the plane through it square to the axis).
    fn radial_angle(&self, a: &Array, mid: DVec3, p: Vec2) -> Option<f64> {
        let (c, r0, n) = radial_frame(a, mid);
        let u = r0.try_normalize()?;
        let v = n.cross(u);
        let q = self.on_plane(c, n, p)? - c;
        Some(q.dot(v).atan2(q.dot(u)).to_degrees())
    }

    /// The pointer's ray on the plane through `c` square to `n`.
    fn on_plane(&self, c: DVec3, n: DVec3, p: Vec2) -> Option<DVec3> {
        let (o, d) = self.ray_of(p);
        let dn = d.dot(n);
        if dn.abs() < 1e-6 {
            return None;
        }
        let t = (c - o).dot(n) / dn;
        (t > 0.0).then(|| o + d * t)
    }

    /// A grip pressed: the Array as it is and where the pointer is along
    /// what the grip moves (`grab`: x where it began, y and z an angle's
    /// last value and its turn so far).
    pub fn begin_array_grip(&mut self, g: Grip, p: Vec2) -> bool {
        let Some((a, pts)) = self.array_marks() else { return false };
        let mid = pts[0];
        let grab = match (g, a.kind) {
            (Grip::Step | Grip::Count, ArrayKind::Linear) => {
                let (step, _) = self.linear_step(&a, &pts);
                let ax = DVec3::from_array(a.axis).normalize_or(DVec3::X);
                let dir = if step.dot(ax) < 0.0 { -ax } else { ax };
                let (o, d) = self.ray_of(p);
                let Some(t) = closest_on_line(mid, dir, o, d) else { return false };
                DVec3::new(t, 0.0, 0.0)
            }
            (Grip::Centre, _) => DVec3::ZERO,
            _ => {
                let Some(t) = self.radial_angle(&a, mid, p) else { return false };
                DVec3::new(t, t, 0.0)
            }
        };
        let (_, size) = self.linear_step(&a, &pts);
        self.drag = Some(Drag::ArrayGrip { grip: g, a0: a, grab, mid, size, scene_before: self.scene.clone() });
        true
    }

    pub fn drag_is_array(&self) -> bool {
        matches!(self.drag, Some(Drag::ArrayGrip { .. }))
    }

    /// The grip held, while one is.
    pub fn array_grip_held(&self) -> Option<Grip> {
        match &self.drag {
            Some(Drag::ArrayGrip { grip, .. }) => Some(*grip),
            _ => None,
        }
    }

    /// A grip dragged: the Array set again (Snap: half millimetres, 15°).
    pub fn update_array_grip(&mut self, p: Vec2, snap: bool) {
        let Some(Drag::ArrayGrip { grip, a0, grab, mid, size, .. }) = self.drag.clone() else { return };
        let mut a = a0.clone();
        let ax = DVec3::from_array(a0.axis).normalize_or(DVec3::X);
        let readout;
        match (grip, a0.kind) {
            (Grip::Step | Grip::Count, ArrayKind::Linear) => {
                let s0 = ax * (a0.rel * size + a0.gap);
                let dir = if s0.dot(ax) < 0.0 { -ax } else { ax };
                let len = s0.length();
                let (o, d) = self.ray_of(p);
                let Some(t) = closest_on_line(mid, dir, o, d) else { return };
                let moved = t - grab.x;
                if grip == Grip::Step {
                    // the first copy follows the pointer (past the source:
                    // the copies go the other way)
                    let raw = len + moved;
                    let mut l = if snap { (raw * 2.0).round() / 2.0 } else { (raw * 100.0).round() / 100.0 };
                    if l.abs() < 0.1 {
                        l = 0.1f64.copysign(raw);
                    }
                    let along = l * dir.dot(ax);
                    a.gap = along - a0.rel * size;
                    readout = format!("Array · step {} mm", crate::fpoly::state::fmt(l));
                } else {
                    if len < 1e-6 {
                        return;
                    }
                    // one more copy per step pulled out
                    let n = ((a0.count as f64 + (moved / len).round()).max(1.0) as usize).min(GRIP_MAX.max(a0.count));
                    a.count = n;
                    readout = format!("Array · {n} in all");
                }
            }
            (Grip::Count, ArrayKind::Radial) => {
                // the first copy round the axis: the angle to it sets how many
                let Some(t) = self.radial_angle(&a0, mid, p) else { return };
                let th = t.rem_euclid(360.0).max(1.0);
                let full = a0.angle.abs() >= 360.0 - 1e-6;
                let n = if full { (360.0 / th).round() } else { (a0.angle.abs() / th).round() + 1.0 };
                a.count = (n as usize).clamp(2, GRIP_MAX.max(a0.count));
                readout = format!("Array · {} in all", a.count);
            }
            (Grip::Angle, ArrayKind::Radial) => {
                let Some(t) = self.radial_angle(&a0, mid, p) else { return };
                // the turn so far, unwrapped past a full turn
                let dt = (t - grab.y + 180.0).rem_euclid(360.0) - 180.0;
                let turn = grab.z + dt;
                if let Some(Drag::ArrayGrip { grab: g, .. }) = self.drag.as_mut() {
                    g.y = t;
                    g.z = turn;
                }
                let end0 = if a0.angle.abs() >= 360.0 - 1e-6 { 360.0 } else { a0.angle };
                let mut ang = end0 + turn;
                if snap {
                    ang = (ang / 15.0).round() * 15.0;
                } else {
                    ang = ang.round();
                }
                let ang = if ang >= 359.5 { 360.0 } else { ang.clamp(1.0, 360.0) };
                a.angle = ang;
                readout = format!("Array · angle {}°", ang as i64);
            }
            (Grip::Centre, ArrayKind::Radial) => {
                let (c, _, n) = radial_frame(&a0, mid);
                let Some(q) = self.on_plane(c, n, p) else { return };
                let q = if snap { (q * 2.0).round() / 2.0 } else { (q * 100.0).round() / 100.0 };
                // kept on the plane through the source square to the axis
                let q = q - n * (q - c).dot(n);
                a.centre = q.to_array();
                let r = (mid - q).length();
                readout = format!("Array · radius {} mm", crate::fpoly::state::fmt(r));
            }
            _ => return,
        }
        let now = match &self.last {
            Some(Last::Array { a, .. }) => Some(a.clone()),
            _ => None,
        };
        if now.as_ref() != Some(&a) {
            self.set_array(a);
        }
        self.readout = Some(readout);
    }

    /// An Array step opened again (its step clicked in the Sub Outliner):
    /// Object mode, its object picked, its grips and its window shown.
    pub fn reopen_array(&mut self, obj: u32, key: u32) -> bool {
        let Some(forme_poly::history::EditOp::Array(a)) = self.edit_op(obj, key).cloned() else { return false };
        let Ok(made) = self.edit_made(obj, key) else { return false };
        self.set_mode(crate::fpoly::state::Mode::Object);
        self.sel_objs = vec![obj];
        self.active = Some(obj);
        self.reopen_last(Last::Array { obj, key, a, more: vec![] }, &made);
        true
    }
}

/// How many copies an Array can be set to (the card's slider and field).
pub fn count_max() -> usize {
    ARRAY_MAX
}
