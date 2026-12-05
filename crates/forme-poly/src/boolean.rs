//! Booleans: Union, Sub, Intersect between two meshes, closed or open
//! (an open surface: see `open_boolean`).
//!
//! The intersection itself is Manifold's (the same core Blender 4.5 uses for
//! its Manifold solver): exact topology by symbolic perturbation, so faces
//! that touch, coincide or are coplanar never leave cracks, slivers or
//! open edges, and the result is always a closed solid. Each input face's
//! number rides through as a vertex property (constant over the face, so
//! kept exactly by the interpolation), so every output triangle knows the
//! face it came from: the triangles of one face are joined back into one
//! n-gon, with its holes (a cylinder through a face leaves that face with a
//! hole, with its id and material), and the straight-edge points the
//! cutting left are dissolved.

use crate::mesh::{Face, Mesh};
use crate::tess;
use glam::{DVec2, DVec3};
use manifold_csg::manifold::Manifold;
use manifold_csg::mesh::{MeshGL64, MeshGL64Options};
use crate::HashMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum Op {
    Union,
    Sub,
    Intersect,
}

/// What a boolean gives: the mesh, and which of its faces came from the
/// tool (by id).
pub struct BoolOut {
    pub mesh: Mesh,
    pub from_tool: Vec<u32>,
    /// Each tool face kept: (its id in the result, its id in the tool).
    pub tool_id: Vec<(u32, u32)>,
}

/// A mesh made a Manifold, each face's index (plus `base`) as property 3.
fn to_manifold(m: &Mesh, base: usize) -> Result<Manifold, String> {
    let mut props: Vec<f64> = Vec::new();
    let mut tris: Vec<u64> = Vec::new();
    let mut from: Vec<u64> = Vec::new();
    let mut to: Vec<u64> = Vec::new();
    let mut first: HashMap<u32, u64> = HashMap::default();
    // one run per face: Manifold gives each run its own mesh id, so two
    // coplanar faces side by side are never joined and retriangulated as
    // one (the floor of a slot came back as a fan of triangles otherwise)
    let mut run_index: Vec<u64> = Vec::with_capacity(m.faces.len() + 1);
    let mut run_ids: Vec<u32> = Vec::with_capacity(m.faces.len());
    for f in 0..m.faces.len() {
        run_index.push(tris.len() as u64);
        run_ids.push((base + f) as u32);
        let mut local: HashMap<u32, u64> = HashMap::default();
        for t in tess::triangulate(m, f) {
            for v in t {
                let idx = *local.entry(v).or_insert_with(|| {
                    let i = (props.len() / 4) as u64;
                    let p = m.pos[v as usize];
                    props.extend_from_slice(&[p.x, p.y, p.z, (base + f) as f64]);
                    match first.get(&v) {
                        Some(&j) => {
                            from.push(i);
                            to.push(j);
                        }
                        None => {
                            first.insert(v, i);
                        }
                    }
                    i
                });
                tris.push(idx);
            }
        }
    }
    // drop runs that got no triangle (a degenerate face)
    let mut ri: Vec<u64> = Vec::with_capacity(run_index.len() + 1);
    let mut rid: Vec<u32> = Vec::with_capacity(run_ids.len());
    for (k, &s) in run_index.iter().enumerate() {
        let e = run_index.get(k + 1).copied().unwrap_or(tris.len() as u64);
        if e > s {
            ri.push(s);
            rid.push(run_ids[k]);
        }
    }
    ri.push(tris.len() as u64);
    let opts = MeshGL64Options::new().merge_vertices(&from, &to).runs(&ri, &rid);
    let gl = MeshGL64::new_with_options(&props, 4, &tris, opts).map_err(|e| format!("mesh: {e:?}"))?;
    let man = Manifold::from_meshgl64(&gl).map_err(|e| format!("not a closed solid ({e:?})"))?;
    man.status().map_err(|e| format!("not a closed solid ({e:?})"))?;
    Ok(man)
}

/// A Manifold back to faces: triangles joined by their source face.
/// `src(k)` gives the id and material of source face k.
fn from_manifold(man: &Manifold, src: &dyn Fn(usize) -> (u32, u16)) -> Mesh {
    let (mut m, keys) = keyed(man);
    for (f, k) in m.faces.iter_mut().zip(keys) {
        (f.id, f.mat) = src(k);
    }
    m
}

/// A Manifold back to faces, each with the source face it came from
/// (its key: `to_manifold`'s face index plus base), ids not set yet.
fn keyed(man: &Manifold) -> (Mesh, Vec<usize>) {
    let gl = man.to_meshgl64();
    let np = gl.num_prop();
    let props = gl.vert_properties();
    let tv = gl.tri_verts();
    let nv = props.len() / np;
    let mut canon: Vec<u64> = (0..nv as u64).collect();
    for (f, t) in gl.merge_from_vert().into_iter().zip(gl.merge_to_vert()) {
        canon[f as usize] = t;
    }
    // canonical vertices renumbered
    let mut index = vec![u32::MAX; nv];
    let mut out = Mesh::new();
    for i in 0..nv {
        let c = canon[i] as usize;
        if index[c] == u32::MAX {
            index[c] = out.add_vert(DVec3::new(props[c * np], props[c * np + 1], props[c * np + 2]));
        }
        index[i] = index[c];
    }
    // triangles by source face
    let mut groups: HashMap<usize, Vec<[u32; 3]>> = HashMap::default();
    let mut order: Vec<usize> = Vec::new();
    for t in tv.chunks(3) {
        let key = if np > 3 { props[t[0] as usize * np + 3].round().max(0.0) as usize } else { 0 };
        let tri = [index[t[0] as usize], index[t[1] as usize], index[t[2] as usize]];
        if tri[0] == tri[1] || tri[1] == tri[2] || tri[0] == tri[2] {
            continue;
        }
        let g = groups.entry(key).or_default();
        if g.is_empty() {
            order.push(key);
        }
        g.push(tri);
    }
    order.sort_unstable();
    let mut keys = Vec::new();
    for key in order {
        for loops in faces_of_triangles(&out.pos, &groups[&key]) {
            out.faces.push(Face { loops, id: 0, mat: 0 });
            keys.push(key);
        }
    }
    (out, keys)
}

/// Triangles of one face joined into outlines with their holes.
pub fn faces_of_triangles(pos: &[DVec3], tris: &[[u32; 3]]) -> Vec<Vec<Vec<u32>>> {
    // the plane: the triangles' summed normal
    let mut n = DVec3::ZERO;
    for t in tris {
        let (a, b, c) = (pos[t[0] as usize], pos[t[1] as usize], pos[t[2] as usize]);
        n += (b - a).cross(c - a);
    }
    let n = n.try_normalize().unwrap_or(DVec3::Z);
    let (u, v) = tess::plane_axes(n);
    let flat = |i: u32| DVec2::new(pos[i as usize].dot(u), pos[i as usize].dot(v));
    // border edges: those whose reverse is not in the group (pairs cancel)
    let mut count: HashMap<(u32, u32), i32> = HashMap::default();
    for t in tris {
        for k in 0..3 {
            let (a, b) = (t[k], t[(k + 1) % 3]);
            *count.entry((a, b)).or_default() += 1;
        }
    }
    let mut out_edges: HashMap<u32, Vec<u32>> = HashMap::default();
    let mut keys: Vec<(u32, u32)> = count.keys().copied().collect();
    keys.sort_unstable();
    for (a, b) in keys {
        let c = count[&(a, b)] - count.get(&(b, a)).copied().unwrap_or(0);
        for _ in 0..c.max(0) {
            out_edges.entry(a).or_default().push(b);
        }
    }
    // chain them; at a point with several ways out, the sharpest turn right
    let mut loops: Vec<Vec<u32>> = Vec::new();
    let mut starts: Vec<u32> = out_edges.keys().copied().collect();
    starts.sort_unstable();
    for s in starts {
        loop {
            let Some(list) = out_edges.get_mut(&s) else { break };
            let Some(first) = list.pop() else { break };
            let mut lp = vec![s];
            let (mut prev, mut cur) = (s, first);
            let mut guard = 0;
            while cur != s && guard < 1_000_000 {
                guard += 1;
                lp.push(cur);
                let Some(list) = out_edges.get_mut(&cur) else { break };
                if list.is_empty() {
                    break;
                }
                let pick = if list.len() == 1 {
                    0
                } else {
                    let din = (flat(cur) - flat(prev)).normalize_or_zero();
                    let mut best = 0;
                    let mut best_a = f64::MAX;
                    for (k, &w) in list.iter().enumerate() {
                        let dout = (flat(w) - flat(cur)).normalize_or_zero();
                        // signed turn: negative = right
                        let a = din.perp_dot(dout).atan2(din.dot(dout));
                        if a < best_a {
                            best_a = a;
                            best = k;
                        }
                    }
                    best
                };
                let next = list.swap_remove(pick);
                prev = cur;
                cur = next;
            }
            // a ring through one point twice (two pieces of the face that
            // touch there) is two rings
            let mut stack: Vec<u32> = Vec::with_capacity(lp.len());
            let mut place: HashMap<u32, usize> = HashMap::default();
            for v in lp {
                if let Some(&i) = place.get(&v) {
                    let sub: Vec<u32> = stack.drain(i..).collect();
                    for x in &sub {
                        place.remove(x);
                    }
                    if sub.len() >= 3 {
                        loops.push(sub);
                    }
                }
                place.insert(v, stack.len());
                stack.push(v);
            }
            if stack.len() >= 3 {
                loops.push(stack);
            }
        }
    }
    // outlines (positive area) and holes (negative)
    let area = |l: &[u32]| -> f64 {
        let mut a = 0.0;
        for i in 0..l.len() {
            a += flat(l[i]).perp_dot(flat(l[(i + 1) % l.len()]));
        }
        a * 0.5
    };
    let inside = |p: DVec2, l: &[u32]| -> bool {
        let mut c = false;
        for i in 0..l.len() {
            let (a, b) = (flat(l[i]), flat(l[(i + 1) % l.len()]));
            if (a.y > p.y) != (b.y > p.y) && p.x < (b.x - a.x) * (p.y - a.y) / (b.y - a.y) + a.x {
                c = !c;
            }
        }
        c
    };
    let mut outers: Vec<(Vec<u32>, f64)> = Vec::new();
    let mut holes: Vec<Vec<u32>> = Vec::new();
    for l in loops {
        let a = area(&l);
        if a > 0.0 {
            outers.push((l, a));
        } else if a < 0.0 {
            holes.push(l);
        }
    }
    let mut faces: Vec<Vec<Vec<u32>>> = outers.iter().map(|(l, _)| vec![l.clone()]).collect();
    for h in holes {
        // a point surely inside the hole's ring: the middle of its first edge
        // moved a hair inwards (to the hole's left, the face's material is on
        // the right of a clockwise ring... both work for the containment)
        let p = (flat(h[0]) + flat(h[1])) * 0.5;
        // the smallest outline holding it
        let mut best: Option<(usize, f64)> = None;
        for (k, (o, a)) in outers.iter().enumerate() {
            if inside(p, o) && best.map(|b| *a < b.1).unwrap_or(true) {
                best = Some((k, *a));
            }
        }
        if let Some((k, _)) = best {
            faces[k].push(h);
        }
    }
    faces
}

/// a ∘ b. The ids of a's faces stay; b's faces keep their ids too (the
/// caller gives the tool ids of its own, `Mesh::append`-style, or calls
/// `boolean` which renumbers them).
pub fn boolean_keep(a: &Mesh, b: &Mesh, op: Op) -> Result<Mesh, String> {
    if open_edges(a) > 0 || open_edges(b) > 0 {
        return open_boolean(a, b, op);
    }
    let ma = to_manifold(a, 0).map_err(|e| format!("the part is {e}"))?;
    let mb = to_manifold(b, a.faces.len()).map_err(|e| format!("the tool is {e}"))?;
    let r = match op {
        Op::Union => ma.union(&mb),
        Op::Sub => ma.difference(&mb),
        Op::Intersect => ma.intersection(&mb),
    };
    r.status().map_err(|e| format!("boolean failed ({e:?})"))?;
    let na = a.faces.len();
    let src = |k: usize| -> (u32, u16) {
        if k < na {
            (a.faces[k].id, a.faces[k].mat)
        } else {
            let f = &b.faces[(k - na).min(b.faces.len() - 1)];
            (f.id, f.mat)
        }
    };
    let mut m = from_manifold(&r, &src);
    m.next_id = a.next_id.max(b.next_id).max(m.faces.iter().map(|f| f.id + 1).max().unwrap_or(1));
    let size = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(1.0);
    m.dissolve_collinear(1e-9 * size.max(1.0));
    Ok(m)
}

// ---- open surfaces ------------------------------------------------------

/// How many edges have a face on one side only (an open surface's border).
pub fn open_edges(m: &Mesh) -> usize {
    let mut half: crate::HashSet<(u32, u32)> = crate::HashSet::default();
    for f in &m.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                half.insert((l[i], l[(i + 1) % l.len()]));
            }
        }
    }
    half.iter().filter(|&&(a, b)| !half.contains(&(b, a))).count()
}

/// The mesh with every face turned the other way.
fn flipped(m: &Mesh) -> Mesh {
    let mut r = m.clone();
    for f in &mut r.faces {
        for l in &mut f.loops {
            l.reverse();
        }
    }
    r
}

/// An open surface made a thin closed solid, `eps` thick behind it: its
/// faces as they are (keys 0..n, n its face count), their copies moved
/// `eps` behind along the points' normals and turned (n..2n), and a wall
/// along each open edge (2n..). Its own faces lie exactly where the
/// surface is, so what a boolean leaves of them is the surface trimmed.
fn slab(m: &Mesh, eps: f64) -> Mesh {
    let n = m.pos.len() as u32;
    let mut nrm = vec![DVec3::ZERO; m.pos.len()];
    let mut first = vec![DVec3::ZERO; m.pos.len()];
    for (fi, f) in m.faces.iter().enumerate() {
        let a: DVec3 = f.loops.iter().map(|l| m.loop_normal(l)).sum();
        for v in f.corners() {
            nrm[v as usize] += a;
            if first[v as usize] == DVec3::ZERO {
                first[v as usize] = m.face_normal(fi);
            }
        }
    }
    let mut out = Mesh::new();
    for &p in &m.pos {
        out.add_vert(p);
    }
    for i in 0..m.pos.len() {
        let d = nrm[i].try_normalize().unwrap_or(first[i]);
        out.add_vert(m.pos[i] - d * eps);
    }
    for f in &m.faces {
        out.faces.push(Face { loops: f.loops.clone(), id: 0, mat: 0 });
    }
    for f in &m.faces {
        let loops = f.loops.iter().map(|l| l.iter().rev().map(|v| v + n).collect()).collect();
        out.faces.push(Face { loops, id: 0, mat: 0 });
    }
    let mut half: crate::HashSet<(u32, u32)> = crate::HashSet::default();
    for f in &m.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                half.insert((l[i], l[(i + 1) % l.len()]));
            }
        }
    }
    for f in &m.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                let (a, b) = (l[i], l[(i + 1) % l.len()]);
                if !half.contains(&(b, a)) {
                    out.faces.push(Face { loops: vec![vec![b, a, a + n, b + n]], id: 0, mat: 0 });
                }
            }
        }
    }
    out
}

/// The connected pieces of a mesh: each face's piece (faces joined across
/// the edges they share).
fn pieces(m: &Mesh) -> Vec<usize> {
    let mut parent: Vec<usize> = (0..m.faces.len()).collect();
    fn root(p: &mut [usize], i: usize) -> usize {
        let mut r = i;
        while p[r] != r {
            r = p[r];
        }
        let mut j = i;
        while p[j] != r {
            let n = p[j];
            p[j] = r;
            j = n;
        }
        r
    }
    let t = m.topo();
    for (&(a, b), c) in &t.half {
        if let Some(d) = t.half.get(&(b, a)) {
            let (x, y) = (root(&mut parent, c.face as usize), root(&mut parent, d.face as usize));
            if x != y {
                parent[x] = y;
            }
        }
    }
    (0..m.faces.len()).map(|f| root(&mut parent, f)).collect()
}

/// A boolean where one side or both are open surfaces (Romain, 5 Dec.:
/// "Boolean possible sur surface ouverte"; a plane, a part whose faces
/// were deleted). An open surface has no inside, so:
/// - an open part with a closed tool: the surface trimmed, Sub keeping
///   what lies outside the tool (a plane with a hole), Intersect what lies
///   inside;
/// - an open tool: it cuts what it crosses and takes away what lies behind
///   it (against its faces' normals: Blender's convention for a plane
///   cutter), Sub keeping the pieces in front, Intersect the pieces behind
///   (untouched pieces kept by Sub only); it must cut all the way through
///   each piece it crosses;
/// - Union: the open one trimmed outside the closed one, both kept, their
///   coincident points made one (two open ones: put together, as Mirror
///   on a surface needs).
/// The open side is made a thin closed solid behind its faces (`slab`)
/// so that Manifold can make the boolean; what is kept of it is only its
/// own faces, which lie exactly where the surface is.
pub fn open_boolean(a: &Mesh, b: &Mesh, op: Op) -> Result<Mesh, String> {
    let (ao, bo) = (open_edges(a) > 0, open_edges(b) > 0);
    let size = match (a.bounds(), b.bounds()) {
        (Some((l1, h1)), Some((l2, h2))) => (h1.max(h2) - l1.min(l2)).length(),
        (Some((l, h)), None) | (None, Some((l, h))) => (h - l).length(),
        _ => 1.0,
    }
    .max(1e-6);
    let eps = 1e-5 * size;
    let mut m = match op {
        Op::Union => open_union(a, b, ao, bo, eps)?,
        Op::Sub => open_cut(a, b, ao, bo, eps, false)?,
        Op::Intersect => open_cut(a, b, ao, bo, eps, true)?,
    };
    m.next_id = a.next_id.max(b.next_id).max(m.faces.iter().map(|f| f.id + 1).max().unwrap_or(1));
    m.compact();
    m.dissolve_collinear(1e-9 * size.max(1.0));
    Ok(m)
}

/// Sub (or Intersect) with an open side.
fn open_cut(a: &Mesh, b: &Mesh, ao: bool, bo: bool, eps: f64, inter: bool) -> Result<Mesh, String> {
    let na = a.faces.len();
    if !bo {
        // an open part, a closed tool: the surface trimmed by the solid
        let sa = slab(a, eps);
        let ma = to_manifold(&sa, 0).map_err(|e| format!("the surface is not a clean surface ({e})"))?;
        let mb = to_manifold(b, sa.faces.len()).map_err(|e| format!("the tool is {e}"))?;
        let r = if inter { ma.intersection(&mb) } else { ma.difference(&mb) };
        r.status().map_err(|e| format!("boolean failed ({e:?})"))?;
        let (mut m, keys) = keyed(&r);
        let mut faces = Vec::new();
        for (mut f, k) in m.faces.drain(..).zip(keys) {
            if k < na {
                (f.id, f.mat) = (a.faces[k].id, a.faces[k].mat);
                faces.push(f);
            }
        }
        m.faces = faces;
        return Ok(m);
    }
    // an open tool: Intersect keeps what lies behind it, which is what the
    // tool turned the other way leaves in front of it
    let tool = if inter { flipped(b) } else { b.clone() };
    let nb = tool.faces.len();
    let part = if ao { slab(a, eps) } else { a.clone() };
    let pa = part.faces.len();
    let mp = to_manifold(&part, 0).map_err(|e| if ao { format!("the surface is not a clean surface ({e})") } else { format!("the part is {e}") })?;
    let st = slab(&tool, eps);
    let mt = to_manifold(&st, pa).map_err(|e| format!("the tool's surface is not a clean surface ({e})"))?;
    let r = mp.difference(&mt);
    r.status().map_err(|e| format!("boolean failed ({e:?})"))?;
    let (mut m, keys) = keyed(&r);
    // each piece: does it touch the tool's front (its own faces) or its back
    let piece = pieces(&m);
    let mut front: crate::HashSet<usize> = crate::HashSet::default();
    let mut back: crate::HashSet<usize> = crate::HashSet::default();
    for (f, &k) in keys.iter().enumerate() {
        if k >= pa && k < pa + nb {
            front.insert(piece[f]);
        } else if k >= pa + nb {
            back.insert(piece[f]);
        }
    }
    if front.iter().any(|p| back.contains(p)) {
        return Err("the open surface does not cut all the way through the part".into());
    }
    let kept = |p: usize| front.contains(&p) || (!inter && !back.contains(&p));
    let mut faces = Vec::new();
    for (f, (mut face, k)) in m.faces.drain(..).zip(keys).enumerate() {
        if !kept(piece[f]) {
            continue;
        }
        if k < na {
            (face.id, face.mat) = (a.faces[k].id, a.faces[k].mat);
        } else if !ao && k >= pa && k < pa + nb {
            // the cut through a solid: the tool's face
            (face.id, face.mat) = (tool.faces[k - pa].id, tool.faces[k - pa].mat);
        } else {
            continue;
        }
        faces.push(face);
    }
    if inter && faces.is_empty() {
        return Err("nothing of the part lies behind the open surface".into());
    }
    m.faces = faces;
    Ok(m)
}

/// Union with an open side: the open one trimmed outside the closed one,
/// both kept; two open ones put together. Points that coincide made one.
fn open_union(a: &Mesh, b: &Mesh, ao: bool, bo: bool, eps: f64) -> Result<Mesh, String> {
    let trim = |s: &Mesh, solid: &Mesh| -> Result<Mesh, String> {
        let ss = slab(s, eps);
        let ms = to_manifold(&ss, 0).map_err(|e| format!("the surface is not a clean surface ({e})"))?;
        let mb = to_manifold(solid, ss.faces.len()).map_err(|e| format!("the part is {e}"))?;
        let r = ms.difference(&mb);
        r.status().map_err(|e| format!("boolean failed ({e:?})"))?;
        let (mut m, keys) = keyed(&r);
        let n = s.faces.len();
        let mut faces = Vec::new();
        for (mut f, k) in m.faces.drain(..).zip(keys) {
            if k < n {
                (f.id, f.mat) = (s.faces[k].id, s.faces[k].mat);
                faces.push(f);
            }
        }
        m.faces = faces;
        Ok(m)
    };
    let (x, y) = match (ao, bo) {
        (true, false) => (trim(a, b)?, b.clone()),
        (false, true) => (a.clone(), trim(b, a)?),
        _ => (a.clone(), b.clone()),
    };
    let mut out = x;
    let base = out.pos.len() as u32;
    out.pos.extend_from_slice(&y.pos);
    for f in &y.faces {
        let loops = f.loops.iter().map(|l| l.iter().map(|v| v + base).collect()).collect();
        out.faces.push(Face { loops, id: f.id, mat: f.mat });
    }
    out.weld(eps * 1e-3);
    Ok(out)
}

/// a − b₁ − b₂ …, in one go: every mesh's faces keep their ids (the
/// caller gives the tools ids of their own). The tools may overlap each
/// other and reach out of the part.
pub fn subtract_all(a: &Mesh, tools: &[Mesh]) -> Result<Mesh, String> {
    let mut r = to_manifold(a, 0).map_err(|e| format!("the part is {e}"))?;
    let mut bases = Vec::with_capacity(tools.len());
    let mut base = a.faces.len();
    for t in tools {
        let mt = to_manifold(t, base).map_err(|e| format!("a tool is {e}"))?;
        r = r.difference(&mt);
        r.status().map_err(|e| format!("boolean failed ({e:?})"))?;
        bases.push(base);
        base += t.faces.len();
    }
    let src = |k: usize| -> (u32, u16) {
        let i = bases.partition_point(|&b| b <= k);
        let f = if i == 0 { &a.faces[k.min(a.faces.len() - 1)] } else { &tools[i - 1].faces[(k - bases[i - 1]).min(tools[i - 1].faces.len() - 1)] };
        (f.id, f.mat)
    };
    let mut m = from_manifold(&r, &src);
    m.next_id = tools.iter().map(|t| t.next_id).fold(a.next_id, u32::max).max(m.faces.iter().map(|f| f.id + 1).max().unwrap_or(1));
    let size = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(1.0);
    m.dissolve_collinear(1e-9 * size.max(1.0));
    Ok(m)
}

/// a ∘ b, b's faces given new ids from a's counter (listed in `from_tool`).
pub fn boolean(a: &Mesh, b: &Mesh, op: Op) -> Result<BoolOut, String> {
    let mut tool = b.clone();
    let mut next = a.next_id.max(1);
    let mut ids = Vec::new();
    let mut old: HashMap<u32, u32> = HashMap::default();
    for f in &mut tool.faces {
        old.insert(next, f.id);
        f.id = next;
        ids.push(next);
        next += 1;
    }
    tool.next_id = next;
    let mut out = boolean_keep(a, &tool, op)?;
    out.next_id = out.next_id.max(next);
    let from_tool: Vec<u32> = out.faces.iter().filter(|f| ids.contains(&f.id)).map(|f| f.id).collect();
    let tool_id = from_tool.iter().map(|&n| (n, old[&n])).collect();
    Ok(BoolOut { mesh: out, from_tool, tool_id })
}

/// Edges between two faces with the same id that lie on one plane are
/// taken out: such faces are joined (after a cut through a face, its two
/// pieces stay two faces; this joins pieces that touch again).
pub fn join_same_id(m: &mut Mesh) {
    let t = m.topo();
    let mut parent: Vec<usize> = (0..m.faces.len()).collect();
    fn root(p: &mut Vec<usize>, i: usize) -> usize {
        let mut r = i;
        while p[r] != r {
            r = p[r];
        }
        let mut j = i;
        while p[j] != r {
            let n = p[j];
            p[j] = r;
            j = n;
        }
        r
    }
    for (&(a, b), c) in &t.half {
        if let Some(d) = t.half.get(&(b, a)) {
            let (f, g) = (c.face as usize, d.face as usize);
            if f != g && m.faces[f].id == m.faces[g].id && m.face_normal(f).dot(m.face_normal(g)) > 1.0 - 1e-9 {
                let (rf, rg) = (root(&mut parent, f), root(&mut parent, g));
                if rf != rg {
                    parent[rf] = rg;
                }
            }
        }
    }
    let mut groups: HashMap<usize, Vec<usize>> = HashMap::default();
    for f in 0..m.faces.len() {
        let r = root(&mut parent, f);
        groups.entry(r).or_default().push(f);
    }
    if groups.len() == m.faces.len() {
        return;
    }
    let mut faces = Vec::new();
    let mut keys: Vec<usize> = groups.keys().copied().collect();
    keys.sort_unstable();
    for r in keys {
        let g = &groups[&r];
        if g.len() == 1 {
            faces.push(m.faces[g[0]].clone());
            continue;
        }
        let mut tris = Vec::new();
        for &f in g {
            tris.extend(tess::triangulate(m, f));
        }
        let (id, mat) = (m.faces[g[0]].id, m.faces[g[0]].mat);
        for loops in faces_of_triangles(&m.pos, &tris) {
            faces.push(Face { loops, id, mat });
        }
    }
    m.faces = faces;
    m.dissolve_collinear(1e-9);
}

/// After a boolean, the receiving part's points too close to the tool's
/// are snapped onto them (Romain, 4 Dec.: "priorité au vertex sur le mesh
/// qui vient en second"). A point of the result that lies on one of the
/// tool's edges (its corners, and where its edges cross the part) is the
/// tool's and never moves; any other point that shares a face with one of
/// them, nearer than `frac` of the tool's own spacing there (the distance
/// from that tool point to its nearest other tool point), is made that
/// point: the thin slivers where the part's facet lines meet the tool's
/// rim beside the tool's own points go. A snap that would open the solid
/// or fold a face is left out. Gives how many points were snapped.
/// Whether a face's loops, its points moved as `map` says, are still simple
/// polygons turning the same way (a snap past the face's border folds it).
fn stays_simple(pos: &[DVec3], f: &Face, map: &HashMap<u32, u32>, n: DVec3) -> bool {
    let (x, y) = {
        let a = if n.x.abs() < 0.9 { DVec3::X } else { DVec3::Y };
        let x = n.cross(a).normalize();
        (x, n.cross(x))
    };
    let flat = |v: u32| {
        let w = pos[v as usize];
        DVec2::new(w.dot(x), w.dot(y))
    };
    let area = |pts: &[DVec2]| (0..pts.len()).map(|i| pts[i].perp_dot(pts[(i + 1) % pts.len()])).sum::<f64>();
    for (li, l) in f.loops.iter().enumerate() {
        if !l.iter().any(|v| map.contains_key(v)) {
            continue;
        }
        let mut ids: Vec<u32> = l.iter().map(|v| *map.get(v).unwrap_or(v)).collect();
        ids.dedup();
        while ids.len() > 1 && ids.first() == ids.last() {
            ids.pop();
        }
        if ids.len() < 3 {
            return false;
        }
        let pts: Vec<DVec2> = ids.iter().map(|&v| flat(v)).collect();
        let old: Vec<DVec2> = l.iter().map(|&v| flat(v)).collect();
        let (a0, a1) = (area(&old), area(&pts));
        if a0 * a1 <= 0.0 || (li == 0 && a1.abs() < 0.5 * a0.abs()) {
            return false;
        }
        let k = pts.len();
        let o = |p: DVec2, q: DVec2, r: DVec2| (q - p).perp_dot(r - p);
        for s in 0..k {
            let (a, b) = (pts[s], pts[(s + 1) % k]);
            for t in s + 2..k {
                if (t + 1) % k == s {
                    continue;
                }
                let (c, d) = (pts[t], pts[(t + 1) % k]);
                if o(a, b, c) * o(a, b, d) < 0.0 && o(c, d, a) * o(c, d, b) < 0.0 {
                    return false;
                }
            }
        }
    }
    true
}

/// How far off a face's plane a snap may take its point, a fraction of the move.
const BEND: f64 = 0.25;

pub fn snap_to_tool(m: &mut Mesh, tool: &Mesh, frac: f64) -> usize {
    if frac <= 0.0 || m.pos.is_empty() {
        return 0;
    }
    let size = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(1.0).max(1e-9);
    let eps = 1e-7 * size;
    // the tool's edges as segments, with their boxes
    let segs: Vec<(DVec3, DVec3)> = tool.edges().into_iter().map(|(a, b)| (tool.pos[a as usize], tool.pos[b as usize])).collect();
    let on_tool = |p: DVec3| -> bool {
        segs.iter().any(|&(a, b)| {
            if p.x < a.x.min(b.x) - eps || p.x > a.x.max(b.x) + eps || p.y < a.y.min(b.y) - eps || p.y > a.y.max(b.y) + eps || p.z < a.z.min(b.z) - eps || p.z > a.z.max(b.z) + eps {
                return false;
            }
            let ab = b - a;
            let t = ((p - a).dot(ab) / ab.length_squared().max(1e-300)).clamp(0.0, 1.0);
            (a + ab * t - p).length() <= eps
        })
    };
    let used: Vec<bool> = {
        let mut u = vec![false; m.pos.len()];
        for f in &m.faces {
            for v in f.corners() {
                u[v as usize] = true;
            }
        }
        u
    };
    let is_tool: Vec<bool> = (0..m.pos.len()).map(|i| used[i] && on_tool(m.pos[i])).collect();
    let tools: Vec<u32> = (0..m.pos.len() as u32).filter(|&i| is_tool[i as usize]).collect();
    if tools.is_empty() {
        return 0;
    }
    // each tool point's spacing: the nearest other tool point
    let mut spacing: HashMap<u32, f64> = HashMap::default();
    for &q in &tools {
        let pq = m.pos[q as usize];
        let d = tools.iter().filter(|&&r| r != q).map(|&r| (m.pos[r as usize] - pq).length()).filter(|&d| d > eps).fold(f64::INFINITY, f64::min);
        spacing.insert(q, d);
    }
    // the part's points near a tool point along a loop of a face they share,
    // nearest first: walked along the loop from the tool point both ways, up
    // to the snap's reach. A point merely sharing a face with it (across an
    // n-gon, or on a hole's loop in it) is not taken: it would tie that loop
    // to the face's outline and tear the face.
    let mut want: HashMap<u32, (u32, f64)> = HashMap::default();
    for f in &m.faces {
        for l in &f.loops {
            let n = l.len();
            for i in 0..n {
                let q = l[i];
                if !is_tool[q as usize] {
                    continue;
                }
                let lim = frac * spacing[&q];
                for step in [1, n - 1] {
                    let (mut k, mut walked) = (i, 0.0);
                    loop {
                        let next = (k + step) % n;
                        walked += (m.pos[l[next] as usize] - m.pos[l[k] as usize]).length();
                        k = next;
                        let p = l[k];
                        if k == i || walked >= lim || is_tool[p as usize] {
                            break;
                        }
                        let d = (m.pos[p as usize] - m.pos[q as usize]).length();
                        if want.get(&p).is_none_or(|w| d < w.1) {
                            want.insert(p, (q, d));
                        }
                    }
                }
            }
        }
    }
    if want.is_empty() {
        return 0;
    }
    // a snap may not bend a face round its point: the tool point must lie on
    // the plane of each face it does not already touch (a flank of the part
    // next to the rim would be pulled in, and the bevel along it fold)
    let mut faces_of: HashMap<u32, Vec<usize>> = HashMap::default();
    for (fi, f) in m.faces.iter().enumerate() {
        for v in f.corners() {
            faces_of.entry(v).or_default().push(fi);
        }
    }
    let plane_of = |fi: usize| -> (DVec3, DVec3) {
        let l = m.faces[fi].outer();
        let n = l.len();
        let mut nrm = DVec3::ZERO;
        let mut c = DVec3::ZERO;
        for i in 0..n {
            let (a, b) = (m.pos[l[i] as usize], m.pos[l[(i + 1) % n] as usize]);
            nrm += a.cross(b);
            c += a;
        }
        (c / n as f64, nrm.normalize_or_zero())
    };
    let wanted: HashMap<u32, u32> = want.iter().map(|(&p, &(q, _))| (p, q)).collect();
    want.retain(|&p, &mut (q, d)| {
        faces_of.get(&p).is_none_or(|fs| {
            fs.iter().all(|&fi| {
                let f = &m.faces[fi];
                if f.corners().any(|v| v == q) || f.outer().len() <= 3 {
                    return true;
                }
                let (c, n) = plane_of(fi);
                let off = (m.pos[q as usize] - c).dot(n).abs();
                let simple = stays_simple(&m.pos, f, &wanted, n);
                if !(off <= BEND * d && simple) && std::env::var("FORME_SNAP_DEBUG").is_ok() {
                    eprintln!("no snap {p} -> {q}: face {fi} ({} corners) off its plane {off:.4} of {d:.4}, simple {simple}", f.outer().len());
                }
                off <= BEND * d && simple
            })
        })
    });
    if want.is_empty() {
        return 0;
    }
    let mut order: Vec<(u32, u32, f64)> = want.into_iter().map(|(p, (q, d))| (p, q, d)).collect();
    order.sort_by(|a, b| a.2.total_cmp(&b.2).then(a.0.cmp(&b.0)));
    if std::env::var("FORME_SNAP_DEBUG").is_ok() {
        for &(p, q, d) in &order {
            let (a, b) = (m.pos[p as usize], m.pos[q as usize]);
            eprintln!("snap {p} [{:.3}, {:.3}, {:.3}] -> {q} [{:.3}, {:.3}, {:.3}] d {d:.4} spacing {:.4}", a.x, a.y, a.z, b.x, b.y, b.z, spacing[&q]);
        }
    }
    let snapped = |m: &Mesh, map: &HashMap<u32, u32>| -> Mesh {
        let mut out = m.clone();
        for f in &mut out.faces {
            for l in &mut f.loops {
                for v in l.iter_mut() {
                    if let Some(&q) = map.get(v) {
                        *v = q;
                    }
                }
            }
        }
        out.tidy();
        out
    };
    let good = |m: &Mesh| -> bool {
        let r = crate::mesh::check(m);
        // and no face touching itself (a point twice in its loops)
        let simple = m.faces.iter().all(|f| {
            let mut seen = crate::HashSet::default();
            f.loops.iter().flatten().all(|&v| seen.insert(v))
        });
        r.open == 0 && r.bad == 0 && r.degenerate == 0 && r.zero == 0 && simple
    };
    if !good(m) {
        return 0;
    }
    // all at once, else one by one, keeping each that leaves a good solid
    let all: HashMap<u32, u32> = order.iter().map(|&(p, q, _)| (p, q)).collect();
    let mut out = snapped(m, &all);
    let mut n = all.len();
    if !good(&out) {
        let mut map: HashMap<u32, u32> = HashMap::default();
        for &(p, q, _) in &order {
            map.insert(p, q);
            if !good(&snapped(m, &map)) {
                map.remove(&p);
            }
        }
        n = map.len();
        out = snapped(m, &map);
    }
    if n == 0 {
        return 0;
    }
    out.compact();
    out.dissolve_collinear(1e-9 * size.max(1.0));
    *m = out;
    n
}
