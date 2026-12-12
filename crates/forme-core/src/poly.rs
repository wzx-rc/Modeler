//! The Polyhedron: a convex volume whose faces are free planes, the hull of
//! its points (Romain, 12 Dec. 2026: "Primitive Polyèdre, pour des volumes
//! à faces planes libres"). Its field is the largest of its planes'
//! distances: exact inside and on the faces, a lower bound outside near its
//! edges (the raymarcher and the bricks take it as it is).

use glam::Vec3;

/// The points of a box of half size `h`, corner `i` at (±h, ±h, ±h) with
/// bit 0 the x sign, 1 the y sign, 2 the z sign (set: −).
pub fn cube_points(h: f32) -> Vec<Vec3> {
    (0..8)
        .map(|i| Vec3::new(if i & 1 == 0 { h } else { -h }, if i & 2 == 0 { h } else { -h }, if i & 4 == 0 { h } else { -h }))
        .collect()
}

/// The hull of a set of points.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Hull {
    /// Each face's plane: outward unit normal and offset (n · p = d).
    pub planes: Vec<[f32; 4]>,
    /// Each face's points (indices into the points), in order round its
    /// normal (counter-clockwise seen from outside).
    pub faces: Vec<Vec<usize>>,
    /// Each edge once: its two points (lower index first).
    pub edges: Vec<[usize; 2]>,
}

impl Hull {
    /// The points on the hull (a point inside it is on no face).
    pub fn vertices(&self) -> Vec<usize> {
        let mut v: Vec<usize> = self.faces.iter().flatten().copied().collect();
        v.sort_unstable();
        v.dedup();
        v
    }

    /// The faces holding point `i`.
    pub fn faces_of(&self, i: usize) -> Vec<usize> {
        (0..self.faces.len()).filter(|f| self.faces[*f].contains(&i)).collect()
    }

    /// A face's key: its three lowest points packed, which stays while the
    /// points keep their places in the list.
    pub fn face_key(&self, f: usize) -> usize {
        let mut v = self.faces[f].clone();
        v.sort_unstable();
        v.iter().take(3).enumerate().fold(0usize, |k, (j, i)| k | ((i & 63) << (6 * j)))
    }

    /// The face with that key.
    pub fn face_by_key(&self, key: usize) -> Option<usize> {
        (0..self.faces.len()).find(|f| self.face_key(*f) == key)
    }

    /// An edge's key: its two points packed.
    pub fn edge_key(e: [usize; 2]) -> usize {
        e[0].min(e[1]) * 64 + e[0].max(e[1])
    }

    pub fn edge_of_key(key: usize) -> [usize; 2] {
        [key / 64, key % 64]
    }

    /// A face's middle (its points' mean).
    pub fn face_middle(&self, pts: &[Vec3], f: usize) -> Vec3 {
        let v = &self.faces[f];
        v.iter().map(|i| pts[*i]).sum::<Vec3>() / v.len().max(1) as f32
    }
}

/// The most points a Polyhedron keeps (its keys pack an index in 6 bits).
pub const MAX_POINTS: usize = 64;

/// The convex hull of `pts` (at least 4 points not on one plane), by every
/// plane through three of them that leaves all the others on one side.
/// None when the points are flat or too few.
pub fn hull(pts: &[Vec3]) -> Option<Hull> {
    let n = pts.len().min(MAX_POINTS);
    if n < 4 {
        return None;
    }
    let pts = &pts[..n];
    let (lo, hi) = pts.iter().fold((Vec3::splat(f32::MAX), Vec3::splat(f32::MIN)), |(lo, hi), p| (lo.min(*p), hi.max(*p)));
    let scale = (hi - lo).length().max(1e-3);
    let eps = 1e-4 * scale;
    let mut planes: Vec<[f32; 4]> = vec![];
    for i in 0..n {
        for j in i + 1..n {
            for k in j + 1..n {
                let nrm = (pts[j] - pts[i]).cross(pts[k] - pts[i]);
                let l = nrm.length();
                if l < 1e-6 * scale * scale {
                    continue;
                }
                let nrm = nrm / l;
                let d = nrm.dot(pts[i]);
                let (mut above, mut below) = (false, false);
                for p in pts {
                    let s = nrm.dot(*p) - d;
                    if s > eps {
                        above = true;
                    } else if s < -eps {
                        below = true;
                    }
                    if above && below {
                        break;
                    }
                }
                let pl = match (above, below) {
                    (false, true) => [nrm.x, nrm.y, nrm.z, d],
                    (true, false) => [-nrm.x, -nrm.y, -nrm.z, -d],
                    // all on one plane: flat, no hull
                    (false, false) => return None,
                    _ => continue,
                };
                let same = planes.iter().any(|q| {
                    let (a, b) = (Vec3::new(q[0], q[1], q[2]), Vec3::new(pl[0], pl[1], pl[2]));
                    a.dot(b) > 1.0 - 1e-5 && (q[3] - pl[3]).abs() < eps * 2.0
                });
                if !same {
                    planes.push(pl);
                }
            }
        }
    }
    if planes.len() < 4 {
        return None;
    }
    let mut faces = vec![];
    for pl in &planes {
        let nrm = Vec3::new(pl[0], pl[1], pl[2]);
        let on: Vec<usize> = (0..n).filter(|i| (nrm.dot(pts[*i]) - pl[3]).abs() <= eps * 2.0).collect();
        let c = on.iter().map(|i| pts[*i]).sum::<Vec3>() / on.len().max(1) as f32;
        let u = (pts[on[0]] - c).normalize_or_zero();
        let u = if u.length_squared() < 0.5 { nrm.any_orthonormal_vector() } else { u };
        let v = nrm.cross(u);
        let mut ring: Vec<(f32, usize)> = on.iter().map(|i| {
            let q = pts[*i] - c;
            (q.dot(v).atan2(q.dot(u)), *i)
        }).collect();
        ring.sort_by(|a, b| a.0.total_cmp(&b.0));
        // two points at one place: one of them
        let mut f: Vec<usize> = vec![];
        for (_, i) in ring {
            if f.last().map(|l| pts[*l].distance(pts[i]) > eps).unwrap_or(true) && f.first().map(|l| *l == i || pts[*l].distance(pts[i]) > eps).unwrap_or(true) {
                f.push(i);
            }
        }
        if f.len() >= 3 {
            faces.push(f);
        }
    }
    let mut edges: Vec<[usize; 2]> = vec![];
    for f in &faces {
        for k in 0..f.len() {
            let (a, b) = (f[k], f[(k + 1) % f.len()]);
            let e = [a.min(b), a.max(b)];
            if !edges.contains(&e) {
                edges.push(e);
            }
        }
    }
    let planes = faces.iter().map(|f| {
        // the plane again from the face's own points (Newell), the same way
        let mut nrm = Vec3::ZERO;
        for k in 0..f.len() {
            let (a, b) = (pts[f[k]], pts[f[(k + 1) % f.len()]]);
            nrm += Vec3::new((a.y - b.y) * (a.z + b.z), (a.z - b.z) * (a.x + b.x), (a.x - b.x) * (a.y + b.y));
        }
        let nrm = nrm.normalize_or_zero();
        let c = f.iter().map(|i| pts[*i]).sum::<Vec3>() / f.len() as f32;
        [nrm.x, nrm.y, nrm.z, nrm.dot(c)]
    }).collect();
    Some(Hull { planes, faces, edges })
}

/// The field of a hull: the largest of its planes' distances.
pub fn dist(planes: &[[f32; 4]], p: Vec3) -> f32 {
    planes.iter().fold(f32::MIN, |m, q| m.max(q[0] * p.x + q[1] * p.y + q[2] * p.z - q[3]))
}

/// Corner `i` cut: the point replaced by points `t` along each edge
/// leaving it (at most 0.45 of the shortest of them). None when it is not
/// a corner of the hull or the list would grow past `MAX_POINTS`.
pub fn cut_corner(pts: &[Vec3], i: usize, t: f32) -> Option<Vec<Vec3>> {
    let h = hull(pts)?;
    let nb: Vec<usize> = h.edges.iter().filter_map(|e| if e[0] == i { Some(e[1]) } else if e[1] == i { Some(e[0]) } else { None }).collect();
    if nb.len() < 3 || pts.len() - 1 + nb.len() > MAX_POINTS {
        return None;
    }
    let short = nb.iter().map(|j| pts[*j].distance(pts[i])).fold(f32::MAX, f32::min);
    let t = t.clamp(1e-3, 0.45 * short);
    let mut out: Vec<Vec3> = pts.iter().enumerate().filter(|(k, _)| *k != i).map(|(_, p)| *p).collect();
    for j in nb {
        out.push(pts[i] + (pts[j] - pts[i]).normalize_or_zero() * t);
    }
    Some(out)
}

/// Edge `e` chamfered: each of its two points replaced by points `t` along
/// its other edges (at most 0.45 of the shortest).
pub fn chamfer_edge(pts: &[Vec3], e: [usize; 2], t: f32) -> Option<Vec<Vec3>> {
    let h = hull(pts)?;
    let e = [e[0].min(e[1]), e[0].max(e[1])];
    if !h.edges.contains(&e) {
        return None;
    }
    let others = |i: usize| -> Vec<usize> {
        h.edges.iter().filter_map(|x| if x[0] == i { Some(x[1]) } else if x[1] == i { Some(x[0]) } else { None }).filter(|j| !e.contains(j)).collect()
    };
    let (na, nb) = (others(e[0]), others(e[1]));
    if na.is_empty() || nb.is_empty() || pts.len() - 2 + na.len() + nb.len() > MAX_POINTS {
        return None;
    }
    let short = na.iter().map(|j| pts[*j].distance(pts[e[0]])).chain(nb.iter().map(|j| pts[*j].distance(pts[e[1]]))).fold(f32::MAX, f32::min);
    let t = t.clamp(1e-3, 0.45 * short);
    let mut out: Vec<Vec3> = pts.iter().enumerate().filter(|(k, _)| !e.contains(k)).map(|(_, p)| *p).collect();
    for (i, nbs) in [(e[0], na), (e[1], nb)] {
        for j in nbs {
            out.push(pts[i] + (pts[j] - pts[i]).normalize_or_zero() * t);
        }
    }
    Some(out)
}

/// The points left once those inside the hull (on no face) are taken out,
/// with the old index of each one kept.
pub fn on_hull(pts: &[Vec3]) -> Option<(Vec<Vec3>, Vec<usize>)> {
    let h = hull(pts)?;
    let keep = h.vertices();
    Some((keep.iter().map(|i| pts[*i]).collect(), keep))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_cube_is_six_faces() {
        let pts = cube_points(10.0);
        let h = hull(&pts).unwrap();
        assert_eq!(h.faces.len(), 6);
        assert_eq!(h.edges.len(), 12);
        assert!(h.faces.iter().all(|f| f.len() == 4));
        // the field is the box's inside and on its faces
        assert!((dist(&h.planes, Vec3::ZERO) + 10.0).abs() < 1e-4);
        assert!((dist(&h.planes, Vec3::new(13.0, 2.0, -1.0)) - 3.0).abs() < 1e-4);
        assert!((dist(&h.planes, Vec3::new(4.0, -7.0, 2.0)) + 3.0).abs() < 1e-4);
    }

    #[test]
    fn a_point_inside_is_left_out_and_a_corner_cut() {
        let mut pts = cube_points(10.0);
        pts.push(Vec3::new(1.0, 2.0, 3.0));
        let h = hull(&pts).unwrap();
        assert_eq!(h.vertices().len(), 8);
        let (kept, _) = on_hull(&pts).unwrap();
        assert_eq!(kept.len(), 8);
        // corner 0 (+, +, +) cut by 4: a triangle face more
        let cut = cut_corner(&kept, 0, 4.0).unwrap();
        let h = hull(&cut).unwrap();
        assert_eq!(h.faces.len(), 7);
        assert!(dist(&h.planes, Vec3::new(9.0, 9.0, 9.0)) > 0.0, "the corner is gone");
        assert!(dist(&h.planes, Vec3::new(9.0, 9.0, -9.0)) < 0.0);
        // an edge chamfered: a face more
        let e = h.edges[0];
        let ch = chamfer_edge(&cut, e, 2.0).unwrap();
        assert_eq!(hull(&ch).unwrap().faces.len(), 8);
    }

    #[test]
    fn flat_points_make_no_hull() {
        let pts = vec![Vec3::ZERO, Vec3::X, Vec3::Z, Vec3::new(1.0, 0.0, 1.0)];
        assert!(hull(&pts).is_none());
    }
}
