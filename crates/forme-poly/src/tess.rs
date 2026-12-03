//! Faces cut into triangles (to draw them, to hand them to the booleans).
//! A triangle or a convex quad directly, anything else (n-gons, holes,
//! concave outlines) by Manifold's triangulator on the face's plane.

use crate::mesh::Mesh;
use glam::{DVec2, DVec3};

/// A frame on the face's plane: two axes square to its normal.
pub fn plane_axes(n: DVec3) -> (DVec3, DVec3) {
    let a = if n.x.abs() < 0.6 { DVec3::X } else { DVec3::Y };
    let u = n.cross(a).normalize();
    let v = n.cross(u);
    (u, v)
}

fn convex_quad(m: &Mesh, l: &[u32], n: DVec3) -> bool {
    (0..4).all(|i| {
        let a = m.pos[l[i] as usize];
        let b = m.pos[l[(i + 1) % 4] as usize];
        let c = m.pos[l[(i + 2) % 4] as usize];
        (b - a).cross(c - b).dot(n) > 0.0
    })
}

/// The face's triangles, as vertex indices, turned as the face.
pub fn triangulate(m: &Mesh, f: usize) -> Vec<[u32; 3]> {
    let face = &m.faces[f];
    let outer = &face.loops[0];
    if face.loops.len() == 1 && outer.len() == 3 {
        return vec![[outer[0], outer[1], outer[2]]];
    }
    let n = m.face_normal(f);
    if face.loops.len() == 1 && outer.len() == 4 && convex_quad(m, outer, n) {
        // the shorter diagonal
        let d0 = (m.pos[outer[0] as usize] - m.pos[outer[2] as usize]).length_squared();
        let d1 = (m.pos[outer[1] as usize] - m.pos[outer[3] as usize]).length_squared();
        return if d0 <= d1 {
            vec![[outer[0], outer[1], outer[2]], [outer[0], outer[2], outer[3]]]
        } else {
            vec![[outer[1], outer[2], outer[3]], [outer[1], outer[3], outer[0]]]
        };
    }
    let (u, v) = plane_axes(n);
    let o = m.pos[outer[0] as usize];
    let mut flat: Vec<u32> = Vec::new();
    let mut rings: Vec<Vec<[f64; 2]>> = Vec::new();
    let mut size: f64 = 0.0;
    for l in &face.loops {
        let mut r = Vec::with_capacity(l.len());
        for &i in l {
            let d = m.pos[i as usize] - o;
            let p = DVec2::new(d.dot(u), d.dot(v));
            size = size.max(p.length());
            r.push([p.x, p.y]);
            flat.push(i);
        }
        rings.push(r);
    }
    let eps = (size * 1e-9).max(1e-12);
    if let Some(tris) = manifold_csg::triangulation::triangulate_polygons(&rings, eps) {
        if !tris.is_empty() {
            return tris.iter().map(|t| [flat[t[0] as usize], flat[t[1] as usize], flat[t[2] as usize]]).collect();
        }
    }
    // a degenerate face (no area): a fan, so it is still drawn
    (1..outer.len() - 1).map(|i| [outer[0], outer[i] as u32, outer[i + 1]]).collect()
}
