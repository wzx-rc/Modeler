//! Forme Poly inside the main app (Romain, 5 Dec. 2026: "mettre à jour toutes
//! les nouvelles features dev dans Forme Poly dans l'app principale et son
//! environnement poly", his choice: the document's objects). Each Forme Poly
//! object is a feature of the document (`MeshData::ngon`): the outliner,
//! Object mode in every tab, the materials, the save and the undo are the
//! main app's. The Poly tab runs Forme Poly's editor on a scene read from
//! those features (world coordinates) and writes each change back:
//!
//! - document → scene (`read`): when the features changed (an undo, a move
//!   in another tab), the scene is made again from them; the evaluation
//!   keeps the objects that did not change;
//! - scene → document (`write_back`): a change the editor marked with an
//!   undo step is one undo step of the document, the changes after it in
//!   the same gesture (a slider dragged) amend it;
//! - each object's evaluated mesh is kept in `MeshData::verts` / `faces`
//!   (in its unit box), so the other tabs draw and pick it as a Poly mesh;
//!   a boolean's tool is hidden there.

use crate::fpoly::state::{AppState as Poly, Picked};
use crate::meshes;
use crate::state::AppState;
use forme_poly::mesh::Mesh;
use forme_poly::scene::{Eval, Object, Scene};
use forme_poly::tess;
use glam::{DQuat, DVec3};
use nurbs_kernel::mesh::{MeshData, MeshKind, MeshRef, Ngon};
use nurbs_kernel::{Doc, Feature, FeatureId, Prim};
use std::collections::HashMap;

/// The host's memory of the editor.
#[derive(Default)]
pub struct Host {
    /// The document's Poly objects as last read or written.
    pub key: u64,
    /// The scene as last read or written (what the editor changed since).
    pub synced: Option<Scene>,
    /// What was picked before each undo step the editor made (by the
    /// step's place in the undo list), given back by Ctrl + Z.
    pub picked_before: HashMap<usize, Picked>,
    /// What was picked when a step was undone (by its place in the redo
    /// list), given back by Ctrl + Y.
    pub picked_after: HashMap<usize, Picked>,
    /// The app's selection as last seen (`frame`): changed since by the
    /// app (the outliner, a tab), it is given to the editor.
    pub main_sel: Vec<FeatureId>,
    /// The editor's picked objects as last seen: changed since by the
    /// editor (a click in the view), they are the app's selection.
    pub ed_sel: Vec<u32>,
}

/// The app's component mode as the editor's.
pub fn mode_of(m: crate::state::SelMode) -> crate::fpoly::state::Mode {
    use crate::fpoly::state::Mode;
    match m {
        crate::state::SelMode::Object => Mode::Object,
        crate::state::SelMode::Vertex => Mode::Vertex,
        crate::state::SelMode::Edge => Mode::Edge,
        crate::state::SelMode::Face => Mode::Face,
    }
}

pub fn is_ngon(f: &Feature) -> bool {
    f.mesh.as_ref().is_some_and(|m| m.ngon.is_some())
}

/// A boolean's tool: hidden outside the Poly tab.
pub fn is_tool(f: &Feature) -> bool {
    f.mesh.as_ref().and_then(|m| m.ngon.as_ref()).is_some_and(|n| n.tool_of.is_some())
}

fn size3(f: &Feature) -> DVec3 {
    match f.prim {
        Prim::Box { x, y, z } => DVec3::new(x, y, z),
        _ => DVec3::ONE,
    }
}

/// The document's Poly objects, to know when they changed.
pub fn key(doc: &Doc) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    for f in doc.features.iter().filter(|f| is_ngon(f)) {
        f.id.hash(&mut h);
        f.mesh.as_ref().map(|m| m.ptr()).hash(&mut h);
        f.visible.hash(&mut h);
        f.name.hash(&mut h);
        f.material.hash(&mut h);
        let s = size3(f);
        for v in [f.origin.x, f.origin.y, f.origin.z, f.rot.x, f.rot.y, f.rot.z, f.rot.w, s.x, s.y, s.z] {
            v.to_bits().hash(&mut h);
        }
    }
    h.finish()
}

/// A point of the object's frame (mm) in the world: the box's scale since
/// it was written taken in.
fn to_world(f: &Feature, n: &Ngon) -> impl Fn(DVec3) -> DVec3 {
    let s = size3(f);
    let k = DVec3::new(ratio(s.x, n.size[0]), ratio(s.y, n.size[1]), ratio(s.z, n.size[2]));
    let (o, r) = (f.origin, f.rot);
    move |p| o + r * (p * k)
}

fn ratio(now: f64, then: f64) -> f64 {
    if then.abs() < 1e-9 || now.abs() < 1e-9 {
        1.0
    } else {
        now / then
    }
}

/// The feature's object in the world.
pub fn object_of(f: &Feature) -> Option<Object> {
    let n = f.mesh.as_ref()?.ngon.as_ref()?;
    let w = to_world(f, n);
    let mut o = Object {
        id: f.id,
        name: f.name.clone(),
        base: n.base.clone(),
        bools: n.bools.clone(),
        bevels: n.bevels.clone(),
        visible: f.visible,
        tool_of: n.tool_of,
        edits: n.edits.clone(),
        next_key: n.next_key,
        marker: n.marker,
    };
    let s = size3(f);
    let k = DVec3::new(ratio(s.x, n.size[0]), ratio(s.y, n.size[1]), ratio(s.z, n.size[2]));
    let lin = glam::DMat3::from_quat(f.rot) * glam::DMat3::from_diagonal(k);
    o.transform(&w, lin);
    Some(o)
}

/// The scene of the document's Poly objects (world), in the document's order.
pub fn read(doc: &Doc) -> Scene {
    let objects: Vec<Object> = doc.features.iter().filter_map(object_of).collect();
    Scene { objects, next_obj: doc.next_id }
}

/// An object written into its feature: its points in the feature's frame
/// (its turn kept; a new one standing on the world's axes), the box fitted
/// round what it gives once evaluated, that mesh kept for the other tabs.
fn put(f: &mut Feature, o: &Object, e: Option<&Eval>) {
    let shown: &Mesh = match e {
        Some(e) if o.tool_of.is_none() => &e.mesh,
        _ => &o.base,
    };
    let rot: DQuat = f.rot;
    let inv = rot.inverse();
    let local = |p: DVec3| inv * (p - f.origin);
    // the box round the mesh shown (and the base: a tool's), in the frame
    let mut lo = DVec3::splat(f64::INFINITY);
    let mut hi = DVec3::splat(f64::NEG_INFINITY);
    for p in shown.pos.iter().chain(o.base.pos.iter()) {
        let q = local(*p);
        lo = lo.min(q);
        hi = hi.max(q);
    }
    if !lo.is_finite() {
        lo = DVec3::ZERO;
        hi = DVec3::ZERO;
    }
    let base = DVec3::new((lo.x + hi.x) * 0.5, lo.y, (lo.z + hi.z) * 0.5);
    let size = hi - lo;
    let origin = f.origin + rot * base;
    let frame = |p: DVec3| inv * (p - origin);
    // its points, steps and bevels' places in the frame
    let mut local_o = o.clone();
    local_o.transform(&frame, glam::DMat3::from_quat(inv));
    // the mesh shown, in the unit box (a flat side of no size: 1)
    let div = |v: f64| if v.abs() < 1e-9 { 1.0 } else { v };
    let unit = |p: DVec3| {
        let q = frame(p);
        [(q.x / div(size.x)) as f32, (q.y / div(size.y)) as f32, (q.z / div(size.z)) as f32]
    };
    let verts: Vec<[f32; 3]> = shown.pos.iter().map(|p| unit(*p)).collect();
    let mut faces: Vec<Vec<u32>> = Vec::with_capacity(shown.faces.len());
    for (k, face) in shown.faces.iter().enumerate() {
        if face.loops.len() == 1 && face.loops[0].len() >= 3 {
            faces.push(face.loops[0].clone());
        } else {
            // a face with holes: its triangles
            faces.extend(tess::triangulate(shown, k).into_iter().map(|t| t.to_vec()));
        }
    }
    let ngon = Ngon {
        base: local_o.base,
        bools: local_o.bools,
        bevels: local_o.bevels,
        tool_of: o.tool_of,
        size: size.to_array(),
        edits: local_o.edits,
        next_key: local_o.next_key,
        marker: local_o.marker,
    };
    let old = f.mesh.as_ref().map(|m| (m.smooth, m.angle)).unwrap_or((false, nurbs_kernel::mesh::DEFAULT_ANGLE));
    f.mesh = Some(MeshRef::new(MeshData { kind: MeshKind::Poly, verts, faces, smooth: old.0, angle: old.1, patch: None, sdf: None, ngon: Some(Box::new(ngon)) }));
    f.origin = origin;
    f.prim = Prim::Box { x: size.x, y: size.y, z: size.z };
    f.name = o.name.clone();
    f.visible = o.visible;
}

/// The scene and its evaluation written into the document: features made,
/// changed (only those that differ) or taken away.
pub fn write(doc: &mut Doc, sc: &Scene, evals: &HashMap<u32, Eval>, before: Option<&Scene>) {
    let old: HashMap<FeatureId, &Object> = before.map(|b| b.objects.iter().map(|o| (o.id, o)).collect()).unwrap_or_default();
    let keep: std::collections::HashSet<FeatureId> = sc.objects.iter().map(|o| o.id).collect();
    // gone from the scene: gone from the document
    let gone: Vec<FeatureId> = doc.features.iter().filter(|f| is_ngon(f) && !keep.contains(&f.id)).map(|f| f.id).collect();
    for id in gone {
        doc.features.retain(|f| f.id != id);
    }
    // an object whose own data and tools did not change keeps its feature
    for o in &sc.objects {
        let same = old.get(&o.id).is_some_and(|b| *b == o);
        let tools_moved = o.bools.iter().any(|b| old.get(&b.tool) != sc.get(b.tool).as_ref());
        if same && !tools_moved && doc.feature(o.id).is_some() {
            continue;
        }
        let e = evals.get(&o.id);
        match doc.features.iter_mut().find(|f| f.id == o.id) {
            Some(f) => put(f, o, e),
            None => {
                let id = doc.add_mesh(MeshKind::Poly, &[glam::Vec3::ZERO], vec![], DVec3::ZERO, DQuat::IDENTITY, &o.name);
                // the scene's id is the feature's
                if let Some(f) = doc.features.iter_mut().find(|f| f.id == id) {
                    f.id = o.id;
                    f.name = o.name.clone();
                    f.origin = DVec3::ZERO;
                    f.prim = Prim::Box { x: 1.0, y: 1.0, z: 1.0 };
                    put(f, o, e);
                }
                doc.next_id = doc.next_id.max(o.id + 1);
            }
        }
    }
    doc.next_id = doc.next_id.max(sc.next_obj);
    // the document's order: a new object after the others (add_mesh)
}

/// The old Poly meshes (the Poly tab's before 5 Dec.: polygons with no
/// holes, no booleans) made Forme Poly objects; a linked surface's Poly
/// layer stays as it is. Returns whether any was.
pub fn convert_old(doc: &mut Doc) -> bool {
    let mut any = false;
    for f in doc.features.iter_mut() {
        let Some(m) = f.mesh.as_ref() else { continue };
        if m.kind != MeshKind::Poly || m.ngon.is_some() || m.patch.is_some() {
            continue;
        }
        let pts = meshes::world_points(f);
        let mut mesh = Mesh::new();
        for p in &pts {
            mesh.add_vert(p.as_dvec3());
        }
        for face in &m.faces {
            if face.len() >= 3 {
                mesh.add_face(vec![face.clone()], 0);
            }
        }
        let o = Object {
            id: f.id,
            name: f.name.clone(),
            base: mesh,
            bools: vec![],
            bevels: vec![],
            visible: f.visible,
            tool_of: None,
            edits: vec![],
            next_key: 0,
            marker: None,
        };
        put(f, &o, None);
        any = true;
    }
    any
}

/// The editor, made the first time the Poly tab is shown.
pub fn editor(st: &mut AppState) -> &mut Poly {
    if st.fpoly.is_none() {
        let mut p = Poly::new(read(&st.doc));
        p.embedded = true;
        p.camera = st.camera;
        st.fpoly_host.synced = Some(p.scene.clone());
        st.fpoly_host.key = key(&st.doc);
        st.fpoly = Some(Box::new(p));
    }
    st.fpoly.as_mut().unwrap()
}

/// Before the editor's frame: the document's changes read into its scene.
pub fn sync_in(st: &mut AppState) {
    if convert_old(&mut st.doc) {
        st.mesh_gen += 1;
    }
    editor(st);
    let k = key(&st.doc);
    if k == st.fpoly_host.key {
        return;
    }
    let sc = read(&st.doc);
    let p = st.fpoly.as_mut().unwrap();
    // a gesture under way on objects that changed under it: dropped
    p.drag = None;
    p.cut = None;
    p.last = None;
    p.placing = None;
    p.scene = sc.clone();
    p.changed();
    p.refresh();
    st.fpoly_host.synced = Some(sc);
    st.fpoly_host.key = k;
}

/// After the editor's frame: its undo / redo asked of the document, its
/// changes written into the document.
pub fn sync_out(st: &mut AppState) {
    let Some(p) = st.fpoly.as_mut() else { return };
    if let Some(back) = p.host_undo.take() {
        let picks = p.picked();
        // an Array open stays open through Ctrl + Z / Y while its step is
        // there (its grips and window on the values undone)
        let was = p.open_array().map(|(o, k, _)| (o, k));
        if back {
            let at = st.undo.len().saturating_sub(1);
            st.undo();
            let pk = st.fpoly_host.picked_before.remove(&at);
            st.fpoly_host.picked_after.insert(st.redo.len().saturating_sub(1), picks);
            sync_in(st);
            if let (Some(pk), Some(p)) = (pk, st.fpoly.as_mut()) {
                p.put_picked(pk);
            }
        } else {
            let at = st.redo.len().saturating_sub(1);
            st.redo();
            let pk = st.fpoly_host.picked_after.remove(&at);
            st.fpoly_host.picked_before.insert(st.undo.len().saturating_sub(1), picks);
            sync_in(st);
            if let (Some(pk), Some(p)) = (pk, st.fpoly.as_mut()) {
                p.put_picked(pk);
            }
        }
        if let (Some((o, k)), Some(p)) = (was, st.fpoly.as_mut()) {
            p.reopen_array(o, k);
        }
        return;
    }
    let p = st.fpoly.as_mut().unwrap();
    // a gesture under way (a drag, a primitive following the pointer):
    // written when it ends
    if p.press.is_some() || p.drag.is_some() || p.placing.is_some() {
        return;
    }
    p.refresh();
    if st.fpoly_host.synced.as_ref() == Some(&p.scene) {
        return;
    }
    let pending = p.pending.take();
    let sc = p.scene.clone();
    let evals = std::mem::take(&mut p.evals);
    let before = st.fpoly_host.synced.take();
    match pending {
        Some((label, picked)) => {
            let at = st.undo.len();
            st.edit_quiet(&label, |d| write(d, &sc, &evals, before.as_ref()));
            st.fpoly_host.picked_before.insert(at, picked);
        }
        // a change in the same gesture as the step before (a slider)
        None => {
            write(&mut st.doc, &sc, &evals, before.as_ref());
            st.looks_rev += 1;
        }
    }
    st.mesh_gen += 1;
    if let Some(p) = st.fpoly.as_mut() {
        p.evals = evals;
    }
    st.fpoly_host.synced = Some(sc);
    st.fpoly_host.key = key(&st.doc);
}

/// Outside the Poly tab: a document whose Poly objects changed (a tool
/// moved in Object mode, an undo) gets their results made again, so what
/// the other tabs draw stays right.
pub fn refresh_results(st: &mut AppState) {
    let k = key(&st.doc);
    if k == st.fpoly_host.key {
        return;
    }
    if convert_old(&mut st.doc) {
        st.mesh_gen += 1;
    }
    if !st.doc.features.iter().any(is_ngon) {
        st.fpoly_host.key = key(&st.doc);
        return;
    }
    sync_in(st);
    let Some(p) = st.fpoly.as_mut() else { return };
    let sc = p.scene.clone();
    let evals = std::mem::take(&mut p.evals);
    // every result written again where it differs (no undo step: the
    // change that led here has its own)
    let mut doc = st.doc.clone();
    write(&mut doc, &sc, &evals, None);
    if doc != st.doc {
        st.doc = doc;
        st.mesh_gen += 1;
    }
    if let Some(p) = st.fpoly.as_mut() {
        p.evals = evals;
    }
    st.fpoly_host.synced = Some(sc);
    st.fpoly_host.key = key(&st.doc);
}

/// The Poly tab's frame: the main app's tabs on top, Forme Poly's editor
/// (its view, keys, islands) under them, on the document's objects.
/// The Poly tab's frame: the app's common frame (`crate::ui::show`: the
/// tabs, the top bar, the rail, the navigation, the outliner, the history,
/// the materials, the help, the docked operation window, the keys every
/// tab shares) with Forme Poly's own parts in it: the view's gestures and
/// keys on the Poly objects, its gizmo and cut drawn over the view, its
/// tools in the rail, its modifiers in the operation window
/// (`crate::scope` says which is which).
pub fn frame(ctx: &egui::Context, st: &mut AppState) {
    sync_in(st);
    // the selection made in the app (the outliner) given to the editor
    if st.selection != st.fpoly_host.main_sel {
        let ids: Vec<u32> = st.selection.iter().copied().filter(|id| st.doc.feature(*id).is_some_and(is_ngon)).collect();
        let p = editor(st);
        if p.sel_objs != ids {
            p.sel_objs = ids.clone();
            p.active = ids.first().copied();
            p.sel_faces.clear();
            p.sel_edges.clear();
            p.sel_verts.clear();
        }
        st.fpoly_host.ed_sel = ids;
    }
    let (camera, light, principal, view_rect, snap) = (st.camera, st.settings.light, st.principal(), st.view_rect, st.settings.snap);
    // the document's closed groups: a click or a rectangle takes them whole
    let groups: Vec<Vec<u32>> = st.doc.groups.iter().filter(|g| !g.open).map(|g| g.members.clone()).collect();
    let p = editor(st);
    p.groups = groups;
    p.camera = camera;
    p.principal = Some(principal);
    p.view_rect = Some(view_rect);
    p.snap_default = snap;
    p.light = light;
    p.top = crate::ui::TOP;
    crate::fpoly::ui::run_embedded(ctx, p);
    let p = st.fpoly.as_mut().unwrap();
    st.camera = p.camera;
    st.screen = p.screen;
    // what the common frame shows of the editor: its mode, its X-ray, its
    // picked objects (as the app's selection), its message
    st.sel_mode = match p.mode {
        crate::fpoly::state::Mode::Object => crate::state::SelMode::Object,
        crate::fpoly::state::Mode::Vertex => crate::state::SelMode::Vertex,
        crate::fpoly::state::Mode::Edge => crate::state::SelMode::Edge,
        crate::fpoly::state::Mode::Face => crate::state::SelMode::Face,
    };
    st.xray = p.xray;
    let toast = p.toast.take();
    if p.sel_objs != st.fpoly_host.ed_sel {
        st.fpoly_host.ed_sel = p.sel_objs.clone();
        st.selection = p.sel_objs.clone();
    }
    if let Some(t) = toast {
        st.toast(&t.text, t.error);
    }
    st.fpoly_host.main_sel = st.selection.clone();
    crate::ui::show(ctx, st);
    if st.workspace == crate::workspace::Workspace::Poly {
        if let Some(p) = st.fpoly.as_mut() {
            p.xray = st.xray;
        }
        sync_out(st);
    }
}
