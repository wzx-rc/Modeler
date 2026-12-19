//! The transform manipulator, one component common to every tab (Romain,
//! 5 Dec.: "les manipulateurs, leur fonctionnement etc doivent être un
//! seul component commun"): Forme's move arrows, plane squares and centre
//! square, its rotate rings, its scale side squares and centre cube, the
//! handle under the pointer, the colours (the axis picked in Maya's
//! yellow). Each tab gives the pivot, the frame and what is hovered,
//! dragged or picked; what a drag does stays the tab's.

use crate::theme::{accent, accent_light, accent_text, tint, AXIS_X, AXIS_Y, AXIS_Z, HOT};
use crate::view::View;
use egui::{pos2, vec2, Color32, Painter, Pos2, Rect, Shape, Stroke};
use glam::{DQuat, DVec3};

/// The arrows' length on screen, in points.
pub const ARROW: f32 = 78.0;
pub const COLORS: [Color32; 3] = [AXIS_X, AXIS_Y, AXIS_Z];

/// A part of the manipulator.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Part {
    /// Move along axis a.
    Axis(usize),
    /// Move in the plane square to axis n.
    Plane(usize),
    /// Move in the plane facing the eye (the centre square).
    Free,
    /// Turn round axis a.
    Rot(usize),
    /// Scale one side along axis a, `pos` the side moved (the one across
    /// stays).
    Side(usize, bool),
    /// Scale the same way in every direction (the centre cube).
    ScaleAll,
}

pub fn world(view: &View, w: DVec3) -> Option<Pos2> {
    view.project(w.as_vec3()).map(|p| pos2(p[0], p[1]))
}

/// World length of `pts` points on screen at `at`.
pub fn length_at(view: &View, at: DVec3, pts: f32) -> f64 {
    view.pixel_size_at((at.as_vec3() - view.eye).length()) as f64 * pts as f64
}

/// The pivot on screen and the arrows' tips (`rot` turns the world axes
/// into the manipulator's).
pub fn tips(view: &View, pivot: DVec3, rot: DQuat) -> Option<(Pos2, [Option<Pos2>; 3])> {
    let c = world(view, pivot)?;
    let k = length_at(view, pivot, ARROW);
    Some((c, [0, 1, 2].map(|a| world(view, pivot + rot * DVec3::AXES[a] * k))))
}

/// The plane squares: between two arrows, near the pivot.
pub fn plane_square(c: Pos2, ta: Pos2, tb: Pos2) -> [Pos2; 4] {
    let (da, db) = ((ta - c) * 0.28, (tb - c) * 0.28);
    let (ea, eb) = ((ta - c) * 0.46, (tb - c) * 0.46);
    [c + da + db, c + ea + db, c + ea + eb, c + da + eb]
}

pub fn in_quad(p: Pos2, q: &[Pos2; 4]) -> bool {
    let mut sign = 0.0f32;
    for i in 0..4 {
        let a = q[i];
        let b = q[(i + 1) % 4];
        let c = (b - a).x * (p - a).y - (b - a).y * (p - a).x;
        if c.abs() < 1e-6 {
            continue;
        }
        if sign == 0.0 {
            sign = c.signum();
        } else if c.signum() != sign {
            return false;
        }
    }
    true
}

pub fn dist_seg(p: Pos2, a: Pos2, b: Pos2) -> f32 {
    let ab = b - a;
    let t = ((p - a).dot(ab) / ab.length_sq().max(1e-6)).clamp(0.0, 1.0);
    (a + ab * t - p).length()
}

pub fn arrow(p: &Painter, a: Pos2, b: Pos2, color: Color32, width: f32) {
    p.line_segment([a, b], Stroke::new(width, color));
    let d = (b - a).normalized();
    let n = vec2(-d.y, d.x);
    // the Studio interface (the mock-up D3): a bigger head
    let (len, half) = if crate::theme::studio() { (15.0, 7.5) } else { (11.0, 5.5) };
    let tip = b + d * len;
    p.add(Shape::convex_polygon(vec![tip, b + n * half, b - n * half], color, Stroke::NONE));
}

/// The axes' colours and the one under the pointer. In the Studio
/// interface (Romain 22 nov., 10 h 32: "le gizmo en teinté de vert aussi
/// comme sur le concept") all three are tints of the tab's accent, told
/// apart by their lightness, and the hovered one goes white.
pub fn colors() -> ([Color32; 3], Color32) {
    if !crate::theme::studio() {
        return (COLORS, HOT);
    }
    let a = accent_light();
    let towards = if crate::theme::light() { Color32::BLACK } else { Color32::WHITE };
    ([a, a.lerp_to_gamma(towards, 0.32), accent()], if crate::theme::light() { accent_text() } else { Color32::WHITE })
}

/// The centre in the Studio interface: a white dot ringed dark (the
/// mock-up's), the accent round it when hovered or dragged.
fn studio_centre(p: &Painter, c: Pos2, on: bool) {
    if on {
        p.circle_filled(c, 11.0, tint(accent(), 0.30));
    }
    p.circle(c, 6.5, Color32::WHITE, Stroke::new(1.5, Color32::from_rgb(0x1C, 0x22, 0x1F)));
}

/// The plane squares: plane n lies between arrows a and b.
pub const PLANES: [(usize, (usize, usize)); 3] = [(2, (0, 1)), (0, (1, 2)), (1, (0, 2))];

/// The move part under the pointer: the centre square, an arrow, a plane
/// square, in that order.
pub fn move_at(c: Pos2, tips: &[Option<Pos2>; 3], p: Pos2) -> Option<Part> {
    if (p - c).length() < 9.0 {
        return Some(Part::Free);
    }
    let mut best: Option<(f32, Part)> = None;
    for (a, t) in tips.iter().enumerate() {
        if let Some(t) = t {
            let d = dist_seg(p, c + (*t - c) * 0.2, *t + (*t - c).normalized() * 10.0);
            if d < 8.0 && best.map(|b| d < b.0).unwrap_or(true) {
                best = Some((d, Part::Axis(a)));
            }
        }
    }
    if let Some((_, h)) = best {
        return Some(h);
    }
    for (n, (a, b)) in PLANES {
        if let (Some(ta), Some(tb)) = (tips[a], tips[b]) {
            if in_quad(p, &plane_square(c, ta, tb)) {
                return Some(Part::Plane(n));
            }
        }
    }
    None
}

/// The move manipulator: the plane squares, the arrows, the centre
/// square. `hot` the part under the pointer, `dragging` the one held (the
/// others hidden meanwhile), `picked` the one clicked last (Maya: yellow,
/// the middle button then drags it).
pub fn draw_move(p: &Painter, c: Pos2, tips: &[Option<Pos2>; 3], hot: Option<Part>, dragging: Option<Part>, picked: Option<Part>) {
    let lit = |x: Part| hot == Some(x) || picked == Some(x);
    let (colors, hot_col) = colors();
    let studio = crate::theme::studio();
    // the Studio interface: the plane squares only while the pointer is
    // near the manipulator (the mock-up shows its arrows alone)
    let reach = tips.iter().flatten().map(|t| t.distance(c)).fold(0.0f32, f32::max) + 24.0;
    let near = p.ctx().input(|i| i.pointer.hover_pos()).map(|h| h.distance(c) < reach).unwrap_or(false);
    for (n, (a, b)) in PLANES {
        if dragging.is_some() && dragging != Some(Part::Plane(n)) {
            continue;
        }
        if studio && !near && !lit(Part::Plane(n)) && dragging != Some(Part::Plane(n)) {
            continue;
        }
        if let (Some(ta), Some(tb)) = (tips[a], tips[b]) {
            let q = plane_square(c, ta, tb);
            let on = lit(Part::Plane(n));
            let col = if on { hot_col } else { colors[n] };
            let (fill, edge) = if studio { (if on { 0.40 } else { 0.14 }, 0.55) } else { (if on { 0.45 } else { 0.22 }, 0.8) };
            p.add(Shape::convex_polygon(q.to_vec(), tint(col, fill), Stroke::new(1.0, tint(col, edge))));
        }
    }
    for (a, t) in tips.iter().enumerate() {
        if dragging.is_some() && dragging != Some(Part::Axis(a)) && !matches!(dragging, Some(Part::Plane(n)) if n != a) {
            continue;
        }
        if let Some(t) = t {
            let on = lit(Part::Axis(a));
            let w = if studio { if on { 3.4 } else { 2.6 } } else if on { 3.0 } else { 2.2 };
            arrow(p, c + (*t - c) * if studio { 0.12 } else { 0.18 }, *t, if on { hot_col } else { colors[a] }, w);
        }
    }
    // the centre: a square (Maya's), a move on all three axes
    let on = lit(Part::Free) || dragging == Some(Part::Free);
    if studio {
        studio_centre(p, c, on);
        return;
    }
    let sq = Rect::from_center_size(c, vec2(12.0, 12.0));
    if on {
        p.rect_filled(sq, 1.5, tint(HOT, 0.35));
    }
    p.rect_stroke(sq, 1.5, Stroke::new(if on { 1.6 } else { 1.1 }, if on { HOT } else { Color32::from_gray(0xd8) }), egui::StrokeKind::Middle);
    centre_dot(p, c, 2.5);
}

pub fn centre_dot(p: &Painter, c: Pos2, r: f32) {
    if crate::theme::studio() {
        studio_centre(p, c, false);
        return;
    }
    p.circle(c, r, Color32::WHITE, Stroke::new(1.0, Color32::from_rgb(0x20, 0x22, 0x26)));
}

/// The rotate rings round the manipulator's axes: per axis, its points on
/// screen and whether each faces the eye.
pub fn rings(view: &View, pivot: DVec3, rot: DQuat) -> [Vec<(Pos2, bool)>; 3] {
    let k = length_at(view, pivot, ARROW) * 0.9;
    let eye = view.eye.as_dvec3() - pivot;
    [0usize, 1, 2].map(|a| {
        let (u, w) = (rot * DVec3::AXES[(a + 1) % 3], rot * DVec3::AXES[(a + 2) % 3]);
        (0..=72)
            .filter_map(|i| {
                let t = i as f64 / 72.0 * std::f64::consts::TAU;
                let q = u * t.cos() + w * t.sin();
                world(view, pivot + q * k).map(|s| (s, q.dot(eye) >= 0.0))
            })
            .collect()
    })
}

/// The ring under the pointer (its front half first).
pub fn ring_at(rs: &[Vec<(Pos2, bool)>; 3], p: Pos2) -> Option<Part> {
    let mut best: Option<(f32, usize)> = None;
    for (a, pts) in rs.iter().enumerate() {
        for w in pts.windows(2) {
            let d = dist_seg(p, w[0].0, w[1].0) + if w[0].1 { 0.0 } else { 3.0 };
            if d < 8.0 && best.map(|b| d < b.0).unwrap_or(true) {
                best = Some((d, a));
            }
        }
    }
    best.map(|(_, a)| Part::Rot(a))
}

pub fn draw_rings(p: &Painter, rs: &[Vec<(Pos2, bool)>; 3], hot: Option<Part>, dragging: Option<Part>, picked: Option<Part>) {
    let (colors, hot_col) = colors();
    for (a, pts) in rs.iter().enumerate() {
        if dragging.is_some() && dragging != Some(Part::Rot(a)) {
            continue;
        }
        let on = hot == Some(Part::Rot(a)) || picked == Some(Part::Rot(a));
        let col = if on { hot_col } else { colors[a] };
        for w in pts.windows(2) {
            let front = w[0].1 && w[1].1;
            p.line_segment([w[0].0, w[1].0], Stroke::new(if front { if on { 3.0 } else { 2.2 } } else { 1.2 }, if front { col } else { tint(col, 0.35) }));
        }
    }
}

/// The scale side squares under the pointer, then the centre cube.
pub fn scale_at(sides: &[(Part, Pos2)], c: Option<Pos2>, p: Pos2) -> Option<Part> {
    let mut side: Option<(f32, Part)> = None;
    for (s, q) in sides {
        let d = (*q - p).length();
        if d < 9.0 && side.map_or(true, |b| d < b.0) {
            side = Some((d, *s));
        }
    }
    if let Some((_, s)) = side {
        return Some(s);
    }
    c.filter(|c| (p - *c).length() < 10.0).map(|_| Part::ScaleAll)
}

/// The scale side squares (each in its axis' colour) and the white centre
/// cube.
pub fn draw_scale(p: &Painter, sides: &[(Part, Pos2)], c: Option<Pos2>, hot: Option<Part>, dragging: Option<Part>, picked: Option<Part>) {
    let (colors, hot_col) = colors();
    for (s, q) in sides {
        if dragging.is_some() && dragging != Some(*s) {
            continue;
        }
        let a = match s {
            Part::Side(a, _) => *a,
            _ => 0,
        };
        let on = hot == Some(*s) || dragging == Some(*s) || picked == Some(*s);
        let col = if on { hot_col } else { colors[a] };
        let r = Rect::from_center_size(*q, vec2(11.0, 11.0));
        p.rect(r, 1.5, tint(col, if on { 0.55 } else { 0.25 }), Stroke::new(1.4, col), egui::StrokeKind::Middle);
    }
    if let Some(c) = c {
        let on = hot == Some(Part::ScaleAll) || picked == Some(Part::ScaleAll);
        let ring = if crate::theme::studio() { accent_light() } else { Color32::WHITE };
        p.rect(Rect::from_center_size(c, vec2(14.0, 14.0)), 3.0, if on { tint(hot_col, 0.5) } else { tint(ring, 0.25) }, Stroke::new(1.5, if on { hot_col } else { ring }), egui::StrokeKind::Middle);
        centre_dot(p, c, 2.25);
    }
}

/// The box's frame from points: their extent along each axis of `rot`.
pub fn box_of(pts: &[DVec3], rot: DQuat) -> Option<(DVec3, DVec3)> {
    let inv = rot.inverse();
    let mut acc: Option<(DVec3, DVec3)> = None;
    for &q in pts {
        let l = inv * q;
        acc = Some(match acc {
            None => (l, l),
            Some((a, b)) => (a.min(l), b.max(l)),
        });
    }
    acc
}

/// The middle of each side of a box (in `rot`'s frame, `lo`..`hi`), none
/// across an axis it has no size along.
pub fn side_points(lo: DVec3, hi: DVec3, rot: DQuat) -> Vec<(Part, DVec3)> {
    let mid = (lo + hi) * 0.5;
    let mut out = Vec::new();
    for a in 0..3 {
        if hi[a] - lo[a] < 1e-6 {
            continue;
        }
        for pos in [false, true] {
            let mut q = mid;
            q[a] = if pos { hi[a] } else { lo[a] };
            out.push((Part::Side(a, pos), rot * q));
        }
    }
    out
}

/// An extrusion's arrow (Forme's Extrude, the same in every tab): from
/// `base` along `n`, 84 points long, at least 64 seen on screen when it
/// points at the eye. Returns its tip.
pub fn push_tip(view: &View, base: DVec3, n: DVec3) -> DVec3 {
    let mut len = length_at(view, base, 84.0);
    if let (Some(a), Some(b)) = (view.project(base.as_vec3()), view.project((base + n * len).as_vec3())) {
        let px = ((b[0] - a[0]).hypot(b[1] - a[1]) as f64).max(1.0);
        if px < 64.0 {
            len *= (64.0 / px).min(4.0);
        }
    }
    base + n * len
}

/// The arrow under the pointer (as Forme's: its last three quarters and
/// a little past its tip).
pub fn push_at(a: Pos2, b: Pos2, p: Pos2) -> bool {
    dist_seg(p, a + (b - a) * 0.25, b + (b - a).normalized() * 10.0) < 8.0
}

/// An inset's dot (Forme's Inset and Extrude, the same in every tab): a
/// line from the border `a` in to the dot `b`.
pub fn draw_inset(p: &Painter, a: Pos2, b: Pos2, col: Color32, bg: Color32, on: bool) {
    p.line_segment([a, b], Stroke::new(if on { 2.2 } else { 1.6 }, col));
    p.circle(a, 1.5, col, Stroke::NONE);
    p.circle(b, if on { 4.0 } else { 3.0 }, if on { HOT } else { bg }, Stroke::new(1.2, col));
}

pub fn draw_push(p: &Painter, a: Pos2, b: Pos2, col: Color32, bg: Color32, on: bool) {
    p.circle(a, 2.0, bg, Stroke::new(1.0, col));
    arrow(p, a, b, if on { HOT } else { col }, if on { 3.0 } else { 2.2 });
}
