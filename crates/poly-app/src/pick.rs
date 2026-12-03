//! What is under the pointer: faces by ray, edges and points by their
//! distance on screen (hidden ones left out).

use forme_poly::mesh::Mesh;
use forme_poly::tess;
use glam::{Vec2, Vec3};
use nurbs_app::view::View;

/// One object's triangles for picking (f32, world).
pub struct PickMesh {
    pub obj: u32,
    pub tris: Vec<[Vec3; 3]>,
    pub tri_face: Vec<u32>,
    pub lo: Vec3,
    pub hi: Vec3,
}

pub fn pick_mesh(obj: u32, m: &Mesh) -> PickMesh {
    let mut tris = Vec::new();
    let mut tri_face = Vec::new();
    let (mut lo, mut hi) = (Vec3::splat(f32::MAX), Vec3::splat(f32::MIN));
    for f in 0..m.faces.len() {
        for t in tess::triangulate(m, f) {
            let p = t.map(|v| m.pos[v as usize].as_vec3());
            for q in p {
                lo = lo.min(q);
                hi = hi.max(q);
            }
            tris.push(p);
            tri_face.push(f as u32);
        }
    }
    PickMesh { obj, tris, tri_face, lo, hi }
}

fn ray_box(o: Vec3, d: Vec3, lo: Vec3, hi: Vec3) -> bool {
    let inv = d.recip();
    let t1 = (lo - o) * inv;
    let t2 = (hi - o) * inv;
    let tmin = t1.min(t2).max_element();
    let tmax = t1.max(t2).min_element();
    tmax >= tmin.max(0.0)
}

fn ray_tri(o: Vec3, d: Vec3, t: &[Vec3; 3]) -> Option<f32> {
    let e1 = t[1] - t[0];
    let e2 = t[2] - t[0];
    let p = d.cross(e2);
    let det = e1.dot(p);
    if det.abs() < 1e-12 {
        return None;
    }
    let inv = 1.0 / det;
    let s = o - t[0];
    let u = s.dot(p) * inv;
    if !(-1e-6..=1.0 + 1e-6).contains(&u) {
        return None;
    }
    let q = s.cross(e1);
    let v = d.dot(q) * inv;
    if v < -1e-6 || u + v > 1.0 + 1e-6 {
        return None;
    }
    let tt = e2.dot(q) * inv;
    (tt > 1e-4).then_some(tt)
}

/// The nearest face hit: (object, face index, distance, point).
pub fn ray_hit(meshes: &[PickMesh], o: Vec3, d: Vec3) -> Option<(u32, usize, f32, Vec3)> {
    ray_hit_except(meshes, o, d, None)
}

/// The same, one object left out (the one being placed).
pub fn ray_hit_except(meshes: &[PickMesh], o: Vec3, d: Vec3, except: Option<u32>) -> Option<(u32, usize, f32, Vec3)> {
    let mut best: Option<(u32, usize, f32, Vec3)> = None;
    for pm in meshes {
        if Some(pm.obj) == except || !ray_box(o, d, pm.lo - Vec3::splat(1e-3), pm.hi + Vec3::splat(1e-3)) {
            continue;
        }
        for (k, t) in pm.tris.iter().enumerate() {
            if let Some(tt) = ray_tri(o, d, t) {
                if best.map(|b| tt < b.2).unwrap_or(true) {
                    best = Some((pm.obj, pm.tri_face[k] as usize, tt, o + d * tt));
                }
            }
        }
    }
    best
}

/// Whether a point is seen (nothing hit in front of it, a hair's margin).
pub fn visible(meshes: &[PickMesh], view: &View, p: Vec3) -> bool {
    let eye = view.eye;
    let d = p - eye;
    let dist = d.length();
    if dist < 1e-6 {
        return true;
    }
    let dir = d / dist;
    match ray_hit(meshes, eye, dir) {
        Some((_, _, t, _)) => t >= dist - (0.002 * dist).max(0.01),
        None => true,
    }
}

pub fn seg_dist(p: Vec2, a: Vec2, b: Vec2) -> (f32, f32) {
    let ab = b - a;
    let t = if ab.length_squared() < 1e-9 { 0.0 } else { ((p - a).dot(ab) / ab.length_squared()).clamp(0.0, 1.0) };
    ((a + ab * t - p).length(), t)
}
