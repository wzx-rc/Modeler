//! The interface: the view's gestures and keys (Maya's), the top bar, the
//! outliner with each object's live modifiers, the marking menu, the help
//! box. The islands are Forme's (`crate::widgets`).

use crate::fpoly::state::{fmt, AppState, Gesture, Hover, Last, MarkKind, Marking, Mode, Orient, Press, Prim, Tool, H_FREE};
use egui::{pos2, vec2, Align2, Color32, Event, Key, PointerButton, Pos2, Rect, Sense, Stroke, StrokeKind};
use forme_poly::Op;
use glam::{DVec3, Vec2};
use crate::icons::Icon;
use crate::theme::{self, medium, regular, semibold, DIVIDER, LABEL, PANEL, PANEL_BORDER, TEXT, TEXT2, TEXT_STRONG};
use crate::widgets;

const LEFT_W: f32 = 250.0;

pub fn run(ctx: &egui::Context, st: &mut AppState) {
    st.now = ctx.input(|i| i.time);
    st.refresh();
    let screen = ctx.content_rect();
    st.screen = [screen.width(), screen.height()];
    viewport(ctx, st, screen);
    keys(ctx, st);
    top_bar(ctx, st, screen);
    left_panel(ctx, st);
    help_box(ctx, st, screen);
    modifier_popup(ctx, st);
    array_pop(ctx, st);
    overlay(ctx, st, screen);
    st.refresh();
    if st.toast.as_ref().map(|t| st.now > t.until).unwrap_or(false) {
        st.toast = None;
    }
}

/// Inside the main app's Poly tab (`crate::fpoly::host`): only what is
/// Poly's own (the view's gestures on the Poly objects, their keys, the
/// gizmo, the cut and the vertices drawn over the view, the marking menu).
/// The frame (islands, outliner, help, toast, navigation) is the app's,
/// common to every tab (`crate::scope`).
pub fn run_embedded(ctx: &egui::Context, st: &mut AppState) {
    st.now = ctx.input(|i| i.time);
    st.refresh();
    let screen = ctx.content_rect();
    st.screen = [screen.width(), screen.height()];
    viewport(ctx, st, screen);
    keys(ctx, st);
    array_pop(ctx, st);
    overlay(ctx, st, screen);
    st.refresh();
}

fn v2(p: Pos2) -> Vec2 {
    Vec2::new(p.x, p.y)
}

fn p2(v: Vec2) -> Pos2 {
    pos2(v.x, v.y)
}

// ---- the view's gestures ----------------------------------------------

fn button_index(b: PointerButton) -> Option<u8> {
    match b {
        PointerButton::Primary => Some(0),
        PointerButton::Secondary => Some(1),
        PointerButton::Middle => Some(2),
        _ => None,
    }
}

fn viewport(ctx: &egui::Context, st: &mut AppState, screen: Rect) {
    let resp = egui::Area::new(egui::Id::new("poly-view"))
        .order(egui::Order::Background)
        .fixed_pos(screen.min)
        .show(ctx, |ui| {
            let (_, r) = ui.allocate_exact_size(screen.size(), Sense::click_and_drag());
            r
        })
        .inner;
    let (pos, events, mods, scroll) = ctx.input(|i| (i.pointer.latest_pos(), i.events.clone(), i.modifiers, i.smooth_scroll_delta));
    let over_view = resp.hovered() || resp.dragged() || st.press.is_some();
    if let Some(p) = pos {
        let last = st.pointer;
        st.pointer = v2(p);
        let delta = st.pointer - last;
        if st.press.is_none() {
            if let Tool::Create(_) = st.tool {
                // the primitive follows the pointer over the view, also
                // while its chip is dragged from the panel
                st.hover = Hover::None;
                let over = resp.hovered() || (st.chip_drag && ctx.layer_id_at(p).is_none_or(|l| l.order == egui::Order::Background));
                let (down, let_go) = ctx.input(|i| (i.pointer.primary_down(), i.pointer.primary_released()));
                if over && !mods.alt {
                    st.place_move(st.pointer, mods.ctrl || mods.command);
                } else if !over {
                    st.place_hide();
                }
                if st.chip_drag && let_go {
                    st.chip_drag = false;
                    if over && st.placing.is_some() {
                        st.place_commit();
                    }
                } else if !down {
                    st.chip_drag = false;
                }
            } else if resp.hovered() {
                st.hover_at(st.pointer);
            } else {
                st.hover = Hover::None;
            }
        }
        if let Some(pr) = st.press.clone() {
            moved(st, pr, delta, mods);
        }
    }
    if resp.hovered() && scroll.y.abs() > 0.0 {
        st.camera.zoom((scroll.y * 0.0022).exp());
    }
    st.v_held = ctx.input(|i| i.key_down(Key::V));
    st.wer_held = ctx_keys_held(ctx);
    for e in events {
        if let Event::PointerButton { pos, button, pressed, modifiers } = e {
            let Some(b) = button_index(button) else { continue };
            let p = v2(pos);
            if pressed && st.press.is_none() && resp.hovered() {
                pressed_at(st, b, p, modifiers);
            } else if !pressed && st.press.as_ref().map(|x| x.button == b).unwrap_or(false) {
                released(st, p, modifiers);
            }
        }
    }
    if resp.double_clicked() && st.tool != Tool::Cut && st.mode != Mode::Object && !mods.alt {
        st.double_click(st.pointer);
    }
    let _ = over_view;
}

fn pressed_at(st: &mut AppState, b: u8, p: Vec2, m: egui::Modifiers) {
    let mut gesture = Gesture::None;
    // an open Array's grips (Plasticity's): the left or the middle button
    let grip = if !m.alt && (b == 0 || b == 2) && !st.raycast && st.tool != Tool::Cut { st.array_grip_at(p) } else { None };
    if m.alt {
        gesture = Gesture::Nav;
    } else {
        match b {
            0 if matches!(st.tool, Tool::Create(_)) => {
                st.place_move(p, m.ctrl || m.command);
                gesture = Gesture::Place;
            }
            1 if matches!(st.tool, Tool::Create(_)) => st.place_cancel(),
            // Maya: W, E or R held and a left click, the manipulator's frame
            0 if st.wer_held => {
                st.marking = Some(Marking { at: p, opened: st.now, kind: MarkKind::Orient, over: None });
                gesture = Gesture::Marking;
            }
            0 if st.weld => {
                gesture = if st.begin_weld(p) { Gesture::Weld } else { Gesture::Pending };
            }
            // Tab held (Softimage's Raycast): the press takes what is under
            // the pointer and the drag goes on painting, over the gizmo too
            0 if st.raycast && st.tool != Tool::Cut => {
                st.begin_paint(p, m.shift, m.ctrl || m.command);
                gesture = Gesture::Paint;
            }
            0 | 2 if grip.is_some_and(|g| st.begin_array_grip(g, p)) => {
                gesture = Gesture::Gizmo;
            }
            0 => {
                if st.tool != Tool::Cut {
                    if st.extrude_dot_at(p) && st.begin_offset(p) {
                        // the extrusion's inset dot (Forme NURBS's): its offset
                        gesture = Gesture::Gizmo;
                    } else if st.extrude_arrow_at(p) && st.begin_arrow(p) {
                        // the extrusion's arrow (Forme NURBS's): its depth
                        gesture = Gesture::Gizmo;
                    } else if let Some(ax) = st.gizmo_handle_at(p) {
                        // Maya: the handle pressed stays picked (the middle
                        // button then drags it from anywhere)
                        st.gizmo_pick = Some(ax);
                        // Maya: Shift + drag on the move gizmo extrudes what
                        // is picked (faces, border edges) and moves the copy
                        if m.shift && st.tool == Tool::Move && st.begin_smart_extrude(ax, p) {
                            // along the faces' normal on a closed part: 3ds
                            // Max's Smart Extrude (in cuts, out adds)
                            gesture = Gesture::Extrude;
                        } else if m.shift && st.tool == Tool::Move && matches!(st.mode, Mode::Face | Mode::Edge) && st.begin_gizmo_extrude(ax, p) {
                            gesture = Gesture::Gizmo;
                        } else {
                            st.begin_gizmo(ax, p);
                            gesture = Gesture::Gizmo;
                        }
                    } else if m.shift && ((st.mode == Mode::Face && picked_face_under(st, p)) || (st.mode == Mode::Edge && picked_edge_under(st, p))) && st.begin_shift_extrude(p) {
                        gesture = Gesture::Extrude;
                    } else {
                        gesture = Gesture::Pending;
                    }
                } else {
                    gesture = Gesture::Pending;
                }
            }
            1 => {
                // Maya: the right button alone the components (on the
                // object under it), Shift the tools, Ctrl the conversions
                let kind = if m.shift { MarkKind::Tools } else if m.ctrl || m.command { MarkKind::Convert } else { MarkKind::Select };
                st.marking = Some(Marking { at: p, opened: st.now, kind, over: st.object_under(p) });
                gesture = Gesture::Marking;
            }
            2 => {
                // the middle button on a handle takes that axis, as the
                // left one does (it stays picked for the next middle drags)
                let on_handle = if m.shift || st.tool == Tool::Cut { None } else { st.gizmo_handle_at(p).filter(|&a| handle_fits(st.tool, a)) };
                if let Some(ax) = on_handle {
                    st.gizmo_pick = Some(ax);
                    st.begin_gizmo(ax, p);
                    gesture = Gesture::Gizmo;
                } else if st.extrude_arrow_at(p) && !m.shift && st.begin_arrow(p) {
                    gesture = Gesture::Gizmo;
                // Maya's Slide: Shift + middle drag on picked edges or points
                } else if m.shift && st.slide_ready() {
                    st.begin_slide_drag(p);
                    gesture = Gesture::Mid;
                } else if st.begin_mid_edit(p, m.shift) {
                    gesture = Gesture::Mid;
                } else if let Some(ax) = st.gizmo_pick.filter(|&a| st.pivot().is_some() && handle_fits(st.tool, a)) {
                    // Maya: the middle button drags the handle picked last,
                    // from anywhere in the view
                    st.begin_gizmo(ax, p);
                    gesture = Gesture::Gizmo;
                } else if st.tool == Tool::Move && st.pivot().is_some() {
                    // Maya: the middle button drags the gizmo's free move
                    st.begin_gizmo(H_FREE, p);
                    gesture = Gesture::Gizmo;
                } else {
                    // nothing of its own to do: it pans, as in Forme
                    gesture = Gesture::Nav;
                }
            }
            _ => {}
        }
    }
    st.press = Some(Press { button: b, at: p, shift: m.shift, ctrl: m.ctrl || m.command, alt: m.alt, moved: false, gesture });
}

/// W, E or R held down (Maya: with a left click, the frame's menu).
fn ctx_keys_held(ctx: &egui::Context) -> bool {
    ctx.input(|i| (i.key_down(Key::W) || i.key_down(Key::E) || i.key_down(Key::R)) && !i.modifiers.ctrl && !i.modifiers.command && !i.modifiers.alt)
}

/// A handle that belongs to this tool's manipulator.
fn handle_fits(tool: Tool, h: usize) -> bool {
    use crate::gizmo::Part;
    match (tool, crate::fpoly::state::part_of(h)) {
        (Tool::Move, Some(Part::Axis(_) | Part::Plane(_) | Part::Free)) => true,
        (Tool::Rotate, Some(Part::Rot(_))) => true,
        (Tool::Scale, Some(Part::Side(..) | Part::ScaleAll)) => true,
        _ => false,
    }
}

fn picked_face_under(st: &AppState, p: Vec2) -> bool {
    match st.pick(p) {
        Hover::Face(o, f) => st.mesh_of(o).and_then(|m| m.faces.get(f)).map(|x| st.sel_faces.contains(&x.id)).unwrap_or(false),
        _ => false,
    }
}

/// A picked edge under the pointer (Shift + drag: the quick edge extrude).
fn picked_edge_under(st: &AppState, p: Vec2) -> bool {
    match st.pick(p) {
        Hover::Edge(_, a, b, _) => st.sel_edges.iter().any(|&(x, y)| forme_poly::mesh::ekey(x, y) == forme_poly::mesh::ekey(a, b)),
        _ => false,
    }
}

fn moved(st: &mut AppState, pr: Press, delta: Vec2, mods: egui::Modifiers) {
    let p = st.pointer;
    let far = (p - pr.at).length() > 4.0;
    if far && !pr.moved {
        if let Some(x) = &mut st.press {
            x.moved = true;
            if x.gesture == Gesture::Pending && x.button == 0 {
                x.gesture = if st.tool == Tool::Cut { Gesture::None } else { Gesture::Marquee };
            }
        }
    }
    match pr.gesture {
        Gesture::Nav => match pr.button {
            // Forme's own: the camera scales the pointer's travel itself
            // (scaled a second time here, the orbit was 125 times too slow)
            0 => st.camera.orbit(delta.x, delta.y),
            2 => {
                let h = st.screen[1];
                st.camera.pan(delta.x, delta.y, h)
            }
            _ => st.camera.zoom(((delta.x + delta.y) * 0.004).exp()),
        },
        Gesture::Gizmo => {
            // embedded: the app's Snap on snaps without Ctrl, Ctrl frees it
            let snap = if st.embedded { st.snap_default != pr.ctrl } else { pr.ctrl };
            if st.drag_is_arrow() {
                st.update_arrow(p, snap)
            } else if st.drag_is_array() {
                st.update_array_grip(p, snap)
            } else if st.drag_is_offset() {
                st.update_offset(p, snap)
            } else {
                st.update_gizmo(p, snap)
            }
        }
        Gesture::Extrude => st.update_shift_extrude(p, pr.ctrl),
        Gesture::Mid => st.update_mid_edit(p, mods.shift),
        Gesture::Place => st.place_move(p, mods.ctrl || mods.command),
        Gesture::Weld => st.hover_at(p),
        _ => {}
    }
    if st.paint.is_some() {
        st.update_paint(p);
    }
}

fn released(st: &mut AppState, p: Vec2, m: egui::Modifiers) {
    let Some(pr) = st.press.take() else { return };
    let (shift, ctrl) = (m.shift || pr.shift, m.ctrl || m.command || pr.ctrl);
    match pr.gesture {
        Gesture::Pending => {
            if st.tool == Tool::Cut {
                st.cut_click(p, shift, ctrl);
                st.hover_at(p);
            } else {
                st.click(p, shift, ctrl);
            }
        }
        Gesture::Marquee => st.marquee(pr.at, p, shift, ctrl),
        Gesture::Paint => {
            st.update_paint(p);
            st.end_paint();
        }
        Gesture::Gizmo | Gesture::Extrude | Gesture::Mid => st.end_drag(),
        Gesture::Place => st.place_commit(),
        Gesture::Weld => st.finish_weld(p),
        Gesture::Marking => {
            if let Some(mk) = st.marking.take() {
                if let Some(item) = marking_item(mk.kind, st.mode, mk.at, p) {
                    run_item(st, item, mk.over);
                }
            }
        }
        _ => {}
    }
    st.marking = None;
}

// ---- keys ----------------------------------------------------------------

fn keys(ctx: &egui::Context, st: &mut AppState) {
    // Tab held: Softimage's Raycast (XSI's supra mode, Maya's Tab), let go:
    // the rectangle again; egui's focus moving to a widget undone, unless
    // a text field is being typed in
    let typing = ctx.text_edit_focused();
    if !typing && ctx.input(|i| i.key_pressed(Key::Tab)) {
        ctx.memory_mut(|m| {
            m.move_focus(egui::FocusDirection::None);
            if let Some(id) = m.focused() {
                m.surrender_focus(id);
            }
        });
    }
    let held = !typing && ctx.input(|i| i.key_down(Key::Tab));
    st.set_raycast(held);
    if ctx.egui_wants_keyboard_input() {
        return;
    }
    let events = ctx.input(|i| i.events.clone());
    for e in events {
        let Event::Key { key, physical_key, pressed: true, modifiers: m, repeat: false } = e else { continue };
        // letters by what the key types (AZERTY's Z, Q, W, A are not where
        // QWERTY's are: read by place, Ctrl + Z was Move and Q framed
        // all); the number row by its place (AZERTY types & é " ' there)
        let k = match physical_key {
            Some(d @ (Key::Num1 | Key::Num2 | Key::Num3 | Key::Num4 | Key::Backtick)) => d,
            _ => key,
        };
        let ctrl = m.ctrl || m.command;
        // embedded: the app's number row, the same as here since 5 Dec.
        // (1 Vertex, 2 Edge, 3 Face, 4 or ² Object); Ctrl + 1 Isolate,
        // Ctrl + 2 to 4 convert, as in every tab
        let k = if st.embedded && ctrl {
            if k == Key::Num1 {
                st.toggle_isolate();
                continue;
            }
            match k {
                Key::Num2 => Key::F10,
                Key::Num3 => Key::F11,
                Key::Num4 | Key::Backtick => Key::F8,
                o => o,
            }
        } else {
            k
        };
        crate::fpoly::journal::note(format!("key {k:?}{}{}{}", if ctrl { " ctrl" } else { "" }, if m.shift { " shift" } else { "" }, if m.alt { " alt" } else { "" }));
        match (k, ctrl, m.shift) {
            (Key::Num1, false, _) | (Key::F9, false, _) => st.set_mode(Mode::Vertex),
            (Key::Num2, false, _) | (Key::F10, false, _) => st.set_mode(Mode::Edge),
            (Key::Num3, false, _) | (Key::F11, false, _) => st.set_mode(Mode::Face),
            (Key::Num4, false, _) | (Key::Backtick, false, _) | (Key::F8, false, _) => {
                st.set_mode(Mode::Object);
                st.tool = if st.tool == Tool::Cut { Tool::Select } else { st.tool };
            }
            (Key::F8, true, _) => st.convert_to(Mode::Object),
            (Key::F9, true, _) => st.convert_to(Mode::Vertex),
            (Key::F10, true, _) => st.convert_to(Mode::Edge),
            (Key::F11, true, _) => st.convert_to(Mode::Face),
            (Key::Q, false, _) => set_tool(st, Tool::Select),
            (Key::W, false, _) => set_tool(st, Tool::Move),
            (Key::E, false, _) => set_tool(st, Tool::Rotate),
            (Key::R, false, _) => set_tool(st, Tool::Scale),
            (Key::H, false, false) => st.select_hard(m.ctrl),
            (Key::H, false, true) => st.select_seams(None, m.ctrl),
            (Key::Period, false, _) => st.grow_edges(true),
            (Key::Comma, false, _) => st.grow_edges(false),
            // Maya's keys (Romain, 5 Dec.): Shift + B Bridge, Shift + M
            // Merge, Shift + C Connect, Shift + A Fill Hole, Ctrl + B Bevel
            (Key::B, false, true) => st.bridge(),
            (Key::B, _, _) => st.bevel(),
            (Key::M, false, _) if m.alt => st.mirror(),
            (Key::M, false, _) => st.merge(),
            (Key::C, false, _) if m.alt => st.circularize(),
            (Key::C, false, true) => st.connect(),
            (Key::A, false, true) => st.fill_hole(),
            (Key::I, true, _) => st.toggle_isolate(),
            (Key::I, false, _) => st.inset(),
            (Key::E, true, _) => st.extrude(),
            // the Knife on K or S, as in the Forme tab
            // Solidify (Alt + S, as the Forme tab's Shell)
            (Key::S, false, _) if m.alt => st.solidify(),
            (Key::K, false, _) | (Key::S, false, false) => st.start_cut(),
            (Key::C, false, _) => st.toggle_chamfer(),
            (Key::Z, true, false) => st.undo(),
            (Key::Z, true, true) | (Key::Y, true, _) => st.redo(),
            // Array (Ctrl + Shift + D, as the Forme tab's)
            (Key::D, true, true) => st.array(),
            (Key::D, true, _) => st.duplicate(),
            (Key::Backspace, _, _) if st.tool == Tool::Cut && st.cut.is_some() => {
                st.cut_back();
            }
            (Key::Delete, _, _) | (Key::Backspace, _, _) => st.delete(),
            (Key::F, false, _) => st.frame_selection(),
            (Key::A, false, _) => st.frame_all(),
            (Key::X, false, _) if m.alt => st.xray = !st.xray,
            (Key::Enter, _, _) | (Key::Escape, _, _) => {
                st.commit();
                if matches!(st.tool, Tool::Create(_)) {
                    st.place_cancel();
                } else if st.tool == Tool::Cut {
                    st.end_cut();
                    st.tool = Tool::Select;
                } else if st.weld {
                    st.end_weld();
                } else if k == Key::Escape {
                    st.marking = None;
                }
            }
            (Key::U, true, _) => st.boolean(Op::Union),
            (Key::S, true, true) => st.boolean(Op::Sub),
            _ => {}
        }
    }
}

pub fn set_tool(st: &mut AppState, t: Tool) {
    // Q W E R also end the operation still open (a bevel's middle drag)
    st.commit();
    st.place_cancel();
    st.end_cut();
    st.end_weld();
    st.tool = t;
}

// ---- the marking menu (Maya's) ------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq)]
enum Item {
    Vertex,
    Edge,
    Face,
    Object,
    ToVertex,
    ToEdge,
    ToFace,
    ToObject,
    EdgeLoop,
    Grow,
    Shrink,
    Cut,
    Bevel,
    Union,
    Sub,
    Extrude,
    Inset,
    Bridge,
    Connect,
    FillHole,
    Merge,
    TargetWeld,
    Slide,
    Circularize,
    Solidify,
    Array,
    OrientWorld,
    OrientObject,
    OrientComponent,
}

type Slot = Option<(Item, &'static str)>;

/// N, NE, E, SE, S, SW, W, NW, as Maya's three marking menus. The right
/// button alone: the components (Edge up, Face down, Vertex left, Object
/// Mode up right). Shift: the tools of the mode. Ctrl: the conversions.
fn items(kind: MarkKind, mode: Mode) -> [Slot; 8] {
    use Item::*;
    match kind {
        MarkKind::Select => [Some((Edge, "Edge")), Some((Object, "Object Mode")), None, None, Some((Face, "Face")), None, Some((Vertex, "Vertex")), None],
        MarkKind::Orient => [Some((OrientWorld, "World")), None, Some((OrientObject, "Object")), None, Some((OrientComponent, "Component")), None, None, None],
        MarkKind::Convert => [
            Some((ToEdge, "To Edges")),
            Some((ToObject, "To Object")),
            if mode == Mode::Edge { Some((EdgeLoop, "To Edge Loop")) } else { None },
            if mode == Mode::Edge { Some((Grow, "Grow")) } else { None },
            Some((ToFace, "To Faces")),
            if mode == Mode::Edge { Some((Shrink, "Shrink")) } else { None },
            Some((ToVertex, "To Vertices")),
            None,
        ],
        MarkKind::Tools => match mode {
            Mode::Object => [Some((Cut, "Multi-Cut")), Some((Solidify, "Solidify")), Some((Bevel, "Bevel")), Some((Array, "Array")), Some((Sub, "Boolean Sub")), None, Some((Union, "Boolean Union")), None],
            Mode::Edge => [Some((Connect, "Connect")), Some((Cut, "Multi-Cut")), Some((Bevel, "Bevel")), Some((FillHole, "Fill Hole")), Some((Bridge, "Bridge")), Some((Merge, "Merge")), Some((Extrude, "Extrude")), Some((TargetWeld, "Target Weld"))],
            Mode::Face => [Some((Extrude, "Extrude")), Some((Cut, "Multi-Cut")), Some((Inset, "Inset")), Some((Bevel, "Bevel")), Some((Bridge, "Bridge")), Some((Circularize, "Circularize")), Some((Connect, "Connect")), Some((Solidify, "Solidify"))],
            Mode::Vertex => [Some((Connect, "Connect")), Some((Cut, "Multi-Cut")), Some((Merge, "Merge")), Some((Slide, "Slide")), Some((TargetWeld, "Target Weld")), Some((Circularize, "Circularize")), Some((FillHole, "Fill Hole")), None],
        },
    }
}

/// Maya's list under a full marking menu (its eight places taken): Shift +
/// right in Edge mode, Slide and Circularize.
fn more(kind: MarkKind, mode: Mode) -> &'static [(Item, &'static str)] {
    match (kind, mode) {
        (MarkKind::Tools, Mode::Edge) => &[(Item::Slide, "Slide"), (Item::Circularize, "Circularize")],
        _ => &[],
    }
}

/// Where the list's rows lie, under the south item.
fn more_rects(at: Vec2, n: usize) -> Vec<Rect> {
    (0..n).map(|i| Rect::from_min_size(pos2(at.x - 70.0, at.y + 104.0 + i as f32 * 28.0), vec2(140.0, 26.0))).collect()
}

fn marking_item(kind: MarkKind, mode: Mode, at: Vec2, p: Vec2) -> Option<Item> {
    let list = more(kind, mode);
    if let Some(i) = more_rects(at, list.len()).iter().position(|r| r.contains(pos2(p.x, p.y))) {
        return Some(list[i].0);
    }
    let d = p - at;
    if d.length() < 22.0 {
        return None;
    }
    items(kind, mode)[octant(d)].map(|x| x.0)
}

fn octant(d: Vec2) -> usize {
    // 0 = up, clockwise
    let a = d.x.atan2(-d.y);
    (((a / std::f32::consts::FRAC_PI_4).round() as i32).rem_euclid(8)) as usize
}

fn run_item(st: &mut AppState, item: Item, over: Option<u32>) {
    match item {
        Item::Vertex => st.mode_on(Mode::Vertex, over),
        Item::Edge => st.mode_on(Mode::Edge, over),
        Item::Face => st.mode_on(Mode::Face, over),
        Item::Object => {
            st.set_mode(Mode::Object);
            st.end_cut();
            st.tool = Tool::Select;
        }
        Item::ToVertex => st.convert_to(Mode::Vertex),
        Item::ToEdge => st.convert_to(Mode::Edge),
        Item::ToFace => st.convert_to(Mode::Face),
        Item::ToObject => {
            st.convert_to(Mode::Object);
            st.end_cut();
        }
        Item::EdgeLoop => st.loops_of_picked(),
        Item::Grow => st.grow_edges(true),
        Item::Shrink => st.grow_edges(false),
        Item::Cut => st.start_cut(),
        Item::Bevel => st.bevel(),
        Item::Union => st.boolean(Op::Union),
        Item::Sub => st.boolean(Op::Sub),
        Item::Extrude => st.extrude(),
        Item::Inset => st.inset(),
        Item::Bridge => st.bridge(),
        Item::Connect => st.connect(),
        Item::FillHole => st.fill_hole(),
        Item::Merge => st.merge(),
        Item::TargetWeld => st.start_weld(),
        Item::Slide => {
            st.slide(None);
        }
        Item::Circularize => st.circularize(),
        Item::Solidify => st.solidify(),
        Item::Array => st.array(),
        Item::OrientWorld => set_orient(st, Orient::World),
        Item::OrientObject => set_orient(st, Orient::Object),
        Item::OrientComponent => set_orient(st, Orient::Component),
    }
}

fn orient_item(o: Orient) -> Item {
    match o {
        Orient::World => Item::OrientWorld,
        Orient::Object => Item::OrientObject,
        Orient::Component => Item::OrientComponent,
    }
}

fn set_orient(st: &mut AppState, o: Orient) {
    st.orient = o;
    st.toast(format!("Axis orientation: {}", o.name()), false);
}

fn marking_menu(ui: &egui::Painter, st: &AppState) {
    let Some(mk) = &st.marking else { return };
    let c = p2(mk.at);
    let sel = marking_item(mk.kind, st.mode, mk.at, st.pointer);
    ui.circle_filled(c, 5.0, PANEL());
    ui.circle_stroke(c, 5.0, Stroke::new(1.0, PANEL_BORDER()));
    ui.line_segment([c, p2(st.pointer)], Stroke::new(1.5, theme::tint(theme::accent(), 0.7)));
    for (k, slot) in items(mk.kind, st.mode).iter().enumerate() {
        let Some((item, label)) = slot else { continue };
        let a = k as f32 * std::f32::consts::FRAC_PI_4;
        let dir = vec2(a.sin(), -a.cos());
        // as Maya's: each label leans away from the centre from its
        // point (right of it on the right side, above it at the top…),
        // so a corner's label never runs into its neighbours'
        let r = if k % 2 == 0 { 64.0 } else { 74.0 };
        let at = c + dir * r;
        let on = sel == Some(*item) || (mk.kind == MarkKind::Orient && sel.is_none() && orient_item(st.orient) == *item);
        let g = ui.layout_no_wrap(label.to_string(), medium(13.0), if on { theme::accent_text() } else { TEXT_STRONG() });
        let size = g.size() + vec2(22.0, 12.0);
        let lean = vec2(if dir.x > 0.3 { 0.5 } else if dir.x < -0.3 { -0.5 } else { 0.0 }, if dir.y < -0.9 { -0.5 } else if dir.y > 0.9 { 0.5 } else { 0.0 });
        let rect = Rect::from_center_size(at + lean * size, size);
        ui.rect(rect, 8.0, if on { theme::accent_bg() } else { PANEL() }, Stroke::new(1.0, if on { theme::accent_border() } else { PANEL_BORDER() }), StrokeKind::Inside);
        ui.galley(rect.center() - g.size() / 2.0, g, TEXT_STRONG());
    }
    // Maya's list under it
    let list = more(mk.kind, st.mode);
    for ((item, label), rect) in list.iter().zip(more_rects(mk.at, list.len())) {
        let on = sel == Some(*item);
        ui.rect(rect, 6.0, if on { theme::accent_bg() } else { PANEL() }, Stroke::new(1.0, if on { theme::accent_border() } else { PANEL_BORDER() }), StrokeKind::Inside);
        ui.text(rect.left_center() + vec2(12.0, 0.0), Align2::LEFT_CENTER, *label, medium(13.0), if on { theme::accent_text() } else { TEXT_STRONG() });
    }
}

// ---- islands -------------------------------------------------------------

fn top_bar(ctx: &egui::Context, st: &mut AppState, screen: Rect) {
    egui::Area::new(egui::Id::new("poly-top")).order(egui::Order::Foreground).anchor(Align2::CENTER_TOP, vec2(0.0, st.top)).show(ctx, |ui| {
        let _ = screen;
        widgets::island().show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 4.0;
                for (m, icon, tip) in [(Mode::Object, Icon::ModeObject, "Object (4, F8)"), (Mode::Vertex, Icon::ModeVertex, "Vertex (1, F9)"), (Mode::Edge, Icon::ModeEdge, "Edge (2, F10)"), (Mode::Face, Icon::ModeFace, "Face (3, F11)")] {
                    let r = widgets::icon_btn(ui, icon, st.mode == m, &format!("{tip} · Shift + click: convert what is picked"), 28.0);
                    if r.clicked() && ui.input(|i| i.modifiers.shift) {
                        st.convert_to(m);
                    } else if r.clicked() {
                        st.set_mode(m);
                        if m == Mode::Object {
                            st.end_cut();
                            if st.tool == Tool::Cut {
                                st.tool = Tool::Select;
                            }
                        }
                    }
                }
                widgets::island_sep(ui);
                for (t, icon, tip) in [
                    (Tool::Select, Icon::Select, "Select (Q)"),
                    (Tool::Move, Icon::Move, "Move (W): arrows, plane squares, the centre free"),
                    (Tool::Rotate, Icon::Rotate, "Rotate (E): free, Ctrl 15° steps"),
                    (Tool::Scale, Icon::Scale, "Scale (R): a cube per axis, the middle one all three"),
                    (Tool::Cut, Icon::PolyCut, "Multi-Cut (S or K) · Ctrl + click: an edge loop"),
                ] {
                    if widgets::icon_btn(ui, icon, st.tool == t, tip, 28.0).clicked() {
                        if t == Tool::Cut {
                            st.place_cancel();
                            st.start_cut();
                        } else {
                            set_tool(st, t);
                        }
                    }
                }
                widgets::island_sep(ui);
                for (op, icon, tip) in [(Op::Union, Icon::BoolUnion, "Union: the first object picked with the others (Ctrl + U)"), (Op::Sub, Icon::BoolSubtract, "Sub: the others cut out of the first (Ctrl + Shift + S)"), (Op::Intersect, Icon::BoolIntersect, "Intersect: what they share")] {
                    if widgets::icon_btn(ui, icon, false, tip, 28.0).clicked() {
                        st.boolean(op);
                    }
                }
                widgets::island_sep(ui);
                if widgets::icon_btn(ui, Icon::PolyBevel, matches!(st.last, Some(Last::Bevel { .. })), "Bevel (B) · middle drag: its width · Shift + middle drag: its segments · C: chamfer", 28.0).clicked() {
                    st.bevel();
                }
                if widgets::icon_btn(ui, Icon::Inset, matches!(st.last, Some(Last::Inset { .. })), "Inset (I)", 28.0).clicked() {
                    st.inset();
                }
                if widgets::icon_btn(ui, Icon::Extrude, matches!(st.last, Some(Last::Extrude { .. } | Last::EdgeExtrude { .. })), "Extrude (Ctrl + E): faces, or border edges · Shift + drag a face, a border edge or the move gizmo · in: it cuts", 28.0).clicked() {
                    st.extrude();
                }
                if widgets::icon_btn(ui, Icon::EdgePoint, matches!(st.last, Some(Last::Connect { .. })), "Connect (Shift + C): an edge ring's middles joined, a face's edges crossed, two points of a face joined · middle drag: its segments", 28.0).clicked() {
                    st.connect();
                }
                if widgets::icon_btn(ui, Icon::EdgeLoop, matches!(st.last, Some(Last::Bridge { .. })), "Bridge (Shift + B): two faces or two groups of faces, or two runs of border edges · middle drag: divisions", 28.0).clicked() {
                    st.bridge();
                }
                if widgets::icon_btn(ui, Icon::ModeVertex, matches!(st.last, Some(Last::Merge { .. })), "Merge (Shift + M): the picked points made one; edges, faces: each piece · middle drag: the threshold", 28.0).clicked() {
                    st.merge();
                }
                if widgets::icon_btn(ui, Icon::ModeFace, false, "Fill Hole (Shift + A): the open border closed by one face", 28.0).clicked() {
                    st.fill_hole();
                }
                if widgets::icon_btn(ui, Icon::PolySlide, matches!(st.last, Some(Last::Slide { .. })), "Slide (Maya's): picked edges across their faces, picked points along their edges · Shift + middle drag: it follows the pointer", 28.0).clicked() {
                    st.slide(None);
                }
                if widgets::icon_btn(ui, Icon::Circularize, matches!(st.last, Some(Last::Circularize { .. })), "Circularize (Alt + C): a loop of edges, the faces' border or the points put on a circle · middle drag: its radius", 28.0).clicked() {
                    st.circularize();
                }
                if widgets::icon_btn(ui, Icon::Shell, matches!(st.last, Some(Last::Solidify { .. })), "Solidify (Alt + S): the surface given a thickness · middle drag: the thickness", 28.0).clicked() {
                    st.solidify();
                }
                if widgets::icon_btn(ui, Icon::Array, matches!(st.last, Some(Last::Array { .. })), "Array (Ctrl + Shift + D): the object repeated along an axis or round it, live · middle drag: the count", 28.0).clicked() {
                    st.array();
                }
                widgets::island_sep(ui);
                sym_controls(ui, st);
                widgets::island_sep(ui);
                if widgets::icon_btn(ui, Icon::Undo, false, "Undo (Ctrl + Z)", 28.0).clicked() {
                    st.undo();
                }
                if widgets::icon_btn(ui, Icon::Redo, false, "Redo (Ctrl + Y)", 28.0).clicked() {
                    st.redo();
                }
                if widgets::icon_btn(ui, Icon::Xray, st.xray, "X-ray (Alt + X)", 28.0).clicked() {
                    st.xray = !st.xray;
                }
            });
        });
    });
}

/// The live symmetry (Maya's): Off, X, Y, Z, and World / Object (the
/// plane through the world's origin or the object's middle). Drawn in the
/// app's centre island (Poly tab) and in the standalone top bar.
pub fn sym_controls(ui: &mut egui::Ui, st: &mut AppState) {
    use crate::fpoly::sym::{SymSpace, Symmetry};
    let small = |ui: &mut egui::Ui, t: &str| {
        let g = ui.painter().layout_no_wrap(t.to_string(), theme::mono(10.0), TEXT2());
        let (r, _) = ui.allocate_exact_size(vec2(g.size().x + 2.0, 28.0), Sense::hover());
        ui.painter().galley(pos2(r.min.x, r.center().y - g.size().y * 0.5), g, TEXT2());
    };
    small(ui, "SYM");
    let cur = st.symmetry.map(|s| s.axis as i32).unwrap_or(-1);
    let items: [(i32, &str, &str); 4] = [(-1, "OFF", ""), (0, "X", ""), (1, "Y", ""), (2, "Z", "")];
    if let Some(a) = widgets::seg_inline_tinted(ui, "poly-sym", &items, cur, &[TEXT2(), theme::AXIS_X, theme::AXIS_Y, theme::AXIS_Z]) {
        let s = (a >= 0).then(|| Symmetry { axis: a as usize, space: st.sym_space });
        st.set_symmetry(s);
    }
    if st.symmetry.is_some() {
        let items = [(SymSpace::World, "WORLD", ""), (SymSpace::Object, "OBJECT", "")];
        if let Some(sp) = widgets::seg_inline(ui, "poly-sym-space", &items, st.sym_space) {
            st.sym_space = sp;
            let axis = st.symmetry.map(|s| s.axis).unwrap_or(0);
            st.set_symmetry(Some(Symmetry { axis, space: sp }));
        }
    }
}

fn left_panel(ctx: &egui::Context, st: &mut AppState) {
    egui::Area::new(egui::Id::new("poly-left")).order(egui::Order::Foreground).fixed_pos(pos2(12.0, st.top)).show(ctx, |ui| {
        widgets::island().show(ui, |ui| {
            ui.set_width(LEFT_W);
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new("FORME").font(semibold(15.0)).color(TEXT_STRONG()));
                ui.label(egui::RichText::new("POLY").font(semibold(15.0)).color(theme::accent()));
            });
            ui.add_space(4.0);
            widgets::section(ui, "Create");
            ui.horizontal_wrapped(|ui| {
                ui.spacing_mut().item_spacing = vec2(4.0, 4.0);
                for (k, icon) in [(Prim::Cube, Icon::Cube), (Prim::Cylinder, Icon::Cylinder), (Prim::Sphere, Icon::Sphere), (Prim::Plane, Icon::PolyPlane)] {
                    let r = widgets::chip(ui, Some(icon), k.name(), st.tool == Tool::Create(k), "Click, then place it on a face or the ground · Drag it onto the view · Double-click: at the world's centre");
                    if r.double_clicked() {
                        st.create_at_origin(k);
                    } else if r.is_pointer_button_down_on() && ui.input(|i| i.pointer.primary_pressed()) {
                        st.arm_create(k);
                        st.chip_drag = true;
                    }
                }
            });
            ui.add_space(4.0);
            widgets::section(ui, "Objects");
            outliner(ui, st);
            if st.last_open() && !matches!(st.last, Some(Last::Bevel { .. } | Last::Array { .. })) {
                last_card(ui, st);
            }
            if st.mode == Mode::Edge {
                select_edges(ui, st);
            }
            if let Some(obj) = st.sel_objs.first().copied().or(st.active) {
                modifiers(ui, st, obj);
            }
        });
    });
}

/// Edge mode: the selection tools for what the booleans made.
pub fn select_edges(ui: &mut egui::Ui, st: &mut AppState) {
    ui.add_space(4.0);
    widgets::section(ui, "Select edges");
    let shift = ui.input(|i| i.modifiers.shift);
    ui.horizontal_wrapped(|ui| {
        ui.spacing_mut().item_spacing = vec2(4.0, 4.0);
        if widgets::chip(ui, None, "Hard", false, "H: every edge whose faces meet past the angle (Shift adds)").clicked() {
            st.select_hard(shift);
        }
        if widgets::chip(ui, None, "Seams", false, "Shift + H: where the booleans' tools meet the part (Shift adds)").clicked() {
            st.select_seams(None, shift);
        }
        if widgets::chip(ui, None, "Grow", false, ">: the hard edges touching it").clicked() {
            st.grow_edges(true);
        }
        if widgets::chip(ui, None, "Shrink", false, "<: its ends taken off").clicked() {
            st.grow_edges(false);
        }
        if widgets::chip(ui, None, "None", false, "Nothing picked").clicked() {
            st.sel_edges.clear();
        }
    });
    let mut a = st.hard_angle;
    let (c, _) = pslider(ui, "Hard past", &mut a, Scale::Int(1.0, 89.0, 3.0), "°");
    if c {
        st.hard_angle = a.round().clamp(1.0, 89.0);
    }
    ui.label(egui::RichText::new(format!("{} edges picked", st.sel_edges.len())).font(regular(12.0)).color(TEXT2()));
}

fn outliner(ui: &mut egui::Ui, st: &mut AppState) {
    let objs: Vec<(u32, String, bool, Option<u32>)> = st.scene.objects.iter().map(|o| (o.id, o.name.clone(), o.visible, o.tool_of)).collect();
    let rows: Vec<(u32, String, bool, usize)> = {
        let mut v = Vec::new();
        for (id, name, vis, tool_of) in &objs {
            if tool_of.is_some() {
                continue;
            }
            v.push((*id, name.clone(), *vis, 0));
            for (tid, tname, tvis, t) in &objs {
                if *t == Some(*id) {
                    v.push((*tid, tname.clone(), *tvis, 1));
                }
            }
        }
        // cutters whose base is gone
        for (id, name, vis, t) in &objs {
            if let Some(b) = t {
                if !objs.iter().any(|o| o.0 == *b) {
                    v.push((*id, name.clone(), *vis, 0));
                }
            }
        }
        v
    };
    if rows.is_empty() {
        ui.label(egui::RichText::new("Nothing yet: Create a Cube").font(regular(12.5)).color(TEXT2()));
    }
    for (id, name, vis, depth) in rows {
        let picked = st.sel_objs.contains(&id);
        let (r, resp) = ui.allocate_exact_size(vec2(LEFT_W, 24.0), Sense::click());
        let p = ui.painter();
        if picked {
            p.rect_filled(r, 6.0, theme::accent_bg());
        } else if resp.hovered() {
            p.rect_filled(r, 6.0, theme::RAISED());
        }
        let x = r.min.x + 8.0 + depth as f32 * 16.0;
        let label = if depth == 1 {
            let op = st.scene.objects.iter().flat_map(|o| o.bools.iter()).find(|b| b.tool == id).map(|b| format!("{:?}", b.op)).unwrap_or_default();
            format!("{name} · {op}")
        } else {
            name.clone()
        };
        let col = if depth == 1 { Color32::from_rgb(0xE8, 0x8A, 0x4A) } else if picked { theme::accent_text() } else { TEXT() };
        p.text(pos2(x, r.center().y), Align2::LEFT_CENTER, label, medium(12.5), col);
        let eye = Rect::from_center_size(pos2(r.max.x - 14.0, r.center().y), vec2(16.0, 16.0));
        crate::icons::paint(p, eye, if vis { Icon::Eye } else { Icon::EyeOff }, TEXT2());
        if resp.clicked() {
            let on_eye = resp.interact_pointer_pos().map(|q| eye.expand(4.0).contains(q)).unwrap_or(false);
            if on_eye {
                st.checkpoint("Hide");
                if let Some(o) = st.scene.get_mut(id) {
                    o.visible = !o.visible;
                }
                st.changed();
            } else {
                let add = ui.input(|i| i.modifiers.shift);
                if add {
                    if !st.sel_objs.contains(&id) {
                        st.sel_objs.push(id);
                    }
                } else {
                    st.sel_objs = vec![id];
                }
                st.active = st.sel_objs.first().copied();
                st.set_mode(Mode::Object);
            }
        }
    }
}

/// The object's live modifiers: its booleans (on / off, the operation),
/// its bevel (width, segments, chamfer), Apply.
pub fn modifiers(ui: &mut egui::Ui, st: &mut AppState, obj: u32) {
    let Some(o) = st.scene.get(obj).cloned() else { return };
    if !o.has_history() {
        return;
    }
    ui.add_space(6.0);
    widgets::section(ui, &format!("{} · modifiers", o.name));
    for k in 0..o.bools.len() {
        bool_controls(ui, st, obj, k, true);
    }
    // the bevels before the last one: a line each, × takes one away
    let nb = o.bevels.len();
    for (k, bv) in o.bevels.iter().enumerate().take(nb.saturating_sub(1)) {
        ui.horizontal(|ui| {
            ui.label(egui::RichText::new(format!("Bevel {} · {} edges · {} mm · {}", k + 1, bv.edges.len(), fmt(bv.opt.width), bv.opt.segments)).font(regular(12.0)).color(TEXT2()));
            if ui.small_button("×").clicked() {
                remove_bevel(st, obj, k);
            }
        });
    }
    if nb > 0 {
        ui.add_space(4.0);
        bevel_controls(ui, st, obj, nb - 1);
    }
    if let Some(e) = st.evals.get(&obj) {
        let line = match &e.error {
            Some(err) => egui::RichText::new(err).color(theme::ERROR),
            None => egui::RichText::new(format!("{} faces · {:.1} ms", e.mesh.faces.len(), e.ms)).color(TEXT2()),
        };
        ui.label(line.font(regular(12.0)));
    }
    ui.add_space(2.0);
    if widgets::secondary_btn(ui, "Apply (bake into the mesh)", LEFT_W).clicked() {
        st.apply(obj);
    }
}

/// A step taken out of the object's history (a boolean's tool becomes an
/// object of its own again when nothing else uses it).
pub fn remove_step(st: &mut AppState, obj: u32, s: crate::fpoly::scene::Step) {
    use crate::fpoly::scene::Step;
    st.checkpoint("Remove step");
    let tool = match s {
        Step::Bool(k) => st.scene.get(obj).and_then(|o| o.bools.get(k)).map(|b| b.tool),
        _ => None,
    };
    if let Some(x) = st.scene.get_mut(obj) {
        x.remove_step(s);
    }
    if let Some(t) = tool {
        let used = st.scene.objects.iter().any(|o| o.bools.iter().any(|b| b.tool == t));
        if !used {
            if let Some(o) = st.scene.get_mut(t) {
                o.tool_of = None;
            }
        }
    }
    st.last = None;
    st.changed();
}

fn remove_bevel(st: &mut AppState, obj: u32, k: usize) {
    remove_step(st, obj, crate::fpoly::scene::Step::Bevel(k));
}

/// Boolean k of `obj`: on / off, the operation, its tool's name (`name`),
/// its seams, Snap close points.
fn bool_controls(ui: &mut egui::Ui, st: &mut AppState, obj: u32, k: usize, name: bool) {
    let Some(b) = st.scene.get(obj).and_then(|o| o.bools.get(k)).cloned() else { return };
    let tname = st.scene.get(b.tool).map(|t| t.name.clone()).unwrap_or("?".into());
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 3.0;
        if widgets::seg_button(ui, if b.on { "On" } else { "Off" }, b.on, 34.0).clicked() {
            st.checkpoint("Boolean on / off");
            if let Some(x) = st.scene.get_mut(obj) {
                x.bools[k].on = !x.bools[k].on;
            }
            st.changed();
        }
        for (op, l) in [(Op::Union, "Union"), (Op::Sub, "Sub"), (Op::Intersect, "Inter")] {
            if widgets::seg_button(ui, l, b.op == op, 46.0).clicked() && b.op != op {
                st.checkpoint("Boolean");
                if let Some(x) = st.scene.get_mut(obj) {
                    x.bools[k].op = op;
                }
                st.changed();
            }
        }
        if name {
            ui.label(egui::RichText::new(tname).font(regular(12.0)).color(TEXT2()));
        }
        if ui.small_button("edges").on_hover_text("Pick this tool's seams (Shift adds)").clicked() {
            let add = ui.input(|i| i.modifiers.shift);
            st.select_seams(Some(b.tool), add);
        }
    });
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 3.0;
        let on = b.snap > 0.0;
        let r = widgets::seg_button(ui, "Snap close points", on, 130.0).on_hover_text("The tool's points win: the part's points too close to them (thin slivers where the part's lines meet the tool's rim) are snapped onto them");
        if r.clicked() {
            st.checkpoint("Boolean snap");
            if let Some(x) = st.scene.get_mut(obj) {
                x.bools[k].snap = if on { 0.0 } else { crate::fpoly::scene::SNAP };
            }
            st.changed();
        }
    });
    if b.snap > 0.0 {
        let mut f = b.snap * 100.0;
        let (c, started) = pslider(ui, "Snap", &mut f, Scale::Int(1.0, 50.0, 4.0), "%");
        if started {
            st.checkpoint("Boolean snap");
        }
        if c {
            if let Some(x) = st.scene.get_mut(obj) {
                x.bools[k].snap = f / 100.0;
            }
            st.changed();
        }
    }
}

/// Bevel k of `obj`: its title and ×, Width, Segments, how it takes its
/// edges, Stop at limit, Support loops, Round / Chamfer, where it stopped.
fn bevel_controls(ui: &mut egui::Ui, st: &mut AppState, obj: u32, k: usize) {
    let Some((bv, nb)) = st.scene.get(obj).and_then(|o| o.bevels.get(k).cloned().map(|b| (b, o.bevels.len()))) else { return };
    ui.horizontal(|ui| {
        let n = if nb > 1 { format!("Bevel {}", k + 1) } else { "Bevel".to_string() };
        ui.label(egui::RichText::new(format!("{n} · {} edges", bv.edges.len())).font(medium(12.5)).color(TEXT()));
        if ui.small_button("×").on_hover_text("Remove this bevel").clicked() {
            remove_bevel(st, obj, k);
        }
    });
    let mut w = bv.opt.width;
    let mut s = bv.opt.segments as f64;
    let ws = width_scale(st, obj, w);
    let (cw, gw) = pslider(ui, "Width", &mut w, ws, "mm");
    let (cs, gs) = pslider(ui, "Segments", &mut s, Scale::Int(1.0, 12.0, 16.0), "");
    if gw || gs {
        st.checkpoint("Bevel");
    }
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 3.0;
        use crate::fpoly::scene::SeamMode;
        for (mode, l, tip) in [
            (SeamMode::Edges, "Edges", "Its own edges, named by their faces: a boolean moved away from them loses them"),
            (SeamMode::Follow, "Follow seam", "The whole seam of its boolean, read again at every change: moved, scaled, anywhere, the seam stays bevelled"),
            (SeamMode::Local, "Near seam", "The seam's edges near where they were when you last let go: a small move or scale keeps the bevel, sent far the hole is cut sharp"),
        ] {
            if widgets::seg_button(ui, l, bv.mode == mode, 72.0).on_hover_text(tip).clicked() {
                st.set_seam_mode_at(obj, k, mode);
            }
        }
    });
    ui.horizontal(|ui| {
        let r = widgets::seg_button(ui, "Stop at limit", bv.opt.stop, 110.0).on_hover_text("Maya's Offset as Fraction: the width stops, the same everywhere, before a point runs out of room. Off: each point narrows on its own (a fan where edges are short)");
        if r.clicked() {
            st.checkpoint("Bevel stop");
            if let Some(b) = st.scene.get_mut(obj).and_then(|x| x.bevels.get_mut(k)) {
                b.opt.stop = !b.opt.stop;
            }
            st.set_bevel_at(obj, k, bv.opt.width, bv.opt.segments, bv.opt.chamfer);
        }
        let r = widgets::seg_button(ui, "Support loops", bv.opt.support, 110.0).on_hover_text("Your old ShapeShifter script: a flat strip of twice the width laid on each side of the edges first (holding loops), then the bevel made inside it. Where the strips would leave it worse off, the plain bevel");
        if r.clicked() {
            st.checkpoint("Bevel support loops");
            if let Some(b) = st.scene.get_mut(obj).and_then(|x| x.bevels.get_mut(k)) {
                b.opt.support = !b.opt.support;
            }
            st.set_bevel_at(obj, k, bv.opt.width, bv.opt.segments, bv.opt.chamfer);
        }
    });
    ui.horizontal(|ui| {
        if widgets::seg_button(ui, "Round", !bv.opt.chamfer, 70.0).clicked() && bv.opt.chamfer {
            st.checkpoint("Bevel round");
            st.set_bevel_at(obj, k, bv.opt.width, bv.opt.segments, false);
        }
        if widgets::seg_button(ui, "Chamfer", bv.opt.chamfer, 70.0).clicked() && !bv.opt.chamfer {
            st.checkpoint("Bevel chamfer");
            st.set_bevel_at(obj, k, bv.opt.width, bv.opt.segments, true);
        }
    });
    if cw || cs {
        st.set_bevel_at(obj, k, w, s.round().max(1.0) as usize, bv.opt.chamfer);
    }
    if let Some((made, clamped)) = st.evals.get(&obj).and_then(|e| e.made_at.get(&k).copied()) {
        if clamped && bv.opt.stop {
            ui.label(egui::RichText::new(format!("Stopped at {} mm: wider would break", fmt(made))).font(regular(12.0)).color(theme::HOT));
        } else if clamped {
            ui.label(egui::RichText::new(format!("Held back to {} mm where edges are short", fmt(made))).font(regular(12.0)).color(theme::HOT));
        }
    }
}

/// What the pop-up shows: a bevel face picked (Face mode) gives the bevels
/// that made the picked faces, the object's own or a boolean tool's whose
/// bevelled faces the boolean brought (a shared bevel); a boolean's tool
/// selected (Object mode) gives that boolean and the bevels on its seam.
/// (the base and its boolean's place, the bevels as (object, place))
pub fn popup_subject(st: &AppState) -> Option<(Option<(u32, usize)>, Vec<(u32, usize)>)> {
    match st.mode {
        Mode::Face => {
            let obj = st.active?;
            let e = st.evals.get(&obj)?;
            let mut ks: Vec<(u32, usize)> = st.sel_faces.iter().filter_map(|f| e.bevel_of.get(f).map(|&k| (obj, k)).or_else(|| e.shared_bevel.get(f).copied())).collect();
            ks.sort_unstable();
            ks.dedup();
            ks.retain(|&(o, k)| st.scene.get(o).is_some_and(|o| k < o.bevels.len()));
            (!ks.is_empty()).then_some((None, ks))
        }
        Mode::Object if st.sel_objs.len() == 1 => {
            let tool = st.sel_objs[0];
            let base = st.scene.get(tool)?.tool_of?;
            let o = st.scene.get(base)?;
            let k = o.bools.iter().position(|b| b.tool == tool)?;
            let mut ks: Vec<(u32, usize)> = o.bevels.iter().enumerate().filter(|(_, b)| b.seam == Some(tool)).map(|(i, _)| (base, i)).collect();
            // the tool's own bevels: they come into the part with it
            if let Some(t) = st.scene.get(tool) {
                ks.extend((0..t.bevels.len()).map(|i| (tool, i)));
            }
            Some((Some((base, k)), ks))
        }
        _ => None,
    }
}

/// The pop-up beside the view (top right) with the history controls of the
/// bevel a picked face comes from, or of the boolean whose tool is picked
/// (Romain, 5 Dec.), as long as that modifier still exists.
fn modifier_popup(ctx: &egui::Context, st: &mut AppState) {
    if st.press.as_ref().is_some_and(|p| p.gesture == Gesture::Marking) {
        return;
    }
    let Some((bool_of, bevels)) = popup_subject(st) else { return };
    egui::Area::new(egui::Id::new("poly-modpop")).order(egui::Order::Foreground).fade_in(false).anchor(Align2::RIGHT_TOP, vec2(-12.0, st.top + 56.0)).show(ctx, |ui| {
        widgets::island().show(ui, |ui| {
            ui.set_width(LEFT_W);
            popup_body(ui, st, bool_of, &bevels);
        });
    });
}

/// The pop-up's controls: the boolean whose tool is picked, the bevels the
/// picked faces come from.
fn popup_body(ui: &mut egui::Ui, st: &mut AppState, bool_of: Option<(u32, usize)>, bevels: &[(u32, usize)]) {
    let name = |st: &AppState, id: u32| st.scene.get(id).map(|o| o.name.clone()).unwrap_or_default();
    if let Some((base, k)) = bool_of {
        let tname = st.scene.get(base).and_then(|o| o.bools.get(k)).map(|b| name(st, b.tool)).unwrap_or_default();
        widgets::section(ui, &format!("{tname} · boolean {} of {}", k + 1, name(st, base)));
        bool_controls(ui, st, base, k, false);
    } else if let Some(&(o, _)) = bevels.first() {
        widgets::section(ui, &format!("{} · bevel history", name(st, o)));
    }
    // a header each time the bevels change object
    let mut last = bool_of.map(|b| b.0).or(bevels.first().map(|b| b.0));
    for &(o, k) in bevels {
        if last != Some(o) {
            ui.add_space(4.0);
            widgets::section(ui, &format!("{} · its own bevel", name(st, o)));
            last = Some(o);
        }
        ui.add_space(4.0);
        bevel_controls(ui, st, o, k);
    }
    let errs: Vec<String> = bevels.iter().map(|b| b.0).chain(bool_of.map(|b| b.0)).filter_map(|o| st.evals.get(&o).and_then(|e| e.error.clone())).collect();
    for err in errs {
        ui.label(egui::RichText::new(err).font(regular(12.0)).color(theme::ERROR));
    }
}

/// Embedded: what the app's docked operation window shows in the Poly tab
/// (Poly's own cards): the history of a picked bevel face or boolean tool,
/// else the object's modifiers, else in Edge mode the edges' selection.
pub fn dock_kind(st: &AppState) -> Option<&'static str> {
    if st.press.as_ref().is_some_and(|p| p.gesture == Gesture::Marking) || st.tool == Tool::Cut || matches!(st.tool, Tool::Create(_)) {
        return None;
    }
    if popup_subject(st).is_some() {
        return Some("Poly modifiers");
    }
    // the operation just made first (a Solidify in Object mode); an Array
    // has its own window beside it (`array_pop`), nothing docked meanwhile
    if st.open_array().is_some() {
        return None;
    }
    if st.last_open() && !matches!(st.last, Some(Last::Bevel { .. })) {
        return Some("Poly operation");
    }
    if st.mode == Mode::Object && st.sel_objs.len() == 1 && st.scene.get(st.sel_objs[0]).is_some_and(|o| o.has_history()) {
        return Some("Poly modifiers");
    }
    if st.mode == Mode::Edge {
        return Some("Poly edges");
    }
    None
}

/// The card `dock_kind` names.
pub fn dock_card(ui: &mut egui::Ui, st: &mut AppState) {
    if let Some((bool_of, bevels)) = popup_subject(st) {
        popup_body(ui, st, bool_of, &bevels);
    } else if st.last_open() && !matches!(st.last, Some(Last::Bevel { .. })) {
        last_card(ui, st);
    } else if st.mode == Mode::Object && st.sel_objs.len() == 1 {
        let obj = st.sel_objs[0];
        modifiers(ui, st, obj);
    } else if st.mode == Mode::Edge {
        select_edges(ui, st);
    }
}

/// The last operation's settings (Maya's in-view editor): Extrude,
/// Inset, Connect, Bridge, Merge; the same as the middle button.
fn last_card(ui: &mut egui::Ui, st: &mut AppState) {
    let Some(last) = st.last.clone() else { return };
    ui.add_space(4.0);
    match last {
        Last::Extrude { d, .. } | Last::EdgeExtrude { d, .. } => {
            widgets::section(ui, if matches!(last, Last::Extrude { .. }) { "Extrude" } else { "Extrude edges" });
            let mut a = d.abs().max(0.01);
            if pslider(ui, "Offset", &mut a, Scale::Log(0.01, 500.0), "mm").0 {
                st.redo_last(a * if d < 0.0 { -1.0 } else { 1.0 }, 0);
            }
            // Maya's Extrude Offset: the top made smaller (its dot in the view)
            if let Last::Extrude { off, .. } = last {
                let mut o = off;
                if pslider(ui, "Inset", &mut o, Scale::Lin(0.0, 50.0), "mm").0 {
                    st.set_extrude_offset(o.max(0.0));
                }
            }
            if matches!(last, Last::Extrude { .. }) && widgets::chip(ui, None, if d < 0.0 { "In (cuts)" } else { "Out" }, false, "Out adds, in cuts").clicked() {
                st.redo_last(-d, 0);
            }
        }
        Last::Inset { t, .. } => {
            widgets::section(ui, "Inset");
            let mut a = t.max(0.01);
            if pslider(ui, "Offset", &mut a, Scale::Log(0.01, 500.0), "mm").0 {
                st.redo_last(a, 0);
            }
        }
        Last::Connect { vertex: true, .. } => {
            // points joined: nothing to size
            widgets::section(ui, "Connect");
        }
        Last::Connect { segs, slide, .. } => {
            widgets::section(ui, "Connect");
            let mut sg = segs as f64;
            if pslider(ui, "Segments", &mut sg, Scale::Int(1.0, 16.0, 14.0), "").0 {
                st.redo_last(slide, sg.round().max(1.0) as usize);
            }
        }
        Last::Bridge { div, .. } => {
            widgets::section(ui, "Bridge");
            let mut dv = div as f64;
            if pslider(ui, "Divisions", &mut dv, Scale::Int(0.0, 16.0, 14.0), "").0 {
                st.redo_last(dv.round(), 0);
            }
        }
        Last::Merge { tol, span, pieces, .. } => {
            widgets::section(ui, "Merge");
            if !pieces {
                let mut t = tol.max(span * 0.001);
                if pslider(ui, "Threshold", &mut t, Scale::Log(span * 0.001, span * 1.0001 + 1e-9), "mm").0 {
                    st.redo_last(t, 0);
                }
            }
        }
        Last::Slide { t, .. } => {
            widgets::section(ui, "Slide");
            let mut pc = t * 100.0;
            if pslider(ui, "Slide", &mut pc, Scale::Lin(-100.0, 100.0), "%").0 {
                st.redo_last((pc.round() / 100.0).clamp(-1.0, 1.0), 0);
            }
        }
        Last::Solidify { t, offset, .. } => {
            widgets::section(ui, "Solidify");
            let mut a = t.max(0.01);
            if pslider(ui, "Thickness", &mut a, Scale::Log(0.01, 500.0), "mm").0 {
                st.redo_last(a, 0);
            }
            ui.horizontal(|ui| {
                ui.spacing_mut().item_spacing.x = 4.0;
                for (o, name, tip) in [(-1.0, "In", "The thickness behind the faces (the surface stays where it is)"), (0.0, "Across", "Half on each side of the surface"), (1.0, "Out", "The thickness in front of the faces")] {
                    if widgets::chip(ui, None, name, (offset - o).abs() < 1e-9, tip).clicked() && (offset - o).abs() > 1e-9 {
                        st.set_solidify_offset(o);
                    }
                }
            });
        }
        Last::Circularize { scale, .. } => {
            widgets::section(ui, "Circularize");
            let mut pc = scale * 100.0;
            if pslider(ui, "Radius", &mut pc, Scale::Lin(10.0, 300.0), "%").0 {
                st.redo_last((pc.round() / 100.0).max(0.05), 0);
            }
        }
        Last::Array { a, .. } => array_card(ui, st, a),
        Last::Bevel { .. } => {}
    }
    if let Some(r) = &st.readout {
        ui.label(egui::RichText::new(r.clone()).font(regular(12.0)).color(TEXT2()));
    }
}

/// Blender's Array, set from its window (`array_pop`): Linear or Radial,
/// the axis, the count, the offsets (relative to the source's size, and a
/// gap in mm) or the angle and the radius round the axis, Merge. Each
/// gesture (a slider dragged, a chip clicked) is one undo step "Array".
fn array_card(ui: &mut egui::Ui, st: &mut AppState, a: forme_poly::tools::Array) {
    use forme_poly::tools::ArrayKind;
    let (mid, size) = st.array_source().unwrap_or((DVec3::ZERO, DVec3::splat(10.0)));
    let mut b = a.clone();
    // a slider's drag begun: its first change is a new undo step
    let fresh = egui::Id::new("poly-array-gesture");
    let mut started = false;
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 4.0;
        if widgets::chip(ui, None, "Linear", a.kind == ArrayKind::Linear, "Each copy moved along the axis from the one before").clicked() && a.kind != ArrayKind::Linear {
            b.kind = ArrayKind::Linear;
            b.axis = [1.0, 0.0, 0.0];
            started = true;
        }
        if widgets::chip(ui, None, "Radial", a.kind == ArrayKind::Radial, "The copies turned round the axis through a centre beside the source").clicked() && a.kind != ArrayKind::Radial {
            b.kind = ArrayKind::Radial;
            // round the up axis, through a point beside the source
            b.axis = [0.0, 1.0, 0.0];
            b.centre = (mid - DVec3::X * size.x.max(size.z).max(1.0)).to_array();
            b.angle = 360.0;
            b.count = b.count.max(6);
            started = true;
        }
    });
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 4.0;
        ui.label(egui::RichText::new(if a.kind == ArrayKind::Linear { "Along" } else { "Round" }).font(regular(12.5)).color(LABEL()));
        ui.add_space(8.0);
        for (k, name) in ["X", "Y", "Z"].iter().enumerate() {
            let mut ax = [0.0; 3];
            ax[k] = 1.0;
            let on = DVec3::from_array(a.axis).normalize_or(DVec3::X).dot(DVec3::from_array(ax)).abs() > 0.9999;
            if widgets::chip(ui, None, name, on, "The axis: along it (Linear), round it (Radial)").clicked() && !on {
                b.axis = ax;
                started = true;
            }
        }
    });
    let mut n = a.count as f64;
    let (ch, st0) = pslider(ui, "Count", &mut n, Scale::Int(2.0, 64.0, 14.0), "");
    started |= st0;
    if ch {
        b.count = n.round().clamp(1.0, crate::fpoly::arrays::count_max() as f64) as usize;
    }
    let ax = DVec3::from_array(a.axis).normalize_or(DVec3::X);
    match a.kind {
        ArrayKind::Linear => {
            let mut r = a.rel;
            let (ch, st0) = pslider(ui, "Relative", &mut r, Scale::Lin(0.0, 3.0), "×");
            started |= st0;
            if ch {
                b.rel = (r * 100.0).round() / 100.0;
            }
            let ext = size.dot(ax).abs().max(1.0);
            let mut g = a.gap;
            let (ch, st0) = pslider(ui, "Gap", &mut g, Scale::Lin(-ext, ext * 2.0), "mm");
            started |= st0;
            if ch {
                b.gap = round_sig(g);
            }
        }
        ArrayKind::Radial => {
            let mut an = a.angle;
            let (ch, st0) = pslider(ui, "Angle", &mut an, Scale::Lin(0.0, 360.0), "°");
            started |= st0;
            if ch {
                b.angle = an.round();
            }
            // the centre's distance from the source's middle, across the axis
            let c = DVec3::from_array(a.centre);
            let off = (c - mid) - ax * (c - mid).dot(ax);
            let mut rad = off.length().max(0.01);
            let (ch, st0) = pslider(ui, "Radius", &mut rad, Scale::Log(0.01, 1000.0), "mm");
            started |= st0;
            if ch {
                let way = if off.length() > 1e-9 { off / off.length() } else { ax.any_orthonormal_vector() };
                b.centre = (mid + ax * (c - mid).dot(ax) + way * rad).to_array();
            }
        }
    }
    if widgets::chip(ui, None, "Merge", a.merge, "The points the copies share made one").clicked() {
        b.merge = !a.merge;
        started = true;
    }
    if started {
        ui.ctx().data_mut(|d| d.insert_temp(fresh, true));
    }
    if b != a {
        if ui.ctx().data_mut(|d| d.remove_temp::<bool>(fresh)).unwrap_or(false) {
            st.checkpoint("Array");
        }
        st.set_array(b);
    }
}

/// The open Array's attribute editor (Plasticity's dialog, Maya's
/// attribute editor): a window beside the Array on screen, placed once
/// for each Array opened (its grip then moves it, a double-click on its
/// title puts it back), its attributes live.
pub fn array_pop(ctx: &egui::Context, st: &mut AppState) {
    let Some((obj, key, a)) = st.open_array() else { return };
    if st.press.as_ref().is_some_and(|p| p.gesture == Gesture::Marking) {
        return;
    }
    const W: f32 = 268.0;
    let view = st.view_rect.map(|v| Rect::from_min_max(pos2(v[0], v[1]), pos2(v[2], v[3]))).unwrap_or(ctx.content_rect());
    // the Array's box on screen: the window right of it, else left of it
    let place = || -> Pos2 {
        let Some((l, h)) = st.mesh_of(obj).and_then(|m| m.bounds()) else { return view.center() };
        let mut r = Rect::NOTHING;
        for k in 0..8 {
            let q = DVec3::new(if k & 1 == 0 { l.x } else { h.x }, if k & 2 == 0 { l.y } else { h.y }, if k & 4 == 0 { l.z } else { h.z });
            if let Some(s) = st.view().project(q.as_vec3()) {
                r.extend_with(pos2(s[0], s[1]));
            }
        }
        if !r.is_positive() {
            return view.center();
        }
        let est = 250.0;
        let x = if r.max.x + 28.0 + W <= view.max.x - 12.0 {
            r.max.x + 28.0
        } else if r.min.x - 28.0 - W >= view.min.x + 12.0 {
            r.min.x - 28.0 - W
        } else {
            view.max.x - 12.0 - W
        };
        let y = r.center().y - est * 0.5;
        pos2(x, y.clamp(view.min.y + 12.0, (view.max.y - est - 12.0).max(view.min.y + 12.0)))
    };
    let id = egui::Id::new(("poly-array-pop", obj, key));
    let at = place();
    let reset = ctx.data_mut(|d| d.remove_temp::<bool>(id.with("reset"))).unwrap_or(false);
    let mut area = egui::Area::new(id).order(egui::Order::Foreground).default_pos(at).movable(true).constrain_to(view);
    if reset {
        area = area.current_pos(at);
    }
    let r = area.show(ctx, |ui| {
        widgets::op_island().show(ui, |ui| {
            ui.set_width(W - 24.0);
            ui.horizontal(|ui| {
                // its grip (the whole window moves by any empty part)
                let (gr, gresp) = ui.allocate_exact_size(vec2(10.0, 16.0), Sense::click());
                for i in 0..3 {
                    for j in 0..2 {
                        ui.painter().circle_filled(pos2(gr.min.x + 2.5 + j as f32 * 5.0, gr.min.y + 3.0 + i as f32 * 5.0), 1.2, TEXT2());
                    }
                }
                if gresp.double_clicked() {
                    ctx.data_mut(|d| d.insert_temp(id.with("reset"), true));
                }
                ui.label(egui::RichText::new("Array").font(semibold(15.0)).color(TEXT_STRONG()));
                let name = st.scene.get(obj).map(|o| o.name.clone()).unwrap_or_default();
                ui.label(egui::RichText::new(name).font(regular(12.0)).color(TEXT2()));
            });
            ui.add_space(2.0);
            array_card(ui, st, a);
            if let Some(t) = &st.readout {
                ui.label(egui::RichText::new(t.clone()).font(regular(11.5)).color(TEXT2()));
            }
        });
    });
    crate::scope::mark(ctx, r.response.rect.shrink(4.0), "Poly Array editor");
}

/// An open Array in the view (`overlay`): a dot at each copy's middle (the
/// source's ringed) joined by a dashed line (Radial: the arc and its axis),
/// and its grips; the one under the pointer or held lit, its value by it.
/// True when it is shown (the manipulator is not, then).
fn draw_array(painter: &egui::Painter, st: &AppState) -> bool {
    use forme_poly::tools::ArrayKind;
    let Some((a, pts)) = st.array_marks() else { return false };
    let view = st.view();
    let proj = |p: DVec3| view.project(p.as_vec3()).map(|s| pos2(s[0], s[1]));
    let col = theme::accent();
    let dash = |line: &[Pos2]| {
        if line.len() >= 2 {
            painter.add(egui::Shape::dashed_line(line, Stroke::new(1.2, theme::tint(col, 0.6)), 5.0, 4.0));
        }
    };
    let screen: Vec<Option<Pos2>> = pts.iter().map(|q| proj(*q)).collect();
    match a.kind {
        ArrayKind::Linear => {
            let line: Vec<Pos2> = screen.iter().flatten().copied().collect();
            dash(&line);
        }
        ArrayKind::Radial => {
            let (c, r0, n) = crate::fpoly::arrays::radial_frame(&a, pts[0]);
            let total = if a.angle.abs() >= 360.0 - 1e-6 { 360.0 } else { crate::fpoly::arrays::each_angle(&a) * (a.count.max(1) - 1) as f64 };
            let steps = ((total.abs() / 4.0).ceil() as usize).max(2);
            let arc: Vec<Pos2> = (0..=steps).filter_map(|i| proj(c + glam::DQuat::from_axis_angle(n, (total * i as f64 / steps as f64).to_radians()) * r0)).collect();
            dash(&arc);
            // the axis, a little past the circle's middle
            let reach = r0.length().max(5.0) * 0.35;
            if let (Some(u), Some(v)) = (proj(c - n * reach), proj(c + n * reach)) {
                painter.line_segment([u, v], Stroke::new(1.2, theme::tint(col, 0.8)));
            }
        }
    }
    for (k, s) in screen.iter().enumerate() {
        let Some(s) = s else { continue };
        if k == 0 {
            painter.circle_stroke(*s, 5.0, Stroke::new(1.5, col));
        }
        painter.circle_filled(*s, 2.6, col);
    }
    let held = st.array_grip_held();
    let hot = if st.press.is_none() { st.array_grip_at(st.pointer) } else { None };
    let dark = Color32::from_rgb(0x20, 0x22, 0x26);
    let mut lit = None;
    for g in st.array_grips() {
        if held.is_some() && held != Some(g.grip) {
            continue;
        }
        let on = hot == Some(g.grip) || held == Some(g.grip);
        let Some(q) = proj(g.at) else { continue };
        match (g.grip, g.from.and_then(|f| proj(f))) {
            (_, Some(f)) => {
                painter.circle_filled(f, 2.0, col);
                // a dark rim under it, so it reads over a light part
                crate::gizmo::arrow(painter, f, q, dark, if on { 4.6 } else { 3.8 });
                crate::gizmo::arrow(painter, f, q, if on { theme::HOT } else { col }, if on { 2.8 } else { 2.0 });
            }
            (crate::fpoly::arrays::Grip::Centre, None) => {
                painter.circle_filled(q, if on { 6.0 } else { 5.0 }, if on { theme::HOT } else { col });
                painter.circle_stroke(q, if on { 6.0 } else { 5.0 }, Stroke::new(1.0, dark));
            }
            (_, None) => {
                let r = if on { 5.5 } else { 4.5 };
                painter.rect(Rect::from_center_size(q, vec2(r * 2.0, r * 2.0)), 1.5, if on { theme::HOT } else { Color32::WHITE }, Stroke::new(1.0, dark), StrokeKind::Middle);
            }
        }
        if on {
            lit = Some((g.grip, q));
        }
    }
    use crate::fpoly::arrays::Grip;
    if let Some((g, q)) = lit {
        let text = match (held, &st.readout) {
            (Some(_), Some(t)) => t.trim_start_matches("Array · ").to_string(),
            _ => match (g, a.kind) {
                (Grip::Step, _) => "Step · drag along".to_string(),
                (Grip::Count, ArrayKind::Linear) => format!("{} in all · pull: more", a.count),
                (Grip::Count, ArrayKind::Radial) => format!("{} in all · drag round", a.count),
                (Grip::Angle, _) => format!("Angle {}° · drag round", fmt(if a.angle.abs() >= 360.0 - 1e-6 { 360.0 } else { a.angle })),
                (Grip::Centre, _) => "Centre · drag".to_string(),
            },
        };
        let g = painter.layout_no_wrap(text, medium(12.0), theme::HOT);
        let r = Rect::from_min_size(q + vec2(14.0, 12.0), g.size() + vec2(14.0, 8.0));
        painter.rect(r, 6.0, PANEL(), Stroke::new(1.0, theme::HOT), StrokeKind::Inside);
        painter.galley(r.min + vec2(7.0, 4.0), g, theme::HOT);
    } else if let Some(Some(last)) = screen.last() {
        let kind = if a.kind == ArrayKind::Linear { "Linear" } else { "Radial" };
        crate::viewport::chip(painter, *last + vec2(12.0, -10.0), Align2::LEFT_BOTTOM, &format!("Array · {kind} · {}", a.count), col, col);
    }
    true
}

/// How a slider's track maps its value: Width over ratios (a log scale:
/// 0.05 to 0.1 takes as long as 1 to 2), or a count by whole steps.
#[derive(Clone, Copy)]
enum Scale {
    Log(f64, f64),
    /// a fraction, even along the track
    Lin(f64, f64),
    /// a count, and how many points of drag a step takes
    Int(f64, f64, f32),
}

impl Scale {
    fn range(self) -> (f64, f64) {
        match self {
            Scale::Log(a, b) | Scale::Lin(a, b) | Scale::Int(a, b, _) => (a, b),
        }
    }
    fn to_t(self, v: f64) -> f64 {
        let (a, b) = self.range();
        match self {
            Scale::Log(..) => ((v.max(a) / a).ln() / (b / a).ln()).clamp(0.0, 1.0),
            _ => ((v - a) / (b - a)).clamp(0.0, 1.0),
        }
    }
    /// How much of the track's range a drag across its whole width goes:
    /// a width four times bigger (or smaller), a count by its own pace.
    fn gain(self, w: f32) -> f64 {
        let (a, b) = self.range();
        match self {
            Scale::Log(..) => 4f64.ln() / (b / a).ln(),
            Scale::Lin(..) => 1.0,
            Scale::Int(_, _, px) => (w / px) as f64 / (b - a).max(1.0),
        }
    }
    fn of_t(self, t: f64) -> f64 {
        let (a, b) = self.range();
        let t = t.clamp(0.0, 1.0);
        match self {
            Scale::Log(..) => a * (b / a).powf(t),
            Scale::Int(..) => (a + t * (b - a)).round(),
            Scale::Lin(..) => a + t * (b - a),
        }
    }
}

/// Forme Poly's slider (Romain, 5 Dec.: "très mal calibré dans l'amplitude
/// et trop sensible"): label, track, value. The track moves the value by
/// how far the pointer goes from where it was pressed, never jumping to
/// the press, its whole width the whole range (Shift: ten times finer); the
/// value is dragged left / right (a width by ratios: about 1 % a point)
/// or typed. Returns (changed, gesture started).
fn pslider(ui: &mut egui::Ui, label: &str, v: &mut f64, sc: Scale, suffix: &str) -> (bool, bool) {
    let mut out = (false, false);
    let id = ui.make_persistent_id(("pslider", label));
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 6.0;
        ui.spacing_mut().button_padding = vec2(4.0, 1.0);
        ui.spacing_mut().interact_size = vec2(40.0, 20.0);
        ui.set_height(24.0);
        let (lr, _) = ui.allocate_exact_size(vec2(62.0, 22.0), Sense::hover());
        ui.painter().text(lr.left_center(), Align2::LEFT_CENTER, label, regular(12.5), LABEL());
        let vw = 66.0;
        let w = (ui.available_width() - vw - 12.0).max(40.0);
        let (r, resp) = ui.allocate_exact_size(vec2(w, 22.0), Sense::drag());
        // where it was drawn last (the capture harness drags it)
        ui.ctx().data_mut(|d| d.insert_temp(egui::Id::new(("pslider-track", label)), r));
        let t = sc.to_t(*v);
        if resp.drag_started() {
            ui.data_mut(|d| d.insert_temp(id, (t, resp.interact_pointer_pos().map(|p| p.x).unwrap_or(r.center().x))));
            out.1 = true;
        }
        if resp.dragged() {
            let (t0, x0) = ui.data(|d| d.get_temp::<(f64, f32)>(id)).unwrap_or((t, r.center().x));
            let fine = if ui.input(|i| i.modifiers.shift) { 0.1 } else { 1.0 };
            // Shift pressed or let go mid-drag: start again from here
            let x = resp.interact_pointer_pos().map(|p| p.x).unwrap_or(x0);
            let prev_fine: f64 = ui.data(|d| d.get_temp(id.with("fine"))).unwrap_or(fine);
            let (t0, x0) = if prev_fine != fine { ui.data_mut(|d| d.insert_temp(id, (t, x))); (t, x) } else { (t0, x0) };
            ui.data_mut(|d| d.insert_temp(id.with("fine"), fine));
            let nt = t0 + (x - x0) as f64 / w as f64 * fine * sc.gain(w);
            let nv = sc.of_t(nt);
            let nv = if let Scale::Log(..) = sc { round_sig(nv) } else { nv };
            if (nv - *v).abs() > 1e-12 {
                *v = nv;
                out.0 = true;
            }
        }
        let p = ui.painter();
        let y = r.center().y;
        let x = r.left() + 5.0 + (r.width() - 10.0) * sc.to_t(*v) as f32;
        p.line_segment([pos2(r.left() + 5.0, y), pos2(r.right() - 5.0, y)], Stroke::new(2.0, DIVIDER()));
        p.line_segment([pos2(r.left() + 5.0, y), pos2(x, y)], Stroke::new(2.0, TEXT2()));
        if let Scale::Int(a, b, _) = sc {
            let n = (b - a).round() as usize;
            if n <= 16 {
                for i in 0..=n {
                    let tx = r.left() + 5.0 + (r.width() - 10.0) * i as f32 / n as f32;
                    p.line_segment([pos2(tx, y + 4.0), pos2(tx, y + 6.0)], Stroke::new(1.0, DIVIDER()));
                }
            }
        }
        let hot = resp.hovered() || resp.dragged();
        p.rect_filled(Rect::from_center_size(pos2(x, y), vec2(6.0, 14.0)), 3.0, if hot { TEXT_STRONG() } else { TEXT() });
        if hot {
            ui.ctx().set_cursor_icon(egui::CursorIcon::ResizeHorizontal);
        }
        // the value: dragged slowly, or typed
        let (a, b) = sc.range();
        let mut dv = *v;
        let speed = match sc {
            Scale::Log(..) => (dv * 0.01).max(0.0005),
            Scale::Lin(a, b) => (b - a) * 0.005,
            Scale::Int(..) => 0.05,
        };
        let dec = match sc {
            Scale::Int(..) => 0..=0,
            _ => 0..=3,
        };
        let sfx = if suffix.is_empty() { String::new() } else { format!(" {suffix}") };
        let r2 = ui.add_sized(vec2(vw, 20.0), egui::DragValue::new(&mut dv).speed(speed).range(a..=f64::MAX.min(b * 100.0)).max_decimals(*dec.end()).min_decimals(*dec.start()).suffix(sfx));
        if r2.drag_started() || r2.gained_focus() {
            out.1 = true;
        }
        if r2.changed() {
            *v = if let Scale::Int(..) = sc { dv.round() } else { dv };
            out.0 = true;
        }
    });
    out
}

/// A value kept to 3 significant figures (a width dragged on a log track).
fn round_sig(v: f64) -> f64 {
    if v <= 0.0 {
        return v;
    }
    let m = 10f64.powi(2 - v.log10().floor() as i32);
    (v * m).round() / m
}

/// The width a bevel's slider reaches on `obj`: a quarter of its size,
/// 1 to 50 mm, and never under the width it has.
fn width_scale(st: &AppState, obj: u32, w: f64) -> Scale {
    let size = st.evals.get(&obj).and_then(|e| e.mesh.bounds()).map(|(l, h)| (h - l).length()).unwrap_or(40.0);
    let max = (size * 0.25).clamp(1.0, 50.0).max(w * 1.5);
    Scale::Log(0.01, max)
}

/// The help's title and lines (key, what it does) for the tool and mode.
/// The mode keys are the app's (1 Vertex, 2 Edge, 3 Face, 4 Object).
pub fn help_lines(st: &AppState) -> (&'static str, Vec<(&'static str, &'static str)>) {
    let lines: &[(&str, &str)] = match (st.tool, st.mode) {
        (Tool::Create(_), _) => &[("Move", "it follows the pointer: on a face (its middle catches), else the ground"), ("Click", "put there"), ("Ctrl", "no catch"), ("Esc / right click", "cancel")],
        (Tool::Cut, _) => &[("S / K", "Multi-Cut (Maya's Knife)"), ("Click", "a point on an edge (a corner catches), joined to the one before"), ("Shift", "steps of 25 %"), ("Ctrl + click", "an edge loop (shown first)"), ("First point", "closes the chain"), ("Backspace", "the last point back"), ("Enter / Esc / Q / W", "done")],
        (_, Mode::Object) => &[("1 2 3", "Vertex, Edge, Face"), ("Tab held + drag", "Raycast: what the pointer passes over"), ("Right drag", "marking menu"), ("Pick 2+", "Union / Sub: live, the cutters stay movable"), ("Q W E R", "select, move, rotate, scale"), ("Alt + drag", "orbit, pan, zoom"), ("Ctrl + I", "isolate"), ("Alt + M", "mirror across X"), ("Alt + S", "solidify"), ("Ctrl + Shift + D", "array"), ("Ctrl + D", "duplicate")],
        (_, Mode::Face) => &[("Tab held + drag", "Raycast: the faces the pointer passes over"), ("Ctrl + E", "extrude, in: it cuts"), ("Shift + drag", "extrude, in: it cuts (on the gizmo: along its arrow)"), ("I", "inset"), ("B / Ctrl + B", "bevel its border"), ("Shift + B", "bridge two faces"), ("Shift + C", "connect: a cross in each"), ("S", "Multi-Cut"), ("Shift + A", "fill hole"), ("Alt + C", "circularize the border"), ("Alt + S", "solidify"), ("Ctrl + D", "copy the faces apart"), ("Del", "delete"), ("Middle drag", "the last operation's size"), ("Double-click", "the faces joined")],
        (_, Mode::Edge) => &[("Tab held + drag", "Raycast: the edges the pointer passes over"), ("Shift + C", "connect: the ring's middles joined"), ("Ctrl + E", "extrude border edges"), ("Shift + drag", "quick edge extrude (on the gizmo: along its arrow)"), ("Shift + B", "bridge two runs of border edges"), ("Shift + M", "merge each piece to one point"), ("Shift + A", "fill the hole"), ("Alt + C", "circularize a loop"), ("B / Ctrl + B", "bevel"), ("S", "Multi-Cut"), ("H", "every hard edge"), ("Shift + H", "the booleans' seams"), ("Double-click", "a hard edge's run (a rim), else the loop"), ("> <", "grow, shrink"), ("Del", "delete edge: its faces made one"), ("Middle drag", "the last operation's size"), ("Shift + middle drag", "slide the edges (a bevel or Connect open: its segments)")],
        (_, Mode::Vertex) => &[("Click", "the point nearest the pointer, even from the middle of a face"), ("Tab held + drag", "Raycast: the points the pointer passes over"), ("W E R", "move, rotate, scale"), ("Shift + M", "merge (middle drag: the threshold)"), ("Shift + C", "connect two points of a face"), ("Shift + middle drag", "slide along an edge"), ("Alt + C", "circularize"), ("B", "bevel the edges between them"), ("S", "Multi-Cut"), ("Del", "delete: the faces round made one"), ("4", "Object mode")],
    };
    let title = match (st.tool, st.mode) {
        (Tool::Create(k), _) => k.name(),
        (Tool::Cut, _) => "Multi-Cut",
        (_, Mode::Object) => "Object",
        (_, Mode::Vertex) => "Vertex",
        (_, Mode::Edge) => "Edge",
        (_, Mode::Face) => "Face",
    };
    let lines = lines.to_vec();
    (title, lines)
}

fn help_box(ctx: &egui::Context, st: &mut AppState, screen: Rect) {
    let (title, lines) = help_lines(st);
    egui::Area::new(egui::Id::new("poly-help")).order(egui::Order::Foreground).pivot(Align2::RIGHT_BOTTOM).fixed_pos(screen.max - vec2(12.0, 12.0)).show(ctx, |ui| {
        widgets::island().show(ui, |ui| {
            if !st.help {
                if ui.add(egui::Button::new("Help ?").frame(false)).clicked() {
                    st.help = true;
                }
                return;
            }
            ui.horizontal(|ui| {
                ui.label(egui::RichText::new(title).font(semibold(13.0)).color(TEXT_STRONG()));
                if ui.add(egui::Button::new("–").frame(false)).clicked() {
                    st.help = false;
                }
            });
            for (k, what) in &lines {
                ui.horizontal(|ui| {
                    widgets::chip_label(ui, k, theme::RAISED(), TEXT());
                    ui.label(egui::RichText::new(*what).font(regular(12.0)).color(TEXT2()));
                });
            }
        });
    });
}

/// Over the view: the vertices, the gizmo, the cut's line, the rectangle,
/// the readout by the pointer, the toast, the marking menu.
/// The live symmetry's plane as a pane round what it acts on, in its
/// axis's colour (the Forme tab's Mirror plane, `viewport::draw_mirror`):
/// World, round every object shown; Object, round the object worked on
/// (else the first picked).
fn sym_pane(st: &AppState) -> Option<(usize, [DVec3; 4])> {
    use crate::fpoly::sym::SymSpace;
    let s = st.symmetry?;
    let a = s.axis.min(2);
    let shown: Vec<u32> = st.scene.objects.iter().filter(|o| st.shown(o) && o.tool_of.is_none()).map(|o| o.id).collect();
    let (ids, plane_of): (Vec<u32>, Option<u32>) = match s.space {
        SymSpace::World => (shown.clone(), shown.first().copied()),
        SymSpace::Object => {
            let obj = st.active.or_else(|| st.sel_objs.first().copied()).filter(|o| shown.contains(o))?;
            (vec![obj], Some(obj))
        }
    };
    let pl = match plane_of {
        Some(o) => st.sym_plane(o)?,
        None => crate::fpoly::sym::Plane { p: DVec3::ZERO, n: crate::fpoly::state::AXES[a] },
    };
    let mut lo = DVec3::splat(f64::INFINITY);
    let mut hi = DVec3::splat(f64::NEG_INFINITY);
    for id in ids {
        if let Some((l, h)) = st.mesh_of(id).and_then(|m| m.bounds()) {
            lo = lo.min(l);
            hi = hi.max(h);
        }
    }
    if !lo.is_finite() || !hi.is_finite() {
        lo = DVec3::splat(-20.0);
        hi = DVec3::splat(20.0);
    }
    let pad = (hi - lo).max_element().max(10.0) * 0.12;
    let (lo, hi) = (lo - DVec3::splat(pad), hi + DVec3::splat(pad));
    let (u, v) = ((a + 1) % 3, (a + 2) % 3);
    let corner = |su: bool, sv: bool| {
        let mut q = DVec3::ZERO;
        q[a] = pl.p[a];
        q[u] = if su { hi[u] } else { lo[u] };
        q[v] = if sv { hi[v] } else { lo[v] };
        q
    };
    Some((a, [corner(false, false), corner(true, false), corner(true, true), corner(false, true)]))
}

fn draw_sym_plane(painter: &egui::Painter, st: &AppState) {
    let Some((a, q)) = sym_pane(st) else { return };
    let view = st.view();
    let pts: Vec<Pos2> = q.iter().filter_map(|w| view.project(w.as_vec3()).map(|s| pos2(s[0], s[1]))).collect();
    if pts.len() != 4 {
        return;
    }
    let col = [theme::AXIS_X, theme::AXIS_Y, theme::AXIS_Z][a];
    painter.add(egui::Shape::convex_polygon(pts.clone(), theme::tint(col, 0.07), Stroke::NONE));
    for i in 0..4 {
        painter.add(egui::Shape::dashed_line(&[pts[i], pts[(i + 1) % 4]], Stroke::new(1.2, theme::tint(col, 0.75)), 6.0, 4.0));
    }
    // its name by the pane's highest corner on screen
    let top = pts.iter().copied().fold(pts[0], |b, p| if p.y < b.y { p } else { b });
    let space = st.symmetry.map(|s| s.space.name()).unwrap_or("World");
    crate::viewport::chip(painter, top + vec2(8.0, -6.0), Align2::LEFT_BOTTOM, &format!("Symmetry {} · {}", ["X", "Y", "Z"][a], space), col, col);
}

fn overlay(ctx: &egui::Context, st: &mut AppState, screen: Rect) {
    let painter = ctx.layer_painter(egui::LayerId::new(egui::Order::Middle, egui::Id::new("poly-over")));
    let view = st.view();
    let proj = |p: glam::DVec3| view.project(p.as_vec3()).map(|s| pos2(s[0], s[1]));
    // the live symmetry's plane, drawn as the Forme tab's Mirror plane
    draw_sym_plane(&painter, st);
    // vertices
    if st.mode == Mode::Vertex {
        if let Some(m) = st.active.and_then(|a| st.mesh_of(a)) {
            let used: std::collections::HashSet<u32> = m.faces.iter().flat_map(|f| f.corners()).collect();
            for v in used {
                let Some(s) = proj(m.pos[v as usize]) else { continue };
                let picked = st.sel_verts.contains(&v);
                let hov = st.hover == Hover::Vertex(st.active.unwrap(), v);
                let seen = crate::fpoly::pick::visible(&st.picks, &view, m.pos[v as usize].as_vec3());
                // XSI: nothing seen through the part (X-ray: the picked ones)
                if !seen && !(picked && st.xray) {
                    continue;
                }
                let c = if picked { crate::fpoly::draw::XSI_SEL } else if hov { crate::fpoly::draw::XSI_HOT } else { Color32::from_rgb(0x9A, 0xC8, 0xFF) };
                painter.circle_filled(s, if hov { 5.0 } else if picked { 4.0 } else { 2.6 }, c);
                if hov {
                    // the one a click would take (Maya's pre-selection)
                    painter.circle_stroke(s, 8.5, Stroke::new(1.4, crate::fpoly::draw::XSI_HOT));
                }
            }
        }
    }
    // Target Weld: a line from what is dragged to the pointer, the
    // target ringed
    if let Some((obj, from)) = st.weld_from {
        if let Some(m) = st.mesh_of(obj) {
            let at = |v: u32| m.pos.get(v as usize).copied().and_then(|q| proj(q));
            let src = match from {
                Hover::Vertex(_, v) => at(v),
                Hover::Edge(_, a, b, _) => m.pos.get(a as usize).zip(m.pos.get(b as usize)).and_then(|(x, y)| proj((*x + *y) * 0.5)),
                _ => None,
            };
            if let Some(s) = src {
                painter.line_segment([s, p2(st.pointer)], Stroke::new(1.8, theme::HOT));
                painter.circle_filled(s, 4.0, theme::HOT);
            }
            if let Hover::Vertex(o, v) = st.hover {
                if let (true, Some(t)) = (o == obj, at(v)) {
                    painter.circle_stroke(t, 8.0, Stroke::new(1.6, theme::HOT));
                }
            }
        }
    }
    // the Multi-Cut (Maya's): the point a click would put (a square on a
    // vertex caught), the line from the last point (dashed when it would
    // not join), with Shift the place in %, with Ctrl the loop
    if st.tool == Tool::Cut && st.press.is_none() {
        let mods = ctx.input(|i| i.modifiers);
        if let Some(at) = st.cut_target(st.pointer, mods.shift) {
            if mods.ctrl || mods.command {
                let segs = st.loop_preview(at);
                for (a, b) in segs {
                    if let (Some(sa), Some(sb)) = (proj(a), proj(b)) {
                        painter.line_segment([sa, sb], Stroke::new(2.0, theme::HOT));
                    }
                }
            }
            if let Some(s) = st.cut_point(at).and_then(|q| proj(q)) {
                match at {
                    crate::fpoly::state::CutAt::Vertex(..) => {
                        painter.rect_filled(Rect::from_center_size(s, vec2(9.0, 9.0)), 1.5, theme::HOT);
                    }
                    crate::fpoly::state::CutAt::Edge(_, _, _, t) => {
                        painter.circle_filled(s, 4.5, theme::HOT);
                        if mods.shift {
                            painter.text(s + vec2(12.0, -14.0), egui::Align2::LEFT_BOTTOM, format!("{:.0} %", t * 100.0), egui::FontId::proportional(12.0), theme::HOT);
                        }
                    }
                }
                if !(mods.ctrl || mods.command) {
                    if let Some(c) = st.cut.as_ref().filter(|c| c.obj == at.obj()) {
                        if let Some(sp) = c.prev.and_then(|v| st.mesh_of(c.obj).and_then(|m| m.pos.get(v as usize).copied())).and_then(|q| proj(q)) {
                            if st.cut_joins(at) {
                                painter.line_segment([sp, s], Stroke::new(1.8, theme::HOT));
                            } else {
                                painter.add(egui::Shape::dashed_line(&[sp, s], Stroke::new(1.4, theme::HOT), 6.0, 5.0));
                            }
                        }
                        // the first point ringed: a click there closes
                        if let Some(sf) = c.first.filter(|_| c.pts.len() > 1).and_then(|v| st.mesh_of(c.obj).and_then(|m| m.pos.get(v as usize).copied())).and_then(|q| proj(q)) {
                            painter.circle_stroke(sf, 8.0, Stroke::new(1.4, theme::HOT));
                        }
                    }
                }
            }
        }
    }
    // the gizmo: Move's arrows, plane squares and centre; Rotate's rings;
    // Scale's cubes
    // (the common manipulator: Forme's arrows, squares, rings, side
    // squares; the handle clicked last drawn yellow, Maya's)
    let over = if st.press.is_none() { st.gizmo_handle_at(st.pointer).and_then(crate::fpoly::state::part_of) } else { None };
    let held = st.drag_handle().and_then(crate::fpoly::state::part_of);
    let picked = st.gizmo_pick.and_then(crate::fpoly::state::part_of);
    // the last extrusion's arrow (Forme NURBS's), in place of the
    // manipulator while its card shows
    let arrow = st.extrude_arrow();
    if let Some((a, b)) = arrow {
        if let (Some(sa), Some(sb)) = (proj(a), proj(b)) {
            let on = st.drag_is_arrow() || (st.press.is_none() && st.extrude_arrow_at(st.pointer));
            crate::gizmo::draw_push(&painter, sa, sb, theme::accent(), PANEL(), on);
            if on {
                if let Some(Last::Extrude { d, .. }) = &st.last {
                    painter.text(sb + vec2(14.0, -6.0), Align2::LEFT_BOTTOM, format!("Extrude {}{} mm", if *d > 0.0 { "+" } else { "−" }, fmt(d.abs())), medium(12.0), theme::HOT);
                }
            }
        }
        // its inset dot (Forme NURBS's): the top made smaller
        if let Some((q, _, k)) = st.extrude_dot() {
            if let (Some(sq), Some(sk)) = (proj(q), proj(k)) {
                let on = st.drag_is_offset() || (st.press.is_none() && st.extrude_dot_at(st.pointer));
                crate::gizmo::draw_inset(&painter, sq, sk, theme::accent(), PANEL(), on);
                if on {
                    if let Some(Last::Extrude { off, .. }) = &st.last {
                        let away = (sk - sq).normalized();
                        let at = sk + if away.x.is_finite() { away * 16.0 } else { vec2(14.0, 0.0) };
                        let anchor = if away.x >= 0.0 { Align2::LEFT_CENTER } else { Align2::RIGHT_CENTER };
                        painter.text(at, anchor, format!("Inset {} mm", fmt(*off)), medium(12.0), theme::HOT);
                    }
                }
            }
        }
    }
    // an open Array's copies and grips (Plasticity's), in place of the
    // manipulator
    let array = draw_array(&painter, st);
    match st.tool {
        _ if arrow.is_some() || array => {}
        Tool::Move => {
            if let Some((c, tips)) = st.gizmo_tips() {
                crate::gizmo::draw_move(&painter, c, &tips, over, held, picked);
            }
        }
        Tool::Rotate => {
            if let (Some(rs), Some(c)) = (st.gizmo_rings(), st.gizmo_tips().map(|t| t.0)) {
                crate::gizmo::draw_rings(&painter, &rs, over, held, picked);
                crate::gizmo::centre_dot(&painter, c, 2.25);
            }
        }
        Tool::Scale => {
            if let Some((c, _)) = st.gizmo_tips() {
                crate::gizmo::draw_scale(&painter, &st.gizmo_sides(), Some(c), over, held, picked);
            }
        }
        _ => {}
    }
    // the frame other than the world's: named by the pivot
    if matches!(st.tool, Tool::Move | Tool::Rotate | Tool::Scale) && st.orient != crate::fpoly::state::Orient::World && st.press.is_none() {
        if let Some((c, _)) = st.gizmo_tips() {
            painter.text(c + vec2(12.0, -12.0), Align2::LEFT_BOTTOM, st.orient.name(), regular(11.0), LABEL());
        }
    }
    // the rectangle
    if let Some(pr) = &st.press {
        if pr.gesture == Gesture::Marquee {
            let r = Rect::from_two_pos(p2(pr.at), p2(st.pointer));
            painter.rect(r, 0.0, theme::tint(theme::accent(), 0.08), Stroke::new(1.0, theme::tint(theme::accent(), 0.8)), StrokeKind::Middle);
        }
    }
    // the readout by the pointer
    if let Some(t) = st.shown_readout().map(str::to_string) {
        {
            let bottom = st.view_rect.map(|v| pos2((v[0] + v[2]) * 0.5, v[3] - 60.0)).unwrap_or(pos2(screen.center().x, screen.max.y - 74.0));
            let at = if st.press.is_some() { p2(st.pointer) + vec2(18.0, 18.0) } else { bottom };
            let g = painter.layout_no_wrap(t.clone(), medium(13.0), TEXT_STRONG());
            let r = Rect::from_min_size(at, g.size() + vec2(16.0, 10.0));
            let r = if st.press.is_some() { r } else { r.translate(vec2(-r.width() / 2.0, 0.0)) };
            painter.rect(r, 7.0, PANEL(), Stroke::new(1.0, PANEL_BORDER()), StrokeKind::Inside);
            painter.galley(r.min + vec2(8.0, 5.0), g, TEXT_STRONG());
        }
    }
    // the toast (embedded: the app's, `host` hands it over)
    if let Some(t) = st.toast.as_ref().filter(|_| !st.embedded) {
        let g = painter.layout_no_wrap(t.text.clone(), medium(13.0), if t.error { theme::ERROR } else { TEXT_STRONG() });
        let r = Rect::from_center_size(pos2(screen.center().x, screen.max.y - 36.0), g.size() + vec2(24.0, 14.0));
        painter.rect(r, 9.0, PANEL(), Stroke::new(1.0, if t.error { theme::ERROR } else { PANEL_BORDER() }), StrokeKind::Inside);
        painter.galley(r.min + vec2(12.0, 7.0), g, TEXT_STRONG());
    }
    // the status line
    let info = format!(
        "{} objects · {} faces · evaluated in {:.1} ms",
        st.scene.objects.iter().filter(|o| o.tool_of.is_none()).count(),
        st.evals.iter().filter(|(id, _)| st.scene.get(**id).map(|o| o.tool_of.is_none()).unwrap_or(false)).map(|(_, e)| e.mesh.faces.len()).sum::<usize>(),
        st.eval_ms
    );
    let at = st.view_rect.map(|v| pos2(v[0] + 14.0, v[3] - 10.0)).unwrap_or(pos2(screen.min.x + 14.0, screen.max.y - 14.0));
    painter.text(at, Align2::LEFT_BOTTOM, info, regular(11.5), LABEL());
    if st.embedded {
        crate::scope::mark(ctx, Rect::from_min_size(at - vec2(0.0, 16.0), vec2(260.0, 16.0)), "Poly status");
    }
    let _ = DIVIDER;
    let marking_painter = ctx.layer_painter(egui::LayerId::new(egui::Order::Tooltip, egui::Id::new("poly-marking")));
    marking_menu(&marking_painter, st);
}
