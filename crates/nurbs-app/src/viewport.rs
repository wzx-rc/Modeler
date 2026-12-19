//! The 3D view's input (Maya navigation, picking on the B-rep faces, the
//! move gizmo and the size handles, 3ds Max style creation) and what is
//! drawn over it (gizmo, handles and their values, selection rectangle,
//! the kernel's status).

use crate::state::*;
use crate::theme::*;
use crate::widgets::fmt_mm;
use egui::{pos2, vec2, Align2, Color32, Id, Order, Painter, PointerButton, Pos2, Rect, Sense, Shape, Stroke};
use glam::DVec3;
use nurbs_kernel::client::Status;
use nurbs_kernel::doc::{CurveKind, PrimKind};
use nurbs_kernel::Prim;

fn p2(v: Pos2) -> [f32; 2] {
    [v.x, v.y]
}

/// Length of the gizmo's arrows (points).
const ARROW: f32 = crate::gizmo::ARROW;
use crate::gizmo::{arrow, dist_seg, Part};

pub fn show(ctx: &egui::Context, st: &mut AppState) {
    let screen = ctx.content_rect();
    st.screen = [screen.width(), screen.height()];
    egui::Area::new(Id::new("viewport")).order(Order::Background).fixed_pos(screen.min).show(ctx, |ui| {
        let (rect, resp) = ui.allocate_exact_size(screen.size(), Sense::click_and_drag());
        handle_input(ctx, st, &resp, rect);
        let p = ui.painter();
        draw_cutters(p, st);
        draw_gizmo(p, st);
        draw_vertices(p, st);
        draw_poly(p, st);
        draw_patch(p, st);
        draw_brush(p, st, ctx.input(|i| i.pointer.hover_pos()), resp.hovered() || resp.dragged());
        draw_push(p, st);
        draw_sdf_parts(p, st);
        draw_sdf_draw(p, st);
        draw_sdf_profile(p, st);
        draw_sdf_knife(p, st);
        draw_shell(p, st);
        draw_mirror(p, st);
        draw_image_sel(p, st);
        draw_array(p, st);
        draw_knife(p, st, ctx.input(|i| i.pointer.hover_pos()));
        draw_poly_cut(p, st, ctx.input(|i| i.pointer.hover_pos()));
        draw_form_brush(p, st, ctx.input(|i| i.pointer.latest_pos()));
        draw_cable(p, st, ctx.input(|i| i.pointer.hover_pos()));
        draw_text_preview(p, st, ctx.input(|i| i.pointer.hover_pos()));
        draw_measures(p, st, ctx.input(|i| i.pointer.hover_pos()), ctx.input(|i| i.modifiers.ctrl || i.modifiers.mac_cmd));
        draw_place(p, st);
        if let (Some(g), Some(h)) = (&st.round_drag, ctx.input(|i| i.pointer.latest_pos())) {
            if g.size > 1e-9 {
                let label = if g.chamfer { "Chamfer" } else { "Fillet" };
                let tension = if !g.chamfer && g.tension > 0.0 { format!(" · tension {:.2}", g.tension) } else { String::new() };
                chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, &format!("{label} {} mm{tension}", fmt_mm(g.size as f32)), HOT, HOT);
            }
        }
        if let (Some(g), Some(h)) = (&st.face_drag, ctx.input(|i| i.pointer.latest_pos())) {
            let txt = match g.what {
                FaceDragWhat::Inset => format!("Inset {} mm", fmt_mm(g.size as f32)),
                FaceDragWhat::Edge { .. } if st.face_drag_first.is_some() => format!("Along their normals {} mm", fmt_mm(g.size as f32)),
                FaceDragWhat::Edge { .. } => format!("Pull edge {} mm", fmt_mm(g.size as f32)),
            };
            chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, HOT, HOT);
        }
        draw_creation(p, st);
        draw_acquired(p, st);
        if let Some(s) = &st.snap_shown {
            draw_snap(p, st, s);
        }
        draw_marquee(p, st);
        status(p, st);
    });
    crate::marking::draw(ctx, st);
}

fn world(st: &AppState, w: DVec3) -> Option<Pos2> {
    st.view().project(w.as_vec3()).map(|p| pos2(p[0], p[1]))
}

/// Screen points of the gizmo: pivot, arrow tips.
fn gizmo_points(st: &AppState) -> Option<(Pos2, [Option<Pos2>; 3])> {
    let pivot = st.pivot()?;
    let c = world(st, pivot)?;
    let v = st.view();
    let dist = (pivot.as_vec3() - v.eye).length();
    let k = v.pixel_size_at(dist) as f64 * ARROW as f64;
    let rot = st.gizmo_rot();
    let tips = [0, 1, 2].map(|a| world(st, pivot + rot * DVec3::AXES[a] * k));
    Some((c, tips))
}

/// The handle under the pointer: a size handle, an arrow, a plane square.
pub fn handle_at(st: &AppState, p: Pos2) -> Option<Handle> {
    if st.sdf_parts_mode() {
        return sdf_part_handle_at(st, p);
    }
    // the selected Shell's dot (or its line across the wall)
    if let Some(g) = st.shell_grip() {
        if let (Some(a), Some(b)) = (world(st, g.from), world(st, g.at)) {
            if (b - p).length() < 10.0 || dist_seg(p, a, b) < 5.0 {
                return Some(Handle::ShellThick);
            }
        }
    }
    // the selected inset or extrusion: its dot, its arrow
    if let Some(hs) = st.push_handles() {
        if let Some((_, _, k)) = hs.inset {
            if world(st, k).map(|q| (q - p).length() < 10.0).unwrap_or(false) {
                return Some(Handle::PushInset);
            }
        }
        if let (Some(a), Some(b)) = (world(st, hs.base), world(st, hs.tip)) {
            if dist_seg(p, a + (b - a) * 0.25, b + (b - a).normalized() * 10.0) < 8.0 {
                return Some(Handle::PushDepth);
            }
        }
    }
    // the selected Array's grips: its squares first, then its arrows
    let grips = st.array_grips();
    for g in grips.iter().filter(|g| g.from.is_none()) {
        if world(st, g.at).map(|q| (q - p).length() < 9.0).unwrap_or(false) {
            return Some(g.handle);
        }
    }
    for g in grips.iter() {
        if let (Some(f), Some(b)) = (g.from.and_then(|f| world(st, f)), world(st, g.at)) {
            if dist_seg(p, f + (b - f) * 0.3, b + (b - f).normalized() * 10.0) < 8.0 {
                return Some(g.handle);
            }
        }
    }
    if st.tool != Tool::Select || st.creation.is_some() {
        return None;
    }
    // Q: no gizmo; E and R: rings and scale handles (shapes only)
    match st.gizmo {
        GizmoMode::Select => return None,
        GizmoMode::Rotate if st.sel_mode == SelMode::Object || st.poly_comp() || st.sdf_comp() => return ring_at(st, p),
        GizmoMode::Scale => return scale_at(st, p),
        GizmoMode::Universal => return universal_at(st, p),
        _ => {}
    }
    // (the move gizmo has no size dots: Romain 20 nov., 11 h 44, "enlève
    // les 4 points de scale avec le translate"; R scales)
    let (c, tips) = gizmo_points(st)?;
    // T in a component mode: its one arrow along the normals
    if st.transform_on() {
        let t = tips[1]?;
        return (dist_seg(p, c, t + (t - c).normalized() * 12.0) < 10.0).then_some(Handle::Axis(1));
    }
    // the centre (Maya), an arrow, a plane square: the common manipulator
    crate::gizmo::move_at(c, &tips, p).map(handle_of)
}

/// The common manipulator's part as this tab's handle, and back.
fn handle_of(x: Part) -> Handle {
    match x {
        Part::Axis(a) => Handle::Axis(a),
        Part::Plane(n) => Handle::Plane(n),
        Part::Free => Handle::Free,
        Part::Rot(a) => Handle::Rot(a),
        Part::Side(a, pos) => {
            let mut s = [0i8; 3];
            s[a] = if pos { 1 } else { -1 };
            Handle::Cage(s)
        }
        Part::ScaleAll => Handle::ScaleAll,
    }
}

fn part_of(h: Handle) -> Option<Part> {
    match h {
        Handle::Axis(a) => Some(Part::Axis(a)),
        Handle::Plane(n) => Some(Part::Plane(n)),
        Handle::Free => Some(Part::Free),
        Handle::Rot(a) => Some(Part::Rot(a)),
        Handle::ScaleAll => Some(Part::ScaleAll),
        Handle::Cage(s) if s.iter().filter(|v| **v != 0).count() == 1 => {
            let a = s.iter().position(|v| *v != 0).unwrap_or(0);
            Some(Part::Side(a, s[a] > 0))
        }
        _ => None,
    }
}

/// The rotate gizmo's rings: per world axis, its points on screen and
/// whether each faces the eye.
fn rings(st: &AppState) -> Option<[Vec<(Pos2, bool)>; 3]> {
    let pivot = st.pivot()?;
    Some(crate::gizmo::rings(&st.view(), pivot, glam::DQuat::IDENTITY))
}

fn ring_at(st: &AppState, p: Pos2) -> Option<Handle> {
    crate::gizmo::ring_at(&rings(st)?, p).map(handle_of)
}

/// The scale gizmo (the classic one again: Romain 21 nov., 0 h 11, "oublie
/// la box à poignées et reviens au classique"): the pivot, the tips along
/// the shape's own axes.
fn scale_points(st: &AppState) -> Option<(Pos2, [Option<Pos2>; 3])> {
    let pivot = st.pivot()?;
    let frame = st.scale_frame()?;
    let c = world(st, pivot)?;
    let v = st.view();
    let k = v.pixel_size_at((pivot.as_vec3() - v.eye).length()) as f64 * ARROW as f64;
    Some((c, [0, 1, 2].map(|a| world(st, pivot + frame * DVec3::AXES[a] * k))))
}

/// The scale gizmo's side grips (Romain 24 nov., 7 h 16: "que je puisse
/// seulement scale dans une direction… plutôt qu'un point, un carré comme
/// les équerres du Transform"): a square in the middle of each side of the
/// box round what is selected, in the shape's own frame; a drag scales
/// along that axis only, the side across staying (`cage.rs`).
fn side_grips(st: &AppState) -> Vec<([i8; 3], Pos2)> {
    let Some(c) = st.cage() else { return vec![] };
    c.grips().into_iter().filter(|s| s.iter().filter(|v| **v != 0).count() == 1).filter_map(|s| world(st, c.point(s)).map(|q| (s, q))).collect()
}

fn scale_at(st: &AppState, p: Pos2) -> Option<Handle> {
    // the side squares scale along one axis, the centre's white cube the
    // same way in every direction (none for a vertex alone)
    let sides: Vec<(Part, Pos2)> = side_grips(st).into_iter().filter_map(|(s, q)| part_of(Handle::Cage(s)).map(|x| (x, q))).collect();
    let c = if st.lone_vertex() { None } else { scale_points(st).map(|x| x.0) };
    crate::gizmo::scale_at(&sides, c, p).map(handle_of)
}

/// The universal box (Y): its arrows (one out of each side: the side's
/// grip, its tip, its axis), its arcs (a quarter circle round each edge's
/// middle: its points, its axis; Object mode only), the centre.
struct UniBox {
    arrows: Vec<(Pos2, Pos2, usize)>,
    arcs: Vec<(Vec<Pos2>, usize)>,
    /// A vertex alone: an arrow along each edge leaving it (`Handle::Slide`).
    slides: Vec<(Pos2, Pos2, u8)>,
    centre: Pos2,
}

fn universal(st: &AppState) -> Option<UniBox> {
    let c = st.cage()?;
    let centre = st.pivot().and_then(|q| world(st, q))?;
    let v = st.view();
    let px = |q: DVec3| v.pixel_size_at((q.as_vec3() - v.eye).length()) as f64;
    let mut arrows = vec![];
    for s in c.grips().into_iter().filter(|s| s.iter().filter(|x| **x != 0).count() == 1) {
        let a = s.iter().position(|x| *x != 0).unwrap_or(0);
        let q = c.point(s);
        let out = c.axis(a) * s[a] as f64;
        if let (Some(b), Some(t)) = (world(st, q + out * px(q) * 10.0), world(st, q + out * px(q) * 42.0)) {
            arrows.push((b, t, a));
        }
    }
    // in a component mode, an axis the box has no size along (a face's
    // normal, across an edge) gets its arrow out of the centre: a face
    // moves along its normal (Romain 24 nov., 11 h 04)
    let size = c.hi - c.lo;
    let alone = st.sel_mode == SelMode::Vertex && size.max_element() < 1e-6;
    if st.sel_mode != SelMode::Object && !alone {
        let q = st.pivot().unwrap_or(c.point([0, 0, 0]));
        for a in 0..3 {
            if size[a] < 1e-6 {
                let out = c.axis(a);
                if let (Some(b), Some(t)) = (world(st, q + out * px(q) * 24.0), world(st, q + out * px(q) * 60.0)) {
                    arrows.push((b, t, a));
                }
            }
        }
    }
    let mut slides = vec![];
    if alone {
        let q = st.pivot().unwrap_or(c.point([0, 0, 0]));
        for (i, d) in st.slide_dirs().into_iter().enumerate() {
            if let (Some(b), Some(t)) = (world(st, q + d * px(q) * 24.0), world(st, q + d * px(q) * 60.0)) {
                slides.push((b, t, i as u8));
            }
        }
    }
    let mut arcs = vec![];
    if st.sel_mode == SelMode::Object {
        for s in c.grips().into_iter().filter(|s| s.iter().filter(|x| **x != 0).count() == 2) {
            let a = s.iter().position(|x| *x == 0).unwrap_or(0);
            let (b, d) = ((a + 1) % 3, (a + 2) % 3);
            let m = c.point(s);
            let (u, w) = (c.axis(b) * s[b] as f64, c.axis(d) * s[d] as f64);
            let r = px(m) * 18.0;
            let pts: Vec<Pos2> = (0..=12)
                .filter_map(|i| {
                    let t = i as f64 / 12.0 * std::f64::consts::FRAC_PI_2;
                    world(st, m + (u * t.cos() + w * t.sin()) * r)
                })
                .collect();
            arcs.push((pts, a));
        }
    }
    Some(UniBox { arrows, arcs, slides, centre })
}

fn universal_at(st: &AppState, p: Pos2) -> Option<Handle> {
    // the side squares and the white cube first (as R's)
    if let Some(h) = scale_at(st, p) {
        return Some(h);
    }
    let u = universal(st)?;
    let mut best: Option<(f32, Handle)> = None;
    let mut take = |d: f32, h: Handle| {
        if d < 8.0 && best.map_or(true, |b| d < b.0) {
            best = Some((d, h));
        }
    };
    for (b, t, a) in &u.arrows {
        take(dist_seg(p, *b, *t + (*t - *b).normalized() * 6.0), Handle::Axis(*a));
    }
    for (pts, a) in &u.arcs {
        for w in pts.windows(2) {
            take(dist_seg(p, w[0], w[1]), Handle::Rot(*a));
        }
    }
    for (b, t, i) in &u.slides {
        take(dist_seg(p, *b, *t + (*t - *b).normalized() * 6.0), Handle::Slide(*i));
    }
    // the ring round the centre: on all three axes, facing the eye
    take(((p - u.centre).length() - 20.0).abs() + 1.0, Handle::Free);
    best.map(|b| b.1)
}

fn draw_universal(p: &Painter, st: &AppState, hot: Option<Handle>, dragging: Option<Handle>) {
    let colors = [AXIS_X, AXIS_Y, AXIS_Z];
    let Some(u) = universal(st) else { return };
    let on = |h: Handle| hot == Some(h) || dragging == Some(h);
    let shown = |h: Handle| dragging.is_none() || dragging == Some(h);
    // the box, faint
    if let Some(cb) = st.cage() {
        for (a0, b0) in cb.edges() {
            if let (Some(a1), Some(b1)) = (world(st, a0), world(st, b0)) {
                p.line_segment([a1, b1], Stroke::new(1.0, tint(Color32::WHITE, if dragging.is_some() { 0.18 } else { 0.3 })));
            }
        }
    }
    for (b, t, a) in &u.arrows {
        let h = Handle::Axis(*a);
        if shown(h) {
            arrow(p, *b, *t, if on(h) { HOT } else { colors[*a] }, if on(h) { 2.8 } else { 2.0 });
        }
    }
    let sliding = st.slide_dir.filter(|_| dragging == Some(Handle::Axis(0)));
    for (b, t, i) in &u.slides {
        let h = Handle::Slide(*i);
        // while one slides only its own stays (the vertex's edges may
        // have moved with it: the nearest way)
        let mine = sliding.map(|d| st.slide_dirs().get(*i as usize).map(|e| e.dot(d) > 0.99).unwrap_or(false));
        if !(shown(h) || mine == Some(true)) {
            continue;
        }
        let lit = on(h) || mine == Some(true);
        arrow(p, *b, *t, if lit { HOT } else { Color32::from_rgb(0xF2, 0xC9, 0x4C) }, if lit { 2.8 } else { 2.0 });
    }
    for (pts, a) in &u.arcs {
        let h = Handle::Rot(*a);
        if shown(h) && pts.len() > 1 {
            p.add(Shape::line(pts.clone(), Stroke::new(if on(h) { 3.0 } else { 2.0 }, if on(h) { HOT } else { colors[*a] })));
        }
    }
    let ring = on(Handle::Free);
    if shown(Handle::Free) {
        p.circle_stroke(u.centre, 20.0, Stroke::new(if ring { 2.4 } else { 1.4 }, if ring { HOT } else { tint(Color32::WHITE, 0.6) }));
    }
    // the side squares and the white cube, as R's
    for (sg, q) in side_grips(st) {
        let h = Handle::Cage(sg);
        if !shown(h) {
            continue;
        }
        let a = sg.iter().position(|v| *v != 0).unwrap_or(0);
        let col = if on(h) { HOT } else { colors[a] };
        p.rect(Rect::from_center_size(q, vec2(11.0, 11.0)), 1.5, tint(col, if on(h) { 0.55 } else { 0.25 }), Stroke::new(1.4, col), egui::StrokeKind::Middle);
    }
    if shown(Handle::ScaleAll) && !st.lone_vertex() {
        let all = on(Handle::ScaleAll);
        p.rect(Rect::from_center_size(u.centre, vec2(14.0, 14.0)), 3.0, if all { tint(HOT, 0.5) } else { tint(Color32::WHITE, 0.25) }, Stroke::new(1.5, if all { HOT } else { Color32::WHITE }), egui::StrokeKind::Middle);
    }
    if let Some(t) = &st.gizmo_readout {
        chip(p, u.centre + vec2(24.0, 14.0), Align2::LEFT_TOP, t, HOT, HOT);
    }
}

/// The scale cage's grip under the pointer (corners first, then edges,
/// then faces, when they lie as near). Not used since 21 nov. (the classic
/// gizmo is back); kept with `cage.rs` should the cage be asked again.
#[allow(dead_code)]
fn cage_at(st: &AppState, p: Pos2) -> Option<Handle> {
    let c = st.cage()?;
    let mut best: Option<(f32, [i8; 3])> = None;
    for s in c.grips() {
        let Some(q) = world(st, c.point(s)) else { continue };
        let n = s.iter().filter(|v| **v != 0).count() as f32;
        let d = (q - p).length() - n * 0.5;
        if d < 9.0 && best.map(|b| d < b.0).unwrap_or(true) {
            best = Some((d, s));
        }
    }
    best.map(|(_, s)| Handle::Cage(s))
}

fn handle_input(ctx: &egui::Context, st: &mut AppState, resp: &egui::Response, rect: Rect) {
    let hover = ctx.input(|i| i.pointer.hover_pos());
    st.interacting = st.drag.is_some() || st.creation.is_some() || st.scan_round.is_some() || st.scan_slot.is_some() || st.slot_draw.is_some();

    // Maya navigation: Alt + left = orbit, Alt + middle = pan, Alt + right =
    // zoom, whatever the tool. With a pen (Romain 22 nov.: "full stylet"),
    // the tip alone: Alt + Shift + left pans, Alt + Ctrl + left zooms, and
    // the pen's barrel button held counts as Alt (`pen.rs`)
    // (not on the frame a button goes down: a pen's tip may come down far
    // from where it was last seen, the view would jump)
    let (alt, d, l, m, r, nav_shift, nav_ctrl) = ctx.input(|i| {
        (
            i.modifiers.alt || crate::pen::barrel(),
            if i.pointer.any_pressed() { egui::Vec2::ZERO } else { i.pointer.delta() },
            i.pointer.button_down(PointerButton::Primary),
            i.pointer.button_down(PointerButton::Middle),
            i.pointer.button_down(PointerButton::Secondary),
            i.modifiers.shift,
            i.modifiers.ctrl || i.modifiers.mac_cmd,
        )
    });
    let in_base = st.creation.as_ref().map(|c| c.phase == Phase::Base).unwrap_or(false);
    // (a press begun over an island is the island's)
    if alt && (resp.hovered() || resp.dragged() || resp.is_pointer_button_down_on()) && !in_base && st.drag.is_none() {
        if (l || m || r) && d != egui::Vec2::ZERO {
            st.stop_flight();
            if l && nav_shift {
                st.camera.pan(d.x, d.y, rect.height());
            } else if l && nav_ctrl {
                st.camera.zoom(((d.x + d.y) * 0.004).exp());
            } else if l {
                st.camera.orbit(d.x, d.y);
            } else if m {
                st.camera.pan(d.x, d.y, rect.height());
            } else {
                st.camera.zoom(((d.x + d.y) * 0.004).exp());
            }
            st.interacting = true;
        }
        if l || m || r || resp.clicked() || resp.drag_stopped() {
            return;
        }
    }
    // the marking menu (right button) takes the pointer while it is open
    if crate::marking::input(ctx, st, rect) {
        return;
    }
    if resp.hovered() {
        let (scroll, zoom) = ctx.input(|i| (i.smooth_scroll_delta, i.zoom_delta()));
        if (zoom - 1.0).abs() > 1e-4 {
            st.stop_flight();
            st.camera.zoom(zoom);
        } else if scroll.y.abs() > 0.0 {
            st.stop_flight();
            st.camera.zoom((scroll.y * 0.0022).exp());
        }
    }
    // the middle button alone pans too (no tool uses it)
    if m && !alt && d != egui::Vec2::ZERO && (resp.hovered() || resp.dragged()) {
        st.stop_flight();
        st.camera.pan(d.x, d.y, rect.height());
        st.interacting = true;
        return;
    }

    let (shift, ctrl) = ctx.input(|i| (i.modifiers.shift, i.modifiers.ctrl || i.modifiers.mac_cmd));
    // Ctrl held: no snapping to the part's points
    st.snap_off = ctrl;
    st.shift_held = shift;
    st.alt_held = ctx.input(|i| i.modifiers.alt);
    // D held (Maya): a click or a drag puts the gizmo's pivot on the point
    // under the pointer; the moves then carry that point onto the points
    // of interest
    let d_held = !ctrl && !ctx.egui_wants_keyboard_input() && ctx.input(|i| i.key_down(egui::Key::D));
    let editing = d_held && st.tool == Tool::Select && st.drag.is_none() && st.push.is_none() && st.pivot().is_some();
    if st.pivot_edit && !editing {
        st.snap_shown = None;
    }
    st.pivot_edit = editing;
    if editing {
        let at = hover.or(resp.interact_pointer_pos()).map(p2);
        st.snap_shown = at.and_then(|p| st.pivot_target(p));
        if resp.clicked_by(PointerButton::Primary) || resp.dragged_by(PointerButton::Primary) {
            if let Some(p) = at {
                st.put_pivot(p);
            }
        }
        st.hot_handle = None;
        return;
    }
    // the points of interest the pointer passes over: the guides line up
    // with them
    let placing = matches!(st.tool, Tool::Create(_)) || st.drag.as_ref().map(|d| matches!(d.handle, Handle::Axis(_) | Handle::Plane(_) | Handle::Free | Handle::Size(_))).unwrap_or(false);
    if let (true, Some(h), true) = (placing, hover, resp.hovered() || resp.dragged()) {
        let mut skip: Vec<nurbs_kernel::FeatureId> = st.drag.as_ref().map(|d| d.start.iter().map(|f| f.id).collect()).unwrap_or_default();
        skip.extend(st.creation.as_ref().map(|c| c.id));
        st.acquire(p2(h), &skip);
    }

    // pre-selection: the feature under the pointer, the handle under it
    let over_ui = !resp.hovered() && !resp.dragged();
    st.hot_handle = if st.drag.is_none() && !over_ui { hover.and_then(|h| handle_at(st, h)) } else { st.drag.as_ref().map(|d| d.handle) };
    let select = st.tool == Tool::Select && !st.poly_comp();
    let knife = matches!(st.tool, Tool::Knife | Tool::Point);
    let edges = (select && st.sel_mode == SelMode::Edge) || knife;
    let faces = (select && st.sel_mode == SelMode::Face) || matches!(st.tool, Tool::Push(_) | Tool::ShellPick);
    let verts = select && st.sel_mode == SelMode::Vertex;
    if st.drag.is_none() && st.round_drag.is_none() && st.face_drag.is_none() && st.creation.is_none() && st.marquee.is_none() && st.push.is_none() && !over_ui {
        st.hover_hit = hover.and_then(|h| st.pick_at(p2(h)));
        st.hover_edge = if edges { hover.and_then(|h| st.pick_edge(p2(h))) } else { None };
        st.hover_vertex = if verts { hover.and_then(|h| st.pick_vertex(p2(h))) } else { None };
        st.hover_face = if faces { st.hover_hit.map(|h| h.face) } else { None };
        // Ctrl: a cut across the face from the edge under the pointer (no point catches)
        // Shift alone: corners and middles catch, and the point lines up
        // with the one before (25 nov.); else nothing catches
        let kp = match (knife, st.tool == Tool::Knife && ctrl) {
            (false, _) => None,
            (true, false) => hover.and_then(|h| st.knife_pick(p2(h), shift)),
            (true, true) => hover.and_then(|h| st.knife_loop_point(p2(h), shift)).map(|(e, q, f)| (e, q, f, false, None)),
        };
        st.knife_hover = kp.map(|k| k.1);
        st.knife_hover_point = kp.map(|k| k.3).unwrap_or(false);
        st.knife_guide = kp.and_then(|k| k.4);
        st.knife_preview = if st.tool == Tool::Knife && ctrl {
            hover.and_then(|h| st.knife_loop_at(p2(h), shift)).map(|(v, closed)| (v.iter().map(|q| q.at).collect(), closed))
        } else {
            None
        };
        // the notch shown by the pointer: how far along the edge
        if st.tool == Tool::Knife && st.drag.is_none() {
            st.gizmo_readout = if ctrl { hover.and_then(|h| st.knife_loop_point(p2(h), shift)).map(|(_, _, f)| format!("{:.0} %", f * 100.0)) } else { None };
        }
        let by_feature = (select && matches!(st.sel_mode, SelMode::Object | SelMode::Edge)) || st.tool == Tool::Align;
        st.hover_feature = if st.hot_handle.is_none() && by_feature {
            if st.sel_mode == SelMode::Object {
                // a mesh in front of the part counts too
                hover.and_then(|h| st.pick_object(p2(h)))
            } else {
                hover.and_then(|h| st.pick_path(p2(h))).or_else(|| st.hover_hit.and_then(|h| st.feature_of_face(h.face)))
            }
        } else {
            None
        };
        // Object mode (Maya): the whole element, its operations' faces too
        if st.sel_mode == SelMode::Object {
            st.hover_feature = st.hover_feature.map(|id| st.element_of(id));
        }
        // edges: only a fillet's faces light up (a click there selects it)
        if edges && (st.hover_edge.is_some() || st.hover_feature.and_then(|id| st.doc.feature(id)).map(|f| f.round.is_none()).unwrap_or(true)) {
            st.hover_feature = None;
        }
    } else if over_ui {
        st.hover_hit = None;
        st.hover_edge = None;
        st.hover_feature = None;
        st.hover_face = None;
        st.hover_vertex = None;
    }
    // a closed group lights whole under the pointer (a click takes it all)
    st.hover_also = match st.hover_feature {
        Some(id) if select && st.sel_mode == SelMode::Object => Some(st.pick_ids(id)).filter(|v| v.len() > 1).unwrap_or_default(),
        _ => vec![],
    };

    // an inset or extrusion under way, whatever started it
    if st.push.is_some() {
        let held = st.push.as_ref().map(|g| g.held).unwrap_or(false);
        let at = hover.or(resp.interact_pointer_pos()).map(p2);
        if let Some(p) = at {
            st.push_move(p);
        }
        let p = at.unwrap_or(p2(rect.center()));
        if held {
            if resp.drag_stopped() || !l {
                st.push_next(p);
            }
        } else if resp.clicked_by(PointerButton::Primary) || resp.drag_started_by(PointerButton::Primary) {
            st.push_next(p);
        }
        return;
    }

    // a curve pulled into a solid (Ctrl + E on a curve, or its window's
    // Extrude): the pointer sets its height, a click keeps it
    if st.curve_pull.is_some() {
        if let Some(p) = hover.or(resp.interact_pointer_pos()).map(p2) {
            st.update_curve_pull(p);
            st.interacting = true;
        }
        if resp.clicked_by(PointerButton::Primary) || resp.drag_stopped() {
            st.finish_curve_pull();
        } else if resp.clicked_by(PointerButton::Secondary) {
            st.abort_gestures();
        }
        return;
    }

    // the Sculpt tab's brush: a press on the clay sculpts it (Ctrl digs,
    // Shift smooths); a click off the clay picks what is there
    if st.tool == Tool::Sculpt {
        if st.stroke.is_some() {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                st.stroke_to(p2(p), false);
            }
            st.interacting = true;
            if resp.drag_stopped() || !l {
                st.end_stroke();
            }
            return;
        }
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            if st.begin_stroke(p2(origin), ctrl, shift) {
                if let Some(p) = hover {
                    st.stroke_to(p2(p), false);
                }
            }
        } else if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover).map(p2) {
                // a click on the clay: one dab; elsewhere: a pick
                if st.begin_stroke(p, ctrl, shift) {
                    st.end_stroke();
                } else {
                    let id = st.pick_object(p).map(|id| st.element_of(id));
                    st.select(id, shift || ctrl);
                }
            }
        }
        return;
    }
    // the Poly tab: Extrude / Inset following the pointer until a click
    if st.poly_pull.is_some() {
        if let Some(p) = hover.or(resp.interact_pointer_pos()) {
            st.update_poly_pull(p2(p));
            st.interacting = true;
        }
        if resp.clicked_by(PointerButton::Primary) || resp.drag_stopped() {
            st.finish_poly_pull();
        } else if resp.clicked_by(PointerButton::Secondary) {
            st.cancel_poly_pull();
        }
        return;
    }
    // the Bevel following the pointer: its travel sets the width, a click
    // keeps it, a right click drops it
    if st.poly_bevel.as_ref().map(|b| b.live).unwrap_or(false) {
        if let Some(p) = hover.or(resp.interact_pointer_pos()) {
            st.update_poly_bevel(p2(p));
            st.interacting = true;
        }
        if resp.clicked_by(PointerButton::Primary) || resp.drag_stopped() {
            st.finish_poly_bevel();
        } else if resp.clicked_by(PointerButton::Secondary) {
            st.cancel_poly_bevel();
        }
        return;
    }
    // the Cut tool (Maya's Multi-Cut): the point a click would put, the
    // line from the cut's last point; Ctrl: the loop it would insert
    if st.tool == Tool::PolyCut {
        st.poly_cut_hover = if over_ui { None } else { hover.and_then(|h| st.poly_cut_at(p2(h))) };
        st.poly_loop = match (ctrl, st.poly_cut_hover) {
            (true, Some(at)) => st.poly_cut_loop_preview(at),
            _ => vec![],
        };
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.poly_cut_click(p2(p), ctrl);
                st.poly_cut_hover = st.poly_cut_at(p2(p));
                st.poly_loop.clear();
            }
        } else if resp.clicked_by(PointerButton::Secondary) {
            if st.poly_cut.is_some() {
                st.end_poly_cut();
            } else {
                st.select_tool();
            }
        }
        return;
    }
    // Insert Edge Loop: the loop under the pointer, a click cuts it
    if st.tool == Tool::PolyLoop {
        st.poly_loop = if over_ui { vec![] } else { hover.map(|h| st.poly_loop_preview(p2(h))).unwrap_or_default() };
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.poly_loop_at(p2(p));
                st.poly_loop.clear();
            }
        } else if resp.clicked_by(PointerButton::Secondary) {
            st.select_tool();
        }
        return;
    }
    // the selected Shell's faces to open (`shell.rs`): a click opens one
    if st.tool == Tool::ShellPick {
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.shell_pick(p2(p));
            }
        } else if resp.clicked_by(PointerButton::Secondary) {
            st.select_tool();
        }
        return;
    }
    // a linked surface in its NURBS state, Vertex mode: its contour's
    // points (clicks, rectangles, the gizmo on them; a drag on a point moves
    // it at once, in the plane facing the eye)
    if st.patch_comp() {
        if st.patch_drag.is_none() && st.marquee.is_none() {
            st.patch_hover = if over_ui { None } else { hover.and_then(|h| st.patch_hover_at(p2(h))) };
        }
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            if let Some(h) = handle_at(st, origin) {
                st.begin_drag(h, p2(origin));
            } else if let Some(k) = st.patch_hover_at(p2(origin)) {
                if !st.patch_picked().contains(&k) {
                    if let Some(id) = st.linked_target() {
                        st.patch_sel = Some(crate::linked::PatchSel { id, cvs: vec![k] });
                    }
                }
                st.begin_drag(Handle::Free, p2(origin));
            } else {
                st.marquee = Some((p2(origin), p2(origin)));
            }
        }
        if resp.dragged_by(PointerButton::Primary) {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                if st.patch_drag.is_some() {
                    st.update_patch_drag(p2(p));
                    st.interacting = true;
                } else if let Some(mq) = &mut st.marquee {
                    mq.1 = p2(p);
                }
            }
        }
        if resp.drag_stopped() {
            if st.patch_drag.is_some() {
                st.end_patch_drag();
            } else if let Some((a, b)) = st.marquee.take() {
                st.patch_marquee(a, b, shift, ctrl);
            }
        }
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.patch_click(p2(p), shift, ctrl);
            }
        }
        return;
    }
    // the Poly tab's Vertex, Edge and Face modes: a Poly mesh's components
    // (clicks, rectangles, the gizmo on them)
    if st.poly_comp() && st.tool == Tool::Select {
        if st.poly_drag.is_none() && st.marquee.is_none() {
            st.poly_hover = if over_ui { None } else { hover.and_then(|h| st.poly_hover_at(p2(h))) };
        }
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            if let Some(h) = handle_at(st, origin) {
                st.begin_drag(h, p2(origin));
            } else {
                st.marquee = Some((p2(origin), p2(origin)));
            }
        }
        if resp.dragged_by(PointerButton::Primary) {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                if st.poly_drag.is_some() {
                    st.update_poly_drag(p2(p));
                    st.interacting = true;
                } else if let Some(mq) = &mut st.marquee {
                    mq.1 = p2(p);
                }
            }
        }
        if resp.drag_stopped() {
            if st.poly_drag.is_some() {
                st.end_poly_drag();
            } else if let Some((a, b)) = st.marquee.take() {
                st.poly_marquee(a, b, shift, ctrl);
            }
        }
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.poly_click(p2(p), shift, ctrl);
            }
        }
        return;
    }

    // the SDF tab in Face or Edge mode: the Cube's faces and edges
    // (`sdf_cage.rs`): a click picks one, its arrow, square or dot dragged
    // a shape armed to be drawn on the scan (`sdf_draw.rs`): pressed on it,
    // dragged out from its middle, made on release
    if st.workspace == crate::workspace::Workspace::Sdf && st.sdf_draw.is_some() {
        if ctx.input(|i| i.key_pressed(egui::Key::Escape)) || resp.clicked_by(PointerButton::Secondary) {
            st.sdf_draw = None;
            st.gizmo_readout = None;
            return;
        }
        let pressing = st.sdf_draw.as_ref().map(|d| d.base.is_some()).unwrap_or(false);
        if !pressing {
            st.sdf_draw_hover(hover.map(p2));
        }
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            st.sdf_draw_press(p2(origin));
        }
        if resp.dragged_by(PointerButton::Primary) {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                st.sdf_draw_drag(p2(p));
                st.interacting = true;
            }
        }
        if resp.drag_stopped() {
            st.sdf_draw_release();
        }
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                if st.sdf_draw_press(p2(p)) {
                    st.sdf_draw_release();
                }
            }
        }
        return;
    }
    // a 2D profile being drawn (L, `sdf_profile.rs`): clicks put its
    // points, a drag moves one (Ctrl: rounds its corner), a right click
    // closes it
    if st.workspace == crate::workspace::Workspace::Sdf && st.sdf_profile.is_some() {
        if resp.clicked_by(PointerButton::Secondary) {
            st.sdf_profile_enter();
            return;
        }
        let grabbing = st.sdf_profile.as_ref().map(|d| d.grab.is_some()).unwrap_or(false);
        if !grabbing {
            st.sdf_profile_hover(hover.map(p2));
        }
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            st.sdf_profile_press(p2(origin), ctrl);
        }
        if resp.dragged_by(PointerButton::Primary) {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                st.sdf_profile_drag(p2(p));
            }
        }
        if resp.drag_stopped() {
            st.sdf_profile_release();
        }
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.sdf_profile_click(p2(p), shift);
            }
        }
        return;
    }
    // the SDF tab's Knife (K): a loop round a Cube across the edge clicked
    if st.workspace == crate::workspace::Workspace::Sdf && st.tool == Tool::Select && st.sdf_knife {
        st.sdf_knife_hover(hover.map(p2), ctrl);
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.sdf_knife_click(p2(p), ctrl);
            }
        }
        if resp.clicked_by(PointerButton::Secondary) {
            st.end_sdf_knife();
        }
        return;
    }
    if st.workspace == crate::workspace::Workspace::Sdf && st.tool == Tool::Select && st.sdf_parts_mode() {
        st.sdf_extrude_check();
        if st.sdf_part_drag.is_none() {
            st.sdf_part_hover(hover.map(p2));
        }
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            if let Some(h) = sdf_part_handle_at(st, origin) {
                st.begin_sdf_part_drag(h, p2(origin));
            } else if st.begin_pts_direct(p2(origin), shift, ctrl) {
                // a Profile's or a Polyhedron's point (or edge) dragged at
                // once, Ctrl: a Profile's corner rounded (`sdf_pts.rs`)
            } else if shift || ctrl || !st.begin_sdf_edge_direct(p2(origin), shift) {
                // a drag on an edge bevels it at once (Romain 7 Dec.: "le
                // bevel direct mode sur une arête comme dans l'espace
                // NURBS"); elsewhere, or with Shift / Ctrl, a rectangle
                // picks the parts (Maya's combos, as Poly's)
                st.marquee = Some((p2(origin), p2(origin)));
            }
        }
        if resp.dragged_by(PointerButton::Primary) && st.sdf_part_drag.is_some() {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                st.update_sdf_part_drag(p2(p), ctrl);
                st.interacting = true;
            }
        } else if resp.dragged_by(PointerButton::Primary) {
            if let (Some(p), Some(mq)) = (hover.or(resp.interact_pointer_pos()), st.marquee.as_mut()) {
                mq.1 = p2(p);
            }
        }
        if resp.drag_stopped() && st.sdf_part_drag.is_some() {
            st.end_sdf_part_drag();
        } else if resp.drag_stopped() {
            if let Some((a, b)) = st.marquee.take() {
                st.sdf_parts_marquee(a, b, shift, ctrl);
            }
        }
        if st.sdf_part_drag.is_none() && resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.sdf_part_click(p2(p), shift, ctrl);
            }
        }
        return;
    }

    // the SDF tab: a click picks the shape under the pointer inside its SDF
    // object; the gizmo then works on that shape (`sdf.rs`)
    if st.workspace == crate::workspace::Workspace::Sdf && st.tool == Tool::Select {
        if st.sdf_comp() || st.sdf_drag.is_some() {
            if resp.drag_started_by(PointerButton::Primary) {
                let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                if let Some(h) = handle_at(st, origin) {
                    st.begin_drag(h, p2(origin));
                } else {
                    // off the shape's gizmo: a rectangle over the entered
                    // object's shapes (Maya's combos); one that meets none of
                    // them, plain, takes whole objects and leaves it
                    // (`sdf_marquee`, `marquee_elements`)
                    st.marquee = Some((p2(origin), p2(origin)));
                    return;
                }
            }
            if resp.dragged_by(PointerButton::Primary) && st.sdf_drag.is_some() {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    st.update_sdf_drag(p2(p));
                    st.interacting = true;
                }
            } else if resp.dragged_by(PointerButton::Primary) && st.drag.is_some() {
                // an Array's grip (the shape's repeat, `sdf_rep.rs`)
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    st.update_drag(p2(p));
                    st.interacting = true;
                }
            }
            if resp.drag_stopped() && st.sdf_drag.is_some() {
                st.end_sdf_drag();
            } else if resp.drag_stopped() && st.drag.is_some() {
                st.end_drag();
            }
        }
        if st.sdf_drag.is_none() && st.drag.is_none() && resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.sdf_click(p2(p), shift, ctrl, resp.double_clicked());
            }
            return;
        }
        if (st.sdf_comp() || st.sdf_drag.is_some()) && st.marquee.is_none() {
            return;
        }
    }


    // Align (`align.rs`): the click on the target; its window open, the
    // view only turns (the window's buttons end it)
    if st.tool == Tool::Align {
        if resp.clicked_by(PointerButton::Primary) {
            if let Some(p) = resp.interact_pointer_pos().or(hover) {
                st.align_pick(p2(p));
            }
        } else if resp.clicked_by(PointerButton::Secondary) {
            st.align_cancel();
        }
        return;
    }
    if st.align_open() {
        return;
    }

    // Vertex, Edge and Face modes: the selected inset's dot and arrow, the
    // gizmo of the picked component (a drag moves it, Plasticity style)
    if st.tool == Tool::Select && st.sel_mode != SelMode::Object {
        if resp.drag_started_by(PointerButton::Primary) {
            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
            // quick extrude (Romain 20 nov., 11 h 54: "Une Edge ou une Face >
            // Shift + Drag"): Shift on a picked face or edge wins over the
            // move gizmo sitting on it (not over the scale cage, whose Shift
            // keeps the proportions)
            let on_gizmo = matches!(handle_at(st, origin), Some(Handle::Axis(_) | Handle::Plane(_) | Handle::Free));
            // (Shift + drag on the move gizmo with faces picked: they are
            // extruded, Maya; Romain 23 nov., 7 h 05)
            // (a picked edge under the gizmo: Shift pulls it out, as off it)
            let quick = shift && !ctrl && st.gizmo != GizmoMode::Scale && if on_gizmo { st.shift_extrude_picked(p2(origin)) || (st.sel_mode == SelMode::Edge && st.begin_face_drag(p2(origin), true, false)) } else { st.begin_face_drag(p2(origin), true, false) };
            if quick {
                if st.push.is_some() {
                    return;
                }
            } else if let Some(h) = handle_at(st, origin) {
                st.begin_drag(h, p2(origin));
            } else {
                // Rectify: a drag on an edge, a fillet or a sketch corner
                // sizes its fillet or chamfer; elsewhere a rectangle picks
                // the components inside it (Maya)
                if (shift || ctrl) && st.begin_face_drag(p2(origin), shift, ctrl) {
                    // Shift + drag on a picked face extrudes it (the push
                    // gesture above takes it from the next frame), Ctrl
                    // insets it; Shift on a picked edge pulls it out
                    if st.push.is_some() {
                        return;
                    }
                } else if !st.begin_round_drag(p2(origin)) {
                    st.marquee = Some((p2(origin), p2(origin)));
                }
            }
        }
        if resp.dragged_by(PointerButton::Primary) {
            if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                if st.drag.is_some() {
                    st.update_drag(p2(p));
                } else if st.round_drag.is_some() {
                    st.update_round_drag(p2(p), ctrl, shift);
                    st.interacting = true;
                } else if st.face_drag.is_some() {
                    st.update_face_drag(p2(p));
                    st.interacting = true;
                } else if let Some(mq) = &mut st.marquee {
                    mq.1 = p2(p);
                }
            }
        }
        if resp.drag_stopped() {
            if st.drag.is_some() {
                st.end_drag();
            } else if st.round_drag.is_some() {
                st.end_round_drag();
            } else if st.face_drag.is_some() {
                st.end_face_drag();
            } else if let Some((a, b)) = st.marquee.take() {
                st.marquee_components(a, b, shift, ctrl);
            }
        }
    }

    match st.tool {
        Tool::Select if st.sel_mode == SelMode::Edge => {
            if resp.clicked_by(PointerButton::Primary) {
                let at = resp.interact_pointer_pos().or(hover).map(p2);
                let edge = at.and_then(|p| st.pick_edge(p));
                let round = at.and_then(|p| st.pick_at(p)).and_then(|h| st.feature_of_face(h.face)).filter(|id| st.doc.feature(*id).map(|f| f.round.is_some()).unwrap_or(false));
                match (edge, round) {
                    (None, Some(id)) => {
                        st.edge_sel.clear();
                        st.select(Some(id), false);
                    }
                    _ => st.click_edge(edge, shift, ctrl),
                }
            }
            // a double-click: the edges linked to it (Maya's edge loop)
            if resp.double_clicked_by(PointerButton::Primary) {
                if let Some(e) = resp.interact_pointer_pos().or(hover).map(p2).and_then(|p| st.pick_edge(p)) {
                    st.pick_linked_edges(e, shift, ctrl);
                }
            }
        }
        Tool::Select if st.sel_mode == SelMode::Face => {
            if resp.clicked_by(PointerButton::Primary) {
                let at = resp.interact_pointer_pos().or(hover).map(p2);
                st.click_face(at, shift, ctrl);
            }
            // a double-click: the faces linked to it (Maya's shell)
            if resp.double_clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos().or(hover).map(p2) {
                    st.pick_linked_faces(p, shift, ctrl);
                }
            }
        }
        Tool::Select if st.sel_mode == SelMode::Vertex => {
            if resp.clicked_by(PointerButton::Primary) {
                let at = resp.interact_pointer_pos().or(hover).map(p2);
                let v = at.and_then(|p| st.pick_vertex(p));
                st.click_vertex(v, shift, ctrl);
            }
            if resp.double_clicked_by(PointerButton::Primary) {
                if let Some(v) = resp.interact_pointer_pos().or(hover).map(p2).and_then(|p| st.pick_vertex(p)) {
                    st.pick_linked_vertices(v, shift, ctrl);
                }
            }
        }
        Tool::Align | Tool::ShellPick => {}
        Tool::Cable => {
            // points clicked on the faces; a double-click, a right click
            // or Enter makes the cable (`cable.rs`)
            if resp.double_clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos().or(hover) {
                    st.cable_click(p2(p));
                }
                st.cable_finish();
            } else if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos().or(hover) {
                    st.cable_click(p2(p));
                }
            } else if resp.clicked_by(PointerButton::Secondary) {
                if st.cable_draw.as_ref().map(|c| c.len() >= 2).unwrap_or(false) {
                    st.cable_finish();
                } else {
                    st.select_tool();
                }
            }
        }
        Tool::Measure => {
            // a click takes a point (two make a measure, `measure.rs`); a
            // right click drops the first point, else goes back to Select
            let free = ctx.input(|i| i.modifiers.ctrl || i.modifiers.mac_cmd);
            if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos().or(hover) {
                    st.measure_click(p2(p), free);
                }
            } else if resp.clicked_by(PointerButton::Secondary) {
                if st.measure_from.take().is_none() {
                    st.select_tool();
                }
            }
        }
        Tool::Text => {
            // a click places the text (`text.rs`); a right click: Select
            if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos().or(hover) {
                    st.text_click(p2(p));
                }
            } else if resp.clicked_by(PointerButton::Secondary) {
                st.select_tool();
            }
        }
        Tool::Place => {
            // a Library sample put on the face under the pointer (`library.rs`)
            let (ctrl, shift) = ctx.input(|i| (i.modifiers.ctrl || i.modifiers.mac_cmd, i.modifiers.shift));
            st.place_hover(hover.map(p2), ctrl, shift);
            // a double-click's second click is no second copy (24 nov.:
            // two bolts at once, one inside the other, its fillet lost)
            if resp.clicked_by(PointerButton::Primary) && !resp.double_clicked() {
                if let Some(p) = resp.interact_pointer_pos().or(hover) {
                    st.place_click(p2(p));
                }
            } else if resp.clicked_by(PointerButton::Secondary) {
                st.select_tool();
            }
        }
        Tool::Form => {
            // a brush stroke on a form (`forms.rs`)
            if st.form_brush.is_some() {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    st.form_drag(p2(p));
                }
                if resp.drag_stopped() || !l {
                    st.form_release();
                }
                return;
            }
            if resp.drag_started_by(PointerButton::Primary) {
                let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                if st.form_press(p2(origin), shift, ctrl) {
                    if let Some(p) = hover {
                        st.form_drag(p2(p));
                    }
                }
            } else if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos() {
                    st.form_click(p2(p));
                }
            }
        }
        Tool::Slot => {
            // a drag along a slot of the reference (`scan.rs`): read there
            // when released
            if st.scan_slot.is_some() {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    st.scan_slot_move(p2(p));
                }
                if resp.drag_stopped() || !l {
                    st.scan_slot_release();
                }
                return;
            }
            // by hand (the default): its length dragged, its width moved,
            // a click, then its height as any shape
            if !st.slot_on_scan {
                if st.creation.is_some() {
                    if let Some(p) = hover {
                        st.update_creation(p2(p), shift);
                    }
                    if resp.clicked_by(PointerButton::Primary) || resp.drag_started_by(PointerButton::Primary) {
                        st.finish_creation();
                    }
                    return;
                }
                let width = st.slot_draw.as_ref().map(|s| s.width);
                match width {
                    Some(false) => {
                        if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                            st.slot_move(p2(p));
                        }
                        if resp.drag_stopped() || !l {
                            let p = hover.or(resp.interact_pointer_pos()).unwrap_or(rect.center());
                            st.slot_release(p2(p));
                        }
                    }
                    Some(true) => {
                        if let Some(p) = hover {
                            st.slot_move(p2(p));
                        }
                        if resp.clicked_by(PointerButton::Primary) || resp.drag_started_by(PointerButton::Primary) {
                            let p = resp.interact_pointer_pos().or(hover).unwrap_or(rect.center());
                            st.slot_press(p2(p));
                        }
                    }
                    None => {
                        if resp.drag_started_by(PointerButton::Primary) {
                            let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                            st.slot_press(p2(origin));
                            if let Some(p) = hover {
                                st.slot_move(p2(p));
                            }
                        } else if resp.clicked_by(PointerButton::Primary) {
                            st.toast("Slot: drag from one end of the slot to the other, then set its width", false);
                        }
                    }
                }
                return;
            }
            if resp.drag_started_by(PointerButton::Primary) {
                let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                if st.scan_slot_press(p2(origin)) {
                    if let Some(p) = hover {
                        st.scan_slot_move(p2(p));
                    }
                }
            } else if resp.clicked_by(PointerButton::Primary) {
                st.toast("Slot on the scan: drag along a slot of the scan, from one end to the other", false);
            }
        }
        Tool::Knife | Tool::Point => {
            if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos().or(hover) {
                    st.knife_click_with(p2(p), shift, ctrl);
                }
            } else if resp.clicked_by(PointerButton::Secondary) {
                st.knife_end();
            }
        }
        Tool::Push(kind) => {
            if resp.drag_started_by(PointerButton::Primary) {
                let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                st.push_press(kind, p2(origin), true);
                if kind == PushKind::Inset {
                    // pressed and dragged: the new inset's dot follows
                    st.begin_drag(Handle::PushInset, p2(origin));
                }
                if let Some(p) = hover {
                    if st.drag.is_some() {
                        st.update_drag(p2(p));
                    } else {
                        st.push_move(p2(p));
                    }
                }
            } else if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos() {
                    // a click: a 2 mm inset at once; an extrusion follows the pointer
                    st.push_press(kind, p2(p), false);
                }
            }
        }
        Tool::Select => {
            if resp.drag_started_by(PointerButton::Primary) {
                let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                if let Some(h) = handle_at(st, origin) {
                    st.begin_drag(h, p2(origin));
                } else {
                    st.marquee = Some((p2(origin), p2(origin)));
                }
            }
            if resp.dragged_by(PointerButton::Primary) {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    if st.drag.is_some() {
                        st.update_drag(p2(p));
                    } else if let Some(mq) = &mut st.marquee {
                        mq.1 = p2(p);
                    }
                }
            }
            if resp.drag_stopped() {
                if st.drag.is_some() {
                    st.end_drag();
                } else if let Some((a, b)) = st.marquee.take() {
                    st.marquee_elements(a, b, shift, ctrl);
                }
            }
            if resp.clicked_by(PointerButton::Primary) {
                let at = resp.interact_pointer_pos().or(hover);
                let id = at.and_then(|p| st.pick_object(p2(p)));
                // the element, not the operation whose face was clicked
                let id = id.map(|id| st.element_of(id));
                // (a closed group's shape: the whole group)
                st.click_shape(id, shift, ctrl);
            }
            // a double-click: into its Object, that shape alone
            if resp.double_clicked_by(PointerButton::Primary) && !(shift || ctrl) {
                let at = resp.interact_pointer_pos().or(hover);
                if let Some(id) = at.and_then(|p| st.pick_at(p2(p))).and_then(|h| st.feature_of_face(h.face)) {
                    st.enter_object(id);
                }
            }
        }
        Tool::Sculpt | Tool::PolyLoop | Tool::PolyCut => {}
        Tool::Create(PrimKind::Profile | PrimKind::Path | PrimKind::Surface) if st.creation.is_none() => {
            // the outline: a click or a drag puts a corner;
            // Ctrl + drag from a point placed: its fillet
            let grabbed = st.sketch.as_ref().map(|k| k.grab.is_some()).unwrap_or(false);
            if resp.drag_started_by(PointerButton::Primary) {
                let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                if !(ctrl && st.sketch_grab(p2(origin))) {
                    st.sketch_press(p2(origin));
                }
            }
            if resp.dragged_by(PointerButton::Primary) {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    if st.sketch.as_ref().map(|k| k.grab.is_some()).unwrap_or(false) {
                        st.sketch_fillet_drag(p2(p));
                    } else {
                        st.sketch_drag(p2(p));
                    }
                }
            }
            if resp.drag_stopped() {
                if grabbed {
                    st.sketch_grab_end();
                } else {
                    st.sketch_release();
                }
            }
            if resp.clicked_by(PointerButton::Primary) {
                if let Some(p) = resp.interact_pointer_pos() {
                    // Surface in Curve mode: Shift + click on a point placed
                    // breaks the curve there (or no longer)
                    if !(shift && st.sketch_toggle_sharp(p2(p))) {
                        st.sketch_press(p2(p));
                        st.sketch_release();
                    }
                }
            }
        }
        Tool::Curve(kind) => match st.creation.as_ref().map(|c| c.phase) {
            None => {
                if resp.drag_started_by(PointerButton::Primary) {
                    let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                    st.begin_curve(kind, p2(origin));
                } else if resp.clicked_by(PointerButton::Primary) {
                    // a click without a drag: 20 mm across, there
                    if let Some(p) = resp.interact_pointer_pos() {
                        st.begin_curve(kind, p2(p));
                        st.curve_released();
                    }
                }
            }
            Some(_) => {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    st.update_creation(p2(p), shift);
                }
                if resp.drag_stopped() || !l {
                    st.curve_released();
                }
            }
        },
        Tool::Create(kind) => {
            // the Cylinder dragged across a round part of the reference
            // (`scan.rs`): read there when released
            if st.scan_round.is_some() {
                if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                    st.scan_round_move(p2(p));
                }
                if resp.drag_stopped() || !l {
                    st.scan_round_release();
                }
                return;
            }
            let phase = st.creation.as_ref().map(|c| c.phase);
            match phase {
                None => {
                    if resp.drag_started_by(PointerButton::Primary) {
                        let origin = ctx.input(|i| i.pointer.press_origin()).unwrap_or(rect.center());
                        if kind == PrimKind::Cylinder && st.scan_round_press(p2(origin)) {
                            if let Some(p) = hover {
                                st.scan_round_move(p2(p));
                            }
                            return;
                        }
                        st.begin_creation(kind, p2(origin));
                    } else if resp.clicked_by(PointerButton::Primary) {
                        // a click without a drag: a 20 mm shape there
                        if let Some(p) = resp.interact_pointer_pos() {
                            st.begin_creation(kind, p2(p));
                            st.base_released(p2(p));
                        }
                    }
                }
                Some(Phase::Base) => {
                    if let Some(p) = hover.or(resp.interact_pointer_pos()) {
                        st.update_creation(p2(p), shift);
                    }
                    if resp.drag_stopped() || !l {
                        let p = hover.or(resp.interact_pointer_pos()).unwrap_or(rect.center());
                        st.base_released(p2(p));
                    }
                }
                Some(Phase::Height) => {
                    if let Some(p) = hover {
                        st.update_creation(p2(p), shift);
                    }
                    if resp.clicked_by(PointerButton::Primary) || resp.drag_started_by(PointerButton::Primary) {
                        st.finish_creation();
                    }
                }
            }
        }
    }
}

// ------------------------------------------------------------- drawing

fn chip_bg() -> Color32 {
    pick(Color32::from_rgb(0x14, 0x16, 0x19), Color32::WHITE)
}

/// A value chip (handle values, creation sizes).
pub fn chip(p: &Painter, at: Pos2, anchor: Align2, text: &str, border: Color32, fg: Color32) -> Rect {
    let galley = p.layout_no_wrap(text.to_string(), semibold(12.0), fg);
    let size = galley.size() + vec2(16.0, 8.0);
    let rect = anchor.anchor_size(at, size);
    p.rect(rect, 7.0, tint(chip_bg(), 0.92), Stroke::new(1.0, border), egui::StrokeKind::Inside);
    p.galley(rect.min + vec2(8.0, 4.0), galley, fg);
    rect
}

fn draw_gizmo(p: &Painter, st: &AppState) {
    // shapes selected (Object mode), or a component picked (Vertex, Edge,
    // Face modes): `pivot` says where, if anywhere. Not while a fillet is
    // dragged in the view (Romain 25 nov., 6 h 17: "Quand on direct fillet
    // un point cacher le Gizmo": it sat on the corner being rounded)
    if st.tool != Tool::Select || st.creation.is_some() || st.round_drag.is_some() || st.sdf_parts_mode() {
        return;
    }
    // a bevel being sized: the pointer sets its width, no handles
    if st.poly_bevel.as_ref().map(|b| b.live).unwrap_or(false) {
        if let (Some(t), Some(h)) = (&st.gizmo_readout, p.ctx().input(|i| i.pointer.hover_pos())) {
            chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, t, HOT, HOT);
        }
        return;
    }
    let hot = st.hot_handle;
    let dragging = st.drag.as_ref().map(|d| d.handle).or(st.poly_drag.as_ref().map(|d| d.handle)).or(st.sdf_drag.as_ref().map(|d| d.handle)).or(st.patch_drag.as_ref().map(|d| d.handle));
    if st.gizmo == GizmoMode::Select {
        return;
    }
    if ((st.sel_mode == SelMode::Object || st.poly_comp()) && st.gizmo == GizmoMode::Rotate) || st.gizmo == GizmoMode::Scale {
        draw_rot_scale(p, st, hot, dragging);
        return;
    }
    if st.gizmo == GizmoMode::Universal {
        draw_universal(p, st, hot, dragging);
        return;
    }
    let Some((c, tips)) = gizmo_points(st) else { return };
    // T in a component mode (Maya's Mesh > Transform): one green arrow
    // along the normals, as the Extrude's
    if st.transform_on() {
        let Some(t) = tips[1] else { return };
        let on = hot == Some(Handle::Axis(1)) || dragging == Some(Handle::Axis(1));
        arrow(p, c, t, if on { HOT } else { AXIS_Y }, if on { 3.2 } else { 2.6 });
        p.circle(c, 3.0, Color32::WHITE, Stroke::new(1.0, Color32::from_rgb(0x20, 0x22, 0x26)));
        if let Some(r) = st.gizmo_readout.as_ref().filter(|_| dragging.is_some()) {
            chip(p, c + vec2(14.0, 14.0), Align2::LEFT_TOP, r, HOT, HOT);
        } else if let Some(d) = &st.drag {
            if let (Some(s), Some(f)) = (d.start.first(), d.start.first().and_then(|s| st.doc.feature(s.id))) {
                if let (Some(t), Some(t0)) = (&f.tweak, &s.tweak) {
                    let dv = (t.delta - t0.delta).dot(st.drag_rot * DVec3::Y);
                    chip(p, c + vec2(14.0, 14.0), Align2::LEFT_TOP, &format!("N {} mm", fmt_mm(dv as f32)), HOT, HOT);
                }
            }
        }
        return;
    }
    // the arrows, plane squares and centre: the common manipulator
    crate::gizmo::draw_move(p, c, &tips, hot.and_then(part_of), dragging.and_then(part_of), None);
    // a pivot put by hand (D): ringed
    if st.custom_pivot_on() {
        p.circle_stroke(c, 10.5, Stroke::new(1.3, HOT));
    }
    // the move under way
    if let Some(d) = &st.drag {
        if matches!(d.handle, Handle::Axis(_) | Handle::Plane(_) | Handle::Free) {
            if let (Some(s), Some(f)) = (d.start.first(), d.start.first().and_then(|s| st.doc.feature(s.id))) {
                // a component move: its step's delta (its origin stays)
                let dv = match (&f.tweak, &s.tweak) {
                    (Some(t), Some(t0)) => t.delta - t0.delta,
                    _ => f.origin - s.origin,
                };
                let txt = match d.handle {
                    Handle::Axis(a) => format!("{} {} mm", ["X", "Y", "Z"][a], fmt_mm(dv[a] as f32)),
                    _ => format!("{} × {} × {} mm", fmt_mm(dv.x as f32), fmt_mm(dv.y as f32), fmt_mm(dv.z as f32)),
                };
                chip(p, c + vec2(14.0, 14.0), Align2::LEFT_TOP, &txt, HOT, HOT);
            }
        }
    }
}

/// E: three rings round the world axes; R: three axes with cubes and a
/// square in the middle (all at once). The value under way by the pivot.
fn draw_rot_scale(p: &Painter, st: &AppState, hot: Option<Handle>, dragging: Option<Handle>) {
    let Some(c) = st.pivot().and_then(|q| world(st, q)) else { return };
    if st.gizmo == GizmoMode::Rotate {
        let Some(rs) = rings(st) else { return };
        crate::gizmo::draw_rings(p, &rs, hot.and_then(part_of), dragging.and_then(part_of), None);
    } else {
        // the side grips: squares like the move gizmo's planes; the box
        // they sit on shown while one is hovered or dragged
        let side_on = matches!(hot, Some(Handle::Cage(_))) || matches!(dragging, Some(Handle::Cage(_)));
        if side_on {
            if let Some(cb) = st.cage() {
                for (a0, b0) in cb.edges() {
                    if let (Some(a1), Some(b1)) = (world(st, a0), world(st, b0)) {
                        p.line_segment([a1, b1], Stroke::new(1.0, tint(Color32::WHITE, 0.35)));
                    }
                }
            }
        }
        // the side squares and the centre cube: the common manipulator
        let sides: Vec<(Part, Pos2)> = side_grips(st).into_iter().filter_map(|(sg, q)| part_of(Handle::Cage(sg)).map(|x| (x, q))).collect();
        let lone = st.lone_vertex();
        crate::gizmo::draw_scale(p, &sides, (!lone).then_some(c), hot.and_then(part_of), dragging.and_then(part_of), None);
        if !lone {
            if let Some(t) = &st.gizmo_readout {
                chip(p, c + vec2(14.0, 14.0), Align2::LEFT_TOP, t, HOT, HOT);
            }
            return;
        }
    }
    crate::gizmo::centre_dot(p, c, 2.25);
    if let Some(t) = &st.gizmo_readout {
        chip(p, c + vec2(14.0, 14.0), Align2::LEFT_TOP, t, HOT, HOT);
    }
}

/// The outline being sketched: its pieces as the kernel will build them,
/// the pointer as the next point, the side back to the first point dimmed.
fn draw_sketch(p: &Painter, st: &AppState) {
    let Some(k) = &st.sketch else { return };
    if st.tool == Tool::Create(PrimKind::Surface) {
        draw_surface_outline(p, st, k, false);
        return;
    }
    // the Path tool's CURVE: the spline through the points as it will be
    if st.tool == Tool::Create(PrimKind::Path) && st.surface_curve {
        draw_surface_outline(p, st, k, true);
        return;
    }
    let path = st.tool == Tool::Create(PrimKind::Path);
    let col = if path { PATH } else { crate::ui::op_color(st.mode) };
    let hover = p.ctx().input(|i| i.pointer.hover_pos());
    let closing = hover.map(|h| st.sketch_on_first(p2(h))).unwrap_or(false);
    let ctrl = p.ctx().input(|i| i.modifiers.ctrl || i.modifiers.mac_cmd);
    let grabbing = k.grab.is_some() || ctrl;
    let mut pts = k.pts.clone();
    let mut smooth = k.smooth.clone();
    let mut corner = k.corner.clone();
    corner.resize(pts.len(), 0.0);
    // the pointer: the next point (unless a point is being dragged or the
    // outline is about to close)
    // (Ctrl: no next point, the points placed can be grabbed)
    let next = if k.held.is_none() && !closing && !grabbing { hover.and_then(|h| st.sketch_snap(p2(h))) } else { None };
    if let Some((q, _)) = next {
        if pts.last().map(|l| (l[0] - q[0]).abs() + (l[1] - q[1]).abs() > 1e-9).unwrap_or(true) {
            pts.push(q);
            smooth.push(false);
            corner.push(0.0);
        }
    }
    let n = pts.len();
    let screen = |q: [f64; 2]| world(st, k.plane.at(q));
    let open = path && !closing;
    for piece in nurbs_kernel::doc::pieces_open(&pts, &smooth, &corner, open) {
        // the side from the last point back to the first one closes it
        let back = !open && piece.id == 2 * (n - 1) + 1;
        if n < 3 && back {
            continue;
        }
        let line: Vec<Pos2> = piece.pts.iter().filter_map(|q| screen(*q)).collect();
        let stroke = if back && !closing { Stroke::new(1.2, tint(col, 0.35)) } else { Stroke::new(2.0, col) };
        p.add(Shape::line(line, stroke));
    }
    // the points: corners square, curve points round; a path's three
    // times bigger (Romain 24 nov., 19 h 03: "pour qu'on les voit mieux")
    let big = if path { PATH_POINT } else { 1.0 };
    for (i, q) in k.pts.iter().enumerate() {
        let Some(s) = screen(*q) else { continue };
        let first = i == 0 && k.pts.len() >= 3;
        let r = if first && closing { 3.5 } else { 2.5 } * big;
        let fill = if first && closing { HOT } else { chip_bg() };
        let w = if path { 2.0 } else { 1.5 };
        if k.smooth[i] {
            p.circle(s, r, fill, Stroke::new(w, col));
        } else {
            p.rect(Rect::from_center_size(s, vec2(r * 2.0, r * 2.0)), 1.5, fill, Stroke::new(w, col), egui::StrokeKind::Middle);
        }
    }
    if let Some(s) = next.and_then(|n| n.1) {
        draw_snap(p, st, &s);
    }
    // Ctrl: the point that a drag would round, or the one being rounded
    let ring = k.grab.or_else(|| if ctrl { hover.and_then(|h| st.sketch_point_at(p2(h))) } else { None });
    if let Some(s) = ring.and_then(|i| screen(k.pts[i])) {
        p.circle_stroke(s, 6.5 + 2.5 * big, Stroke::new(1.5, HOT));
    }
    if let (Some(i), Some(h)) = (k.grab, hover) {
        let r = k.corner.get(i).copied().unwrap_or(0.0);
        chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, &format!("Fillet {} mm", fmt_mm(r as f32)), HOT, HOT);
        return;
    }
    if let Some(h) = hover {
        let on = k.plane.label();
        let txt = if closing { "close".to_string() } else if path && k.pts.len() >= 2 { format!("{} points · Enter: an open path", k.pts.len()) } else { format!("{} point{} · {on}", k.pts.len(), if k.pts.len() == 1 { "" } else { "s" }) };
        chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, tint(col, 0.6), if closing { HOT } else { TEXT2() });
    }
}

/// The Surface tool's outline: straight sides through the points (on the
/// plane, or on the scan "On scan"), the pointer as the next point, the side
/// back to the first point dimmed.
fn draw_surface_outline(p: &Painter, st: &AppState, k: &crate::state::Sketch, path: bool) {
    let col = PATH;
    let hover = p.ctx().input(|i| i.pointer.hover_pos());
    let closing = hover.map(|h| st.sketch_on_first(p2(h))).unwrap_or(false);
    let placed = k.pts.len();
    let ctrl = p.ctx().input(|i| i.modifiers.ctrl || i.modifiers.mac_cmd);
    let mut next = None;
    if k.held.is_none() && k.grab.is_none() && !ctrl && !closing {
        if let Some(h) = hover {
            next = if st.surface_on_scan { st.reference_at(p2(h)).map(|x| x.0) } else { st.sketch_snap(p2(h)).map(|(q, _)| k.plane.at(q)) };
        }
    }
    // the outline with its fillets, closed once it has 3 points (a path:
    // open, closed only when the pointer is on its first point)
    let n = placed + next.is_some() as usize;
    let closed = if path { closing && placed >= 3 } else { n >= 3 };
    let line = st.surface_line(k, next, closed);
    let sl: Vec<Option<Pos2>> = line.iter().map(|q| world(st, *q)).collect();
    let m = sl.len();
    for i in 0..m {
        let j = (i + 1) % m;
        if j == 0 && (n < 3 || (path && !closed)) {
            continue;
        }
        let (Some(a), Some(b)) = (sl[i], sl[j]) else { continue };
        let back = j == 0;
        let stroke = if back && !closing { Stroke::new(1.2, tint(col, 0.35)) } else { Stroke::new(2.0, col) };
        p.line_segment([a, b], stroke);
    }
    let sp: Vec<Option<Pos2>> = (0..placed).map(|i| world(st, k.world(i))).collect();
    for (i, s) in sp.iter().enumerate().take(placed) {
        let Some(s) = s else { continue };
        let first = i == 0 && placed >= 3;
        let r = if first && closing { 3.5 } else { 2.5 } * PATH_POINT;
        let fill = if first && closing { HOT } else { chip_bg() };
        // Curve mode: a point the curve goes round is a disc, a sharp one
        // (a V) a square
        let sharp = k.sharp.get(i).copied().unwrap_or(false);
        if st.surface_curve && !sharp {
            p.circle(*s, r + 0.5, fill, Stroke::new(2.0, col));
        } else {
            p.rect(Rect::from_center_size(*s, vec2(r * 2.0, r * 2.0)), 1.5, fill, Stroke::new(2.0, col), egui::StrokeKind::Middle);
        }
    }
    if let Some(h) = hover {
        let on = if st.surface_on_scan { "on the scan" } else { k.plane.label() };
        let txt = if closing {
            if path { "close".to_string() } else { "close: fill it".to_string() }
        } else if path && placed >= 2 {
            format!("{placed} points · Enter: an open curve")
        } else {
            format!("{} point{} · {on}", placed, if placed == 1 { "" } else { "s" })
        };
        chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, tint(col, 0.6), if closing { HOT } else { TEXT2() });
    }
}

fn draw_creation(p: &Painter, st: &AppState) {
    // a curve pulled into a solid: its height
    if let Some(cp) = &st.curve_pull {
        let col = st.doc.feature(cp.id).map(|f| crate::ui::op_color(f.op)).unwrap_or_else(accent);
        let at = p.ctx().input(|i| i.pointer.hover_pos()).unwrap_or(pos2(0.0, 0.0));
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &format!("H {} mm", fmt_mm(cp.h as f32)), col, col);
        return;
    }
    if st.sketch.is_some() {
        draw_sketch(p, st);
        return;
    }
    // the Slot along a slot of the reference: its length
    if let Some(ss) = &st.scan_slot {
        let at = p.ctx().input(|i| i.pointer.hover_pos()).unwrap_or(pos2(0.0, 0.0));
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &format!("{} mm · release: read the scan", fmt_mm((ss.b - ss.a).length() as f32)), accent(), accent());
        return;
    }
    // the Slot by hand: its length, then its width
    if let Some(sd) = &st.slot_draw {
        let at = p.ctx().input(|i| i.pointer.hover_pos()).unwrap_or(pos2(0.0, 0.0));
        let txt = if sd.width { format!("W {} mm · click: its height", fmt_mm(sd.w as f32)) } else { format!("L {} mm · release: its width", fmt_mm(sd.len() as f32)) };
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, accent(), accent());
        return;
    }
    if st.tool == Tool::Slot && st.slot_on_scan && st.creation.is_none() {
        if let Some(h) = p.ctx().input(|i| i.pointer.hover_pos()) {
            let (txt, col) = if st.scan_under(p2(h)).is_some() { ("on the scan · drag along a slot, end to end", accent()) } else { ("the Slot reads the scan", TEXT2()) };
            p.circle_stroke(h, 7.0, Stroke::new(1.5, col));
            chip(p, h + vec2(12.0, 10.0), Align2::LEFT_TOP, txt, tint(col, 0.6), TEXT2());
        }
        return;
    }
    // the Cylinder across a round part of the reference: its diameter
    if let Some(sr) = &st.scan_round {
        let at = p.ctx().input(|i| i.pointer.hover_pos()).unwrap_or(pos2(0.0, 0.0));
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &format!("Ø {} mm · release: read the scan", fmt_mm(sr.radius() as f32 * 2.0)), accent(), accent());
        return;
    }
    let Some(c) = &st.creation else {
        // the tool armed: a small cross where the shape would start
        if let (Tool::Create(k), Some(h)) = (st.tool, p.ctx().input(|i| i.pointer.hover_pos())) {
            // the Cylinder over the reference: it reads the scan
            if k == PrimKind::Cylinder && st.scan_under(p2(h)).is_some() {
                p.circle_stroke(h, 7.0, Stroke::new(1.5, accent()));
                chip(p, h + vec2(12.0, 10.0), Align2::LEFT_TOP, "on the scan · drag across a round part, rim to rim", tint(accent(), 0.6), TEXT2());
                return;
            }
            if let Some((plane, a, snapped)) = st.start_plane_hover(p2(h)) {
                let q = plane.at(a);
                if let Some(s) = &snapped {
                    draw_snap(p, st, s);
                }
                if let Some(s) = world(st, q) {
                    let col = crate::ui::op_color(st.mode);
                    if plane.scan.is_some() {
                        // the scan's plane there: a square on it, about 60
                        // points wide, and its normal, so its tilt shows
                        // (dimmer for a tangent plane)
                        let h = st.mm_per_point(q) * 30.0;
                        let c: Vec<Pos2> = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)].iter().filter_map(|&(i, j)| world(st, q + plane.u * (i * h) + plane.v * (j * h))).collect();
                        let dim = if plane.scan == Some(true) { 0.9 } else { 0.5 };
                        if c.len() == 4 {
                            p.add(egui::Shape::convex_polygon(c.clone(), tint(col, 0.08), Stroke::NONE));
                            p.add(egui::Shape::closed_line(c.clone(), Stroke::new(3.0, Color32::from_black_alpha(70))));
                            p.add(egui::Shape::closed_line(c, Stroke::new(1.2, tint(col, dim))));
                        }
                        if let Some(t) = world(st, q + plane.n * h) {
                            p.line_segment([s, t], Stroke::new(3.0, Color32::from_black_alpha(70)));
                            p.line_segment([s, t], Stroke::new(1.2, tint(col, dim)));
                        }
                    }
                    p.line_segment([s - vec2(6.0, 0.0), s + vec2(6.0, 0.0)], Stroke::new(1.5, col));
                    p.line_segment([s - vec2(0.0, 6.0), s + vec2(0.0, 6.0)], Stroke::new(1.5, col));
                    let on = plane.label();
                    chip(p, s + vec2(12.0, 10.0), Align2::LEFT_TOP, on, tint(col, 0.6), TEXT2());
                }
            }
        }
        return;
    };
    let Some(f) = st.doc.feature(c.id) else { return };
    let col = crate::ui::op_color(f.op);
    let at = p.ctx().input(|i| i.pointer.hover_pos()).unwrap_or(pos2(0.0, 0.0));
    let txt = match (c.phase, f.prim) {
        // a curve drawn from its centre: its radius
        (_, Prim::Path { x, z }) if f.curve.is_some_and(|k| k.kind.from_centre()) => format!("R {} mm", fmt_mm(f.curve.map(|k| k.radius(x, z)).unwrap_or(0.0) as f32)),
        (Phase::Base, Prim::Box { x, z, .. } | Prim::Profile { x, z, .. } | Prim::Path { x, z }) => format!("{} × {} mm", fmt_mm(x as f32), fmt_mm(z as f32)),
        (Phase::Base, Prim::Cylinder { radius, .. } | Prim::Sphere { radius } | Prim::Capsule { radius, .. } | Prim::Torus { radius, .. } | Prim::Cone { radius, .. }) => format!("R {} mm", fmt_mm(radius as f32)),
        (Phase::Height, Prim::Torus { .. }) => format!("Tube {} mm", fmt_mm(f.prim.tube() as f32)),
        // on the scan's middle: its whole depth, and whether it is the scan's
        (Phase::Height, _) if c.plane.centred && c.kind == PrimKind::Box => {
            let at_fit = c.fit.is_some_and(|f| (f - c.height).abs() < 1e-9);
            format!("D {} mm{}", fmt_mm((2.0 * c.height.abs()) as f32), if at_fit { " · the scan's depth" } else { "" })
        }
        (Phase::Height, _) => format!("H {} mm", fmt_mm(c.height as f32)),
    };
    chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, col, col);
}

/// The points the guides line up with (passed over lately): small rings.
fn draw_acquired(p: &Painter, st: &AppState) {
    if !matches!(st.tool, Tool::Create(_)) && st.drag.is_none() {
        return;
    }
    for a in &st.acquired {
        if let Some(q) = world(st, a.pos) {
            p.circle(q, 2.0, tint(HOT, 0.25), Stroke::new(1.0, tint(HOT, 0.9)));
        }
    }
}

/// What the pointer snapped to: a mark shaped by its kind (a square for a
/// corner, a triangle for a middle, a ringed dot for a centre, a diamond for
/// a face centre), dotted lines to the point it came from and along the
/// guides, and a small label.
pub fn draw_snap(p: &Painter, st: &AppState, s: &crate::snap::Snapped) {
    use crate::snap::SnapKind;
    let col = HOT;
    let dark = Color32::from_rgb(0x20, 0x22, 0x26);
    let dotted = |a: DVec3, b: DVec3| {
        if let (Some(sa), Some(sb)) = (world(st, a), world(st, b)) {
            p.extend(Shape::dashed_line(&[sa, sb], Stroke::new(1.3, tint(col, 0.85)), 4.0, 3.0));
        }
    };
    for (a, b) in &s.guides {
        dotted(*a, *b);
        if let Some(q) = world(st, *a) {
            p.circle(q, 2.0, col, Stroke::new(1.0, dark));
        }
    }
    if let Some(src) = s.source {
        dotted(src, s.pos);
        if let Some(q) = world(st, src) {
            p.circle(q, 3.0, col, Stroke::new(1.0, dark));
        }
    }
    let Some(c) = world(st, s.pos) else { return };
    let st1 = Stroke::new(1.5, dark);
    match s.kind {
        SnapKind::End => {
            p.rect(Rect::from_center_size(c, vec2(10.0, 10.0)), 1.0, col, st1, egui::StrokeKind::Middle);
        }
        SnapKind::Mid => {
            p.add(Shape::convex_polygon(vec![c + vec2(0.0, -6.5), c + vec2(6.0, 4.5), c + vec2(-6.0, 4.5)], col, st1));
        }
        SnapKind::Center | SnapKind::Origin => {
            p.circle_stroke(c, 7.0, Stroke::new(2.0, col));
            p.circle(c, 2.5, col, Stroke::NONE);
        }
        SnapKind::FaceCenter => {
            p.add(Shape::convex_polygon(vec![c + vec2(0.0, -6.5), c + vec2(6.5, 0.0), c + vec2(0.0, 6.5), c + vec2(-6.5, 0.0)], col, st1));
        }
        SnapKind::OnEdge | SnapKind::Aligned => {
            p.line_segment([c - vec2(5.0, 5.0), c + vec2(5.0, 5.0)], Stroke::new(2.0, col));
            p.line_segment([c - vec2(5.0, -5.0), c + vec2(5.0, -5.0)], Stroke::new(2.0, col));
        }
    }
    let galley = p.layout_no_wrap(s.kind.label().to_string(), semibold(11.0), dark);
    let r = Align2::LEFT_BOTTOM.anchor_size(c + vec2(10.0, -10.0), galley.size() + vec2(10.0, 4.0));
    p.rect(r, 4.0, col, Stroke::NONE, egui::StrokeKind::Inside);
    p.galley(r.min + vec2(5.0, 2.0), galley, dark);
}

/// How much bigger a curve's points are drawn than the part's vertices
/// (Romain 24 nov., 19 h 03: three times).
const PATH_POINT: f32 = 3.0;

/// Vertex mode: the part's vertices the eye sees, the picked ones and the
/// one under the pointer bigger; a curve's points three times bigger, in
/// its yellow.
fn draw_vertices(p: &Painter, st: &AppState) {
    if st.tool != Tool::Select || st.sel_mode != SelMode::Vertex {
        return;
    }
    let curve_pts = st.curve_points();
    for (q, s) in st.visible_vertices() {
        let s = pos2(s[0], s[1]);
        let picked = st.vert_sel.iter().any(|v| v.as_vec3().distance(q) < 1e-3);
        let hot = st.hover_vertex.map(|v| v.as_vec3().distance(q) < 1e-3).unwrap_or(false);
        if curve_pts.iter().any(|c| c.distance(q) < 1e-3) {
            let r = 1.75 * PATH_POINT;
            if picked {
                p.circle(s, r + 1.5, accent(), Stroke::new(1.5, chip_bg()));
            } else if hot {
                p.circle(s, r + 1.5, chip_bg(), Stroke::new(2.0, HOT));
            } else {
                p.circle(s, r, chip_bg(), Stroke::new(2.0, PATH));
            }
            continue;
        }
        if picked {
            p.circle(s, 2.75, accent(), Stroke::new(1.0, chip_bg()));
        } else if hot {
            p.circle(s, 2.75, chip_bg(), Stroke::new(1.2, accent()));
        } else {
            p.circle(s, 1.75, chip_bg(), Stroke::new(1.0, tint(TEXT(), 0.8)));
        }
    }
}

/// A linked surface in its NURBS state, Vertex mode: its contour's points,
/// a corner a small square, a tangent point a dot; picked ones filled.
fn draw_patch(p: &Painter, st: &AppState) {
    if !st.patch_comp() {
        return;
    }
    let Some((_, cv, contour)) = st.patch_points() else { return };
    let picked = st.patch_picked();
    let a = accent();
    for k in contour {
        let Some(s) = world(st, cv[k].as_dvec3()) else { continue };
        let on = picked.contains(&k);
        let hot = st.patch_hover == Some(k) && st.patch_drag.is_none();
        let (fill, stroke) = if on {
            (a, Stroke::new(1.0, chip_bg()))
        } else if hot {
            (chip_bg(), Stroke::new(1.6, a))
        } else {
            (chip_bg(), Stroke::new(1.2, tint(TEXT(), 0.9)))
        };
        if st.patch_is_corner(k) {
            let r = if on || hot { 4.5 } else { 3.6 };
            p.rect(Rect::from_center_size(s, vec2(r * 2.0, r * 2.0)), 1.0, fill, stroke, egui::StrokeKind::Middle);
        } else {
            p.circle(s, if on || hot { 3.6 } else { 2.8 }, fill, stroke);
        }
    }
}

/// The Poly tab's component modes: the target mesh's points (Vertex
/// mode), the edge under the pointer, the picked points.
fn draw_poly(p: &Painter, st: &AppState) {
    if !st.poly_comp() || st.tool != Tool::Select {
        return;
    }
    let Some(id) = st.poly_target().or(match st.poly_hover {
        Some(crate::poly::PolyHover::Vert(id, _) | crate::poly::PolyHover::Edge(id, _) | crate::poly::PolyHover::Face(id, _)) => Some(id),
        None => None,
    }) else {
        return;
    };
    let Some(f) = st.doc.feature(id) else { return };
    let Some(m) = f.mesh.as_ref() else { return };
    let pts = crate::meshes::world_points(f);
    let v = st.view();
    let a = accent();
    // the edge under the pointer
    if let Some(crate::poly::PolyHover::Edge(hid, e)) = st.poly_hover {
        if hid == id && st.poly_drag.is_none() {
            if let (Some(s0), Some(s1)) = (pts.get(e.0 as usize).and_then(|q| world(st, q.as_dvec3())), pts.get(e.1 as usize).and_then(|q| world(st, q.as_dvec3()))) {
                p.line_segment([s0, s1], Stroke::new(2.4, tint(a, 0.75)));
            }
        }
    }
    if st.sel_mode != SelMode::Vertex {
        return;
    }
    // the points facing the eye (their normal), the picked ones lit
    let normals = m.vertex_normals(&pts);
    let picked: Vec<u32> = st.poly_sel.as_ref().filter(|s| s.id == id).map(|s| s.verts.clone()).unwrap_or_default();
    let hot = match st.poly_hover {
        Some(crate::poly::PolyHover::Vert(hid, i)) if hid == id => Some(i),
        _ => None,
    };
    for (i, q) in pts.iter().enumerate() {
        let i = i as u32;
        let facing = normals[i as usize].dot(v.eye - *q) > 0.0;
        let is_picked = picked.contains(&i);
        if !facing && !is_picked {
            continue;
        }
        let Some(sp) = v.project(*q) else { continue };
        let sp = pos2(sp[0], sp[1]);
        if is_picked {
            p.circle(sp, 3.0, a, Stroke::new(1.0, chip_bg()));
        } else if hot == Some(i) {
            p.circle(sp, 3.0, chip_bg(), Stroke::new(1.4, a));
        } else {
            p.circle(sp, 1.9, chip_bg(), Stroke::new(1.0, tint(TEXT(), 0.8)));
        }
    }
}

/// The Cut tool: the point a click would put (a ring on a point, a diamond
/// on an edge), the line from the cut's last point to it (full when it
/// would cut across a face, dashed when it would start again there).
fn draw_poly_cut(p: &Painter, st: &AppState, pointer: Option<Pos2>) {
    if st.tool != Tool::PolyCut {
        return;
    }
    let col = EDGE_SEL;
    let hot = st.poly_cut_hover;
    let at = hot.and_then(|h| st.cut_point(h)).and_then(|q| world(st, q.as_dvec3()));
    if let (Some(a), Some(b)) = (st.poly_cut_last().and_then(|q| world(st, q.as_dvec3())), at.or(pointer)) {
        if hot.map(|h| st.poly_cut_joins(h)).unwrap_or(false) {
            p.line_segment([a, b], Stroke::new(1.8, col));
        } else {
            let n = ((b - a).length() / 6.0).ceil().max(1.0) as usize;
            for i in (0..n).step_by(2) {
                let (t0, t1) = (i as f32 / n as f32, ((i + 1) as f32 / n as f32).min(1.0));
                p.line_segment([a + (b - a) * t0, a + (b - a) * t1], Stroke::new(1.2, tint(col, 0.6)));
            }
        }
        p.circle(a, 3.0, col, Stroke::new(1.0, chip_bg()));
    }
    if let (Some(c), Some(h)) = (at, hot) {
        match h {
            crate::poly::CutAt::Vert(..) => {
                p.circle(c, 4.5, chip_bg(), Stroke::new(1.6, col));
            }
            crate::poly::CutAt::Edge(_, _, _, t) => {
                let r = 4.0;
                let d = [c + vec2(0.0, -r), c + vec2(r, 0.0), c + vec2(0.0, r), c + vec2(-r, 0.0)];
                p.add(egui::Shape::convex_polygon(d.to_vec(), col, Stroke::new(1.2, chip_bg())));
                if (t - 0.5).abs() < 1e-4 {
                    chip(p, c + vec2(10.0, -10.0), Align2::LEFT_BOTTOM, "middle", HOT, HOT);
                }
            }
        }
    }
}

/// The Sculpt tab's brush: a ring of its radius round the pointer, full on
/// the clay, dashed off it (ZBrush's draw size is on screen).
fn draw_brush(p: &Painter, st: &AppState, pointer: Option<Pos2>, in_view: bool) {
    if st.tool != Tool::Sculpt || !in_view {
        return;
    }
    let Some(c) = pointer else { return };
    let on = st.stroke.is_some() || st.pick_mesh(p2(c), Some(nurbs_kernel::mesh::MeshKind::Sculpt)).is_some();
    let a = accent();
    let r = st.sculpt.radius;
    // Clay Buildup: its square, along the stroke on screen
    let brush = st.stroke.as_ref().map(|s| s.brush).unwrap_or(st.sculpt.brush);
    if brush == crate::sculpt::Brush::Buildup {
        let ang = st
            .stroke
            .as_ref()
            .and_then(|s| {
                let v = st.view();
                let (q0, q1) = (v.project(s.last)?, v.project(s.last + s.dir * s.radius)?);
                Some((q1[1] - q0[1]).atan2(q1[0] - q0[0]))
            })
            .unwrap_or(0.0);
        let (cs, sn) = (ang.cos(), ang.sin());
        let k = r * 0.84;
        let sq: Vec<Pos2> = [(-1.0f32, -1.0f32), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)].iter().map(|(x, y)| c + vec2(x * cs - y * sn, x * sn + y * cs) * k).collect();
        let col = if on { a } else { tint(a, 0.6) };
        p.add(egui::Shape::closed_line(sq, Stroke::new(if on { 1.6 } else { 1.2 }, col)));
        if on {
            p.circle_stroke(c, r * (0.15 + 0.5 * st.sculpt.strength), Stroke::new(1.0, tint(a, 0.55)));
        }
        p.circle_filled(c, 1.6, a);
        return;
    }
    if on {
        p.circle_stroke(c, r, Stroke::new(1.6, a));
        // the strength, as an inner ring
        p.circle_stroke(c, r * (0.15 + 0.5 * st.sculpt.strength), Stroke::new(1.0, tint(a, 0.55)));
    } else {
        let n = 48;
        for i in (0..n).step_by(2) {
            let t0 = i as f32 / n as f32 * std::f32::consts::TAU;
            let t1 = (i + 1) as f32 / n as f32 * std::f32::consts::TAU;
            p.line_segment([c + vec2(t0.cos(), t0.sin()) * r, c + vec2(t1.cos(), t1.sin()) * r], Stroke::new(1.2, tint(a, 0.6)));
        }
    }
    p.circle_filled(c, 1.6, a);
}

/// The Text tool under the pointer: the letters' outlines where a click
/// puts them, lying on the face, with the size by the pointer.
fn draw_text_preview(p: &Painter, st: &AppState, pointer: Option<Pos2>) {
    if st.tool != Tool::Text {
        return;
    }
    let Some(at) = pointer else { return };
    let Some(spot) = st.text_spot(p2(at)) else { return };
    let mut t = nurbs_kernel::text::Text::new(if st.text.string.trim().is_empty() { "Text" } else { &st.text.string });
    t.font = st.text.font;
    let z = crate::text::box_height(&t, st.text.size);
    let x = z * nurbs_kernel::text::layout(&t).map(|l| l.aspect()).unwrap_or(1.0);
    let m = spot.matrix();
    let col = crate::ui::op_color(st.mode);
    for r in nurbs_kernel::text::regions(&t) {
        for l in std::iter::once(&r.outer).chain(r.holes.iter()) {
            // the letters' up is the frame's −Z
            let pts: Vec<Pos2> = l.polyline().iter().filter_map(|q| world(st, m.transform_point3(DVec3::new(q[0] * x, 0.0, -q[1] * z)))).collect();
            if pts.len() >= 2 {
                p.add(Shape::line(pts, Stroke::new(1.5, col)));
            }
        }
    }
    let txt = format!("Text · {} mm · {}", fmt_mm(st.text.size as f32), st.mode.label());
    chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, col, col);
}

/// The measures taken, the one under way and, with the Measure tool and no
/// point taken, what the pointer is over (`measure.rs`).
fn draw_measures(p: &Painter, st: &AppState, pointer: Option<Pos2>, free: bool) {
    let measuring = st.tool == Tool::Measure;
    let line = |m: &crate::measure::Measure, live: bool| {
        let (Some(a), Some(b)) = (world(st, m.a.at), world(st, m.b.at)) else { return };
        // the run along X, then Y, then Z, dashed in the axes' colours
        if live || measuring {
            let d = m.delta();
            let mut q = m.a.at;
            for (k, col) in [(DVec3::X * d.x, AXIS_X), (DVec3::Y * d.y, AXIS_Y), (DVec3::Z * d.z, AXIS_Z)] {
                if k.length() > 1e-6 {
                    if let (Some(s0), Some(s1)) = (world(st, q), world(st, q + k)) {
                        p.extend(Shape::dashed_line(&[s0, s1], Stroke::new(1.1, tint(col, 0.75)), 4.0, 3.0));
                    }
                }
                q += k;
            }
        }
        p.line_segment([a, b], Stroke::new(3.2, Color32::from_rgba_unmultiplied(10, 12, 16, 140)));
        p.line_segment([a, b], Stroke::new(1.6, MEASURE));
        for s in [a, b] {
            p.circle(s, 3.2, MEASURE, Stroke::new(1.0, Color32::from_rgb(20, 22, 26)));
        }
        let mid = a + (b - a) * 0.5;
        let mut txt = m.label();
        if live {
            let d = m.delta();
            txt += &format!("  ΔX {} ΔY {} ΔZ {}", crate::measure::fmt2(d.x), crate::measure::fmt2(d.y), crate::measure::fmt2(d.z));
        }
        chip(p, mid + vec2(0.0, -10.0), Align2::CENTER_BOTTOM, &txt, MEASURE, MEASURE);
    };
    for m in &st.measures {
        line(m, false);
    }
    if !measuring {
        return;
    }
    let at = pointer.map(p2);
    if let Some(m) = st.measure_pending(at, free) {
        line(&m, true);
        return;
    }
    let Some(ptr) = pointer else { return };
    // the point a click would take, ringed
    if let Some(e) = st.measure_point_at(p2(ptr), free) {
        if let Some(s) = world(st, e.at) {
            p.circle_stroke(s, 5.0, Stroke::new(1.4, MEASURE));
        }
    }
    let Some(r) = st.measure_reading(p2(ptr), free) else { return };
    if let crate::measure::Reading::Edge { edge, .. } = &r {
        if let Some(e) = st.model.as_ref().and_then(|m| m.edges.get(*edge)) {
            let pts: Vec<Pos2> = e.pts.iter().filter_map(|q| world(st, DVec3::new(q[0] as f64, q[1] as f64, q[2] as f64))).collect();
            if pts.len() >= 2 {
                p.add(Shape::line(pts, Stroke::new(2.4, MEASURE)));
            }
        }
    }
    chip(p, ptr + vec2(16.0, 16.0), Align2::LEFT_TOP, &r.text(), MEASURE, MEASURE);
}

/// The cable being drawn: its curve through its points and the pointer's,
/// its points as dots.
fn draw_cable(p: &Painter, st: &AppState, pointer: Option<Pos2>) {
    if st.tool != Tool::Cable {
        return;
    }
    let spine = st.cable_preview(pointer.map(p2));
    let pts: Vec<Pos2> = spine.iter().filter_map(|q| world(st, *q)).collect();
    if pts.len() >= 2 {
        let px = spine.first().map(|q| st.mm_per_point(*q)).unwrap_or(0.1).max(1e-6);
        let w = ((st.cable.radius * 2.0 / px) as f32).clamp(1.5, 24.0);
        p.add(Shape::line(pts.clone(), Stroke::new(w + 2.0, Color32::from_rgba_unmultiplied(10, 12, 16, 120))));
        p.add(Shape::line(pts, Stroke::new(w, tint(CABLE, 0.75))));
    }
    for q in st.cable_draw.iter().flatten() {
        if let Some(c) = world(st, *q) {
            p.circle(c, 3.0, CABLE, Stroke::new(1.0, Color32::from_rgb(20, 22, 26)));
        }
    }
    if let Some(at) = pointer {
        let n = st.cable_draw.as_ref().map(|c| c.len()).unwrap_or(0);
        let txt = format!("Cable · Ø {} mm · {n} point{}", fmt_mm((st.cable.radius * 2.0) as f32), if n == 1 { "" } else { "s" });
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &txt, CABLE, CABLE);
    }
}

/// A Sub's or an Intersect's volume, very lightly filled while it is
/// hovered or selected (Romain 24 nov.: "un très léger highlight de face
/// et pas que de edge"): its hole's walls may be thin or out of sight,
/// its cage alone is a few lines. Seen through the part, back to front.
fn draw_cutters(p: &Painter, st: &AppState) {
    if !matches!(st.sel_mode, SelMode::Object) || st.dragged_shapes().is_some() {
        return;
    }
    let v = st.view();
    let (fwd, right, up) = v.basis();
    let light = (-fwd + up * 0.6 + right * 0.3).normalize();
    let mut ts: Vec<(f32, [Pos2; 3], Color32)> = vec![];
    for f in st.doc.features.iter().filter(|f| f.visible && f.is_solid() && !f.is_path() && f.op != nurbs_kernel::Op::Add) {
        let creating = st.creation.as_ref().is_some_and(|c| c.id == f.id);
        // the Sub itself under the pointer or picked, not every Sub of an
        // Object hovered or selected whole (they filled the part over)
        let whole = st.doc.object_of(f.id).and_then(|o| st.doc.object(o)).is_some_and(|ob| ob.members.len() > 1 && ob.members.iter().all(|m| st.selection.contains(m)));
        let selected = st.selection.contains(&f.id) && !whole;
        let hovered = st.tool == Tool::Select && st.hover_feature == Some(f.id);
        if !(creating || selected || hovered) {
            continue;
        }
        let base = if f.op == nurbs_kernel::Op::Intersect { intersect() } else { carve() };
        let alpha = if selected || creating { 46.0 } else { 30.0 };
        for t in st.shape_fill(f) {
            let (Some(a), Some(b), Some(c)) = (world(st, t[0]), world(st, t[1]), world(st, t[2])) else { continue };
            let n = (t[1] - t[0]).cross(t[2] - t[0]).as_vec3().normalize_or_zero();
            let n = if n.dot(-fwd) < 0.0 { -n } else { n };
            let shade = 0.7 + 0.3 * n.dot(light).max(0.0);
            let k = |x: u8| (x as f32 * shade) as u8;
            let col = Color32::from_rgba_unmultiplied(k(base.r()), k(base.g()), k(base.b()), alpha as u8);
            let d = ((t[0] + t[1] + t[2]) / 3.0).as_vec3().distance(v.eye);
            ts.push((d, [a, b, c], col));
        }
    }
    if ts.is_empty() {
        return;
    }
    ts.sort_by(|x, y| y.0.total_cmp(&x.0));
    let mut mesh = egui::Mesh::default();
    for (_, q, col) in &ts {
        let i = mesh.vertices.len() as u32;
        for v in q {
            mesh.colored_vertex(*v, *col);
        }
        mesh.add_triangle(i, i + 1, i + 2);
    }
    p.add(Shape::mesh(mesh));
}

/// A Library sample where a click would put it: its faces shaded, its
/// edges, the point it sits on and its normal.
fn draw_place(p: &Painter, st: &AppState) {
    if st.tool != Tool::Place {
        return;
    }
    // the copies just placed, as they will show, until the kernel has them
    for (tris, edges) in st.place_ghosts() {
        draw_sample(p, st, &tris, &edges, 255);
    }
    let Some((tris, edges, spot)) = st.place_preview() else { return };
    draw_sample(p, st, &tris, &edges, 200);
    if let (Some(c), Some(t)) = (world(st, spot.p), world(st, spot.p + spot.n * (24.0 * st.mm_per_point(spot.p)))) {
        p.line_segment([c, t], Stroke::new(1.2, accent()));
        p.circle(c, 3.5, accent(), Stroke::new(1.0, Color32::from_rgb(20, 22, 26)));
        if let Some(t) = st.place.as_ref().filter(|pl| pl.hold.is_some()).and(st.gizmo_readout.as_ref()) {
            chip(p, c + vec2(12.0, -24.0), Align2::LEFT_TOP, t, HOT, HOT);
        } else if let Some(k) = spot.snapped {
            chip(p, c + vec2(12.0, -24.0), Align2::LEFT_TOP, k.label(), HOT, HOT);
        }
    }
}

/// A Library sample's triangles shaded and its edges, on screen.
fn draw_sample(p: &Painter, st: &AppState, tris: &[[glam::Vec3; 3]], edges: &[Vec<glam::Vec3>], alpha: u8) {
    let v = st.view();
    let (fwd, right, up) = v.basis();
    let light = (-fwd + up * 0.6 + right * 0.3).normalize();
    let mut ts: Vec<(f32, [Pos2; 3], f32)> = vec![];
    for t in tris {
        let (Some(a), Some(b), Some(c)) = (world(st, t[0].as_dvec3()), world(st, t[1].as_dvec3()), world(st, t[2].as_dvec3())) else { continue };
        let n = (t[1] - t[0]).cross(t[2] - t[0]).normalize_or_zero();
        let n = if n.dot(-fwd) < 0.0 { -n } else { n };
        let shade = 0.35 + 0.65 * n.dot(light).max(0.0);
        let d = ((t[0] + t[1] + t[2]) / 3.0 - v.eye).length();
        ts.push((d, [a, b, c], shade));
    }
    ts.sort_by(|x, y| y.0.total_cmp(&x.0));
    let mut mesh = egui::Mesh::default();
    for (_, q, shade) in &ts {
        let k = (*shade * 235.0) as u8;
        let col = Color32::from_rgba_unmultiplied(k, k.saturating_add(4), k.saturating_add(10), alpha);
        let i = mesh.vertices.len() as u32;
        for v in q {
            mesh.colored_vertex(*v, col);
        }
        mesh.add_triangle(i, i + 1, i + 2);
    }
    p.add(Shape::mesh(mesh));
    for e in edges {
        let pts: Vec<Pos2> = e.iter().filter_map(|q| world(st, q.as_dvec3())).collect();
        if pts.len() >= 2 {
            p.add(Shape::line(pts, Stroke::new(1.2, tint(accent(), 0.9))));
        }
    }
}

/// The Forms tool's brush: a ring of its radius laid on the surface under
/// the pointer (on screen off the part), and its mirror with the symmetry.
fn draw_form_brush(p: &Painter, st: &AppState, pointer: Option<Pos2>) {
    if st.tool != Tool::Form {
        return;
    }
    let Some(at) = pointer else { return };
    let light = Color32::from_rgba_unmultiplied(240, 242, 245, 230);
    let dark = Color32::from_rgba_unmultiplied(10, 12, 16, 150);
    let ring = |pts: Vec<Pos2>, strong: bool| {
        let (w, c) = if strong { (1.4, light) } else { (1.0, Color32::from_rgba_unmultiplied(240, 242, 245, 120)) };
        p.add(egui::Shape::closed_line(pts.clone(), Stroke::new(w + 2.0, dark)));
        p.add(egui::Shape::closed_line(pts, Stroke::new(w, c)));
    };
    // on a stroke: the ring on screen round the pointer
    let (hit, strong) = match &st.form_brush {
        Some(_) => (None, true),
        None => (st.hover_hit.and_then(|h| st.feature_of_face(h.face).map(|id| (h.point.as_dvec3(), h.normal.as_dvec3(), id))), true),
    };
    let r_pts = st.form.radius;
    match hit {
        Some((h, n, id)) => {
            let r = r_pts as f64 * st.mm_per_point(h);
            let n = n.normalize_or(DVec3::Y);
            let u = n.any_orthonormal_vector();
            let v = n.cross(u);
            let circle = |c: DVec3, u: DVec3, v: DVec3| -> Vec<Pos2> { (0..48).filter_map(|k| { let a = std::f64::consts::TAU * k as f64 / 48.0; world(st, c + (u * a.cos() + v * a.sin()) * r) }).collect() };
            let pts = circle(h, u, v);
            if pts.len() > 8 {
                ring(pts, strong);
            }
            if let Some(c) = world(st, h) {
                p.circle_filled(c, 2.0, light);
            }
            // the mirror, across the form's middle
            if st.form.mirror {
                if let Some(f) = st.doc.feature(id).filter(|f| f.form.is_some()) {
                    let m = f.matrix();
                    let (o, ax) = (m.transform_point3(DVec3::ZERO), m.transform_vector3(DVec3::X).normalize_or(DVec3::X));
                    let refl = |q: DVec3| q - ax * (2.0 * (q - o).dot(ax));
                    let refv = |q: DVec3| q - ax * (2.0 * q.dot(ax));
                    let pts = circle(refl(h), refv(u), refv(v));
                    if pts.len() > 8 {
                        ring(pts, false);
                    }
                }
            }
        }
        None => {
            let pts: Vec<Pos2> = (0..48).map(|k| { let a = std::f32::consts::TAU * k as f32 / 48.0; at + vec2(a.cos(), a.sin()) * r_pts }).collect();
            ring(pts, st.form_brush.is_some());
        }
    }
    if let Some(s) = &st.form_brush {
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, s.brush.label(), HOT, HOT);
    }
}

/// The Knife: the point the pointer catches on an edge (a diamond), the
/// line from the cut's last point to it (or to the pointer, dashed).
fn draw_knife(p: &Painter, st: &AppState, pointer: Option<Pos2>) {
    if !matches!(st.tool, Tool::Knife | Tool::Point) {
        return;
    }
    let col = EDGE_SEL;
    let hot = st.knife_hover.and_then(|q| world(st, q));
    // the loop cut a click would make
    if let Some((pts, closed)) = &st.knife_preview {
        let mut v: Vec<Pos2> = pts.iter().filter_map(|q| world(st, *q)).collect();
        if *closed && v.len() > 2 {
            v.push(v[0]);
        }
        if v.len() >= 2 {
            p.add(egui::Shape::line(v.clone(), Stroke::new(1.6, col)));
            for c in &v {
                p.circle(*c, 1.6, col, Stroke::NONE);
            }
        }
        if let Some(c) = hot {
            let r = 3.5;
            let d = [c + vec2(0.0, -r), c + vec2(r, 0.0), c + vec2(0.0, r), c + vec2(-r, 0.0)];
            p.add(egui::Shape::convex_polygon(d.to_vec(), col, Stroke::new(1.2, chip_bg())));
        }
        return;
    }
    // the cut goes on from its last point (Romain 20 nov., 12 h 09: the
    // faint dashed line read as no preview): a plain line to the pointer,
    // full when it would cut there
    if st.tool == Tool::Knife {
        if let (Some(a), Some(b)) = (st.knife_last().and_then(|q| world(st, q)), hot.or(pointer)) {
            if hot.is_some() {
                p.line_segment([a, b], Stroke::new(1.8, col));
            } else {
                p.line_segment([a, b], Stroke::new(1.5, tint(col, 0.9)));
            }
        }
    }
    if let Some(a) = st.knife_last().and_then(|q| world(st, q)) {
        p.circle(a, 3.0, col, Stroke::new(1.0, chip_bg()));
    }
    // lined up with the point before (Shift): the line run on past both
    // dashed, in the axis's colour, and what it runs along
    if let Some(g) = st.knife_guide {
        if let (Some(a), Some(b)) = (world(st, g.from), world(st, g.to)) {
            let gc = match g.what {
                "X" => AXIS_X,
                "Y" => AXIS_Y,
                "Z" => AXIS_Z,
                _ => accent(),
            };
            let d = (b - a).normalized();
            p.extend(egui::Shape::dashed_line(&[a - d * 40.0, b + d * 40.0], Stroke::new(1.2, gc), 5.0, 4.0));
            let label = match g.what {
                "parallel" => "parallel to an edge".to_string(),
                "square" => "square to the edge".to_string(),
                w => format!("along {w}"),
            };
            chip(p, b + vec2(12.0, -12.0), Align2::LEFT_BOTTOM, &label, gc, TEXT());
        }
    }
    // a vertex or an edge's middle caught: a ring round the diamond
    if let (Some(c), true) = (hot, st.knife_hover_point) {
        p.circle_stroke(c, 7.0, Stroke::new(1.4, col));
    }
    if let Some(c) = hot {
        let r = 3.5;
        let d = [c + vec2(0.0, -r), c + vec2(r, 0.0), c + vec2(0.0, r), c + vec2(-r, 0.0)];
        p.add(egui::Shape::convex_polygon(d.to_vec(), col, Stroke::new(1.2, chip_bg())));
    }
}

/// The SDF Cube's face arrow, face square or edge dot under the pointer.
fn sdf_part_handle_at(st: &AppState, p: Pos2) -> Option<Handle> {
    let hs = st.sdf_part_handles();
    // the square and the dot first (small targets), then the arrow
    for (h, a, b) in &hs {
        if matches!(h, Handle::SdfScale | Handle::SdfEdge) {
            if let (Some(a), Some(b)) = (world(st, *a), world(st, *b)) {
                if (b - p).length() < 10.0 || (*h == Handle::SdfEdge && dist_seg(p, a, b) < 5.0 && (b - a).length() > 6.0) {
                    return Some(*h);
                }
            }
        }
    }
    for (h, a, b) in &hs {
        if matches!(h, Handle::SdfMove | Handle::SdfCorner(_) | Handle::SdfExtrude) {
            if let (Some(a), Some(b)) = (world(st, *a), world(st, *b)) {
                if crate::gizmo::push_at(a, b, p) {
                    return Some(*h);
                }
            }
        }
    }
    None
}

/// The SDF tab's Cube in Vertex, Face or Edge mode: its edges, the part
/// under the pointer and the picked ones, the lead one's handles and value.
/// Softimage's colours as in the Poly tab (Romain 7 Dec.: "Trouver un code
/// couleur… la c'est vert sur vert"): picked red, pre-selected light red,
/// the object itself not tinted meanwhile.
fn draw_sdf_parts(p: &Painter, st: &AppState) {
    use crate::fpoly::draw::{XSI_HOT, XSI_SEL};
    if !st.sdf_parts_mode() {
        return;
    }
    let mode = st.sel_mode;
    let poly = |pts: &[DVec3; 4]| -> Option<Vec<Pos2>> { pts.iter().map(|q| world(st, *q)).collect() };
    let seg = |e: &[DVec3; 2]| -> Option<[Pos2; 2]> { Some([world(st, e[0])?, world(st, e[1])?]) };
    let cube = |id: nurbs_kernel::FeatureId, n: forme_core::NodeId| {
        let f = st.doc.feature(id)?;
        let scene = crate::sdf::scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        let m = crate::sdf::node_world(f, scene, n);
        (sh.kind == forme_core::PrimKind::Box).then(|| {
            let (faces, edges) = crate::sdf_cage::cube_lines(&sh, &m);
            let pl = crate::sdf_cage::planes_of(&sh);
            let corners: Vec<DVec3> = forme_core::cage::corners(&pl).map(|c| c.iter().map(|v| m.transform_point3(*v).as_dvec3()).collect()).unwrap_or_default();
            // which faces look at the eye (seen corners are on one of them)
            let eye = m.inverse().transform_point3(st.view().eye);
            let seen: Vec<bool> = (0..6).map(|f| glam::Vec3::new(pl[f][0], pl[f][1], pl[f][2]).dot(eye) > pl[f][3]).collect();
            (faces, edges, corners, seen)
        })
    };
    let set: &[usize] = match mode {
        SelMode::Vertex => &st.sdf_verts,
        SelMode::Edge => &st.sdf_edges,
        _ => &st.sdf_faces,
    };
    let dot = |c: Pos2, r: f32, col: Color32| {
        p.circle_filled(c, r, col);
        p.circle_stroke(c, r, Stroke::new(1.0, chip_bg()));
    };
    // a region of a face parted by the Knife's loops, in the world
    let cell_quad = |id: nurbs_kernel::FeatureId, n: forme_core::NodeId, k: usize| -> Option<[DVec3; 4]> {
        let f = st.doc.feature(id)?;
        let scene = crate::sdf::scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        let m = crate::sdf::node_world(f, scene, n);
        let (lo, hi) = sh.cage?.cell_box(sh.size, k)?;
        Some(quad_of(lo, hi).map(|v| m.transform_point3(v).as_dvec3()))
    };
    // the hovered part (on any Cube)
    if let Some((id, n, k)) = st.sdf_hover_part {
        let picked = st.sdf_sel == Some((id, n)) && (set.contains(&k) || st.sdf_cells.contains(&k));
        if let (Some((faces, edges, corners, _)), false) = (cube(id, n), picked || st.sdf_part_drag.is_some()) {
            match mode {
                SelMode::Face if forme_core::cage::is_cell(k) => {
                    if let Some(q) = cell_quad(id, n, k).and_then(|q| poly(&q)) {
                        p.add(Shape::convex_polygon(q.clone(), tint(XSI_HOT, 0.16), Stroke::NONE));
                        p.add(Shape::closed_line(q, Stroke::new(1.4, XSI_HOT)));
                    }
                }
                SelMode::Face => {
                    if let Some(q) = poly(&faces[k]) {
                        p.add(Shape::convex_polygon(q.clone(), tint(XSI_HOT, 0.16), Stroke::NONE));
                        p.add(Shape::closed_line(q, Stroke::new(1.4, XSI_HOT)));
                    }
                }
                SelMode::Edge => {
                    if let Some([a, b]) = seg(&edges[k]) {
                        p.line_segment([a, b], Stroke::new(3.0, XSI_HOT));
                    }
                }
                _ => {
                    if let Some(c) = corners.get(k).and_then(|c| world(st, *c)) {
                        dot(c, 5.0, XSI_HOT);
                    }
                }
            }
        }
    }
    // a Cylinder hovered or picked (`sdf_cyl.rs`)
    draw_sdf_cyl(p, st);
    if st.sdf_cyl().is_some() {
        return;
    }
    // a Profile's or a Polyhedron's (`sdf_pts.rs`)
    draw_sdf_pts(p, st);
    if st.sdf_pts().is_some() {
        return;
    }
    let Some((id, n, sh, _)) = st.sdf_cube() else { return };
    let Some((faces, edges, corners, seen)) = cube(id, n) else { return };
    // the picked Cube's 12 edges, faint (the cage, even under a bevel)
    for e in &edges {
        if let Some(s) = seg(e) {
            p.line_segment(s, Stroke::new(1.0, Color32::from_rgba_unmultiplied(235, 238, 242, 110)));
        }
    }
    // its loops (the Knife's), yellow on the faces seen, faint behind
    if let Some(c) = sh.cage.filter(|c| !c.leans()) {
        let m = crate::sdf::node_world(st.doc.feature(id).unwrap(), crate::sdf::scene_of(st.doc.feature(id).unwrap()).unwrap(), n);
        for a in 0..3 {
            for t in c.cuts.along(a) {
                for (x, y, f) in loop_sides(&c, sh.size, a, t) {
                    if let (Some(x), Some(y)) = (world(st, m.transform_point3(x).as_dvec3()), world(st, m.transform_point3(y).as_dvec3())) {
                        let alpha = if seen[f] { 200 } else { 45 };
                        p.line_segment([x, y], Stroke::new(if seen[f] { 1.4 } else { 1.0 }, Color32::from_rgba_unmultiplied(0xF2, 0xC9, 0x4C, alpha)));
                    }
                }
            }
        }
    }
    // its corners in Vertex mode (the ones seen), as Poly's points
    if mode == SelMode::Vertex {
        for (i, c) in corners.iter().enumerate() {
            let on_seen = crate::sdf_cage::corner_faces(i).iter().any(|f| seen[*f]);
            if let (Some(q), true) = (world(st, *c), on_seen) {
                if set.contains(&i) {
                    dot(q, 5.0, XSI_SEL);
                } else {
                    dot(q, 3.2, Color32::from_rgb(0x1A, 0x1C, 0x20));
                    p.circle_stroke(q, 3.2, Stroke::new(1.0, Color32::from_rgb(0xD8, 0xDC, 0xE2)));
                }
            }
        }
    }
    let hot = st.hot_handle;
    let dragging = st.sdf_part_drag.as_ref().map(|d| d.handle);
    let lit = |h: Handle| hot == Some(h) || dragging == Some(h);
    let hs = st.sdf_part_handles();
    let at = |h: Handle| hs.iter().find(|x| x.0 == h).and_then(|x| Some((world(st, x.1)?, world(st, x.2)?)));
    let c = forme_core::cage::Cage::default();
    let cg = sh.cage.unwrap_or(c);
    match mode {
        SelMode::Face => {
            for f in set {
                if let Some(q) = poly(&faces[*f]) {
                    p.add(Shape::convex_polygon(q.clone(), tint(XSI_SEL, 0.22), Stroke::NONE));
                    p.add(Shape::closed_line(q, Stroke::new(2.0, XSI_SEL)));
                }
            }
            for k in st.sdf_cells.iter().filter(|_| st.sdf_extrude.is_none()) {
                if let Some(q) = cell_quad(id, n, *k).and_then(|q| poly(&q)) {
                    p.add(Shape::convex_polygon(q.clone(), tint(XSI_SEL, 0.22), Stroke::NONE));
                    p.add(Shape::closed_line(q, Stroke::new(2.0, XSI_SEL)));
                }
            }
            if let (Some((a, b)), Some(x)) = (at(Handle::SdfExtrude), st.sdf_extrude.as_ref()) {
                let col = [AXIS_X, AXIS_Y, AXIS_Z][x.parts.first().map(|p| p.face / 2).unwrap_or(1)];
                crate::gizmo::draw_push(p, a, b, col, chip_bg(), lit(Handle::SdfExtrude));
                if st.gizmo_readout.is_none() {
                    let what = if x.depth >= 0.0 { "Extrude" } else { "Pocket" };
                    chip(p, b + vec2(14.0, -6.0), Align2::LEFT_BOTTOM, &format!("{what} {} mm", fmt_mm(x.depth.abs())), col, col);
                }
            }
            let Some(f) = st.sdf_face().filter(|_| st.sdf_cells.is_empty() && st.sdf_extrude.is_none()) else { return };
            let col = [AXIS_X, AXIS_Y, AXIS_Z][f / 2];
            if let Some((a, b)) = at(Handle::SdfMove) {
                crate::gizmo::draw_push(p, a, b, col, chip_bg(), lit(Handle::SdfMove));
                if lit(Handle::SdfMove) && st.gizmo_readout.is_none() {
                    let v = cg.moves[f];
                    chip(p, b + vec2(14.0, -6.0), Align2::LEFT_BOTTOM, &format!("Move {}{} mm", if v >= 0.0 { "+" } else { "−" }, fmt_mm(v.abs())), col, col);
                }
            }
            if let Some((a, b)) = at(Handle::SdfScale) {
                let on = lit(Handle::SdfScale);
                p.line_segment([a, b], Stroke::new(1.0, Color32::from_rgba_unmultiplied(235, 238, 242, 170)));
                let r = if on { 5.5 } else { 4.5 };
                p.rect(Rect::from_center_size(b, vec2(r, r) * 2.0), 1.0, if on { HOT } else { chip_bg() }, Stroke::new(1.3, Color32::from_rgb(0xEB, 0xEE, 0xF2)), egui::StrokeKind::Middle);
                if on && st.gizmo_readout.is_none() {
                    chip(p, b + vec2(12.0, 8.0), Align2::LEFT_TOP, &format!("Scale {:.0} %", cg.scales[f] * 100.0), TEXT(), TEXT());
                }
            }
            let name = if set.len() > 1 { format!("{} faces", set.len()) } else { forme_core::cage::FACE_NAMES[f].to_string() };
            chip_name(p, st, &faces[f], &name);
        }
        SelMode::Edge => {
            for e in set {
                if let Some(s) = seg(&edges[*e]) {
                    p.line_segment(s, Stroke::new(3.0, XSI_SEL));
                }
            }
            let Some(e) = st.sdf_edge() else { return };
            if let Some((a, b)) = at(Handle::SdfEdge) {
                let on = lit(Handle::SdfEdge);
                crate::gizmo::draw_inset(p, a, b, XSI_SEL, chip_bg(), on);
                if on && st.gizmo_readout.is_none() {
                    let r = sh.edge_radius(e);
                    let what = if r < 0.0 || (r == 0.0 && st.sdf_chamfer) { "Chamfer" } else { "Bevel" };
                    chip(p, b + vec2(14.0, 0.0), Align2::LEFT_CENTER, &format!("{what} {} mm", fmt_mm(r.abs())), XSI_SEL, XSI_SEL);
                }
            }
        }
        _ => {
            if st.sdf_vert().is_none() {
                return;
            }
            for a in 0..3u8 {
                if let Some((x, y)) = at(Handle::SdfCorner(a)) {
                    let col = [AXIS_X, AXIS_Y, AXIS_Z][a as usize];
                    crate::gizmo::draw_push(p, x, y, col, chip_bg(), lit(Handle::SdfCorner(a)));
                }
            }
        }
    }
    if let (Some(txt), Some(h)) = (&st.gizmo_readout, st.sdf_part_drag.as_ref().and(p.ctx().input(|i| i.pointer.latest_pos()))) {
        chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, txt, HOT, HOT);
    }
}

/// A Profile's points or a Polyhedron's points, edges and faces in the
/// SDF tab's component modes: the part under the pointer, the picked shape's
/// outline or edges, its points, the picked parts (XSI's colours), the lead
/// one's arrows and square.
fn draw_sdf_pts(p: &Painter, st: &AppState) {
    use crate::fpoly::draw::{XSI_HOT, XSI_SEL};
    use crate::sdf_pts::{hull_of, points_of};
    use forme_core::poly::Hull;
    let mode = st.sel_mode;
    let shape = |id: nurbs_kernel::FeatureId, n: forme_core::NodeId| -> Option<(forme_core::Shape, glam::Mat4)> {
        let f = st.doc.feature(id)?;
        let scene = crate::sdf::scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        crate::sdf_pts::is_pts(&sh).then(|| (sh, crate::sdf::node_world(f, scene, n)))
    };
    let dot = |c: Pos2, r: f32, col: Color32| {
        p.circle_filled(c, r, col);
        p.circle_stroke(c, r, Stroke::new(1.0, chip_bg()));
    };
    // a part in the world: a point, an edge, a face's outline
    let part = |sh: &forme_core::Shape, m: &glam::Mat4, k: usize| -> Option<Vec<Pos2>> {
        let eye = m.inverse().transform_point3(st.view().eye);
        let pts = points_of(sh, eye);
        let w = |q: glam::Vec3| world(st, m.transform_point3(q).as_dvec3());
        match mode {
            SelMode::Vertex => Some(vec![w(*pts.get(k)?)?]),
            SelMode::Edge => {
                let e = Hull::edge_of_key(k);
                Some(vec![w(*pts.get(e[0])?)?, w(*pts.get(e[1])?)?])
            }
            _ => {
                let h = hull_of(sh)?;
                let f = h.face_by_key(k)?;
                h.faces[f].iter().map(|i| w(pts[*i])).collect()
            }
        }
    };
    let paint = |q: &[Pos2], col: Color32, picked: bool| match q.len() {
        1 => dot(q[0], if picked { 5.0 } else { 4.5 }, col),
        2 => {
            p.line_segment([q[0], q[1]], Stroke::new(3.0, col));
        }
        _ => {
            p.add(Shape::convex_polygon(q.to_vec(), tint(col, if picked { 0.22 } else { 0.16 }), Stroke::NONE));
            p.add(Shape::closed_line(q.to_vec(), Stroke::new(if picked { 2.0 } else { 1.4 }, col)));
        }
    };
    let set: &[usize] = match mode {
        SelMode::Vertex => &st.sdf_verts,
        SelMode::Edge => &st.sdf_edges,
        _ => &st.sdf_faces,
    };
    if let Some((id, n, k)) = st.sdf_hover_part {
        let picked = st.sdf_sel == Some((id, n)) && set.contains(&k);
        if let (Some((sh, m)), false) = (shape(id, n), picked || st.sdf_part_drag.is_some()) {
            if let Some(q) = part(&sh, &m, k) {
                paint(&q, XSI_HOT, false);
            }
        }
    }
    let Some((_, _, sh, m)) = st.sdf_pts() else { return };
    let eye = m.inverse().transform_point3(st.view().eye);
    let pts = points_of(&sh, eye);
    let w = |q: glam::Vec3| world(st, m.transform_point3(q).as_dvec3());
    let faint = Color32::from_rgba_unmultiplied(235, 238, 242, 110);
    let hull = hull_of(&sh);
    // the outline (a Profile's on its face towards the eye) or the hull's
    // edges, those seen brighter
    match &hull {
        Some(h) => {
            for e in &h.edges {
                let seen = (0..h.faces.len()).any(|f| {
                    let q = h.planes[f];
                    h.faces[f].contains(&e[0]) && h.faces[f].contains(&e[1]) && glam::Vec3::new(q[0], q[1], q[2]).dot(eye) > q[3]
                });
                if let (Some(a), Some(b)) = (w(pts[e[0]]), w(pts[e[1]])) {
                    p.line_segment([a, b], Stroke::new(1.0, if seen { faint } else { Color32::from_rgba_unmultiplied(235, 238, 242, 40) }));
                }
            }
        }
        None => {
            if let Some(pr) = sh.profile.as_ref() {
                let z = pts.first().map(|q| q.z).unwrap_or(0.0);
                let line: Option<Vec<Pos2>> = pr.polyline().iter().map(|q| w(glam::Vec3::new(q.x, q.y, z))).collect();
                if let Some(line) = line {
                    p.add(Shape::closed_line(line, Stroke::new(1.2, faint)));
                }
                // the points' own polygon, dashed: where the curves and
                // corners are pulled from
                for i in 0..pts.len() {
                    if let (Some(a), Some(b)) = (w(pts[i]), w(pts[(i + 1) % pts.len()])) {
                        p.add(Shape::dashed_line(&[a, b], Stroke::new(0.8, Color32::from_rgba_unmultiplied(235, 238, 242, 70)), 4.0, 4.0));
                    }
                }
            }
        }
    }
    // the points in Vertex mode (a Polyhedron's seen ones)
    if mode == SelMode::Vertex {
        let ids: Vec<usize> = match &hull {
            Some(h) => h.vertices().into_iter().filter(|i| h.faces_of(*i).iter().any(|f| {
                let q = h.planes[*f];
                glam::Vec3::new(q[0], q[1], q[2]).dot(eye) > q[3]
            })).collect(),
            None => (0..pts.len()).collect(),
        };
        let curve = |i: usize| sh.profile.as_ref().and_then(|pr| pr.points.get(i)).map(|q| (q.smooth, q.radius)).unwrap_or((false, 0.0));
        for i in ids {
            let Some(q) = w(pts[i]) else { continue };
            let (smooth, r) = curve(i);
            let picked = set.contains(&i);
            if smooth {
                dot(q, if picked { 5.0 } else { 3.6 }, if picked { XSI_SEL } else { Color32::from_rgb(0x1A, 0x1C, 0x20) });
                if !picked {
                    p.circle_stroke(q, 3.6, Stroke::new(1.0, Color32::from_rgb(0xD8, 0xDC, 0xE2)));
                }
            } else {
                let s = if picked { 9.0 } else { 6.5 };
                p.rect(Rect::from_center_size(q, vec2(s, s)), 1.0, if picked { XSI_SEL } else { Color32::from_rgb(0x1A, 0x1C, 0x20) }, Stroke::new(1.0, if picked { chip_bg() } else { Color32::from_rgb(0xD8, 0xDC, 0xE2) }), egui::StrokeKind::Middle);
            }
            if r != 0.0 {
                p.circle_stroke(q, 8.0, Stroke::new(1.0, Color32::from_rgba_unmultiplied(0xF2, 0xC9, 0x4C, 170)));
            }
        }
    }
    // the picked parts
    for k in set {
        if mode == SelMode::Vertex {
            continue;
        }
        if let Some(q) = part(&sh, &m, *k) {
            paint(&q, XSI_SEL, true);
        }
    }
    // the lead part's handles
    let hot = st.hot_handle;
    let dragging = st.sdf_part_drag.as_ref().map(|d| d.handle);
    let lit = |h: Handle| hot == Some(h) || dragging == Some(h);
    for (h, a, b) in st.sdf_part_handles() {
        let (Some(a), Some(b)) = (world(st, a), world(st, b)) else { continue };
        match h {
            Handle::SdfCorner(ax) => crate::gizmo::draw_push(p, a, b, [AXIS_X, AXIS_Y, AXIS_Z][ax as usize % 3], chip_bg(), lit(h)),
            Handle::SdfMove => crate::gizmo::draw_push(p, a, b, XSI_SEL, chip_bg(), lit(h)),
            Handle::SdfScale => {
                let on = lit(h);
                p.line_segment([a, b], Stroke::new(1.0, Color32::from_rgba_unmultiplied(235, 238, 242, 170)));
                let r = if on { 5.5 } else { 4.5 };
                p.rect(Rect::from_center_size(b, vec2(r, r) * 2.0), 1.0, if on { HOT } else { chip_bg() }, Stroke::new(1.3, Color32::from_rgb(0xEB, 0xEE, 0xF2)), egui::StrokeKind::Middle);
            }
            _ => {}
        }
    }
    if let (Some(txt), Some(h)) = (&st.gizmo_readout, st.sdf_part_drag.as_ref().and(p.ctx().input(|i| i.pointer.latest_pos()))) {
        chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, txt, HOT, HOT);
    }
}

/// The SDF tab's Cylinder in Face or Edge mode: its rims and outline, the
/// part under the pointer, the picked ones (XSI's colours as the Cube's),
/// the lead one's handles and value.
fn draw_sdf_cyl(p: &Painter, st: &AppState) {
    use crate::fpoly::draw::{XSI_HOT, XSI_SEL};
    use crate::sdf_cyl::{radius_at, rim, rim_seen};
    let mode = st.sel_mode;
    let parts = |id: nurbs_kernel::FeatureId, n: forme_core::NodeId| {
        let f = st.doc.feature(id)?;
        let scene = crate::sdf::scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        (sh.kind == forme_core::PrimKind::Cylinder).then(|| (sh.clone(), crate::sdf::node_world(f, scene, n)))
    };
    // a part drawn: a cap (its disc), the side (its strips facing the eye),
    // a rim (its seen arcs)
    let paint = |sh: &forme_core::Shape, m: &glam::Mat4, what: usize, col: Color32, fill: f32, width: f32| {
        let eye = m.inverse().transform_point3(st.view().eye);
        let w = |v: glam::Vec3| world(st, m.transform_point3(v).as_dvec3());
        let rims = [rim(sh, 0), rim(sh, 1)];
        let n = rims[0].len();
        if mode == SelMode::Edge {
            let pts = &rims[what.min(1)];
            for i in 0..n {
                let (a, b) = (pts[i], pts[(i + 1) % n]);
                if !rim_seen(eye, (a + b) * 0.5, what == 0) {
                    continue;
                }
                if let (Some(x), Some(y)) = (w(a), w(b)) {
                    p.line_segment([x, y], Stroke::new(width, col));
                }
            }
            return;
        }
        if what < 2 {
            let q: Option<Vec<Pos2>> = rims[what].iter().map(|v| w(*v)).collect();
            if let Some(q) = q {
                p.add(Shape::convex_polygon(q.clone(), tint(col, fill), Stroke::NONE));
                p.add(Shape::closed_line(q, Stroke::new(width, col)));
            }
            return;
        }
        for i in 0..n {
            let j = (i + 1) % n;
            let mid = (rims[0][i] + rims[0][j] + rims[1][i] + rims[1][j]) * 0.25;
            if glam::Vec3::new(mid.x, 0.0, mid.z).dot(eye - mid) <= 0.0 {
                continue;
            }
            if let (Some(a), Some(b), Some(c), Some(d)) = (w(rims[0][i]), w(rims[0][j]), w(rims[1][j]), w(rims[1][i])) {
                p.add(Shape::convex_polygon(vec![a, b, c, d], tint(col, fill), Stroke::NONE));
                p.line_segment([a, b], Stroke::new(width, col));
                p.line_segment([d, c], Stroke::new(width, col));
            }
        }
    };
    let set: &[usize] = if mode == SelMode::Edge { &st.sdf_edges } else { &st.sdf_faces };
    if let Some((id, n, k)) = st.sdf_hover_part {
        let picked = st.sdf_sel == Some((id, n)) && set.contains(&k);
        if let (Some((sh, m)), false) = (parts(id, n), picked || st.sdf_part_drag.is_some()) {
            if matches!(mode, SelMode::Face | SelMode::Edge) {
                paint(&sh, &m, k, XSI_HOT, 0.16, if mode == SelMode::Edge { 3.0 } else { 1.4 });
            }
        }
    }
    let Some((_, _, sh, _, m)) = st.sdf_cyl() else { return };
    // its outline, faint: the rims and the two sides seen from the eye
    let eye = m.inverse().transform_point3(st.view().eye);
    let faint = Stroke::new(1.0, Color32::from_rgba_unmultiplied(235, 238, 242, 110));
    for e in 0..2 {
        let pts = rim(&sh, e);
        for i in 0..pts.len() {
            if let (Some(a), Some(b)) = (world(st, m.transform_point3(pts[i]).as_dvec3()), world(st, m.transform_point3(pts[(i + 1) % pts.len()]).as_dvec3())) {
                p.line_segment([a, b], faint);
            }
        }
    }
    let v = glam::Vec3::new(eye.x, 0.0, eye.z).normalize_or(glam::Vec3::X);
    for s in [-1.0f32, 1.0] {
        let d = glam::Vec3::new(-v.z, 0.0, v.x) * s;
        let (a, b) = (d * radius_at(&sh, sh.size.y) + glam::Vec3::Y * sh.size.y, d * radius_at(&sh, -sh.size.y) - glam::Vec3::Y * sh.size.y);
        if let (Some(a), Some(b)) = (world(st, m.transform_point3(a).as_dvec3()), world(st, m.transform_point3(b).as_dvec3())) {
            p.line_segment([a, b], faint);
        }
    }
    if !matches!(mode, SelMode::Face | SelMode::Edge) {
        return;
    }
    for k in set.iter().filter(|k| **k < if mode == SelMode::Edge { 2 } else { 3 }) {
        paint(&sh, &m, *k, XSI_SEL, 0.22, if mode == SelMode::Edge { 3.0 } else { 2.0 });
    }
    let hot = st.hot_handle;
    let dragging = st.sdf_part_drag.as_ref().map(|d| d.handle);
    let lit = |h: Handle| hot == Some(h) || dragging == Some(h);
    let hs = st.sdf_part_handles();
    let at = |h: Handle| hs.iter().find(|x| x.0 == h).and_then(|x| Some((world(st, x.1)?, world(st, x.2)?)));
    if let Some((a, b)) = at(Handle::SdfMove) {
        let col = if st.sdf_face() == Some(2) { XSI_SEL } else { AXIS_Y };
        crate::gizmo::draw_push(p, a, b, col, chip_bg(), lit(Handle::SdfMove));
    }
    if let Some((a, b)) = at(Handle::SdfScale) {
        let on = lit(Handle::SdfScale);
        p.line_segment([a, b], Stroke::new(1.0, Color32::from_rgba_unmultiplied(235, 238, 242, 170)));
        let r = if on { 5.5 } else { 4.5 };
        p.rect(Rect::from_center_size(b, vec2(r, r) * 2.0), 1.0, if on { HOT } else { chip_bg() }, Stroke::new(1.3, Color32::from_rgb(0xEB, 0xEE, 0xF2)), egui::StrokeKind::Middle);
    }
    if let Some((a, b)) = at(Handle::SdfEdge) {
        crate::gizmo::draw_inset(p, a, b, XSI_SEL, chip_bg(), lit(Handle::SdfEdge));
    }
    // the lead part's name by it
    let name = match mode {
        SelMode::Edge => st.sdf_edge().filter(|e| *e < 2).map(|e| crate::sdf_cyl::RIM_NAMES[e]),
        _ => st.sdf_face().filter(|f| *f < 3).map(|f| crate::sdf_cyl::FACE_NAMES[f]),
    };
    if let (Some(name), Some((a, _))) = (name, hs.first().and_then(|h| Some((world(st, h.1)?, ())))) {
        if st.gizmo_readout.is_none() {
            chip(p, a + vec2(-14.0, 14.0), Align2::RIGHT_TOP, name, XSI_SEL, XSI_SEL);
        }
    }
    if let (Some(txt), Some(h)) = (&st.gizmo_readout, st.sdf_part_drag.as_ref().and(p.ctx().input(|i| i.pointer.latest_pos()))) {
        chip(p, h + vec2(16.0, 16.0), Align2::LEFT_TOP, txt, HOT, HOT);
    }
}

/// A shape drawn on the scan: the plane under the pointer (a small ring and
/// its normal), then while dragged the footprint and the shape's height.
fn draw_sdf_draw(p: &Painter, st: &AppState) {
    let Some(d) = st.sdf_draw.as_ref() else { return };
    if st.workspace != crate::workspace::Workspace::Sdf {
        return;
    }
    let col = Color32::from_rgb(0x9B, 0xE0, 0x8A);
    let ring = |c: DVec3, n: DVec3, r: f64, stroke: Stroke| {
        let u = n.any_orthonormal_vector();
        let v = n.cross(u);
        let pts: Option<Vec<Pos2>> = (0..48).map(|i| {
            let a = i as f64 / 48.0 * std::f64::consts::TAU;
            world(st, c + (u * a.cos() + v * a.sin()) * r)
        }).collect();
        if let Some(pts) = pts {
            p.add(Shape::closed_line(pts, stroke));
        }
    };
    match (d.base, d.hover) {
        (Some((b, n, _, _)), _) => {
            let r = d.r.max(0.01);
            ring(b, n, r, Stroke::new(2.0, col));
            let sh = crate::sdf_draw::sized(d.kind, r as f32);
            let h = crate::sdf::half_height(&sh) as f64 * 2.0;
            let add = st.sdf.mode == forme_core::CombineMode::Add;
            let (lo, hi) = if add { (b, b + n * h) } else { (b - n * h * 0.5, b + n * h * 0.5) };
            ring(hi, n, r, Stroke::new(1.2, tint(col, 0.7)));
            if !add {
                ring(lo, n, r, Stroke::new(1.2, tint(col, 0.7)));
            }
            if let (Some(a), Some(c)) = (world(st, lo), world(st, hi)) {
                p.line_segment([a, c], Stroke::new(1.0, tint(col, 0.6)));
            }
            if let (Some(txt), Some(at)) = (&st.gizmo_readout, p.ctx().input(|i| i.pointer.latest_pos())) {
                chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, txt, col, col);
            }
        }
        (None, Some((c, n))) => {
            let r = st.view().pixel_size_at((c.as_vec3() - st.view().eye).length()) as f64 * 10.0;
            ring(c, n, r, Stroke::new(1.6, col));
            if let (Some(a), Some(b)) = (world(st, c), world(st, c + n * r * 2.5)) {
                p.line_segment([a, b], Stroke::new(1.4, col));
                chip(p, a + vec2(14.0, 10.0), Align2::LEFT_TOP, crate::sdf::prim_label(d.kind), col, col);
            }
        }
        _ => {}
    }
}

/// A profile being drawn: the plane under the pointer before the first
/// point, then its outline as it would close (the side back to the first
/// point faint), the line to the pointer, its points (squares sharp, discs
/// curve points, a ring round the first when the pointer closes it).
fn draw_sdf_profile(p: &Painter, st: &AppState) {
    let Some(d) = st.sdf_profile.as_ref() else { return };
    if st.workspace != crate::workspace::Workspace::Sdf {
        return;
    }
    let col = Color32::from_rgb(0x9B, 0xE0, 0x8A);
    let Some(plane) = d.plane.or(d.preview) else { return };
    let w = |q: glam::Vec2| world(st, plane.at(q));
    if d.pts.is_empty() {
        // the plane: a small square round the pointer and its normal
        if let Some(h) = d.hover {
            let at = plane.at(h);
            let r = st.view().pixel_size_at((at.as_vec3() - st.view().eye).length()) as f64 * 14.0;
            let (u, v) = (plane.base.u, plane.base.v);
            let sq: Option<Vec<Pos2>> = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)].iter().map(|(a, b)| world(st, at + u * r * a + v * r * b)).collect();
            if let Some(sq) = sq {
                p.add(Shape::closed_line(sq, Stroke::new(1.4, col)));
            }
            if let (Some(a), Some(b)) = (world(st, at), world(st, at + plane.base.n * r * 2.0)) {
                p.line_segment([a, b], Stroke::new(1.2, col));
                let label = if plane.on.is_some() { "on the face" } else if plane.stand { "on the ground" } else { "facing the view" };
                let r = chip(p, a + vec2(14.0, 10.0), Align2::LEFT_TOP, &format!("Profile · {label}"), col, col);
                crate::scope::mark(p.ctx(), r, "SDF profile");
            }
        }
        return;
    }
    // the outline as it would be, the pointer's point taken in
    let mut pts = d.pts.clone();
    if let (Some(h), false, None) = (d.hover, d.close, d.grab) {
        pts.push(forme_core::ProfilePoint::new(h));
    }
    if pts.len() >= 3 {
        let prof = forme_core::Profile { points: pts.clone(), mode: forme_core::ProfileMode::Extrude };
        let line = prof.polyline();
        let shown: Option<Vec<Pos2>> = line.iter().map(|q| w(*q)).collect();
        if let Some(shown) = shown {
            p.add(Shape::closed_line(shown, Stroke::new(1.8, col)));
        }
    } else {
        for k in 1..pts.len() {
            if let (Some(a), Some(b)) = (w(pts[k - 1].pos), w(pts[k].pos)) {
                p.line_segment([a, b], Stroke::new(1.8, col));
            }
        }
    }
    // the points placed and the control lines of curve points
    for (i, q) in d.pts.iter().enumerate() {
        let Some(s) = w(q.pos) else { continue };
        let fill = if d.grab.map(|g| g.0) == Some(i) { HOT } else { col };
        if q.smooth {
            p.circle_filled(s, 4.2, fill);
        } else {
            p.rect_filled(egui::Rect::from_center_size(s, vec2(7.5, 7.5)), 1.0, fill);
        }
        if q.radius > 0.0 {
            p.circle_stroke(s, 7.0, Stroke::new(1.0, tint(col, 0.6)));
        }
        if i == 0 && d.close {
            p.circle_stroke(s, 11.0, Stroke::new(1.8, HOT));
        }
    }
    if let (Some(h), None) = (d.hover, d.grab) {
        if let Some(s) = w(h) {
            p.circle_stroke(s, 4.0, Stroke::new(1.2, col));
            if d.close {
                chip(p, s + vec2(14.0, 10.0), Align2::LEFT_TOP, "Close", HOT, HOT);
            } else if let Some(last) = d.pts.last() {
                let len = (h - last.pos).length();
                chip(p, s + vec2(14.0, 10.0), Align2::LEFT_TOP, &format!("{} mm", crate::widgets::fmt_mm(len)), col, col);
            }
        }
    }
    if let (Some(txt), Some(at)) = (&st.gizmo_readout, p.ctx().input(|i| i.pointer.latest_pos())) {
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, txt, col, col);
    }
}

/// The four corners of a face region from its two opposite corners (the
/// face's axis the same in both).
fn quad_of(lo: glam::Vec3, hi: glam::Vec3) -> [glam::Vec3; 4] {
    let a = (0..3).find(|i| (hi[*i] - lo[*i]).abs() < 1e-6).unwrap_or(1);
    let (u, v) = ((a + 1) % 3, (a + 2) % 3);
    let mut q = [lo; 4];
    q[1][u] = hi[u];
    q[2][u] = hi[u];
    q[2][v] = hi[v];
    q[3][v] = hi[v];
    q
}

/// A loop's four sides, each with the face it lies on.
fn loop_sides(c: &forme_core::cage::Cage, size: glam::Vec3, a: usize, t: f32) -> [(glam::Vec3, glam::Vec3, usize); 4] {
    let q = c.loop_corners(size, a, t);
    let (u, v) = ((a + 1) % 3, (a + 2) % 3);
    [(q[0], q[1], 2 * v + 1), (q[1], q[2], 2 * u), (q[2], q[3], 2 * v), (q[3], q[0], 2 * u + 1)]
}

/// The SDF Knife: the picked or hovered Cube's edges, and the loop that a
/// click would make, yellow, with the edge it goes across.
fn draw_sdf_knife(p: &Painter, st: &AppState) {
    if !st.sdf_knife || st.workspace != crate::workspace::Workspace::Sdf {
        return;
    }
    let Some(k) = st.sdf_knife_at else { return };
    let Some(f) = st.doc.feature(k.id) else { return };
    let Some(scene) = crate::sdf::scene_of(f) else { return };
    let Some(sh) = scene.node(k.node).and_then(|x| x.shape()).cloned() else { return };
    let m = crate::sdf::node_world(f, scene, k.node);
    let w = |v: glam::Vec3| world(st, m.transform_point3(v).as_dvec3());
    let (_, edges) = crate::sdf_cage::cube_lines(&sh, &m);
    for e in &edges {
        if let (Some(a), Some(b)) = (world(st, e[0]), world(st, e[1])) {
            p.line_segment([a, b], Stroke::new(1.0, Color32::from_rgba_unmultiplied(235, 238, 242, 110)));
        }
    }
    if let (Some(a), Some(b)) = (world(st, edges[k.edge][0]), world(st, edges[k.edge][1])) {
        p.line_segment([a, b], Stroke::new(2.4, crate::fpoly::draw::XSI_HOT));
    }
    let c = sh.cage.unwrap_or_default();
    let pl = crate::sdf_cage::planes_of(&sh);
    let eye = m.inverse().transform_point3(st.view().eye);
    let col = Color32::from_rgb(0xF2, 0xC9, 0x4C);
    for (x, y, f) in loop_sides(&c, sh.size, k.axis, k.t) {
        let seen = glam::Vec3::new(pl[f][0], pl[f][1], pl[f][2]).dot(eye) > pl[f][3];
        if let (Some(x), Some(y)) = (w(x), w(y)) {
            p.line_segment([x, y], if seen { Stroke::new(2.0, col) } else { Stroke::new(1.0, Color32::from_rgba_unmultiplied(0xF2, 0xC9, 0x4C, 60)) });
        }
    }
    {
        // where it crosses the edge hovered, and how far along it
        if let Some([plus, minus]) = forme_core::cage::edge_ends(&crate::sdf_cage::planes_of(&sh), k.edge) {
            if let Some(at) = w(minus + (plus - minus) * k.t) {
                p.circle_filled(at, 4.0, col);
                p.circle_stroke(at, 4.0, Stroke::new(1.0, chip_bg()));
                chip(p, at + vec2(12.0, -8.0), Align2::LEFT_BOTTOM, &format!("{:.0} %", k.t * 100.0), col, col);
            }
        }
    }
}

/// A face's name in a small chip at its middle (only while nothing is dragged).
fn chip_name(p: &Painter, st: &AppState, q: &[DVec3; 4], name: &str) {
    if st.sdf_part_drag.is_some() {
        return;
    }
    let mid = (q[0] + q[1] + q[2] + q[3]) * 0.25;
    if let Some(c) = world(st, mid) {
        chip(p, c + vec2(0.0, 14.0), Align2::CENTER_TOP, name, crate::fpoly::draw::XSI_SEL, crate::fpoly::draw::XSI_SEL);
    }
}

/// The extrusion under way: its value by the pointer, the normal it moves
/// along. The selected inset or extrusion: its dot and its arrow.
fn draw_push(p: &Painter, st: &AppState) {
    let col = FACE_SEL;
    if let Some(g) = &st.push {
        if let (Some(a), Some(b)) = (world(st, g.origin), world(st, g.origin + g.n * g.depth)) {
            p.line_segment([a, b], Stroke::new(1.2, tint(col, 0.7)));
            p.circle(a, 2.0, chip_bg(), Stroke::new(1.0, col));
        }
        let at = p.ctx().input(|i| i.pointer.hover_pos()).unwrap_or(pos2(0.0, 0.0));
        chip(p, at + vec2(16.0, 16.0), Align2::LEFT_TOP, &format!("Extrude {} mm", fmt_mm(g.depth as f32)), col, col);
        return;
    }
    let Some(hs) = st.push_handles() else { return };
    let Some(pu) = st.selected_push().and_then(|f| f.push.clone()) else { return };
    let hot = st.hot_handle;
    let dragging = st.drag.as_ref().map(|d| d.handle);
    let lit = |h: Handle| hot == Some(h) || dragging == Some(h);
    if let Some((q, _, k)) = hs.inset {
        if let (Some(a), Some(b)) = (world(st, q), world(st, k)) {
            let on = lit(Handle::PushInset);
            crate::gizmo::draw_inset(p, a, b, col, chip_bg(), on);
            if on {
                // on the far side of the dot from its line, clear of the arrow
                let away = (b - a).normalized();
                let at = b + if away.x.is_finite() { away * 16.0 } else { vec2(14.0, 0.0) };
                let anchor = if away.x >= 0.0 { Align2::LEFT_CENTER } else { Align2::RIGHT_CENTER };
                chip(p, at, anchor, &format!("Inset {} mm", fmt_mm(pu.inset as f32)), col, col);
            }
        }
    }
    if let (Some(a), Some(b)) = (world(st, hs.base), world(st, hs.tip)) {
        let on = lit(Handle::PushDepth);
        p.circle(a, 2.0, chip_bg(), Stroke::new(1.0, col));
        arrow(p, a, b, if on { HOT } else { col }, if on { 3.0 } else { 2.2 });
        if on {
            let d = pu.depth;
            let txt = if d.abs() < 1e-9 { "Depth 0 (the line only)".to_string() } else { format!("Depth {}{} mm", if d > 0.0 { "+" } else { "−" }, fmt_mm(d.abs() as f32)) };
            chip(p, b + vec2(14.0, -6.0), Align2::LEFT_BOTTOM, &txt, col, col);
        }
    }
}

/// The selected Shell's grip: a line across the wall from the face it
/// keeps, ticked at both ends, its dot at the thickness; hovered or
/// dragged, the value by it.
fn draw_shell(p: &Painter, st: &AppState) {
    let Some(g) = st.shell_grip() else { return };
    let Some(sh) = st.selected_shell().and_then(|f| f.shell.clone()) else { return };
    let (Some(a), Some(b)) = (world(st, g.from), world(st, g.at)) else { return };
    let col = accent();
    let on = st.hot_handle == Some(Handle::ShellThick) || st.drag.as_ref().map(|d| d.handle == Handle::ShellThick).unwrap_or(false);
    // seen short on screen: the line drawn on past the dot (dimmer), so it
    // can be found and its way seen
    let d = b - a;
    let len = d.length();
    let dir = if len > 1e-3 { d / len } else { vec2(0.0, -1.0) };
    if len < 24.0 {
        p.line_segment([b, b + dir * (24.0 - len)], Stroke::new(1.0, tint(col, 0.35)));
    }
    p.line_segment([a, b], Stroke::new(if on { 2.4 } else { 1.8 }, col));
    let n = vec2(-dir.y, dir.x) * 5.0;
    p.line_segment([a - n, a + n], Stroke::new(1.4, col));
    p.circle(b, if on { 4.5 } else { 3.5 }, if on { HOT } else { chip_bg() }, Stroke::new(1.4, col));
    if on {
        let at = b + dir * 16.0;
        let anchor = if dir.x >= 0.0 { Align2::LEFT_CENTER } else { Align2::RIGHT_CENTER };
        let way = if sh.outward { " out" } else { "" };
        chip(p, at, anchor, &format!("Wall {} mm{way}", fmt_mm(sh.thickness as f32)), col, col);
    }
}

/// The selected Mirror's plane: a faint pane round the part, its border
/// dashed, its axis and the side kept.
/// The reference image selected: its border, dashed, and its name.
fn draw_image_sel(p: &Painter, st: &AppState) {
    let Some(img) = st.image_sel.and_then(|id| st.image(id)) else { return };
    let q = img.corners();
    let pts: Vec<Pos2> = q.iter().filter_map(|w| world(st, *w)).collect();
    if pts.len() != 4 {
        return;
    }
    let col = accent();
    for i in 0..4 {
        p.add(egui::Shape::dashed_line(&[pts[i], pts[(i + 1) % 4]], Stroke::new(1.4, col), 7.0, 4.0));
    }
    chip(p, pts[3] + vec2(0.0, -6.0), Align2::LEFT_BOTTOM, &format!("{} · {} view", img.name, img.view_name()), col, col);
}

fn draw_mirror(p: &Painter, st: &AppState) {
    // SDF shapes mirrored (`sdf_rep.rs`): their object's planes, while the
    // Mirror bar's Plane is on
    if st.workspace == crate::workspace::Workspace::Sdf && st.settings.mirror_plane {
        let panes = st.sdf_mirror_panes();
        for (a, q, n) in &panes {
            let col = [AXIS_X, AXIS_Y, AXIS_Z][(*a).min(2) as usize];
            let pts: Vec<Pos2> = q.iter().filter_map(|w| world(st, *w)).collect();
            if pts.len() != 4 {
                continue;
            }
            p.add(egui::Shape::convex_polygon(pts.clone(), tint(col, 0.07), Stroke::NONE));
            for i in 0..4 {
                p.add(egui::Shape::dashed_line(&[pts[i], pts[(i + 1) % 4]], Stroke::new(1.2, tint(col, 0.75)), 6.0, 4.0));
            }
            let c = (q[0] + q[1] + q[2] + q[3]) * 0.25;
            let reach = (q[0] - q[2]).length() * 0.12;
            if let (Some(a0), Some(b)) = (world(st, c), world(st, c + *n * reach)) {
                arrow(p, a0, b, col, 2.0);
                chip(p, b + vec2(10.0, -4.0), Align2::LEFT_BOTTOM, &format!("Mirror · its object's {}", ["X", "Y", "Z"][(*a).min(2) as usize]), col, col);
            }
        }
        if !panes.is_empty() {
            return;
        }
    }
    // a selected shape's own planes (they turn with it)
    let own = if st.settings.mirror_plane { st.local_sym_planes() } else { vec![] };
    if !own.is_empty() {
        let name = st.target_sym().map(|s| s.axis_name()).unwrap_or_default();
        for (k, (a, q, n)) in own.iter().enumerate() {
            let col = [AXIS_X, AXIS_Y, AXIS_Z][*a as usize];
            let pts: Vec<Pos2> = q.iter().filter_map(|w| world(st, *w)).collect();
            if pts.len() != 4 {
                continue;
            }
            p.add(egui::Shape::convex_polygon(pts.clone(), tint(col, 0.07), Stroke::NONE));
            for i in 0..4 {
                p.add(egui::Shape::dashed_line(&[pts[i], pts[(i + 1) % 4]], Stroke::new(1.2, tint(col, 0.75)), 6.0, 4.0));
            }
            let c = (q[0] + q[1] + q[2] + q[3]) * 0.25;
            let reach = (q[0] - q[2]).length() * 0.12;
            if let (Some(a), Some(b)) = (world(st, c), world(st, c + *n * reach)) {
                arrow(p, a, b, col, 2.0);
                // (one chip for them all, by the first plane's arrow)
                if k == 0 {
                    chip(p, b + vec2(10.0, -4.0), Align2::LEFT_BOTTOM, &format!("Own symmetry · its {name}"), col, col);
                }
            }
        }
        return;
    }
    let Some((m, q)) = st.mirror_plane() else { return };
    let col = match m.axis {
        0 => AXIS_X,
        1 => AXIS_Y,
        _ => AXIS_Z,
    };
    let pts: Vec<Pos2> = q.iter().filter_map(|w| world(st, *w)).collect();
    if pts.len() != 4 {
        return;
    }
    p.add(egui::Shape::convex_polygon(pts.clone(), tint(col, 0.07), Stroke::NONE));
    for i in 0..4 {
        p.add(egui::Shape::dashed_line(&[pts[i], pts[(i + 1) % 4]], Stroke::new(1.2, tint(col, 0.75)), 6.0, 4.0));
    }
    // the side kept: an arrow from the pane's middle
    let c = (q[0] + q[1] + q[2] + q[3]) * 0.25;
    let n = m.normal() * if m.flip { -1.0 } else { 1.0 };
    let reach = (q[0] - q[2]).length() * 0.08;
    if let (Some(a), Some(b)) = (world(st, c), world(st, c + n * reach)) {
        arrow(p, a, b, col, 2.0);
        chip(p, b + vec2(10.0, -4.0), Align2::LEFT_BOTTOM, &format!("Mirror {} · keeps {}{}", m.axis_name(), if m.flip { "−" } else { "+" }, m.axis_name()), col, col);
    }
}

/// The selected Array's places: a dot at each copy's middle (the
/// original's ringed), joined in order by a dashed line (round a circle,
/// an arc on its axis), with its count.
fn draw_array(p: &Painter, st: &AppState) {
    let Some((a, pts)) = st.array_marks() else { return };
    let col = accent();
    let screen: Vec<Option<Pos2>> = pts.iter().map(|w| world(st, *w)).collect();
    let dash = |p: &Painter, line: &[Pos2]| {
        if line.len() >= 2 {
            p.add(egui::Shape::dashed_line(line, Stroke::new(1.2, tint(col, 0.6)), 5.0, 4.0));
        }
    };
    match a.kind {
        nurbs_kernel::ArrayKind::Circle => {
            // the arc through the copies' middles, on the axis
            let n = a.axis_dir();
            let c0 = pts[0];
            let centre = a.centre + n * (c0 - a.centre).dot(n);
            let r0 = c0 - centre;
            let total = if a.angle.abs() >= 359.999 { 360.0 } else { a.step_angle() * (a.count.max(1) - 1) as f64 };
            let steps = ((total.abs() / 4.0).ceil() as usize).max(2);
            let arc: Vec<Pos2> = (0..=steps).filter_map(|i| world(st, centre + glam::DQuat::from_axis_angle(n, (total * i as f64 / steps as f64).to_radians()) * r0)).collect();
            dash(p, &arc);
            // the axis, a little past the arc
            let reach = r0.length().max(5.0) * 0.35;
            if let (Some(u), Some(v)) = (world(st, centre - n * reach), world(st, centre + n * reach)) {
                p.line_segment([u, v], Stroke::new(1.2, tint(col, 0.8)));
                p.circle_filled(world(st, centre).unwrap_or(u), 2.5, col);
            }
        }
        nurbs_kernel::ArrayKind::Line | nurbs_kernel::ArrayKind::Grid => {
            let n = a.count.max(1) as usize;
            let rows = if a.kind == nurbs_kernel::ArrayKind::Grid { a.count2.max(1) as usize } else { 1 };
            // the places in rows: row j holds i = 0..n (the original first)
            let at = |i: usize, j: usize| -> Option<Pos2> {
                let k = j * n + i;
                screen.get(k).copied().flatten()
            };
            for j in 0..rows {
                let row: Vec<Pos2> = (0..n).filter_map(|i| at(i, j)).collect();
                dash(p, &row);
            }
            if rows > 1 {
                let col0: Vec<Pos2> = (0..rows).filter_map(|j| at(0, j)).collect();
                dash(p, &col0);
            }
        }
    }
    for (k, s) in screen.iter().enumerate() {
        let Some(s) = s else { continue };
        if k == 0 {
            p.circle_stroke(*s, 5.0, Stroke::new(1.5, col));
        }
        p.circle_filled(*s, 2.6, col);
    }
    // its grips: squares on the first copies, arrows past the ends; the
    // one hovered or dragged lit, its value by it
    let hot = st.hot_handle;
    let dragging = st.drag.as_ref().map(|d| d.handle);
    let dark = Color32::from_rgb(0x20, 0x22, 0x26);
    let mut lit_at = None;
    let grips = st.array_grips();
    for g in &grips {
        if dragging.is_some() && dragging != Some(g.handle) {
            continue;
        }
        let on = hot == Some(g.handle) || dragging == Some(g.handle);
        let Some(q) = world(st, g.at) else { continue };
        match g.from.and_then(|f| world(st, f)) {
            Some(f) => {
                p.circle_filled(f, 2.0, col);
                arrow(p, f, q, if on { HOT } else { col }, if on { 2.8 } else { 2.0 });
            }
            None => {
                let r = if on { 5.5 } else { 4.5 };
                p.rect(Rect::from_center_size(q, vec2(r * 2.0, r * 2.0)), 1.5, if on { HOT } else { Color32::WHITE }, Stroke::new(1.0, dark), egui::StrokeKind::Middle);
            }
        }
        if on {
            lit_at = Some((g.handle, q));
        }
    }
    if let Some((h, q)) = lit_at {
        let text = match (&st.gizmo_readout, dragging) {
            (Some(t), Some(_)) => t.clone(),
            _ => grip_value(&a, h),
        };
        // over the windows (the operation window stays put: the arrow may
        // reach under it)
        let top = p.ctx().layer_painter(egui::LayerId::new(egui::Order::Tooltip, egui::Id::new("array-grip-chip"))).with_clip_rect(p.clip_rect());
        chip(&top, q + vec2(14.0, 12.0), Align2::LEFT_TOP, &text, HOT, HOT);
    } else if let Some(Some(last)) = screen.last() {
        let total = pts.len();
        chip(p, *last + vec2(12.0, -10.0), Align2::LEFT_BOTTOM, &format!("Array · {} · {total}", a.kind_name()), col, col);
    }
}

/// What an Array grip changes, as it is now (shown while hovered).
fn grip_value(a: &nurbs_kernel::Array, h: Handle) -> String {
    match h {
        Handle::ArrayStep(w) => {
            let s = if w == 0 { a.step } else { a.step2 };
            format!("{} {} mm · drag", if w == 0 { "Step" } else { "Row step" }, crate::widgets::fmt3(s.length()))
        }
        Handle::ArrayCount(_) if a.kind == nurbs_kernel::ArrayKind::Circle => format!("Count {} · drag round", a.count),
        Handle::ArrayCount(w) => format!("{} {} · pull: more", if w == 0 { "Count" } else { "Rows" }, if w == 0 { a.count } else { a.count2 }),
        Handle::ArrayAngle => format!("Angle {}° · drag round", crate::widgets::fmt3(if a.angle.abs() >= 359.999 { 360.0 } else { a.angle }).trim_end_matches(",0")),
        _ => String::new(),
    }
}

fn draw_marquee(p: &Painter, st: &AppState) {
    if let Some((a, b)) = st.marquee {
        let r = Rect::from_two_pos(pos2(a[0], a[1]), pos2(b[0], b[1]));
        p.rect(r, 2.0, tint(accent(), 0.06), Stroke::new(1.0, tint(accent(), 0.7)), egui::StrokeKind::Inside);
    }
}

/// The kernel's line at the bottom left of the view.
fn status(p: &Painter, st: &AppState) {
    let n = st.doc.features.len();
    let n = n - st.doc.features.iter().filter(|f| !f.is_solid()).count();
    let mut parts = vec![format!("NURBS · OpenCascade · {n} shape{}", if n == 1 { "" } else { "s" })];
    if st.settings.history_off {
        parts.push("history off".into());
    }
    let mut color = TEXT();
    match st.kernel.status() {
        Status::Missing => {
            parts.push("kernel not found (forme-nurbs-kernel)".into());
            color = ERROR;
        }
        Status::Broken(e) => {
            parts.push(e);
            color = ERROR;
        }
        Status::Ready => {
            let rounds = st.doc.features.iter().filter(|f| f.visible && f.round.is_some()).count();
            if rounds > 0 {
                parts.push(format!("{rounds} fillet{}", if rounds == 1 { "" } else { "s" }));
            }
            if st.remesh_on {
                if st.remeshing() {
                    parts.push("remeshing…".into());
                }
                match st.remesh.as_ref().map(|r| (&r.result, r.ms)) {
                    Some((Ok((q, rep)), ms)) => parts.push(format!("remesh {} quads · {:.1} mm · {:.1} s", q.quads.len(), rep.quad_size, ms / 1000.0)),
                    Some((Err(e), _)) => {
                        parts.push(format!("remesh failed: {e}"));
                        color = ERROR;
                    }
                    None => {}
                }
            } else if let Some(q) = st.quad_mesh() {
                parts.push(format!("{} quads", q.quads.len()));
            } else if st.quads && !st.building() {
                parts.push("no quads".into());
            }
            if let Some(m) = &st.model {
                parts.push(format!("{:.0} ms", m.ms));
            }
            if st.building() {
                parts.push("building…".into());
            }
        }
    }
    // Claude drives the app through its link (`remote.rs`)
    if st.link.served > 0 {
        parts.push(format!("Claude · {} request{}", st.link.served, if st.link.served == 1 { "" } else { "s" }));
    }
    // just above the history strip; on the iPad at the view's bottom right,
    // above the "?" button
    let tablet = crate::widgets::tablet();
    // the Studio interface: at the view's bottom left, and only when it has
    // something to say (building, the kernel missing, Claude's link)
    let studio = crate::theme::studio();
    let (at, align) = if studio { (pos2(st.view_rect[0] + 4.0, st.view_rect[3] - 4.0), Align2::LEFT_BOTTOM) } else if tablet { (pos2(st.view_rect[2] - 4.0, st.view_rect[3] - 76.0), Align2::RIGHT_BOTTOM) } else { (pos2(st.view_rect[0] + 12.0, st.view_rect[3] - 4.0), Align2::LEFT_BOTTOM) };
    let quiet = studio && color == TEXT() && !st.building() && st.link.served == 0;
    let r = if quiet { Rect::from_min_size(at, egui::Vec2::ZERO) } else { chip(p, at, align, &parts.join(" · "), PANEL_BORDER(), color) };
    // what could not be made
    if let Some(m) = &st.model {
        let mut y = r.min.y - 6.0;
        let mut lines: Vec<String> = m.errors.clone();
        // Quads view: the faces left as triangles, and why
        if let Some(q) = st.quad_mesh() {
            for (f, why) in &q.skipped {
                let who = m.faces.get(*f as usize).and_then(|x| x.tag).and_then(|t| st.doc.feature(t.feature)).map(|x| x.name.clone()).unwrap_or_else(|| "part".into());
                lines.push(format!("{who}: a face left as triangles · {why}"));
            }
        }
        for e in lines.iter().take(4) {
            let rr = chip(p, pos2(at.x, y), align, e, carve(), carve_light());
            y = rr.min.y - 4.0;
        }
        if lines.len() > 4 {
            chip(p, pos2(at.x, y), align, &format!("and {} more", lines.len() - 4), carve(), carve_light());
        }
    }
}

/// What the help box says: "Key: what it does" parts joined by " · ".
pub fn hint(st: &AppState) -> String {
    let h = hint_of(st);
    // a component mode with R: the gizmo's cubes scale what is picked
    if st.gizmo == GizmoMode::Scale && st.sel_mode != SelMode::Object {
        return h.replace("Arrows: move it · Centre square: on all three axes", "Side squares: scale one side (Ctrl: both ways) · White cube: all at once");
    }
    // T: one green arrow along the normals
    if st.transform_on() {
        return h.replace("Arrows: move it · Centre square: on all three axes", "Green arrow: along the normal, each picked along its own · W: the move gizmo");
    }
    h
}

fn hint_of(st: &AppState) -> String {
    if st.mat_drag.is_some() {
        return if st.sel_mode == SelMode::Face {
            "Release on a face: that face takes it · Off the part: nothing".into()
        } else {
            "Release on a shape: it takes it (its faces' own go) · Face mode (3): one face · Off the part: nothing".into()
        };
    }
    if let Some(m) = &st.marking.menu {
        return match m.ctx {
            crate::marking::Ctx::Shape(_) => "Release on an item: run it · Right: the materials · In the middle: nothing · Esc: close".into(),
            _ => "Release on an item: run it · Quick flick: at once · In the middle: nothing · Esc: close".into(),
        };
    }
    if let Some(g) = &st.push {
        return if g.held { "Drag: out adds, in carves · Release: done · Esc: cancel".into() } else { "Move: out adds, in carves · Click: done · Esc: cancel".into() };
    }
    if let Some(h) = sculpt_poly_hint(st) {
        return h;
    }
    // shapes start on the scan's faces too
    let on_scan = st.reference.is_some() && st.ref_shown;
    match (&st.creation, st.tool) {
        (Some(c), _) if c.curve.is_some() => match c.curve {
            Some(CurveKind::Rectangle) => "Drag: corner to corner · Shift: a square · Release: done".into(),
            Some(CurveKind::Ellipse) => "Drag: corner to corner · Shift: a circle · Release: done".into(),
            _ => "Drag: the radius · Release: done".into(),
        },
        (Some(c), _) if c.phase == Phase::Base => match c.kind {
            PrimKind::Box | PrimKind::Profile | PrimKind::Path | PrimKind::Surface => "Drag: the base · Shift: a square · Release: then the height".into(),
            PrimKind::Cylinder | PrimKind::Capsule | PrimKind::Cone => "Drag: the radius · Release: then the height".into(),
            PrimKind::Sphere => "Drag: the radius · Release: done".into(),
            PrimKind::Torus => "Drag: the radius · Release: then the tube".into(),
        },
        (Some(_), _) => "Move: the height (up +, down −) · Click: done · Esc: cancel".into(),
        (None, Tool::Sculpt | Tool::PolyLoop | Tool::PolyCut) => String::new(),
        (None, Tool::Create(PrimKind::Path)) => match &st.sketch {
            None if on_scan => "Click: the first point, on a face, the scan or the ground".into(),
            None => "Click: the first point, on a face or the ground".into(),
            Some(k) if k.pts.len() < 2 => "Click or drag: a corner · Ctrl + Z or Backspace: the last point off · Esc: drop it".into(),
            Some(_) if st.surface_curve => "Enter: an open curve · First point: a closed one · Shift + click a point: sharp / smooth · Shift: 0°, 45°, 90°".into(),
            Some(_) => "Enter: an open path · First point: a closed one · Shift: 0°, 45°, 90° · Ctrl + drag a point: its fillet".into(),
        },
        (None, Tool::Create(PrimKind::Surface)) => match &st.sketch {
            None if st.surface_on_scan => "On scan: click the first point on the scan · Tab: On plane / On scan".into(),
            None => "Click: the first point, on a face, the scan's face or the ground (its plane holds the others) · Tab: On plane / On scan".into(),
            Some(k) if k.pts.len() < 3 => "Click or drag: a point · Ctrl + Z or Backspace: the last point off · Esc: drop it".into(),
            Some(_) if st.surface_curve => "First point or Enter: close it, filled · Shift + click a point: sharp / smooth · Ctrl + Z: the last point off · Tab: the next points on the plane / on the scan".into(),
            Some(_) => "First point or Enter: close it, filled with a surface with no thickness · Ctrl + drag a point: its fillet · Ctrl + Z: the last point off · Tab: the next points on the plane / on the scan".into(),
        },
        (None, Tool::Create(PrimKind::Profile)) => match &st.sketch {
            None if on_scan => "Click: the first point, on a face, the scan or the ground".into(),
            None => "Click: the first point, on a face or the ground".into(),
            Some(k) if k.pts.len() < 3 => "Click or drag: a corner · Ctrl + Z or Backspace: the last point off · Esc: drop it".into(),
            Some(_) => "First point or Enter: close it · Shift: 0°, 45°, 90° · Ctrl + drag a point: its fillet".into(),
        },
        (None, Tool::Align) => "Click: the shape to align the selection to · Esc or right click: cancel".into(),
        (None, Tool::Cable) => match &st.cable_draw {
            None => "Click: the cable's first point, on a face or the ground (a hole's or a boss's centre catches it) · Its radius and slack: in its window".into(),
            Some(p) if p.len() < 2 => "Click: the next point · Backspace: the last point off · Esc: drop it".into(),
            Some(_) => "Click: one more point · Enter, a double-click or a right click: make the cable · Backspace: the last point off · Esc: drop it".into(),
        },
        (None, Tool::Measure) => {
            if st.measure_from.is_some() {
                "Click: the second point (a corner, a middle, a centre catches it) · Ctrl: free · Esc or a right click: drop the first point".into()
            } else {
                "Hover: read a point, an edge, a face · Click: a measure's first point · Ctrl: free · Delete: the last measure away · Esc: done".into()
            }
        }
        (None, Tool::Text) => "Click: place the text on a face or the ground, read from this view (a hole's or a face's centre catches it) · Its string, font and sizes: in its window · Esc or a right click: done".into(),
        (None, Tool::Place) => "Click: place it on the face (its normal is its up; a hole's or a face's centre catches it) · [ ]: turn it by 15° · Esc or a right click: done".into(),
        (None, Tool::ShellPick) => "Click: a face of the part to open · Esc, Enter or right click: done · The window's ×: close one again".into(),
        (None, Tool::Select) if st.align_open() => "Min / Max: the box's sides · Center: its middle · Pivot: the base's centre (or the one put with D) · Apply: keep and go on · Enter: OK · Esc: cancel".into(),
        (None, Tool::Form) if st.form_brush.is_some() => "Drag: the brush pulls the surface · Release: done (one undo step) · Esc: cancel".into(),
        (None, Tool::Form) => format!(
            "Press on a form and drag: {} · Shift + drag: Smooth · Ctrl: the other way · [ ]: radius · Click on the ground: a new form · A plain Cube or Cylinder becomes a form",
            st.form.brush.label()
        ),
        (None, Tool::Slot) if !st.slot_on_scan => match &st.slot_draw {
            Some(s) if s.width => "Move: its width · Click: on to its height · Esc: cancel".into(),
            Some(_) => "To its other end · Shift: 0°, 45°, 90° · Release: then its width".into(),
            None => "Drag from one end of the slot to the other on a face or the ground, then set its width and its height · ON SCAN (options): read a slot of the scan".into(),
        },
        (None, Tool::Slot) if st.scan_slot.is_some() => "Along the slot, to its other end · Release: the scan read there, a sketch made as read · Esc: cancel".into(),
        (None, Tool::Slot) => "Drag along a slot of the scan (or a raised pill), from one end to the other · Release: read there, a Carve sketch (cut in) or an Add (raised) with round ends".into(),
        (None, Tool::Create(PrimKind::Cylinder)) if st.scan_round.is_some() => "Across the round part, to the other side of its rim · Release: the scan read there, a cylinder made as read · Esc: cancel".into(),
        (None, Tool::Create(PrimKind::Cylinder)) if st.reference.is_some() && st.ref_shown => {
            format!("Drag on the scan, rim to rim: a hole or a boss read there · Drag off the scan: the base, on the ground or a face · Click: 20 mm, on the scan too · {}: one at once · Top bar: Add, Sub or Intersect", crate::ui::prim_key(PrimKind::Cylinder))
        }
        (None, Tool::Create(PrimKind::Box)) if on_scan => "Drag: the base, on a face, the scan or the ground · On the scan, corner to corner across a block or a pocket: read when let go (else on to the height) · Click: 20 mm · B: one at once · Top bar: Add, Sub or Intersect".into(),
        (None, Tool::Create(k)) if on_scan => format!("Drag: the base, on a face, the scan's face under the pointer or the ground · Click: 20 mm · {}: one at once · Top bar: Add, Sub or Intersect", crate::ui::prim_key(k)),
        (None, Tool::Create(k)) => format!("Drag: the base, on the ground or a face · Click: 20 mm · {}: one at once · Top bar: Add, Sub or Intersect", crate::ui::prim_key(k)),
        (None, Tool::Curve(k)) => {
            let how = if k.from_centre() { "from its centre out" } else { "corner to corner" };
            format!("Drag: a {} {how}, on a face or the ground · Click: 20 mm · Then its settings in its window · G: another", k.label().to_lowercase())
        }
        (None, Tool::Push(k)) => match k {
            PushKind::Inset => "Click a face (flat or round): 2 mm, then drag its dot · Press and drag: sized at once".into(),
            PushKind::Extrude => "Press on a face and drag: out adds, in carves · A round face goes along its normals · On a closed curve: pulled into a solid".into(),
        },
        (None, Tool::Select) if st.curve_pull.is_some() => "Move: its height along its normal (the other way goes into the face) · Click: keep it · Esc: drop it · Top bar: Add, Sub or Intersect".into(),
        (None, Tool::Select) if st.pivot_edit => "D held · Click: the pivot jumps onto the nearest corner, edge middle or circle centre (the moves then put it on the points) · Far from any: back to its own".into(),
        (None, Tool::Select) if st.sel_mode != SelMode::Object && st.selected_tweak().is_some() => "Arrows: move it · Centre square: on all three axes · D + click: pivot on a point · Window: X, Y, Z · Del: delete it".into(),
        (None, Tool::Knife) => {
            if st.knife.is_some() {
                "Click the next edge: a line across their face (a round one: along it), the cut goes on · Shift held: corners and middles catch, and the point lines up with the one before (an axis, parallel to an edge, square to it) · Esc, right click: end the cut · Enter, Q, W: done, back to Select".into()
            } else {
                "Click an edge: a point where the pointer is, then the next edges · Shift held: corners and middles catch · Ctrl + click: a cut across the face · Ctrl + Shift + click: a loop round the part".into()
            }
        }
        (None, Tool::Point) => "Click an edge: a point cut into it where the pointer is · Shift held: its corners and middle catch · Esc: Select".into(),
        (None, Tool::Select) if st.face_drag.is_some() => "Away from the press: bigger · Release: keep it".into(),
        (None, Tool::Select) if st.round_drag.is_some() => "Away from the press: bigger · Ctrl held: chamfer · Shift held: tension (up fuller, down flatter)".into(),
        (None, Tool::Select) if st.sel_mode == SelMode::Vertex => {
            if st.vert_sel.is_empty() {
                "Click: a vertex · Double-click: those of its piece · Drag on empty: a rectangle · Drag a sketch corner: its fillet · Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Shift + right: tools · Ctrl + right: convert".into()
            } else if !st.picked_profile_corners().is_empty() {
                "Drag the corner: its fillet · Ctrl held: chamfer · Shift held: tension · Arrows: move it · Esc: deselect".into()
            } else {
                "Arrows: move it · Centre square: on all three axes · D + click: pivot on a point · Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Shift + right: tools · Ctrl + right: convert · Esc: deselect".into()
            }
        }
        (None, Tool::Select) if st.sel_mode == SelMode::Face => {
            if let Some(f) = st.selected_push() {
                if f.push.as_ref().map(|p| p.inset > 0.0).unwrap_or(false) {
                    "Dot: the outline · Arrow: out raises, in sinks · Del: delete it".into()
                } else {
                    "Arrow: out adds, in carves · Del: delete it".into()
                }
            } else if st.face_sel.is_empty() {
                "Click: a face · Double-click: its linked faces · Drag on empty: a rectangle · Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Shift + right: tools · Ctrl + right: convert · I: inset · Ctrl + E: extrude".into()
            } else {
                "Double-click: its linked faces · Shift + drag the face: extrude · Ctrl + drag: inset · Arrows: move it · Centre square: on all three axes · D + click: pivot on a point · I: inset · Ctrl + E: extrude · Ctrl + B: bridge two faces · Esc: deselect".into()
            }
        }
        (None, Tool::Select) if st.sel_mode == SelMode::Edge => {
            if st.selected_round().is_some() {
                "Drag on it: its size · Shift held: tension · Shift + click an edge: add it · Del: delete it".into()
            } else if st.edge_sel.is_empty() {
                "Click: an edge · Double-click: its loop · Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Shift + right: tools · Ctrl + right: convert · Drag on one: a fillet · Ctrl held: chamfer · Shift held: tension · Drag on empty: a rectangle · Ctrl + B: chamfer".into()
            } else {
                "Drag an edge: a fillet · Shift + drag a picked edge: pull it · Arrows: move it · Centre square: on all three axes · D + click: pivot on a point · Ctrl + B: chamfer · Esc: deselect".into()
            }
        }
        (None, Tool::Select) => {
            if let Some(d) = &st.drag {
                match d.handle {
                    Handle::Rot(_) => "Round the ring: turn · Shift: 15° steps · Ctrl: free · Release: keep it".into(),
                    Handle::ArrayStep(_) => "Along the line: the step, the copies follow · Release: keep it".into(),
                    Handle::ArrayCount(_) if st.selected_array().and_then(|f| f.array.as_ref()).map(|a| a.kind == nurbs_kernel::ArrayKind::Circle).unwrap_or(false) => "Round the axis: nearer the original, more copies · Release: keep it".into(),
                    Handle::ArrayCount(_) => "Out: more copies, the same step · In: fewer · Release: keep it".into(),
                    Handle::ArrayAngle => "Round the axis: the angle, the count kept · 15° steps while Snap is on · 360°: evenly all round · Release: keep it".into(),
                    Handle::ShellThick => "Along the line: the walls' thickness, 0.1 mm steps while Snap is on · Release: keep it".into(),
                    Handle::Scale(_) => "Away from the centre: bigger · Release: keep it".into(),
                    Handle::ScaleAll => "To the right: bigger · To the left: smaller · Release: keep it".into(),
                    Handle::Cage(_) => "The side facing the grip stays · Shift: proportions kept · Ctrl (or Alt): both ways, about the middle · Release: keep it".into(),
                    _ => "Moving: the kernel rebuilds the booleans live".into(),
                }
            } else if st.selected_array().is_some() {
                "Square on the first copy: the step (round a circle: how many) · Arrow at the end: how many (round a circle: the angle) · A copy clicked is the original: an operation on it is made on all · Del: delete it".into()
            } else if st.selected_shell().is_some() {
                "Dot: the walls' thickness · Window: Inward / Outward, the faces open, Pick faces · Del: delete it".into()
            } else if let Some(m) = st.selected_mirror().and_then(|f| f.mirror) {
                if m.single {
                    "Window: the plane's axis, where it passes, the side kept · The steps after it are made on their own side only · Del: delete it".into()
                } else {
                    "Window: the plane's axis, where it passes, the side kept · The steps after it are made on both sides (Steps after it: This side only) · Del: delete it".into()
                }
            } else if st.sel_mode == SelMode::Object && st.selection.len() >= 2 && st.selection.iter().all(|id| st.doc.is_closed_curve(*id)) {
                "Window: Union, Subtract (the first picked less the others), Intersect: one curve, kept live · Shift + click: add a curve".into()
            } else if st.single().is_some_and(|f| f.is_extruded_curve()) {
                "Ctrl + E: its height again · Window: its curve's settings, Amount, Flat · Arrow: its height · Del: delete it".into()
            } else if st.single().is_some_and(|f| f.shape_bool.is_some()) {
                "Ctrl + E: extrude it · Click one of its curves again: that curve (its settings, moved alone; the result follows) · Window: the operation and its curves · Del: it and its curves".into()
            } else if st.pullable().is_some() && st.single().is_some_and(|f| st.curve_inside(f.id).is_none()) {
                "Ctrl + E: extrude it (the pointer sets its height) · Window: its settings · Shift + click: add a curve (Union, Subtract, Intersect)".into()
            } else if st.single().is_some_and(|f| st.curve_inside(f.id).is_some()) {
                "A curve of a 2D boolean: moved or set, the result follows · Window: back to the boolean · Click on empty: deselect".into()
            } else if st.selection.is_empty() {
                if st.doc.features.is_empty() {
                    "B: a cube · C: a cylinder · L: a sketch · Then: drag in the view".into()
                } else {
                    "Click: a shape · Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Drag: a rectangle · Right button: modes · Shift + right: tools · Ctrl + right: convert · Alt + drag: orbit, with Shift pan, with Ctrl zoom · 1 2 3: vertex, edge, face".into()
                }
            } else {
                match st.gizmo {
                    GizmoMode::Select => "W: move · E: rotate · R: scale · Right button: menu · Del: delete · Esc: deselect".into(),
                    _ if st.selected_group().is_some_and(|g| g.open) => "An open group: click one of its shapes to work on it alone · Its bar: close it again · Arrows: move the whole group · D + click: its pivot on a point · Ctrl + Shift + G: ungroup".into(),
                    _ if st.selected_group().is_some() => "A group: its shapes move, turn and scale together, about its pivot · Its bar: open it to pick its shapes one by one · D + click: its pivot on a point · Ctrl + Shift + G: ungroup · Ctrl + D: a copy".into(),
                    GizmoMode::Move | GizmoMode::Transform if st.selection.len() > 1 => "Arrows and squares: move · Centre square: on all three axes · Ctrl + G: group them · D + click: pivot on a point · Alt + A: align · Ctrl + Shift + D: array · E: rotate · R: scale · Del: delete".into(),
                    GizmoMode::Move | GizmoMode::Transform => "Arrows and squares: move · Centre square: on all three axes · D + click: pivot on a point · Alt + A: align · Alt + M: own symmetry · Ctrl + Shift + D: array · E: rotate · R: scale · Del: delete".into(),
                    GizmoMode::Rotate => "Drag a ring: turn round X, Y or Z · W: move · R: scale · Del: delete".into(),
                    GizmoMode::Scale => "Side squares: one side (Ctrl: both ways) · White cube: all at once · W: move · E: rotate".into(),
                    GizmoMode::Universal => "Arrows: move along a side · Arcs: turn round an edge's axis (Shift: 15°) · Side squares: scale one side · White cube: all · Ring: move facing the eye".into(),
                }
            }
        }
    }
}

/// The help box's lines in the Sculpt and Poly tabs (None: as in Forme).
fn sculpt_poly_hint(st: &AppState) -> Option<String> {
    use crate::workspace::Workspace;
    // a linked surface in NURBS: its contour's points
    if st.patch_comp() {
        return Some(if st.patch_drag.is_some() {
            "Release: the contour kept (one undo step), the Poly layer follows".into()
        } else {
            "Click: a contour point (a square: a corner, it takes its tangents) · Shift: add · Drag a point: move it · W: the gizmo on the picked ones · 4: Object mode".into()
        });
    }
    if st.tool == Tool::Sculpt {
        let b = st.sculpt.brush;
        let what = if st.stroke.is_some() {
            "Release: the stroke kept (one undo step)".to_string()
        } else if st.doc.features.iter().any(|f| f.mesh.as_ref().map(|m| m.kind == nurbs_kernel::mesh::MeshKind::Sculpt).unwrap_or(false)) {
            format!("Drag on the clay: {} · Ctrl: the other way · Shift: smooth", b.label())
        } else {
            "O: a clay sphere · B: a clay block · Or a Poly mesh: Send to Sculpt".to_string()
        };
        return Some(format!("{what} · X C V S G I T P: brushes · [ ]: size · M: mirror {} · W E R: move, turn, scale", if st.sculpt.mirror { "off" } else { "on" }));
    }
    if let Some(b) = st.poly_bevel.as_ref().filter(|b| b.live) {
        let kind = if b.chamfer { "chamfer" } else { "bevel" };
        return Some(format!("Move left / right: the width · [ ]: segments ({}) · C: {} (now) or the other · Click: keep it · Right click or Esc: drop it", b.segments, kind));
    }
    if st.tool == Tool::PolyCut {
        return Some(if st.poly_cut.is_some() {
            "Click an edge or a point: on across the face · Ctrl + click: an edge loop there · Right click or a click off the mesh: this cut done · Enter or Esc: done".into()
        } else {
            "Click an edge or a point of a Poly mesh: the cut starts (a point catches at 12 points, an edge's middle at 6) · Ctrl + click an edge: an edge loop there".into()
        });
    }
    if st.tool == Tool::PolyLoop {
        return Some("Click an edge: a loop cut across its ring (shown under the pointer) · Esc or Q: done".into());
    }
    if let Some(g) = &st.poly_pull {
        return Some(match g.kind {
            crate::poly::PullKind::Extrude => "Move: out or in along the faces' normal · Click: keep it · Right click or Esc: drop it".into(),
            crate::poly::PullKind::Inset => "Move: towards the faces' centre, deeper · Click: keep it · Right click or Esc: drop it".into(),
        });
    }
    if st.poly_drag.is_some() {
        return Some("Release: keep it · Ctrl: no snapping".into());
    }
    if st.poly_comp() && st.tool == Tool::Select {
        if st.poly_target().is_none() {
            return Some("Click a Poly mesh's component, or select one in Object mode (4) · B C O P: a new cube, cylinder, sphere, plane".into());
        }
        return Some(match st.sel_mode {
            SelMode::Vertex => "Click: a point · Shift: add · Ctrl: take away · Drag on empty: a rectangle · W E R: move, turn, scale · Del: its faces".into(),
            SelMode::Edge => "Click: an edge · Shift: add · Drag on empty: a rectangle · Ctrl + B: bevel · Ctrl + R: insert edge loop · K: cut · W E R: move, turn, scale".into(),
            SelMode::Face => "Click: a face · Shift: add · Ctrl + E: extrude · I: inset · W E R: move, turn, scale · Del: delete".into(),
            SelMode::Object => String::new(),
        });
    }
    if st.workspace == Workspace::Poly && st.tool == Tool::Select && st.drag.is_none() && st.selection.is_empty() {
        return Some("B: a cube · C: a cylinder · O: a sphere · P: a plane · Then 1 2 3: points, edges, faces · Alt + drag: orbit".into());
    }
    if st.sdf_drag.is_some() {
        return Some("Release: keep it · the blend follows live · Ctrl: no snapping".into());
    }
    if let Some(d) = st.sdf_part_drag.as_ref() {
        if d.pts.is_some() {
            return Some("Release: keep it · Ctrl: no snapping · a Polyhedron's points stay its corners (a move that would sink one stops)".into());
        }
        return Some("Release: keep it · Ctrl: Chamfer instead of Bevel (an edge) · the faces stay flat".into());
    }
    if st.sdf_knife && st.workspace == Workspace::Sdf {
        return Some("Click across a Cube's edge: a loop round it (middle caught, tenths with Snap, Ctrl: free) · Then 3: pick the regions, Ctrl + E: extrude · Esc, Enter, K, right click: done".into());
    }
    if st.sdf_extrude.is_some() && st.workspace == Workspace::Sdf {
        return Some("Arrow: the depth (in: a pocket) · Ctrl + E: again from its end · Esc or a click: done".into());
    }
    if st.workspace == Workspace::Sdf && st.sdf_profile.is_some() {
        let n = st.sdf_profile.as_ref().map(|d| d.pts.len()).unwrap_or(0);
        return Some(if n == 0 {
            "Click: the first point (on an SDF object's face, or the plane facing the view) · Esc: stop".to_string()
        } else {
            "Click: a point · Shift: 45° · First point, Enter or right click: close · Shift + click a point: curve / sharp · Drag a point: move it · Ctrl + drag a point: fillet · Backspace: last point off · Esc: drop it".to_string()
        });
    }
    if st.workspace == Workspace::Sdf && st.sdf_draw.is_some() {
        return Some("Press on the scan at the shape's middle, drag out: its size · A click: its usual size · Add stands on the scan, Carve / Intersect sit across it · Esc, right click or the same key: stop".into());
    }
    if st.sdf_parts_mode() && st.tool == Tool::Select && st.sdf_cyl().is_some() {
        return Some(match st.sel_mode {
            SelMode::Face => "Click the Cylinder's Top, Bottom or Side · Cap's arrow: move it (the other stays) · Cap's square: scale it (a cone) · Side's arrow: the radius · Shift: toggle · 2: rims · 4: whole shapes".to_string(),
            SelMode::Edge => "Drag on a rim: its Bevel at once · Click: pick it · Dot: drag in · Ctrl while dragging: Chamfer · Shift: both · 3: faces · 4: whole shapes".to_string(),
            _ => "A Cylinder has no corners · 2: its rims · 3: its faces · 4: whole shapes".to_string(),
        });
    }
    if st.sdf_parts_mode() && st.tool == Tool::Select && st.sdf_pts().is_some() {
        let profile = st.sdf_pts().map(|x| x.2.kind == forme_core::PrimKind::Profile).unwrap_or(false);
        let combos = "Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Rectangle: several";
        return Some(match (profile, st.sel_mode) {
            (true, SelMode::Vertex) => format!("Click a point of the Profile · Drag it: move it in its plane · Ctrl + drag: round its corner · Arrows: X / Y of its plane · {combos} · its window: Sharp / Fillet / Chamfer / Curve, Add point · 4: whole shapes"),
            (true, _) => "A Profile is worked on by its points · 1: its points · 4: whole shapes".to_string(),
            (false, SelMode::Vertex) => format!("Click a corner of the Polyhedron · Drag it, or its arrows: move it (a point that would sink inside is refused) · {combos} · its window: Cut corner, Delete point · 2: edges · 3: faces · 4: whole shapes"),
            (false, SelMode::Edge) => format!("Click an edge · Drag it, or its arrows: move its two points · {combos} · its window: Chamfer edge · 1: corners · 3: faces · 4: whole shapes"),
            (false, _) => format!("Click a face · Arrow: push it along its normal · Square: scale it · {combos} · 1: corners · 2: edges · 4: whole shapes"),
        });
    }
    if st.sdf_parts_mode() && st.tool == Tool::Select {
        let combos = "Shift: toggle · Ctrl: take away · Ctrl + Shift: add · Ctrl + 2 3 4 or Ctrl + click a mode: convert · Right button: modes · Shift + right: tools";
        return Some(match st.sel_mode {
            SelMode::Face => format!("Click a Cube's face (or a region between its loops) · Arrow: move them along the Cube's axis · Square: scale them · Ctrl + E: extrude · K: Knife loops · {combos} · 1: corners · 2: edges · 4: whole shapes"),
            SelMode::Vertex => format!("Click a Cube's corner · Arrows: move its three faces · {combos} · 2: edges · 3: faces · 4: whole shapes"),
            _ => format!("Drag on an edge: its Bevel at once · Click: pick it · Dot: drag in · Ctrl while dragging: Chamfer · {combos} · 1: corners · 3: faces · 4: whole shapes"),
        });
    }
    if st.workspace == Workspace::Sdf && st.tool == Tool::Select {
        let n = st.sdf_all().len();
        return Some(if n > 1 {
            format!("{n} shapes · W E R: move, turn, size them about their middle · Shift + click: one more or one less · Ctrl + click: one less · Rectangle: its shapes · A X I: Add, Carve, Intersect on all · [ ]: their blend · Ctrl + D: copies · Del: delete them")
        } else if st.sdf_comp() {
            "Click: another shape · Shift / Ctrl + click or a rectangle: several · W E R: move, turn, size the shape · A X I: Add, Carve, Intersect · [ ]: blend · B C O P T H: a shape more · L: a profile · Ctrl + D: copy · Del: delete".into()
        } else {
            (if st.reference.is_some() && st.ref_shown { "B C O P T H: cube, cylinder, sphere, capsule, torus, polyhedron, drawn on the scan · L: a profile · Click an SDF object: its shape under the pointer" } else { "B C O P T H: cube, cylinder, sphere, capsule, torus, polyhedron (a new SDF object, or into the selected one) · L: a profile, drawn then extruded · Click an SDF object: its shape under the pointer" }).into()
        });
    }
    if st.workspace == Workspace::Sculpt && st.tool == Tool::Select && st.drag.is_none() {
        return Some("X C V S G I T P or a brush card: sculpt again · W E R: move, turn, scale the selection · O / B: new clay".into());
    }
    None
}
