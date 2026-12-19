//! What is uploaded to the renderer (the one Forme NURBS draws with): the
//! objects' triangles with a slot per face, their edges, the cutters'
//! wires and the picked edges over them.

use crate::fpoly::state::{AppState, Hover, Mode};
use forme_poly::mesh::Mesh;
use forme_poly::tess;
use glam::DVec3;
use crate::render::{line_vertices, linear, FaceGpu, Frame, LineVertex, MeshVertex, RefDraw, Renderer, FACE_HOVERED, FACE_SELECTED, NO_DEV};

pub const CLAY: [f32; 3] = [0.50, 0.50, 0.49];
/// Normals are shared across edges whose faces meet within this (Maya's
/// Set Normal Angle 30°): a bevel's rows shade smooth, a cube stays hard.
const SMOOTH_COS: f64 = 0.866;

pub struct Drawer {
    pub r: Renderer,
    /// The geometry's key (the scene's revision).
    built: u64,
    /// Each face slot: (object, face index).
    slots: Vec<(u32, usize)>,
}

impl Drawer {
    pub fn new(device: &wgpu::Device, format: wgpu::TextureFormat) -> Drawer {
        Drawer { r: Renderer::new(device, format), built: 0, slots: Vec::new() }
    }

    fn rebuild(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, st: &AppState) {
        let mut verts: Vec<MeshVertex> = Vec::new();
        let mut edges: Vec<LineVertex> = Vec::new();
        self.slots.clear();
        part(st, 0, &mut verts, &mut edges, &mut self.slots);
        self.r.upload_part(device, queue, &verts, &edges);
        self.built = st.rev;
    }

    pub fn render(&mut self, device: &wgpu::Device, queue: &wgpu::Queue, target: &wgpu::TextureView, size: [u32; 2], ppp: f32, st: &AppState, paint: &[egui::ClippedPrimitive], textures: &mut egui::TexturesDelta) {
        if self.built != st.rev {
            self.rebuild(device, queue, st);
        }
        let faces = face_flags(st, &self.slots, |_| None);
        self.r.upload_faces(device, queue, &faces);
        let mut over: Vec<LineVertex> = Vec::new();
        overlay(st, &mut over);
        self.r.upload_overlay(device, queue, &over);
        let (sel, hover) = tints(st);
        let frame = Frame {
            view: st.view().scaled(ppp),
            points_to_px: ppp,
            light: st.light,
            grid: true,
            origin: true,
            base: CLAY,
            sel,
            hover,
            reference: RefDraw::Hidden,
            ref_color: [0.5, 0.5, 0.5],
            xray: st.xray,
            deviation: None,
            sdf_scale: 1,
            studio: false,
            paint,
            textures,
        };
        self.r.render(device, queue, target, size, frame);
    }
}

/// The selection's and pre-selection's tints for this mode.
pub fn tints(st: &AppState) -> (([f32; 3], f32), ([f32; 3], f32)) {
    // Softimage XSI's codes (Romain 5 Dec., 18 h 37): components picked in
    // red, an object picked by its yellow wire (6 Dec., his img1: the
    // shading barely tinted)
    if st.mode == Mode::Object {
        (rgb(XSI_OBJ), 0.05)
    } else {
        (rgb(XSI_SEL), 0.55)
    }
    .then_hover(st)
}

/// Softimage XSI's selection colours: picked points, edges and faces red,
/// their pre-selection (under the pointer) a light red; an object picked
/// by its yellow wire (Romain 6 Dec., his img1), pre-selected a pale one.
/// The wires and edges are drawn where they are seen only (the part is
/// not see-through, X-ray aside).
pub const XSI_SEL: egui::Color32 = egui::Color32::from_rgb(0xF2, 0x2E, 0x26);
pub const XSI_HOT: egui::Color32 = egui::Color32::from_rgb(0xFF, 0x96, 0x8A);
pub const XSI_OBJ: egui::Color32 = egui::Color32::from_rgb(0xFF, 0xD8, 0x3C);
pub const XSI_OBJ_HOT: egui::Color32 = egui::Color32::from_rgb(0xE6, 0xDC, 0xA8);
/// Border edges (an edge of one face only: a hole's rim, an open
/// surface's outline) drawn thick and blue, Softimage's boundaries
/// (Romain, 6 Dec., 15 h 48).
pub const XSI_BORDER: egui::Color32 = egui::Color32::from_rgb(0x1E, 0x70, 0xFF);
pub const BORDER_W: f32 = 2.6;

/// A mesh's border edges: its half-edges whose way back no face has.
pub fn borders(m: &Mesh) -> Vec<Vec<[f32; 3]>> {
    let mut half: std::collections::HashSet<(u32, u32)> = std::collections::HashSet::new();
    for f in &m.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                half.insert((l[i], l[(i + 1) % l.len()]));
            }
        }
    }
    let mut out: Vec<(u32, u32)> = half.iter().copied().filter(|&(a, b)| a != b && !half.contains(&(b, a))).collect();
    out.sort_unstable();
    out.into_iter().map(|(a, b)| seg(m, a, b)).collect()
}

fn border_lines(m: &Mesh, out: &mut Vec<LineVertex>) {
    let b = borders(m);
    if !b.is_empty() {
        let c = XSI_BORDER;
        line_vertices(&b, [c.r(), c.g(), c.b(), 245], BORDER_W, out);
    }
}

fn rgb(c: egui::Color32) -> [f32; 3] {
    [c.r() as f32 / 255.0, c.g() as f32 / 255.0, c.b() as f32 / 255.0]
}

trait ThenHover {
    fn then_hover(self, st: &AppState) -> (([f32; 3], f32), ([f32; 3], f32));
}

impl ThenHover for ([f32; 3], f32) {
    fn then_hover(self, st: &AppState) -> (([f32; 3], f32), ([f32; 3], f32)) {
        let hover = if st.mode == Mode::Object { (rgb(XSI_OBJ_HOT), 0.05) } else { (rgb(XSI_HOT), 0.28) };
        (self, hover)
    }
}

/// The objects' triangles (a slot per face from `slot0`, each slot's
/// object and face in `slots`) and their edges.
pub fn part(st: &AppState, slot0: u32, verts: &mut Vec<MeshVertex>, edges: &mut Vec<LineVertex>, slots: &mut Vec<(u32, usize)>) {
    for o in st.scene.objects.iter().filter(|o| st.shown(o) && o.tool_of.is_none()) {
        let Some(e) = st.evals.get(&o.id) else { continue };
        let m = &e.mesh;
        let nrm = corner_normals(m);
        for f in 0..m.faces.len() {
            let slot = slot0 + slots.len() as u32;
            slots.push((o.id, f));
            for t in tess::triangulate(m, f) {
                for v in t {
                    let n = nrm.get(&(f, v)).copied().unwrap_or_else(|| m.face_normal(f));
                    verts.push(MeshVertex { pos: m.pos[v as usize].as_vec3().to_array(), nrm: n.as_vec3().to_array(), face: slot, dev: NO_DEV });
                }
            }
        }
        let lines: Vec<Vec<[f32; 3]>> = m.edges().iter().map(|&(a, b)| vec![m.pos[a as usize].as_vec3().to_array(), m.pos[b as usize].as_vec3().to_array()]).collect();
        line_vertices(&lines, [14, 15, 18, 235], 1.0, edges);
        border_lines(m, edges);
    }
}

/// Each face slot's colour and state; `look` gives an object's own look
/// (the main app's material), else its Forme Poly colour.
pub fn face_flags(st: &AppState, slots: &[(u32, usize)], look: impl Fn(u32) -> Option<FaceGpu>) -> Vec<FaceGpu> {
    let active_faces: std::collections::HashSet<u32> = st.sel_faces.iter().copied().collect();
    slots
        .iter()
        .map(|&(obj, f)| {
            let mut flags = 0;
            let id = st.mesh_of(obj).and_then(|m| m.faces.get(f)).map(|x| x.id).unwrap_or(0);
            match st.mode {
                Mode::Object => {
                    let owner = st.owner_of_face(obj, f);
                    if st.sel_objs.contains(&owner) {
                        flags |= FACE_SELECTED;
                    }
                    if st.hover == Hover::Object(owner) {
                        flags |= FACE_HOVERED;
                    }
                }
                _ => {
                    if Some(obj) == st.active && st.mode == Mode::Face && active_faces.contains(&id) {
                        flags |= FACE_SELECTED;
                    }
                    if st.hover == Hover::Face(obj, f) {
                        flags |= FACE_HOVERED;
                    }
                }
            }
            match look(obj) {
                Some(mut g) => {
                    g.flags = flags;
                    g
                }
                None => {
                    let c = st.scene.get(obj).map(|o| o.colour()).unwrap_or(CLAY);
                    FaceGpu { color: linear(c), flags, metal: 0.0, rough: 0.55, spec: 0.5, alpha: 1.0 }
                }
            }
        })
        .collect()
}

/// Over the part: the cutters, the picked edges, the hovered one.
pub fn overlay(st: &AppState, over: &mut Vec<LineVertex>) {
    for o in st.scene.objects.iter().filter(|o| st.shown(o) && o.tool_of.is_some()) {
        let Some(m) = st.mesh_of(o.id) else { continue };
        let picked = st.sel_objs.contains(&o.id);
        let hov = st.hover == Hover::Object(o.id);
        // hidden while neither picked nor hovered (Romain, 3 Dec.)
        if !picked && !hov {
            continue;
        }
        let c = if picked { XSI_OBJ } else if hov { XSI_OBJ_HOT } else { egui::Color32::from_rgb(0xE8, 0x8A, 0x4A) };
        line_vertices(&wire(m), [c.r(), c.g(), c.b(), 230], if picked || hov { 1.6 } else { 1.2 }, over);
    }
    // what follows is drawn where it is seen only (XSI: the part is not
    // see-through), X-ray aside
    let k = over.len();
    // Object mode: the objects picked drawn with a yellow wire, the one
    // under the pointer a pale one (XSI)
    if st.mode == Mode::Object {
        for o in st.scene.objects.iter().filter(|o| st.shown(o) && o.tool_of.is_none()) {
            let picked = st.sel_objs.contains(&o.id);
            let hov = st.hover == Hover::Object(o.id);
            if !picked && !hov {
                continue;
            }
            let Some(m) = st.mesh_of(o.id) else { continue };
            let c = if picked { XSI_OBJ } else { XSI_OBJ_HOT };
            line_vertices(&wire(m), [c.r(), c.g(), c.b(), if picked { 235 } else { 150 }], if picked { 1.4 } else { 1.0 }, over);
            // its borders stay blue over the wire
            border_lines(m, over);
        }
    }
    if let Some(obj) = st.active {
        if let Some(m) = st.mesh_of(obj) {
            if st.mode == Mode::Edge || st.mode == Mode::Vertex || st.mode == Mode::Face {
                // the active object's edges a little brighter, its borders
                // blue over them
                line_vertices(&wire(m), [120, 126, 136, 120], 0.8, over);
                border_lines(m, over);
            }
            let sel: Vec<Vec<[f32; 3]>> = st.sel_edges.iter().filter(|&&(a, b)| (a as usize) < m.pos.len() && (b as usize) < m.pos.len()).map(|&(a, b)| seg(m, a, b)).collect();
            let c = XSI_SEL;
            line_vertices(&sel, [c.r(), c.g(), c.b(), 245], 2.0, over);
        }
    }
    if let Hover::Edge(obj, a, b, _) = st.hover {
        if let Some(m) = st.mesh_of(obj) {
            let c = XSI_HOT;
            line_vertices(&[seg(m, a, b)], [c.r(), c.g(), c.b(), 230], 1.8, over);
        }
    }
    if !st.xray {
        crate::render::front_only(&mut over[k..]);
    }
}

fn seg(m: &Mesh, a: u32, b: u32) -> Vec<[f32; 3]> {
    match (m.pos.get(a as usize), m.pos.get(b as usize)) {
        (Some(p), Some(q)) => vec![p.as_vec3().to_array(), q.as_vec3().to_array()],
        _ => vec![],
    }
}

fn wire(m: &Mesh) -> Vec<Vec<[f32; 3]>> {
    m.edges().iter().map(|&(a, b)| seg(m, a, b)).collect()
}

/// Each face's corner normal: the faces round that point within 30° of
/// it, weighted by their angle there (by area, a big flat face next to a
/// bevel's thin rows took all the weight and the rows shaded flat).
fn corner_normals(m: &Mesh) -> std::collections::HashMap<(usize, u32), DVec3> {
    let mut at: std::collections::HashMap<u32, Vec<(usize, DVec3, f64)>> = std::collections::HashMap::new();
    let fnrm: Vec<DVec3> = (0..m.faces.len()).map(|f| m.face_normal(f)).collect();
    for (f, face) in m.faces.iter().enumerate() {
        for l in &face.loops {
            let n = l.len();
            for i in 0..n {
                let v = l[i];
                let p = m.pos[v as usize];
                let a = (m.pos[l[(i + n - 1) % n] as usize] - p).normalize_or_zero();
                let b = (m.pos[l[(i + 1) % n] as usize] - p).normalize_or_zero();
                let ang = a.dot(b).clamp(-1.0, 1.0).acos().max(1e-4);
                at.entry(v).or_default().push((f, fnrm[f], ang));
            }
        }
    }
    let mut out = std::collections::HashMap::new();
    for (v, list) in &at {
        for &(f, n, _) in list {
            let mut acc = DVec3::ZERO;
            for &(_, ng, ang) in list {
                if n.dot(ng) >= SMOOTH_COS {
                    acc += ng * ang;
                }
            }
            out.insert((f, *v), acc.normalize_or(n));
        }
    }
    out
}
