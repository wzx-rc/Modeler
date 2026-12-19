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
pub const AXES: [DVec3; 3] = [DVec3::X, DVec3::Y, DVec3::Z];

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
    /// `off`: its top made smaller by that much (Maya's Extrude Offset,
    /// the inset dot on its manipulator, Forme's).
    Extrude { obj: u32, key: u32, d: f64, off: f64 },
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
    /// Slide (Maya's): `t` of the way to the next point (−1 to 1); `dir`
    /// the way on screen a slide of +1 goes, `len` how many points.
    Slide { obj: u32, key: u32, t: f64, dir: [f32; 2], len: f32 },
    /// Solidify (Blender's): the thickness and where it lies (−1 in, 0
    /// across, 1 out).
    Solidify { obj: u32, key: u32, t: f64, offset: f64 },
    /// Circularize (Maya's): the circle's radius against the loop's own.
    Circularize { obj: u32, key: u32, scale: f64 },
    /// Array (Blender's): its settings; `more`: the other objects picked
    /// with it, each its own Array step set the same way.
    Array { obj: u32, key: u32, a: forme_poly::tools::Array, more: Vec<(u32, u32)> },
}

impl Last {
    /// The object and the history step it is.
    pub fn step(&self) -> Option<(u32, u32)> {
        match *self {
            Last::Bevel { .. } => None,
            Last::Inset { obj, key, .. } | Last::Extrude { obj, key, .. } | Last::EdgeExtrude { obj, key, .. } | Last::Connect { obj, key, .. } | Last::Bridge { obj, key, .. } | Last::Merge { obj, key, .. } => Some((obj, key)),
            Last::Slide { obj, key, .. } | Last::Solidify { obj, key, .. } | Last::Circularize { obj, key, .. } | Last::Array { obj, key, .. } => Some((obj, key)),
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
    /// The extrusion's inset dot dragged: its offset from `off0`, the
    /// pointer's travel along the dot's line on screen.
    Offset { start: Vec2, off0: f64, per_mm: Vec2, scene_before: Scene },
    /// The middle button on the last operation.
    MidEdit { start: Vec2, width0: f64, seg0: usize, scene_before: Scene, shift: bool },
    /// Shift + middle press on picked points or edges: a Slide once the
    /// pointer has moved (its way picks the points' edges).
    SlidePending { start: Vec2 },
    /// An open Array's grip dragged (Plasticity's, `fpoly::arrays`): the
    /// Array as it was, where the drag began along what the grip moves,
    /// the source's middle and size along the axis.
    ArrayGrip { grip: crate::fpoly::arrays::Grip, a0: forme_poly::tools::Array, grab: DVec3, mid: DVec3, size: f64, scene_before: Scene },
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
    /// Softimage's Raycast (Tab held, XSI's supra mode): the press and the
    /// drag paint the selection.
    Paint,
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
    /// Live symmetry (Maya's): what is picked on one side picks its twin,
    /// the gizmo moves both sides (`crate::fpoly::sym`).
    pub symmetry: Option<crate::fpoly::sym::Symmetry>,
    /// The side the components were last clicked on (1 in front of the
    /// plane, -1 behind): the gizmo sits there and that side leads.
    pub sym_lead: i8,
    /// The symmetry's space, kept while it is off.
    pub sym_space: crate::fpoly::sym::SymSpace,
    /// The closed groups' objects (the app's groups, `crate::groups`): a
    /// click on one of them takes them all, as in the other tabs.
    pub groups: Vec<Vec<u32>>,
    /// Softimage XSI's Raycast selection, while Tab is held (Maya's Tab,
    /// XSI's U in supra mode: held, never a switch): a press or a drag
    /// paints what the pointer passes over, only what is seen; let go,
    /// the rectangle again.
    pub raycast: bool,
    /// A Raycast stroke under way: what it has touched already (each
    /// element toggled once by Shift), and whether it cleared first.
    pub paint: Option<PaintStroke>,
}

/// A Raycast stroke (Softimage XSI): the pointer drags over the
/// components (or objects) seen, each one taken once.
#[derive(Clone, Debug, Default)]
pub struct PaintStroke {
    pub seen: Vec<Hover>,
    pub shift: bool,
    pub ctrl: bool,
    pub before: Option<Picked>,
    /// Where the pointer was last read (a quick sweep is read every 3
    /// points in between). Nothing of the stroke is drawn (XSI).
    pub last: Vec2,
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
            symmetry: None,
            sym_lead: 1,
            sym_space: crate::fpoly::sym::SymSpace::Object,
            groups: Vec::new(),
            raycast: false,
            paint: None,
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
            let was = self.open_array().map(|(o, k, _)| (o, k));
            self.after_history();
            self.put_picked(p);
            if let Some((o, k)) = was {
                self.reopen_array(o, k);
            }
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
            let was = self.open_array().map(|(o, k, _)| (o, k));
            self.after_history();
            self.put_picked(p);
            if let Some((o, k)) = was {
                self.reopen_array(o, k);
            }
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
        // on an Array's copy: made on the source, before the Array
        let (op, before) = self.route(obj, op);
        let Some(o) = self.scene.get_mut(obj) else { return Err("no object".into()) };
        let key = match before {
            Some(i) => o.add_edit_before(op, i),
            None => o.add_edit(op),
        };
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

    // ---- an Array's copies (Blender's: the source edited, the copies follow)

    /// The Arrays (on) after the edit at `idx` of the object's history,
    /// first to last, each with what it made.
    fn arrays_after(&self, obj: u32, idx: usize) -> Vec<(usize, forme_poly::tools::ArrayMade)> {
        let (Some(o), Some(e)) = (self.scene.get(obj), self.evals.get(&obj)) else { return vec![] };
        o.edits
            .iter()
            .enumerate()
            .skip(idx)
            .filter(|(_, x)| x.on && matches!(x.op, EditOp::Array(_)))
            .filter_map(|(i, x)| e.edit_made.get(&x.key).and_then(|m| m.array.clone()).map(|a| (i, a)))
            .collect()
    }

    /// The op of a step set again by the app from what the step already
    /// holds (the middle button, the card): already named on the source.
    fn is_source_op(&self, obj: u32, key: u32, op: &EditOp) -> bool {
        let Some(old) = self.edit_op(obj, key) else { return false };
        let mut a = old.clone();
        let mut b = op.clone();
        let refs = |op: &mut EditOp| {
            let r = std::cell::RefCell::new(Vec::<String>::new());
            op.refs_mut(&mut |v| r.borrow_mut().push(format!("{v:?}")), &mut |e| r.borrow_mut().push(format!("{e:?}")), &mut |f| r.borrow_mut().push(format!("{f:?}")));
            r.into_inner()
        };
        refs(&mut a) == refs(&mut b)
    }

    /// What the op names on the mesh shown taken back through the Arrays
    /// after the edit at `idx` (the last first), each onto its source; a
    /// Move's moves turned back with them. With whether its points and
    /// edges were all on one copy of each Array (Err: no Array there).
    fn map_back(&self, obj: u32, mut op: EditOp, idx: usize) -> Result<(EditOp, bool), EditOp> {
        let arrays = self.arrays_after(obj, idx);
        if arrays.is_empty() {
            return Err(op);
        }
        let mut copies: Vec<Vec<usize>> = Vec::new();
        let one = std::cell::RefCell::new(&mut copies);
        let back = |q: DVec3, faces: &[u32]| -> (DVec3, Vec<usize>) {
            let mut q = q;
            let mut ks = Vec::new();
            for (_, a) in arrays.iter().rev() {
                let k = a.copy_of(q, faces);
                q = a.back(k, q);
                ks.push(k);
            }
            (q, ks)
        };
        if let EditOp::Move { pts } = &mut op {
            for (r, d) in pts.iter_mut() {
                let at = DVec3::from_array(r.at);
                let mut q = at;
                let mut dd = DVec3::from_array(*d);
                let mut ks = Vec::new();
                for (_, a) in arrays.iter().rev() {
                    let k = a.copy_of(q, &r.faces);
                    q = a.back(k, q);
                    dd = a.back_vec(k, dd);
                    ks.push(k);
                }
                r.at = q.to_array();
                *d = dd.to_array();
                one.borrow_mut().push(ks);
            }
        } else {
            op.refs_mut(
                &mut |v: &mut hist::VRef| {
                    let (q, ks) = back(DVec3::from_array(v.at), &v.faces);
                    v.at = q.to_array();
                    one.borrow_mut().push(ks);
                },
                &mut |e: &mut hist::ERef| {
                    let ids: Vec<u32> = [e.a, e.b].into_iter().filter(|&x| x != hist::BORDER).collect();
                    let mid = (DVec3::from_array(e.ends[0]) + DVec3::from_array(e.ends[1])) * 0.5;
                    let (_, ks) = back(mid, &ids);
                    for end in e.ends.iter_mut() {
                        let mut q = DVec3::from_array(*end);
                        for ((_, a), &k) in arrays.iter().rev().zip(&ks) {
                            q = a.back(k, q);
                        }
                        *end = q.to_array();
                    }
                    one.borrow_mut().push(ks);
                },
                &mut |f: &mut hist::FRef| {
                    let (q, _) = back(DVec3::from_array(f.at), &[f.id]);
                    f.at = q.to_array();
                    f.all = false;
                },
            );
        }
        // a face picked shows on every copy (one id): named once
        let dedup = |fs: &mut Vec<hist::FRef>| {
            let mut seen: Vec<(u32, [i64; 3])> = Vec::new();
            fs.retain(|f| {
                let k = (f.id, f.at.map(|x| (x * 1e3).round() as i64));
                if seen.contains(&k) {
                    false
                } else {
                    seen.push(k);
                    true
                }
            });
        };
        match &mut op {
            EditOp::Inset { faces, .. } | EditOp::Extrude { faces, .. } | EditOp::DeleteFaces { faces } | EditOp::Bridge { faces, .. } => dedup(faces),
            EditOp::Connect { only: Some(o), .. } => dedup(o),
            _ => {}
        }
        let single = copies.windows(2).all(|w| w[0] == w[1]);
        Ok((op, single))
    }

    /// Where a new edit goes: an object with an Array, an edit whose points
    /// and edges are on one copy (faces show on every copy) is made on the
    /// source, just before the first Array; else at the end, as named.
    fn route(&self, obj: u32, op: EditOp) -> (EditOp, Option<usize>) {
        let Some(o) = self.scene.get(obj) else { return (op, None) };
        if o.marker.is_some() || !op.names_components() {
            return (op, None);
        }
        let Some(first) = self.arrays_after(obj, 0).first().map(|x| x.0) else { return (op, None) };
        match self.map_back(obj, op.clone(), first) {
            Ok((mapped, true)) => (mapped, Some(first)),
            _ => (op, None),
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
        // a step before an Array names its source (what the op names on
        // the mesh shown taken back there)
        let op = match self.scene.get(obj).and_then(|o| o.edit_at(key)) {
            Some(i) if self.arrays_after(obj, i).len() > 0 && !self.is_source_op(obj, key, &op) => self.map_back(obj, op, i).map(|x| x.0).unwrap_or_else(|o| o),
            _ => op,
        };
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
        self.make_step(obj, "Extrude", EditOp::Extrude { faces, d, plain: false, offset: 0.0 }, |key| Some(Last::Extrude { obj, key, d, off: 0.0 }));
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

    // ---- Slide, Solidify, Circularize, Array (Romain, 6 Dec.) ----------

    /// Whether a Shift + middle drag slides (Maya's Slide): points or
    /// edges picked, and no operation open whose Shift + middle drag is its
    /// own (a bevel's or a Connect's segments).
    pub fn slide_ready(&self) -> bool {
        let picked = match self.mode {
            Mode::Vertex => !self.sel_verts.is_empty(),
            Mode::Edge => !self.sel_edges.is_empty(),
            _ => false,
        };
        let own = self.last_open() && matches!(self.last, Some(Last::Bevel { .. }) | Some(Last::Connect { vertex: false, .. }));
        picked && self.active.is_some() && !own
    }

    pub fn begin_slide_drag(&mut self, start: Vec2) {
        self.drag = Some(Drag::SlidePending { start });
    }

    /// Maya's Slide: the picked edges (Edge mode) moved across their
    /// faces along the edges leaving their ends, the picked points (Vertex
    /// mode) each along one of its edges, at most to the next point; the
    /// shape stays as it is. A Shift + middle drag makes it follow the
    /// pointer (`dir`: its way on screen, which picks each point's edge);
    /// the card or the menu make it at 0, the middle button then slides it.
    pub fn slide(&mut self, dir: Option<Vec2>) -> bool {
        let Some(obj) = self.active.filter(|_| matches!(self.mode, Mode::Vertex | Mode::Edge)) else {
            self.toast("Slide: pick edges (Edge mode) or points (Vertex mode)", true);
            return false;
        };
        let Some(m) = self.mesh_of(obj) else { return false };
        let rails: Vec<forme_poly::tools::Rail> = match self.mode {
            Mode::Edge => forme_poly::tools::edge_rails(m, &self.sel_edges),
            _ => {
                let d = dir.unwrap_or(Vec2::X).normalize_or_zero();
                self.sel_verts.iter().map(|&v| self.vertex_rail(m, v, d)).collect()
            }
        };
        if rails.iter().all(|r| r.plus.is_none() && r.minus.is_none()) {
            self.toast("Slide: no edge to slide along", true);
            return false;
        }
        let (sdir, len) = self.rail_screen(m, &rails);
        let one = |v: u32| hist::vrefs(m, &[v]).pop();
        let refs: Vec<hist::SlideRef> = rails.iter().filter_map(|r| Some(hist::SlideRef { v: one(r.v)?, plus: r.plus.and_then(one), minus: r.minus.and_then(one) })).collect();
        let dir = sdir.to_array();
        self.make_step(obj, "Slide", EditOp::Slide { rails: refs, t: 0.0 }, |key| Some(Last::Slide { obj, key, t: 0.0, dir, len })).is_some()
    }

    /// A point's two edges for a Slide in Vertex mode: the one going most
    /// the way `d` on screen, and the one going most the other way.
    fn vertex_rail(&self, m: &Mesh, v: u32, d: Vec2) -> forme_poly::tools::Rail {
        let at = self.screen_of(m.pos[v as usize]);
        let mut ways: Vec<(f32, u32)> = forme_poly::tools::neighbours(m, v)
            .into_iter()
            .filter_map(|w| {
                let s = self.screen_of(m.pos[w as usize])? - at?;
                Some((s.normalize_or_zero().dot(d), w))
            })
            .collect();
        ways.sort_by(|a, b| b.0.total_cmp(&a.0));
        let plus = ways.first().map(|x| x.1);
        let minus = ways.last().filter(|x| Some(x.1) != plus).map(|x| x.1);
        forme_poly::tools::Rail { v, plus, minus }
    }

    /// The way a slide of +1 goes on screen and how many points it is
    /// (the rails' mean).
    fn rail_screen(&self, m: &Mesh, rails: &[forme_poly::tools::Rail]) -> (Vec2, f32) {
        let mut sum = Vec2::ZERO;
        let mut n = 0.0;
        for r in rails {
            let Some(at) = self.screen_of(m.pos[r.v as usize]) else { continue };
            let s = match (r.plus, r.minus) {
                (Some(p), _) => self.screen_of(m.pos[p as usize]).map(|q| q - at),
                (None, Some(q)) => self.screen_of(m.pos[q as usize]).map(|q| at - q),
                _ => None,
            };
            if let Some(s) = s {
                sum += s;
                n += 1.0;
            }
        }
        let mean = if n > 0.0 { sum / n } else { Vec2::X * 100.0 };
        let len = mean.length();
        if len < 1.0 {
            (Vec2::X, 100.0)
        } else {
            (mean / len, len)
        }
    }

    /// Blender's Solidify: the picked object's surface (open or closed)
    /// given a thickness, behind its faces at first (offset −1); the
    /// middle button sets the thickness, its card the side.
    pub fn solidify(&mut self) {
        let Some(obj) = self.active.or_else(|| self.sel_objs.first().copied()) else {
            self.toast("Solidify: pick an object (or its faces)", true);
            return;
        };
        let Some((l, h)) = self.mesh_of(obj).and_then(|m| m.bounds()) else { return };
        let t = nice(((h - l).length() * 0.03).max(0.05));
        self.make_step(obj, "Solidify", EditOp::Solidify { t, offset: -1.0 }, |key| Some(Last::Solidify { obj, key, t, offset: -1.0 }));
    }

    /// Maya's Circularize: the picked edges' closed loops (Edge mode), the
    /// border of the picked faces (Face mode, the points inside following)
    /// or the picked points taken round in order (Vertex mode) put on a
    /// circle in their mean plane, of their mean radius; the middle button
    /// scales it.
    pub fn circularize(&mut self) {
        let Some(obj) = self.active.filter(|_| self.mode != Mode::Object) else {
            self.toast("Circularize: pick a loop of edges, faces, or points going round", true);
            return;
        };
        let Some(m) = self.mesh_of(obj) else { return };
        let (mut loops, inner) = match self.mode {
            Mode::Edge => (forme_poly::tools::edge_cycles(m, &self.sel_edges), vec![]),
            Mode::Face => forme_poly::tools::region_loops(m, &m.faces_of(&self.sel_faces)),
            _ => (vec![forme_poly::tools::order_round(m, &self.sel_verts)], vec![]),
        };
        loops.retain(|l| l.len() >= 3);
        if loops.is_empty() {
            self.toast("Circularize: pick a closed loop of edges, faces, or three points or more going round", true);
            return;
        }
        let op = EditOp::Circularize { loops: loops.iter().map(|l| hist::vrefs(m, l)).collect(), inner: hist::vrefs(m, &inner), scale: 1.0 };
        self.make_step(obj, "Circularize", op, |key| Some(Last::Circularize { obj, key, scale: 1.0 }));
    }

    /// Blender's Array (Ctrl + Shift + D): the picked object repeated, 3 in
    /// all along X with a quarter of its size between them at first; its
    /// card sets it (Linear / Radial, count, axis, offsets, angle, merge),
    /// the middle button the count. An edit made since on a copy is made
    /// on the source, so every copy follows.
    pub fn array(&mut self) {
        // every object picked (Object mode), else the one worked on
        let ids: Vec<u32> = if self.mode == Mode::Object && !self.sel_objs.is_empty() { self.sel_objs.clone() } else { self.active.or_else(|| self.sel_objs.first().copied()).into_iter().collect() };
        if ids.is_empty() {
            self.toast("Array: pick an object", true);
            return;
        }
        // the settings from the first one's size: the others take the same
        // (one card sets them all)
        let Some((l, h)) = self.mesh_of(ids[0]).and_then(|m| m.bounds()) else { return };
        let size = h - l;
        let c = (l + h) * 0.5;
        let a = forme_poly::tools::Array {
            kind: forme_poly::tools::ArrayKind::Linear,
            count: 3,
            axis: [1.0, 0.0, 0.0],
            rel: 1.0,
            gap: nice((size.x * 0.25).max(0.1)),
            angle: 360.0,
            centre: (c - DVec3::X * size.x.max(size.z).max(1.0)).to_array(),
            merge: false,
        };
        let before = self.scene.clone();
        let mut made_all: Vec<(u32, u32, Made)> = Vec::new();
        for id in ids {
            match self.push_edit(id, EditOp::Array(a.clone())) {
                Ok((key, made)) => made_all.push((id, key, made)),
                Err(e) => self.tell_failed("Array", &e),
            }
        }
        if made_all.is_empty() {
            return;
        }
        self.push_undo("Array", before);
        let more: Vec<(u32, u32)> = made_all[1..].iter().map(|(o, k, _)| (*o, *k)).collect();
        let (obj, key, made) = made_all.swap_remove(0);
        self.took(Last::Array { obj, key, a, more }, &made);
        self.last_picked = Some(self.picked());
    }

    /// The open Array set again from its card.
    pub fn set_array(&mut self, a: forme_poly::tools::Array) {
        let Some(Last::Array { obj, key, more, .. }) = self.last.clone() else { return };
        self.set_arrays(obj, key, &more, a);
        self.last_picked = Some(self.picked());
    }

    /// The Array step of the object worked on and of the others picked
    /// with it, all set to `a`.
    fn set_arrays(&mut self, obj: u32, key: u32, more: &[(u32, u32)], a: forme_poly::tools::Array) {
        for &(o, k) in more {
            if let Err(e) = self.set_edit(o, k, EditOp::Array(a.clone())) {
                self.tell_failed("Array", &e);
            }
        }
        match self.set_edit(obj, key, EditOp::Array(a.clone())) {
            Ok(made) => self.took(Last::Array { obj, key, a, more: more.to_vec() }, &made),
            Err(e) => self.tell_failed("Array", &e),
        }
    }

    /// The open Solidify's side (−1 in, 0 across, 1 out).
    pub fn set_solidify_offset(&mut self, offset: f64) {
        let Some(Last::Solidify { obj, key, t, .. }) = self.last.clone() else { return };
        match self.set_edit(obj, key, EditOp::Solidify { t, offset }) {
            Ok(made) => self.took(Last::Solidify { obj, key, t, offset }, &made),
            Err(e) => self.tell_failed("Solidify", &e),
        }
        self.last_picked = Some(self.picked());
    }

    /// The open Array's source: its middle and size (its faces' middles
    /// as the step found them; a radial centre is put beside it).
    pub fn array_source(&self) -> Option<(DVec3, DVec3)> {
        let Some(Last::Array { obj, key, .. }) = &self.last else { return None };
        let made = self.edit_made(*obj, *key).ok()?;
        let src = made.array?.src;
        let mut it = src.values();
        let first = *it.next()?;
        let (l, h) = it.fold((first, first), |(l, h), &q| (l.min(q), h.max(q)));
        Some(((l + h) * 0.5, h - l))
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
            Last::Extrude { obj, key, d, off } => {
                let off = if off > 0.0 { made.width.unwrap_or(off) } else { 0.0 };
                self.set_mode(Mode::Face);
                self.sel_faces = made.faces.clone();
                let inset = if off > 0.0 { format!(" · inset {} mm{}", fmt(off), if made.clamped { " (clamped)" } else { "" }) } else { String::new() };
                self.readout = Some(format!("Extrude {} mm{}{inset}{missing}", fmt(d), if d < 0.0 { " · into the part" } else { "" }));
                Last::Extrude { obj, key, d, off }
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
                    format!("Connect · {n} · {} segment{}{missing}", segs, if segs > 1 { "s" } else { "" })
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
            Last::Slide { obj, key, t, dir, len } => {
                if self.mode == Mode::Edge {
                    self.sel_edges = made.edges.iter().map(|&(a, b)| ekey(a, b)).collect();
                } else {
                    self.set_mode(Mode::Vertex);
                    self.sel_verts = made.verts.clone();
                }
                self.readout = Some(format!("Slide {} %{missing}", fmt((t * 100.0).round())));
                Last::Slide { obj, key, t, dir, len }
            }
            Last::Solidify { obj, key, t, offset } => {
                if self.mode != Mode::Object {
                    self.set_mode(Mode::Face);
                    self.sel_faces = made.faces.clone();
                }
                let way = if offset <= -0.5 { "in" } else if offset >= 0.5 { "out" } else { "across" };
                self.readout = Some(format!("Solidify {} mm · {way}{missing}", fmt(t)));
                Last::Solidify { obj, key, t, offset }
            }
            Last::Circularize { obj, key, scale } => {
                self.readout = Some(format!("Circularize · radius {} %{missing}", fmt((scale * 100.0).round())));
                Last::Circularize { obj, key, scale }
            }
            Last::Array { obj, key, a, more } => {
                let way = match a.kind {
                    forme_poly::tools::ArrayKind::Linear => format!("along {}", axis_name(a.axis)),
                    forme_poly::tools::ArrayKind::Radial => format!("round {}, {}°", axis_name(a.axis), fmt(a.angle)),
                };
                let objs = if more.is_empty() { String::new() } else { format!(" · {} objects", more.len() + 1) };
                self.readout = Some(format!("Array · {} in all · {way}{}{objs}{missing}", a.count, if a.merge { " · merged" } else { "" }));
                Last::Array { obj, key, a, more }
            }
            Last::Bevel { obj } => Last::Bevel { obj },
        };
        if let Some((obj, _)) = last.step() {
            self.active = Some(obj);
        }
        self.last = Some(last);
    }

    /// A step's card opened again (`arrays::reopen_array`): as when it
    /// was made, what it made picked.
    pub(crate) fn reopen_last(&mut self, last: Last, made: &Made) {
        self.took(last, made);
        self.last_picked = Some(self.picked());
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
            (EditOp::Extrude { faces, plain, offset, .. }, Last::Extrude { off, .. }) => (EditOp::Extrude { faces, d: v, plain, offset }, Last::Extrude { obj, key, d: v, off }, "Extrude"),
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
            (EditOp::Slide { rails, .. }, Last::Slide { dir, len, .. }) => {
                let t = v.clamp(-1.0, 1.0);
                (EditOp::Slide { rails, t }, Last::Slide { obj, key, t, dir, len }, "Slide")
            }
            (EditOp::Solidify { offset, .. }, Last::Solidify { .. }) => {
                let t = v.max(0.001);
                (EditOp::Solidify { t, offset }, Last::Solidify { obj, key, t, offset }, "Solidify")
            }
            (EditOp::Circularize { loops, inner, .. }, Last::Circularize { .. }) => {
                let scale = v.clamp(0.05, 10.0);
                (EditOp::Circularize { loops, inner, scale }, Last::Circularize { obj, key, scale }, "Circularize")
            }
            (EditOp::Array(_), Last::Array { mut a, more, .. }) => {
                a.count = (v.round() as usize).clamp(1, forme_poly::tools::ARRAY_MAX);
                self.set_arrays(obj, key, &more, a);
                return;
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
            Some(Last::Slide { t, .. }) => Some((*t, 0)),
            Some(Last::Solidify { t, .. }) => Some((*t, 0)),
            Some(Last::Circularize { scale, .. }) => Some((*scale, 0)),
            Some(Last::Array { a, .. }) => Some((a.count as f64, 0)),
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

    pub(crate) fn screen_of(&self, p: DVec3) -> Option<Vec2> {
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
                // as in Vertex mode (Romain 6 Dec.): over a face, its edge
                // nearest the pointer, however far; off the part, the
                // nearest one seen within 30 points
                let Some(obj) = self.active else { return Hover::None };
                let Some(m) = self.mesh_of(obj) else { return Hover::None };
                let mut best: Option<(f32, u32, u32, f32)> = None;
                if let Some((o, f, ..)) = hit {
                    if o == obj {
                        for l in &m.faces[f].loops {
                            for i in 0..l.len() {
                                let (a, b) = (l[i], l[(i + 1) % l.len()]);
                                let (Some(sa), Some(sb)) = (self.screen_of(m.pos[a as usize]), self.screen_of(m.pos[b as usize])) else { continue };
                                let (dd, t) = seg_dist(p, sa, sb);
                                if best.map(|x| dd < x.0).unwrap_or(true) {
                                    best = Some((dd, a, b, t));
                                }
                            }
                        }
                        return best.map(|b| Hover::Edge(obj, b.1, b.2, b.3)).unwrap_or(Hover::None);
                    }
                }
                for (a, b) in m.edges() {
                    let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
                    let (Some(sa), Some(sb)) = (self.screen_of(pa), self.screen_of(pb)) else { continue };
                    let (dd, t) = seg_dist(p, sa, sb);
                    if dd < 30.0 && best.map(|x| dd < x.0).unwrap_or(true) {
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
        let before = self.picked();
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
                // a closed group: its objects go with it
                if let Some(g) = self.groups.iter().find(|g| g.contains(&o)).cloned() {
                    let on = self.sel_objs.contains(&o);
                    self.sel_objs.retain(|x| *x == o || !g.contains(x));
                    if on {
                        self.sel_objs.extend(g.iter().copied().filter(|&m| m != o));
                    }
                }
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
        self.sym_lead_at(h);
        self.sym_follow(&before);
    }

    /// Double-click on an edge: its loop (straight on through four-edge
    /// points); on a face: the faces joined to it.
    pub fn double_click(&mut self, p: Vec2) {
        let before = self.picked();
        self.double_click_inner(p);
        self.sym_follow(&before);
    }

    fn double_click_inner(&mut self, p: Vec2) {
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
        let before = self.picked();
        self.put_edges_inner(es, add);
        self.sym_follow(&before);
        self.toast(format!("{what}: {} edges", self.sel_edges.len()), false);
    }

    fn put_edges_inner(&mut self, es: Vec<(u32, u32)>, add: bool) {
        if !add {
            self.sel_edges.clear();
        }
        for e in es {
            if !self.sel_edges.contains(&e) {
                self.sel_edges.push(e);
            }
        }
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
        let before = self.picked();
        self.sel_edges = es;
        self.sym_follow(&before);
    }

    /// Object mode: a closed group touched is taken (or let go, with
    /// Ctrl) whole.
    fn whole_groups(&mut self, ctrl: bool) {
        if self.mode != Mode::Object {
            return;
        }
        for g in self.groups.clone() {
            let some = g.iter().any(|m| self.sel_objs.contains(m));
            let all = g.iter().all(|m| self.sel_objs.contains(m));
            if ctrl && !all {
                self.sel_objs.retain(|x| !g.contains(x));
            } else if some && !all {
                self.sel_objs.extend(g.iter().copied().filter(|m| !self.sel_objs.contains(m)).collect::<Vec<_>>());
            }
        }
        self.active = self.sel_objs.first().copied();
    }

    // ---- Raycast selection (Softimage XSI) ---------------------------------

    /// Tab held or let go (`keys`): the Raycast selection while it is
    /// held (a stroke under way goes on to its release).
    pub fn set_raycast(&mut self, on: bool) {
        if on != self.raycast {
            crate::fpoly::journal::note(format!("Raycast {}", if on { "held" } else { "let go" }));
        }
        self.raycast = on;
    }

    /// A Raycast stroke begins at `at` (the press): with no Shift nor Ctrl
    /// what was picked in the mode is let go first, as a click does.
    pub fn begin_paint(&mut self, at: Vec2, shift: bool, ctrl: bool) {
        let before = self.picked();
        if !shift && !ctrl {
            match self.mode {
                Mode::Object => self.sel_objs.clear(),
                Mode::Face => self.sel_faces.clear(),
                Mode::Edge => self.sel_edges.clear(),
                Mode::Vertex => self.sel_verts.clear(),
            }
        }
        self.paint = Some(PaintStroke { seen: Vec::new(), shift, ctrl, before: Some(before), last: at });
        self.paint_at(at);
    }

    /// The pointer moved during a stroke: every 3 points along its way
    /// read (a quick sweep skips nothing).
    pub fn update_paint(&mut self, p: Vec2) {
        let Some(last) = self.paint.as_ref().map(|s| s.last) else { return };
        let n = ((p - last).length() / 3.0).ceil().max(1.0) as usize;
        for i in 1..=n {
            self.paint_at(last.lerp(p, i as f32 / n as f32));
        }
        if let Some(s) = self.paint.as_mut() {
            s.last = p;
        }
    }

    /// What lies under one point of a stroke, taken once: a face or an
    /// object as the ray meets it, an edge or a point within 10 points of
    /// the pointer (seen). Shift toggles it, Ctrl takes it away, Ctrl +
    /// Shift or nothing adds it.
    fn paint_at(&mut self, p: Vec2) {
        let h = self.pick(p);
        let key = match h {
            Hover::None => return,
            Hover::Edge(o, a, b, _) => {
                let Some(m) = self.mesh_of(o) else { return };
                let (Some(sa), Some(sb)) = (self.screen_of(m.pos[a as usize]), self.screen_of(m.pos[b as usize])) else { return };
                if seg_dist(p, sa, sb).0 > 10.0 {
                    return;
                }
                let (a, b) = ekey(a, b);
                Hover::Edge(o, a, b, 0.0)
            }
            Hover::Vertex(o, v) => {
                let Some(m) = self.mesh_of(o) else { return };
                if self.screen_of(m.pos[v as usize]).map(|s| (s - p).length() > 10.0).unwrap_or(true) {
                    return;
                }
                h
            }
            _ => h,
        };
        let Some(s) = self.paint.as_mut() else { return };
        if s.seen.contains(&key) {
            return;
        }
        s.seen.push(key);
        let (shift, ctrl) = (s.shift, s.ctrl);
        match key {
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
                combo(&mut self.sel_edges, (a, b), shift, ctrl);
            }
            Hover::Vertex(o, v) => {
                self.active = Some(o);
                combo(&mut self.sel_verts, v, shift, ctrl);
            }
            Hover::None => {}
        }
    }

    /// The stroke let go: closed groups whole, the symmetry's twins.
    pub fn end_paint(&mut self) {
        let Some(s) = self.paint.take() else { return };
        self.whole_groups(s.ctrl && !s.shift);
        if let Some(h) = s.seen.first() {
            self.sym_lead_at(*h);
        }
        if let Some(b) = s.before {
            self.sym_follow(&b);
        }
    }

    pub fn marquee(&mut self, a: Vec2, b: Vec2, shift: bool, ctrl: bool) {
        let before = self.picked();
        self.marquee_inner(a, b, shift, ctrl);
        self.whole_groups(ctrl);
        self.sym_follow(&before);
    }

    fn marquee_inner(&mut self, a: Vec2, b: Vec2, shift: bool, ctrl: bool) {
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

    // ---- live symmetry ----------------------------------------------------

    /// The symmetry's plane for an object: the world's through the origin,
    /// or through the middle of the object's base (Object).
    pub fn sym_plane(&self, obj: u32) -> Option<crate::fpoly::sym::Plane> {
        use crate::fpoly::sym::{Plane, SymSpace};
        let s = self.symmetry?;
        let n = AXES[s.axis.min(2)];
        let p = match s.space {
            SymSpace::World => DVec3::ZERO,
            SymSpace::Object => {
                let o = self.scene.get(obj)?;
                let (l, h) = o.base.bounds().or_else(|| self.mesh_of(obj).and_then(|m| m.bounds()))?;
                n * ((l + h) * 0.5).dot(n)
            }
        };
        Some(Plane { p, n })
    }

    /// The twins of the active object's components (None: symmetry off,
    /// Object mode).
    pub fn sym_twins(&self) -> Option<(crate::fpoly::sym::Plane, crate::fpoly::sym::Twins)> {
        if self.mode == Mode::Object {
            return None;
        }
        let obj = self.active?;
        let pl = self.sym_plane(obj)?;
        let m = self.mesh_of(obj)?;
        Some((pl, crate::fpoly::sym::Twins::of(m, &pl)))
    }

    /// The symmetry turned on across an axis (None: off), said.
    pub fn set_symmetry(&mut self, s: Option<crate::fpoly::sym::Symmetry>) {
        self.symmetry = s;
        // the WORLD / OBJECT switch shows the space it is in
        if let Some(s) = s {
            self.sym_space = s.space;
        }
        match s {
            Some(s) => {
                let before = Picked::default();
                self.sym_follow(&before);
                self.toast(format!("Symmetry {} · {}", ["X", "Y", "Z"][s.axis.min(2)], s.space.name()), false);
            }
            None => self.toast("Symmetry off", false),
        }
    }

    /// What the last selection change did, made symmetric (each component
    /// picked brings its twin, each let go takes it away).
    pub fn sym_follow(&mut self, before: &Picked) {
        let Some((_, tw)) = self.sym_twins() else { return };
        let same = before.active == self.active;
        crate::fpoly::sym::follow(if same { &before.sel_verts } else { &[] }, &mut self.sel_verts, |v| tw.vert(v));
        crate::fpoly::sym::follow(if same { &before.sel_edges } else { &[] }, &mut self.sel_edges, |e| tw.edge(e));
        crate::fpoly::sym::follow(if same { &before.sel_faces } else { &[] }, &mut self.sel_faces, |f| tw.face(f));
    }

    /// The side of the plane a clicked component is on leads (the gizmo
    /// sits there).
    fn sym_lead_at(&mut self, h: Hover) {
        let Some(obj) = self.active else { return };
        let Some(pl) = self.sym_plane(obj) else { return };
        let Some(m) = self.mesh_of(obj) else { return };
        let q = match h {
            Hover::Vertex(_, v) => m.pos.get(v as usize).copied(),
            Hover::Edge(_, a, b, _) => m.pos.get(a as usize).zip(m.pos.get(b as usize)).map(|(x, y)| (*x + *y) * 0.5),
            Hover::Face(_, f) => (f < m.faces.len()).then(|| m.face_centre(f)),
            _ => None,
        };
        if let Some(q) = q {
            let s = pl.side(q, crate::fpoly::sym::tolerance(m));
            if s != 0 {
                self.sym_lead = s;
            }
        }
    }

    /// The side that leads a symmetric move of these points: the side
    /// last clicked on when some are there, else the other.
    fn sym_lead_of(&self, obj: u32, from: &[DVec3]) -> i8 {
        let (Some(pl), Some(m)) = (self.sym_plane(obj), self.mesh_of(obj)) else { return self.sym_lead };
        let tol = crate::fpoly::sym::tolerance(m);
        let on = |s: i8| from.iter().any(|q| pl.side(*q, tol) == s);
        if !on(self.sym_lead) && on(-self.sym_lead) {
            -self.sym_lead
        } else {
            self.sym_lead
        }
    }

    /// The points that lead a symmetric move (on the leading side or on
    /// the plane), of those given; all of them with no symmetry.
    fn sym_leading(&self, obj: u32, from: &[DVec3]) -> Vec<usize> {
        let all: Vec<usize> = (0..from.len()).collect();
        let (Some(pl), Some(m)) = (self.sym_plane(obj), self.mesh_of(obj)) else { return all };
        if self.mode == Mode::Object {
            return all;
        }
        let tol = crate::fpoly::sym::tolerance(m);
        let lead = self.sym_lead_of(obj, from);
        let keep: Vec<usize> = all.iter().copied().filter(|&i| pl.side(from[i], tol) != -lead).collect();
        if keep.is_empty() {
            all
        } else {
            keep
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
        // with the symmetry on, the leading side's middle
        let from: Vec<DVec3> = vs.iter().map(|&v| m.pos[v as usize]).collect();
        let lead = self.sym_leading(obj, &from);
        Some(lead.iter().map(|&i| from[i]).sum::<DVec3>() / lead.len().max(1) as f64)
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

    /// The last extrusion's inset dot (Forme NURBS's, Maya's Extrude
    /// Offset): on its top's border nearest the arrow, across it inwards;
    /// the border without the offset (`q`), the way in (`w`), the dot.
    pub fn extrude_dot(&self) -> Option<(DVec3, DVec3, DVec3)> {
        let (base, _) = self.extrude_arrow()?;
        let Some(Last::Extrude { obj, key, off, .. }) = &self.last else { return None };
        let made = self.evals.get(obj)?.edit_made.get(key)?;
        let m = self.mesh_of(*obj)?;
        let fs = m.faces_of(&made.faces);
        let set: HashSet<usize> = fs.iter().copied().collect();
        let t = m.topo();
        let mut best: Option<(f64, DVec3, DVec3)> = None;
        for &f in &fs {
            let n = m.face_normal(f);
            for l in &m.faces[f].loops {
                for i in 0..l.len() {
                    let (a, b) = (l[i], l[(i + 1) % l.len()]);
                    if t.half.get(&(b, a)).map(|c| set.contains(&(c.face as usize))).unwrap_or(false) {
                        continue;
                    }
                    let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
                    let mid = (pa + pb) * 0.5;
                    let dist = mid.distance(base);
                    if best.map(|x| dist < x.0).unwrap_or(true) {
                        best = Some((dist, mid, n.cross(pb - pa).normalize_or_zero()));
                    }
                }
            }
        }
        let (_, k, w) = best?;
        if w.length_squared() < 0.5 {
            return None;
        }
        Some((k - w * *off, w, k))
    }

    /// The inset dot under the pointer.
    pub fn extrude_dot_at(&self, p: Vec2) -> bool {
        let Some((_, _, k)) = self.extrude_dot() else { return false };
        self.screen_of(k).map(|s| (s - p).length() < 10.0).unwrap_or(false)
    }

    pub fn begin_offset(&mut self, start: Vec2) -> bool {
        let Some((_, w, k)) = self.extrude_dot() else { return false };
        let Some(Last::Extrude { off, .. }) = &self.last else { return false };
        let (Some(sa), Some(sb)) = (self.screen_of(k), self.screen_of(k + w)) else { return false };
        self.drag = Some(Drag::Offset { start, off0: *off, per_mm: sb - sa, scene_before: self.scene.clone() });
        true
    }

    /// The dot dragged: the offset along its line (Snap: tenths of a mm),
    /// never out past the border.
    pub fn update_offset(&mut self, p: Vec2, snap: bool) {
        let Some(Drag::Offset { start, off0, per_mm, .. }) = self.drag.clone() else { return };
        let mut o = off0 + ((p - start).dot(per_mm) / per_mm.length_squared().max(1e-9)) as f64;
        o = if snap { (o * 10.0).round() / 10.0 } else { (o * 100.0).round() / 100.0 };
        self.set_extrude_offset(o.max(0.0));
    }

    pub fn drag_is_offset(&self) -> bool {
        matches!(self.drag, Some(Drag::Offset { .. }))
    }

    /// The last extrusion's offset set (its step made again).
    pub fn set_extrude_offset(&mut self, o: f64) {
        let Some(Last::Extrude { obj, key, d, .. }) = self.last.clone() else { return };
        let Some(EditOp::Extrude { faces, plain, .. }) = self.edit_op(obj, key).cloned() else { return };
        match self.set_edit(obj, key, EditOp::Extrude { faces, d, plain, offset: o }) {
            Ok(made) => self.took(Last::Extrude { obj, key, d, off: o }, &made),
            Err(e) => self.tell_failed("Extrude", &e),
        }
    }

    /// The handle a drag holds.
    pub fn drag_handle(&self) -> Option<usize> {
        match &self.drag {
            Some(Drag::Gizmo { axis, .. }) => Some(*axis),
            _ => None,
        }
    }

    pub fn gizmo_handle_at(&self, p: Vec2) -> Option<usize> {
        // an open Array's grips stand in for the manipulator (Plasticity)
        if self.open_array().is_some() {
            return None;
        }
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
        let lead = self.sym_leading(obj, &from);
        let pivot = lead.iter().map(|&i| from[i]).sum::<DVec3>() / lead.len().max(1) as f64;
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
            // with the symmetry on, the other side moved the mirrored way,
            // the points on the plane kept on it
            let sym = self.sym_plane(*obj).filter(|_| self.mode != Mode::Object).zip(self.mesh_of(*obj).map(crate::fpoly::sym::tolerance));
            let lead = match &self.drag {
                Some(Drag::Gizmo { from, .. }) => self.sym_lead_of(*obj, from),
                _ => self.sym_lead,
            };
            let moved = |q: DVec3| -> DVec3 {
                match sym {
                    Some((pl, tol)) => match pl.side(q, tol) {
                        0 => pl.onto(xf(q)),
                        s if s == lead => xf(q),
                        _ => pl.mirror(xf(pl.mirror(q))),
                    },
                    None => xf(q),
                }
            };
            let op = match &self.drag {
                Some(Drag::Gizmo { from, refs, .. }) => EditOp::Move { pts: refs.iter().zip(from).map(|(r, q)| (r.clone(), (moved(*q) - *q).to_array())).collect() },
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
            Some(Drag::ArrayGrip { scene_before, .. }) => {
                // one undo step per drag (the Array made before stays one)
                if scene_before != self.scene {
                    self.push_undo("Array", scene_before);
                }
            }
            Some(Drag::Arrow { scene_before, .. }) | Some(Drag::Offset { scene_before, .. }) => {
                // the extrusion's own step holds its depth and offset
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
        let op = if edges { EditOp::ExtrudeEdges { edges: self.eref_pairs(obj, &self.sel_edges), d: 0.0 } } else { EditOp::Extrude { faces: self.fref_ids(obj, &self.sel_faces), d: 0.0, plain: false, offset: 0.0 } };
        let Some(o) = self.scene.get_mut(obj) else { return false };
        let key = o.add_edit(op);
        if let Some(i) = o.edit_at(key) {
            o.edits[i].on = false;
        }
        self.changed();
        self.refresh();
        self.drag = Some(Drag::Extrude { obj, key, start, per_mm, scene_before, picked });
        self.last = Some(if edges { Last::EdgeExtrude { obj, key, d: 0.0 } } else { Last::Extrude { obj, key, d: 0.0, off: 0.0 } });
        true
    }

    /// 3ds Max's Smart Extrude (Romain 18 Dec., 18 h 53: "ça rentre
    /// l'extrusion par l'intérieur en enlevant la matière"): Shift + drag
    /// on the move gizmo's arrow lying along the picked faces' normal, on a
    /// closed part, is the Extrude along that normal (Shift + drag on the
    /// faces): in, it cuts into the part (through it, a hole); out, it adds.
    /// Another arrow, a plane, the centre or an open part: Maya's way,
    /// the faces copied then moved (`begin_gizmo_extrude`).
    pub fn begin_smart_extrude(&mut self, axis: usize, start: Vec2) -> bool {
        let Some(obj) = self.active else { return false };
        if self.mode != Mode::Face || self.sel_faces.is_empty() || axis >= 3 {
            return false;
        }
        let Some(m) = self.mesh_of(obj) else { return false };
        if !forme_poly::mesh::check(m).closed() {
            return false;
        }
        let fs = m.faces_of(&self.sel_faces);
        if fs.is_empty() {
            return false;
        }
        let ax = self.gizmo_rot() * AXES[axis];
        // every picked face square to the arrow (within 2 degrees)
        let cos = 2f64.to_radians().cos();
        if !fs.iter().all(|&f| m.face_normal(f).dot(ax).abs() >= cos) {
            return false;
        }
        self.begin_shift_extrude(start)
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
        let op = if faces { EditOp::Extrude { faces: self.fref_ids(obj, &self.sel_faces), d: 0.0, plain: true, offset: 0.0 } } else { EditOp::ExtrudeEdges { edges: self.eref_pairs(obj, &self.sel_edges), d: 0.0 } };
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
        if let Some(Drag::SlidePending { start }) = self.drag.clone() {
            // a Shift + middle drag on picked points or edges: the Slide
            // made once the pointer has gone 4 points, its way picking
            // the points' edges, then it follows the pointer
            if (p - start).length() < 4.0 {
                return;
            }
            let before = self.scene.clone();
            self.drag = None;
            if !self.slide(Some(p - start)) {
                return;
            }
            self.drag = Some(Drag::MidEdit { start, width0: 0.0, seg0: 0, scene_before: before, shift });
        }
        let Some(Drag::MidEdit { start, width0, seg0, shift: was, .. }) = self.drag.clone() else { return };
        // the slide follows the pointer along its way on screen, with or
        // without Shift
        if let Some(Last::Slide { dir, len, .. }) = &self.last {
            let d = (p - start).dot(Vec2::from_array(*dir)) / len.max(1.0);
            let v = (width0 + d as f64).clamp(-1.0, 1.0);
            self.redo_last((v * 100.0).round() / 100.0, 0);
            return;
        }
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
            // its segments, one per 24 points (Romain 6 Dec.: no slide
            // with Connect; the points stay evenly spread)
            Some(Last::Connect { .. }) => {
                if seg0 > 0 {
                    let seg = ((seg0 as f64) + dx / 24.0).round().clamp(1.0, 32.0) as usize;
                    self.redo_last(width0, seg);
                }
                return;
            }
            // the copies: one per 24 points
            Some(Last::Array { .. }) => {
                self.redo_last((width0 + dx / 24.0).round().clamp(1.0, 64.0), 0);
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

/// An axis's name (X, Y, Z, or its components).
pub fn axis_name(a: [f64; 3]) -> String {
    let d = DVec3::from_array(a).normalize_or(DVec3::X);
    for (n, v) in [("X", DVec3::X), ("Y", DVec3::Y), ("Z", DVec3::Z)] {
        if d.dot(v) > 0.9999 {
            return n.into();
        }
        if d.dot(v) < -0.9999 {
            return format!("−{n}");
        }
    }
    format!("({}, {}, {})", fmt(d.x), fmt(d.y), fmt(d.z))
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

#[cfg(test)]
mod tests {
    use super::*;

    /// 3ds Max's Smart Extrude (Romain 18 Dec., 18 h 53): Shift + drag on
    /// the gizmo's arrow along the picked face's normal, on a closed part,
    /// cuts in (a pocket, then a hole through) and adds out; the arrow
    /// across the face stays Maya's copy and move.
    #[test]
    fn smart_extrude_by_the_gizmo_arrow() {
        let mut sc = Scene::default();
        let id = sc.add("Cube", mesh::cube(10.0, 10.0, 10.0));
        let mut st = AppState::new(sc);
        st.active = Some(id);
        st.sel_objs = vec![id];
        st.mode = Mode::Face;
        let m = st.mesh_of(id).unwrap().clone();
        let top = (0..m.faces.len()).find(|&f| m.face_normal(f).y > 0.99).unwrap();
        let (_, made) = st.push_edit(id, EditOp::Inset { faces: hist::frefs(&m, &[top]), t: 2.0 }).unwrap();
        let m = st.mesh_of(id).unwrap().clone();
        let v0 = m.volume();
        let inner = m.faces_of(&made.faces);
        assert_eq!(inner.len(), 1);
        let area = m.face_area(inner[0]);
        st.sel_faces = made.faces.clone();
        assert!(!st.begin_smart_extrude(0, Vec2::ZERO), "the X arrow lies across the face");
        let depth = |st: &mut AppState, d: f32| {
            let start = Vec2::new(800.0, 450.0);
            assert!(st.begin_smart_extrude(1, start));
            let Some(Drag::Extrude { per_mm, .. }) = st.drag.clone() else { panic!("no extrude drag") };
            st.update_shift_extrude(start + per_mm * d, false);
            st.end_drag();
        };
        // 4 mm in: a pocket
        depth(&mut st, -4.0);
        let m2 = st.mesh_of(id).unwrap().clone();
        assert!(forme_poly::check(&m2).closed());
        assert!((m2.volume() - (v0 - 4.0 * area)).abs() < 1e-6, "pocket {} against {}", m2.volume(), v0 - 4.0 * area);
        st.undo();
        // 12 mm in: through the part, a hole
        st.sel_faces = made.faces.clone();
        depth(&mut st, -12.0);
        let m3 = st.mesh_of(id).unwrap().clone();
        assert!(forme_poly::check(&m3).closed());
        assert!((m3.volume() - (v0 - 10.0 * area)).abs() < 1e-6, "hole {} against {}", m3.volume(), v0 - 10.0 * area);
        st.undo();
        // 3 mm out: added
        st.sel_faces = made.faces.clone();
        depth(&mut st, 3.0);
        let m4 = st.mesh_of(id).unwrap();
        assert!(forme_poly::check(m4).closed());
        assert!((m4.volume() - (v0 + 3.0 * area)).abs() < 1e-6, "boss {}", m4.volume());
    }

    fn arrayed_cube() -> (AppState, u32) {
        let mut sc = Scene::default();
        let id = sc.add("Cube", mesh::cube(10.0, 10.0, 10.0));
        let mut st = AppState::new(sc);
        st.active = Some(id);
        st.sel_objs = vec![id];
        st.array();
        (st, id)
    }

    fn top_at(m: &Mesh, x: f64) -> usize {
        (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.99 && (m.face_centre(f).x - x).abs() < 1e-6).max_by(|&a, &b| m.face_centre(a).y.total_cmp(&m.face_centre(b).y)).unwrap()
    }

    /// Blender's Array: an edit made on one copy is made on the source,
    /// before the Array, so every copy has it.
    #[test]
    fn an_edit_on_a_copy_is_made_on_the_source() {
        let (mut st, id) = arrayed_cube();
        let m = st.mesh_of(id).unwrap().clone();
        assert_eq!(m.faces.len(), 18, "3 cubes");
        let step = 12.5;
        // the third copy's top extruded 4 mm
        let f = top_at(&m, 2.0 * step);
        let (key, _) = st.push_edit(id, EditOp::Extrude { faces: hist::frefs(&m, &[f]), d: 4.0, plain: false, offset: 0.0 }).unwrap();
        let o = st.scene.get(id).unwrap();
        assert!(matches!(o.edits.last().unwrap().op, EditOp::Array(_)), "the Array stays last");
        assert_eq!(o.edits[0].key, key);
        let m2 = st.mesh_of(id).unwrap();
        assert!((m2.volume() - 3.0 * 1400.0).abs() < 1e-6, "{}", m2.volume());
        for k in 0..3 {
            assert!((m2.face_centre(top_at(m2, k as f64 * step)).y - 14.0).abs() < 1e-6);
        }
        // a point of the second copy moved up 3: every copy's point moves
        let m2 = m2.clone();
        let v = (0..m2.pos.len() as u32).find(|&v| (m2.pos[v as usize] - DVec3::new(step + 5.0, 14.0, 5.0)).length() < 1e-6).unwrap();
        st.push_edit(id, EditOp::Move { pts: vec![(hist::vrefs(&m2, &[v]).remove(0), [0.0, 3.0, 0.0])] }).unwrap();
        let m3 = st.mesh_of(id).unwrap();
        for k in 0..3 {
            let want = DVec3::new(k as f64 * step + 5.0, 17.0, 5.0);
            assert!(m3.pos.iter().any(|p| (*p - want).length() < 1e-6), "copy {k}");
        }
        assert!(forme_poly::check(m3).closed());
    }

    /// Faces show on every copy (they keep the source's ids): faces
    /// picked on two copies are the source's, made before the Array.
    /// Points of two copies are not one copy's: moved after the Array,
    /// those two copies only.
    #[test]
    fn faces_are_the_sources_points_across_copies_come_after() {
        let (mut st, id) = arrayed_cube();
        let m = st.mesh_of(id).unwrap().clone();
        let fs = [top_at(&m, 0.0), top_at(&m, 25.0)];
        st.push_edit(id, EditOp::Inset { faces: hist::frefs(&m, &fs), t: 1.0 }).unwrap();
        let o = st.scene.get(id).unwrap();
        assert!(matches!(o.edits.last().unwrap().op, EditOp::Array(_)));
        assert_eq!(st.mesh_of(id).unwrap().faces.len(), 3 * (6 + 4), "an inset on every copy");
        let m = st.mesh_of(id).unwrap().clone();
        let at = |x: f64| (0..m.pos.len() as u32).find(|&v| (m.pos[v as usize] - DVec3::new(x, 10.0, 5.0)).length() < 1e-6).unwrap();
        let pts = hist::vrefs(&m, &[at(5.0), at(12.5 + 5.0)]).into_iter().map(|r| (r, [0.0, 2.0, 0.0])).collect();
        st.push_edit(id, EditOp::Move { pts }).unwrap();
        let o = st.scene.get(id).unwrap();
        assert!(matches!(o.edits.last().unwrap().op, EditOp::Move { .. }), "after the Array");
        let m2 = st.mesh_of(id).unwrap();
        let up = |x: f64| m2.pos.iter().any(|p| (*p - DVec3::new(x, 12.0, 5.0)).length() < 1e-6);
        assert!(up(5.0) && up(17.5) && !up(30.0));
    }

    /// The Array's count set again from the middle button: the edit made
    /// on the source is on the new copies too.
    #[test]
    fn more_copies_take_the_edit() {
        let (mut st, id) = arrayed_cube();
        let m = st.mesh_of(id).unwrap().clone();
        let f = top_at(&m, 12.5);
        st.push_edit(id, EditOp::Extrude { faces: hist::frefs(&m, &[f]), d: 2.0, plain: false, offset: 0.0 }).unwrap();
        let key = st.scene.get(id).unwrap().edits.last().unwrap().key;
        let EditOp::Array(a) = st.edit_op(id, key).unwrap().clone() else { panic!() };
        st.last = Some(Last::Array { obj: id, key, a, more: vec![] });
        st.redo_last(5.0, 0);
        let m2 = st.mesh_of(id).unwrap();
        assert!((m2.volume() - 5.0 * 1200.0).abs() < 1e-6, "{}", m2.volume());
    }
}
