//! Marking menu (Maya / WZX Engine), light: a few items in 8 directions
//! round the pointer, by what is under it (a shape, a picked edge or face,
//! empty space). Taken from the SDF version's menu (branch `claude/nurbs`),
//! its look and gestures, not its items.
//!
//! - Right button pressed in the view (no Alt): the menu opens at once. A
//!   quick flick and release runs an item without drawing the menu (the item
//!   flashes alone so the choice is seen); held, the menu is drawn after
//!   0.2 s and the release on an item runs it. Released in the middle:
//!   nothing.
//! - On the part, the right item opens the material arc (BrickIt style):
//!   the six balls come out one by one, release on one to give it.
//! - Not while a gesture is live, nor with the Knife (its right click ends
//!   the cut).
//! - Three menus, as Maya's and as the Poly and SDF tabs' (Romain 18 Dec.:
//!   the common base the Forme tab lacked): the right button alone the
//!   modes, Shift + right the tools of the mode (`Ctx::Tools`), Ctrl +
//!   right what is picked converted to another mode (`Ctx::Convert`).
//!
//! The items are listed in `items()`: change them there.

use crate::materials::MATERIALS;
const MATERIAL_COUNT: usize = MATERIALS.len();
use crate::state::{AppState, SelMode, Tool};
use crate::theme::*;
use egui::{pos2, vec2, Align2, Color32, Id, LayerId, Order, Painter, Pos2, Rect, Stroke};
use nurbs_kernel::doc::PrimKind;
use nurbs_kernel::{FeatureId, Op};

/// The menu is drawn after this delay (a flick runs before it), seconds.
const DELAY: f64 = 0.2;
/// The chosen item stays lit this long after a flick.
const FLASH: f64 = 0.5;
/// Distance of the items from the centre (points), dead zone round it.
const RADIUS: f32 = 84.0;
const DEAD: f32 = 20.0;
/// Material arc: radius from the centre, ball radius, spread (radians).
const ARC_R: f32 = 150.0;
const BALL: f32 = 12.0;
const ARC_SPREAD: f32 = 1.7;

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Ctx {
    Shape(FeatureId),
    /// A shape inside an SDF object (the SDF tab): the right button alone,
    /// the modes (as Poly's, Maya's).
    SdfShape(FeatureId, forme_core::NodeId),
    /// Shift + right on it: the mode's tools (Object mode: the shape's
    /// Add / Carve…, a Cube's parts: Bevel, Reset…).
    SdfTools(FeatureId, forme_core::NodeId),
    /// Ctrl + right on it: what is picked converted to another mode.
    SdfConvert(FeatureId, forme_core::NodeId),
    /// A fillet, chamfer, inset, move… (an operation, no shape of its own).
    Step(FeatureId),
    Edge,
    Face,
    /// Shift + right in the Forme tab: the tools of the mode on what is
    /// picked (Object: the boolean, Knife, Shell, Mirror, Array, Duplicate;
    /// Edge: Fillet, Chamfer, Edge loop…; Face: Extrude, Inset, Bridge…).
    Tools,
    /// Shift + right on the selected operation's faces (a fillet, an
    /// inset…): on / off, back to it, delete.
    StepTools(FeatureId),
    /// Ctrl + right in the Forme tab: what is picked converted to another
    /// mode.
    Convert,
    Empty,
}

impl Ctx {
    fn title(self) -> &'static str {
        match self {
            Ctx::Shape(_) | Ctx::SdfShape(..) | Ctx::SdfTools(..) => "Shape",
            Ctx::SdfConvert(..) => "Convert",
            Ctx::Step(_) | Ctx::StepTools(_) => "Operation",
            Ctx::Tools => "Tools",
            Ctx::Convert => "Convert",
            Ctx::Edge => "Edges",
            Ctx::Face => "Faces",
            Ctx::Empty => "Scene",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Act {
    /// Opens the material arc (no action by itself).
    Material,
    ToggleCarve,
    Frame,
    FrameAll,
    Delete,
    Hide,
    Duplicate,
    Fillet,
    Chamfer,
    /// The fillet at the radius read on the reference mesh.
    FitScan,
    Extrude,
    Inset,
    Deselect,
    ObjectMode,
    /// A component mode (Vertex, Edge, Face, Object).
    Mode(SelMode),
    Place(PrimKind),
    Snap,
    /// An operation turned off (its element's history keeps it).
    TurnOff,
    /// The element's history marker put just after this operation.
    Marker,
    /// A Mirror across X (the steps after it made on both sides).
    Mirror,
    /// The SDF tab: a shape of this kind added (sdf_add).
    SdfPlace(forme_core::PrimKind),
    /// The SDF tab: the picked shape made Add, Carve or Intersect.
    SdfMode(forme_core::CombineMode),
    /// The picked open borders closed by faces.
    FillHole,
    /// What is picked made another mode's (Maya's Convert Selection).
    Convert(SelMode),
    /// The SDF Cube's picked edges: Bevel (round) or Chamfer (flat).
    SdfEdgeKind(bool),
    SdfSharp,
    /// The SDF Cube's Knife (K) and Extrude (Ctrl + E).
    SdfKnife,
    SdfExtrude,
    SdfSameAll,
    /// The SDF Cube's picked faces back as they were, or the whole Cube
    /// back to a box.
    SdfReset,
    SdfBox,
    /// The Forme tab's tools menu: the Knife armed, a Shell, the selected
    /// shapes' own symmetry (else the scene's Mirror), an Array, the
    /// selected shapes made Add / Sub / Intersect, the two picked faces
    /// bridged, the picked edges' loops.
    Knife,
    Shell,
    MirrorPicked,
    Array,
    SetOp(Op),
    Bridge,
    Loop,
}

pub struct Item {
    /// 0 N, 1 NE, 2 E, 3 SE, 4 S, 5 SW, 6 W, 7 NW.
    pub dir: u8,
    pub label: &'static str,
    pub checked: bool,
    pub act: Act,
}

fn it(dir: u8, label: &'static str, checked: bool, act: Act) -> Item {
    Item { dir, label, checked, act }
}

/// The items of each context. Change the menu here.
pub fn items(st: &AppState, ctx: Ctx) -> Vec<Item> {
    // the SDF tab: its five shapes on empty space, a shape's operation,
    // material, copy and switch on a shape (the same gestures)
    if st.workspace == crate::workspace::Workspace::Sdf {
        use forme_core::{CombineMode as M, PrimKind as K};
        let m = st.sel_mode;
        match ctx {
            // the right button alone: the modes, as the Poly tab's (Romain
            // 7 Dec.: "reprend le code de Poly pour Marking menu component")
            Ctx::SdfShape(..) => {
                return vec![
                    it(0, "Edge", m == SelMode::Edge, Act::Mode(SelMode::Edge)),
                    it(1, "Object", m == SelMode::Object, Act::Mode(SelMode::Object)),
                    it(2, "Material", false, Act::Material),
                    it(4, "Face", m == SelMode::Face, Act::Mode(SelMode::Face)),
                    it(6, "Vertex", m == SelMode::Vertex, Act::Mode(SelMode::Vertex)),
                ];
            }
            Ctx::SdfConvert(..) => {
                return vec![
                    it(0, "To Edges", false, Act::Convert(SelMode::Edge)),
                    it(1, "To Object", false, Act::Convert(SelMode::Object)),
                    it(4, "To Faces", false, Act::Convert(SelMode::Face)),
                    it(6, "To Corners", false, Act::Convert(SelMode::Vertex)),
                ];
            }
            Ctx::SdfTools(..) if m == SelMode::Edge => {
                let chamfer = st.sdf_chamfer;
                return vec![
                    it(0, "Bevel", !chamfer, Act::SdfEdgeKind(false)),
                    it(1, "Chamfer", chamfer, Act::SdfEdgeKind(true)),
                    it(3, "Same on all 12", false, Act::SdfSameAll),
                    it(4, "Sharp", false, Act::SdfSharp),
                    it(5, "Knife", st.sdf_knife, Act::SdfKnife),
                    it(6, "Deselect", false, Act::Deselect),
                    it(7, "Frame", false, Act::Frame),
                ];
            }
            Ctx::SdfTools(..) if m == SelMode::Face => {
                return vec![
                    it(0, "Reset faces", false, Act::SdfReset),
                    it(2, "Extrude", false, Act::SdfExtrude),
                    it(1, "Knife", st.sdf_knife, Act::SdfKnife),
                    it(4, "Back to a box", false, Act::SdfBox),
                    it(6, "Deselect", false, Act::Deselect),
                    it(7, "Frame", false, Act::Frame),
                ];
            }
            Ctx::SdfTools(..) if m == SelMode::Vertex => {
                return vec![
                    it(4, "Back to a box", false, Act::SdfBox),
                    it(6, "Deselect", false, Act::Deselect),
                    it(7, "Frame", false, Act::Frame),
                ];
            }
            Ctx::SdfTools(id, n) => {
                let mode = st.doc.feature(id).and_then(crate::sdf::scene_of).and_then(|s| s.node(n)).map(|x| x.combine.mode);
                return vec![
                    it(2, "Material", false, Act::Material),
                    it(1, "Add", mode == Some(M::Add), Act::SdfMode(M::Add)),
                    it(0, "Carve", mode == Some(M::Carve), Act::SdfMode(M::Carve)),
                    it(3, "Intersect", mode == Some(M::Intersect), Act::SdfMode(M::Intersect)),
                    it(4, "Frame", false, Act::Frame),
                    it(5, "Delete", false, Act::Delete),
                    it(6, "Duplicate", false, Act::Duplicate),
                    it(7, "Turn off", false, Act::TurnOff),
                ];
            }
            Ctx::Empty => {
                return vec![
                    it(0, "Cube", false, Act::SdfPlace(K::Box)),
                    it(1, "Cylinder", false, Act::SdfPlace(K::Cylinder)),
                    it(2, "Sphere", false, Act::SdfPlace(K::Sphere)),
                    it(3, "Capsule", false, Act::SdfPlace(K::Capsule)),
                    it(4, "Frame all", false, Act::FrameAll),
                    it(5, "Torus", false, Act::SdfPlace(K::Torus)),
                    it(6, "Snap", st.settings.snap, Act::Snap),
                ];
            }
            _ => {}
        }
    }
    match ctx {
        // Shift + right: the tools of the mode, laid out as the Poly tab's
        // where they are the same tool (Extrude up and Inset right on
        // faces, the Knife up right, Bridge down, Sub down and Add left on
        // an object)
        Ctx::Tools => match st.sel_mode {
            SelMode::Object => {
                let op = st.selection.iter().filter_map(|id| st.doc.feature(*id)).find(|f| f.is_solid()).map(|f| f.op);
                vec![
                    it(0, "Knife", false, Act::Knife),
                    it(1, "Shell", false, Act::Shell),
                    it(2, "Mirror", st.target_sym().is_some(), Act::MirrorPicked),
                    it(3, "Array", false, Act::Array),
                    it(4, "Sub", op == Some(Op::Carve), Act::SetOp(Op::Carve)),
                    it(5, "Intersect", op == Some(Op::Intersect), Act::SetOp(Op::Intersect)),
                    it(6, "Add", op == Some(Op::Add), Act::SetOp(Op::Add)),
                    it(7, "Duplicate", false, Act::Duplicate),
                ]
            }
            SelMode::Edge => {
                let mut v = vec![
                    it(0, "Fillet", false, Act::Fillet),
                    it(1, "Knife", false, Act::Knife),
                    it(2, "Chamfer", false, Act::Chamfer),
                    it(4, "Edge loop", false, Act::Loop),
                    it(5, "Delete", false, Act::Delete),
                    it(7, "Deselect", false, Act::Deselect),
                ];
                if !st.border_edges_picked().is_empty() {
                    v.push(it(3, "Fill hole", false, Act::FillHole));
                }
                if st.reference.is_some() {
                    v.push(it(6, "Fit to scan", false, Act::FitScan));
                }
                v
            }
            SelMode::Face => vec![
                it(0, "Extrude", false, Act::Extrude),
                it(1, "Knife", false, Act::Knife),
                it(2, "Inset", false, Act::Inset),
                it(3, "Shell", false, Act::Shell),
                it(4, "Bridge", false, Act::Bridge),
                it(5, "Delete", false, Act::Delete),
                it(6, "Duplicate", false, Act::Duplicate),
                it(7, "Deselect", false, Act::Deselect),
            ],
            SelMode::Vertex => {
                let mut v = vec![it(0, "Fillet", false, Act::Fillet), it(1, "Knife", false, Act::Knife), it(7, "Deselect", false, Act::Deselect)];
                // a sketch's or a path's corner: its chamfer too
                if st.profile_corner_state().is_some() {
                    v.push(it(2, "Chamfer", false, Act::Chamfer));
                }
                v
            }
        },
        Ctx::StepTools(id) => {
            let on = st.doc.feature(id).map(|f| f.visible).unwrap_or(true);
            vec![
                it(0, if on { "Turn off" } else { "Turn on" }, false, Act::TurnOff),
                it(2, "Back to here", false, Act::Marker),
                it(4, "Frame", false, Act::Frame),
                it(5, "Delete", false, Act::Delete),
            ]
        }
        // Ctrl + right: Maya's Convert Selection
        Ctx::Convert => {
            let mut v = vec![
                it(0, "To Edges", false, Act::Convert(SelMode::Edge)),
                it(1, "To Object", false, Act::Convert(SelMode::Object)),
                it(4, "To Faces", false, Act::Convert(SelMode::Face)),
                it(6, "To Vertices", false, Act::Convert(SelMode::Vertex)),
            ];
            if st.sel_mode == SelMode::Edge {
                v.push(it(2, "To Edge Loop", false, Act::Loop));
            }
            v
        }
        // on the part, the four modes and the materials, as in Maya
        // (Romain 23 nov., 21 h 03: "Vertex : Gauche, Face : Bas, Edge :
        // haut, Matériau : Droite"), Object NE
        Ctx::Shape(_) | Ctx::SdfShape(..) | Ctx::SdfTools(..) | Ctx::SdfConvert(..) | Ctx::Step(_) | Ctx::Edge | Ctx::Face => {
            let m = st.sel_mode;
            let mut v = vec![
                it(0, "Edge", m == SelMode::Edge, Act::Mode(SelMode::Edge)),
                it(1, "Object", m == SelMode::Object, Act::Mode(SelMode::Object)),
                it(2, "Material", false, Act::Material),
                it(4, "Face", m == SelMode::Face, Act::Mode(SelMode::Face)),
                it(6, "Vertex", m == SelMode::Vertex, Act::Mode(SelMode::Vertex)),
            ];
            // an open border picked: Fill hole at the bottom right
            if ctx == Ctx::Edge && !st.border_edges_picked().is_empty() {
                v.push(it(3, "Fill hole", false, Act::FillHole));
            }
            v
        }
        Ctx::Empty => vec![
            it(0, "Cube", st.tool == Tool::Create(PrimKind::Box), Act::Place(PrimKind::Box)),
            it(1, "Cylinder", st.tool == Tool::Create(PrimKind::Cylinder), Act::Place(PrimKind::Cylinder)),
            it(2, "Sketch", st.tool == Tool::Create(PrimKind::Profile), Act::Place(PrimKind::Profile)),
            it(3, "Path", st.tool == Tool::Create(PrimKind::Path), Act::Place(PrimKind::Path)),
            it(4, "Frame all", false, Act::FrameAll),
            it(5, "Mirror X", false, Act::Mirror),
            it(6, "Snap", st.settings.snap, Act::Snap),
        ],
    }
}

fn run(st: &mut AppState, act: Act, ctx: Ctx, at: [f32; 2]) {
    match act {
        Act::Material => {}
        Act::ToggleCarve => {
            if let Ctx::Shape(id) = ctx {
                let op = if st.doc.feature(id).map(|f| f.op == Op::Carve).unwrap_or(false) { Op::Add } else { Op::Carve };
                st.set_op(id, op);
            }
        }
        Act::Frame => st.frame_selection(),
        Act::FrameAll => st.frame_all(),
        Act::Mirror => {
            st.add_mirror(0);
        }
        Act::Delete => st.delete_selected(),
        Act::Hide => {
            if let Ctx::Shape(id) = ctx {
                st.toggle_visible(id);
                st.selection.retain(|x| *x != id);
            }
        }
        Act::Duplicate => st.duplicate_selected(),
        // as Ctrl + F and Ctrl + B: one step on all that is picked
        Act::Fillet => st.make_fillet(),
        Act::Chamfer => st.make_bevel(),
        Act::Knife => st.arm_knife(Tool::Knife),
        Act::Shell => {
            st.add_shell();
        }
        Act::MirrorPicked => st.mirror_selected(),
        Act::Array => {
            st.add_array();
        }
        Act::SetOp(op) => {
            let ids: Vec<FeatureId> = st.selection.iter().copied().filter(|id| st.doc.feature(*id).map(|f| f.is_solid()).unwrap_or(false)).collect();
            if !ids.is_empty() {
                st.set_ops(&ids, op);
            }
        }
        Act::Bridge => {
            st.add_bridge();
        }
        Act::Loop => st.loops_of_picked(),
        Act::FitScan => {
            st.fit_round_to_scan();
            st.edge_sel.clear();
        }
        Act::Extrude => st.arm_push(crate::state::PushKind::Extrude, Some(at)),
        Act::Inset => st.arm_push(crate::state::PushKind::Inset, Some(at)),
        Act::FillHole => {
            let at = st.border_edges_picked();
            st.fill_holes(at);
        }
        Act::Deselect => {
            st.edge_sel.clear();
            st.face_sel.clear();
            st.vert_sel.clear();
            st.sdf_verts.clear();
            st.sdf_edges.clear();
            st.sdf_faces.clear();
            st.sdf_cells.clear();
        }
        // (the SDF tab's parts through the same call)
        Act::Convert(m) => st.convert_selection(m),
        Act::SdfEdgeKind(chamfer) => {
            st.sdf_chamfer = chamfer;
            let all = st.sdf_edges.clone();
            st.sdf_cube_edit(if chamfer { "Chamfer edge" } else { "Bevel edge" }, false, |s| {
                for g in &all {
                    let v = s.edge_radius(*g).abs();
                    s.set_edge(*g, if chamfer { -v } else { v });
                }
            });
        }
        Act::SdfKnife => {
            if st.sdf_knife {
                st.end_sdf_knife();
            } else {
                st.arm_sdf_knife();
            }
        }
        Act::SdfExtrude => st.sdf_extrude_picked(),
        Act::SdfSharp => {
            let all = st.sdf_edges.clone();
            st.sdf_cube_edit("Sharp edge", false, |s| {
                for g in &all {
                    s.set_edge(*g, 0.0);
                }
            });
        }
        Act::SdfSameAll => {
            let Some(e) = st.sdf_edge() else { return };
            let v = st.sdf_cube().map(|c| c.2.edge_radius(e)).unwrap_or(0.0);
            st.sdf_cube_edit("Same on all edges", false, |s| {
                for k in 0..12 {
                    s.set_edge(k, v);
                }
            });
        }
        Act::SdfReset => {
            let all = st.sdf_faces.clone();
            st.sdf_cube_edit("Reset face", false, |s| {
                let mut k = s.cage.unwrap_or_default();
                for g in &all {
                    k.moves[*g] = 0.0;
                    k.scales[*g] = 1.0;
                }
                s.cage = Some(k);
            });
        }
        Act::SdfBox => {
            st.sdf_cube_edit("Back to a box", false, |s| s.cage = None);
        }
        Act::ObjectMode => st.set_sel_mode(SelMode::Object),
        Act::Mode(m) => st.set_sel_mode(m),
        Act::Place(k) => st.arm(k),
        Act::Snap => st.settings.snap = !st.settings.snap,
        Act::TurnOff => match ctx {
            Ctx::Step(id) | Ctx::StepTools(id) => st.toggle_op(id),
            Ctx::SdfShape(id, n) | Ctx::SdfTools(id, n) | Ctx::SdfConvert(id, n) => st.toggle_item(crate::common::Item::Shape(id, n)),
            _ => {}
        },
        Act::SdfPlace(k) => st.sdf_arm_or_add(k),
        Act::SdfMode(m) => {
            st.sdf.mode = m;
            st.sdf_edit_node(&format!("Make it {}", m.label()), |n| n.combine.mode = m);
        }
        Act::Marker => {
            if let Ctx::Step(id) | Ctx::StepTools(id) = ctx {
                if let Some(el) = st.owner_of(id) {
                    let n = st.element_ops(el).iter().position(|x| *x == id).map(|i| i + 1).unwrap_or(0);
                    st.set_marker(el, n);
                }
            }
        }
    }
}

/// Open menu.
pub struct Menu {
    pub center: [f32; 2],
    pub pointer: [f32; 2],
    pub hover: Option<u8>,
    pub ctx: Ctx,
    pub t0: f64,
    pub shown: bool,
    /// Material arc: when it opened, and the ball under the pointer.
    pub arc: Option<f64>,
    pub ball: Option<usize>,
}

/// After a flick: the chosen item alone, fading out.
pub struct Flash {
    pub center: [f32; 2],
    pub dir: u8,
    pub label: &'static str,
    pub t: f64,
}

#[derive(Default)]
pub struct Marking {
    pub menu: Option<Menu>,
    pub flash: Option<Flash>,
}

impl Marking {
    pub fn is_open(&self) -> bool {
        self.menu.is_some()
    }
}

fn dir_of(dx: f32, dy: f32) -> u8 {
    let a = dx.atan2(-dy); // 0 = up, clockwise
    let d = (a / (std::f32::consts::PI / 4.0)).round() as i32;
    ((d + 8) % 8) as u8
}

/// Centre of ball `k` of `n` on the material arc (right of the menu).
fn ball_at(c: Pos2, k: usize, n: usize) -> Pos2 {
    let t = if n <= 1 { 0.5 } else { k as f32 / (n - 1) as f32 };
    let a = (t - 0.5) * ARC_SPREAD;
    pos2(c.x + a.cos() * ARC_R, c.y + a.sin() * ARC_R * 0.86)
}

/// Where the arc's balls start: the Material item.
fn arc_from(c: Pos2) -> Pos2 {
    pos2(c.x + RADIUS, c.y)
}

/// What is under the pointer; picks it as a click would (keeping what is
/// picked when it is part of it).
fn context_at(st: &mut AppState, p: [f32; 2], shift: bool, ctrl: bool) -> Ctx {
    if st.tool != Tool::Select {
        return Ctx::Empty;
    }
    // the SDF tab: the shape under the pointer, picked as a click would
    // (in a Cube's parts mode the part there too, kept when it is picked)
    if st.workspace == crate::workspace::Workspace::Sdf {
        let part = st.sdf_parts_mode().then(|| st.sdf_part_under(p)).flatten();
        let got = part.map(|(id, n, _)| (id, n)).or_else(|| st.sdf_pick_at(p));
        if let Some((id, n)) = got {
            if let Some((_, _, k)) = part {
                let picked = st.sdf_sel == Some((id, n)) && match st.sel_mode {
                    SelMode::Vertex => st.sdf_verts.contains(&k),
                    SelMode::Edge => st.sdf_edges.contains(&k),
                    _ => st.sdf_faces.contains(&k),
                };
                if !picked {
                    st.sdf_part_click(p, false, false);
                }
            } else {
                st.sdf_sel = Some((id, n));
                st.selection = vec![id];
            }
            return match (shift, ctrl) {
                (_, true) => Ctx::SdfConvert(id, n),
                (true, false) => Ctx::SdfTools(id, n),
                _ => Ctx::SdfShape(id, n),
            };
        }
        return Ctx::Empty;
    }
    if st.workspace == crate::workspace::Workspace::Forme && (shift || ctrl) {
        return forme_context(st, p, ctrl);
    }
    match st.sel_mode {
        SelMode::Edge => {
            if let Some(e) = st.pick_edge(p) {
                let r = st.edge_ref(e);
                let picked = r.map(|r| st.edge_sel.iter().any(|x| x.key() == r.key() && x.at.distance(r.at) < 1e-3)).unwrap_or(false);
                if !picked {
                    st.click_edge(Some(e), false, false);
                }
                return Ctx::Edge;
            }
        }
        SelMode::Face => {
            if let Some(h) = st.pick_at(p) {
                let picked = st.face_sel.iter().any(|x| st.model_face_of(x) == Some(h.face));
                if !picked {
                    st.click_face(Some(p), false, false);
                }
                if !st.face_sel.is_empty() {
                    return Ctx::Face;
                }
            }
        }
        _ => {}
    }
    let id = st.pick_path(p).or_else(|| st.pick_at(p).and_then(|h| st.feature_of_face(h.face)));
    match id {
        Some(id) => {
            if !st.selection.contains(&id) {
                st.select(Some(id), false);
            } else {
                // part of a multiple selection: it becomes the active one
                st.selection.retain(|x| *x != id);
                st.selection.push(id);
            }
            if st.doc.feature(id).map(|f| f.is_solid()).unwrap_or(false) {
                Ctx::Shape(id)
            } else {
                Ctx::Step(id)
            }
        }
        None => Ctx::Empty,
    }
}

/// The Forme tab's Shift + right (the mode's tools) and Ctrl + right
/// (convert): what is under the pointer is picked first as a click would,
/// unless it is already part of what is picked (the menu then works on all
/// of it). With nothing under the pointer and nothing picked, the scene's
/// menu.
fn forme_context(st: &mut AppState, p: [f32; 2], convert: bool) -> Ctx {
    let mut step = None;
    match st.sel_mode {
        SelMode::Vertex => {
            if let Some(v) = st.pick_vertex(p) {
                if !st.vert_sel.iter().any(|q| q.distance(v) < 1e-3) {
                    st.click_vertex(Some(v), false, false);
                }
            }
        }
        SelMode::Edge => {
            if let Some(e) = st.pick_edge(p) {
                let r = st.edge_ref(e);
                let picked = r.map(|r| st.edge_sel.iter().any(|x| x.key() == r.key() && x.at.distance(r.at) < 1e-3)).unwrap_or(false);
                if !picked {
                    st.click_edge(Some(e), false, false);
                }
            }
        }
        SelMode::Face => {
            if let Some(h) = st.pick_at(p) {
                if !st.face_sel.iter().any(|x| st.model_face_of(x) == Some(h.face)) {
                    st.click_face(Some(p), false, false);
                }
            }
        }
        SelMode::Object => {
            let under = st.pick_path(p).or_else(|| st.pick_at(p).and_then(|h| st.feature_of_face(h.face)));
            if let Some(id) = under {
                // the selected operation's own faces: its menu
                let own = st.single().map(|f| f.id == id && !f.is_solid()).unwrap_or(false);
                if own {
                    step = Some(id);
                } else {
                    // its element, whole (a closed group, an Object), as a
                    // click takes it
                    let el = st.element_of(id);
                    if !st.selection.contains(&el) {
                        st.click_shape(Some(el), false, false);
                    }
                }
            }
        }
    }
    let nothing = st.selection.is_empty() && st.edge_sel.is_empty() && st.face_sel.is_empty() && st.vert_sel.is_empty();
    match (nothing, convert, step) {
        (true, ..) => Ctx::Empty,
        (_, true, _) => Ctx::Convert,
        (_, _, Some(id)) => Ctx::StepTools(id),
        _ => Ctx::Tools,
    }
}

/// Viewport input, before the tools. Returns true when the menu takes the
/// pointer this frame (the viewport then ignores it).
pub fn input(ctx: &egui::Context, st: &mut AppState, rect: Rect) -> bool {
    let now = st.now;
    let (pos, pressed, down, alt, shift, ctrl) = ctx.input(|i| {
        (
            i.pointer.interact_pos().or(i.pointer.hover_pos()),
            i.pointer.button_pressed(egui::PointerButton::Secondary),
            i.pointer.button_down(egui::PointerButton::Secondary),
            i.modifiers.alt,
            i.modifiers.shift,
            i.modifiers.ctrl || i.modifiers.command,
        )
    });
    if st.marking.flash.as_ref().map(|f| now - f.t < FLASH).unwrap_or(false) {
        ctx.request_repaint();
    }
    let Some(pos) = pos else { return st.marking.is_open() };
    let p = [pos.x, pos.y];

    if st.marking.menu.is_none() {
        // only over the 3D view itself (not a panel), no gesture under way
        let in_view = rect.contains(pos) && ctx.layer_id_at(pos).map(|l| l.order == Order::Background).unwrap_or(false);
        let busy = st.drag.is_some() || st.creation.is_some() || st.sketch.is_some() || st.push.is_some() || st.round_drag.is_some() || st.face_drag.is_some() || st.marquee.is_some() || matches!(st.tool, Tool::Knife | Tool::Point);
        if pressed && in_view && !alt && !busy {
            let c = context_at(st, p, shift, ctrl);
            st.marking.menu = Some(Menu { center: p, pointer: p, hover: None, ctx: c, t0: now, shown: false, arc: None, ball: None });
            ctx.request_repaint();
            return true;
        }
        return false;
    }

    // open: follow the pointer, run the item on release
    let mat_dir = {
        let mctx = st.marking.menu.as_ref().unwrap().ctx;
        items(st, mctx).into_iter().find(|i| i.act == Act::Material).map(|i| i.dir)
    };
    let menu = st.marking.menu.as_mut().unwrap();
    menu.pointer = p;
    let c = pos2(menu.center[0], menu.center[1]);
    let (dx, dy) = (p[0] - c.x, p[1] - c.y);
    let dist = dx.hypot(dy);
    menu.hover = if dist > DEAD { Some(dir_of(dx, dy)) } else { None };
    if !menu.shown && now - menu.t0 >= DELAY {
        menu.shown = true;
    }
    // the material arc: opens when the pointer reaches the Material item
    if let Some(md) = mat_dir {
        if menu.arc.is_none() && menu.hover == Some(md) && dist > RADIUS * 0.7 {
            menu.arc = Some(now);
            menu.shown = true;
        }
        if menu.arc.is_some() && dist < DEAD {
            menu.arc = None;
        }
        menu.ball = None;
        if menu.arc.is_some() {
            let n = MATERIAL_COUNT;
            let mut best = (BALL + 8.0, None);
            for k in 0..n {
                let d = ball_at(c, k, n).distance(pos);
                if d < best.0 {
                    best = (d, Some(k));
                }
            }
            menu.ball = best.1;
        }
    }
    if ctx.input(|i| i.key_pressed(egui::Key::Escape)) {
        st.marking.menu = None;
        return true;
    }
    if !down {
        let menu = st.marking.menu.take().unwrap();
        if let Some(k) = menu.ball {
            match menu.ctx {
                Ctx::Shape(id) | Ctx::Step(id) => {
                    let el = st.paint_owner(st.element_of(id));
                    st.drop_material(crate::state::DropTarget::Shape(el), k as u32);
                }
                Ctx::SdfShape(id, n) | Ctx::SdfTools(id, n) => st.set_shape_material(id, n, k as u32),
                _ => st.apply_material(k as u32),
            }
        } else if let Some(d) = menu.hover {
            if let Some(item) = items(st, menu.ctx).into_iter().find(|i| i.dir == d && i.act != Act::Material) {
                if !menu.shown {
                    st.marking.flash = Some(Flash { center: menu.center, dir: d, label: item.label, t: now });
                }
                run(st, item.act, menu.ctx, menu.pointer);
            }
        }
    }
    ctx.request_repaint();
    true
}

/// Rectangle of an item's pill: the side items grow away from the centre.
fn pill_rect(p: &Painter, c: Pos2, dir: u8, label: &str) -> (Rect, std::sync::Arc<egui::Galley>) {
    let a = dir as f32 * std::f32::consts::PI / 4.0;
    let at = pos2(c.x + a.sin() * RADIUS, c.y - a.cos() * RADIUS * 0.82);
    let g = p.layout_no_wrap(label.to_string(), medium(12.0), Color32::WHITE);
    let (pw, ph) = (g.size().x + 18.0, g.size().y + 8.0);
    let x0 = if a.sin() > 0.3 {
        at.x - 8.0
    } else if a.sin() < -0.3 {
        at.x - pw + 8.0
    } else {
        at.x - pw * 0.5
    };
    (Rect::from_min_size(pos2(x0, at.y - ph * 0.5), vec2(pw, ph)), g)
}

/// The lit item: WZX Engine's yellow.
const LIT: Color32 = Color32::from_rgb(255, 226, 102);

fn draw_pill(p: &Painter, r: Rect, g: std::sync::Arc<egui::Galley>, hot: bool, alpha: f32) {
    let f = |c: Color32| c.gamma_multiply(alpha);
    p.rect(
        r,
        r.height() * 0.5,
        f(if hot { LIT } else { Color32::from_rgba_unmultiplied(34, 36, 42, 236) }),
        Stroke::new(1.0, f(if hot { LIT } else { Color32::from_rgba_unmultiplied(110, 114, 124, 200) })),
        egui::StrokeKind::Inside,
    );
    let col = if hot { Color32::from_rgb(28, 28, 30) } else { Color32::from_rgb(228, 228, 232) };
    p.galley_with_override_text_color(pos2(r.min.x + 9.0, r.center().y - g.size().y * 0.5), g, f(col));
}

fn ease_out(t: f32) -> f32 {
    let t = t.clamp(0.0, 1.0);
    1.0 - (1.0 - t).powi(3)
}

pub fn draw(ctx: &egui::Context, st: &AppState) {
    let p = ctx.layer_painter(LayerId::new(Order::Tooltip, Id::new("marking-menu")));
    let now = st.now;
    if let Some(f) = &st.marking.flash {
        let t = (now - f.t) as f32;
        if (0.0..FLASH as f32).contains(&t) {
            let alpha = 1.0 - t / FLASH as f32;
            let c = pos2(f.center[0], f.center[1]);
            let (r, g) = pill_rect(&p, c, f.dir, f.label);
            p.line_segment([c, r.center()], Stroke::new(1.2, LIT.gamma_multiply(alpha * 0.8)));
            p.circle_filled(c, 4.0, Color32::from_rgb(236, 236, 226).gamma_multiply(alpha * 0.8));
            draw_pill(&p, r, g, true, alpha);
        }
    }
    let Some(m) = &st.marking.menu else { return };
    if !m.shown {
        return;
    }
    let c = pos2(m.center[0], m.center[1]);
    let pointer = pos2(m.pointer[0], m.pointer[1]);
    p.circle_filled(c, 4.5, Color32::from_rgba_unmultiplied(236, 236, 226, 200));
    p.circle_stroke(c, DEAD, Stroke::new(1.0, Color32::from_rgba_unmultiplied(236, 236, 226, 70)));
    if m.hover.is_some() {
        p.line_segment([c, pointer], Stroke::new(1.2, LIT.gamma_multiply(0.8)));
    }
    p.text(c + vec2(0.0, DEAD + 6.0), Align2::CENTER_TOP, m.ctx.title(), regular(11.0), Color32::from_rgba_unmultiplied(236, 236, 226, 170));
    for item in items(st, m.ctx) {
        let label = if item.checked { format!("• {}", item.label) } else { item.label.to_string() };
        let (r, g) = pill_rect(&p, c, item.dir, &label);
        let hot = m.hover == Some(item.dir) && m.ball.is_none();
        draw_pill(&p, r, g, hot || (item.act == Act::Material && m.arc.is_some()), 1.0);
    }
    // the material arc: the balls come out one by one
    if let Some(t0) = m.arc {
        let cur = match m.ctx {
            Ctx::Shape(id) | Ctx::Step(id) => st.doc.feature(st.paint_owner(st.element_of(id))).map(|f| f.material as usize),
            Ctx::SdfShape(id, n) => Some(st.item_material(crate::common::Item::Shape(id, n)) as usize),
            _ => None,
        };
        let n = MATERIALS.len();
        for k in 0..n {
            let mat = st.look(k as u32);
            let e = ease_out(((now - t0 - k as f64 * 0.0125) / 0.09) as f32);
            if e <= 0.0 {
                continue;
            }
            let from = arc_from(c);
            let q = from + (ball_at(c, k, n) - from) * e;
            let hot = m.ball == Some(k);
            let r = BALL * e * if hot { 1.3 } else { 1.0 };
            p.circle_filled(q + vec2(0.0, 1.5), r + 1.5, Color32::from_black_alpha((90.0 * e) as u8));
            crate::ui::material_ball(&p, q, r, &mat);
            let ring = if hot { LIT } else if cur == Some(k) { Color32::WHITE } else { Color32::from_rgba_unmultiplied(110, 114, 124, 200) };
            p.circle_stroke(q, r, Stroke::new(if hot || cur == Some(k) { 2.0 } else { 1.0 }, ring.gamma_multiply(e)));
            if hot {
                p.text(q + vec2(0.0, -r - 6.0), Align2::CENTER_BOTTOM, MATERIALS[k].name, medium(12.0), Color32::from_rgb(236, 236, 226));
            }
        }
    }
}
