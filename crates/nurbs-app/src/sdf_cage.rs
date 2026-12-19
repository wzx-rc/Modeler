//! The SDF tab's Cube, face by face and edge by edge (Romain, 7 Dec. 2026,
//! 21 h 12 – 21 h 44, after the mock-up "Cube SDF : cage et arêtes"):
//! - Face mode (3): a click picks one of the Cube's 6 faces; its arrow moves
//!   it along the Cube's own axis (not its normal: 21 h 23, "la flèche
//!   indique un axe droit et non une normale"), its square scales it about
//!   its middle (the faces round it turn about their far edges). The faces
//!   stay flat (`forme_core::cage`).
//! - Edge mode (2): a click picks one of its 12 edges; its dot, dragged in
//!   along the bisector, sets that edge's own Bevel (round) or Chamfer
//!   (flat), Ctrl swaps them while dragging.
//! - Vertex mode (1): a click picks one of its 8 corners; its three arrows
//!   (the Cube's X, Y, Z) move it, the three faces meeting there following
//!   (they stay flat).
//! Several are picked with Maya's combos (7 Dec., 22 h 51: "reprend le code
//! de Poly"): Shift toggles, Ctrl takes away, Ctrl + Shift adds; a handle
//! moves all of them (each face along its own axis), the window's values
//! go to all of them. A drag on an edge, picked or not, bevels it at once
//! (as the Forme tab's fillet by drag). Ctrl or Shift + click on a mode's
//! icon converts what is picked (`sdf_convert`).
//! Only Cubes have faces and edges here; the other shapes stay whole.

use crate::sdf::{node_world, scene_of};
use crate::state::{AppState, Handle, SelMode};
use crate::workspace::Workspace;
use forme_core::cage::{self, Cage, Plane};
use forme_core::{NodeId, PrimKind, Shape};
use glam::{DVec3, Mat4, Vec3};
use nurbs_kernel::FeatureId;

/// A drag on a face's arrow or square, an edge's dot (or the edge itself),
/// or a corner's arrow.
#[derive(Clone, Debug)]
pub struct CageDrag {
    pub handle: Handle,
    pub id: FeatureId,
    pub node: NodeId,
    /// The lead face, edge or corner (the one whose handle is dragged).
    pub what: usize,
    /// The shape's frame: world from local.
    pub m: Mat4,
    /// The line or plane the pointer is read on (local).
    pub origin: Vec3,
    pub dir: Vec3,
    /// Where the pointer was on it when the drag began, and the value then.
    pub t0: f32,
    pub v0: f32,
    /// The cage and the edges as they were when the drag began.
    pub cage0: Cage,
    pub edges0: [f32; 12],
    pub chamfer: bool,
    /// An edge's dot: the press on screen, the way "in" on screen (None
    /// until the pointer has gone 4 points when the bisector is seen end
    /// on, or when the edge itself is dragged), and mm per point there:
    /// the size follows the travel on screen.
    pub p0: [f32; 2],
    pub sdir: Option<[f32; 2]>,
    pub mm_pt: f32,
    /// A Cylinder's drag (`sdf_cyl.rs`): its shape and place at the start.
    pub cyl: Option<(Shape, forme_core::Transform)>,
    /// A Profile's or a Polyhedron's (`sdf_pts.rs`).
    pub pts: Option<crate::sdf_pts::PtsDrag>,
}

/// The pointer's ray in a shape's own frame.
fn local_ray(st: &AppState, m: &Mat4, p: [f32; 2]) -> (Vec3, Vec3) {
    let (o, d) = st.view().ray(p[0], p[1]);
    let inv = m.inverse();
    (inv.transform_point3(o), inv.transform_vector3(d).normalize_or_zero())
}

/// The parameter along a line nearest a ray.
fn closest_t(o: Vec3, d: Vec3, ro: Vec3, rd: Vec3) -> Option<f32> {
    let w = o - ro;
    let (a, b, c, dd, e) = (d.dot(d), d.dot(rd), rd.dot(rd), d.dot(w), rd.dot(w));
    let den = a * c - b * b;
    (den.abs() > 1e-9).then(|| (b * e - c * dd) / den)
}

/// The cage's planes of a Cube (its plain box when it has no cage).
pub fn planes_of(sh: &Shape) -> [Plane; 6] {
    sh.cage_planes().unwrap_or_else(|| cage::box_planes(sh.size))
}

/// The three faces meeting at corner `i` (`cage::corner`'s numbering).
pub fn corner_faces(i: usize) -> [usize; 3] {
    [i & 1, 2 + ((i >> 1) & 1), 4 + ((i >> 2) & 1)]
}

/// The corners of a face (4) or of an edge (2).
pub fn corners_of(faces: &[usize]) -> Vec<usize> {
    (0..8).filter(|c| faces.iter().all(|f| corner_faces(*c).contains(f))).collect()
}

/// The 4 edges round a face.
pub fn face_edges(f: usize) -> Vec<usize> {
    (0..12).filter(|e| cage::edge_faces(*e).contains(&f)).collect()
}

/// The 3 edges leaving a corner.
pub fn corner_edges(c: usize) -> Vec<usize> {
    let fs = corner_faces(c);
    (0..12).filter(|e| cage::edge_faces(*e).iter().all(|f| fs.contains(f))).collect()
}

/// Maya's combos (the common ones, `select.rs`).
pub use crate::select::combo;

impl AppState {
    /// The SDF tab in Vertex, Face or Edge mode: the picked Cube's parts.
    pub fn sdf_parts_mode(&self) -> bool {
        self.workspace == Workspace::Sdf && self.sel_mode != SelMode::Object
    }

    /// Whether a node is a Cylinder.
    pub fn is_cyl(&self, id: FeatureId, n: NodeId) -> bool {
        self.doc.feature(id).and_then(scene_of).and_then(|s| s.node(n)).and_then(|x| x.shape()).map(|s| s.kind == PrimKind::Cylinder).unwrap_or(false)
    }

    /// The lead corner, face, edge (the last picked: its handles show).
    pub fn sdf_vert(&self) -> Option<usize> {
        self.sdf_verts.last().copied()
    }
    pub fn sdf_face(&self) -> Option<usize> {
        self.sdf_faces.last().copied()
    }
    pub fn sdf_edge(&self) -> Option<usize> {
        self.sdf_edges.last().copied()
    }

    /// The set the mode picks.
    fn sdf_set(&mut self) -> &mut Vec<usize> {
        match self.sel_mode {
            SelMode::Vertex => &mut self.sdf_verts,
            SelMode::Edge => &mut self.sdf_edges,
            _ => &mut self.sdf_faces,
        }
    }

    /// The picked shape when it is a Cube: its object, node, shape, frame.
    pub fn sdf_cube(&self) -> Option<(FeatureId, NodeId, Shape, Mat4)> {
        let (f, n) = self.sdf_picked()?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        (sh.kind == PrimKind::Box).then(|| (f.id, n, sh, node_world(f, scene, n)))
    }

    /// The Cube under the pointer (a shape picked there that is a Cube).
    fn cube_at(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, Shape, Mat4, Option<Vec3>)> {
        let (id, n) = self.sdf_pick_at(p)?;
        let f = self.doc.feature(id)?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        let m = node_world(f, scene, n);
        let hit = self.pick_mesh(p, None).map(|h| m.inverse().transform_point3(h.point));
        Some((id, n, sh, m, hit))
    }

    /// The face of a Cube under the pointer.
    fn face_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let (id, n, sh, _, hit) = self.cube_at(p)?;
        (sh.kind == PrimKind::Box).then_some(())?;
        let hit = hit?;
        let f = cage::face_at(&planes_of(&sh), hit);
        // a face parted by the Knife's loops: the region under the pointer
        let c = sh.cage.unwrap_or_default();
        Some((id, n, if c.face_parted(f) { c.cell_at(sh.size, f, hit) } else { f }))
    }

    /// Whether a point of a Cube (local) is seen: on a face turned to the eye.
    fn seen_from(eye: Vec3, pl: &[Plane; 6], faces: &[usize], at: Vec3) -> bool {
        faces.iter().any(|f| Vec3::new(pl[*f][0], pl[*f][1], pl[*f][2]).dot(eye - at) > 0.0)
    }

    /// The edge of a Cube nearest the pointer on screen (seen edges only),
    /// within 14 points: on the picked Cube first, else the Cube under it.
    pub fn edge_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let near = |sh: &Shape, m: &Mat4, reach: f32| -> Option<(f32, usize)> {
            let pl = planes_of(sh);
            let eye = m.inverse().transform_point3(self.view().eye);
            let mut best: Option<(f32, usize)> = None;
            for e in 0..12 {
                let [x, y] = cage::edge_ends(&pl, e)?;
                if !Self::seen_from(eye, &pl, &cage::edge_faces(e), (x + y) * 0.5) {
                    continue;
                }
                let (Some(sa), Some(sb)) = (self.view().project(m.transform_point3(x)), self.view().project(m.transform_point3(y))) else { continue };
                let d = crate::gizmo::dist_seg(egui::pos2(p[0], p[1]), egui::pos2(sa[0], sa[1]), egui::pos2(sb[0], sb[1]));
                if d < reach && best.map(|b| d < b.0).unwrap_or(true) {
                    best = Some((d, e));
                }
            }
            best
        };
        if let Some((id, n, sh, m)) = self.sdf_cube() {
            if let Some((_, e)) = near(&sh, &m, 14.0) {
                return Some((id, n, e));
            }
        }
        let (id, n, sh, m, _) = self.cube_at(p)?;
        (sh.kind == PrimKind::Box).then_some(())?;
        near(&sh, &m, 40.0).map(|(_, e)| (id, n, e))
    }

    /// The corner of a Cube nearest the pointer on screen (seen ones), as
    /// Poly's points are: on the picked Cube within 40 points, else the
    /// nearest of the Cube under the pointer.
    fn corner_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        let near = |sh: &Shape, m: &Mat4, reach: f32| -> Option<(f32, usize)> {
            let pl = planes_of(sh);
            let cs = cage::corners(&pl)?;
            let eye = m.inverse().transform_point3(self.view().eye);
            let mut best: Option<(f32, usize)> = None;
            for (i, c) in cs.iter().enumerate() {
                if !Self::seen_from(eye, &pl, &corner_faces(i), *c) {
                    continue;
                }
                let Some(s) = self.view().project(m.transform_point3(*c)) else { continue };
                let d = (s[0] - p[0]).hypot(s[1] - p[1]);
                if d < reach && best.map(|b| d < b.0).unwrap_or(true) {
                    best = Some((d, i));
                }
            }
            best
        };
        if let Some((id, n, sh, m)) = self.sdf_cube() {
            if let Some((_, c)) = near(&sh, &m, 40.0) {
                return Some((id, n, c));
            }
        }
        let (id, n, sh, m, _) = self.cube_at(p)?;
        (sh.kind == PrimKind::Box).then_some(())?;
        near(&sh, &m, 1e4).map(|(_, c)| (id, n, c))
    }

    /// The part of the mode under the pointer.
    pub fn sdf_part_under(&self, p: [f32; 2]) -> Option<(FeatureId, NodeId, usize)> {
        // a Profile's or a Polyhedron's parts (`sdf_pts.rs`): the picked
        // one's first, any one's when no Cube or Cylinder part is there
        if self.sdf_pts().is_some() {
            if let Some(r) = self.pts_part_under(p) {
                return Some(r);
            }
        }
        let r = match self.sel_mode {
            SelMode::Vertex => self.corner_under(p),
            // the picked Cylinder's rims first, then a Cube's, then any
            // Cylinder's (`sdf_cyl.rs`)
            SelMode::Edge if self.sdf_cyl().is_some() => self.cyl_edge_under(p).or_else(|| self.edge_under(p)),
            SelMode::Edge => self.edge_under(p).or_else(|| self.cyl_edge_under(p)),
            SelMode::Face => self.face_under(p).or_else(|| self.cyl_face_under(p)),
            SelMode::Object => None,
        };
        r.or_else(|| self.pts_part_under(p))
    }

    /// A click in Vertex, Face or Edge mode (Maya's combos): the part under
    /// the pointer (its Cube picked), else nothing.
    pub fn sdf_part_click(&mut self, p: [f32; 2], shift: bool, ctrl: bool) {
        match self.sdf_part_under(p) {
            Some((id, n, k)) if self.is_cyl(id, n) => self.cyl_part_pick(id, n, k, shift, ctrl),
            Some((id, n, k)) if self.is_pts_node(id, n) => self.pts_part_pick(id, n, k, shift, ctrl),
            Some((id, n, k)) => {
                if self.sdf_sel != Some((id, n)) {
                    // another Cube: its own parts
                    self.sdf_verts.clear();
                    self.sdf_faces.clear();
                    self.sdf_edges.clear();
                    self.sdf_cells.clear();
                }
                self.sdf_sel = Some((id, n));
                self.selection = vec![id];
                self.sdf_extrude = None;
                if cage::is_cell(k) {
                    // a region of a face parted by loops
                    combo(&mut self.sdf_cells, k, shift, ctrl);
                    if !shift && !ctrl {
                        self.sdf_faces.clear();
                    }
                    return;
                }
                if self.sel_mode == SelMode::Face && !shift && !ctrl {
                    self.sdf_cells.clear();
                }
                combo(self.sdf_set(), k, shift, ctrl);
                if self.sel_mode == SelMode::Edge {
                    self.sdf_chamfer = self.sdf_cube().map(|c| c.2.edge_radius(k) < 0.0).unwrap_or(self.sdf_chamfer);
                }
            }
            None => {
                if let Some((id, n)) = self.sdf_pick_at(p) {
                    // a shape with no faces or edges of its own here
                    self.sdf_sel = Some((id, n));
                    self.selection = vec![id];
                    self.sdf_more.clear();
                    self.toast(if self.sel_mode == SelMode::Vertex { "Points: on a Cube, a Profile or a Polyhedron" } else { "Faces and edges: on a Cube, a Cylinder or a Polyhedron" }, false);
                }
                if !shift && !ctrl {
                    self.sdf_set().clear();
                    self.sdf_cells.clear();
                    self.sdf_extrude = None;
                }
            }
        }
    }

    /// A rectangle in Vertex, Edge or Face mode (Maya's combos, the common
    /// ones): the picked Cube's or Cylinder's corners, edges (by their
    /// middle or a point of the rim) and faces (by their middle, a
    /// Cylinder's side by a point round it) inside it, seen or not; nothing
    /// picked: the shape under the rectangle's middle.
    pub fn sdf_parts_marquee(&mut self, a: [f32; 2], b: [f32; 2], shift: bool, ctrl: bool) {
        let (lo, hi) = ([a[0].min(b[0]), a[1].min(b[1])], [a[0].max(b[0]), a[1].max(b[1])]);
        let v = self.view();
        let inside = |q: Vec3| v.project(q).is_some_and(|s| s[0] >= lo[0] && s[0] <= hi[0] && s[1] >= lo[1] && s[1] <= hi[1]);
        if self.sdf_picked().is_none() {
            if let Some((id, n)) = self.sdf_pick_at([(lo[0] + hi[0]) * 0.5, (lo[1] + hi[1]) * 0.5]) {
                self.sdf_sel = Some((id, n));
                self.selection = vec![id];
            }
        }
        let mut got: Vec<usize> = vec![];
        if let Some((_, _, sh, m)) = self.sdf_cube() {
            let pl = planes_of(&sh);
            let (faces, edges) = cube_lines(&sh, &m);
            match self.sel_mode {
                SelMode::Vertex => {
                    if let Some(cs) = cage::corners(&pl) {
                        got = (0..8).filter(|i| inside(m.transform_point3(cs[*i]))).collect();
                    }
                }
                SelMode::Edge => got = (0..12).filter(|e| inside(((edges[*e][0] + edges[*e][1]) * 0.5).as_vec3())).collect(),
                _ => got = (0..6).filter(|f| inside((faces[*f].iter().copied().sum::<DVec3>() * 0.25).as_vec3())).collect(),
            }
        } else if self.sdf_pts().is_some() {
            got = self.pts_marquee(&inside);
        } else if let Some((_, _, sh, _, m)) = self.sdf_cyl() {
            let any = |pts: Vec<Vec3>| pts.into_iter().any(|q| inside(m.transform_point3(q)));
            match self.sel_mode {
                SelMode::Edge => got = (0..2).filter(|e| any(crate::sdf_cyl::rim(&sh, *e))).collect(),
                SelMode::Face => {
                    got = (0..3)
                        .filter(|f| match f {
                            0 => inside(m.transform_point3(Vec3::Y * sh.size.y)),
                            1 => inside(m.transform_point3(-Vec3::Y * sh.size.y)),
                            _ => any(crate::sdf_cyl::rim(&sh, 0).iter().zip(crate::sdf_cyl::rim(&sh, 1)).map(|(t, b)| (*t + b) * 0.5).collect()),
                        })
                        .collect()
                }
                _ => {}
            }
        } else {
            return;
        }
        if !shift && !ctrl {
            self.sdf_cells.clear();
        }
        self.sdf_extrude = None;
        crate::select::combo_all(self.sdf_set(), &got, shift, ctrl);
        if self.sel_mode == SelMode::Edge {
            if let Some(k) = self.sdf_edge() {
                self.sdf_chamfer = self.sdf_cube().map(|c| c.2.edge_radius(k) < 0.0).unwrap_or(self.sdf_chamfer);
            }
        }
    }

    /// The part under the pointer (drawn lit).
    pub fn sdf_part_hover(&mut self, p: Option<[f32; 2]>) {
        self.sdf_hover_part = p.and_then(|p| self.sdf_part_under(p));
    }

    /// What is picked made another mode's parts (Maya's Convert Selection:
    /// Ctrl or Shift + click on a mode's icon, or the Ctrl + right menu):
    /// faces give their edges or corners, edges their faces or ends,
    /// corners the edges and faces round them; a Cube picked in Object
    /// mode gives all of them.
    pub fn sdf_convert(&mut self, to: SelMode) {
        let from = self.sel_mode;
        if from == to || self.workspace != Workspace::Sdf {
            self.set_sel_mode(to);
            return;
        }
        if self.sdf_pts().is_some() {
            let got = self.pts_convert(from, to);
            let n = got.len();
            self.set_sel_mode(to);
            if to != SelMode::Object {
                *self.sdf_set() = got;
                self.toast(&format!("Converted to {n} {}", match to {
                    SelMode::Vertex => if n == 1 { "point" } else { "points" },
                    SelMode::Edge => if n == 1 { "edge" } else { "edges" },
                    _ => if n == 1 { "face" } else { "faces" },
                }), false);
            }
            return;
        }
        if self.sdf_cyl().is_some() {
            let got = self.cyl_convert(from, to);
            let n = got.len();
            self.set_sel_mode(to);
            if to != SelMode::Object {
                *self.sdf_set() = got;
                self.toast(&format!("Converted to {n} {}", if to == SelMode::Edge { if n == 1 { "rim" } else { "rims" } } else if n == 1 { "face" } else { "faces" }), false);
            }
            return;
        }
        let whole = from == SelMode::Object || self.sdf_cube().is_none();
        let (vs, fs, es) = (self.sdf_verts.clone(), self.sdf_faces.clone(), self.sdf_edges.clone());
        let uniq = |v: Vec<usize>| {
            let mut out: Vec<usize> = vec![];
            for x in v {
                if !out.contains(&x) {
                    out.push(x);
                }
            }
            out
        };
        let got: Vec<usize> = if whole {
            match to {
                SelMode::Vertex => (0..8).collect(),
                SelMode::Edge => (0..12).collect(),
                SelMode::Face => (0..6).collect(),
                SelMode::Object => vec![],
            }
        } else {
            match (from, to) {
                (SelMode::Face, SelMode::Edge) => uniq(fs.iter().flat_map(|f| face_edges(*f)).collect()),
                (SelMode::Face, SelMode::Vertex) => uniq(fs.iter().flat_map(|f| corners_of(&[*f])).collect()),
                (SelMode::Edge, SelMode::Face) => uniq(es.iter().flat_map(|e| cage::edge_faces(*e)).collect()),
                (SelMode::Edge, SelMode::Vertex) => uniq(es.iter().flat_map(|e| corners_of(&cage::edge_faces(*e))).collect()),
                (SelMode::Vertex, SelMode::Edge) => uniq(vs.iter().flat_map(|c| corner_edges(*c)).collect()),
                (SelMode::Vertex, SelMode::Face) => uniq(vs.iter().flat_map(|c| corner_faces(*c)).collect()),
                _ => vec![],
            }
        };
        let n = got.len();
        self.set_sel_mode(to);
        if to != SelMode::Object {
            *self.sdf_set() = got;
            self.toast(&format!("Converted to {n} {}", match to {
                SelMode::Vertex => if n == 1 { "corner" } else { "corners" },
                SelMode::Edge => if n == 1 { "edge" } else { "edges" },
                _ => if n == 1 { "face" } else { "faces" },
            }), false);
        }
    }

    /// The picked parts' handles in the world: (handle, from, to).
    pub fn sdf_part_handles(&self) -> Vec<(Handle, DVec3, DVec3)> {
        let mut out = vec![];
        if !self.sdf_parts_mode() {
            return out;
        }
        if self.sdf_pts().is_some() {
            return self.pts_handles();
        }
        if self.sdf_cyl().is_some() {
            return self.cyl_handles();
        }
        let Some((_, _, sh, m)) = self.sdf_cube() else { return out };
        let pl = planes_of(&sh);
        let w = |v: Vec3| m.transform_point3(v).as_dvec3();
        match self.sel_mode {
            SelMode::Face => {
                if let Some((a, b, _)) = self.sdf_extrude_arrow() {
                    out.push((Handle::SdfExtrude, a, b));
                    return out;
                }
                if let (Some(f), true) = (self.sdf_face(), self.sdf_cells.is_empty()) {
                    let (Some(mid), Some(cs)) = (cage::face_middle(&pl, f), cage::face_corners(&pl, f)) else { return out };
                    let axis = m.transform_vector3(cage::axis_of(f)).as_dvec3().normalize_or_zero();
                    let tip = crate::gizmo::push_tip(&self.view(), w(mid), axis);
                    out.push((Handle::SdfMove, w(mid), tip));
                    out.push((Handle::SdfScale, w(mid), w(mid + (cs[0] - mid) * 0.6)));
                }
            }
            SelMode::Edge => {
                if let Some(e) = self.sdf_edge() {
                    let Some([a, b]) = cage::edge_ends(&pl, e) else { return out };
                    let mid = (a + b) * 0.5;
                    let r = sh.edge_radius(e).abs().min(cage::edge_max(&pl, e));
                    out.push((Handle::SdfEdge, w(mid), w(mid + cage::edge_inward(&pl, e) * r)));
                }
            }
            SelMode::Vertex => {
                if let Some(c) = self.sdf_vert() {
                    let Some(at) = cage::corner(&pl, c) else { return out };
                    for a in 0..3u8 {
                        // each arrow out of the Cube along its axis there
                        let mut d = Vec3::ZERO;
                        d[a as usize] = if (c >> a) & 1 == 0 { 1.0 } else { -1.0 };
                        let axis = m.transform_vector3(d).as_dvec3().normalize_or_zero();
                        out.push((Handle::SdfCorner(a), w(at), crate::gizmo::push_tip(&self.view(), w(at), axis)));
                    }
                }
            }
            SelMode::Object => {}
        }
        out
    }

    /// A press and drag on an edge with no handle under it (Edge mode):
    /// the edge picked (added with Shift, kept when it already is) and
    /// bevelled at once by the drag, as the Forme tab's fillet by drag.
    pub fn begin_sdf_edge_direct(&mut self, p: [f32; 2], shift: bool) -> bool {
        if self.sel_mode != SelMode::Edge {
            return false;
        }
        let Some((id, n, e)) = self.sdf_part_under(p) else { return false };
        if self.sdf_sel != Some((id, n)) {
            self.sdf_edges.clear();
            self.sdf_faces.clear();
            self.sdf_verts.clear();
        }
        self.sdf_sel = Some((id, n));
        self.selection = vec![id];
        if !self.sdf_edges.contains(&e) {
            combo(&mut self.sdf_edges, e, shift, false);
        } else {
            self.sdf_edges.retain(|x| *x != e);
            self.sdf_edges.push(e);
        }
        self.begin_sdf_part_drag(Handle::SdfEdge, p);
        if let Some(d) = self.sdf_part_drag.as_mut() {
            // the pointer's first way is "in"
            d.sdir = None;
        }
        self.sdf_part_drag.is_some()
    }

    pub fn begin_sdf_part_drag(&mut self, h: Handle, p: [f32; 2]) {
        if self.sdf_pts().is_some() {
            return self.begin_pts_drag(h, p);
        }
        if self.sdf_cyl().is_some() {
            return self.begin_cyl_drag(h, p);
        }
        let Some((id, n, sh, m)) = self.sdf_cube() else { return };
        let pl = planes_of(&sh);
        let (ro, rd) = local_ray(self, &m, p);
        let c = sh.cage.unwrap_or_default();
        let edges0: [f32; 12] = std::array::from_fn(|k| sh.edge_radius(k));
        let base = |what: usize, origin: Vec3, dir: Vec3, t0: f32, v0: f32| CageDrag { handle: h, id, node: n, what, m, origin, dir, t0, v0, cage0: c, edges0, chamfer: false, p0: p, sdir: None, mm_pt: 0.0, cyl: None, pts: None };
        let d = match h {
            Handle::SdfMove => {
                let Some(f) = self.sdf_face() else { return };
                let Some(mid) = cage::face_middle(&pl, f) else { return };
                let dir = cage::axis_of(f);
                let Some(t0) = closest_t(mid, dir, ro, rd) else { return };
                base(f, mid, dir, t0, c.moves[f])
            }
            Handle::SdfScale => {
                let Some(f) = self.sdf_face() else { return };
                let Some(mid) = cage::face_middle(&pl, f) else { return };
                let nrm = Vec3::new(pl[f][0], pl[f][1], pl[f][2]);
                let k = nrm.dot(rd);
                if k.abs() < 1e-5 {
                    return;
                }
                let x = ro + rd * ((pl[f][3] - nrm.dot(ro)) / k);
                base(f, mid, nrm, (x - mid).length().max(1e-3), c.scales[f])
            }
            Handle::SdfCorner(a) => {
                let Some(cn) = self.sdf_vert() else { return };
                let Some(at) = cage::corner(&pl, cn) else { return };
                let mut dir = Vec3::ZERO;
                dir[a as usize] = 1.0;
                let Some(t0) = closest_t(at, dir, ro, rd) else { return };
                base(cn, at, dir, t0, 0.0)
            }
            Handle::SdfEdge => {
                let Some(e) = self.sdf_edge() else { return };
                let Some([a, b]) = cage::edge_ends(&pl, e) else { return };
                let mid = (a + b) * 0.5;
                let dir = cage::edge_inward(&pl, e);
                let r = sh.edge_radius(e);
                let chamfer = if r != 0.0 { r < 0.0 } else { self.sdf_chamfer };
                // the bisector on screen: 1 mm in, in points
                let v = self.view();
                let (wm, wd) = (m.transform_point3(mid), m.transform_vector3(dir));
                let scale = wd.length().max(1e-6);
                let mm_pt = v.pixel_size_at((wm - v.eye).length()) / scale;
                let sdir = match (v.project(wm), v.project(wm + wd / scale * mm_pt * 20.0)) {
                    (Some(a), Some(b)) => {
                        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
                        let l = dx.hypot(dy);
                        // seen end on (under a third of the travel): the
                        // pointer's first way is "in"
                        (l > 20.0 / 3.0).then(|| [dx / l, dy / l])
                    }
                    _ => None,
                };
                CageDrag { chamfer, sdir, mm_pt, ..base(e, mid, dir, 0.0, r.abs().min(cage::edge_max(&pl, e))) }
            }
            Handle::SdfExtrude => {
                let Some(x) = self.sdf_extrude.clone() else { return };
                let Some(p) = x.parts.first() else { return };
                let mut out = Vec3::ZERO;
                out[p.face / 2] = if p.face % 2 == 0 { 1.0 } else { -1.0 };
                let mid = (p.lo + p.hi) * 0.5;
                let Some(t0) = closest_t(mid, out, ro, rd) else { return };
                let d = base(p.face, mid, out, t0, x.depth);
                self.begin_live("Extrude depth");
                self.sdf_part_drag = Some(d);
                return;
            }
            _ => return,
        };
        let many = match self.sel_mode {
            SelMode::Vertex => self.sdf_verts.len(),
            SelMode::Edge => self.sdf_edges.len(),
            _ => self.sdf_faces.len(),
        } > 1;
        self.begin_live(match h {
            Handle::SdfMove if many => "Move faces",
            Handle::SdfMove => "Move face",
            Handle::SdfScale if many => "Scale faces",
            Handle::SdfScale => "Scale face",
            Handle::SdfCorner(_) if many => "Move corners",
            Handle::SdfCorner(_) => "Move corner",
            _ if d.chamfer && many => "Chamfer edges",
            _ if d.chamfer => "Chamfer edge",
            _ if many => "Bevel edges",
            _ => "Bevel edge",
        });
        self.sdf_part_drag = Some(d);
    }

    pub fn update_sdf_part_drag(&mut self, p: [f32; 2], ctrl: bool) {
        let Some(d) = self.sdf_part_drag.clone() else { return };
        if d.pts.is_some() {
            return self.update_pts_drag(p, ctrl);
        }
        if d.cyl.is_some() {
            return self.update_cyl_drag(p, ctrl);
        }
        let (ro, rd) = local_ray(self, &d.m, p);
        let snap = self.settings.snap && !self.snap_off;
        if d.handle == Handle::SdfExtrude {
            let Some(t) = closest_t(d.origin, d.dir, ro, rd) else { return };
            let mut v = d.v0 + (t - d.t0);
            if snap {
                v = (v * 2.0).round() * 0.5;
            }
            self.set_sdf_extrude_depth(v, true);
            let v = self.sdf_extrude.as_ref().map(|x| x.depth).unwrap_or(v);
            self.gizmo_readout = Some(format!("{} {} mm", if v >= 0.0 { "Extrude" } else { "Pocket" }, crate::widgets::fmt_mm(v.abs())));
            return;
        }
        let Some(sh0) = self.sdf_cube().map(|c| c.2) else { return };
        let mut sh = sh0.clone();
        match d.handle {
            Handle::SdfMove => {
                let Some(t) = closest_t(d.origin, d.dir, ro, rd) else { return };
                let mut dv = t - d.t0;
                if snap {
                    dv = ((d.v0 + dv) * 2.0).round() * 0.5 - d.v0;
                }
                // every picked face along its own axis by as much
                let mut c = d.cage0;
                for f in &self.sdf_faces {
                    c.moves[*f] = d.cage0.moves[*f] + dv;
                }
                if c.planes(sh.size).is_none() {
                    return;
                }
                sh.cage = Some(c);
                let v = d.v0 + dv;
                self.gizmo_readout = Some(format!("Move {}{} mm", if v >= 0.0 { "+" } else { "−" }, crate::widgets::fmt_mm(v.abs())));
            }
            Handle::SdfScale => {
                let k = d.dir.dot(rd);
                if k.abs() < 1e-5 {
                    return;
                }
                // on the face's plane as it is when the drag began
                let pd = d.dir.dot(d.origin);
                let x = ro + rd * ((pd - d.dir.dot(ro)) / k);
                let mut s = (d.v0 * (x - d.origin).length() / d.t0).clamp(0.05, 4.0);
                if snap {
                    s = (s * 100.0).round() / 100.0;
                }
                let ratio = s / d.v0.max(1e-4);
                let mut c = d.cage0;
                for f in &self.sdf_faces {
                    c.scales[*f] = (d.cage0.scales[*f] * ratio).clamp(0.05, 4.0);
                }
                if c.planes(sh.size).is_none() {
                    return;
                }
                sh.cage = Some(c);
                self.gizmo_readout = Some(format!("Scale {:.0} %", s * 100.0));
            }
            Handle::SdfCorner(a) => {
                let Some(t) = closest_t(d.origin, d.dir, ro, rd) else { return };
                let mut dv = t - d.t0;
                if snap {
                    dv = (dv * 2.0).round() * 0.5;
                }
                // each picked corner's face on that axis moves with it
                let a = a as usize;
                let mut c = d.cage0;
                let mut done: Vec<usize> = vec![];
                for cn in &self.sdf_verts {
                    let f = 2 * a + ((cn >> a) & 1);
                    if done.contains(&f) {
                        continue;
                    }
                    done.push(f);
                    let sign = if f % 2 == 0 { 1.0 } else { -1.0 };
                    c.moves[f] = d.cage0.moves[f] + sign * dv;
                }
                if c.planes(sh.size).is_none() {
                    return;
                }
                sh.cage = Some(c);
                self.gizmo_readout = Some(format!("{} {}{} mm", ["X", "Y", "Z"][a], if dv >= 0.0 { "+" } else { "−" }, crate::widgets::fmt_mm(dv.abs())));
            }
            Handle::SdfEdge => {
                let (dx, dy) = (p[0] - d.p0[0], p[1] - d.p0[1]);
                let sdir = match d.sdir {
                    Some(s) => s,
                    None if dx.hypot(dy) > 4.0 => {
                        let l = dx.hypot(dy);
                        let s = [dx / l, dy / l];
                        if let Some(x) = self.sdf_part_drag.as_mut() {
                            x.sdir = Some(s);
                        }
                        s
                    }
                    None => [0.0, 0.0],
                };
                let travel = dx * sdir[0] + dy * sdir[1];
                let pl = planes_of(&sh);
                let max = cage::edge_max(&pl, d.what);
                let mut r = (d.v0 + travel * d.mm_pt).clamp(0.0, max);
                // Ctrl is the chamfer here, not "no snapping"
                if self.settings.snap {
                    r = (r * 10.0).round() / 10.0;
                }
                let chamfer = d.chamfer != ctrl;
                self.sdf_chamfer = chamfer;
                for e in self.sdf_edges.clone() {
                    let r = r.min(cage::edge_max(&pl, e));
                    sh.set_edge(e, if chamfer { -r } else { r });
                }
                self.gizmo_readout = Some(format!("{} {} mm", if chamfer { "Chamfer" } else { "Bevel" }, crate::widgets::fmt_mm(r)));
            }
            _ => return,
        }
        if sh.cage.map(|c| c.is_plain()).unwrap_or(false) {
            sh.cage = None;
        }
        let (id, nid) = (d.id, d.node);
        self.live(|doc| put_shape(doc, id, nid, sh));
        self.sdf_tick();
    }

    pub fn end_sdf_part_drag(&mut self) {
        if self.sdf_part_drag.take().is_none() {
            return;
        }
        self.gizmo_readout = None;
        self.end_live();
        self.mesh_gen += 1;
    }

    /// The picked Cube changed by a control of its window (live: one undo
    /// step when the slider is let go).
    pub fn sdf_cube_edit(&mut self, label: &str, live: bool, f: impl FnOnce(&mut Shape)) -> bool {
        // a Cylinder's rims take the same edits (`sdf_cyl.rs`)
        if self.sdf_cyl().is_some() {
            return self.sdf_cyl_edit(label, live, |s, _| f(s));
        }
        let Some((id, n, mut sh, _)) = self.sdf_cube() else { return false };
        f(&mut sh);
        if let Some(c) = sh.cage {
            if c.is_plain() {
                sh.cage = None;
            } else if c.planes(sh.size).is_none() {
                self.toast("The faces would cross: not taken", true);
                return false;
            }
        }
        if live {
            self.begin_live(label);
            self.live(|doc| put_shape(doc, id, n, sh));
        } else {
            self.edit(label, |doc| put_shape(doc, id, n, sh));
        }
        true
    }
}

/// Where the Knife's loop would go: on the Cube under the pointer, across
/// the edge hovered, at a fraction of the box along that edge's axis.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct KnifeAt {
    pub id: FeatureId,
    pub node: NodeId,
    pub edge: usize,
    pub axis: usize,
    pub t: f32,
}

/// One block of an extrusion: its node, the face it stands on and the
/// region of that face (its corners in the Cube's frame; the face's axis
/// at the plane it starts from).
#[derive(Clone, Debug)]
pub struct ExtrudePart {
    pub node: NodeId,
    pub face: usize,
    pub lo: Vec3,
    pub hi: Vec3,
}

/// The extrusion just made (Ctrl + E on faces or regions): its blocks and
/// its depth (out an Add, in a Carve), set by its arrow or the window.
#[derive(Clone, Debug)]
pub struct SdfExtrude {
    pub id: FeatureId,
    pub cube: NodeId,
    pub parts: Vec<ExtrudePart>,
    pub depth: f32,
}

/// A carve starts this far outside the face, so no skin is left.
const CARVE_PAST: f32 = 0.05;

/// The block of an extrusion part at a depth: its shape, its place in the
/// Cube's frame (centre), Add or Carve.
fn extrude_block(part: &ExtrudePart, depth: f32) -> (Shape, Vec3, forme_core::CombineMode) {
    let a = part.face / 2;
    let out = if part.face % 2 == 0 { 1.0 } else { -1.0 };
    let plane = part.lo[a];
    let (from, to) = if depth >= 0.0 { (0.0, depth) } else { (CARVE_PAST, depth) };
    let mut c = (part.lo + part.hi) * 0.5;
    c[a] = plane + out * (from + to) * 0.5;
    let mut half = ((part.hi - part.lo) * 0.5).abs();
    half[a] = (from - to).abs() * 0.5;
    let mut sh = Shape::new(PrimKind::Box);
    sh.size = half;
    (sh, c, if depth >= 0.0 { forme_core::CombineMode::Add } else { forme_core::CombineMode::Carve })
}

/// A node's transform for a point of a sibling's frame (its own frame
/// turned and scaled as the sibling's).
fn beside(t: &forme_core::Transform, c: Vec3) -> forme_core::Transform {
    forme_core::Transform { pos: t.pos + t.rot * (c * t.scale), rot: t.rot, scale: t.scale }
}

impl AppState {
    /// A Cube of an SDF object by its ids: its shape and frame.
    fn cube_of(&self, id: FeatureId, n: NodeId) -> Option<(Shape, Mat4)> {
        let f = self.doc.feature(id)?;
        let scene = scene_of(f)?;
        let sh = scene.node(n)?.shape()?.clone();
        (sh.kind == PrimKind::Box).then(|| (sh, node_world(f, scene, n)))
    }

    /// The Knife (K): loops round a Cube, clicked across one of its edges.
    pub fn arm_sdf_knife(&mut self) {
        if self.workspace != Workspace::Sdf {
            return;
        }
        if self.sel_mode == SelMode::Object {
            self.set_sel_mode(SelMode::Face);
        }
        self.sdf_extrude = None;
        self.sdf_knife = true;
        self.sdf_knife_at = None;
        self.toast("Knife: click across an edge of a Cube for a loop round it", false);
    }

    pub fn end_sdf_knife(&mut self) {
        self.sdf_knife = false;
        self.sdf_knife_at = None;
    }

    /// Where a loop would go under the pointer: the edge nearest it on a
    /// Cube, the fraction where the pointer is along it on screen (its
    /// middle within 12 points; tenths while Snap is on, unless `free`).
    pub fn sdf_knife_point(&self, p: [f32; 2], free: bool) -> Option<KnifeAt> {
        let (id, n, e) = self.edge_under(p)?;
        let (sh, m) = self.cube_of(id, n)?;
        let pl = planes_of(&sh);
        let [plus, minus] = cage::edge_ends(&pl, e)?;
        let v = self.view();
        let (a, b) = (v.project(m.transform_point3(minus))?, v.project(m.transform_point3(plus))?);
        let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
        let l2 = dx * dx + dy * dy;
        if l2 < 4.0 {
            return None;
        }
        let mut t = (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2).clamp(0.02, 0.98);
        let mid = [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5];
        if (p[0] - mid[0]).hypot(p[1] - mid[1]) < 12.0 {
            t = 0.5;
        } else if self.settings.snap && !free {
            t = ((t * 10.0).round() / 10.0).clamp(0.1, 0.9);
        }
        let [fa, fb] = cage::edge_faces(e);
        Some(KnifeAt { id, node: n, edge: e, axis: 3 - fa / 2 - fb / 2, t })
    }

    pub fn sdf_knife_hover(&mut self, p: Option<[f32; 2]>, free: bool) {
        self.sdf_knife_at = p.and_then(|p| self.sdf_knife_point(p, free));
    }

    /// A click with the Knife: the loop made (one undo step), its Cube
    /// picked; the Knife stays on for the next one.
    pub fn sdf_knife_click(&mut self, p: [f32; 2], free: bool) {
        let Some(k) = self.sdf_knife_point(p, free) else {
            if self.sdf_pick_at(p).is_some() {
                self.toast("Loops: across an edge of a Cube", false);
            }
            return;
        };
        let Some((mut sh, _)) = self.cube_of(k.id, k.node) else { return };
        let mut c = sh.cage.unwrap_or_default();
        if c.leans() {
            self.toast("A Cube with a scaled face takes no loop: reset its scale first", true);
            return;
        }
        if !c.cuts.add(k.axis, k.t) {
            let full = c.cuts.n[k.axis] as usize >= cage::MAX_CUTS;
            self.toast(if full { "8 loops at most along one axis" } else { "A loop is there already" }, true);
            return;
        }
        sh.cage = Some(c);
        let (id, n) = (k.id, k.node);
        self.edit("Loop cut", |doc| put_shape(doc, id, n, sh));
        if self.sdf_sel != Some((id, n)) {
            self.sdf_verts.clear();
            self.sdf_faces.clear();
            self.sdf_edges.clear();
        }
        self.sdf_sel = Some((id, n));
        self.selection = vec![id];
        // the regions are counted again
        self.sdf_cells.clear();
        self.sdf_tick();
    }

    /// The picked Cube's loops taken away.
    pub fn sdf_remove_loops(&mut self) {
        self.sdf_cells.clear();
        self.sdf_cube_edit("Remove loops", false, |s| {
            if let Some(c) = s.cage.as_mut() {
                c.cuts = cage::Cuts::default();
            }
        });
    }

    /// The regions to extrude: each picked face whole, the picked regions
    /// of a face joined when they make one rectangle (else each its own).
    fn extrude_regions(&self, sh: &Shape) -> Result<Vec<(usize, Vec3, Vec3)>, &'static str> {
        let c = sh.cage.unwrap_or_default();
        if c.leans() && !self.sdf_faces.is_empty() {
            return Err("Extrude: not on a Cube with a scaled face (its faces lean)");
        }
        let (lo, hi) = c.extents(sh.size);
        let mut out = vec![];
        for f in &self.sdf_faces {
            let a = f / 2;
            let (mut x, mut y) = (lo, hi);
            let plane = if f % 2 == 0 { hi[a] } else { lo[a] };
            x[a] = plane;
            y[a] = plane;
            out.push((*f, x, y));
        }
        for f in 0..6 {
            if self.sdf_faces.contains(&f) {
                continue;
            }
            let cells: Vec<(usize, usize)> = self.sdf_cells.iter().map(|k| cage::cell_parts(*k)).filter(|x| x.0 == f).map(|x| (x.1, x.2)).collect();
            if cells.is_empty() {
                continue;
            }
            let (u0, u1) = (cells.iter().map(|x| x.0).min().unwrap(), cells.iter().map(|x| x.0).max().unwrap());
            let (v0, v1) = (cells.iter().map(|x| x.1).min().unwrap(), cells.iter().map(|x| x.1).max().unwrap());
            let rect = (u0..=u1).all(|i| (v0..=v1).all(|j| cells.contains(&(i, j))));
            let mut boxes = vec![];
            if rect {
                let (Some(a), Some(b)) = (c.cell_box(sh.size, cage::cell(f, u0, v0)), c.cell_box(sh.size, cage::cell(f, u1, v1))) else { continue };
                boxes.push((a.0.min(b.0), a.1.max(b.1)));
            } else {
                for (i, j) in &cells {
                    if let Some(b) = c.cell_box(sh.size, cage::cell(f, *i, *j)) {
                        boxes.push(b);
                    }
                }
            }
            for (x, y) in boxes {
                out.push((f, x.min(y), x.max(y)));
            }
        }
        if out.is_empty() {
            return Err("Extrude: pick faces first (3), or regions after the Knife (K)");
        }
        Ok(out)
    }

    /// Extrude (Ctrl + E) on the picked Cube's faces or regions: a block
    /// added on each, right after the Cube (as long as the face, 20 % of the
    /// Cube's smallest side out); its arrow then sets the depth, in for a
    /// pocket. Again while it is open: from its ends, as Poly's.
    pub fn sdf_extrude_picked(&mut self) {
        let Some((id, n, sh, _)) = self.sdf_cube() else {
            self.toast("Extrude: pick a Cube's faces first (3)", false);
            return;
        };
        let again = self.sdf_extrude.clone().filter(|x| x.id == id && x.cube == n && x.depth > 0.0);
        let regions: Vec<(usize, Vec3, Vec3)> = match &again {
            Some(x) => x
                .parts
                .iter()
                .map(|p| {
                    let a = p.face / 2;
                    let d = if p.face % 2 == 0 { x.depth } else { -x.depth };
                    let (mut lo, mut hi) = (p.lo, p.hi);
                    lo[a] += d;
                    hi[a] += d;
                    (p.face, lo, hi)
                })
                .collect(),
            None => match self.extrude_regions(&sh) {
                Ok(r) => r,
                Err(e) => {
                    self.toast(e, true);
                    return;
                }
            },
        };
        let (lo, hi) = sh.cage.unwrap_or_default().extents(sh.size);
        let depth = again.as_ref().map(|x| x.depth).unwrap_or_else(|| (((hi - lo).min_element() * 0.2) * 2.0).round().max(2.0) * 0.5);
        let mut parts: Vec<ExtrudePart> = regions.iter().map(|(f, lo, hi)| ExtrudePart { node: 0, face: *f, lo: *lo, hi: *hi }).collect();
        let mut made: Vec<NodeId> = vec![];
        self.edit(if parts.len() > 1 { "Extrude faces" } else { "Extrude face" }, |d| {
            let Some(md) = d.feature_mut(id).and_then(|f| f.mesh.as_mut()).and_then(|m| m.make_mut().sdf.as_mut()) else { return };
            let s = &mut md.scene;
            let Some(cube) = s.node(n).cloned() else { return };
            let Some(parent) = s.parent_of(n) else { return };
            // after the Cube and the blocks already right after it
            let mut index = s.node(parent).and_then(|p| p.children().iter().position(|c| *c == n)).map(|i| i + 1).unwrap_or(0);
            let shown = md.marker.map(|m| nurbs_kernel::mesh::sdf_shapes(s).iter().position(|x| *x == n).map(|k| k < m).unwrap_or(false));
            for p in &parts {
                let (shape, c, mode) = extrude_block(p, depth);
                let name = crate::sdf::d_name(s, "Extrude");
                let mut spec = forme_core::NodeSpec::shape(&name, shape).mode(mode).blend(0.0);
                spec.transform = beside(&cube.transform, c);
                spec.material = cube.material;
                made.push(s.insert(parent, spec, Some(index)));
                index += 1;
            }
            if let (Some(m), Some(true)) = (md.marker, shown) {
                md.marker = Some(m + made.len());
            }
        });
        if made.len() != parts.len() {
            return;
        }
        for (p, node) in parts.iter_mut().zip(&made) {
            p.node = *node;
        }
        self.sdf_extrude = Some(SdfExtrude { id, cube: n, parts, depth });
        self.sdf_tick();
        self.mesh_gen += 1;
    }

    /// The open extrusion's depth (out an Add, in a Carve; never 0).
    pub fn set_sdf_extrude_depth(&mut self, depth: f32, live: bool) {
        let Some(mut x) = self.sdf_extrude.clone() else { return };
        let depth = if depth.abs() < 0.1 { if depth < 0.0 { -0.1 } else { 0.1 } } else { depth };
        let Some(f) = self.doc.feature(x.id) else { return };
        let Some(scene) = scene_of(f) else { return };
        let Some(cube) = scene.node(x.cube).cloned() else { return };
        let blocks: Vec<(NodeId, Shape, forme_core::Transform, forme_core::CombineMode)> = x
            .parts
            .iter()
            .map(|p| {
                let (sh, c, mode) = extrude_block(p, depth);
                (p.node, sh, beside(&cube.transform, c), mode)
            })
            .collect();
        let id = x.id;
        let apply = move |doc: &mut nurbs_kernel::Doc| {
            let Some(s) = doc.feature_mut(id).and_then(|ft| ft.mesh.as_mut()).and_then(|m| m.make_mut().sdf.as_mut()).map(|md| &mut md.scene) else { return };
            for (node, sh, t, mode) in &blocks {
                if let Some(nd) = s.node_mut(*node) {
                    nd.transform = *t;
                    nd.combine.mode = *mode;
                    if let Some(x) = nd.shape_mut() {
                        x.size = sh.size;
                    }
                }
            }
        };
        if live {
            self.begin_live("Extrude depth");
            self.live(apply);
        } else {
            self.edit("Extrude depth", apply);
        }
        x.depth = depth;
        self.sdf_extrude = Some(x);
        self.sdf_tick();
    }

    /// The open extrusion, kept while its Cube is the one picked in Face
    /// mode and its blocks are all there (an undo takes them away).
    pub fn sdf_extrude_check(&mut self) {
        let Some(x) = &self.sdf_extrude else { return };
        let ok = self.workspace == Workspace::Sdf
            && self.sel_mode == SelMode::Face
            && self.sdf_sel == Some((x.id, x.cube))
            && self.doc.feature(x.id).and_then(scene_of).map(|s| x.parts.iter().all(|p| s.node(p.node).is_some())).unwrap_or(false);
        if !ok {
            self.sdf_extrude = None;
        }
    }

    /// The extrusion's arrow: from the middle of its first block's region
    /// out along the face's axis, its tip at the depth.
    pub fn sdf_extrude_arrow(&self) -> Option<(DVec3, DVec3, Vec3)> {
        let x = self.sdf_extrude.as_ref()?;
        let p = x.parts.first()?;
        let (_, m) = self.cube_of(x.id, x.cube)?;
        let a = p.face / 2;
        let mut out = Vec3::ZERO;
        out[a] = if p.face % 2 == 0 { 1.0 } else { -1.0 };
        let mid = (p.lo + p.hi) * 0.5;
        let w = |v: Vec3| m.transform_point3(v).as_dvec3();
        let tip = mid + out * x.depth;
        // always out of the face, from the block's end (a pocket's floor)
        let axis = m.transform_vector3(out).as_dvec3().normalize_or_zero();
        Some((w(tip), crate::gizmo::push_tip(&self.view(), w(tip), axis), mid))
    }
}

fn put_shape(doc: &mut nurbs_kernel::Doc, id: FeatureId, n: NodeId, sh: Shape) {
    if let Some(s) = doc.feature_mut(id).and_then(|ft| ft.mesh.as_mut()).and_then(|m| m.make_mut().sdf.as_mut()).and_then(|md| md.scene.node_mut(n)).and_then(|x| x.shape_mut()) {
        *s = sh;
    }
}

/// The face's corners and the edges' ends in the world, for drawing.
pub fn cube_lines(sh: &Shape, m: &Mat4) -> ([[DVec3; 4]; 6], [[DVec3; 2]; 12]) {
    let pl = planes_of(sh);
    let w = |v: Vec3| m.transform_point3(v).as_dvec3();
    let faces = std::array::from_fn(|f| cage::face_corners(&pl, f).map(|c| c.map(w)).unwrap_or([DVec3::ZERO; 4]));
    let edges = std::array::from_fn(|e| cage::edge_ends(&pl, e).map(|c| c.map(w)).unwrap_or([DVec3::ZERO; 2]));
    (faces, edges)
}

/// A Cube's cage, moves and scales left as they are (for `Cage` users
/// outside this module).
pub fn cage_of(sh: &Shape) -> Cage {
    sh.cage.unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use nurbs_kernel::client::Kernel;
    use nurbs_kernel::Doc;

    fn cube() -> (AppState, FeatureId) {
        let mut st = AppState::new(Doc::default(), "t", Kernel::start(None));
        st.set_workspace(Workspace::Sdf);
        st.sdf_add(PrimKind::Box);
        let id = st.sdf_target().unwrap();
        st.sdf_tick();
        (st, id)
    }

    fn top_y(st: &AppState, id: FeatureId) -> f32 {
        crate::meshes::world_bounds(st.doc.feature(id).unwrap()).expect("meshed").1.y
    }

    /// The top face moved up from the window: the mesh grows by as much,
    /// stays a Cube, comes back with one undo; the 12 edges' lines follow.
    #[test]
    fn a_face_moved_and_undone() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Face);
        assert_eq!(st.selection, vec![id], "the SDF object stays selected in Face mode");
        st.sdf_faces = vec![2];
        let y0 = top_y(&st, id);
        assert!(st.sdf_cube_edit("Move face", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            c.moves[2] = 6.0;
            s.cage = Some(c);
        }));
        st.sdf_tick();
        let y1 = top_y(&st, id);
        assert!((y1 - y0 - 6.0).abs() < 0.6, "top {y0} → {y1}");
        let (_, _, sh, m) = st.sdf_cube().unwrap();
        let (_, edges) = cube_lines(&sh, &m);
        let high = edges.iter().flatten().map(|p| p.y as f32).fold(f32::MIN, f32::max);
        assert!((high - y1).abs() < 0.6, "the lines reach {high}, the mesh {y1}");
        // a face that would cross the one across is refused
        assert!(!st.sdf_cube_edit("Move face", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            c.moves[2] = -40.0;
            s.cage = Some(c);
        }));
        st.undo();
        st.sdf_tick();
        assert!((top_y(&st, id) - y0).abs() < 0.3, "undone");
        assert!(st.sdf_cube().unwrap().2.cage.is_none(), "back to the plain box");
    }

    /// A loop round the Cube along X, the top's +X region extruded 4 mm
    /// (a block added beside the Cube, the top there 4 higher), then made
    /// a pocket, then undone.
    #[test]
    fn a_region_between_loops_extruded() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Face);
        let (lo0, hi0) = crate::meshes::world_bounds(st.doc.feature(id).unwrap()).unwrap();
        assert!(st.sdf_cube_edit("Loop cut", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            assert!(c.cuts.add(0, 0.5));
            s.cage = Some(c);
        }));
        let (_, n, sh, _) = st.sdf_cube().unwrap();
        assert!(sh.cage.unwrap().face_parted(2), "the top is parted");
        assert!(sh.cage_planes().is_none(), "a loop alone keeps the plain box");
        st.sdf_cells = vec![cage::cell(2, 0, 1)];
        st.sdf_extrude_picked();
        let x = st.sdf_extrude.clone().expect("an extrusion open");
        assert_eq!(x.parts.len(), 1);
        st.set_sdf_extrude_depth(4.0, false);
        st.sdf_tick();
        let (lo1, hi1) = crate::meshes::world_bounds(st.doc.feature(id).unwrap()).unwrap();
        assert!((hi1.y - hi0.y - 4.0).abs() < 0.6, "top {} → {}", hi0.y, hi1.y);
        assert!((lo1.x - lo0.x).abs() < 0.3 && (hi1.x - hi0.x).abs() < 0.3, "same width");
        let f = st.doc.feature(id).unwrap();
        let scene = crate::sdf::scene_of(f).unwrap();
        let block = scene.node(x.parts[0].node).unwrap();
        let w = node_world(f, scene, x.parts[0].node);
        let c = w.transform_point3(Vec3::ZERO);
        let cube_c = node_world(f, scene, n).transform_point3(Vec3::ZERO);
        assert!(c.x > cube_c.x, "the block on the +X half");
        assert_eq!(block.combine.mode, forme_core::CombineMode::Add);
        // in: a pocket, the top back where it was
        st.set_sdf_extrude_depth(-3.0, false);
        st.sdf_tick();
        let f = st.doc.feature(id).unwrap();
        assert_eq!(crate::sdf::scene_of(f).unwrap().node(x.parts[0].node).unwrap().combine.mode, forme_core::CombineMode::Carve);
        let (_, hi2) = crate::meshes::world_bounds(f).unwrap();
        assert!((hi2.y - hi0.y).abs() < 0.4, "a pocket: the top {} as before", hi2.y);
        st.undo();
        st.undo();
        st.sdf_tick();
        let f = st.doc.feature(id).unwrap();
        assert!(crate::sdf::scene_of(f).unwrap().node(x.parts[0].node).is_none(), "undone");
        st.sdf_extrude_check();
        assert!(st.sdf_extrude.is_none());
    }

    /// The top face scaled to 50 %: its corners come in, the bottom stays.
    #[test]
    fn a_face_scaled() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Face);
        let (lo0, hi0) = crate::meshes::world_bounds(st.doc.feature(id).unwrap()).unwrap();
        assert!(st.sdf_cube_edit("Scale face", false, |s| {
            let mut c = s.cage.unwrap_or_default();
            c.scales[2] = 0.5;
            s.cage = Some(c);
        }));
        st.sdf_tick();
        let (_, _, sh, m) = st.sdf_cube().unwrap();
        let (faces, _) = cube_lines(&sh, &m);
        let w = faces[2].iter().map(|p| p.x as f32).fold(f32::MIN, f32::max) - faces[2].iter().map(|p| p.x as f32).fold(f32::MAX, f32::min);
        assert!((w - (hi0.x - lo0.x) * 0.5).abs() < 0.3, "the top's width {w}");
        let (lo1, hi1) = crate::meshes::world_bounds(st.doc.feature(id).unwrap()).unwrap();
        assert!((lo1.y - lo0.y).abs() < 0.3 && (hi1.y - hi0.y).abs() < 0.3, "same height");
        assert!((hi1.x - hi0.x).abs() < 0.4, "the bottom keeps the width");
    }

    /// One edge bevelled, another chamfered: their values, the others sharp,
    /// and the distance at the bevelled corner of the box is outside.
    #[test]
    fn an_edge_bevelled_and_one_chamfered() {
        let (mut st, id) = cube();
        st.set_sel_mode(SelMode::Edge);
        st.sdf_edges = vec![0];
        assert!(st.sdf_cube_edit("Bevel edge", false, |s| s.set_edge(0, 3.0)));
        let e = cage::edge_between(0, 4).unwrap();
        assert!(st.sdf_cube_edit("Chamfer edge", false, |s| s.set_edge(e, -2.0)));
        st.sdf_tick();
        let (_, _, sh, _) = st.sdf_cube().unwrap();
        let r: Vec<f32> = (0..12).map(|k| sh.edge_radius(k)).collect();
        assert_eq!(r[0], 3.0);
        assert_eq!(r[e], -2.0);
        assert_eq!(r.iter().filter(|v| **v == 0.0).count(), 10, "{r:?}");
        let f = st.doc.feature(id).unwrap();
        let model = crate::sdf::model_of(f).unwrap();
        let prog = forme_core::compile(&model.built_scene());
        let n = crate::sdf::shapes(&model.scene)[0];
        let nd = model.scene.node(n).unwrap();
        let s = sh.size;
        // the top / front edge's sharp corner point is cut off
        let at = nd.transform.pos + nd.transform.rot * Vec3::new(0.0, s.y, s.z);
        assert!(prog.dist(at) > 0.5, "bevelled: {}", prog.dist(at));
        // the top / back one is not
        let at = nd.transform.pos + nd.transform.rot * Vec3::new(0.0, s.y, -s.z);
        assert!(prog.dist(at).abs() < 0.05, "sharp: {}", prog.dist(at));
    }
}
