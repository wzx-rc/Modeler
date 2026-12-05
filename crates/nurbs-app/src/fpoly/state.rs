//! The app's state: the scene, the selection, the gestures, undo.

use crate::fpoly::pick::{pick_mesh, ray_hit, ray_hit_except, seg_dist, visible, PickMesh};
use crate::fpoly::scene::{edges_of_pairs, pairs_of_edges, BevelMod, BoolMod, Eval, Scene, Step};
use forme_poly::history::{self as hist, CutPt, EditOp, Made};
use forme_poly::bevel::BevelOptions;
use forme_poly::mesh::{self, ekey, Mesh};
use forme_poly::ops;
use forme_poly::Op;
use glam::{DMat3, DQuat, DVec3, Vec2, Vec3};
use crate::camera::OrbitCamera;
use crate::view::View;
use std::collections::{HashMap, HashSet};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Object,
    Vertex,
    Edge,
    Face,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Tool {
    Select,
    Move,
    Rotate,
    Scale,
    Cut,
    /// A primitive to place: it follows the pointer on the faces and the
    /// ground, a click (or the button let go) puts it there.
    Create(Prim),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Prim {
    Cube,
    Cylinder,
    Sphere,
    Plane,
}

impl Prim {
    pub fn name(self) -> &'static str {
        match self {
            Prim::Cube => "Cube",
            Prim::Cylinder => "Cylinder",
            Prim::Sphere => "Sphere",
            Prim::Plane => "Plane",
        }
    }

    /// Its mesh, the base's centre at the origin, Y up.
    pub fn mesh(self) -> Mesh {
        match self {
            Prim::Cube => mesh::cube(20.0, 20.0, 20.0),
            Prim::Cylinder => mesh::cylinder(10.0, 20.0, 32),
            Prim::Sphere => mesh::sphere(10.0, 32, 16),
            Prim::Plane => mesh::plane(30.0, 1),
        }
    }
}

/// The gizmo's handles: 0 1 2 an arrow, 3 its centre (free in the view's
/// plane), 4 5 6 the square of the plane square to X, Y, Z; then a ring
/// round X, Y, Z (Rotate) and a cube along X, Y, Z or the middle one for
/// all three (Scale).
pub const H_FREE: usize = 3;
pub const H_PLANE: usize = 4;
pub const H_ROT: usize = 10;
pub const H_SCALE: usize = 20;
pub const H_SCALE_ALL: usize = 23;
/// R's side squares (the common manipulator's, Forme's): 30 + 2 a + (the
/// + side), the side across staying.
pub const H_SIDE: usize = 30;
const AXES: [DVec3; 3] = [DVec3::X, DVec3::Y, DVec3::Z];

/// The manipulator's frame (Maya's Axis Orientation, W, E or R held with a
/// left click): the world's, the object's own, or the picked components'
/// (Y along their normal).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Orient {
    World,
    Object,
    Component,
}

impl Orient {
    pub fn name(self) -> &'static str {
        match self {
            Orient::World => "World",
            Orient::Object => "Object",
            Orient::Component => "Component",
        }
    }
}

/// A handle id as the common manipulator's part, and back.
pub fn part_of(h: usize) -> Option<crate::gizmo::Part> {
    use crate::gizmo::Part;
    Some(match h {
        0..=2 => Part::Axis(h),
        H_FREE => Part::Free,
        x if (H_PLANE..H_PLANE + 3).contains(&x) => Part::Plane(x - H_PLANE),
        x if (H_ROT..H_ROT + 3).contains(&x) => Part::Rot(x - H_ROT),
        H_SCALE_ALL => Part::ScaleAll,
        x if (H_SIDE..H_SIDE + 6).contains(&x) => Part::Side((x - H_SIDE) / 2, (x - H_SIDE) % 2 == 1),
        _ => return None,
    })
}

pub fn handle_of(x: crate::gizmo::Part) -> usize {
    use crate::gizmo::Part;
    match x {
        Part::Axis(a) => a,
        Part::Free => H_FREE,
        Part::Plane(n) => H_PLANE + n,
        Part::Rot(a) => H_ROT + a,
        Part::ScaleAll => H_SCALE_ALL,
        Part::Side(a, pos) => H_SIDE + a * 2 + pos as usize,
    }
}

/// A frame from its Y and a way for its X (made square to Y).
fn frame_from(y: DVec3, x: DVec3) -> DQuat {
    let y = y.normalize_or_zero();
    if y.length() < 0.5 {
        return DQuat::IDENTITY;
    }
    let mut x = x - y * x.dot(y);
    if x.length() < 1e-6 {
        let w = if y.x.abs() < 0.9 { DVec3::X } else { DVec3::Z };
        x = w - y * w.dot(y);
    }
    let x = x.normalize();
    let z = x.cross(y).normalize();
    DQuat::from_mat3(&DMat3::from_cols(x, y, z)).normalize()
}

/// A primitive being placed: its object once it shows, the scene before.
#[derive(Clone, Debug)]
pub struct Placing {
    pub prim: Prim,
    pub obj: u32,
    pub before: Scene,
}

/// What is under the pointer.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Hover {
    None,
    Object(u32),
    Face(u32, usize),
    /// An edge (object, a, b) and where along it (from a).
    Edge(u32, u32, u32, f32),
    Vertex(u32, u32),
}

/// The last operation, still open to the middle button (Maya's in-view
/// editor: a drag left / right sets its size, up / down its segments).
#[derive(Clone, Debug)]
///
/// Each is a step of the object's history (`key`, `EditMod`): changing it
/// sets that step again, the steps before it are not made again.
pub enum Last {
    Bevel { obj: u32 },
    Inset { obj: u32, key: u32, t: f64 },
    Extrude { obj: u32, key: u32, d: f64 },
    /// Border edges extruded (Ctrl + E or Shift + drag in Edge mode).
    EdgeExtrude { obj: u32, key: u32, d: f64 },
    /// Connect (Shift + C): the picked edges (or points: `vertex`) joined
    /// across their faces.
    Connect { obj: u32, key: u32, vertex: bool, segs: usize, slide: f64 },
    /// Bridge (Shift + B): two faces, or two runs of border edges.
    Bridge { obj: u32, key: u32, div: usize },
    /// Merge (Shift + M): points within `tol` made one (Vertex mode), or
    /// each connected piece of the picked edges or faces.
    Merge { obj: u32, key: u32, tol: f64, span: f64, pieces: bool },
}

impl Last {
    /// The object and the history step it is.
    pub fn step(&self) -> Option<(u32, u32)> {
        match *self {
            Last::Bevel { .. } => None,
            Last::Inset { obj, key, .. } | Last::Extrude { obj, key, .. } | Last::EdgeExtrude { obj, key, .. } | Last::Connect { obj, key, .. } | Last::Bridge { obj, key, .. } | Last::Merge { obj, key, .. } => Some((obj, key)),
        }
    }
}

#[derive(Clone, Debug)]
pub enum Drag {
    Marquee { start: Vec2 },
    /// The move gizmo's arrow `axis` (3: free in the view's plane).
    /// `before` is the scene for undo, `orig` the whole objects moved as
    /// they were. In a component mode the points (`verts`, at `from`) are moved
    /// by a Move step of the object's history (`key`, made once the
    /// pointer really moves: a click on the gizmo adds nothing); a whole
    /// object is moved with its history (`Object::transform`).
    Gizmo { axis: usize, start: Vec2, before: Scene, orig: Vec<crate::fpoly::scene::Object>, verts: Vec<(u32, Vec<u32>)>, objs: Vec<u32>, moved: DVec3, label: &'static str, rot: DQuat, from: Vec<DVec3>, refs: Vec<hist::VRef>, key: Option<u32>, pivot: DVec3 },
    /// Shift + drag on faces: extruded along their normal (its step `key`,
    /// turned off while the pointer is back where it began).
    Extrude { obj: u32, key: u32, start: Vec2, per_mm: Vec2, scene_before: Scene, picked: Picked },
    /// The extrusion's arrow (Forme's) dragged: its depth from `d0`, the
    /// pointer's travel along the arrow on screen (`per_mm` points a mm).
    Arrow { start: Vec2, d0: f64, per_mm: Vec2, scene_before: Scene },
    /// The middle button on the last operation.
    MidEdit { start: Vec2, width0: f64, seg0: usize, scene_before: Scene, shift: bool },
}

pub struct Marking {
    pub at: Vec2,
    pub opened: f64,
    /// Maya's three menus: the right button alone the components, with
    /// Shift the tools, with Ctrl the conversions.
    pub kind: MarkKind,
    /// The object under the pointer when it opened (Maya: a component
    /// mode chosen there is that object's).
    pub over: Option<u32>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum MarkKind {
    Select,
    Tools,
    Convert,
    /// W, E or R held with a left click: the manipulator's frame.
    Orient,
}

/// A button held in the view: where and how it began, what it became.
#[derive(Clone, Debug)]
pub struct Press {
    pub button: u8,
    pub at: Vec2,
    pub shift: bool,
    pub ctrl: bool,
    pub alt: bool,
    pub moved: bool,
    pub gesture: Gesture,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Gesture {
    /// A click, or a rectangle once it moves.
    Pending,
    Marquee,
    Nav,
    Gizmo,
    Extrude,
    Mid,
    Marking,
    /// A primitive held on the faces until the button is let go.
    Place,
    /// Target Weld: a point or an edge dragged onto another.
    Weld,
    None,
}

pub struct CutState {
    pub obj: u32,
    /// Its step in the object's history (one Multi-Cut, set again at each
    /// click; Backspace takes its last point back).
    pub key: u32,
    /// Its points, each named on the mesh as it was when clicked.
    pub pts: Vec<CutPt>,
    pub prev: Option<u32>,
    /// The chain's first point: a click back on it closes the chain.
    pub first: Option<u32>,
}

/// Where a Multi-Cut click lands: a vertex (caught within 10 points, as
/// Maya's), or a place along an edge.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum CutAt {
    Vertex(u32, u32),
    Edge(u32, u32, u32, f64),
}

impl CutAt {
    pub fn obj(&self) -> u32 {
        match *self {
            CutAt::Vertex(o, _) | CutAt::Edge(o, ..) => o,
        }
    }
    /// As `ops::cut_between` takes it: a vertex is (v, v, 0).
    pub fn abt(&self) -> (u32, u32, f64) {
        match *self {
            CutAt::Vertex(_, v) => (v, v, 0.0),
            CutAt::Edge(_, a, b, t) => (a, b, t),
        }
    }
}

pub struct Toast {
    pub text: String,
    pub error: bool,
    pub until: f64,
}

/// What is picked, kept with each undo step.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Picked {
    pub mode: Option<Mode>,
    pub sel_objs: Vec<u32>,
    pub active: Option<u32>,
    pub sel_faces: Vec<u32>,
    pub sel_edges: Vec<(u32, u32)>,
    pub sel_verts: Vec<u32>,
}

/// How far the pointer goes before a press on the gizmo is a move (points):
/// a click with a hand's tremor applies no modifier.
const DRAG_START: f32 = 4.0;

pub struct AppState {
    pub scene: Scene,
    pub evals: HashMap<u32, Eval>,
    pub rev: u64,
    eval_rev: u64,
    pub picks: Vec<PickMesh>,
    pub camera: OrbitCamera,
    pub screen: [f32; 2],
    pub mode: Mode,
    pub tool: Tool,
    pub sel_objs: Vec<u32>,
    /// The object whose components are picked.
    pub active: Option<u32>,
    pub sel_faces: Vec<u32>,
    pub sel_edges: Vec<(u32, u32)>,
    pub sel_verts: Vec<u32>,
    pub hover: Hover,
    /// Each step with what was picked then (Maya: Ctrl + Z after a bevel
    /// gives the edges back picked, Romain's 57 rim edges of 4 déc.).
    pub undo: Vec<(String, Scene, Picked)>,
    pub redo: Vec<(String, Scene, Picked)>,
    pub toast: Option<Toast>,
    pub last: Option<Last>,
    /// What was picked when the last operation was made or changed: its
    /// settings card shows while the pick stays so (Maya's in-view editor).
    pub last_picked: Option<Picked>,
    pub drag: Option<Drag>,
    pub marking: Option<Marking>,
    pub cut: Option<CutState>,
    /// Target Weld (Maya's): on, a point (or an edge) dragged onto another
    /// is welded there; `weld_from` the one being dragged.
    pub weld: bool,
    pub weld_from: Option<(u32, Hover)>,
    /// The manipulator's frame (Maya's Axis Orientation).
    pub orient: Orient,
    /// The handle clicked last (Maya: drawn yellow, the middle button then
    /// drags it from anywhere).
    pub gizmo_pick: Option<usize>,
    /// V held (Maya's point snap): a move lands on the point under the
    /// pointer.
    pub v_held: bool,
    /// W, E or R held (Maya: a left click then opens the frame's menu).
    pub wer_held: bool,
    pub now: f64,
    pub light: bool,
    pub readout: Option<String>,
    pub eval_ms: f64,
    /// The last frames' work (ms): evaluation, picking.
    pub stats: String,
    pub press: Option<Press>,
    pub xray: bool,
    pub help: bool,
    pub pointer: Vec2,
    /// Faces meeting past this (degrees) make a hard edge.
    pub hard_angle: f64,
    /// The scene the evaluation on screen was made from.
    eval_scene: Option<Scene>,
    pub placing: Option<Placing>,
    /// A primitive's chip is held (dragged from the panel onto the view).
    pub chip_drag: bool,
    /// The last bevel set stopped at its limit.
    pub stopped: bool,
    /// Isolate: the objects shown (None: all).
    pub isolate: Option<HashSet<u32>>,
    /// The Multi-Cut's loop shown under the pointer with Ctrl.
    pub loop_cache: Option<((u32, u32, u32, i64, u64), Vec<(DVec3, DVec3)>)>,
    /// Run inside the main app's Poly tab (`crate::fpoly::host`): its
    /// scene is the document's, its undo the document's.
    pub embedded: bool,
    /// Embedded: an undo step asked (its label, what was picked before),
    /// taken by the host when it writes the scene into the document.
    pub pending: Option<(String, Picked)>,
    /// Embedded: Ctrl + Z (true) or Ctrl + Y (false) asked of the host.
    pub host_undo: Option<bool>,
    /// The islands' top (points): under the main app's tabs when embedded.
    pub top: f32,
    /// Embedded: the main app's view centre, so the view does not jump
    /// from one tab to the next.
    pub principal: Option<[f32; 2]>,
    /// Embedded: the main app's view between its islands (left, top,
    /// right, bottom), where the readout and the status line go.
    pub view_rect: Option<[f32; 4]>,
    /// Embedded: the app's Snap (the top bar's magnet) on: the gizmo snaps
    /// without Ctrl and Ctrl frees it, as in the other tabs.
    pub snap_default: bool,
}

impl AppState {
    pub fn new(scene: Scene) -> AppState {
        let mut st = AppState {
            scene,
            evals: HashMap::new(),
            rev: 1,
            eval_rev: 0,
            picks: Vec::new(),
            camera: OrbitCamera { target: Vec3::new(0.0, 10.0, 0.0), yaw: 0.65, pitch: 0.45, dist: 110.0, fov_y: 0.52, ortho: false },
            screen: [1600.0, 900.0],
            mode: Mode::Object,
            tool: Tool::Select,
            sel_objs: Vec::new(),
            active: None,
            sel_faces: Vec::new(),
            sel_edges: Vec::new(),
            sel_verts: Vec::new(),
            hover: Hover::None,
            undo: Vec::new(),
            redo: Vec::new(),
            toast: None,
            last: None,
            last_picked: None,
            drag: None,
            marking: None,
            cut: None,
            weld: false,
            weld_from: None,
            orient: Orient::World,
            gizmo_pick: None,
            v_held: false,
            wer_held: false,
            now: 0.0,
            light: false,
            readout: None,
            eval_ms: 0.0,
            stats: String::new(),
            press: None,
            xray: false,
            help: true,
            pointer: Vec2::ZERO,
            hard_angle: 30.0,
            eval_scene: None,
            placing: None,
            chip_drag: false,
            stopped: false,
            loop_cache: None,
            isolate: None,
            embedded: false,
            pending: None,
            host_undo: None,
            top: 12.0,
            principal: None,
            view_rect: None,
            snap_default: false,
        };
        st.refresh();
        st
    }

    pub fn view(&self) -> View {
        self.camera.view(self.screen, self.principal.unwrap_or([self.screen[0] * 0.5, self.screen[1] * 0.5]))
    }

    pub fn changed(&mut self) {
        self.rev += 1;
    }

    /// Evaluates the scene again when it changed.
    pub fn refresh(&mut self) {
        if self.eval_rev == self.rev {
            return;
        }
        let t0 = std::time::Instant::now();
        let prev = self.eval_scene.take();
        self.evals = self.scene.evaluate_after(prev.as_ref().map(|s| (s, &self.evals)));
        self.eval_scene = Some(self.scene.clone());
        self.eval_ms = t0.elapsed().as_secs_f64() * 1000.0;
        self.picks = self
            .scene
            .objects
            .iter()
            .filter(|o| self.shown(o) && o.tool_of.is_none())
            .filter_map(|o| self.evals.get(&o.id).map(|e| pick_mesh(o.id, &e.mesh)))
            .collect();
        self.eval_rev = self.rev;
        // what was under the pointer named points of the mesh before (an
        // undo, an operation): found again next frame, never read stale
        // (a hovered edge drawn after Ctrl + Z read past the new mesh's
        // points: a crash)
        self.hover = Hover::None;
        self.prune_picked();
    }

    /// Components that no longer exist are dropped.
    fn prune_picked(&mut self) {
        if let Some(m) = self.active.and_then(|a| self.evals.get(&a)).map(|e| &e.mesh) {
            let n = m.pos.len() as u32;
            self.sel_verts.retain(|&v| v < n);
            let es: HashSet<(u32, u32)> = m.edges().into_iter().collect();
            self.sel_edges.retain(|&(a, b)| es.contains(&ekey(a, b)));
            let ids: HashSet<u32> = m.faces.iter().map(|f| f.id).collect();
            self.sel_faces.retain(|id| ids.contains(id));
        }
        self.sel_objs.retain(|id| self.scene.get(*id).is_some());
    }

    pub fn mesh_of(&self, obj: u32) -> Option<&Mesh> {
        self.evals.get(&obj).map(|e| &e.mesh)
    }

    pub fn toast(&mut self, text: impl Into<String>, error: bool) {
        self.toast = Some(Toast { text: text.into(), error, until: self.now + if error { 5.0 } else { 3.0 } });
    }

    pub fn push_undo(&mut self, label: &str, before: Scene) {
        crate::fpoly::journal::before(&before);
        crate::fpoly::journal::note(format!("op {label} · mode {:?} tool {:?} · {} faces {} edges {} verts picked", self.mode, self.tool, self.sel_faces.len(), self.sel_edges.len(), self.sel_verts.len()));
        let p = self.picked();
        if self.embedded {
            // the document keeps the step (`host::write_back`); the first
            // label of a frame wins
            if self.pending.is_none() {
                self.pending = Some((label.to_string(), p));
            }
            return;
        }
        self.undo.push((label.to_string(), before, p));
        if self.undo.len() > 200 {
            self.undo.remove(0);
        }
        self.redo.clear();
    }

    pub fn checkpoint(&mut self, label: &str) {
        let s = self.scene.clone();
        self.push_undo(label, s);
    }

    pub fn undo(&mut self) {
        if self.embedded {
            self.host_undo = Some(true);
            return;
        }
        if let Some((label, s, p)) = self.undo.pop() {
            let now = std::mem::replace(&mut self.scene, s);
            let q = self.picked();
            self.redo.push((label.clone(), now, q));
            self.after_history();
            self.put_picked(p);
            self.toast(format!("Undo {label}"), false);
        }
    }

    pub fn redo(&mut self) {
        if self.embedded {
            self.host_undo = Some(false);
            return;
        }
        if let Some((label, s, p)) = self.redo.pop() {
            let now = std::mem::replace(&mut self.scene, s);
            let q = self.picked();
            self.undo.push((label.clone(), now, q));
            self.after_history();
            self.put_picked(p);
            self.toast(format!("Redo {label}"), false);
        }
    }

    pub fn picked(&self) -> Picked {
        Picked { mode: Some(self.mode), sel_objs: self.sel_objs.clone(), active: self.active, sel_faces: self.sel_faces.clone(), sel_edges: self.sel_edges.clone(), sel_verts: self.sel_verts.clone() }
    }

    /// What was picked at an undo step, back (only what still exists).
    pub fn put_picked(&mut self, p: Picked) {
        if let Some(m) = p.mode {
            self.mode = m;
        }
        self.sel_objs = p.sel_objs;
        self.active = p.active;
        self.sel_faces = p.sel_faces;
        self.sel_edges = p.sel_edges;
        self.sel_verts = p.sel_verts;
        self.prune_picked();
    }

    pub fn after_history(&mut self) {
        self.last = None;
        self.cut = None;
        self.drag = None;
        self.sel_edges.clear();
        self.sel_verts.clear();
        self.changed();
        self.refresh();
    }

    pub fn set_mode(&mut self, m: Mode) {
        if self.mode == m {
            return;
        }
        if m != Mode::Object && self.active.is_none() {
            self.active = self.sel_objs.first().copied().or_else(|| self.scene.objects.iter().find(|o| o.tool_of.is_none()).map(|o| o.id));
        }
        self.mode = m;
        self.cut = None;
    }

    /// Shift + click on a mode's icon (Maya's Convert Selection): that
    /// mode, with what is picked turned into it (faces give their edges,
    /// their corners; edges the faces on either side, their ends; points
    /// the edges and faces round them; Object: the object picked).
    pub fn convert_to(&mut self, to: Mode) {
        let from = self.mode;
        if from == to {
            return;
        }
        let Some(obj) = self.active.or(self.sel_objs.first().copied()) else {
            self.set_mode(to);
            return;
        };
        let Some(m) = self.mesh_of(obj).cloned() else { return };
        // what is picked, as faces (indices), edges and points
        let all = from == Mode::Object;
        let faces: Vec<usize> = match from {
            Mode::Face => m.faces_of(&self.sel_faces),
            Mode::Object => (0..m.faces.len()).collect(),
            Mode::Edge => {
                let es: HashSet<(u32, u32)> = self.sel_edges.iter().copied().collect();
                (0..m.faces.len()).filter(|&f| face_edges(&m, f).iter().any(|e| es.contains(e))).collect()
            }
            Mode::Vertex => {
                let vs: HashSet<u32> = self.sel_verts.iter().copied().collect();
                (0..m.faces.len()).filter(|&f| m.faces[f].corners().any(|v| vs.contains(&v))).collect()
            }
        };
        let edges: Vec<(u32, u32)> = match from {
            Mode::Edge => self.sel_edges.clone(),
            Mode::Vertex => {
                let vs: HashSet<u32> = self.sel_verts.iter().copied().collect();
                m.edges().into_iter().filter(|(a, b)| vs.contains(a) || vs.contains(b)).collect()
            }
            _ => {
                let mut set: Vec<(u32, u32)> = faces.iter().flat_map(|&f| face_edges(&m, f)).collect();
                set.sort_unstable();
                set.dedup();
                set
            }
        };
        let verts: Vec<u32> = match from {
            Mode::Vertex => self.sel_verts.clone(),
            Mode::Edge => {
                let mut v: Vec<u32> = edges.iter().flat_map(|&(a, b)| [a, b]).collect();
                v.sort_unstable();
                v.dedup();
                v
            }
            _ => {
                let mut v: Vec<u32> = faces.iter().flat_map(|&f| m.faces[f].corners().collect::<Vec<_>>()).collect();
                v.sort_unstable();
                v.dedup();
                v
            }
        };
        let picked_any = all || !faces.is_empty() || !edges.is_empty() || !verts.is_empty();
        self.sel_faces.clear();
        self.sel_edges.clear();
        self.sel_verts.clear();
        let n = match to {
            Mode::Face => {
                self.sel_faces = faces.iter().map(|&f| m.faces[f].id).collect();
                self.sel_faces.len()
            }
            Mode::Edge => {
                self.sel_edges = edges;
                self.sel_edges.len()
            }
            Mode::Vertex => {
                self.sel_verts = verts;
                self.sel_verts.len()
            }
            Mode::Object => {
                if picked_any {
                    self.sel_objs = vec![obj];
                }
                self.sel_objs.len()
            }
        };
        self.active = Some(obj);
        self.mode = to;
        self.cut = None;
        if self.tool == Tool::Cut && to == Mode::Object {
            self.tool = Tool::Select;
        }
        let what = match to {
            Mode::Face => "faces",
            Mode::Edge => "edges",
            Mode::Vertex => "points",
            Mode::Object => "objects",
        };
        self.toast(format!("Converted to {n} {what}"), false);
    }

    /// W, Enter, Esc (or another tool): the operation still open to the
    /// middle button is done; the middle button goes back to the view.
    pub fn commit(&mut self) {
        if self.drag.is_some() {
            self.end_drag();
        }
        self.press = None;
        self.last = None;
        self.readout = None;
    }

    // ---- creation ------------------------------------------------------

    /// A primitive at the world's centre, on the ground (a double-click
    /// on its chip).
    pub fn create_at_origin(&mut self, prim: Prim) {
        self.place_cancel();
        self.checkpoint(&format!("Create {}", prim.name()));
        let id = self.scene.add(prim.name(), prim.mesh());
        self.created(id);
    }

    fn created(&mut self, id: u32) {
        self.sel_objs = vec![id];
        self.active = Some(id);
        self.mode = Mode::Object;
        self.tool = Tool::Select;
        self.last = None;
        self.changed();
        self.refresh();
    }

    /// Its chip clicked: it follows the pointer in the view from now on.
    pub fn arm_create(&mut self, prim: Prim) {
        if self.tool == Tool::Create(prim) {
            return;
        }
        self.place_cancel();
        self.end_cut();
        self.tool = Tool::Create(prim);
        self.hover = Hover::None;
    }

    /// The primitive put under the pointer: on the face there, standing
    /// along its normal (its middle catches within 12 points), else on
    /// the ground (whole millimetres; `free`: where the pointer is).
    pub fn place_move(&mut self, p: Vec2, free: bool) {
        let Tool::Create(prim) = self.tool else { return };
        let view = self.view();
        let (o, d) = view.ray(p.x, p.y);
        let own = self.placing.as_ref().map(|x| x.obj);
        let spot = match ray_hit_except(&self.picks, o, d, own) {
            Some((obj, f, _, at)) => self.mesh_of(obj).map(|m| {
                let n = m.face_normal(f);
                let mut at = at.as_dvec3();
                let c = m.face_centre(f);
                if !free && self.screen_of(c).is_some_and(|s| (s - p).length() < 12.0) {
                    at = c;
                }
                (at, n)
            }),
            None => {
                let (o, d) = (o.as_dvec3(), d.as_dvec3());
                (d.y.abs() > 1e-6 && -o.y / d.y > 0.0).then(|| {
                    let mut at = o + d * (-o.y / d.y);
                    if !free {
                        at = at.round();
                    }
                    at.y = 0.0;
                    (at, DVec3::Y)
                })
            }
        };
        let Some((at, n)) = spot else { return };
        if self.placing.is_none() {
            let before = self.scene.clone();
            let obj = self.scene.add(prim.name(), prim.mesh());
            self.placing = Some(Placing { prim, obj, before });
        }
        let obj = self.placing.as_ref().map(|x| x.obj).unwrap();
        let mut m = prim.mesh();
        let q = glam::DQuat::from_rotation_arc(DVec3::Y, n.normalize_or(DVec3::Y));
        for v in &mut m.pos {
            *v = at + q * *v;
        }
        if let Some(ob) = self.scene.get_mut(obj) {
            if ob.base.pos != m.pos {
                ob.base = m;
                self.changed();
                self.refresh();
            }
        }
        self.readout = None;
    }

    /// The pointer left the view: what was following it is gone, its
    /// tool still armed.
    pub fn place_hide(&mut self) {
        if let Some(pl) = self.placing.take() {
            self.scene = pl.before;
            self.changed();
            self.refresh();
        }
    }

    pub fn place_commit(&mut self) {
        let Some(pl) = self.placing.take() else { return };
        self.push_undo(&format!("Create {}", pl.prim.name()), pl.before);
        self.created(pl.obj);
    }

    pub fn place_cancel(&mut self) {
        self.place_hide();
        if matches!(self.tool, Tool::Create(_)) {
            self.tool = Tool::Select;
        }
        self.chip_drag = false;
    }

    // ---- import -----------------------------------------------------------

    /// An .obj file's groups added as objects (one undo step), as they
    /// are: no boolean made between them (Romain, 4 déc.).
    pub fn import_obj(&mut self, path: &std::path::Path) {
        let text = match std::fs::read_to_string(path) {
            Ok(t) => t,
            Err(e) => {
                self.toast(format!("Could not read {}: {e}", path.display()), true);
                return;
            }
        };
        let groups = crate::fpoly::obj::parse(&text);
        if groups.is_empty() {
            self.toast(format!("No faces in {}", path.display()), true);
            return;
        }
        self.checkpoint("Import");
        let ids: Vec<u32> = groups.into_iter().map(|(name, m)| self.scene.add(&name, m)).collect();
        self.sel_objs = ids.clone();
        self.active = ids.first().copied();
        self.changed();
        self.refresh();
        self.frame_all();
        self.toast(format!("{} meshes imported", ids.len()), false);
    }

    // ---- booleans --------------------------------------------------------

    /// The first object picked is cut by the others (live: the others stay
    /// movable, drawn as wires).
    pub fn boolean(&mut self, op: Op) {
        let objs: Vec<u32> = self.sel_objs.iter().copied().filter(|&o| self.scene.get(o).map(|x| x.tool_of.is_none()).unwrap_or(false)).collect();
        if objs.len() < 2 {
            self.toast("Pick two objects or more: the first is cut by the others", true);
            return;
        }
        self.checkpoint(&format!("{op:?}"));
        let base = objs[0];
        for &t in &objs[1..] {
            if let Some(o) = self.scene.get_mut(t) {
                o.tool_of = Some(base);
            }
            if let Some(b) = self.scene.get_mut(base) {
                // made at the end of the history (its steps all back)
                b.marker = None;
                let key = b.new_key();
                b.bools.push(BoolMod { op, tool: t, on: true, snap: crate::fpoly::scene::SNAP, key });
            }
        }
        self.sel_objs = vec![base];
        self.active = Some(base);
        self.changed();
        self.refresh();
        match self.evals.get(&base).and_then(|e| e.error.clone()) {
            Some(e) => self.toast(e, true),
            None => self.toast(format!("{op:?}: {} ms, live (move a cutter: it follows)", self.eval_ms.round()), false),
        }
    }

    /// Modifiers applied into the mesh (Maya's Delete History).
    pub fn apply(&mut self, obj: u32) {
        let has = self.scene.get(obj).map(|o| o.has_history()).unwrap_or(false);
        if !has {
            return;
        }
        self.refresh();
        self.checkpoint("Apply");
        let evals = std::mem::take(&mut self.evals);
        self.scene.collapse(obj, &evals);
        self.evals = evals;
        self.last = None;
        self.changed();
        self.refresh();
    }

    // ---- the dynamic history -------------------------------------------
    //
    // Romain, 5 Dec. 2026: "Re-Active l'historique dynamique pour Poly comme
    // on avait fait pour NURBS". A component tool no longer applies the
    // booleans and bevels into the mesh: it is a step of the object's
    // history (`EditMod`), naming what it works on by faces' ids and
    // places, made again on what the steps before it give (a cutter moved,
    // a bevel resized: the extrusion after them follows).

    /// A step added to the object's history and made; taken back when it
    /// fails (its reason given).
    fn push_edit(&mut self, obj: u32, op: EditOp) -> Result<(u32, Made), String> {
        let Some(o) = self.scene.get_mut(obj) else { return Err("no object".into()) };
        let key = o.add_edit(op);
        self.changed();
        self.refresh();
        match self.edit_made(obj, key) {
            Ok(m) => Ok((key, m)),
            Err(e) => {
                self.drop_edit(obj, key);
                Err(e)
            }
        }
    }

    /// The step of this key taken out of the history.
    fn drop_edit(&mut self, obj: u32, key: u32) {
        if let Some(o) = self.scene.get_mut(obj) {
            if let Some(i) = o.edit_at(key) {
                o.remove_step(Step::Edit(i));
            }
        }
        self.changed();
        self.refresh();
    }

    /// A step set again (the last operation's size, a drag); left as it
    /// was when the new one fails.
    fn set_edit(&mut self, obj: u32, key: u32, op: EditOp) -> Result<Made, String> {
        let old = {
            let Some(o) = self.scene.get_mut(obj) else { return Err("no object".into()) };
            let Some(i) = o.edit_at(key) else { return Err("its step is gone".into()) };
            o.edits[i].on = true;
            std::mem::replace(&mut o.edits[i].op, op)
        };
        self.changed();
        self.refresh();
        match self.edit_made(obj, key) {
            Ok(m) => Ok(m),
            Err(e) => {
                if let Some(o) = self.scene.get_mut(obj) {
                    if let Some(i) = o.edit_at(key) {
                        o.edits[i].op = old;
                    }
                }
                self.changed();
                self.refresh();
                Err(e)
            }
        }
    }

    /// The step's operation as it is in the history.
    pub fn edit_op(&self, obj: u32, key: u32) -> Option<&EditOp> {
        let o = self.scene.get(obj)?;
        o.edits.get(o.edit_at(key)?).map(|e| &e.op)
    }

    /// What the step made in the last evaluation, or why it failed.
    pub fn edit_made(&self, obj: u32, key: u32) -> Result<Made, String> {
        let e = self.evals.get(&obj).ok_or_else(|| "not made".to_string())?;
        if let Some(m) = e.edit_made.get(&key) {
            return Ok(m.clone());
        }
        let i = self.scene.get(obj).and_then(|o| o.edit_at(key));
        let why = e.failed.iter().find(|(s, _)| Some(*s) == i.map(Step::Edit)).map(|(_, m)| m.clone());
        Err(why.unwrap_or_else(|| "it made nothing".into()))
    }

    /// The picked faces (by id) of the mesh shown, named for a step.
    fn fref_ids(&self, obj: u32, ids: &[u32]) -> Vec<hist::FRef> {
        self.mesh_of(obj).map(|m| hist::frefs_of_ids(m, ids)).unwrap_or_default()
    }

    fn eref_pairs(&self, obj: u32, es: &[(u32, u32)]) -> Vec<hist::ERef> {
        self.mesh_of(obj).map(|m| hist::erefs(m, es)).unwrap_or_default()
    }

    fn vref_list(&self, obj: u32, vs: &[u32]) -> Vec<hist::VRef> {
        self.mesh_of(obj).map(|m| hist::vrefs(m, vs)).unwrap_or_default()
    }

    /// A step's failure said: what was asked and why.
    fn tell_failed(&mut self, what: &str, why: &str) {
        let why = why.strip_prefix(what).and_then(|w| w.strip_prefix(": ")).unwrap_or(why);
        self.toast(format!("{what}: {why}"), true);
    }

    /// The steps of the picked object's history that failed (left out),
    /// said once after a change (a cutter moved off what a step names).
    pub fn failed_steps(&self, obj: u32) -> Vec<String> {
        self.evals.get(&obj).map(|e| e.failed.iter().map(|(_, m)| m.clone()).collect()).unwrap_or_default()
    }

    // ---- component tools -------------------------------------------------

    fn face_indices(m: &Mesh, ids: &[u32]) -> Vec<usize> {
        m.faces_of(ids)
    }

    /// B: the picked edges bevelled (a live modifier: the middle button
    /// then sets its width and segments).
    pub fn bevel(&mut self) {
        let Some(obj) = self.active.or(self.sel_objs.first().copied()) else {
            self.toast("Pick edges first", true);
            return;
        };
        self.refresh();
        let Some(m) = self.mesh_of(obj).cloned() else { return };
        let edges: Vec<(u32, u32)> = match self.mode {
            Mode::Edge => self.sel_edges.clone(),
            Mode::Face => {
                let fs = Self::face_indices(&m, &self.sel_faces);
                let set: HashSet<usize> = fs.iter().copied().collect();
                let t = m.topo();
                let mut out = Vec::new();
                for &(a, b) in &t.edges {
                    let (x, y) = (t.half.get(&(a, b)).map(|c| c.face as usize), t.half.get(&(b, a)).map(|c| c.face as usize));
                    if x.map(|f| set.contains(&f)).unwrap_or(false) != y.map(|f| set.contains(&f)).unwrap_or(false) {
                        out.push((a, b));
                    }
                }
                out
            }
            Mode::Vertex => {
                let vs: HashSet<u32> = self.sel_verts.iter().copied().collect();
                m.edges().into_iter().filter(|(a, b)| vs.contains(a) && vs.contains(b)).collect()
            }
            // the whole object: its hard edges only (faces meeting past 30°),
            // not a cylinder's facets
            Mode::Object => {
                let t = m.topo();
                m.edges()
                    .into_iter()
                    .filter(|&(a, b)| match (t.half.get(&(a, b)), t.half.get(&(b, a))) {
                        (Some(c), Some(d)) => m.face_normal(c.face as usize).dot(m.face_normal(d.face as usize)) < 0.866,
                        _ => false,
                    })
                    .collect()
            }
        };
        if edges.is_empty() {
            self.toast("Pick edges to bevel (2: Edge mode)", true);
            return;
        }
        self.checkpoint("Bevel");
        // a bevel already there stays live: this one goes after it, on
        // the edges as they are now (named by their faces' ids)
        let pairs = pairs_of_edges(&m, &edges);
        // a first width: a tenth of the shortest edge's... a quarter of the
        // median edge
        // the object's size, not its edges' (a hole's rim has many short
        // ones): 2 % of its diagonal, the clamp stops it where it must
        let diag = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(50.0);
        let width = nice((diag * 0.02).max(0.05));
        let segs = 3;
        if let Some(o) = self.scene.get_mut(obj) {
            let at = Some(o.bools.len());
            o.marker = None;
            let key = o.new_key();
            o.bevels.push(BevelMod { edges: pairs, opt: BevelOptions { width, segments: segs, chamfer: false, stop: true, support: false }, at, seam: None, mode: crate::fpoly::scene::SeamMode::Edges, near: None, key, on: true });
        }
        self.changed();
        self.refresh();
        self.last = Some(Last::Bevel { obj });
        self.sel_edges.clear();
        self.report_bevel(obj);
    }

    /// Local seam bevels: the seam edges bevelled now become where they
    /// are (a gizmo let go, a mode set), part of the same undo step.
    pub fn commit_seams(&mut self) {
        self.refresh();
        let mut any = false;
        for o in &mut self.scene.objects {
            let Some(e) = self.evals.get(&o.id) else { continue };
            for (k, b) in o.bevels.iter_mut().enumerate() {
                if b.mode != crate::fpoly::scene::SeamMode::Local {
                    continue;
                }
                let now = e.seam_used.get(&k).cloned().unwrap_or_default();
                if b.near.as_ref() != Some(&now) {
                    b.near = Some(now);
                    any = true;
                }
            }
        }
        if any {
            self.changed();
            self.refresh();
        }
    }

    /// The last bevel set to take a boolean's seam by rule (or back to its
    /// own edges). Its edges on one boolean's seam name that boolean; they
    /// leave its edge list, the rule covers them.
    pub fn set_seam_mode(&mut self, obj: u32, mode: crate::fpoly::scene::SeamMode) {
        let Some(k) = self.scene.get(obj).and_then(|o| o.bevels.len().checked_sub(1)) else { return };
        self.set_seam_mode_at(obj, k, mode);
    }

    /// The same for the object's bevel at place k.
    pub fn set_seam_mode_at(&mut self, obj: u32, k: usize, mode: crate::fpoly::scene::SeamMode) {
        use crate::fpoly::scene::SeamMode;
        let Some(o) = self.scene.get(obj) else { return };
        let Some(b) = o.bevels.get(k) else { return };
        if b.mode == mode {
            return;
        }
        // its own edges stay listed (back to Edges finds them again); the
        // rule leaves out those on the seam while it is on
        let mut tool = b.seam;
        let edges = b.edges.clone();
        if mode != SeamMode::Edges && tool.is_none() {
            // the boolean most of its edges are on
            let Some(e) = self.evals.get(&obj) else { return };
            let mut count: HashMap<u32, usize> = HashMap::new();
            for &(x, y) in &b.edges {
                let (ox, oy) = (e.origin.get(&x).copied().unwrap_or(obj), e.origin.get(&y).copied().unwrap_or(obj));
                for t in [ox, oy] {
                    if t != obj && ox != oy {
                        *count.entry(t).or_default() += 1;
                    }
                }
            }
            let Some((&t, _)) = count.iter().max_by_key(|(t, n)| (**n, std::cmp::Reverse(**t))) else {
                self.toast("Its edges are on no boolean's seam", true);
                return;
            };
            tool = Some(t);
        }
        self.checkpoint("Bevel seam");
        if let Some(b) = self.scene.get_mut(obj).and_then(|o| o.bevels.get_mut(k)) {
            b.mode = mode;
            b.seam = tool;
            b.edges = edges;
            b.near = None;
        }
        self.changed();
        self.commit_seams();
        self.report_bevel_at(obj, k);
    }

    fn report_bevel(&mut self, obj: u32) {
        if let Some(k) = self.scene.get(obj).and_then(|o| o.bevels.len().checked_sub(1)) {
            self.report_bevel_at(obj, k);
        }
    }

    fn report_bevel_at(&mut self, obj: u32, k: usize) {
        let e = self.evals.get(&obj);
        let err = e.and_then(|e| e.error.clone());
        let made = e.and_then(|e| e.made_at.get(&k).copied());
        let opt = self.scene.get(obj).and_then(|o| o.bevels.get(k)).map(|b| b.opt);
        if let Some(err) = err {
            self.toast(err, true);
        } else if let (Some((w, clamped)), Some(o)) = (made, opt) {
            // clamped locally: the width asked holds except where edges are short
            let c = if !clamped {
                String::new()
            } else if o.stop {
                " · stopped: wider would break".to_string()
            } else if w >= 0.01 {
                format!(" (down to {} at short edges)", fmt(w))
            } else {
                " (narrower at short edges)".to_string()
            };
            let sharp = e.map(|e| e.left_sharp).unwrap_or(0);
            let ls = if sharp > 0 { format!(" · {sharp} left sharp (where the part touches itself or would fold)") } else { String::new() };
            self.readout = Some(format!("Bevel {} mm{c} · {} segment{}{}{ls}", fmt(o.width), o.segments, if o.segments > 1 { "s" } else { "" }, if o.chamfer { " · chamfer" } else { "" }));
        }
    }

    pub fn set_bevel(&mut self, obj: u32, width: f64, segs: usize, chamfer: bool) {
        let Some(k) = self.scene.get(obj).and_then(|o| o.bevels.len().checked_sub(1)) else { return };
        self.set_bevel_at(obj, k, width, segs, chamfer);
    }

    /// The object's bevel at place k set (its window, or the pop-up of a
    /// face it made).
    pub fn set_bevel_at(&mut self, obj: u32, k: usize, width: f64, segs: usize, chamfer: bool) {
        if let Some(o) = self.scene.get_mut(obj) {
            if let Some(b) = o.bevels.get_mut(k) {
                b.opt = BevelOptions { width: width.max(0.01), segments: segs.clamp(1, 32), chamfer, stop: b.opt.stop, support: b.opt.support };
            }
        }
        self.changed();
        self.refresh();
        // stopped at its limit: the width kept is the one made (the same
        // everywhere), so the window and the next drag start from it
        let made = self.evals.get(&obj).and_then(|e| e.made_at.get(&k).copied());
        if let (Some((w, true)), Some(o)) = (made, self.scene.get_mut(obj)) {
            if let Some(b) = o.bevels.get_mut(k).filter(|b| b.opt.stop && w > 0.0) {
                b.opt.width = w;
                self.stopped = true;
            }
        } else {
            self.stopped = false;
        }
        self.report_bevel_at(obj, k);
    }

    /// I: the picked faces inset (each on its own), open to the middle button.
    pub fn inset(&mut self) {
        let Some(obj) = self.active else { return };
        if self.mode != Mode::Face || self.sel_faces.is_empty() {
            self.toast("Pick faces to inset (3: Face mode)", true);
            return;
        }
        let Some(m) = self.mesh_of(obj) else { return };
        let fs = Self::face_indices(m, &self.sel_faces);
        let size = fs.iter().map(|&f| m.face_area(f).sqrt()).fold(f64::MAX, f64::min);
        let t = nice((size * 0.1).max(0.05));
        let faces = self.fref_ids(obj, &self.sel_faces);
        self.make_step(obj, "Inset", EditOp::Inset { faces, t }, |key| Some(Last::Inset { obj, key, t }));
    }

    /// Ctrl + E: the picked faces extruded (out: added; in: taken away);
    /// in Edge mode the picked border edges, out in their faces' plane.
    pub fn extrude(&mut self) {
        let Some(obj) = self.active else { return };
        if self.mode == Mode::Edge && !self.sel_edges.is_empty() {
            self.extrude_edges(obj);
            return;
        }
        if self.mode != Mode::Face || self.sel_faces.is_empty() {
            self.toast("Extrude: pick faces, or border edges", true);
            return;
        }
        let Some(m) = self.mesh_of(obj) else { return };
        let fs = Self::face_indices(m, &self.sel_faces);
        let size = fs.iter().map(|&f| m.face_area(f).sqrt()).fold(f64::MAX, f64::min);
        let d = nice((size * 0.25).max(0.1));
        let faces = self.fref_ids(obj, &self.sel_faces);
        self.make_step(obj, "Extrude", EditOp::Extrude { faces, d, plain: false }, |key| Some(Last::Extrude { obj, key, d }));
    }

    /// Ctrl + E in Edge mode: the picked border edges copied out.
    fn extrude_edges(&mut self, obj: u32) {
        let Some(m0) = self.mesh_of(obj) else { return };
        if let Err(e) = forme_poly::maya::extrude_edges(m0, &self.sel_edges, 0.0) {
            self.toast(format!("Extrude: {e}"), true);
            return;
        }
        let len = self.sel_edges.iter().map(|&(a, b)| (m0.pos[a as usize] - m0.pos[b as usize]).length()).sum::<f64>() / self.sel_edges.len() as f64;
        let d = nice((len * 0.5).max(0.1));
        let edges = self.eref_pairs(obj, &self.sel_edges);
        self.make_step(obj, "Extrude edges", EditOp::ExtrudeEdges { edges, d }, |key| Some(Last::EdgeExtrude { obj, key, d }));
    }

    /// Connect (Shift + C, Maya's Connect): Edge mode, each picked edge
    /// cut in its middle and the points joined across every face holding
    /// two (an edge ring: a loop); Face mode, the picked faces' edges (a
    /// cross in each); Vertex mode, the picked points of each face joined.
    /// The middle button slides the cut, Shift + middle its segments.
    pub fn connect(&mut self) {
        let Some(obj) = self.active else {
            self.toast("Connect: pick edges, faces or points", true);
            return;
        };
        let Some(m0) = self.mesh_of(obj) else { return };
        let (edges, verts, only) = match self.mode {
            Mode::Edge => (self.sel_edges.clone(), vec![], None),
            Mode::Face => {
                let fs = m0.faces_of(&self.sel_faces);
                let mut es: Vec<(u32, u32)> = fs.iter().flat_map(|&f| face_edges(m0, f)).map(|(a, b)| ekey(a, b)).collect();
                es.sort_unstable();
                es.dedup();
                (es, vec![], Some(self.fref_ids(obj, &self.sel_faces)))
            }
            Mode::Vertex => (vec![], self.sel_verts.clone(), None),
            Mode::Object => (vec![], vec![], None),
        };
        if edges.is_empty() && verts.len() < 2 {
            self.toast("Connect: pick two edges of a face (an edge ring), faces, or two points of a face", true);
            return;
        }
        let vertex = edges.is_empty();
        let op = EditOp::Connect { edges: self.eref_pairs(obj, &edges), verts: self.vref_list(obj, &verts), only, segs: 1, slide: 0.5 };
        self.make_step(obj, "Connect", op, |key| Some(Last::Connect { obj, key, vertex, segs: 1, slide: 0.5 }));
    }

    /// Bridge (Shift + B, Maya's): two picked faces (Face mode) or two
    /// runs of picked border edges (Edge mode) joined by quads; the middle
    /// button sets its divisions.
    pub fn bridge(&mut self) {
        let Some(obj) = self.active else {
            self.toast("Bridge: pick two faces, or two runs of border edges", true);
            return;
        };
        let Some(m0) = self.mesh_of(obj) else { return };
        let (faces, edges) = match self.mode {
            Mode::Face if self.sel_faces.len() >= 2 => (self.sel_faces.clone(), vec![]),
            Mode::Edge if !self.sel_edges.is_empty() => (vec![], self.sel_edges.clone()),
            _ => {
                self.toast("Bridge: pick two faces or two groups of faces (Face mode), or two runs of border edges (Edge mode)", true);
                return;
            }
        };
        // faces looking at each other: straight; else rows to bend round
        let div = if !faces.is_empty() && !forme_poly::maya::bridge_facing(m0, &m0.faces_of(&faces)) { 6 } else { 0 };
        let op = EditOp::Bridge { faces: self.fref_ids(obj, &faces), edges: self.eref_pairs(obj, &edges), div };
        self.make_step(obj, "Bridge", op, |key| Some(Last::Bridge { obj, key, div }));
    }

    /// Merge (Shift + M, Maya's Merge / Merge to Center): Vertex mode, the
    /// picked points made one (the middle button lowers the threshold:
    /// only those that close together); Edge or Face mode, each connected
    /// piece of what is picked made one point.
    pub fn merge(&mut self) {
        let Some(obj) = self.active else {
            self.toast("Merge: pick two points or more (or edges, faces)", true);
            return;
        };
        let Some(m0) = self.mesh_of(obj) else { return };
        let (verts, pieces) = match self.mode {
            Mode::Vertex => (self.sel_verts.clone(), vec![]),
            Mode::Edge => (vec![], forme_poly::maya::pieces(&self.sel_edges)),
            Mode::Face => {
                let es: Vec<(u32, u32)> = m0.faces_of(&self.sel_faces).iter().flat_map(|&f| face_edges(m0, f)).collect();
                (vec![], forme_poly::maya::pieces(&es))
            }
            Mode::Object => (vec![], vec![]),
        };
        if verts.len() < 2 && pieces.is_empty() {
            self.toast("Merge: pick two points or more (or edges, faces)", true);
            return;
        }
        // the threshold that takes them all: the farthest two
        let span = verts.iter().flat_map(|&a| verts.iter().map(move |&b| (a, b))).map(|(a, b)| (m0.pos[a as usize] - m0.pos[b as usize]).length()).fold(0.0, f64::max);
        let tol = span * 1.0001 + 1e-9;
        let by_pieces = !pieces.is_empty();
        let op = EditOp::Merge { verts: self.vref_list(obj, &verts), pieces: pieces.iter().map(|p| self.vref_list(obj, p)).collect(), tol };
        self.make_step(obj, "Merge", op, |key| Some(Last::Merge { obj, key, tol, span: span.max(1e-6), pieces: by_pieces }));
    }

    /// A tool's step made (one undo step), the selection and its card set
    /// from what it made (`last`: the operation the middle button and its
    /// card then change). Said and taken back when it fails.
    fn make_step(&mut self, obj: u32, label: &str, op: EditOp, last: impl FnOnce(u32) -> Option<Last>) -> Option<(u32, Made)> {
        let before = self.scene.clone();
        match self.push_edit(obj, op) {
            Ok((key, made)) => {
                self.push_undo(label, before);
                self.active = Some(obj);
                match last(key) {
                    Some(l) => {
                        self.took(l, &made);
                        self.last_picked = Some(self.picked());
                    }
                    None => self.last = None,
                }
                Some((key, made))
            }
            Err(e) => {
                self.tell_failed(label, &e);
                None
            }
        }
    }

    /// What the last operation made picked (Maya's: the extruded faces,
    /// the new edges…), its readout written, and it kept as the last.
    fn took(&mut self, last: Last, made: &Made) {
        let missing = if made.missing > 0 { format!(" · {} of what it names no longer there", made.missing) } else { String::new() };
        let last = match last {
            Last::Inset { obj, key, t } => {
                let t = made.width.unwrap_or(t);
                self.set_mode(Mode::Face);
                self.sel_faces = made.faces.clone();
                self.readout = Some(format!("Inset {} mm{}{missing}", fmt(t), if made.clamped { " (clamped)" } else { "" }));
                Last::Inset { obj, key, t }
            }
            Last::Extrude { obj, key, d } => {
                self.set_mode(Mode::Face);
                self.sel_faces = made.faces.clone();
                self.readout = Some(format!("Extrude {} mm{}{missing}", fmt(d), if d < 0.0 { " · into the part" } else { "" }));
                Last::Extrude { obj, key, d }
            }
            Last::EdgeExtrude { obj, key, d } => {
                self.set_mode(Mode::Edge);
                self.sel_edges = made.edges.clone();
                self.readout = Some(format!("Extrude edges {} mm{missing}", fmt(d)));
                Last::EdgeExtrude { obj, key, d }
            }
            Last::Connect { obj, key, vertex, segs, slide } => {
                if vertex {
                    self.set_mode(Mode::Edge);
                    self.sel_verts.clear();
                }
                self.sel_edges = made.edges.iter().map(|&(a, b)| ekey(a, b)).collect();
                let n = format!("{} edge{}", made.edges.len(), if made.edges.len() > 1 { "s" } else { "" });
                self.readout = Some(if vertex {
                    format!("Connect · {n} between the points{missing}")
                } else {
                    format!("Connect · {n} · {} segment{} · slide {}{missing}", segs, if segs > 1 { "s" } else { "" }, fmt(slide))
                });
                Last::Connect { obj, key, vertex, segs, slide }
            }
            Last::Bridge { obj, key, div } => {
                self.set_mode(Mode::Face);
                self.sel_faces = made.faces.clone();
                self.readout = Some(format!("Bridge · {} division{}{missing}", div, if div == 1 { "" } else { "s" }));
                Last::Bridge { obj, key, div }
            }
            Last::Merge { obj, key, tol, span, pieces } => {
                let n = match self.edit_op(obj, key) {
                    Some(EditOp::Merge { verts, pieces, .. }) => verts.len() + pieces.iter().map(|p| p.len()).sum::<usize>(),
                    _ => 0,
                };
                self.set_mode(Mode::Vertex);
                self.sel_verts = made.verts.clone();
                let open = if made.opened { " · the part is open there" } else { "" };
                self.readout = Some(if pieces {
                    format!("Merge · {} points into {}{open}{missing}", n, made.verts.len())
                } else {
                    format!("Merge · threshold {} mm · {} points into {}{open}{missing}", fmt(tol), n, made.verts.len())
                });
                Last::Merge { obj, key, tol, span, pieces }
            }
            Last::Bevel { obj } => Last::Bevel { obj },
        };
        if let Some((obj, _)) = last.step() {
            self.active = Some(obj);
        }
        self.last = Some(last);
    }

    /// The last operation made again at another size (and segments).
    pub fn redo_last(&mut self, v: f64, seg: usize) {
        self.redo_last_inner(v, seg);
        self.last_picked = Some(self.picked());
    }

    /// Whether the last operation's settings card shows: what it picked
    /// is still what is picked.
    pub fn last_open(&self) -> bool {
        self.last.is_some() && self.last_picked.as_ref() == Some(&self.picked())
    }

    /// The readout shown by the pointer: while a gesture with a value
    /// lasts, else while the last operation is still open (what is picked
    /// is what it made; another tool used since closes it).
    pub fn shown_readout(&self) -> Option<&str> {
        let live = matches!(self.press.as_ref().map(|p| p.gesture), Some(Gesture::Mid | Gesture::Gizmo | Gesture::Extrude));
        self.readout.as_deref().filter(|_| live || self.last_open())
    }

    /// The last operation's step set again at `v` (its size, slide,
    /// divisions or threshold) and `seg` segments (0: as it is): only it
    /// is made again, on what the steps before it gave.
    fn redo_last_inner(&mut self, v: f64, seg: usize) {
        let Some(last) = self.last.clone() else { return };
        if let Last::Bevel { obj } = last {
            let opt = self.scene.get(obj).and_then(|o| o.bevel()).map(|b| b.opt).unwrap_or_default();
            self.set_bevel(obj, v, if seg == 0 { opt.segments } else { seg }, opt.chamfer);
            return;
        }
        let Some((obj, key)) = last.step() else { return };
        let Some(op) = self.edit_op(obj, key).cloned() else {
            // its step is gone (undone, taken out of the history)
            self.last = None;
            return;
        };
        let (op, last, what) = match (op, last) {
            (EditOp::Inset { faces, .. }, Last::Inset { .. }) => (EditOp::Inset { faces, t: v }, Last::Inset { obj, key, t: v }, "Inset"),
            (EditOp::Extrude { faces, plain, .. }, Last::Extrude { .. }) => (EditOp::Extrude { faces, d: v, plain }, Last::Extrude { obj, key, d: v }, "Extrude"),
            (EditOp::ExtrudeEdges { edges, .. }, Last::EdgeExtrude { .. }) => (EditOp::ExtrudeEdges { edges, d: v }, Last::EdgeExtrude { obj, key, d: v }, "Extrude edges"),
            (EditOp::Connect { edges, verts, only, segs, .. }, Last::Connect { vertex, .. }) => {
                let segs = if seg == 0 { segs } else { seg };
                let slide = v.clamp(0.0, 1.0);
                (EditOp::Connect { edges, verts, only, segs, slide }, Last::Connect { obj, key, vertex, segs, slide }, "Connect")
            }
            (EditOp::Bridge { faces, edges, .. }, Last::Bridge { .. }) => {
                let div = v.round().clamp(0.0, 64.0) as usize;
                (EditOp::Bridge { faces, edges, div }, Last::Bridge { obj, key, div }, "Bridge")
            }
            (EditOp::Merge { verts, pieces, .. }, Last::Merge { span, pieces: p, .. }) => {
                let tol = v.max(0.0);
                (EditOp::Merge { verts, pieces, tol }, Last::Merge { obj, key, tol, span, pieces: p }, "Merge")
            }
            _ => return,
        };
        match self.set_edit(obj, key, op) {
            Ok(made) => self.took(last, &made),
            Err(e) => self.tell_failed(what, &e),
        }
    }

    /// The last operation's size and segments (for the middle button).
    pub fn last_value(&self) -> Option<(f64, usize)> {
        match &self.last {
            Some(Last::Bevel { obj }) => self.scene.get(*obj).and_then(|o| o.bevel()).map(|b| (b.opt.width, b.opt.segments)),
            Some(Last::Inset { t, .. }) => Some((*t, 0)),
            Some(Last::Extrude { d, .. }) | Some(Last::EdgeExtrude { d, .. }) => Some((*d, 0)),
            // points joined: nothing for the middle button to size
            Some(Last::Connect { vertex: true, .. }) => None,
            Some(Last::Connect { slide, segs, .. }) => Some((*slide, *segs)),
            Some(Last::Bridge { div, .. }) => Some((*div as f64, 0)),
            Some(Last::Merge { tol, .. }) => Some((*tol, 0)),
            None => None,
        }
    }

    pub fn delete(&mut self) {
        let Some(obj) = self.active.filter(|_| self.mode != Mode::Object) else {
            if self.sel_objs.is_empty() {
                return;
            }
            self.checkpoint("Delete");
            let gone: HashSet<u32> = self.sel_objs.iter().copied().collect();
            self.scene.objects.retain(|o| !gone.contains(&o.id));
            for o in &mut self.scene.objects {
                // the steps after a boolean whose tool went keep their place
                o.drop_tools(&|t| gone.contains(&t));
                if o.tool_of.map(|t| gone.contains(&t)).unwrap_or(false) {
                    o.tool_of = None;
                }
            }
            self.sel_objs.clear();
            self.active = None;
            self.last = None;
            self.changed();
            self.refresh();
            return;
        };
        match self.mode {
            Mode::Face if !self.sel_faces.is_empty() => {
                let faces = self.fref_ids(obj, &self.sel_faces);
                if self.make_step(obj, "Delete faces", EditOp::DeleteFaces { faces }, |_| None).is_some() {
                    self.sel_faces.clear();
                    self.toast("Faces deleted: the part is open there (Fill Hole: the marking menu)", false);
                }
            }
            // Maya's Delete Edge: the faces on both sides made one
            Mode::Edge if !self.sel_edges.is_empty() => {
                let n = self.sel_edges.len();
                let edges = self.eref_pairs(obj, &self.sel_edges);
                if self.make_step(obj, "Delete edges", EditOp::DeleteEdges { edges }, |_| None).is_some() {
                    self.sel_edges.clear();
                    self.toast(format!("{n} edges deleted, their faces made one"), false);
                }
            }
            Mode::Vertex if !self.sel_verts.is_empty() => {
                let n = self.sel_verts.len();
                let verts = self.vref_list(obj, &self.sel_verts);
                if self.make_step(obj, "Delete vertices", EditOp::DeleteVerts { verts }, |_| None).is_some() {
                    self.sel_verts.clear();
                    self.toast(format!("{n} vertices deleted, the faces round them made one"), false);
                }
            }
            _ => {}
        }
    }

    pub fn duplicate(&mut self) {
        if self.mode == Mode::Face && !self.sel_faces.is_empty() {
            self.duplicate_faces();
            return;
        }
        if self.mode != Mode::Object || self.sel_objs.is_empty() {
            return;
        }
        self.checkpoint("Duplicate");
        let mut new = Vec::new();
        for id in self.sel_objs.clone() {
            let Some(m) = self.mesh_of(id).cloned() else { continue };
            let name = self.scene.get(id).map(|o| o.name.clone()).unwrap_or_default();
            new.push(self.scene.add(&name, m));
        }
        self.sel_objs = new;
        self.changed();
        self.refresh();
    }

    // ---- tools brought over from the NURBS tab (Maya's) --------------------

    /// Fill Hole: the open borders holding a picked edge (Edge mode), else
    /// every open border of the object, each closed by one face.
    pub fn fill_hole(&mut self) {
        let Some(obj) = self.active.or(self.sel_objs.first().copied()) else {
            self.toast("Pick an object with an open border (faces deleted)", true);
            return;
        };
        let Some(m0) = self.mesh_of(obj) else { return };
        // Maya's: the borders the picked edges lie on; picked edges on no
        // border (or none picked) fill every hole of the object
        let only: Option<Vec<(u32, u32)>> = (self.mode == Mode::Edge && !self.sel_edges.is_empty() && !forme_poly::edit::borders(m0, Some(&self.sel_edges)).is_empty()).then(|| self.sel_edges.clone());
        if forme_poly::edit::borders(m0, only.as_deref()).is_empty() {
            self.toast("No open border there to fill", true);
            return;
        }
        let only = only.map(|es| self.eref_pairs(obj, &es));
        if let Some((_, made)) = self.make_step(obj, "Fill hole", EditOp::FillHole { only }, |_| None) {
            self.set_mode(Mode::Face);
            self.sel_faces = made.faces.clone();
            self.toast(format!("{} hole{} filled", made.faces.len(), if made.faces.len() > 1 { "s" } else { "" }), false);
        }
    }

    /// Mirror (Alt + M, Maya's Mesh > Mirror, the NURBS tab's Mirror): the
    /// side of the world's X plane holding most of each picked object kept,
    /// its image added and made one with it (a step of its history).
    pub fn mirror(&mut self) {
        let ids: Vec<u32> = if self.mode == Mode::Object { self.sel_objs.clone() } else { self.active.into_iter().collect() };
        if ids.is_empty() {
            self.toast("Mirror: pick an object", true);
            return;
        }
        let before = self.scene.clone();
        let mut done = 0;
        for id in ids {
            match self.push_edit(id, EditOp::Mirror { p: [0.0; 3], n: [1.0, 0.0, 0.0] }) {
                Ok(_) => done += 1,
                Err(e) => self.tell_failed("Mirror", &e),
            }
        }
        if done > 0 {
            self.push_undo("Mirror", before);
            self.sel_faces.clear();
            self.sel_edges.clear();
            self.sel_verts.clear();
            self.toast("Mirrored across X (the world's plane): the side with most of it kept", false);
        }
        self.last = None;
    }

    /// Duplicate faces (Ctrl + D in Face mode, as in the NURBS tab): the
    /// picked faces copied into an object of their own, picked with the
    /// move gizmo.
    pub fn duplicate_faces(&mut self) {
        let Some(obj) = self.active else { return };
        let Some(m) = self.mesh_of(obj).cloned() else { return };
        let fs = m.faces_of(&self.sel_faces);
        if fs.is_empty() {
            return;
        }
        self.checkpoint("Duplicate faces");
        let mut out = Mesh::new();
        let mut map: HashMap<u32, u32> = HashMap::new();
        for &f in &fs {
            let face = &m.faces[f];
            let loops: Vec<Vec<u32>> = face.loops.iter().map(|l| l.iter().map(|&v| *map.entry(v).or_insert_with(|| out.add_vert(m.pos[v as usize]))).collect()).collect();
            out.add_face(loops, face.mat);
        }
        let name = format!("{} faces", self.scene.get(obj).map(|o| o.name.clone()).unwrap_or_default());
        let id = self.scene.add(&name, out);
        self.set_mode(Mode::Object);
        self.sel_objs = vec![id];
        self.active = Some(id);
        self.tool = Tool::Move;
        self.toast(format!("{} face{} copied into \"{name}\": move them", fs.len(), if fs.len() > 1 { "s" } else { "" }), false);
        self.changed();
        self.refresh();
    }

    /// Isolate (Ctrl + I, Maya's Isolate Select): only the picked objects
    /// shown, again to show all; the camera does not move.
    pub fn toggle_isolate(&mut self) {
        if self.isolate.take().is_some() {
            self.toast("Isolate off: everything shown", false);
        } else {
            let mut ids: HashSet<u32> = self.sel_objs.iter().copied().collect();
            ids.extend(self.active);
            if ids.is_empty() {
                self.toast("Isolate: pick an object first", true);
                return;
            }
            let n = ids.len();
            self.isolate = Some(ids);
            self.toast(format!("Isolate: {n} object{} shown (Ctrl + I again: all)", if n > 1 { "s" } else { "" }), false);
        }
        self.changed();
        self.refresh();
    }

    /// Shown on screen: visible, and in the isolated set when there is one
    /// (a cutter with what it cuts).
    pub fn shown(&self, o: &crate::fpoly::scene::Object) -> bool {
        o.visible && self.isolate.as_ref().map(|s| s.contains(&o.id) || o.tool_of.map(|t| s.contains(&t)).unwrap_or(false)).unwrap_or(true)
    }

    // ---- multicut -------------------------------------------------------

    pub fn start_cut(&mut self) {
        self.tool = Tool::Cut;
        if self.mode != Mode::Edge {
            self.set_mode(Mode::Edge);
        }
        self.cut = None;
    }

    /// Where a Multi-Cut click at `p` lands (Maya's): on the object under
    /// the pointer (else the active one), a vertex within 10 points, else
    /// the edge within 12 at the exact place; Shift: in steps of 25 %.
    pub fn cut_target(&self, p: Vec2, shift: bool) -> Option<CutAt> {
        let view = self.view();
        let (o, d) = view.ray(p.x, p.y);
        let obj = ray_hit(&self.picks, o, d).map(|h| h.0).or(self.active)?;
        let m = self.mesh_of(obj)?;
        let mut best: Option<(f32, u32, u32, f32)> = None;
        for (a, b) in m.edges() {
            let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
            let (Some(sa), Some(sb)) = (self.screen_of(pa), self.screen_of(pb)) else { continue };
            let (dd, t) = seg_dist(p, sa, sb);
            if dd < 12.0 && best.map(|x| dd < x.0).unwrap_or(true) {
                let q = pa.lerp(pb, t as f64).as_vec3();
                if visible(&self.picks, &view, q) {
                    best = Some((dd, a, b, t));
                }
            }
        }
        let (_, a, b, t) = best?;
        let (sa, sb) = (self.screen_of(m.pos[a as usize])?, self.screen_of(m.pos[b as usize])?);
        let (da, db) = ((sa - p).length(), (sb - p).length());
        if da.min(db) < 10.0 {
            return Some(CutAt::Vertex(obj, if da <= db { a } else { b }));
        }
        // the place along the edge in space (the screen's fraction is not
        // it in perspective): the edge's point nearest the pointer's ray
        let mut t = {
            let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
            let (ro, rd) = (o.as_dvec3(), d.as_dvec3().normalize_or_zero());
            let e = pb - pa;
            let w = pa - ro;
            let (aa, bb, cc, dd, ee) = (e.dot(e), e.dot(rd), rd.dot(rd), e.dot(w), rd.dot(w));
            let den = aa * cc - bb * bb;
            if den.abs() > 1e-12 {
                ((bb * ee - cc * dd) / den).clamp(0.0, 1.0)
            } else {
                t as f64
            }
        };
        if shift {
            t = (t * 4.0).round() / 4.0;
            if t <= 0.0 {
                return Some(CutAt::Vertex(obj, a));
            }
            if t >= 1.0 {
                return Some(CutAt::Vertex(obj, b));
            }
        }
        Some(CutAt::Edge(obj, a, b, t.clamp(0.005, 0.995)))
    }

    /// The point a target stands for, in the object's space.
    pub fn cut_point(&self, at: CutAt) -> Option<DVec3> {
        let m = self.mesh_of(at.obj())?;
        let (a, b, t) = at.abt();
        Some(m.pos.get(a as usize)?.lerp(*m.pos.get(b as usize)?, t))
    }

    /// Whether a click there would join the point before across a face.
    pub fn cut_joins(&self, at: CutAt) -> bool {
        let Some(c) = &self.cut else { return false };
        let (Some(p), true) = (c.prev, c.obj == at.obj()) else { return false };
        let Some(m) = self.mesh_of(c.obj) else { return false };
        let (a, b, _) = at.abt();
        m.faces.iter().any(|f| {
            let has = |v: u32| f.corners().any(|x| x == v);
            has(p) && (has(a) && (a == b || has(b)))
        })
    }

    /// Ctrl over an edge: the loop a click would insert, as segments
    /// (computed on a copy, kept while the place does not change).
    pub fn loop_preview(&mut self, at: CutAt) -> Vec<(DVec3, DVec3)> {
        let CutAt::Edge(obj, a, b, t) = at else { return Vec::new() };
        let key = (obj, a, b, (t * 1000.0).round() as i64, self.rev);
        if let Some((k, segs)) = &self.loop_cache {
            if *k == key {
                return segs.clone();
            }
        }
        let Some(mut m) = self.mesh_of(obj).cloned() else { return Vec::new() };
        let made = ops::loop_cut(&mut m, (a, b), t);
        let segs: Vec<(DVec3, DVec3)> = made.iter().map(|&(x, y)| (m.pos[x as usize], m.pos[y as usize])).collect();
        self.loop_cache = Some((key, segs.clone()));
        segs
    }

    /// A click of the Multi-Cut: a point there (a vertex caught, or on an
    /// edge), joined to the one before across the face they share; on the
    /// chain's first point, the chain closes and ends. Ctrl: a loop through
    /// that place. The chain is one step of the object's history, set again
    /// at each click (each point named on the mesh as it was clicked).
    pub fn cut_click(&mut self, p: Vec2, shift: bool, ctrl: bool) {
        let Some(at) = self.cut_target(p, shift) else {
            self.end_cut();
            return;
        };
        let obj = at.obj();
        if self.cut.as_ref().map(|c| c.obj != obj).unwrap_or(false) {
            self.end_cut();
        }
        if ctrl {
            let CutAt::Edge(_, a, b, t) = at else {
                self.toast("Ctrl + click on an edge: a loop through that place", true);
                return;
            };
            let Some(edge) = self.eref_pairs(obj, &[(a, b)]).pop() else { return };
            self.cut = None;
            if let Some((_, made)) = self.make_step(obj, "Edge loop", EditOp::LoopCut { edge, t }, |_| None) {
                self.sel_edges = made.edges.clone();
            }
            return;
        }
        let prev = self.cut.as_ref().and_then(|c| c.prev);
        let pt = match at {
            CutAt::Vertex(_, v) => {
                if Some(v) == prev {
                    return;
                }
                let Some(r) = self.vref_list(obj, &[v]).pop() else { return };
                CutPt::Vertex(r)
            }
            CutAt::Edge(_, a, b, t) => {
                let Some(r) = self.eref_pairs(obj, &[(a, b)]).pop() else { return };
                CutPt::Edge(r, t)
            }
        };
        if std::env::var("FORME_CUT_DEBUG").is_ok() {
            eprintln!("cut at {at:?} prev {prev:?}");
        }
        let result = match self.cut.as_ref().map(|c| (c.key, c.pts.clone())) {
            None => {
                let before = self.scene.clone();
                self.push_edit(obj, EditOp::Cut { pts: vec![pt.clone()] }).map(|(key, made)| {
                    self.push_undo("Multi-Cut", before);
                    (key, vec![pt], made)
                })
            }
            Some((key, mut pts)) => {
                pts.push(pt);
                self.set_edit(obj, key, EditOp::Cut { pts: pts.clone() }).map(|made| (key, pts, made))
            }
        };
        match result {
            Ok((key, pts, made)) => {
                if made.restarted {
                    self.toast("Not on one face with the point before: a new start", true);
                }
                self.sel_edges = made.edges.clone();
                self.active = Some(obj);
                if made.closed {
                    self.cut = None;
                    self.toast("Multi-Cut closed on its first point", false);
                } else {
                    self.cut = Some(CutState { obj, key, pts, prev: made.verts.last().copied(), first: made.first });
                }
            }
            Err(e) => self.tell_failed("Multi-Cut", &e),
        }
    }

    /// Backspace during a Multi-Cut: its last point taken back.
    pub fn cut_back(&mut self) -> bool {
        let Some(c) = self.cut.as_ref() else { return false };
        let (obj, key, mut pts) = (c.obj, c.key, c.pts.clone());
        pts.pop();
        if pts.is_empty() {
            self.drop_edit(obj, key);
            self.cut = None;
            self.sel_edges.clear();
            return true;
        }
        if let Ok(made) = self.set_edit(obj, key, EditOp::Cut { pts: pts.clone() }) {
            self.sel_edges = made.edges.clone();
            self.cut = Some(CutState { obj, key, pts, prev: made.verts.last().copied(), first: made.first });
        }
        true
    }

    pub fn end_cut(&mut self) {
        self.cut = None;
    }

    /// Target Weld (Maya's, also on the marking menu): a point dragged onto
    /// another is welded there, the target staying where it is; in Edge
    /// mode an edge onto another, each end to the nearer end.
    pub fn start_weld(&mut self) {
        if self.mode != Mode::Vertex && self.mode != Mode::Edge {
            self.set_mode(Mode::Vertex);
        }
        self.end_cut();
        if self.tool == Tool::Cut {
            self.tool = Tool::Select;
        }
        self.weld = true;
        self.weld_from = None;
        self.toast("Target Weld: drag a point onto another (Esc ends)", false);
    }

    pub fn end_weld(&mut self) {
        self.weld = false;
        self.weld_from = None;
    }

    /// A press with Target Weld on: the point or edge under it is the one
    /// to weld.
    pub fn begin_weld(&mut self, p: Vec2) -> bool {
        let h = self.pick(p);
        match h {
            Hover::Vertex(o, _) | Hover::Edge(o, ..) => {
                self.weld_from = Some((o, h));
                true
            }
            _ => false,
        }
    }

    /// The button let go: welded onto what is under it.
    pub fn finish_weld(&mut self, p: Vec2) {
        let Some((obj, from)) = self.weld_from.take() else { return };
        let to = self.pick(p);
        let Some(m0) = self.mesh_of(obj).cloned() else { return };
        let pairs: Vec<(u32, u32)> = match (from, to) {
            (Hover::Vertex(_, a), Hover::Vertex(o, b)) if o == obj && a != b => vec![(a, b)],
            (Hover::Edge(_, a, b, _), Hover::Edge(o, c, d, _)) if o == obj && ekey(a, b) != ekey(c, d) => {
                let dist = |x: u32, y: u32| (m0.pos[x as usize] - m0.pos[y as usize]).length();
                if dist(a, c) + dist(b, d) <= dist(a, d) + dist(b, c) {
                    vec![(a, c), (b, d)]
                } else {
                    vec![(a, d), (b, c)]
                }
            }
            _ => {
                self.toast("Target Weld: let go on another point (or edge) of the same object", true);
                return;
            }
        };
        let refs: Vec<(hist::VRef, hist::VRef)> = {
            let vf = hist::vert_faces(&m0);
            pairs.iter().map(|&(a, b)| (hist::vref(&m0, &vf, a), hist::vref(&m0, &vf, b))).collect()
        };
        let Some((_, made)) = self.make_step(obj, "Target Weld", EditOp::Weld { pairs: refs }, |_| None) else { return };
        self.sel_edges.clear();
        self.sel_verts = if self.mode == Mode::Vertex { made.verts.clone() } else { Vec::new() };
        self.toast(format!("Target Weld: {} point{} welded{}", pairs.len(), if pairs.len() == 1 { "" } else { "s" }, if made.opened { " · the part is open there" } else { "" }), false);
    }

    /// Ctrl + right button › To Edge Loop: the loop of each picked edge.
    pub fn loops_of_picked(&mut self) {
        let Some(obj) = self.active else { return };
        let Some(m) = self.mesh_of(obj) else { return };
        let mut es: Vec<(u32, u32)> = Vec::new();
        for &e in &self.sel_edges {
            for x in edge_loop(m, e) {
                if !es.contains(&x) {
                    es.push(x);
                }
            }
        }
        self.put_edges(es, "Edge loop", false);
    }

    // ---- picking ----------------------------------------------------------

    fn screen_of(&self, p: DVec3) -> Option<Vec2> {
        self.view().project(p.as_vec3()).map(|s| Vec2::new(s[0], s[1]))
    }

    pub fn hover_at(&mut self, p: Vec2) {
        self.hover = self.pick(p);
    }

    pub fn pick(&self, p: Vec2) -> Hover {
        let view = self.view();
        let (o, d) = view.ray(p.x, p.y);
        let hit = ray_hit(&self.picks, o, d);
        match self.mode {
            Mode::Object => {
                if let Some((obj, f, ..)) = hit {
                    // a hole's wall is its cutter's (as in Forme: a Sub is
                    // its own element, hidden until picked or hovered)
                    return Hover::Object(self.owner_of_face(obj, f));
                }
                // the cutters' wires
                let mut best: Option<(f32, u32)> = None;
                for ob in self.scene.objects.iter().filter(|o| o.tool_of.is_some() && self.shown(o)) {
                    let Some(m) = self.mesh_of(ob.id) else { continue };
                    for (a, b) in m.edges() {
                        let (Some(sa), Some(sb)) = (self.screen_of(m.pos[a as usize]), self.screen_of(m.pos[b as usize])) else { continue };
                        let (dd, _) = seg_dist(p, sa, sb);
                        if dd < 7.0 && best.map(|x| dd < x.0).unwrap_or(true) {
                            best = Some((dd, ob.id));
                        }
                    }
                }
                best.map(|b| Hover::Object(b.1)).unwrap_or(Hover::None)
            }
            Mode::Face => match hit {
                Some((obj, f, ..)) if Some(obj) == self.active || self.active.is_none() => Hover::Face(obj, f),
                _ => Hover::None,
            },
            Mode::Edge => {
                let Some(obj) = self.active else { return Hover::None };
                let Some(m) = self.mesh_of(obj) else { return Hover::None };
                let mut best: Option<(f32, u32, u32, f32)> = None;
                for (a, b) in m.edges() {
                    let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
                    let (Some(sa), Some(sb)) = (self.screen_of(pa), self.screen_of(pb)) else { continue };
                    let (dd, t) = seg_dist(p, sa, sb);
                    if dd < 12.0 && best.map(|x| dd < x.0).unwrap_or(true) {
                        let q = pa.lerp(pb, t as f64).as_vec3();
                        if visible(&self.picks, &view, q) {
                            best = Some((dd, a, b, t));
                        }
                    }
                }
                best.map(|b| Hover::Edge(obj, b.1, b.2, b.3)).unwrap_or(Hover::None)
            }
            Mode::Vertex => {
                // Maya's: over a face, its corner nearest the pointer,
                // however far; off the part, the nearest one seen within
                // 30 points
                let Some(obj) = self.active else { return Hover::None };
                let Some(m) = self.mesh_of(obj) else { return Hover::None };
                let mut best: Option<(f32, u32)> = None;
                if let Some((o, f, ..)) = hit {
                    if o == obj {
                        for v in m.faces[f].corners() {
                            let Some(s) = self.screen_of(m.pos[v as usize]) else { continue };
                            let dd = (s - p).length();
                            if best.map(|x| dd < x.0).unwrap_or(true) {
                                best = Some((dd, v));
                            }
                        }
                        return best.map(|b| Hover::Vertex(obj, b.1)).unwrap_or(Hover::None);
                    }
                }
                let used: HashSet<u32> = m.faces.iter().flat_map(|f| f.corners()).collect();
                for v in used {
                    let Some(s) = self.screen_of(m.pos[v as usize]) else { continue };
                    let dd = (s - p).length();
                    if dd < 30.0 && best.map(|x| dd < x.0).unwrap_or(true) && visible(&self.picks, &view, m.pos[v as usize].as_vec3()) {
                        best = Some((dd, v));
                    }
                }
                best.map(|b| Hover::Vertex(obj, b.1)).unwrap_or(Hover::None)
            }
        }
    }

    /// The object whose result is under the pointer, whatever the mode.
    pub fn object_under(&self, p: Vec2) -> Option<u32> {
        let (o, d) = self.view().ray(p.x, p.y);
        ray_hit(&self.picks, o, d).map(|(obj, ..)| obj)
    }

    /// A component mode chosen on an object (Maya's marking menu over a
    /// mesh): that object is the one worked on.
    pub fn mode_on(&mut self, m: Mode, over: Option<u32>) {
        if let (Some(o), true) = (over, m != Mode::Object) {
            if self.active != Some(o) {
                self.active = Some(o);
                self.sel_objs = vec![o];
                self.sel_faces.clear();
                self.sel_edges.clear();
                self.sel_verts.clear();
            }
        }
        self.set_mode(m);
    }

    /// The object a face of `obj`'s result comes from: a cutter's when its
    /// boolean made it, else `obj`.
    pub fn owner_of_face(&self, obj: u32, f: usize) -> u32 {
        let Some(e) = self.evals.get(&obj) else { return obj };
        let Some(face) = e.mesh.faces.get(f) else { return obj };
        let o = e.origin.get(&face.id).copied().unwrap_or(obj);
        if self.scene.get(o).map(|x| x.tool_of.is_some() && x.visible).unwrap_or(false) {
            o
        } else {
            obj
        }
    }

    /// A click: what is under the pointer picked (Shift adds or toggles,
    /// Ctrl takes away).
    pub fn click(&mut self, p: Vec2, shift: bool, ctrl: bool) {
        let h = self.pick(p);
        let before = (self.sel_objs.clone(), self.sel_faces.clone(), self.sel_edges.clone(), self.sel_verts.clone());
        if !shift && !ctrl {
            self.sel_faces.clear();
            self.sel_edges.clear();
            self.sel_verts.clear();
            if self.mode == Mode::Object {
                self.sel_objs.clear();
            }
        }
        match h {
            Hover::Object(o) => {
                combo(&mut self.sel_objs, o, shift, ctrl);
                self.active = self.sel_objs.first().copied();
            }
            Hover::Face(o, f) => {
                self.active = Some(o);
                if let Some(id) = self.mesh_of(o).map(|m| m.faces[f].id) {
                    combo(&mut self.sel_faces, id, shift, ctrl);
                }
            }
            Hover::Edge(o, a, b, _) => {
                self.active = Some(o);
                let k = ekey(a, b);
                combo(&mut self.sel_edges, k, shift, ctrl);
            }
            Hover::Vertex(o, v) => {
                self.active = Some(o);
                combo(&mut self.sel_verts, v, shift, ctrl);
            }
            Hover::None => {}
        }
        let _ = before;
        self.last_stays_if_same();
    }

    fn last_stays_if_same(&mut self) {}

    /// Double-click on an edge: its loop (straight on through four-edge
    /// points); on a face: the faces joined to it.
    pub fn double_click(&mut self, p: Vec2) {
        match self.pick(p) {
            Hover::Edge(o, a, b, _) => {
                let Some(m) = self.mesh_of(o) else { return };
                // a hard edge: its run (a hole's rim whole); else the loop
                let hard = crate::fpoly::select::edge_angles(m).get(&ekey(a, b)).map(|x| *x > self.hard_angle).unwrap_or(false);
                let lp = if hard { crate::fpoly::select::hard_run(m, (a, b), self.hard_angle) } else { edge_loop(m, (a, b)) };
                for e in lp {
                    if !self.sel_edges.contains(&e) {
                        self.sel_edges.push(e);
                    }
                }
            }
            Hover::Face(o, f) => {
                let Some(m) = self.mesh_of(o).cloned() else { return };
                let t = m.topo();
                let mut seen = vec![false; m.faces.len()];
                let mut stack = vec![f];
                while let Some(x) = stack.pop() {
                    if seen[x] {
                        continue;
                    }
                    seen[x] = true;
                    for l in &m.faces[x].loops {
                        for i in 0..l.len() {
                            if let Some(c) = t.half.get(&(l[(i + 1) % l.len()], l[i])) {
                                stack.push(c.face as usize);
                            }
                        }
                    }
                }
                for (i, s) in seen.iter().enumerate() {
                    if *s && !self.sel_faces.contains(&m.faces[i].id) {
                        self.sel_faces.push(m.faces[i].id);
                    }
                }
            }
            _ => {}
        }
    }

    /// The object edge tools work on: the active one, else the first
    /// picked; Edge mode set.
    fn edge_target(&mut self) -> Option<u32> {
        let obj = self.active.or(self.sel_objs.first().copied()).or_else(|| self.scene.objects.iter().find(|o| o.tool_of.is_none() && o.visible).map(|o| o.id))?;
        // a cutter picked: the object it cuts
        let obj = self.scene.get(obj).and_then(|o| o.tool_of).unwrap_or(obj);
        if self.mode != Mode::Edge {
            self.set_mode(Mode::Edge);
        }
        self.active = Some(obj);
        self.refresh();
        Some(obj)
    }

    fn put_edges(&mut self, es: Vec<(u32, u32)>, what: &str, add: bool) {
        if !add {
            self.sel_edges.clear();
        }
        for e in es {
            if !self.sel_edges.contains(&e) {
                self.sel_edges.push(e);
            }
        }
        self.toast(format!("{what}: {} edges", self.sel_edges.len()), false);
    }

    /// H: every hard edge of the object (faces meeting past the angle).
    pub fn select_hard(&mut self, add: bool) {
        let Some(obj) = self.edge_target() else { return };
        let Some(m) = self.mesh_of(obj) else { return };
        let es = crate::fpoly::select::hard_edges(m, self.hard_angle);
        self.put_edges(es, &format!("Hard edges past {:.0}°", self.hard_angle), add);
    }

    /// Shift + H: the booleans' seams (where a tool's faces meet the
    /// part's); `tool` only that one's.
    pub fn select_seams(&mut self, tool: Option<u32>, add: bool) {
        let Some(obj) = self.edge_target() else { return };
        let Some(e) = self.evals.get(&obj) else { return };
        let es = crate::fpoly::select::boolean_edges(&e.mesh, &e.origin, tool);
        let what = match tool.and_then(|t| self.scene.get(t)) {
            Some(t) => format!("{}'s seams", t.name),
            None => "Boolean seams".to_string(),
        };
        self.put_edges(es, &what, add);
    }

    /// > and <: grow along hard edges, shrink from the ends.
    pub fn grow_edges(&mut self, grow: bool) {
        let Some(obj) = self.active else { return };
        let Some(m) = self.mesh_of(obj) else { return };
        let es = if grow { crate::fpoly::select::grow(m, &self.sel_edges, self.hard_angle) } else { crate::fpoly::select::shrink(&self.sel_edges) };
        self.sel_edges = es;
    }

    pub fn marquee(&mut self, a: Vec2, b: Vec2, shift: bool, ctrl: bool) {
        let (lo, hi) = (a.min(b), a.max(b));
        let inside = |s: Vec2| s.x >= lo.x && s.x <= hi.x && s.y >= lo.y && s.y <= hi.y;
        if !shift && !ctrl {
            match self.mode {
                Mode::Object => self.sel_objs.clear(),
                Mode::Face => self.sel_faces.clear(),
                Mode::Edge => self.sel_edges.clear(),
                Mode::Vertex => self.sel_verts.clear(),
            }
        }
        let view = self.view();
        match self.mode {
            Mode::Object => {
                for o in &self.scene.objects {
                    let Some(m) = self.mesh_of(o.id) else { continue };
                    if m.pos.iter().any(|p| self.screen_of(*p).map(inside).unwrap_or(false)) {
                        combo(&mut self.sel_objs, o.id, shift, ctrl);
                    }
                }
            }
            _ => {
                let Some(obj) = self.active else { return };
                let Some(m) = self.mesh_of(obj).cloned() else { return };
                match self.mode {
                    Mode::Vertex => {
                        for v in m.faces.iter().flat_map(|f| f.corners()).collect::<HashSet<u32>>() {
                            let p = m.pos[v as usize];
                            if self.screen_of(p).map(inside).unwrap_or(false) && visible(&self.picks, &view, p.as_vec3()) {
                                combo(&mut self.sel_verts, v, shift, ctrl);
                            }
                        }
                    }
                    Mode::Edge => {
                        for (a, b) in m.edges() {
                            let mid = (m.pos[a as usize] + m.pos[b as usize]) * 0.5;
                            if self.screen_of(mid).map(inside).unwrap_or(false) && visible(&self.picks, &view, mid.as_vec3()) {
                                combo(&mut self.sel_edges, (a, b), shift, ctrl);
                            }
                        }
                    }
                    Mode::Face => {
                        for (fi, f) in m.faces.iter().enumerate() {
                            let c = m.face_centre(fi);
                            let n = m.face_normal(fi);
                            let toward = (view.eye.as_dvec3() - c).dot(n) > 0.0;
                            if toward && self.screen_of(c).map(inside).unwrap_or(false) {
                                combo(&mut self.sel_faces, f.id, shift, ctrl);
                            }
                        }
                    }
                    Mode::Object => {}
                }
            }
        }
    }

    // ---- moves ------------------------------------------------------------

    /// The vertices the components picked move (of the active object).
    pub fn picked_verts(&self) -> Vec<u32> {
        let Some(obj) = self.active else { return vec![] };
        let Some(m) = self.mesh_of(obj) else { return vec![] };
        let mut vs: HashSet<u32> = HashSet::new();
        match self.mode {
            Mode::Vertex => vs.extend(self.sel_verts.iter().copied()),
            Mode::Edge => {
                for &(a, b) in &self.sel_edges {
                    vs.insert(a);
                    vs.insert(b);
                }
            }
            Mode::Face => {
                for f in m.faces_of(&self.sel_faces) {
                    vs.extend(m.faces[f].corners());
                }
            }
            Mode::Object => {}
        }
        let mut v: Vec<u32> = vs.into_iter().filter(|&v| (v as usize) < m.pos.len()).collect();
        v.sort_unstable();
        v
    }

    /// Where the gizmo sits: the middle of what is picked.
    pub fn pivot(&self) -> Option<DVec3> {
        if self.mode == Mode::Object {
            let mut acc: Option<(DVec3, DVec3)> = None;
            for id in &self.sel_objs {
                if let Some((l, h)) = self.mesh_of(*id).and_then(|m| m.bounds()) {
                    acc = Some(match acc {
                        None => (l, h),
                        Some((a, b)) => (a.min(l), b.max(h)),
                    });
                }
            }
            return acc.map(|(l, h)| (l + h) * 0.5);
        }
        let obj = self.active?;
        let m = self.mesh_of(obj)?;
        let vs = self.picked_verts();
        if vs.is_empty() {
            return None;
        }
        Some(vs.iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / vs.len() as f64)
    }

    /// The manipulator's frame: frozen while a drag lasts, else by the
    /// orientation chosen (W, E or R held with a left click).
    pub fn gizmo_rot(&self) -> DQuat {
        if let Some(Drag::Gizmo { rot, .. }) = &self.drag {
            return *rot;
        }
        match self.orient {
            Orient::World => DQuat::IDENTITY,
            Orient::Component if self.mode != Mode::Object => self.component_frame().or_else(|| self.object_frame()).unwrap_or(DQuat::IDENTITY),
            _ => self.object_frame().unwrap_or(DQuat::IDENTITY),
        }
    }

    /// The object's own frame: its largest face's normal up, its longest
    /// edge along X (an object's points are kept in the world: a box
    /// turned keeps its sides' frame this way).
    fn object_frame(&self) -> Option<DQuat> {
        let obj = if self.mode == Mode::Object { self.sel_objs.first().copied() } else { self.active }?;
        let m = self.mesh_of(obj)?;
        let f = (0..m.faces.len()).max_by(|&a, &b| m.face_area(a).total_cmp(&m.face_area(b)))?;
        let l = &m.faces[f].loops[0];
        let x = (0..l.len()).map(|i| m.pos[l[(i + 1) % l.len()] as usize] - m.pos[l[i] as usize]).max_by(|a, b| a.length().total_cmp(&b.length()))?;
        Some(frame_from(m.face_normal(f), x))
    }

    /// The picked components' frame (Maya's Component): Y along their
    /// faces' mean normal (the faces picked, those on either side of the
    /// edges, round the points), X along the first edge.
    fn component_frame(&self) -> Option<DQuat> {
        let obj = self.active?;
        let m = self.mesh_of(obj)?;
        let mut faces: Vec<usize> = Vec::new();
        let mut x = DVec3::ZERO;
        match self.mode {
            Mode::Face => {
                faces = m.faces_of(&self.sel_faces);
                if let Some(&f) = faces.first() {
                    let l = &m.faces[f].loops[0];
                    x = m.pos[l[1] as usize] - m.pos[l[0] as usize];
                }
            }
            Mode::Edge => {
                for &(a, b) in &self.sel_edges {
                    if x == DVec3::ZERO && (a as usize) < m.pos.len() && (b as usize) < m.pos.len() {
                        x = m.pos[b as usize] - m.pos[a as usize];
                    }
                    for f in 0..m.faces.len() {
                        let c: Vec<u32> = m.faces[f].corners().collect();
                        if c.contains(&a) && c.contains(&b) && !faces.contains(&f) {
                            faces.push(f);
                        }
                    }
                }
            }
            Mode::Vertex => {
                for f in 0..m.faces.len() {
                    if m.faces[f].corners().any(|v| self.sel_verts.contains(&v)) {
                        faces.push(f);
                    }
                }
            }
            Mode::Object => return None,
        }
        let n: DVec3 = faces.iter().map(|&f| m.face_normal(f) * m.face_area(f).max(1e-9)).sum();
        if n.length() < 1e-9 {
            return None;
        }
        if x == DVec3::ZERO {
            if let Some(&f) = faces.first() {
                let l = &m.faces[f].loops[0];
                x = m.pos[l[1] as usize] - m.pos[l[0] as usize];
            }
        }
        Some(frame_from(n, x))
    }

    /// The gizmo's place and its arrows' length in the world (the common
    /// manipulator's, on screen).
    pub fn gizmo_frame(&self) -> Option<(DVec3, f64)> {
        let p = self.pivot()?;
        Some((p, crate::gizmo::length_at(&self.view(), p, crate::gizmo::ARROW)))
    }

    pub fn gizmo_axes(&self) -> Option<(Vec2, [Vec2; 3])> {
        let (p, len) = self.gizmo_frame()?;
        let c = self.screen_of(p)?;
        let rot = self.gizmo_rot();
        let mut ends = [Vec2::ZERO; 3];
        for (k, ax) in AXES.iter().enumerate() {
            ends[k] = self.screen_of(p + rot * *ax * len)?;
        }
        Some((c, ends))
    }

    /// The common manipulator's arrows (the pivot, each tip).
    pub fn gizmo_tips(&self) -> Option<(egui::Pos2, [Option<egui::Pos2>; 3])> {
        crate::gizmo::tips(&self.view(), self.pivot()?, self.gizmo_rot())
    }

    pub fn gizmo_rings(&self) -> Option<[Vec<(egui::Pos2, bool)>; 3]> {
        Some(crate::gizmo::rings(&self.view(), self.pivot()?, self.gizmo_rot()))
    }

    /// The move's plane squares on screen, by the axis each is square to
    /// (the harnesses').
    pub fn gizmo_planes(&self) -> Option<[[Vec2; 4]; 3]> {
        let (c, tips) = self.gizmo_tips()?;
        let mut out = [[Vec2::ZERO; 4]; 3];
        for (n, (a, b)) in crate::gizmo::PLANES {
            let (Some(ta), Some(tb)) = (tips[a], tips[b]) else { return None };
            out[n] = crate::gizmo::plane_square(c, ta, tb).map(|p| Vec2::new(p.x, p.y));
        }
        Some(out)
    }

    /// Ring `k` of the rotation on screen (the harnesses').
    pub fn gizmo_ring(&self, k: usize) -> Vec<Vec2> {
        self.gizmo_rings().map(|r| r[k].iter().map(|(p, _)| Vec2::new(p.x, p.y)).collect()).unwrap_or_default()
    }

    /// The points a drag would move (the picked points, or the picked
    /// objects' every point).
    fn moved_points(&self) -> Vec<DVec3> {
        if self.mode == Mode::Object {
            return self.sel_objs.iter().filter_map(|id| self.mesh_of(*id)).flat_map(|m| m.pos.iter().copied()).collect();
        }
        let Some(m) = self.active.and_then(|a| self.mesh_of(a)) else { return vec![] };
        self.picked_verts().iter().filter_map(|&v| m.pos.get(v as usize).copied()).collect()
    }

    /// R's side squares (Forme's): the middle of each side of the box round
    /// what is picked, in the manipulator's frame.
    pub fn gizmo_sides(&self) -> Vec<(crate::gizmo::Part, egui::Pos2)> {
        let rot = self.gizmo_rot();
        let Some((lo, hi)) = crate::gizmo::box_of(&self.moved_points(), rot) else { return vec![] };
        let view = self.view();
        crate::gizmo::side_points(lo, hi, rot).into_iter().filter_map(|(x, q)| crate::gizmo::world(&view, q).map(|s| (x, s))).collect()
    }

    /// The last extrusion's arrow (Forme NURBS's, while its card shows):
    /// from the middle of its faces along their mean normal; its base and
    /// tip in the world.
    pub fn extrude_arrow(&self) -> Option<(DVec3, DVec3)> {
        if !self.last_open() {
            return None;
        }
        let Some(Last::Extrude { obj, key, .. }) = &self.last else { return None };
        let made = self.evals.get(obj)?.edit_made.get(key)?;
        let m = self.mesh_of(*obj)?;
        let fs = m.faces_of(&made.faces);
        let area: f64 = fs.iter().map(|&f| m.face_area(f)).sum();
        if fs.is_empty() || area < 1e-12 {
            return None;
        }
        let base = fs.iter().map(|&f| m.face_centre(f) * m.face_area(f)).sum::<DVec3>() / area;
        let n = fs.iter().map(|&f| m.face_normal(f) * m.face_area(f)).sum::<DVec3>().normalize_or_zero();
        if n.length() < 0.5 {
            return None;
        }
        Some((base, crate::gizmo::push_tip(&self.view(), base, n)))
    }

    /// The arrow under the pointer.
    pub fn extrude_arrow_at(&self, p: Vec2) -> bool {
        let Some((a, b)) = self.extrude_arrow() else { return false };
        match (self.screen_of(a), self.screen_of(b)) {
            (Some(sa), Some(sb)) => crate::gizmo::push_at(egui::pos2(sa.x, sa.y), egui::pos2(sb.x, sb.y), egui::pos2(p.x, p.y)),
            _ => false,
        }
    }

    pub fn begin_arrow(&mut self, start: Vec2) -> bool {
        let Some((a, b)) = self.extrude_arrow() else { return false };
        let Some(Last::Extrude { d, .. }) = &self.last else { return false };
        let n = (b - a).normalize_or_zero();
        let (Some(sa), Some(sb)) = (self.screen_of(a), self.screen_of(a + n)) else { return false };
        self.drag = Some(Drag::Arrow { start, d0: *d, per_mm: sb - sa, scene_before: self.scene.clone() });
        true
    }

    /// The arrow dragged: the depth along it (Ctrl or the Snap setting:
    /// half millimetres), out adds, in cuts.
    pub fn update_arrow(&mut self, p: Vec2, snap: bool) {
        let Some(Drag::Arrow { start, d0, per_mm, .. }) = self.drag.clone() else { return };
        let mut d = d0 + ((p - start).dot(per_mm) / per_mm.length_squared().max(1e-9)) as f64;
        if snap {
            d = (d * 2.0).round() / 2.0;
        } else {
            d = (d * 100.0).round() / 100.0;
        }
        if d.abs() < 1e-6 {
            d = if d0 >= 0.0 { 0.01 } else { -0.01 };
        }
        self.redo_last(d, 0);
    }

    pub fn drag_is_arrow(&self) -> bool {
        matches!(self.drag, Some(Drag::Arrow { .. }))
    }

    /// The handle a drag holds.
    pub fn drag_handle(&self) -> Option<usize> {
        match &self.drag {
            Some(Drag::Gizmo { axis, .. }) => Some(*axis),
            _ => None,
        }
    }

    pub fn gizmo_handle_at(&self, p: Vec2) -> Option<usize> {
        let q = egui::pos2(p.x, p.y);
        let part = match self.tool {
            Tool::Move => {
                let (c, tips) = self.gizmo_tips()?;
                crate::gizmo::move_at(c, &tips, q)
            }
            Tool::Rotate => crate::gizmo::ring_at(&self.gizmo_rings()?, q),
            Tool::Scale => {
                let c = self.pivot().and_then(|x| crate::gizmo::world(&self.view(), x));
                crate::gizmo::scale_at(&self.gizmo_sides(), c, q)
            }
            _ => None,
        }?;
        Some(handle_of(part))
    }

    /// The point under the pointer a V snap lands on: the nearest point
    /// seen within 40 points of it, of any object, those being moved
    /// aside.
    fn snap_point(&self, p: Vec2, verts: &[(u32, Vec<u32>)], objs: &[u32]) -> Option<DVec3> {
        let view = self.view();
        let mut best: Option<(f32, DVec3)> = None;
        for o in self.scene.objects.iter().filter(|o| self.shown(o) && o.tool_of.is_none() && !objs.contains(&o.id)) {
            let Some(m) = self.mesh_of(o.id) else { continue };
            let skip: HashSet<u32> = verts.iter().filter(|(id, _)| *id == o.id).flat_map(|(_, vs)| vs.iter().copied()).collect();
            let used: HashSet<u32> = m.faces.iter().flat_map(|f| f.corners()).collect();
            for v in used {
                if skip.contains(&v) {
                    continue;
                }
                let q = m.pos[v as usize];
                let Some(sp) = self.screen_of(q) else { continue };
                let d = (sp - p).length();
                if d < 40.0 && best.map(|b| d < b.0).unwrap_or(true) && visible(&self.picks, &view, q.as_vec3()) {
                    best = Some((d, q));
                }
            }
        }
        best.map(|b| b.1)
    }

    pub fn begin_gizmo(&mut self, axis: usize, start: Vec2) {
        let before = self.scene.clone();
        let rot = self.gizmo_rot();
        if self.mode == Mode::Object {
            let objs = self.sel_objs.clone();
            let orig: Vec<crate::fpoly::scene::Object> = objs.iter().filter_map(|id| self.scene.get(*id).cloned()).collect();
            let from: Vec<DVec3> = objs.iter().filter_map(|id| self.mesh_of(*id)).flat_map(|m| m.pos.iter().copied()).collect();
            let Some(pivot) = self.pivot() else { return };
            self.drag = Some(Drag::Gizmo { axis, start, before, orig, verts: vec![], objs, moved: DVec3::ZERO, label: "Move", rot, from, refs: vec![], key: None, pivot });
            return;
        }
        let Some(obj) = self.active else { return };
        // the points as the history gives them; their Move step is made
        // only once the pointer really moves (update_gizmo): a click on
        // the gizmo adds nothing
        let vs = self.picked_verts();
        self.begin_points_drag(axis, start, before, obj, vs, "Move", rot);
    }

    /// A drag of points (`vs`, of the mesh shown) by the gizmo.
    fn begin_points_drag(&mut self, axis: usize, start: Vec2, before: Scene, obj: u32, vs: Vec<u32>, label: &'static str, rot: DQuat) {
        let Some(m) = self.mesh_of(obj) else { return };
        let vs: Vec<u32> = vs.into_iter().filter(|&v| (v as usize) < m.pos.len()).collect();
        if vs.is_empty() {
            return;
        }
        let from: Vec<DVec3> = vs.iter().map(|&v| m.pos[v as usize]).collect();
        let refs = hist::vrefs(m, &vs);
        let pivot = from.iter().sum::<DVec3>() / from.len() as f64;
        self.drag = Some(Drag::Gizmo { axis, start, before, orig: vec![], verts: vec![(obj, vs)], objs: vec![], moved: DVec3::ZERO, label, rot, from, refs, key: None, pivot });
    }

    /// The drag goes on, free (Romain, 4 déc.: in half millimetres it went
    /// by jumps on a small part); with `snap` (Ctrl held) an arrow or a
    /// square moves by half millimetres, a ring turns by 15°, a cube scales
    /// by 0.01.
    pub fn update_gizmo(&mut self, p: Vec2, snap: bool) {
        let Some((axis, start, verts, objs, rot, key, pv)) = (match &self.drag {
            Some(Drag::Gizmo { axis, start, verts, objs, rot, key, pivot, .. }) => Some((*axis, *start, verts.clone(), objs.clone(), *rot, *key, *pivot)),
            _ => None,
        }) else {
            return;
        };
        // a press with a hand's tremor moves nothing (no Move step)
        if key.is_none() && (p - start).length() < DRAG_START {
            return;
        }
        let view = self.view();
        let dist = (view.eye.as_dvec3() - pv).length() as f32;
        let len = crate::gizmo::length_at(&view, pv, crate::gizmo::ARROW);
        let _ = dist;
        // V held (Maya's point snap): the move lands on the point under the
        // pointer, along the arrow or in the square's plane
        let vsnap = if self.v_held && (axis <= H_FREE || (H_PLANE..H_PLANE + 3).contains(&axis)) { self.snap_point(p, &verts, &objs) } else { None };
        let tag = if vsnap.is_some() { " · on the point (V)" } else { "" };
        // what the drag does to a point, and how much it is (for undo)
        let (xf, amount): (Box<dyn Fn(DVec3) -> DVec3>, f64) = if axis < 3 {
            let ax = rot * AXES[axis];
            let (Some(a), Some(b)) = (self.screen_of(pv), self.screen_of(pv + ax)) else { return };
            let s = b - a;
            let mut t = ((p - start).dot(s) / s.length_squared().max(1e-9)) as f64;
            if snap {
                t = (t * 2.0).round() / 2.0;
            }
            if let Some(q) = vsnap {
                t = (q - pv).dot(ax);
            }
            let delta = ax * t;
            self.readout = Some(format!("Move {} {} {}{tag}", fmt(delta.x), fmt(delta.y), fmt(delta.z)));
            (Box::new(move |q| q + delta), t.abs())
        } else if axis == H_FREE {
            let (_, right, up) = view.basis();
            let k = view.pixel_size_at(dist);
            let mut d = ((right * (p.x - start.x) - up * (p.y - start.y)) * k).as_dvec3();
            if snap {
                d = (d * 2.0).round() / 2.0;
            }
            if let Some(q) = vsnap {
                d = q - pv;
            }
            self.readout = Some(format!("Move {} {} {}{tag}", fmt(d.x), fmt(d.y), fmt(d.z)));
            (Box::new(move |q| q + d), d.length())
        } else if (H_PLANE..H_PLANE + 3).contains(&axis) {
            // the pointer's ray on the plane through the pivot
            let n = rot * AXES[axis - H_PLANE];
            let on = |q: Vec2| -> Option<DVec3> {
                let (o, d) = view.ray(q.x, q.y);
                let (o, d) = (o.as_dvec3(), d.as_dvec3());
                let den = d.dot(n);
                let t = (pv - o).dot(n) / den;
                (den.abs() > 1e-3 && t > 0.0).then(|| o + d * t)
            };
            let (Some(a), Some(b)) = (on(start), on(p)) else { return };
            let mut d = b - a;
            d -= n * d.dot(n);
            if snap {
                d = (d * 2.0).round() / 2.0;
            }
            if let Some(q) = vsnap {
                d = q - pv;
                d -= n * d.dot(n);
            }
            self.readout = Some(format!("Move {} {} {}{tag}", fmt(d.x), fmt(d.y), fmt(d.z)));
            (Box::new(move |q| q + d), d.length())
        } else if (H_ROT..H_ROT + 3).contains(&axis) {
            // the ring's point grabbed (the nearest on screen, on the side
            // facing the eye) and the way it runs there: the pointer's
            // travel along it is the arc turned
            let ax = rot * AXES[axis - H_ROT];
            let eye = view.eye.as_dvec3();
            let mut best: Option<(f32, DVec3)> = None;
            let (ru, rw) = (rot * AXES[(axis - H_ROT + 1) % 3], rot * AXES[(axis - H_ROT + 2) % 3]);
            let ring = (0..=72).map(|i| i as f64 / 72.0 * std::f64::consts::TAU).map(|t| pv + (ru * t.cos() + rw * t.sin()) * len * 0.9);
            for g in ring {
                let Some(s) = self.screen_of(g) else { continue };
                let back = if (g - pv).dot(eye - pv) < 0.0 { 6.0 } else { 0.0 };
                let dd = (s - start).length() + back;
                if best.map(|b| dd < b.0).unwrap_or(true) {
                    best = Some((dd, g));
                }
            }
            let Some((_, g)) = best else { return };
            let tan = ax.cross(g - pv).normalize_or_zero();
            let (Some(a), Some(b)) = (self.screen_of(g), self.screen_of(g + tan * len * 0.05)) else { return };
            let per_mm = (b - a) / (len * 0.05) as f32;
            let arc = ((p - start).dot(per_mm) / per_mm.length_squared().max(1e-9)) as f64;
            let mut deg = (arc / (len * 0.9)).to_degrees();
            deg = if snap { (deg / 15.0).round() * 15.0 } else { deg.round() };
            let q = glam::DQuat::from_axis_angle(ax, deg.to_radians());
            self.readout = Some(format!("Rotate {}° round {}", fmt(deg), ["X", "Y", "Z"][axis - H_ROT]));
            (Box::new(move |x| pv + q * (x - pv)), deg.abs())
        } else if axis == H_SCALE_ALL {
            let mut f = 2f64.powf(((p.x - start.x) / 120.0) as f64);
            if snap {
                f = (f * 100.0).round() / 100.0;
            }
            let f = f.clamp(0.02, 100.0);
            self.readout = Some(format!("Scale {}", fmt(f)));
            (Box::new(move |x| pv + (x - pv) * f), (f - 1.0).abs())
        } else if (H_SIDE..H_SIDE + 6).contains(&axis) {
            // a side square (Forme's): that side along its axis, the side
            // across staying
            let (a, pos) = ((axis - H_SIDE) / 2, (axis - H_SIDE) % 2 == 1);
            let Some((lo, hi)) = (match &self.drag {
                Some(Drag::Gizmo { from, .. }) => crate::gizmo::box_of(from, rot),
                _ => None,
            }) else {
                return;
            };
            let ax = rot * AXES[a];
            let mid = (lo + hi) * 0.5;
            let (mut grip, mut stay) = (mid, mid);
            grip[a] = if pos { hi[a] } else { lo[a] };
            stay[a] = if pos { lo[a] } else { hi[a] };
            let (grip, stay) = (rot * grip, rot * stay);
            let (Some(sa), Some(sb)) = (self.screen_of(stay), self.screen_of(grip)) else { return };
            let sv = sb - sa;
            let mut f = 1.0 + ((p - start).dot(sv) / sv.length_squared().max(1e-9)) as f64;
            if snap {
                f = (f * 100.0).round() / 100.0;
            }
            let f = f.clamp(0.02, 100.0);
            self.readout = Some(format!("Scale {} along {}", fmt(f), ["X", "Y", "Z"][a]));
            (Box::new(move |x| x + ax * ((f - 1.0) * (x - stay).dot(ax))), (f - 1.0).abs())
        } else {
            let ax = rot * AXES[(axis - H_SCALE).min(2)];
            let (Some(a), Some(b)) = (self.screen_of(pv), self.screen_of(pv + ax * len)) else { return };
            let s = b - a;
            let mut f = 1.0 + ((p - start).dot(s) / s.length_squared().max(1e-9)) as f64;
            if snap {
                f = (f * 100.0).round() / 100.0;
            }
            let f = f.clamp(0.02, 100.0);
            self.readout = Some(format!("Scale {} along {}", fmt(f), ["X", "Y", "Z"][(axis - H_SCALE).min(2)]));
            (Box::new(move |x| x + ax * ((f - 1.0) * (x - pv).dot(ax))), (f - 1.0).abs())
        };
        // whole objects: moved with their history (its steps' places too)
        if !objs.is_empty() {
            let o0 = xf(DVec3::ZERO);
            let lin = DMat3::from_cols(xf(DVec3::X) - o0, xf(DVec3::Y) - o0, xf(DVec3::Z) - o0);
            let orig = match &self.drag {
                Some(Drag::Gizmo { orig, .. }) => orig.clone(),
                _ => vec![],
            };
            for o in orig {
                let mut x = o;
                x.transform(&*xf, lin);
                if let Some(slot) = self.scene.get_mut(x.id) {
                    *slot = x;
                }
            }
            self.changed();
            self.refresh();
        }
        // points: one Move step of the object's history, its moves from
        // where they were when the drag began
        if let Some((obj, _)) = verts.first() {
            let op = match &self.drag {
                Some(Drag::Gizmo { from, refs, .. }) => EditOp::Move { pts: refs.iter().zip(from).map(|(r, q)| (r.clone(), (xf(*q) - *q).to_array())).collect() },
                _ => return,
            };
            match key {
                Some(k) => {
                    if let Err(e) = self.set_edit(*obj, k, op) {
                        self.tell_failed("Move", &e);
                    }
                }
                None => match self.push_edit(*obj, op) {
                    Ok((k, _)) => {
                        if let Some(Drag::Gizmo { key, .. }) = &mut self.drag {
                            *key = Some(k);
                        }
                    }
                    Err(e) => {
                        self.tell_failed("Move", &e);
                        return;
                    }
                },
            }
        }
        if let Some(Drag::Gizmo { moved, .. }) = &mut self.drag {
            *moved = DVec3::X * amount;
        }
    }

    pub fn end_drag(&mut self) {
        match self.drag.take() {
            Some(Drag::Gizmo { before, moved, label, .. }) => {
                if moved.length() > 1e-12 {
                    self.push_undo(label, before);
                    self.commit_seams();
                } else if before != self.scene {
                    // a press on the gizmo that moved nothing changes nothing:
                    // the modifiers it applied for the move come back
                    self.scene = before;
                    self.changed();
                    self.refresh();
                }
            }
            Some(Drag::Extrude { obj, key, scene_before, picked, .. }) => {
                // the last operation already holds the size reached; let go
                // where it began (its step off), nothing was made
                let on = self.scene.get(obj).and_then(|o| o.edit_at(key).map(|i| o.edits[i].on)).unwrap_or(false);
                if !on {
                    self.scene = scene_before;
                    self.last = None;
                    self.changed();
                    self.refresh();
                    self.put_picked(picked);
                } else {
                    let label = if matches!(self.last, Some(Last::EdgeExtrude { .. })) { "Extrude edges" } else { "Extrude" };
                    let now = self.picked();
                    self.put_picked(picked);
                    self.push_undo(label, scene_before);
                    self.put_picked(now);
                    self.last_picked = Some(self.picked());
                }
            }
            Some(Drag::Arrow { scene_before, .. }) => {
                // the extrusion's own step holds its depth
                let _ = scene_before;
            }
            Some(Drag::MidEdit { scene_before, .. }) => {
                if scene_before != self.scene {
                    // the middle drag is part of the operation's own step:
                    // its scene before the operation stays the undo point
                    let _ = scene_before;
                }
            }
            _ => {}
        }
        self.readout = None;
    }

    /// Shift + press on faces in Face mode (or on border edges in Edge
    /// mode, Maya's quick edge extrude): the extrusion follows the pointer
    /// along their normal (the edges: out in their faces' plane).
    pub fn begin_shift_extrude(&mut self, start: Vec2) -> bool {
        let Some(obj) = self.active else { return false };
        let edges = self.mode == Mode::Edge;
        if !(self.mode == Mode::Face && !self.sel_faces.is_empty()) && !(edges && !self.sel_edges.is_empty()) {
            return false;
        }
        let Some(before) = self.mesh_of(obj) else { return false };
        if edges && forme_poly::maya::extrude_edges(before, &self.sel_edges, 0.0).is_err() {
            return false;
        }
        let (n, c) = if edges {
            let Ok(r) = forme_poly::maya::extrude_edges(before, &self.sel_edges, 1.0) else { return false };
            // the copies' middle against the edges' middle: the way out
            let k = r.verts.len().max(1) as f64;
            let moved = r.verts.iter().map(|&v| r.mesh.pos[v as usize]).sum::<DVec3>() / k;
            let ends: HashSet<u32> = self.sel_edges.iter().flat_map(|&(a, b)| [a, b]).collect();
            let c = ends.iter().map(|&v| before.pos[v as usize]).sum::<DVec3>() / ends.len().max(1) as f64;
            ((moved - c).normalize_or_zero(), c)
        } else {
            let fs = before.faces_of(&self.sel_faces);
            if fs.is_empty() {
                return false;
            }
            let n = fs.iter().map(|&f| before.face_normal(f)).sum::<DVec3>().normalize_or_zero();
            (n, fs.iter().map(|&f| before.face_centre(f)).sum::<DVec3>() / fs.len() as f64)
        };
        let (Some(a), Some(b)) = (self.screen_of(c), self.screen_of(c + n)) else { return false };
        let per_mm = b - a;
        let scene_before = self.scene.clone();
        let picked = self.picked();
        // its step, off until the pointer leaves where it began
        let op = if edges { EditOp::ExtrudeEdges { edges: self.eref_pairs(obj, &self.sel_edges), d: 0.0 } } else { EditOp::Extrude { faces: self.fref_ids(obj, &self.sel_faces), d: 0.0, plain: false } };
        let Some(o) = self.scene.get_mut(obj) else { return false };
        let key = o.add_edit(op);
        if let Some(i) = o.edit_at(key) {
            o.edits[i].on = false;
        }
        self.changed();
        self.refresh();
        self.drag = Some(Drag::Extrude { obj, key, start, per_mm, scene_before, picked });
        self.last = Some(if edges { Last::EdgeExtrude { obj, key, d: 0.0 } } else { Last::Extrude { obj, key, d: 0.0 } });
        true
    }

    /// Shift + drag on the move gizmo with faces or border edges picked
    /// (Maya's): they are extruded in place, then the gizmo moves the copy
    /// along the arrow, the plane or freely, as a move would.
    pub fn begin_gizmo_extrude(&mut self, axis: usize, start: Vec2) -> bool {
        let Some(obj) = self.active else { return false };
        let faces = self.mode == Mode::Face && !self.sel_faces.is_empty();
        let edges = self.mode == Mode::Edge && !self.sel_edges.is_empty();
        if !faces && !edges {
            return false;
        }
        if edges && self.mesh_of(obj).map(|m| forme_poly::maya::extrude_edges(m, &self.sel_edges, 0.0).is_err()).unwrap_or(true) {
            self.toast("Extrude: only open border edges (an inner edge would make a fin)", true);
            return false;
        }
        let before = self.scene.clone();
        let rot = self.gizmo_rot();
        // extruded in place (a step), then the copy moved (a Move step)
        let op = if faces { EditOp::Extrude { faces: self.fref_ids(obj, &self.sel_faces), d: 0.0, plain: true } } else { EditOp::ExtrudeEdges { edges: self.eref_pairs(obj, &self.sel_edges), d: 0.0 } };
        let (_, made) = match self.push_edit(obj, op) {
            Ok(x) => x,
            Err(e) => {
                self.tell_failed("Extrude", &e);
                return false;
            }
        };
        let Some(m) = self.mesh_of(obj) else { return false };
        let verts: Vec<u32> = if faces {
            let mut vs: Vec<u32> = m.faces_of(&made.faces).iter().flat_map(|&f| m.faces[f].corners().collect::<Vec<u32>>()).collect();
            vs.sort_unstable();
            vs.dedup();
            self.sel_faces = made.faces.clone();
            vs
        } else {
            self.sel_edges = made.edges.clone();
            made.verts.clone()
        };
        self.last = None;
        let label = if faces { "Extrude" } else { "Extrude edges" };
        self.begin_points_drag(axis, start, before, obj, verts, label, rot);
        // a press let go without moving takes the copy back (`end_drag`)
        self.drag.is_some()
    }

    pub fn update_shift_extrude(&mut self, p: Vec2, fine: bool) {
        let Some(Drag::Extrude { start, per_mm, .. }) = self.drag.clone() else { return };
        let mut d = ((p - start).dot(per_mm) / per_mm.length_squared().max(1e-9)) as f64;
        d = if fine { (d * 10.0).round() / 10.0 } else { (d * 2.0).round() / 2.0 };
        if d.abs() < 1e-9 {
            // back where it began: its step off
            if let Some(Drag::Extrude { obj, key, .. }) = self.drag.clone() {
                if let Some(o) = self.scene.get_mut(obj) {
                    if let Some(i) = o.edit_at(key) {
                        if o.edits[i].on {
                            o.edits[i].on = false;
                            self.changed();
                            self.refresh();
                        }
                    }
                }
            }
            return;
        }
        self.redo_last(d, 0);
    }

    pub fn begin_mid_edit(&mut self, start: Vec2, shift: bool) -> bool {
        let Some((w, s)) = self.last_value() else { return false };
        self.drag = Some(Drag::MidEdit { start, width0: w, seg0: s, scene_before: self.scene.clone(), shift });
        true
    }

    /// The middle button dragged left / right: the last operation's size
    /// alone; with Shift held, a bevel's segments alone (its size stays
    /// where it is). Never both at once (Romain, 3 Dec.).
    pub fn update_mid_edit(&mut self, p: Vec2, shift: bool) {
        let Some(Drag::MidEdit { start, width0, seg0, shift: was, .. }) = self.drag.clone() else { return };
        if shift != was {
            // Shift pressed or let go on the way: go on from here
            let (w, sg) = self.last_value().unwrap_or((width0, seg0));
            if let Some(Drag::MidEdit { start, width0, seg0, shift: s, .. }) = &mut self.drag {
                (*start, *width0, *seg0, *s) = (p, w, sg, shift);
            }
            return;
        }
        let dx = (p.x - start.x) as f64;
        if shift {
            if seg0 > 0 {
                let seg = ((seg0 as f64) + dx / 24.0).round().clamp(1.0, 32.0) as usize;
                self.redo_last(width0, seg);
            }
            return;
        }
        let v = match &self.last {
            Some(Last::Extrude { .. }) | Some(Last::EdgeExtrude { .. }) => width0 + dx * 0.05 * width0.abs().max(1.0) / 5.0,
            // the slide: across the edge in 300 points
            Some(Last::Connect { .. }) => {
                let v = (width0 + dx as f64 / 300.0).clamp(0.0, 1.0);
                self.redo_last((v * 100.0).round() / 100.0, 0);
                return;
            }
            // divisions: one per 24 points
            Some(Last::Bridge { .. }) => {
                self.redo_last((width0 + dx / 24.0).round().clamp(0.0, 64.0), 0);
                return;
            }
            // the threshold: from none to all of them in 300 points
            Some(Last::Merge { span, .. }) => {
                let v = (width0 + dx * span / 300.0).clamp(0.0, span * 1.0001 + 1e-9);
                self.redo_last(v, 0);
                return;
            }
            _ => (width0 * (dx * 0.006).exp()).max(0.01),
        };
        let v = if v.abs() > 0.2 { (v * 100.0).round() / 100.0 } else { (v * 1000.0).round() / 1000.0 };
        self.redo_last(v, 0);
    }

    /// The bevel's look changed from the window.
    pub fn toggle_chamfer(&mut self) {
        if let Some(Last::Bevel { obj }) = self.last.clone() {
            if let Some(b) = self.scene.get(obj).and_then(|o| o.bevel().cloned()) {
                self.set_bevel(obj, b.opt.width, b.opt.segments, !b.opt.chamfer);
            }
        }
    }

    pub fn frame_all(&mut self) {
        let mut acc: Option<(DVec3, DVec3)> = None;
        for e in self.evals.values() {
            if let Some((l, h)) = e.mesh.bounds() {
                acc = Some(match acc {
                    None => (l, h),
                    Some((a, b)) => (a.min(l), b.max(h)),
                });
            }
        }
        if let Some((l, h)) = acc {
            self.camera.frame(l.as_vec3(), h.as_vec3());
        }
    }

    pub fn frame_selection(&mut self) {
        let Some(p) = self.pivot() else {
            self.frame_all();
            return;
        };
        let r = if self.mode == Mode::Object {
            self.sel_objs.iter().filter_map(|id| self.mesh_of(*id).and_then(|m| m.bounds())).map(|(l, h)| (h - l).length()).fold(10.0, f64::max)
        } else {
            let m = self.active.and_then(|a| self.mesh_of(a));
            let vs = self.picked_verts();
            m.map(|m| vs.iter().map(|&v| (m.pos[v as usize] - p).length()).fold(5.0, f64::max) * 2.0).unwrap_or(10.0)
        };
        let half = (r * 0.5) as f32;
        let c = p.as_vec3();
        self.camera.frame(c - Vec3::splat(half), c + Vec3::splat(half));
    }

    /// The active object's edges asked as face-id pairs (for tests).
    pub fn edges_named(&self, obj: u32, pairs: &[(u32, u32)]) -> Vec<(u32, u32)> {
        self.mesh_of(obj).map(|m| edges_of_pairs(m, pairs)).unwrap_or_default()
    }
}

/// An edge loop: on from each end through points of four edges, the edge
/// across from it (Maya's); stops at other points.
/// A face's edges, (low, high), outline and holes.
pub fn face_edges(m: &Mesh, f: usize) -> Vec<(u32, u32)> {
    m.faces[f].loops.iter().flat_map(|l| (0..l.len()).map(move |i| ekey(l[i], l[(i + 1) % l.len()]))).collect()
}

pub fn edge_loop(m: &Mesh, start: (u32, u32)) -> Vec<(u32, u32)> {
    let t = m.topo();
    let mut adj: HashMap<u32, Vec<u32>> = HashMap::new();
    for &(a, b) in &t.edges {
        adj.entry(a).or_default().push(b);
        adj.entry(b).or_default().push(a);
    }
    let mut out = vec![ekey(start.0, start.1)];
    let mut seen: HashSet<(u32, u32)> = out.iter().copied().collect();
    for (from, to) in [(start.0, start.1), (start.1, start.0)] {
        let (mut p, mut v) = (from, to);
        for _ in 0..10000 {
            let nb = &adj[&v];
            if nb.len() != 4 {
                break;
            }
            // the edge sharing no face with p→v
            let faces_pv: HashSet<u32> = [t.half.get(&(p, v)), t.half.get(&(v, p))].iter().flatten().map(|c| c.face).collect();
            let next = nb.iter().copied().find(|&w| {
                w != p && ![t.half.get(&(v, w)), t.half.get(&(w, v))].iter().flatten().any(|c| faces_pv.contains(&c.face))
            });
            let Some(w) = next else { break };
            if !seen.insert(ekey(v, w)) {
                break;
            }
            out.push(ekey(v, w));
            p = v;
            v = w;
        }
    }
    out
}

/// A round-ish first size.
pub fn nice(v: f64) -> f64 {
    if v >= 1.0 {
        (v * 2.0).round() / 2.0
    } else if v >= 0.1 {
        (v * 20.0).round() / 20.0
    } else {
        (v * 1000.0).round() / 1000.0
    }
}

pub fn fmt(v: f64) -> String {
    let s = format!("{v:.2}");
    let s = s.trim_end_matches('0').trim_end_matches('.').to_string();
    if s == "-0" {
        "0".into()
    } else {
        s
    }
}

/// Whether a point lies in a four-sided outline on screen.
pub fn in_quad(p: Vec2, q: &[Vec2; 4]) -> bool {
    let mut sign = 0.0f32;
    for i in 0..4 {
        let (a, b) = (q[i], q[(i + 1) % 4]);
        let c = (b - a).perp_dot(p - a);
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

/// Maya's selection keys (Romain 5 Dec., 18 h 37: "Reprend les code de
/// Combo selection de Maya"): a plain click or rectangle replaces what is
/// picked (cleared before), Shift toggles, Ctrl takes away, Ctrl + Shift
/// adds.
pub fn combo<T: PartialEq + Copy>(v: &mut Vec<T>, x: T, shift: bool, ctrl: bool) {
    let has = v.contains(&x);
    if ctrl && !shift {
        v.retain(|y| *y != x);
    } else if shift && !ctrl && has {
        v.retain(|y| *y != x);
    } else if !has {
        v.push(x);
    }
}
