//! The dynamic history of an object's component edits (Romain, 5 Dec.:
//! "Re-Active l'historique dynamique pour Poly comme on avait fait pour
//! NURBS"): an inset, an extrusion, a cut, a move… made after a boolean or
//! a bevel no longer applies them into the mesh; it is a step of its own
//! that names what it acts on by the faces round it, so the boolean's tool
//! moved or the bevel resized makes it again on what they give (Maya's
//! construction history, NURBS tab's operations).
//!
//! What a step names: a face by its id (and where it was, to tell apart the
//! pieces of one face); an edge by its two faces' ids and its ends; a point
//! by the ids of the faces round it and where it was. Each step's new faces
//! take their ids from a band of their own (`band`), so a step before it
//! that makes more or fewer faces does not change the ids it gives.

use crate::mesh::{ekey, Mesh, Topo};
use crate::{HashMap, HashSet};
use glam::{DMat3, DQuat, DVec3};
use serde::{Deserialize, Serialize};

/// Ids per step: a step's new faces start at `key << BAND`.
pub const BAND: u32 = 20;
/// An edge's side with no face (an open border).
pub const BORDER: u32 = u32::MAX;

/// Where step `key`'s new face ids start (0: no band, files of before).
pub fn band(key: u32) -> u32 {
    if key == 0 || key >= (1 << (32 - BAND)) {
        0
    } else {
        key << BAND
    }
}

/// A point: the ids of the faces round it (sorted, once each) and where it
/// was when named.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct VRef {
    pub faces: Vec<u32>,
    pub at: [f64; 3],
}

/// An edge: its two faces' ids (`b` = `BORDER` on an open border) and its
/// ends when named (the first is the way it runs from).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ERef {
    pub a: u32,
    pub b: u32,
    pub ends: [[f64; 3]; 2],
}

/// A face: its id, its middle when named; `all`: it was the only face of
/// that id then (a later cut that parts it names every piece).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct FRef {
    pub id: u32,
    pub at: [f64; 3],
    #[serde(default)]
    pub all: bool,
}

/// A Multi-Cut's click: on a point, or along an edge (from its first end).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub enum CutPt {
    Vertex(VRef),
    Edge(ERef, f64),
}

/// A component edit.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub enum EditOp {
    /// Points moved (the gizmo on components; Maya's tweaks).
    Move { pts: Vec<(VRef, [f64; 3])> },
    Inset { faces: Vec<FRef>, t: f64 },
    /// `plain`: the points moved with walls along the border (the gizmo's
    /// extrusion, made at 0 then moved), else through a boolean on a
    /// closed part.
    /// `offset`: Maya's Extrude Offset, the top made smaller by that much
    /// (mm, its border moved in along it; the walls lean in).
    Extrude {
        faces: Vec<FRef>,
        d: f64,
        #[serde(default)]
        plain: bool,
        #[serde(default, skip_serializing_if = "is_zero")]
        offset: f64,
    },
    ExtrudeEdges { edges: Vec<ERef>, d: f64 },
    Connect { edges: Vec<ERef>, verts: Vec<VRef>, only: Option<Vec<FRef>>, segs: usize, slide: f64 },
    Bridge { faces: Vec<FRef>, edges: Vec<ERef>, div: usize },
    /// Points within `tol` made one (`verts`), or each piece (`pieces`).
    Merge { verts: Vec<VRef>, pieces: Vec<Vec<VRef>>, tol: f64 },
    /// Target Weld: each first point onto the second.
    Weld { pairs: Vec<(VRef, VRef)> },
    DeleteFaces { faces: Vec<FRef> },
    DeleteEdges { edges: Vec<ERef> },
    DeleteVerts { verts: Vec<VRef> },
    FillHole { only: Option<Vec<ERef>> },
    /// Across the plane through `p` square to `n`.
    Mirror { p: [f64; 3], n: [f64; 3] },
    LoopCut { edge: ERef, t: f64 },
    Cut { pts: Vec<CutPt> },
    /// Maya's Slide: each point towards `plus` (t > 0) or `minus` (t < 0)
    /// by that share of the way (t in [-1, 1]).
    Slide { rails: Vec<SlideRef>, t: f64 },
    /// Blender's Solidify: the whole surface given a thickness `t`, its
    /// faces where `offset` says (−1 behind them, 1 in front).
    Solidify { t: f64, offset: f64 },
    /// Maya's Circularize: each loop of points on a circle (`scale` times
    /// their mean distance), the points inside following.
    Circularize { loops: Vec<Vec<VRef>>, inner: Vec<VRef>, scale: f64 },
    /// Blender's Array: copies of what the steps before it made.
    Array(crate::tools::Array),
}

/// A point's rails for Slide.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct SlideRef {
    pub v: VRef,
    pub plus: Option<VRef>,
    pub minus: Option<VRef>,
}

impl EditOp {
    pub fn name(&self) -> &'static str {
        match self {
            EditOp::Move { .. } => "Move",
            EditOp::Inset { .. } => "Inset",
            EditOp::Extrude { .. } => "Extrude",
            EditOp::ExtrudeEdges { .. } => "Extrude edges",
            EditOp::Connect { .. } => "Connect",
            EditOp::Bridge { .. } => "Bridge",
            EditOp::Merge { .. } => "Merge",
            EditOp::Weld { .. } => "Target Weld",
            EditOp::DeleteFaces { .. } => "Delete faces",
            EditOp::DeleteEdges { .. } => "Delete edges",
            EditOp::DeleteVerts { .. } => "Delete vertices",
            EditOp::FillHole { .. } => "Fill hole",
            EditOp::Mirror { .. } => "Mirror",
            EditOp::LoopCut { .. } => "Edge loop",
            EditOp::Cut { .. } => "Multi-Cut",
            EditOp::Slide { .. } => "Slide",
            EditOp::Solidify { .. } => "Solidify",
            EditOp::Circularize { .. } => "Circularize",
            EditOp::Array(_) => "Array",
        }
    }

    /// Every place it holds moved by `f` and every way by `lin` (the
    /// object moved, turned or scaled as a whole: its steps go with it).
    pub fn transform(&mut self, f: &dyn Fn(DVec3) -> DVec3, lin: DMat3) {
        let p = |a: &mut [f64; 3]| *a = f(DVec3::from_array(*a)).to_array();
        let v = |r: &mut VRef| p(&mut r.at);
        let e = |r: &mut ERef| {
            p(&mut r.ends[0]);
            p(&mut r.ends[1]);
        };
        let fr = |r: &mut FRef| p(&mut r.at);
        match self {
            EditOp::Move { pts } => {
                for (r, d) in pts {
                    v(r);
                    *d = (lin * DVec3::from_array(*d)).to_array();
                }
            }
            EditOp::Inset { faces, .. } | EditOp::Extrude { faces, .. } | EditOp::DeleteFaces { faces } => faces.iter_mut().for_each(fr),
            EditOp::ExtrudeEdges { edges, .. } | EditOp::DeleteEdges { edges } => edges.iter_mut().for_each(e),
            EditOp::Connect { edges, verts, only, .. } => {
                edges.iter_mut().for_each(e);
                verts.iter_mut().for_each(v);
                if let Some(o) = only {
                    o.iter_mut().for_each(fr);
                }
            }
            EditOp::Bridge { faces, edges, .. } => {
                faces.iter_mut().for_each(fr);
                edges.iter_mut().for_each(e);
            }
            EditOp::Merge { verts, pieces, .. } => {
                verts.iter_mut().for_each(v);
                pieces.iter_mut().flatten().for_each(v);
            }
            EditOp::Weld { pairs } => {
                for (a, b) in pairs {
                    v(a);
                    v(b);
                }
            }
            EditOp::DeleteVerts { verts } => verts.iter_mut().for_each(v),
            EditOp::FillHole { only } => {
                if let Some(o) = only {
                    o.iter_mut().for_each(e);
                }
            }
            EditOp::Mirror { p: pt, n } => {
                // a plane: its point moved, its normal as a normal (the
                // inverse transpose; for a turn and an even scale, the same)
                let nn = lin.inverse().transpose() * DVec3::from_array(*n);
                *n = nn.normalize_or(DVec3::from_array(*n)).to_array();
                p(pt);
            }
            EditOp::LoopCut { edge, .. } => e(edge),
            EditOp::Cut { pts } => {
                for c in pts {
                    match c {
                        CutPt::Vertex(r) => v(r),
                        CutPt::Edge(r, _) => e(r),
                    }
                }
            }
            EditOp::Slide { rails, .. } => {
                for r in rails {
                    v(&mut r.v);
                    r.plus.iter_mut().for_each(v);
                    r.minus.iter_mut().for_each(v);
                }
            }
            EditOp::Solidify { .. } => {}
            EditOp::Circularize { loops, inner, .. } => {
                loops.iter_mut().flatten().for_each(v);
                inner.iter_mut().for_each(v);
            }
            EditOp::Array(a) => {
                let ax = lin * DVec3::from_array(a.axis);
                let k = ax.length();
                if k > 1e-12 {
                    a.axis = (ax / k).to_array();
                    a.gap *= k;
                }
                p(&mut a.centre);
            }
        }
    }

    /// Its points, edges and faces named, each given to `f` (the app takes
    /// what was named on an Array's copy back onto its source).
    pub fn refs_mut(&mut self, v: &mut dyn FnMut(&mut VRef), e: &mut dyn FnMut(&mut ERef), fr: &mut dyn FnMut(&mut FRef)) {
        match self {
            EditOp::Move { pts } => pts.iter_mut().for_each(|(r, _)| v(r)),
            EditOp::Inset { faces, .. } | EditOp::Extrude { faces, .. } | EditOp::DeleteFaces { faces } => faces.iter_mut().for_each(fr),
            EditOp::ExtrudeEdges { edges, .. } | EditOp::DeleteEdges { edges } => edges.iter_mut().for_each(e),
            EditOp::Connect { edges, verts, only, .. } => {
                edges.iter_mut().for_each(&mut *e);
                verts.iter_mut().for_each(&mut *v);
                if let Some(o) = only {
                    o.iter_mut().for_each(fr);
                }
            }
            EditOp::Bridge { faces, edges, .. } => {
                faces.iter_mut().for_each(fr);
                edges.iter_mut().for_each(e);
            }
            EditOp::Merge { verts, pieces, .. } => {
                verts.iter_mut().for_each(&mut *v);
                pieces.iter_mut().flatten().for_each(v);
            }
            EditOp::Weld { pairs } => {
                for (a, b) in pairs {
                    v(a);
                    v(b);
                }
            }
            EditOp::DeleteVerts { verts } => verts.iter_mut().for_each(v),
            EditOp::FillHole { only } => {
                if let Some(o) = only {
                    o.iter_mut().for_each(e);
                }
            }
            EditOp::LoopCut { edge, .. } => e(edge),
            EditOp::Cut { pts } => {
                for c in pts {
                    match c {
                        CutPt::Vertex(r) => v(r),
                        CutPt::Edge(r, _) => e(r),
                    }
                }
            }
            EditOp::Slide { rails, .. } => {
                for r in rails {
                    v(&mut r.v);
                    r.plus.iter_mut().for_each(&mut *v);
                    r.minus.iter_mut().for_each(&mut *v);
                }
            }
            EditOp::Circularize { loops, inner, .. } => {
                loops.iter_mut().flatten().for_each(&mut *v);
                inner.iter_mut().for_each(v);
            }
            EditOp::Mirror { .. } | EditOp::Solidify { .. } | EditOp::Array(_) => {}
        }
    }

    /// Whether it acts on components it names (else on the whole object:
    /// a Mirror, a Solidify, an Array, a Fill Hole of every border).
    pub fn names_components(&self) -> bool {
        !matches!(self, EditOp::Mirror { .. } | EditOp::Solidify { .. } | EditOp::Array(_) | EditOp::FillHole { only: None })
    }
}

/// A step of the object's history: a component edit, made after the
/// object's first `at.0` booleans and `at.1` bevels (the history's order).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct EditMod {
    pub key: u32,
    pub op: EditOp,
    #[serde(default = "yes")]
    pub on: bool,
    pub at: (usize, usize),
}

fn yes() -> bool {
    true
}

/// What a step made (in the mesh it gave), for the app to pick after it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Made {
    /// Faces by id (an inset's inner faces, an extrusion's tops…).
    pub faces: Vec<u32>,
    /// Edges as point pairs (a cut's, a connect's, an extruded edge's).
    pub edges: Vec<(u32, u32)>,
    /// Points (merged, welded; a cut's clicks in order).
    pub verts: Vec<u32>,
    /// An inset's width made, a bevel-like clamp.
    pub width: Option<f64>,
    pub clamped: bool,
    /// A Multi-Cut: its chain's first point, and whether it closed on it.
    pub first: Option<u32>,
    pub closed: bool,
    /// A click that started a new chain (not on one face with the one
    /// before).
    pub restarted: bool,
    /// Refs that were not found (a step made on what is left).
    pub missing: usize,
    /// The part was closed before and is open after (a merge, a weld).
    pub opened: bool,
    /// An Array's copies (their moves, the source's faces).
    pub array: Option<crate::tools::ArrayMade>,
}

// ---- naming ------------------------------------------------------------

/// Each point's faces (their ids, sorted, once each).
pub fn vert_faces(m: &Mesh) -> Vec<Vec<u32>> {
    let mut out: Vec<Vec<u32>> = vec![Vec::new(); m.pos.len()];
    for f in &m.faces {
        for v in f.corners() {
            if let Some(s) = out.get_mut(v as usize) {
                s.push(f.id);
            }
        }
    }
    for s in &mut out {
        s.sort_unstable();
        s.dedup();
    }
    out
}

pub fn vref(m: &Mesh, vf: &[Vec<u32>], v: u32) -> VRef {
    VRef { faces: vf.get(v as usize).cloned().unwrap_or_default(), at: m.pos.get(v as usize).copied().unwrap_or_default().to_array() }
}

pub fn eref(m: &Mesh, t: &Topo, a: u32, b: u32) -> ERef {
    let side = |x: u32, y: u32| t.half.get(&(x, y)).map(|c| m.faces[c.face as usize].id).unwrap_or(BORDER);
    let (fa, fb) = (side(a, b), side(b, a));
    let (fa, fb) = if fa <= fb { (fa, fb) } else { (fb, fa) };
    ERef { a: fa, b: fb, ends: [m.pos[a as usize].to_array(), m.pos[b as usize].to_array()] }
}

/// The faces given (by index) named: one per face, `all` when its id is
/// on no other face.
pub fn frefs(m: &Mesh, faces: &[usize]) -> Vec<FRef> {
    let mut count: HashMap<u32, usize> = HashMap::default();
    for f in &m.faces {
        *count.entry(f.id).or_default() += 1;
    }
    faces.iter().map(|&f| FRef { id: m.faces[f].id, at: m.face_centre(f).to_array(), all: count.get(&m.faces[f].id).copied().unwrap_or(0) <= 1 }).collect()
}

/// Faces given by their ids named (every face of each id).
pub fn frefs_of_ids(m: &Mesh, ids: &[u32]) -> Vec<FRef> {
    frefs(m, &m.faces_of(ids))
}

pub fn erefs(m: &Mesh, edges: &[(u32, u32)]) -> Vec<ERef> {
    let t = m.topo();
    edges.iter().filter(|&&(a, b)| (a as usize) < m.pos.len() && (b as usize) < m.pos.len()).map(|&(a, b)| eref(m, &t, a, b)).collect()
}

pub fn vrefs(m: &Mesh, verts: &[u32]) -> Vec<VRef> {
    let vf = vert_faces(m);
    verts.iter().filter(|&&v| (v as usize) < m.pos.len()).map(|&v| vref(m, &vf, v)).collect()
}

// ---- finding again -----------------------------------------------------

/// Finds what a step names on the mesh it is made on.
pub struct Finder<'a> {
    m: &'a Mesh,
    vf: Option<Vec<Vec<u32>>>,
    topo: Option<Topo>,
    by_id: Option<HashMap<u32, Vec<usize>>>,
}

impl<'a> Finder<'a> {
    pub fn new(m: &'a Mesh) -> Finder<'a> {
        Finder { m, vf: None, topo: None, by_id: None }
    }

    fn ensure_ids(&mut self) {
        if self.by_id.is_none() {
            let mut h: HashMap<u32, Vec<usize>> = HashMap::default();
            for (i, f) in self.m.faces.iter().enumerate() {
                h.entry(f.id).or_default().push(i);
            }
            self.by_id = Some(h);
        }
    }

    /// A face: every piece of its id when it was alone, else the piece
    /// whose middle is nearest where it was.
    pub fn face(&mut self, r: &FRef) -> Vec<usize> {
        let m = self.m;
        self.ensure_ids();
        let Some(fs) = self.by_id.as_ref().unwrap().get(&r.id).cloned() else { return vec![] };
        if r.all || fs.len() <= 1 {
            return fs;
        }
        let at = DVec3::from_array(r.at);
        fs.into_iter().min_by(|&a, &b| (m.face_centre(a) - at).length().total_cmp(&(m.face_centre(b) - at).length())).into_iter().collect()
    }

    pub fn faces(&mut self, rs: &[FRef]) -> (Vec<usize>, usize) {
        let mut out: Vec<usize> = Vec::new();
        let mut miss = 0;
        for r in rs {
            let fs = self.face(r);
            if fs.is_empty() {
                miss += 1;
            }
            for f in fs {
                if !out.contains(&f) {
                    out.push(f);
                }
            }
        }
        (out, miss)
    }

    /// A point: one with the same faces round it, the nearest where it
    /// was; else one sharing the most of them (two at least), nearest.
    pub fn vert(&mut self, r: &VRef) -> Option<u32> {
        if self.vf.is_none() {
            self.vf = Some(vert_faces(self.m));
        }
        self.ensure_ids();
        let m = self.m;
        let by = self.by_id.as_ref().unwrap();
        let ids: HashSet<u32> = r.faces.iter().copied().collect();
        let mut cand: Vec<u32> = Vec::new();
        for id in &r.faces {
            for &f in by.get(id).map(|v| v.as_slice()).unwrap_or(&[]) {
                cand.extend(m.faces[f].corners());
            }
        }
        cand.sort_unstable();
        cand.dedup();
        let vf = self.vf.as_ref().unwrap();
        let at = DVec3::from_array(r.at);
        let need = r.faces.len().min(2);
        let mut best: Option<(usize, f64, u32)> = None;
        for v in cand {
            let s = &vf[v as usize];
            let shared = s.iter().filter(|x| ids.contains(x)).count();
            if shared < need {
                continue;
            }
            let miss = (s.len() - shared) + (ids.len() - shared);
            let d = (m.pos[v as usize] - at).length();
            if best.map(|(bm, bd, _)| (miss, d) < (bm, bd)).unwrap_or(true) {
                best = Some((miss, d, v));
            }
        }
        best.map(|b| b.2)
    }

    pub fn verts(&mut self, rs: &[VRef]) -> (Vec<u32>, usize) {
        let mut out = Vec::new();
        let mut miss = 0;
        for r in rs {
            match self.vert(r) {
                Some(v) => {
                    if !out.contains(&v) {
                        out.push(v)
                    }
                }
                None => miss += 1,
            }
        }
        (out, miss)
    }

    /// An edge, run the way it was named: one between faces of its two
    /// ids, the nearest where it was; else one with a face of either id
    /// near it (half its length).
    pub fn edge(&mut self, r: &ERef) -> Option<(u32, u32)> {
        let m = self.m;
        let (e0, e1) = (DVec3::from_array(r.ends[0]), DVec3::from_array(r.ends[1]));
        let mid = (e0 + e1) * 0.5;
        let len = (e1 - e0).length();
        self.ensure_ids();
        if self.topo.is_none() {
            self.topo = Some(m.topo());
        }
        let by = self.by_id.as_ref().unwrap();
        let t = self.topo.as_ref().unwrap();
        let id_of = |x: u32, y: u32| t.half.get(&(x, y)).map(|c| m.faces[c.face as usize].id).unwrap_or(BORDER);
        let mut exact: Option<(f64, u32, u32)> = None;
        let mut near: Option<(f64, u32, u32)> = None;
        for id in [r.a, r.b] {
            if id == BORDER {
                continue;
            }
            for &f in by.get(&id).map(|v| v.as_slice()).unwrap_or(&[]) {
                for l in &m.faces[f].loops {
                    for i in 0..l.len() {
                        let (x, y) = (l[i], l[(i + 1) % l.len()]);
                        let (p, q) = (m.pos[x as usize], m.pos[y as usize]);
                        let d = ((p + q) * 0.5 - mid).length() + ((q - p).length() - len).abs() * 0.25;
                        let (s, u) = (id_of(x, y), id_of(y, x));
                        let (s, u) = if s <= u { (s, u) } else { (u, s) };
                        if (s, u) == (r.a, r.b) {
                            if exact.map(|b| d < b.0).unwrap_or(true) {
                                exact = Some((d, x, y));
                            }
                        } else if d <= 0.5 * len.max(1e-9) && near.map(|b| d < b.0).unwrap_or(true) {
                            near = Some((d, x, y));
                        }
                    }
                }
            }
        }
        let (_, x, y) = exact.or(near)?;
        let (p, q) = (m.pos[x as usize], m.pos[y as usize]);
        Some(if (p - e0).length() + (q - e1).length() <= (p - e1).length() + (q - e0).length() { (x, y) } else { (y, x) })
    }

    pub fn edges(&mut self, rs: &[ERef]) -> (Vec<(u32, u32)>, usize) {
        let mut out: Vec<(u32, u32)> = Vec::new();
        let mut miss = 0;
        for r in rs {
            match self.edge(r) {
                Some(e) => {
                    if !out.iter().any(|&x| ekey(x.0, x.1) == ekey(e.0, e.1)) {
                        out.push(e)
                    }
                }
                None => miss += 1,
            }
        }
        (out, miss)
    }
}

// ---- making ------------------------------------------------------------

/// The point nearest `p` (after a compaction, a point kept found again).
fn nearest(m: &Mesh, p: DVec3) -> Option<u32> {
    (0..m.pos.len() as u32).min_by(|&a, &b| (m.pos[a as usize] - p).length().total_cmp(&(m.pos[b as usize] - p).length()))
}

fn gone(what: &str) -> String {
    format!("its {what} are gone")
}

/// The step made on `m` (its new faces' ids already set past the band).
pub fn apply(m: &mut Mesh, op: &EditOp) -> Result<Made, String> {
    let mut made = Made::default();
    match op {
        EditOp::Move { pts } => {
            let mut fd = Finder::new(m);
            let mut moves: Vec<(u32, DVec3)> = Vec::new();
            for (r, d) in pts {
                match fd.vert(r) {
                    Some(v) => moves.push((v, DVec3::from_array(*d))),
                    None => made.missing += 1,
                }
            }
            if moves.is_empty() && !pts.is_empty() {
                return Err(gone("points"));
            }
            for (v, d) in moves {
                m.pos[v as usize] += d;
            }
        }
        EditOp::Inset { faces, t } => {
            let (fs, miss) = Finder::new(m).faces(faces);
            if fs.is_empty() {
                return Err(gone("faces"));
            }
            let r = crate::ops::inset(m, &fs, *t);
            *m = r.mesh;
            made.faces = r.inner;
            made.width = Some(r.width);
            made.clamped = r.clamped;
            made.missing = miss;
        }
        EditOp::Extrude { faces, d, plain, offset } => {
            let (fs, miss) = Finder::new(m).faces(faces);
            if fs.is_empty() {
                return Err(gone("faces"));
            }
            let r = if *plain { crate::ops::extrude_plain(m, &fs, *d) } else { crate::ops::extrude(m, &fs, *d) };
            *m = r.mesh;
            if *offset > 0.0 {
                let tops: Vec<usize> = r.tops.iter().filter_map(|id| m.faces.iter().position(|f| f.id == *id)).collect();
                let w = crate::ops::offset_region(m, &tops, *offset);
                made.width = Some(w);
                made.clamped = w < *offset - 1e-9;
            }
            made.faces = r.tops;
            made.missing = miss;
        }
        EditOp::ExtrudeEdges { edges, d } => {
            let (es, miss) = Finder::new(m).edges(edges);
            if es.is_empty() {
                return Err(gone("edges"));
            }
            let r = crate::maya::extrude_edges(m, &es, *d)?;
            *m = r.mesh;
            made.edges = r.edges;
            made.verts = r.verts;
            made.faces = r.faces;
            made.missing = miss;
        }
        EditOp::Connect { edges, verts, only, segs, slide } => {
            let mut fd = Finder::new(m);
            let (es, me) = fd.edges(edges);
            let (vs, mv) = fd.verts(verts);
            let only: Option<HashSet<u32>> = only.as_ref().map(|o| o.iter().map(|r| r.id).collect());
            made.missing = me + mv;
            if !edges.is_empty() {
                if es.is_empty() {
                    return Err(gone("edges"));
                }
                made.edges = crate::maya::connect_edges(m, &es, *segs, *slide, only.as_ref())?.edges;
            } else {
                made.edges = crate::maya::connect_verts(m, &vs);
                if made.edges.is_empty() {
                    return Err("no two of its points share a face (neighbours along an edge are already joined)".into());
                }
            }
        }
        EditOp::Bridge { faces, edges, div } => {
            if !faces.is_empty() {
                let (fs, miss) = Finder::new(m).faces(faces);
                if fs.len() < 2 {
                    return Err(gone("faces"));
                }
                made.faces = crate::maya::bridge_regions(m, &fs, *div)?;
                made.missing = miss;
            } else {
                let (es, miss) = Finder::new(m).edges(edges);
                if es.is_empty() {
                    return Err(gone("edges"));
                }
                made.faces = crate::maya::bridge_edges(m, &es, *div)?;
                made.missing = miss;
            }
        }
        EditOp::Merge { verts, pieces, tol } => {
            let closed = crate::mesh::check(m).closed();
            let mut fd = Finder::new(m);
            let groups: Vec<Vec<u32>> = if pieces.is_empty() {
                let (vs, miss) = fd.verts(verts);
                made.missing = miss;
                crate::maya::clusters(m, &vs, *tol)
            } else {
                pieces
                    .iter()
                    .map(|p| {
                        let (vs, miss) = fd.verts(p);
                        made.missing += miss;
                        vs
                    })
                    .filter(|g| g.len() > 1)
                    .collect()
            };
            let kept = crate::maya::merge_groups(m, &groups);
            let at: Vec<DVec3> = kept.iter().map(|&k| m.pos[k as usize]).collect();
            m.compact();
            made.verts = at.iter().filter_map(|p| nearest(m, *p)).collect();
            made.opened = closed && !crate::mesh::check(m).closed();
        }
        EditOp::Weld { pairs } => {
            let closed = crate::mesh::check(m).closed();
            let mut fd = Finder::new(m);
            let mut ps = Vec::new();
            for (a, b) in pairs {
                match (fd.vert(a), fd.vert(b)) {
                    (Some(x), Some(y)) if x != y => ps.push((x, y)),
                    _ => made.missing += 1,
                }
            }
            if ps.is_empty() {
                return Err(gone("points"));
            }
            let kept = crate::maya::target_weld(m, &ps);
            let at: Vec<DVec3> = kept.iter().map(|&k| m.pos[k as usize]).collect();
            m.compact();
            made.verts = at.iter().filter_map(|p| nearest(m, *p)).collect();
            made.opened = closed && !crate::mesh::check(m).closed();
        }
        EditOp::DeleteFaces { faces } => {
            let (fs, miss) = Finder::new(m).faces(faces);
            if fs.is_empty() {
                return Err(gone("faces"));
            }
            let drop: HashSet<usize> = fs.into_iter().collect();
            let mut i = 0;
            m.faces.retain(|_| {
                let k = !drop.contains(&i);
                i += 1;
                k
            });
            m.compact();
            made.missing = miss;
        }
        EditOp::DeleteEdges { edges } => {
            let (es, miss) = Finder::new(m).edges(edges);
            if es.is_empty() {
                return Err(gone("edges"));
            }
            crate::edit::dissolve_edges(m, &es);
            m.compact();
            made.missing = miss;
        }
        EditOp::DeleteVerts { verts } => {
            let (vs, miss) = Finder::new(m).verts(verts);
            if vs.is_empty() {
                return Err(gone("points"));
            }
            crate::edit::dissolve_verts(m, &vs);
            m.compact();
            made.missing = miss;
        }
        EditOp::FillHole { only } => {
            let es = match only {
                Some(o) => {
                    let (es, miss) = Finder::new(m).edges(o);
                    made.missing = miss;
                    Some(es)
                }
                None => None,
            };
            let only = es.as_deref().filter(|e| !e.is_empty() && !crate::edit::borders(m, Some(e)).is_empty());
            made.faces = crate::edit::fill_holes(m, only);
            if made.faces.is_empty() {
                return Err("no open border left to fill".into());
            }
        }
        EditOp::Mirror { p, n } => {
            *m = mirror_plane(m, DVec3::from_array(*p), DVec3::from_array(*n))?;
        }
        EditOp::LoopCut { edge, t } => {
            let Some((a, b)) = Finder::new(m).edge(edge) else { return Err(gone("edge")) };
            made.edges = crate::ops::loop_cut(m, (a, b), *t);
        }
        EditOp::Cut { pts } => cut(m, pts, &mut made)?,
        EditOp::Slide { rails, t } => {
            let mut fd = Finder::new(m);
            let mut rs = Vec::new();
            for r in rails {
                match fd.vert(&r.v) {
                    Some(x) => rs.push(crate::tools::Rail { v: x, plus: r.plus.as_ref().and_then(|p| fd.vert(p)), minus: r.minus.as_ref().and_then(|p| fd.vert(p)) }),
                    None => made.missing += 1,
                }
            }
            if rs.is_empty() {
                return Err(gone("points"));
            }
            crate::tools::slide(m, &rs, *t);
            made.verts = rs.iter().map(|r| r.v).collect();
            let on: HashSet<u32> = made.verts.iter().copied().collect();
            made.edges = m.edges().into_iter().filter(|(a, b)| on.contains(a) && on.contains(b)).collect();
        }
        EditOp::Solidify { t, offset } => {
            let r = crate::tools::solidify(m, *t, *offset)?;
            made.faces = r.inner.into_iter().chain(r.rims).collect();
        }
        EditOp::Circularize { loops, inner, scale } => {
            let mut fd = Finder::new(m);
            let mut ls = Vec::new();
            for l in loops {
                let (vs, miss) = fd.verts(l);
                made.missing += miss;
                if vs.len() >= 3 {
                    ls.push(vs);
                }
            }
            if ls.is_empty() {
                return Err(gone("points"));
            }
            let (ins, _) = fd.verts(inner);
            crate::tools::circularize(m, &ls, &ins, *scale)?;
            made.verts = ls.into_iter().flatten().collect();
        }
        EditOp::Array(a) => {
            made.array = Some(crate::tools::array(m, a)?);
        }
    }
    Ok(made)
}

/// The Multi-Cut's clicks made one after another, as the tool does: the
/// first a point, each next one joined to the one before across the face
/// they share (else a new start); back on the chain's first point, it
/// closes.
fn cut(m: &mut Mesh, pts: &[CutPt], made: &mut Made) -> Result<(), String> {
    let mut prev: Option<u32> = None;
    let mut first: Option<u32> = None;
    for c in pts {
        let at = {
            let mut fd = Finder::new(m);
            match c {
                CutPt::Vertex(r) => fd.vert(r).map(|v| (v, v, 0.0)),
                CutPt::Edge(r, t) => fd.edge(r).map(|(a, b)| (a, b, *t)),
            }
        };
        let Some((a, b, t)) = at else {
            made.missing += 1;
            continue;
        };
        made.restarted = false;
        let v = match prev {
            None => {
                let v = crate::ops::split_edge(m, a, b, t);
                first = Some(v);
                v
            }
            Some(pv) => {
                let mut x = m.clone();
                match crate::ops::cut_between(&mut x, (pv, pv, 0.0), (a, b, t)) {
                    Some((_, vb)) => {
                        *m = x;
                        made.edges.push((pv, vb));
                        made.closed = first == Some(vb);
                        vb
                    }
                    None => {
                        let vb = crate::ops::split_edge(m, a, b, t);
                        if vb != pv && !m.edges().contains(&ekey(pv, vb)) {
                            first = Some(vb);
                            made.restarted = true;
                        }
                        vb
                    }
                }
            }
        };
        made.verts.push(v);
        prev = Some(v);
    }
    if made.verts.is_empty() && !pts.is_empty() {
        return Err(gone("points"));
    }
    made.first = first;
    Ok(())
}

/// Mirror across any plane: an axis plane as it is (`edit::mirror`), else
/// the part turned so the plane is square to X, mirrored, turned back.
pub fn mirror_plane(m: &Mesh, p: DVec3, n: DVec3) -> Result<Mesh, String> {
    let n = n.normalize_or(DVec3::X);
    for a in 0..3 {
        if n[a].abs() > 1.0 - 1e-9 {
            return crate::edit::mirror(m, a, p[a]);
        }
    }
    let q = DQuat::from_rotation_arc(n, DVec3::X);
    let mut x = m.clone();
    for v in &mut x.pos {
        *v = q * (*v - p);
    }
    let mut r = crate::edit::mirror(&x, 0, 0.0)?;
    let back = q.inverse();
    for v in &mut r.pos {
        *v = back * *v + p;
    }
    Ok(r)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mesh::{check, cube};

    #[test]
    fn refs_found_again_after_a_change_before() {
        let mut m = cube(20.0, 20.0, 20.0);
        let top = (0..m.faces.len()).find(|&f| m.face_normal(f).y > 0.9).unwrap();
        let corner = m.faces[top].loops[0][0];
        let vr = vrefs(&m, &[corner]).remove(0);
        let (a, b) = (m.faces[top].loops[0][0], m.faces[top].loops[0][1]);
        let er = erefs(&m, &[(a, b)]).remove(0);
        let fr = frefs(&m, &[top]).remove(0);
        // the mesh made again with its points renumbered: found the same
        let mut x = m.clone();
        x.pos.reverse();
        let n = x.pos.len() as u32;
        for f in &mut x.faces {
            for l in &mut f.loops {
                for v in l.iter_mut() {
                    *v = n - 1 - *v;
                }
            }
        }
        let mut fd = Finder::new(&x);
        assert_eq!(fd.vert(&vr), Some(n - 1 - corner));
        assert_eq!(fd.edge(&er), Some((n - 1 - a, n - 1 - b)));
        assert_eq!(fd.face(&fr), vec![top]);
        m.next_id = band(3);
        let made = apply(&mut m, &EditOp::Inset { faces: vec![fr], t: 2.0 }).unwrap();
        assert_eq!(made.faces.len(), 1);
        assert!(m.faces.iter().filter(|f| f.id >= band(3)).count() == 4);
        assert!(check(&m).closed());
    }

    #[test]
    fn a_mirror_on_a_slanted_plane() {
        let mut m = cube(10.0, 10.0, 10.0);
        m.translate(DVec3::new(20.0, 0.0, 0.0));
        let r = mirror_plane(&m, DVec3::ZERO, DVec3::new(1.0, 0.0, 1.0)).unwrap();
        assert!(check(&r).closed());
        assert!((r.volume() - 2000.0).abs() < 1e-6, "{}", r.volume());
    }
}

fn is_zero(x: &f64) -> bool {
    *x == 0.0
}
