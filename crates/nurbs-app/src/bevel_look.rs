//! The Bevel modifier drawn only (`Modifier::look`; Romain 19 Dec., 10 h 55:
//! "true geo ou fictif ?"): the kernel builds nothing, the shader bends the
//! shading next to the hard edges as a round of that radius would (Blender's
//! Bevel shader node, without its rays). For each face of an Object with
//! such a modifier on, the segments of its hard edges with the other face's
//! normal there; the fragment shader finds the edges within the round's
//! setback and turns the normal towards theirs (`bevelled` in render.rs).
//! The silhouette, the edges drawn and picking stay the sharp part's.

use crate::state::AppState;
use nurbs_kernel::{FeatureId, Model};

/// Per face slot: [first segment, segment count, radius, 0]; per segment
/// three rows: [a, 0], [b, 0], [the other face's normal, 0].
#[derive(Clone, Default, PartialEq)]
pub struct Look {
    pub faces: Vec<[f32; 4]>,
    pub segs: Vec<[f32; 4]>,
}

/// The Objects with a look Bevel on: id → (radius, angle in degrees).
fn looks(st: &AppState) -> Vec<(FeatureId, f32, f32)> {
    st.doc.objects.iter().filter_map(|o| o.mods.iter().find(|m| m.kind == nurbs_kernel::ModKind::Bevel && m.on && m.look && m.size > 1e-6).map(|m| (o.id, m.size as f32, m.angle as f32))).collect()
}

/// A key of what the look depends on (the model and the settings).
pub fn key(st: &AppState) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    st.model_gen.hash(&mut h);
    for (id, r, a) in looks(st) {
        (id, r.to_bits(), a.to_bits()).hash(&mut h);
    }
    h.finish()
}

pub fn compute(st: &AppState, m: &Model) -> Look {
    let objs = looks(st);
    let mut out = Look::default();
    if objs.is_empty() || m.faces.is_empty() {
        return out;
    }
    // each face's Object setting
    let set: Vec<Option<(f32, f32)>> = m
        .faces
        .iter()
        .map(|f| {
            let t = f.tag?;
            let el = st.element_of(t.feature);
            let ob = st.doc.object_of(el).or_else(|| st.doc.object_of(t.feature))?;
            objs.iter().find(|o| o.0 == ob).map(|o| (o.1, o.2))
        })
        .collect();
    if set.iter().all(|s| s.is_none()) {
        return out;
    }
    // each face's vertices (the kernel meshes face by face: a vertex's
    // normal is its face's there)
    let mut verts: Vec<Vec<u32>> = vec![vec![]; m.faces.len()];
    for (t, tri) in m.triangles.iter().enumerate() {
        let f = m.tri_face.get(t).copied().unwrap_or(u32::MAX) as usize;
        if let Some(v) = verts.get_mut(f) {
            v.extend_from_slice(tri);
        }
    }
    for v in verts.iter_mut() {
        v.sort_unstable();
        v.dedup();
    }
    let p = |i: u32| glam::Vec3::from(m.positions[i as usize]);
    let normal_near = |f: usize, q: glam::Vec3| -> Option<glam::Vec3> {
        let i = verts.get(f)?.iter().copied().min_by(|a, b| p(*a).distance_squared(q).total_cmp(&p(*b).distance_squared(q)))?;
        Some(glam::Vec3::from(m.normals[i as usize]).normalize_or_zero())
    };
    let mut per: Vec<Vec<[[f32; 4]; 3]>> = vec![vec![]; m.faces.len()];
    for e in &m.edges {
        let [a, b] = e.faces;
        if e.seam || a < 0 || b < 0 || a == b || e.pts.len() < 2 {
            continue;
        }
        let (a, b) = (a as usize, b as usize);
        let (sa, sb) = (set.get(a).copied().flatten(), set.get(b).copied().flatten());
        if sa.is_none() && sb.is_none() {
            continue;
        }
        for w in e.pts.windows(2) {
            let (pa, pb) = (glam::Vec3::from(w[0]), glam::Vec3::from(w[1]));
            let mid = (pa + pb) * 0.5;
            let (Some(na), Some(nb)) = (normal_near(a, mid), normal_near(b, mid)) else { continue };
            let angle = na.dot(nb).clamp(-1.0, 1.0).acos().to_degrees();
            let row = |q: glam::Vec3| [q.x, q.y, q.z, 0.0];
            if sa.is_some_and(|s| angle >= s.1.max(1.0)) {
                per[a].push([row(pa), row(pb), row(nb)]);
            }
            if sb.is_some_and(|s| angle >= s.1.max(1.0)) {
                per[b].push([row(pa), row(pb), row(na)]);
            }
        }
    }
    for (f, segs) in per.into_iter().enumerate() {
        let r = set[f].map(|s| s.0).unwrap_or(0.0);
        out.faces.push([out.segs.len() as f32 / 3.0, segs.len() as f32, if segs.is_empty() { 0.0 } else { r }, 0.0]);
        for s in segs {
            out.segs.extend_from_slice(&s);
        }
    }
    out
}
