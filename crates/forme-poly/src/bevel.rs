//! Bevel: edges cut by a width, rounded in segments (or a flat chamfer),
//! on any polygons, n-gons and faces with holes alike.
//!
//! The work is done vertex by vertex, round the fan of faces about each
//! point (found from the loops, so a hole's rim is a fan like any other).
//! Each point's new places are written `v + w · d` (d fixed for the point),
//! so the width is clamped exactly where two of them would meet:
//! - an edge not bevelled next to a bevelled one: a point slid along it,
//!   where the bevelled edge's offset line crosses it;
//! - between two bevelled edges in one face: their offset lines' crossing.
//! Each bevelled edge becomes a strip of `segments` faces whose profile
//! across is a circular arc (a rational quadratic tangent to both faces) or
//! a straight line (chamfer). At a point where the strips meet: two in line
//! share their profile (a mitre), one ending against one face lays its
//! profile in that face, otherwise a corner face closes the gap (an n-gon;
//! with several segments its middle is filled round a centre put on the
//! round: quads when the count is even, else triangles).

use crate::mesh::{check, ekey, Corner, Face, Mesh, Topo};
use glam::DVec3;
use crate::{HashMap, HashSet};

#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct BevelOptions {
    pub width: f64,
    pub segments: usize,
    /// Flat rows instead of a round profile.
    pub chamfer: bool,
    /// Maya's Offset as Fraction: the width stops, the same everywhere,
    /// where the first point would run out of room, instead of narrowing
    /// there alone (a local clamp draws the rows into a point: a fan).
    #[serde(default)]
    pub stop: bool,
    /// Support loops first (Romain's old Maya script, ShapeShifter): a
    /// flat strip of twice the width on each side of every edge, the edge
    /// kept, then the bevel inside it; its ends always meet the strips'
    /// rungs, never a rim running on nearly in line.
    #[serde(default)]
    pub support: bool,
}

impl Default for BevelOptions {
    fn default() -> Self {
        BevelOptions { width: 1.0, segments: 1, chamfer: false, stop: false, support: false }
    }
}

pub struct BevelOut {
    pub mesh: Mesh,
    /// The width made (smaller than asked when clamped).
    pub width: f64,
    pub clamped: bool,
    /// The new faces' ids: strips, then corners.
    pub new_faces: Vec<u32>,
    /// Edges left sharp: where no width worked (the result folded or
    /// crossed itself there even very thin: a tangent contact, a sliver).
    pub left_sharp: usize,
    /// Each strip face's edge, as the ids of the two faces it lay between.
    pub parents: HashMap<u32, (u32, u32)>,
    /// Each corner face's point: the ids of the faces that met there.
    pub corners: HashMap<u32, Vec<u32>>,
}

/// One go at the bevel with each point's width capped by `limit`.
struct Pass {
    mesh: Mesh,
    width: f64,
    clamped: bool,
    new_faces: Vec<u32>,
    /// Each point's old point (new points: the point whose fan made them).
    born: Vec<u32>,
    /// The width each old point was given.
    widths: HashMap<u32, f64>,
    /// Each strip face's edge, as its two faces' ids.
    parents: HashMap<u32, (u32, u32)>,
    /// Each corner face's point, as the ids of the faces round it.
    corners: HashMap<u32, Vec<u32>>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Item {
    /// The point on edge i (or v itself when nothing slides it).
    Slot(usize),
    /// The point between bevelled edges i and i + 1 in corner i's face.
    Q(usize),
}

/// One fan of faces round a point.
struct Fan {
    v: u32,
    /// Corner i: in face F_i, between edge i (v → a_i, a_i before v in
    /// F_i's loop) and edge i + 1 (v → b_i, after v).
    corners: Vec<Corner>,
    /// a_i for each edge i (u_i: the edge's other end).
    ends: Vec<u32>,
    normals: Vec<DVec3>,
}

/// The fans round each point (a point where two solids touch has two).
fn fans(m: &Mesh) -> Vec<Fan> {
    let mut at: HashMap<u32, Vec<Corner>> = HashMap::default();
    for (fi, f) in m.faces.iter().enumerate() {
        for (li, l) in f.loops.iter().enumerate() {
            for i in 0..l.len() {
                at.entry(l[i]).or_default().push(Corner { face: fi as u32, lp: li as u32, i: i as u32 });
            }
        }
    }
    let prev_next = |c: &Corner| -> (u32, u32) {
        let l = &m.faces[c.face as usize].loops[c.lp as usize];
        let n = l.len();
        (l[(c.i as usize + n - 1) % n], l[(c.i as usize + 1) % n])
    };
    let mut out = Vec::new();
    let mut keys: Vec<u32> = at.keys().copied().collect();
    keys.sort_unstable();
    for v in keys {
        let cs = &at[&v];
        let mut by_prev: HashMap<u32, usize> = HashMap::default();
        for (k, c) in cs.iter().enumerate() {
            by_prev.insert(prev_next(c).0, k);
        }
        let mut used = vec![false; cs.len()];
        for start in 0..cs.len() {
            if used[start] {
                continue;
            }
            let mut order = Vec::new();
            let mut k = start;
            let mut closed = false;
            loop {
                if used[k] {
                    closed = k == start;
                    break;
                }
                used[k] = true;
                order.push(k);
                let (_, b) = prev_next(&cs[k]);
                match by_prev.get(&b) {
                    Some(&n) => k = n,
                    None => break,
                }
            }
            let corners: Vec<Corner> = order.iter().map(|&k| cs[k]).collect();
            let ends: Vec<u32> = corners.iter().map(|c| prev_next(c).0).collect();
            let normals = corners.iter().map(|c| m.face_normal(c.face as usize)).collect();
            if closed {
                out.push(Fan { v, corners, ends, normals });
            } else {
                // an open fan (a border): marked by no normals; left as it is
                out.push(Fan { v, corners, ends, normals: Vec::new() });
            }
        }
    }
    out
}

fn profile_points(l: DVec3, r: DVec3, mid: DVec3, seg: usize, chamfer: bool) -> Vec<DVec3> {
    if seg <= 1 {
        return vec![l, r];
    }
    if chamfer {
        return (0..=seg).map(|k| l.lerp(r, k as f64 / seg as f64)).collect();
    }
    let (a, b) = (l - mid, r - mid);
    let beta = a.angle_between(b);
    if !beta.is_finite() || a.length() < 1e-12 || b.length() < 1e-12 || beta > std::f64::consts::PI - 1e-6 {
        return (0..=seg).map(|k| l.lerp(r, k as f64 / seg as f64)).collect();
    }
    let w = (beta * 0.5).sin();
    let eval = |t: f64| {
        let (b0, b1, b2) = ((1.0 - t) * (1.0 - t), 2.0 * t * (1.0 - t) * w, t * t);
        (l * b0 + mid * b1 + r * b2) / (b0 + b1 + b2)
    };
    // even steps along the arc
    let n = 96;
    let dense: Vec<DVec3> = (0..=n).map(|k| eval(k as f64 / n as f64)).collect();
    let mut acc = vec![0.0];
    for k in 1..=n {
        acc.push(acc[k - 1] + (dense[k] - dense[k - 1]).length());
    }
    let total = acc[n].max(1e-300);
    let mut out = vec![l];
    let mut j = 0;
    for k in 1..seg {
        let s = total * k as f64 / seg as f64;
        while j + 1 < n && acc[j + 1] < s {
            j += 1;
        }
        let f = ((s - acc[j]) / (acc[j + 1] - acc[j]).max(1e-300)).clamp(0.0, 1.0);
        // on the arc itself (between two samples the chord lies inside it)
        out.push(eval((j as f64 + f) / n as f64));
    }
    out.push(r);
    out
}

/// Bevels these edges (pairs of vertex indices, either way round).
///
/// In stages where convex and concave edges meet: at a point where one
/// edge turns the other way from two or more others (a pocket's upright
/// corner under its rim, a boss's upright edge over its foot), that one
/// is made first and the others then run round what it left, as a CAD
/// fillet does (the rim follows the rounded corner). Each stage is a
/// bevel of its own on what the one before made, its edges found again
/// by their faces' ids and their line, and the run goes on along the end
/// of an earlier stage's strip. A corner whose edges all turn one way is
/// kept in one stage (its patch); where the stages would then go round
/// in a circle (a rail lying flush with the part's bottom), its last
/// stage takes two of its edges at least. `FORME_BEVEL_NO_STAGES=1`: all
/// at once, as before.
pub fn bevel(m: &Mesh, edges: &[(u32, u32)], opt: BevelOptions) -> Result<BevelOut, String> {
    // edges between two faces of one plane (an inset's diagonals picked
    // with a rectangle, Romain 5 Dec.) have nothing to round: left out,
    // so they do not hold back the edges round them
    let topo = m.topo();
    let flat = |&(a, b): &(u32, u32)| match (topo.half.get(&(a, b)), topo.half.get(&(b, a))) {
        (Some(c), Some(d)) => m.face_normal(c.face as usize).dot(m.face_normal(d.face as usize)) > (0.5f64).to_radians().cos(),
        _ => false,
    };
    let kept: Vec<(u32, u32)> = edges.iter().copied().filter(|e| !flat(e)).collect();
    if kept.is_empty() && !edges.is_empty() {
        return Err("those edges lie between faces of one plane: nothing to round".into());
    }
    // an open part (a face deleted, a plane): its holes are closed for
    // the bevel by one face each, taken away after, so an edge ending on
    // the border slides along it as it would along any edge (Maya's and
    // Blender's do); an edge on the border itself stays as it is
    let holes = crate::edit::borders(m, None);
    if !holes.is_empty() && !kept.is_empty() {
        let mut mc = m.clone();
        let fill: HashSet<u32> = crate::edit::fill_holes(&mut mc, None).into_iter().collect();
        let on_border: HashSet<(u32, u32)> = holes.iter().flat_map(|l| (0..l.len()).map(move |i| ekey(l[i], l[(i + 1) % l.len()]))).collect();
        let inner: Vec<(u32, u32)> = kept.iter().copied().filter(|&(a, b)| !on_border.contains(&ekey(a, b))).collect();
        if inner.is_empty() {
            return Err("those edges are on the open border: nothing to round".into());
        }
        let mut o = bevel_any(&mc, &inner, opt)?;
        o.mesh.faces.retain(|f| !fill.contains(&f.id));
        o.mesh.compact();
        o.new_faces.retain(|id| !fill.contains(id));
        o.left_sharp += kept.len() - inner.len();
        return Ok(o);
    }
    bevel_any(m, &kept, opt)
}

fn bevel_any(m: &Mesh, edges: &[(u32, u32)], opt: BevelOptions) -> Result<BevelOut, String> {
    if opt.support {
        return bevel_supported(m, edges, opt);
    }
    // the short edges welded first, and the points lying just inside the
    // strip's reach pushed out of it; each tried, the best kept (fewest
    // edges left sharp, then the widest, then the fewest triangles; on a
    // tie the welded one, then the plain one)
    let welded = weld_short(m, edges, opt.width);
    let base: (&Mesh, &[(u32, u32)]) = match &welded {
        Some((wm, we)) => (wm, we),
        None => (m, edges),
    };
    // triangles the bevel made (a weld may leave one in the part: a facet
    // that lost a corner; it is not the strip's)
    let tri_count = |m: &Mesh| m.faces.iter().filter(|f| f.loops.len() == 1 && f.loops[0].len() == 3).count();
    let tris_in = |o: &BevelOut, from: usize| tri_count(&o.mesh).saturating_sub(from);
    let mut tries: Vec<Result<BevelOut, String>> = Vec::new();
    let mut froms: Vec<usize> = Vec::new();
    tries.push(bevel_staged(base.0, base.1, opt));
    froms.push(tri_count(base.0));
    // as asked, nothing left sharp, no triangle: nothing else to try
    if let Ok(o) = &tries[0] {
        if !o.clamped && o.left_sharp == 0 && tris_in(o, froms[0]) == 0 && std::env::var("FORME_BEVEL_TRY").is_err() {
            return tries.swap_remove(0);
        }
    }
    if welded.is_some() {
        tries.push(bevel_staged(m, edges, opt));
        froms.push(tri_count(m));
    }
    if let Some(pm) = push_out(base.0, base.1, opt.width) {
        tries.push(bevel_staged(&pm, base.1, opt));
        froms.push(tri_count(&pm));
    }
    let better = |a: &BevelOut, fa: usize, b: &BevelOut, fb: usize| -> bool {
        if a.left_sharp != b.left_sharp {
            return a.left_sharp < b.left_sharp;
        }
        if (a.width - b.width).abs() > 1e-6 * opt.width.max(1e-12) {
            return a.width > b.width;
        }
        tris_in(a, fa) < tris_in(b, fb)
    };
    let mut best: Option<usize> = None;
    for (i, t) in tries.iter().enumerate() {
        if let Ok(o) = t {
            if best.map_or(true, |b| better(o, froms[i], tries[b].as_ref().unwrap(), froms[b])) {
                best = Some(i);
            }
        }
    }
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        for (i, t) in tries.iter().enumerate() {
            match t {
                Ok(o) => eprintln!("bevel try {i}: width {:.4} sharp {} triangles {}", o.width, o.left_sharp, tris_in(o, froms[i])),
                Err(e) => eprintln!("bevel try {i}: {e}"),
            }
        }
    }
    if let Some(k) = std::env::var("FORME_BEVEL_TRY").ok().and_then(|v| v.parse::<usize>().ok()).filter(|&k| k < tries.len()) {
        return tries.swap_remove(k);
    }
    match best {
        Some(i) => tries.swap_remove(i),
        None => tries.swap_remove(0),
    }
}

/// Points of a face next to a picked edge that lie inside the strip's
/// reach (a row of the part running along a rim, Romain's slots of
/// 4 déc.: a cylinder's row 0.028 from the rim under a 0.029 bevel) are
/// pushed out of it in their face, square to the edge, to 1.25 widths:
/// the strip then has room without crossing them, and the face keeps its
/// points (moved by a few hundredths of the width). Only points between
/// the edge's ends and further than 0.4 widths (closer ones are welded or
/// left). `FORME_BEVEL_PUSH=0` turns it off.
fn push_out(m: &Mesh, edges: &[(u32, u32)], width: f64) -> Option<Mesh> {
    if std::env::var("FORME_BEVEL_PUSH").is_ok_and(|v| v == "0") || !(width > 0.0) {
        return None;
    }
    let on: HashSet<u32> = edges.iter().flat_map(|&(a, b)| [a, b]).collect();
    let mut count: HashMap<u32, usize> = HashMap::default();
    for &(a, b) in edges {
        *count.entry(a).or_default() += 1;
        *count.entry(b).or_default() += 1;
    }
    let topo = m.topo();
    let target = 1.25 * width;
    // each face's picked edges
    let mut of_face: HashMap<u32, Vec<(u32, u32)>> = HashMap::default();
    for &(a, b) in edges {
        for h in [(a, b), (b, a)] {
            if let Some(c) = topo.half.get(&h) {
                of_face.entry(c.face).or_default().push((a, b));
            }
        }
    }
    let mut out = m.clone();
    let mut moved = 0;
    let mut faces: Vec<u32> = of_face.keys().copied().collect();
    faces.sort_unstable();
    for fi in faces {
        let es = &of_face[&fi];
        for l in &m.faces[fi as usize].loops {
            for &v in l {
                if on.contains(&v) {
                    continue;
                }
                let q = out.pos[v as usize];
                // the nearest point on the face's picked edges
                let mut near: Option<(f64, DVec3, Option<u32>)> = None;
                for &(a, b) in es {
                    let (pa, pb) = (out.pos[a as usize], out.pos[b as usize]);
                    let ab = pb - pa;
                    let len2 = ab.length_squared();
                    if len2 <= 0.0 {
                        continue;
                    }
                    let t = ((q - pa).dot(ab) / len2).clamp(0.0, 1.0);
                    let foot = pa + ab * t;
                    let d = (q - foot).length();
                    let end = if t <= 0.0 { Some(a) } else if t >= 1.0 { Some(b) } else { None };
                    if near.map_or(true, |n| d < n.0) {
                        near = Some((d, foot, end));
                    }
                }
                let Some((d, foot, end)) = near else { continue };
                // nearest at a run's end: the strip ends there, nothing to make room for
                if end.is_some_and(|e| count.get(&e).copied().unwrap_or(0) < 2) {
                    continue;
                }
                if d >= target || d <= 0.4 * width {
                    continue;
                }
                out.pos[v as usize] = foot + (q - foot) / d * target;
                moved += 1;
            }
        }
    }
    // a long edge of such a face passing close to the run (its ends far
    // away, the row of a cylinder along a slot): moved whole, by what it
    // lacks, when that is under 0.3 widths
    let mut faces: Vec<u32> = of_face.keys().copied().collect();
    faces.sort_unstable();
    let mut shifted: HashSet<u32> = HashSet::default();
    for fi in faces {
        let es = &of_face[&fi];
        // the run's points inside this face's picked edges
        let pts: Vec<u32> = es.iter().flat_map(|&(a, b)| [a, b]).filter(|v| count.get(v).copied().unwrap_or(0) >= 2).collect();
        if pts.is_empty() {
            continue;
        }
        for l in &m.faces[fi as usize].loops {
            for i in 0..l.len() {
                let (c, d) = (l[i], l[(i + 1) % l.len()]);
                if on.contains(&c) || on.contains(&d) || shifted.contains(&c) || shifted.contains(&d) {
                    continue;
                }
                let (pc, pd) = (out.pos[c as usize], out.pos[d as usize]);
                let cd = pd - pc;
                let len2 = cd.length_squared();
                if len2 <= 0.0 {
                    continue;
                }
                let mut near: Option<(f64, DVec3)> = None;
                for &v in &pts {
                    let q = out.pos[v as usize];
                    let t = (q - pc).dot(cd) / len2;
                    if !(0.0..=1.0).contains(&t) {
                        continue;
                    }
                    let foot = pc + cd * t;
                    let dd = (foot - q).length();
                    if near.map_or(true, |n| dd < n.0) {
                        near = Some((dd, (foot - q) / dd.max(1e-300)));
                    }
                }
                let Some((dd, dir)) = near else { continue };
                if dd >= target || dd <= 0.4 * width || target - dd > 0.3 * width {
                    continue;
                }
                let shift = dir * (target - dd);
                out.pos[c as usize] += shift;
                out.pos[d as usize] += shift;
                shifted.insert(c);
                shifted.insert(d);
                moved += 2;
            }
        }
    }
    if moved == 0 {
        return None;
    }
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        eprintln!("push: {moved} points pushed out of the strip (to {target:.4})");
    }
    Some(out)
}

thread_local! {
    static SUPPORT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// While the support strips are made (`bevel_supported`): each profile is
/// its edge's point itself, so a strip's middle line is the edge.
fn support_pass() -> bool {
    SUPPORT.with(|c| c.get())
}

/// Romain's old Maya script (AMTools ShapeShifter): a support strip of
/// twice the width laid on each side of every edge first (flat, the edge
/// kept as its middle line: the faces round it get their holding loops),
/// then the bevel asked made inside it. Its strip then ends on the
/// support strip's rungs, square to it, wherever the part's own rims
/// near its ends run (a boolean's sliver, a rim going on nearly in
/// line). When the strips cannot be made, the plain bevel.
fn bevel_supported(m: &Mesh, edges: &[(u32, u32)], opt: BevelOptions) -> Result<BevelOut, String> {
    let plain = BevelOptions { support: false, ..opt };
    let sopt = BevelOptions { width: 2.0 * opt.width, segments: 2, chamfer: true, support: false, ..opt };
    SUPPORT.with(|c| c.set(true));
    let strips = bevel(m, edges, sopt);
    SUPPORT.with(|c| c.set(false));
    let Ok(st) = strips else {
        return bevel(m, edges, plain);
    };
    // the edges again: the strips' middle lines, along the edges picked
    let segs: Vec<(DVec3, DVec3)> = edges.iter().map(|&(a, b)| (m.pos[a as usize], m.pos[b as usize])).collect();
    let tol = 0.2 * opt.width;
    let t = st.mesh.topo();
    let es: Vec<(u32, u32)> = t
        .edges
        .iter()
        .copied()
        .filter(|&(a, b)| {
            let (pa, pb) = (st.mesh.pos[a as usize], st.mesh.pos[b as usize]);
            // both ends on an edge picked (a welded one may have moved a
            // little), along it
            let d = (pb - pa).normalize_or_zero();
            segs.iter().any(|&(x, y)| {
                let xy = y - x;
                let off = |p: DVec3| {
                    let u = ((p - x).dot(xy) / xy.length_squared().max(1e-300)).clamp(0.0, 1.0);
                    (x + xy * u - p).length()
                };
                off(pa) <= tol && off(pb) <= tol && d.dot(xy.normalize_or_zero()).abs() > 0.9
            })
        })
        .collect();
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        for &(a, b) in edges {
            eprintln!("  support picked {:.3} {:.3}", m.pos[a as usize], m.pos[b as usize]);
        }
        for &(a, b) in &es {
            eprintln!("  support found {:.3} {:.3}", st.mesh.pos[a as usize], st.mesh.pos[b as usize]);
        }
    }
    if es.is_empty() {
        return bevel(m, edges, plain);
    }
    let Ok(mut o) = bevel(&st.mesh, &es, plain) else {
        return bevel(m, edges, plain);
    };
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        eprintln!("support: strips {} w {:.4} clamped {} sharp {}, {} of {} edges found again; bevel w {:.4} clamped {} sharp {}", st.mesh.faces.len(), st.width, st.clamped, st.left_sharp, es.len(), edges.len(), o.width, o.clamped, o.left_sharp);
    }
    let made: HashSet<u32> = o.mesh.faces.iter().map(|f| f.id).collect();
    let mut nf: Vec<u32> = st.new_faces.into_iter().filter(|id| made.contains(id)).collect();
    nf.extend(o.new_faces);
    o.new_faces = nf;
    o.left_sharp += st.left_sharp;
    // where the strips leave the bevel inside them worse off than the plain
    // bevel (a run ending on a rim that goes on nearly in line: the strip's
    // end is a sliver there), the plain bevel
    if let Ok(p) = bevel(m, edges, plain) {
        if p.left_sharp < o.left_sharp || (o.clamped && !p.clamped) {
            if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
                eprintln!("support: worse than the plain bevel, plain kept");
            }
            return Ok(p);
        }
    }
    // (the strips narrower than twice the width say nothing: the bevel
    // inside them is what was asked, or says so itself)
    Ok(o)
}

fn bevel_staged(m: &Mesh, edges: &[(u32, u32)], opt: BevelOptions) -> Result<BevelOut, String> {
    let dbg = std::env::var("FORME_BEVEL_DEBUG").is_ok();
    let sel: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    let levels = if std::env::var("FORME_BEVEL_NO_STAGES").is_ok() { Vec::new() } else { levels_of(m, &sel) };
    if levels.len() <= 1 {
        return bevel_one(m, edges, opt);
    }
    let topo = m.topo();
    let ids_of = |mm: &Mesh, t: &Topo, a: u32, b: u32| -> Option<(u32, u32)> {
        let (c, d) = (t.half.get(&(a, b))?, t.half.get(&(b, a))?);
        Some(ekey(mm.faces[c.face as usize].id, mm.faces[d.face as usize].id))
    };
    // each stage's edges as first picked: their faces' ids and their ends
    let lines: Vec<Vec<((u32, u32), DVec3, DVec3)>> = levels
        .iter()
        .map(|l| l.iter().filter_map(|&(a, b)| Some((ids_of(m, &topo, a, b)?, m.pos[a as usize], m.pos[b as usize]))).collect())
        .collect();
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let eps = 1e-6 * size;
    let on_segment = |p: DVec3, a: DVec3, b: DVec3| -> bool {
        let ab = b - a;
        let t = ((p - a).dot(ab) / ab.length_squared().max(1e-300)).clamp(0.0, 1.0);
        (a + ab * t - p).length() <= eps
    };
    let mut cur = m.clone();
    let mut out = BevelOut { mesh: Mesh::new(), width: opt.width, clamped: false, new_faces: Vec::new(), left_sharp: 0, parents: HashMap::default(), corners: HashMap::default() };
    let mut made_any = false;
    let mut last_err = String::new();
    for (k, list) in lines.iter().enumerate() {
        let by_pair: HashMap<(u32, u32), Vec<(DVec3, DVec3)>> = list.iter().fold(HashMap::default(), |mut h, &(p, a, b)| {
            h.entry(p).or_default().push((a, b));
            h
        });
        let t = cur.topo();
        let mut es: Vec<(u32, u32)> = Vec::new();
        for &(a, b) in &t.edges {
            let Some((c, d)) = t.half.get(&(a, b)).zip(t.half.get(&(b, a))) else { continue };
            let (i1, i2) = (cur.faces[c.face as usize].id, cur.faces[d.face as usize].id);
            let (pa, pb) = (cur.pos[a as usize], cur.pos[b as usize]);
            let mid = (pa + pb) * 0.5;
            // what is left of an edge picked for this stage
            let mut hit = by_pair.get(&ekey(i1, i2)).is_some_and(|l| l.iter().any(|&(x, y)| on_segment(mid, x, y)));
            // or the end of an earlier stage's strip, in a face whose edge
            // with one of the strip's two faces is of this stage and ended
            // there: the run goes on round it
            if !hit && k > 0 {
                for (s, g) in [(i1, i2), (i2, i1)] {
                    let Some(&(p1, p2)) = out.parents.get(&s) else { continue };
                    // the face itself, or for a corner's face those that
                    // met at its point (the corner stands for them there)
                    let one = [g];
                    let gs: &[u32] = match out.corners.get(&g) {
                        Some(l) => l,
                        None => &one,
                    };
                    let near = 3.0 * opt.width + eps;
                    hit = gs.iter().any(|&g| {
                        g != p1
                            && g != p2
                            && !out.parents.contains_key(&g)
                            && [p1, p2].iter().any(|&p| by_pair.get(&ekey(p, g)).is_some_and(|l| l.iter().any(|&(x, y)| (x - mid).length() <= near || (y - mid).length() <= near)))
                    });
                    if hit {
                        break;
                    }
                }
            }
            if hit {
                es.push((a, b));
            }
        }
        if dbg {
            eprintln!("bevel stage {k}: {} edges picked, {} on the mesh now", list.len(), es.len());
        }
        if es.is_empty() {
            out.left_sharp += list.len();
            continue;
        }
        match bevel_one(&cur, &es, opt) {
            Ok(o) => {
                cur = o.mesh;
                out.width = out.width.min(o.width);
                out.clamped |= o.clamped;
                out.new_faces.extend(o.new_faces);
                out.left_sharp += o.left_sharp;
                out.parents.extend(o.parents);
                out.corners.extend(o.corners);
                made_any = true;
            }
            Err(e) => {
                if dbg {
                    eprintln!("bevel stage {k}: {e}");
                }
                out.left_sharp += list.len();
                last_err = e;
            }
        }
    }
    if !made_any {
        return Err(last_err);
    }
    let made: HashSet<u32> = cur.faces.iter().map(|f| f.id).collect();
    out.new_faces.retain(|id| made.contains(id));
    out.mesh = cur;
    Ok(out)
}

/// The picked edges whose strip would fold over on a face: where the run
/// turns towards that face at both its ends (a short edge cutting a
/// corner, Romain's notch floor of 4 déc.: 0.10 mm between two 45° turns
/// under a 0.17 mm bevel), each end's mitre takes w tan(turn / 2) of it
/// on that face, and when the two take more than the edge is long its
/// row runs backwards there. Such an edge is made one point first, so
/// the strips of its neighbours meet in one mitre (as a polygon offset
/// drops an edge that shrinks to nothing).
fn folded_edges(m: &Mesh, edges: &[(u32, u32)], width: f64) -> HashSet<(u32, u32)> {
    let picked: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    let mut out = HashSet::default();
    for (fi, f) in m.faces.iter().enumerate() {
        let n = m.face_normal(fi);
        for l in &f.loops {
            let k = l.len();
            if k < 3 {
                continue;
            }
            for i in 0..k {
                let (a, b) = (l[i], l[(i + 1) % k]);
                if !picked.contains(&ekey(a, b)) {
                    continue;
                }
                let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
                let len = (pb - pa).length();
                if len <= 1e-12 {
                    continue;
                }
                let d = (pb - pa) / len;
                // the mitre each picked neighbour takes at a turn towards the face
                let take = |prev: DVec3, next: DVec3| -> f64 {
                    let turn = n.dot(prev.cross(next));
                    if turn <= 0.0 {
                        return 0.0;
                    }
                    let ang = prev.angle_between(next);
                    if !(ang.is_finite()) || ang >= std::f64::consts::FRAC_PI_2 * 1.9 {
                        return 0.0;
                    }
                    width * (ang * 0.5).tan()
                };
                let p = l[(i + k - 1) % k];
                let q = l[(i + 2) % k];
                let mut need = 0.0;
                if picked.contains(&ekey(p, a)) {
                    need += take((pa - m.pos[p as usize]).normalize_or_zero(), d);
                }
                if picked.contains(&ekey(b, q)) {
                    need += take(d, (m.pos[q as usize] - pb).normalize_or_zero());
                }
                if std::env::var("FORME_BEVEL_DEBUG").is_ok() && need > 0.0 {
                    eprintln!("fold? edge {a}-{b} on face {fi}: len {len:.4}, mitres take {need:.4}");
                }
                if need > len {
                    out.insert(ekey(a, b));
                }
            }
        }
    }
    out
}

/// Edges much shorter than the width with an end on the bevel (a
/// boolean's sliver where a hole's rim crosses a round's rows, Romain's
/// rim of 4 déc.: 0.03 mm under a 0.54 mm bevel) are made one point
/// first, as Maya's merge and Blender's Remove Doubles do: such an edge
/// held its strip down to its own length there. The point kept is the one
/// with more edges (it stays where it is, on every face round it); the
/// other's faces take it. Nothing is welded when the result would not be
/// a clean closed surface. `FORME_BEVEL_WELD` = the fraction of the width
/// (0.1; 0: never).
fn weld_short(m: &Mesh, edges: &[(u32, u32)], width: f64) -> Option<(Mesh, Vec<(u32, u32)>)> {
    let frac = std::env::var("FORME_BEVEL_WELD").ok().and_then(|v| v.parse::<f64>().ok()).unwrap_or(0.25);
    let tol = frac * width;
    if tol <= 0.0 {
        return None;
    }
    let on: HashSet<u32> = edges.iter().flat_map(|&(a, b)| [a, b]).collect();
    let topo = m.topo();
    let folded = folded_edges(m, edges, width);
    let mut short: Vec<(f64, u32, u32)> = topo
        .edges
        .iter()
        .filter(|&&(a, b)| on.contains(&a) || on.contains(&b))
        .map(|&(a, b)| ((m.pos[a as usize] - m.pos[b as usize]).length(), a, b))
        .filter(|&(l, a, b)| l < tol || folded.contains(&ekey(a, b)))
        .collect();
    if short.is_empty() {
        return None;
    }
    short.sort_by(|x, y| x.partial_cmp(y).unwrap());
    let mut degree: HashMap<u32, usize> = HashMap::default();
    for &(a, b) in &topo.edges {
        *degree.entry(a).or_default() += 1;
        *degree.entry(b).or_default() += 1;
    }
    let mut to: Vec<u32> = (0..m.pos.len() as u32).collect();
    fn root(to: &mut [u32], mut v: u32) -> u32 {
        while to[v as usize] != v {
            let n = to[to[v as usize] as usize];
            to[v as usize] = n;
            v = n;
        }
        v
    }
    let mut merged = 0;
    for &(_, a, b) in &short {
        let (ra, rb) = (root(&mut to, a), root(&mut to, b));
        if ra == rb {
            continue;
        }
        // a chain of short edges must not walk a point further than tol
        // (an edge whose strip folds over may go up to its own length)
        let reach = if folded.contains(&ekey(a, b)) { (m.pos[a as usize] - m.pos[b as usize]).length() + tol } else { tol };
        if (m.pos[ra as usize] - m.pos[rb as usize]).length() >= reach {
            continue;
        }
        let (keep, gone) = if degree[&ra] > degree[&rb] || (degree[&ra] == degree[&rb] && ra < rb) { (ra, rb) } else { (rb, ra) };
        to[gone as usize] = keep;
        merged += 1;
        if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
            let (k, g) = (m.pos[keep as usize], m.pos[gone as usize]);
            eprintln!("weld {gone} [{:.3} {:.3} {:.3}] onto {keep} [{:.3} {:.3} {:.3}]", g.x, g.y, g.z, k.x, k.y, k.z);
        }
    }
    if merged == 0 {
        return None;
    }
    // a point made of an edge that folded goes where the picked edges on
    // either side of it would meet (their lines' nearest approach): the
    // faces along those edges stay on their planes, the run turns there in
    // one mitre
    let picked: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    let mut target: HashMap<u32, DVec3> = HashMap::default();
    for f in &m.faces {
        for l in &f.loops {
            let k = l.len();
            for i in 0..k {
                let (a, b) = (l[i], l[(i + 1) % k]);
                if !folded.contains(&ekey(a, b)) {
                    continue;
                }
                let g = root(&mut to, a);
                if g != root(&mut to, b) || target.contains_key(&g) {
                    continue;
                }
                // the edge entering the group, and the one leaving it
                let mut enter = None;
                for s in 1..k {
                    let j = (i + k - s) % k;
                    if root(&mut to, l[j]) != g {
                        let e = (l[j], l[(j + 1) % k]);
                        enter = picked.contains(&ekey(e.0, e.1)).then_some(e);
                        break;
                    }
                }
                let mut leave = None;
                for s in 1..k {
                    let j = (i + 1 + s) % k;
                    if root(&mut to, l[j]) != g {
                        let e = (l[(j + k - 1) % k], l[j]);
                        leave = picked.contains(&ekey(e.0, e.1)).then_some(e);
                        break;
                    }
                }
                let (Some(e1), Some(e2)) = (enter, leave) else { continue };
                let (p1, d1) = (m.pos[e1.0 as usize], m.pos[e1.1 as usize] - m.pos[e1.0 as usize]);
                let (p2, d2) = (m.pos[e2.0 as usize], m.pos[e2.1 as usize] - m.pos[e2.0 as usize]);
                // nearest points of the two lines
                let r = p1 - p2;
                let (aa, bb, cc, dd, ee) = (d1.dot(d1), d1.dot(d2), d2.dot(d2), d1.dot(r), d2.dot(r));
                let den = aa * cc - bb * bb;
                if den <= 1e-12 * aa * cc {
                    continue;
                }
                let s1 = (bb * ee - cc * dd) / den;
                let s2 = (aa * ee - bb * dd) / den;
                let t = ((p1 + d1 * s1) + (p2 + d2 * s2)) * 0.5;
                // not far from the points it replaces
                let span = (m.pos[a as usize] - m.pos[b as usize]).length() + tol;
                let members: Vec<u32> = (0..m.pos.len() as u32).filter(|&v| root(&mut to, v) == g).collect();
                if members.iter().all(|&v| (m.pos[v as usize] - t).length() <= 2.0 * span) {
                    target.insert(g, t);
                }
            }
        }
    }
    let mut out = m.clone();
    for (&g, &t) in &target {
        if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
            eprintln!("weld: point {g} put where its neighbours meet [{:.3} {:.3} {:.3}]", t.x, t.y, t.z);
        }
        out.pos[g as usize] = t;
    }
    for f in &mut out.faces {
        for l in &mut f.loops {
            for v in l.iter_mut() {
                *v = root(&mut to, *v);
            }
        }
    }
    let dbg = std::env::var("FORME_BEVEL_DEBUG").is_ok();
    out.tidy();
    // a clean closed surface still: every face kept (a face that shrank to
    // a sliver may go, a face never splits into more), every half-edge
    // once and with its twin
    if out.faces.len() > m.faces.len() || m.faces.len() - out.faces.len() > merged {
        if dbg {
            eprintln!("weld: refused, {} faces became {}", m.faces.len(), out.faces.len());
        }
        return None;
    }
    let mut half: HashSet<(u32, u32)> = HashSet::default();
    for f in &out.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                if !half.insert((l[i], l[(i + 1) % l.len()])) {
                    if dbg {
                        eprintln!("weld: refused, a half-edge twice");
                    }
                    return None;
                }
            }
        }
    }
    if half.iter().any(|&(a, b)| !half.contains(&(b, a))) {
        if dbg {
            eprintln!("weld: refused, an open edge");
        }
        return None;
    }
    let mut es: Vec<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(root(&mut to, a), root(&mut to, b))).filter(|&(a, b)| a != b).collect();
    es.sort_unstable();
    es.dedup();
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        eprintln!("weld: {merged} short edges made one point (under {tol:.3})");
    }
    Some((out, es))
}

/// The picked edges in the order to make them: stage 0 first. One stage
/// (or none) when no point has one edge turning against two or more.
fn levels_of(m: &Mesh, sel: &HashSet<(u32, u32)>) -> Vec<Vec<(u32, u32)>> {
    let Runs { runs, .. } = runs_of(m, sel);
    let mut run_of: HashMap<(u32, u32), usize> = HashMap::default();
    let mut turn: Vec<Turn> = Vec::new();
    for (i, (r, t)) in runs.iter().enumerate() {
        for &e in r {
            run_of.insert(e, i);
        }
        turn.push(*t);
    }
    let mut at: HashMap<u32, Vec<usize>> = HashMap::default();
    for (&(a, b), &r) in &run_of {
        at.entry(a).or_default().push(r);
        at.entry(b).or_default().push(r);
    }
    // before[x]: the runs x must come after; same[x]: with x
    let n = runs.len();
    let mut before: Vec<Vec<usize>> = vec![Vec::new(); n];
    let mut same: Vec<Vec<usize>> = vec![Vec::new(); n];
    let mut any = false;
    let mut pure: Vec<Vec<usize>> = Vec::new();
    let mut verts: Vec<u32> = at.keys().copied().collect();
    verts.sort_unstable();
    for l in at.values_mut() {
        l.sort_unstable();
    }
    for v in verts {
        let list = &at[&v];
        if list.len() < 3 {
            continue;
        }
        let vex: Vec<usize> = list.iter().copied().filter(|&r| turn[r] == Turn::Convex).collect();
        let cave: Vec<usize> = list.iter().copied().filter(|&r| turn[r] == Turn::Concave).collect();
        let (one, many) = if vex.len() == 1 && cave.len() >= 2 {
            (vex[0], cave)
        } else if cave.len() == 1 && vex.len() >= 2 {
            (cave[0], vex)
        } else {
            // a corner all one way: one edge after the two others would
            // have to end on the mitre they made
            if vex.len() + cave.len() == list.len() && (vex.is_empty() || cave.is_empty()) {
                pure.push(list.clone());
            }
            continue;
        };
        any = true;
        for &x in &many {
            before[x].push(one);
            for &y in &many {
                if x != y {
                    same[x].push(y);
                }
            }
        }
    }
    if !any {
        return Vec::new();
    }
    const TOP: usize = 3;
    // a corner all one way is best made in one stage (its patch); where
    // that cannot hold (stages that would go round in a circle), its last
    // stage takes two edges at least
    let solve = |whole: bool| -> Option<Vec<usize>> {
        let mut lvl = vec![0usize; n];
        for _ in 0..4 * n + 8 {
            let mut moved = false;
            for x in 0..n {
                let mut l = lvl[x];
                for &y in &before[x] {
                    l = l.max(lvl[y] + 1);
                }
                for &y in &same[x] {
                    l = l.max(lvl[y]);
                }
                if whole && l > TOP {
                    return None;
                }
                let l = l.min(TOP);
                if l != lvl[x] {
                    lvl[x] = l;
                    moved = true;
                }
            }
            for list in &pure {
                let top = list.iter().map(|&r| lvl[r]).max().unwrap_or(0);
                if whole {
                    for &r in list {
                        if lvl[r] != top {
                            lvl[r] = top;
                            moved = true;
                        }
                    }
                } else if list.iter().filter(|&&r| lvl[r] == top).count() == 1 {
                    if let Some(&next) = list.iter().filter(|&&r| lvl[r] < top).max_by_key(|&&r| lvl[r]) {
                        lvl[next] = top;
                        moved = true;
                    }
                }
            }
            if !moved {
                return Some(lvl);
            }
        }
        (!whole).then_some(lvl)
    };
    let lvl = solve(true).or_else(|| solve(false)).unwrap_or_else(|| vec![0; n]);
    let top = lvl.iter().copied().max().unwrap_or(0);
    let mut out: Vec<Vec<(u32, u32)>> = vec![Vec::new(); top + 1];
    for (i, (r, _)) in runs.iter().enumerate() {
        out[lvl[i]].extend(r.iter().copied());
    }
    out.retain(|l| !l.is_empty());
    out
}

/// One bevel of these edges, all at once.
///
/// Robust by checking: each go is checked (every edge with its twin, no
/// face folded over, no two triangles crossing); where it fails, the
/// points there are given half their width and it goes again; a point
/// that still fails very thin has its edges left sharp (`left_sharp`).
fn bevel_one(m: &Mesh, edges: &[(u32, u32)], opt: BevelOptions) -> Result<BevelOut, String> {
    let seg = opt.segments.clamp(1, 64);
    let mut sel: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
    if sel.is_empty() || opt.width <= 0.0 {
        return Err("nothing to bevel".into());
    }
    let topo = m.topo();
    // only edges with a face on each side (two different faces)
    sel.retain(|&(a, b)| match (topo.half.get(&(a, b)), topo.half.get(&(b, a))) {
        (Some(c), Some(d)) => c.face != d.face || c.lp != d.lp,
        _ => false,
    });
    if sel.is_empty() {
        return Err("those edges are open borders".into());
    }
    let n0 = sel.len();
    // points where the part touches itself (a tangent contact left by a
    // boolean: a loop through a point twice, two fans round one point, two
    // points in one place): no bevel can open there, their edges stay sharp
    let pinched = pinch_points(m);
    sel.retain(|&(a, b)| !pinched.contains(&a) && !pinched.contains(&b));
    if sel.is_empty() {
        return Err("those edges meet where the part touches itself".into());
    }
    // the first go, at the width asked
    let pass = bevel_pass(m, &sel, opt, seg, &HashMap::default())?;
    let bad = faults(m, &pass, &pinched);
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        eprintln!("bevel go: {} faults, {}", bad.len(), crate::mesh::check(&pass.mesh));
    }
    // bevels that run into something (each other, a hole, the part's
    // side), or held back at the point between two holes that cross: cut
    // off the part as solids, so they merge where they meet
    if (!bad.is_empty() || pass.clamped) && std::env::var("FORME_BEVEL_NO_MERGE").is_err() {
        // rims cut by sections walked on the faces first; when that is
        // refused or leaves more sharp, the flat sections (one plane per
        // edge) are tried too and the better one kept
        let walked = bevel_merged(m, &sel, opt, seg, &pinched, &bad, &pass.widths, true);
        let merged = match walked {
            Some(w) if w.left_sharp == 0 => Some(w),
            w => match (w, bevel_merged(m, &sel, opt, seg, &pinched, &bad, &pass.widths, false)) {
                (Some(w), Some(f)) => Some(if f.left_sharp < w.left_sharp { f } else { w }),
                (w, f) => w.or(f),
            },
        };
        if let Some(mut out) = merged {
            out.left_sharp += n0 - sel.len();
            return Ok(out);
        }
    }
    if bad.is_empty() {
        let mut out = pass.mesh;
        out.compact();
        return Ok(BevelOut { mesh: out, width: pass.width, clamped: pass.clamped, new_faces: pass.new_faces, left_sharp: n0 - sel.len(), parents: pass.parents, corners: pass.corners });
    }
    let mut out = bevel_checked(m, sel.clone(), opt, seg, &pinched)?;
    out.left_sharp += n0 - sel.len();
    Ok(out)
}

/// The bevel made in one piece, narrowed where it fails: each go is
/// checked; the points where it went wrong get half their width and it
/// goes again; a point that still fails very thin has its edges left
/// sharp (`left_sharp`, counted from `sel`).
fn bevel_checked(m: &Mesh, mut sel: HashSet<(u32, u32)>, opt: BevelOptions, seg: usize, pinched: &HashSet<u32>) -> Result<BevelOut, String> {
    let n0 = sel.len();
    let mut limit: HashMap<u32, f64> = HashMap::default();
    let mut halved: HashMap<u32, u32> = HashMap::default();
    let mut last_err = String::new();
    for round in 0..40 {
        let pass = match bevel_pass(m, &sel, opt, seg, &limit) {
            Ok(p) => p,
            Err(e) => return Err(e),
        };
        let bad = faults(m, &pass, pinched);
        if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
            eprintln!("bevel go: {} faults, {}", bad.len(), crate::mesh::check(&pass.mesh));
        }
        if bad.is_empty() {
            let mut out = pass.mesh;
            out.compact();
            return Ok(BevelOut { mesh: out, width: pass.width, clamped: pass.clamped || !limit.is_empty(), new_faces: pass.new_faces, left_sharp: n0 - sel.len(), parents: pass.parents, corners: pass.corners });
        }
        last_err = format!("{} points fold", bad.len());
        for v in bad {
            let h = halved.entry(v).or_insert(0);
            *h += 1;
            if *h > 5 || round >= 12 {
                // no width works there: its edges stay sharp
                sel.retain(|&(a, b)| a != v && b != v);
                limit.remove(&v);
            } else {
                let w = pass.widths.get(&v).copied().unwrap_or(opt.width);
                limit.insert(v, w * 0.5);
            }
        }
        if sel.is_empty() {
            return Err("no width works on those edges".into());
        }
    }
    Err(format!("the bevel would cross itself ({last_err})"))
}

/// Which way an edge turns: out (a cube's), in (a pocket's floor), or not.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Turn {
    Convex,
    Concave,
    Flat,
}

/// The selection cut into runs: edges end to end through points where
/// exactly two of them meet and turn the same way (a hole's rim is one
/// run; three edges at a corner are three).
struct Runs {
    runs: Vec<(Vec<(u32, u32)>, Turn)>,
    /// The points a run goes through (two of its edges joined there).
    joints: HashSet<u32>,
    /// The points where two edges that would join meet in a sharp corner
    /// of material (the point left between two holes that cross).
    cusps: HashSet<u32>,
}

fn runs_of(m: &Mesh, sel: &HashSet<(u32, u32)>) -> Runs {
    let topo = m.topo();
    let mut edges: Vec<(u32, u32)> = sel.iter().copied().collect();
    edges.sort_unstable();
    let turn: Vec<Turn> = edges
        .iter()
        .map(|&(a, b)| {
            let (Some(c), Some(d)) = (topo.half.get(&(a, b)), topo.half.get(&(b, a))) else { return Turn::Flat };
            let (n1, n2) = (m.face_normal(c.face as usize), m.face_normal(d.face as usize));
            let e = (m.pos[b as usize] - m.pos[a as usize]).normalize_or_zero();
            let s = n1.cross(n2).dot(e);
            if s > 1e-6 {
                Turn::Convex
            } else if s < -1e-6 {
                Turn::Concave
            } else {
                Turn::Flat
            }
        })
        .collect();
    let mut at: HashMap<u32, Vec<usize>> = HashMap::default();
    for (i, &(a, b)) in edges.iter().enumerate() {
        at.entry(a).or_default().push(i);
        at.entry(b).or_default().push(i);
    }
    let mut parent: Vec<usize> = (0..edges.len()).collect();
    fn root(p: &mut [usize], mut i: usize) -> usize {
        while p[i] != i {
            p[i] = p[p[i]];
            i = p[i];
        }
        i
    }
    // a sharp corner of material in a face the two edges share (where two
    // holes cross, the point left between their rims): a run ends there,
    // each side cut on its own (the two cuts make the mitre anyway)
    let sharp = |v: u32, e0: (u32, u32), e1: (u32, u32)| -> bool {
        let other = |e: (u32, u32)| if e.0 == v { e.1 } else { e.0 };
        let (u0, u1) = (other(e0), other(e1));
        for (p, n) in [(u0, u1), (u1, u0)] {
            let Some(c) = topo.half.get(&(p, v)) else { continue };
            let l = &m.faces[c.face as usize].loops[c.lp as usize];
            if l[(c.i as usize + 2) % l.len()] != n {
                continue;
            }
            let (din, dout) = ((m.pos[v as usize] - m.pos[p as usize]).normalize_or_zero(), (m.pos[n as usize] - m.pos[v as usize]).normalize_or_zero());
            let left = din.cross(dout).dot(m.face_normal(c.face as usize));
            // turning left (material inside the turn) by more than 30°
            if left > 0.0 && din.dot(dout) < 0.866 {
                return true;
            }
        }
        false
    };
    let (mut joints, mut cusps) = (HashSet::default(), HashSet::default());
    let mut verts: Vec<u32> = at.keys().copied().collect();
    verts.sort_unstable();
    for v in verts {
        let list = &at[&v];
        if list.len() == 2 && turn[list[0]] == turn[list[1]] {
            if sharp(v, edges[list[0]], edges[list[1]]) {
                cusps.insert(v);
                continue;
            }
            joints.insert(v);
            let (x, y) = (root(&mut parent, list[0]), root(&mut parent, list[1]));
            if x != y {
                parent[x] = y;
            }
        }
    }
    let mut groups: HashMap<usize, Vec<usize>> = HashMap::default();
    for i in 0..edges.len() {
        let r = root(&mut parent, i);
        groups.entry(r).or_default().push(i);
    }
    let mut keys: Vec<usize> = groups.keys().copied().collect();
    keys.sort_unstable();
    let runs = keys.into_iter().map(|k| (groups[&k].iter().map(|&i| edges[i]).collect(), turn[k])).collect();
    Runs { runs, joints, cusps }
}

/// The bevel where a plain go fails or is held back: the convex runs that
/// go wrong (two holes' rims closer than the width, a rim next to the
/// part's side, the point left between two holes that cross) are not
/// bevelled on the mesh at all. Each becomes a cutter: the solid its bevel
/// takes away, made straight from its edges (`prism_of`), and all are
/// subtracted from the part in one boolean. Where two overlap, the bevels
/// meet in a ridge instead of being narrowed. The other edges are bevelled
/// in one piece as before. None when nothing can be done that way, or the
/// result is not a clean closed solid.
#[allow(clippy::too_many_arguments)]
fn bevel_merged(m: &Mesh, sel: &HashSet<(u32, u32)>, opt: BevelOptions, seg: usize, pinched: &HashSet<u32>, bad: &HashSet<u32>, widths: &HashMap<u32, f64>, walk: bool) -> Option<BevelOut> {
    let dbg = std::env::var("FORME_BEVEL_DEBUG").is_ok();
    let Runs { runs, joints, cusps } = runs_of(m, sel);
    // a cusp the plain go had to narrow
    let tight = |v: u32| cusps.contains(&v) && widths.get(&v).is_some_and(|&x| x < opt.width * 0.999);
    let cand: Vec<bool> = runs
        .iter()
        .map(|(run, turn)| *turn == Turn::Convex && run.iter().any(|&(a, b)| bad.contains(&a) || bad.contains(&b) || tight(a) || tight(b)))
        .collect();
    if !cand.iter().any(|&c| c) {
        return None;
    }
    let topo = m.topo();
    let mut around: Vec<Vec<u32>> = vec![Vec::new(); m.pos.len()];
    for (fi, f) in m.faces.iter().enumerate() {
        for v in f.corners() {
            around[v as usize].push(fi as u32);
        }
    }
    let id0 = m.next_id.max(1);
    let mut tools: Vec<Mesh> = Vec::new();
    let mut tool_parents: Vec<HashMap<u32, (u32, u32)>> = Vec::new();
    let mut rest: HashSet<(u32, u32)> = HashSet::default();
    let mut cut = 0usize;
    for ((run, _), &c) in runs.iter().zip(&cand) {
        if c {
            let prism = prism_of(m, &topo, &around, run, &joints, opt, seg, id0, walk).or_else(|| if walk { prism_of(m, &topo, &around, run, &joints, opt, seg, id0, false) } else { None });
            if let Some((p, par)) = prism {
                tools.push(p);
                tool_parents.push(par);
                cut += run.len();
                continue;
            }
            if dbg {
                eprintln!("  run of {}: no cutter", run.len());
            }
        }
        rest.extend(run.iter().copied());
    }
    if tools.is_empty() {
        return None;
    }
    let before = check(m);
    // the others in one piece
    let (mut part, mut new_faces, mut sharp, mut clamped, mut width) = (m.clone(), Vec::new(), 0usize, false, opt.width);
    let mut parents: HashMap<u32, (u32, u32)> = HashMap::default();
    let mut corners: HashMap<u32, Vec<u32>> = HashMap::default();
    if !rest.is_empty() {
        match bevel_checked(m, rest.clone(), opt, seg, pinched) {
            Ok(o) => {
                part = o.mesh;
                new_faces = o.new_faces;
                sharp = o.left_sharp;
                clamped = o.clamped;
                width = o.width;
                parents = o.parents;
                corners = o.corners;
            }
            Err(_) => sharp = rest.len(),
        }
    }
    // the cutters' faces: ids of their own
    let mut next = part.next_id.max(id0);
    for (t, par) in tools.iter_mut().zip(&tool_parents) {
        let span = t.next_id.max(id0) - id0;
        for f in &mut t.faces {
            if f.id >= id0 {
                let old = f.id;
                f.id = f.id - id0 + next;
                new_faces.push(f.id);
                if let Some(&b) = par.get(&old) {
                    parents.insert(f.id, b);
                }
            }
        }
        next += span;
        t.next_id = next;
    }
    if dbg {
        eprintln!("bevel merged: {} cutters ({cut} edges), {} edges in one piece", tools.len(), rest.len());
    }
    let mut out = match crate::boolean::subtract_all(&part, &tools) {
        Ok(o) => o,
        Err(e) => {
            if dbg {
                eprintln!("bevel merged: {e}");
            }
            return None;
        }
    };
    crate::boolean::join_same_id(&mut out);
    out.next_id = out.next_id.max(next);
    let after = check(&out);
    let (v0, v1) = (part.volume(), out.volume());
    if after.open > 0 || after.bad > 0 || after.zero > 0 || after.degenerate > before.degenerate || !(v1 > 0.0) || v1 > v0 * (1.0 + 1e-9) {
        if dbg {
            eprintln!("bevel merged: refused, {after}, volume {v0:.3} to {v1:.3}");
            for f in &out.faces {
                for l in &f.loops {
                    let mut seen = HashSet::default();
                    for &v in l {
                        if !seen.insert(v) {
                            eprintln!("  face {} ({} loops, this one {} points) through {:.4} twice", f.id, f.loops.len(), l.len(), out.pos[v as usize]);
                        }
                    }
                }
            }
        }
        return None;
    }
    // nothing crossing in what comes out (a bent face cut and put back
    // together may cross its neighbour)
    let size = out.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let mut tris: Vec<([u32; 3], bool)> = Vec::new();
    for f in 0..out.faces.len() {
        for t in crate::tess::triangulate(&out, f) {
            tris.push((t, true));
        }
    }
    let crossing = crossing_pairs(&out, &tris, size);
    if !crossing.is_empty() {
        if dbg {
            eprintln!("bevel merged: refused, {} triangle pairs cross", crossing.len());
            for &(i, j) in crossing.iter().take(4) {
                let p = |t: &[u32; 3]| t.map(|v| format!("{:.4}", out.pos[v as usize]));
                eprintln!("  {:?} x {:?}", p(&tris[i].0), p(&tris[j].0));
            }
        }
        return None;
    }
    let made: HashSet<u32> = out.faces.iter().map(|f| f.id).collect();
    new_faces.retain(|id| made.contains(id));
    parents.retain(|id, _| made.contains(id));
    corners.retain(|id, _| made.contains(id));
    Some(BevelOut { mesh: out, width, clamped, new_faces, left_sharp: sharp, parents, corners })
}

/// How far outside the part a cutter's section starts, in widths: its
/// faces then cross the part's two faces at an angle and touch them only
/// along the bevel's two border lines (faces lying on the part's own
/// would be left to rounding).
const APEX: f64 = 0.05;

/// What a run's bevel takes away, as a closed solid made from the run's
/// edges alone (no point slides along a neighbouring edge, so nothing
/// short nearby holds it back). Its section square to an edge: a point a
/// little outside the part, the bevel's border in one face, the profile
/// (a chamfer's line or the round's arc), its border in the other face.
/// Between two edges of the run the sections meet on the plane halving
/// their turn (a mitre). At an end of the run: where the edge would run
/// on into material (a boss's edge down onto a plate, a rim stopped by a
/// wall) the solid stops flat at the point; else it runs on past the
/// point, far enough to leave the part through the faces there. Faces
/// with ids from `id0`; a flat end lying on a face of the part takes that
/// face's id, so what it leaves is one face with it. None when the run
/// is not a simple chain or the solid would fold.
#[allow(clippy::too_many_arguments)]
fn prism_of(m: &Mesh, topo: &Topo, around: &[Vec<u32>], run: &[(u32, u32)], joints: &HashSet<u32>, opt: BevelOptions, seg: usize, id0: u32, walk: bool) -> Option<(Mesh, HashMap<u32, (u32, u32)>)> {
    let w = opt.width;
    let why = |k: u32| -> Option<(Mesh, HashMap<u32, (u32, u32)>)> {
        if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
            eprintln!("  no cutter: reason {k}");
        }
        None
    };
    let n = run.len();
    let mut adj: HashMap<u32, Vec<u32>> = HashMap::default();
    for &(a, b) in run {
        adj.entry(a).or_default().push(b);
        adj.entry(b).or_default().push(a);
    }
    if adj.values().any(|l| l.len() > 2) {
        return why(1);
    }
    let mut vs: Vec<u32> = adj.keys().copied().collect();
    vs.sort_unstable();
    // from an end (a point the run is not joined through), else round
    let start = vs.iter().copied().find(|v| !joints.contains(v)).unwrap_or(vs[0]);
    let closed = joints.contains(&start);
    let mut used: HashSet<(u32, u32)> = HashSet::default();
    let mut pts = vec![start];
    let mut cur = start;
    loop {
        let Some(&nx) = adj[&cur].iter().find(|&&u| !used.contains(&ekey(cur, u))) else { break };
        used.insert(ekey(cur, nx));
        cur = nx;
        if closed && cur == start {
            break;
        }
        pts.push(cur);
        if !joints.contains(&cur) {
            break;
        }
    }
    let np = pts.len();
    if used.len() != n || (closed && n < 3) || (!closed && np != n + 1) {
        return why(2);
    }
    struct Edge {
        t: DVec3,
        /// The section, from the edge's line.
        s: Vec<DVec3>,
        f1: u32,
        f2: u32,
    }
    let mut es: Vec<Edge> = Vec::with_capacity(n);
    for i in 0..n {
        let (a, b) = (pts[i], pts[(i + 1) % np]);
        let (c1, c2) = (topo.half.get(&(a, b))?, topo.half.get(&(b, a))?);
        let (n1, n2) = (m.face_normal(c1.face as usize), m.face_normal(c2.face as usize));
        let t = (m.pos[b as usize] - m.pos[a as usize]).try_normalize()?;
        // into each face from the edge
        let (ina, inb) = (n1.cross(t).try_normalize()?, t.cross(n2).try_normalize()?);
        let up = (n1 + n2).try_normalize().or_else(|| (-(ina + inb)).try_normalize())?;
        let up = (up - t * up.dot(t)).try_normalize()?;
        let mut s = vec![up * (APEX * w)];
        // a chamfer: one flat face (rows of it would lie in one plane, and
        // the points between them in a line on the solid's ends)
        s.extend(profile_points(ina * w, inb * w, DVec3::ZERO, if opt.chamfer { 1 } else { seg }, opt.chamfer));
        es.push(Edge { t, s, f1: c1.face, f2: c2.face });
    }
    let mut k = es[0].s.len();
    // a section pushed along its edge onto a plane through the point
    let slide = |e: &Edge, mh: DVec3| -> Option<Vec<DVec3>> {
        let den = e.t.dot(mh);
        (den > 0.1).then(|| e.s.iter().map(|&x| x - e.t * (x.dot(mh) / den)).collect())
    };
    let mut sec: Vec<Vec<DVec3>> = Vec::with_capacity(np);
    let mut flush: [Option<(u32, u16)>; 2] = [None, None];
    for j in 0..np {
        let p = m.pos[pts[j] as usize];
        let (ea, eb) = if closed { (Some((j + n - 1) % n), Some(j)) } else { ((j > 0).then(|| j - 1), (j < n).then_some(j)) };
        match (ea, eb) {
            (Some(a), Some(b)) => {
                let mh = es[a].t + es[b].t;
                if mh.length() < 0.2 {
                    return why(3);
                }
                let mh = mh.normalize();
                let (xa, xb) = (slide(&es[a], mh)?, slide(&es[b], mh)?);
                sec.push((0..k).map(|i| p + (xa[i] + xb[i]) * 0.5).collect());
            }
            (None, None) => return None,
            (a, b) => {
                let (e, out, end) = match (a, b) {
                    (Some(a), _) => (&es[a], es[a].t, 1),
                    (_, Some(b)) => (&es[b], -es[b].t, 0),
                    _ => unreachable!(),
                };
                let mut d: f64 = 0.02 * w;
                let mut into = false;
                let mut fs = around[pts[j] as usize].clone();
                fs.sort_unstable();
                fs.dedup();
                for f in fs {
                    if f == e.f1 || f == e.f2 {
                        continue;
                    }
                    let nc = m.face_normal(f as usize);
                    let c = out.dot(nc);
                    if c < -0.05 {
                        into = true;
                        if c < -0.9999 {
                            flush[end] = Some((m.faces[f as usize].id, m.faces[f as usize].mat));
                        }
                    } else if c > 0.05 {
                        for x in &e.s {
                            d = d.max(-x.dot(nc) / c + 0.02 * w);
                        }
                    }
                }
                if into {
                    // stopped flat inside the part, the cut would leave a
                    // step there (and a spike between two such ends): only
                    // against a face square to the edge
                    if flush[end].is_none() && std::env::var("FORME_BEVEL_STEP_ENDS").is_err() {
                        if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
                            eprintln!("  end at {:.3?} out {:.2?}, run from {:.3?} to {:.3?}", p.to_array(), out.to_array(), m.pos[pts[0] as usize].to_array(), m.pos[pts[np - 1] as usize].to_array());
                        }
                        return why(4);
                    }
                    d = 0.0;
                } else {
                    flush[end] = None;
                    d = d.min(4.0 * w);
                }
                sec.push(e.s.iter().map(|&x| p + x + out * d).collect());
            }
        }
    }
    // a closed run (a hole's rim): sections that follow the part's faces
    // where they are curved or faceted (`walked_sections`)
    if walk && closed && std::env::var("FORME_BEVEL_FLAT_CUTTER").is_err() {
        match walked_sections(m, topo, around, &pts, &es.iter().map(|e| (e.f1, e.f2)).collect::<Vec<_>>(), opt, seg) {
            Some(ws) => {
                k = ws[0].len();
                sec = ws;
            }
            None => {
                if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
                    eprintln!("  walked sections: none, flat ones kept");
                }
            }
        }
    }
    // every line of the solid runs on the way its edge does
    for i in 0..n {
        let (s0, s1) = (&sec[i], &sec[(i + 1) % np]);
        if (0..k).any(|q| (s1[q] - s0[q]).dot(es[i].t) <= 1e-6 * w) {
            return why(5);
        }
    }
    let mut mesh = Mesh { pos: sec.iter().flatten().copied().collect(), faces: Vec::new(), next_id: id0 };
    let at = |j: usize, q: usize| (j * k + q) as u32;
    let mut parents: HashMap<u32, (u32, u32)> = HashMap::default();
    for i in 0..n {
        let j1 = (i + 1) % np;
        let mat = m.faces[es[i].f1 as usize].mat;
        let between = (m.faces[es[i].f1 as usize].id, m.faces[es[i].f2 as usize].id);
        for q in 0..k {
            let q1 = (q + 1) % k;
            let lp = vec![at(i, q), at(i, q1), at(j1, q1), at(j1, q)];
            // one quad, bent or not: the boolean keeps each face apart (one
            // Manifold run per face) and joins its triangles back into it
            parents.insert(mesh.add_face(vec![lp], mat), between);
        }
    }
    if !closed {
        let caps = [((0..k).rev().map(|q| at(0, q)).collect::<Vec<u32>>(), es[0].f1), ((0..k).map(|q| at(n, q)).collect::<Vec<u32>>(), es[n - 1].f1)];
        for (end, (lp, f1)) in caps.into_iter().enumerate() {
            match flush[end] {
                Some((id, mat)) => mesh.faces.push(Face { loops: vec![lp], id, mat }),
                None => {
                    mesh.add_face(vec![lp], m.faces[f1 as usize].mat);
                }
            }
        }
    }
    if mesh.volume() < 0.0 {
        for f in &mut mesh.faces {
            for l in &mut f.loops {
                l.reverse();
            }
        }
    }
    if !check(&mesh).closed() || !(mesh.volume() > 0.0) {
        return why(6);
    }
    let size = mesh.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let mut tris: Vec<([u32; 3], bool)> = Vec::new();
    for f in 0..mesh.faces.len() {
        for t in crate::tess::triangulate(&mesh, f) {
            tris.push((t, true));
        }
    }
    if !crossing_pairs(&mesh, &tris, size).is_empty() {
        return why(7);
    }
    Some((mesh, parents))
}

/// A closed run's cutter sections, each on the plane square to the run's
/// way at its point (taken over half a width each side, so a rim of short
/// pieces zigzagging across facets gives sections that turn smoothly).
/// Each border is found by walking the width along the part's own faces
/// in that plane, across their edges (a hole drilled into a faceted or
/// curved face: the flat section of one edge's faces cut notches into the
/// faces beside it, a row of teeth along the rim). The section: a point
/// just outside the edge, the walk on the first side lifted a hair off
/// the faces, the profile from one border to the other, the walk on the
/// second side back. None when a walk cannot be made.
fn walked_sections(m: &Mesh, topo: &Topo, around: &[Vec<u32>], pts: &[u32], faces: &[(u32, u32)], opt: BevelOptions, seg: usize) -> Option<Vec<Vec<DVec3>>> {
    let w = opt.width;
    let n = pts.len();
    if n < 3 || faces.len() != n {
        return None;
    }
    let lift = std::env::var("FORME_BEVEL_LIFT").ok().and_then(|v| v.parse().ok()).unwrap_or(0.15) * w;
    const SIDE: usize = 3;
    let pos = |j: usize| m.pos[pts[j % n] as usize];
    // the edge from j to j + 1
    let edge_t = |j: usize| (pos(j + 1) - pos(j)).try_normalize();
    let mut len = Vec::with_capacity(n);
    for j in 0..n {
        len.push((pos(j + 1) - pos(j)).length());
    }
    let total: f64 = len.iter().sum();
    let reach = (std::env::var("FORME_BEVEL_REACH").ok().and_then(|v| v.parse().ok()).unwrap_or(0.5) * w).min(total / 6.0);
    let mut out = Vec::with_capacity(n);
    for j in 0..n {
        // the way along the run round j
        let (mut back, mut a) = (0.0, j + n);
        while back < reach && a > j {
            a -= 1;
            back += len[a % n];
        }
        let (mut fwd, mut b) = (0.0, j);
        while fwd < reach && b < j + n {
            fwd += len[b % n];
            b += 1;
        }
        let t = (pos(b) - pos(a)).try_normalize()?;
        let p = pos(j);
        let (ep, en) = ((j + n - 1) % n, j);
        let (tp, tn) = (edge_t(ep)?, edge_t(en)?);
        // the edges' own ways into their faces, for each side
        let r1 = (m.face_normal(faces[ep].0 as usize).cross(tp) + m.face_normal(faces[en].0 as usize).cross(tn)).try_normalize()?;
        let r2 = (tp.cross(m.face_normal(faces[ep].1 as usize)) + tn.cross(m.face_normal(faces[en].1 as usize))).try_normalize()?;
        // on each side as far as the two edges' offset lines in their faces
        // reach on this plane (at a corner of the rim in a flat face the
        // mitre, w / cos of half its turn, as the bevel on the mesh makes
        // it; down a wall whose facets fold at the point, w)
        let mut sides: Vec<Vec<(DVec3, DVec3)>> = Vec::with_capacity(2);
        for (k, r) in [r1, r2].into_iter().enumerate() {
            let first = walk_on_faces(m, topo, around, pts[j % n], t, r, w)?;
            let d0 = (first[0].0 - p).try_normalize()?;
            let mut f = 0.0;
            for (e, te) in [(ep, tp), (en, tn)] {
                let fe = if k == 0 { faces[e].0 } else { faces[e].1 };
                let u = m.face_normal(fe as usize).cross(te).try_normalize()?;
                f += 0.5 / d0.dot(u).abs().max(0.5);
            }
            sides.push(if (f - 1.0).abs() < 1e-9 { first } else { walk_on_faces(m, topo, around, pts[j % n], t, r, w * f)? });
        }
        let up = (sides[0][0].1 + sides[1][0].1).try_normalize()?;
        let (b1, b2) = (sides[0].last()?.0, sides[1].last()?.0);
        if std::env::var("FORME_BEVEL_WALK").is_ok() {
            eprintln!("  walk {j} at {:.3} t {:.3} b1 {:.3} ({} faces, {:.3}) b2 {:.3} ({} faces, {:.3})", p, t, b1, sides[0].len(), (b1 - p).length(), b2, sides[1].len(), (b2 - p).length());
        }
        let mut s = vec![p + up * (APEX * w).max(1.5 * lift)];
        let samples = |walk: &[(DVec3, DVec3)]| -> Vec<DVec3> {
            // the walk as a line from p, sampled evenly, lifted off its faces
            let mut acc = vec![0.0];
            let mut prev = p;
            for &(q, _) in walk {
                acc.push(acc.last().unwrap() + (q - prev).length());
                prev = q;
            }
            let tot = *acc.last().unwrap();
            (1..=SIDE)
                .map(|i| {
                    let d = tot * i as f64 / (SIDE + 1) as f64;
                    let mut k = 0;
                    while k + 1 < acc.len() - 1 && acc[k + 1] < d {
                        k += 1;
                    }
                    let q0 = if k == 0 { p } else { walk[k - 1].0 };
                    let (q1, nrm) = walk[k];
                    let f = ((d - acc[k]) / (acc[k + 1] - acc[k]).max(1e-300)).clamp(0.0, 1.0);
                    q0.lerp(q1, f) + nrm * lift
                })
                .collect()
        };
        // each border's chamfer line run on a little past the face, out of
        // the part: the solid then leaves the face steeply along the border
        // (from the border itself its side ran along the face, grazing it,
        // and the boolean left hair-thin slivers where the border's chord
        // dipped under a fold between two facets)
        let past = |b: DVec3, o: DVec3, nb: DVec3| -> DVec3 {
            let Some(d) = (b - o).try_normalize() else { return b + nb * lift };
            let rise = d.dot(nb);
            if rise < 0.1 {
                return b + nb * lift;
            }
            b + d * (2.0 * lift / rise).min(0.6 * w)
        };
        let (n1b, n2b) = (sides[0].last()?.1, sides[1].last()?.1);
        s.extend(samples(&sides[0]));
        if std::env::var("FORME_BEVEL_NO_PAST").is_err() {
            s.push(past(b1, b2, n1b));
        }
        // a chamfer: its line from one run-on point to the other, so it
        // crosses the faces at the borders without a corner of the solid
        // there (two borders on one flat face made it touch the face along
        // their chord exactly, and the boolean left strips of no width)
        // (a round: its arc's inner points alone, its first and last rows
        // then run from the run-on points; from the borders themselves the
        // arc left the faces tangent, grazing them)
        let prof = profile_points(b1 - p, b2 - p, DVec3::ZERO, if opt.chamfer { 1 } else { seg }, opt.chamfer);
        if std::env::var("FORME_BEVEL_NO_PAST").is_ok() {
            s.extend(prof.into_iter().map(|x| p + x));
        } else if prof.len() > 2 {
            s.extend(prof[1..prof.len() - 1].iter().map(|&x| p + x));
        }
        if std::env::var("FORME_BEVEL_NO_PAST").is_err() {
            s.push(past(b2, b1, n2b));
        }
        let mut s2 = samples(&sides[1]);
        s2.reverse();
        s.extend(s2);
        out.push(s);
    }
    Some(out)
}

/// The walk crosses an edge whose faces turn less than this (cosine of
/// 30°: the facets of a curved face), else goes on straight.
const WALK_FOLD: f64 = 0.866;

/// From point `v`, along the part's faces in the plane square to `t`
/// through it, `dist` long, starting into the face round `v` whose way in
/// that plane goes most along `r`. The points where the walk crosses an
/// edge and where it ends, each with the normal of the face it ran on.
fn walk_on_faces(m: &Mesh, topo: &Topo, around: &[Vec<u32>], v: u32, t: DVec3, r: DVec3, dist: f64) -> Option<Vec<(DVec3, DVec3)>> {
    let p0 = m.pos[v as usize];
    // the face to start in: its corner at v holds the way in
    let mut best: Option<(f64, u32, DVec3)> = None;
    let mut fs = around[v as usize].clone();
    fs.sort_unstable();
    fs.dedup();
    for f in fs {
        let face = &m.faces[f as usize];
        let nf = m.face_normal(f as usize);
        let Some(mut d) = t.cross(nf).try_normalize() else { continue };
        if d.dot(r) < 0.0 {
            d = -d;
        }
        if d.dot(r) < 0.2 {
            continue;
        }
        // the corner at v
        let mut inside = false;
        for l in &face.loops {
            let ln = l.len();
            for (i, &c) in l.iter().enumerate() {
                if c != v {
                    continue;
                }
                let (a, b) = (m.pos[l[(i + ln - 1) % ln] as usize] - p0, m.pos[l[(i + 1) % ln] as usize] - p0);
                // d between b (next) and a (prev), turning about the normal
                let (cb, ca, cab) = (b.cross(d).dot(nf), d.cross(a).dot(nf), b.cross(a).dot(nf));
                inside |= if cab >= 0.0 { cb >= -1e-9 && ca >= -1e-9 } else { !(cb < 1e-9 && ca < 1e-9) };
            }
        }
        if inside && best.map_or(true, |(s, _, _)| d.dot(r) > s) {
            best = Some((d.dot(r), f, d));
        }
    }
    let (_, mut f, mut d) = best?;
    let mut p = p0;
    let mut left = dist;
    let mut out = Vec::new();
    let mut from: Option<(u32, u32)> = None;
    for _ in 0..64 {
        let nf = m.face_normal(f as usize);
        let y = nf.cross(d);
        // the nearest edge of f the line leaves it through
        let mut hit: Option<(f64, u32, u32)> = None;
        for l in &m.faces[f as usize].loops {
            let ln = l.len();
            for i in 0..ln {
                let (a, b) = (l[i], l[(i + 1) % ln]);
                if from == Some((b, a)) || from == Some((a, b)) {
                    continue;
                }
                let (pa, pb) = (m.pos[a as usize] - p, m.pos[b as usize] - p);
                let (ya, yb) = (pa.dot(y), pb.dot(y));
                if (ya - yb).abs() < 1e-300 || ya * yb > 0.0 {
                    continue;
                }
                let u = ya / (ya - yb);
                let s = pa.lerp(pb, u).dot(d);
                if s > 1e-9 * dist && hit.map_or(true, |(h, _, _)| s < h) {
                    hit = Some((s, a, b));
                }
            }
        }
        let (s, a, b) = hit?;
        if s >= left {
            out.push((p + d * left, nf));
            return Some(out);
        }
        let c = topo.half.get(&(b, a))?;
        let nn = m.face_normal(c.face as usize);
        if nn.dot(nf) < WALK_FOLD {
            // a hard edge (another hole's rim, the part's side): the walk
            // goes on straight past it, as a flat face would (the solid
            // there lies over the air, or cuts what stands in its way)
            out.push((p + d * left, nf));
            return Some(out);
        }
        p += d * s;
        left -= s;
        out.push((p, nf));
        f = c.face;
        from = Some((a, b));
        let mut d2 = t.cross(nn).try_normalize()?;
        if d2.dot(d) < 0.0 {
            d2 = -d2;
        }
        d = d2;
    }
    None
}

/// How far a point may slide along an edge, in widths (Blender's offset
/// meeting point is clamped the same way where the lines run nearly
/// parallel). `FORME_BEVEL_SLIDE` sets it (20 until 4 déc.).
static SLIDE_MAX_CELL: std::sync::OnceLock<f64> = std::sync::OnceLock::new();
fn slide_max() -> f64 {
    *SLIDE_MAX_CELL.get_or_init(|| std::env::var("FORME_BEVEL_SLIDE").ok().and_then(|v| v.parse().ok()).unwrap_or(3.0))
}

/// Past this slide (in widths: an edge within 30° of the bevelled one) the
/// end of a lone bevelled edge keeps its point on that side.
/// `FORME_BEVEL_PIN` sets it (0: never).
fn slide_pin() -> f64 {
    static C: std::sync::OnceLock<f64> = std::sync::OnceLock::new();
    *C.get_or_init(|| std::env::var("FORME_BEVEL_PIN").ok().and_then(|v| v.parse().ok()).map(|x: f64| if x <= 0.0 { f64::MAX } else { x }).unwrap_or(2.0))
}

fn bevel_pass(m: &Mesh, sel: &HashSet<(u32, u32)>, opt: BevelOptions, seg: usize, limit: &HashMap<u32, f64>) -> Result<Pass, String> {
    let sel = sel.clone();
    let topo = m.topo();
    let all = fans(m);
    // per fan: unit displacement of each item
    struct Plan {
        fan: usize,
        bev: Vec<bool>,
        dirs: Vec<DVec3>,
        slot_d: Vec<Option<DVec3>>,
        q_d: Vec<Option<DVec3>>,
    }
    let mut plans: Vec<Plan> = Vec::new();
    for (fi, fan) in all.iter().enumerate() {
        let k = fan.corners.len();
        let bev: Vec<bool> = fan.ends.iter().map(|&u| sel.contains(&ekey(fan.v, u))).collect();
        if !bev.iter().any(|&b| b) {
            continue;
        }
        if fan.normals.is_empty() {
            return Err("a bevelled edge ends on an open border".into());
        }
        let pv = m.pos[fan.v as usize];
        let dirs: Vec<DVec3> = fan.ends.iter().map(|&u| (m.pos[u as usize] - pv).normalize_or_zero()).collect();
        let nx = |i: usize| (i + 1) % k;
        let pr = |i: usize| (i + k - 1) % k;
        let mut slot_d = vec![None; k];
        let mut q_d = vec![None; k];
        for i in 0..k {
            if !bev[i] && (bev[pr(i)] || bev[nx(i)]) {
                let mut ts = Vec::new();
                if bev[pr(i)] {
                    // corner i-1's face holds a_{i-1} → v: inward = dir × N
                    let n = dirs[pr(i)].cross(fan.normals[pr(i)]);
                    ts.push(dirs[i].dot(n));
                }
                if bev[nx(i)] {
                    // corner i's face holds v → a_{i+1}: inward = N × dir
                    let n = fan.normals[i].cross(dirs[nx(i)]);
                    ts.push(dirs[i].dot(n));
                }
                // an edge running on nearly in line with the bevelled one
                // (a run's end going on into a rim it did not take, a
                // boolean's sliver): its offset line meets it far away,
                // up to 20 widths, and the strip's end shot out as a blade
                // (Romain, 4 déc.); the slide stops at SLIDE_MAX widths,
                // the strip then narrows a little into its end there
                let t = ts.iter().map(|&c| 1.0 / c.max(0.05)).sum::<f64>() / ts.len() as f64;
                // the end of a run whose rim goes on nearly in line, not
                // picked (softer than the hard angle there, a boolean's
                // sliver): the strip ends in a point at v on that side
                // instead of sliding along it (its room, a fraction of a
                // millimetre, held the whole bevel back to nothing)
                let lone = bev.iter().filter(|&&b| b).count() == 1;
                if lone && ts.len() == 1 && t > slide_pin() {
                    continue;
                }
                slot_d[i] = Some(dirs[i] * t.min(slide_max()));
            }
            if bev[i] && bev[nx(i)] {
                let n = fan.normals[i];
                let na = dirs[i].cross(n);
                let nb = n.cross(dirs[nx(i)]);
                let den = dirs[i].dot(nb);
                let x = if den.abs() < 1e-9 { 0.0 } else { (1.0 - na.dot(nb)) / den };
                q_d[i] = Some(dirs[i] * x.clamp(-slide_max(), slide_max()) + na);
            }
        }
        if let Ok(at) = std::env::var("FORME_BEVEL_AT") {
            let c: Vec<f64> = at.split(',').filter_map(|x| x.trim().parse().ok()).collect();
            if c.len() == 3 && (pv - DVec3::new(c[0], c[1], c[2])).length() < 0.05 {
                eprintln!("fan v {} at {:.3} bev {:?}", fan.v, pv, bev);
                for i in 0..k {
                    eprintln!("  end {} at {:.3} dir {:.3} normal {:?} slot {:?} q {:?}", fan.ends[i], m.pos[fan.ends[i] as usize], dirs[i], fan.normals.get(i), slot_d[i], q_d[i]);
                }
            }
        }
        plans.push(Plan { fan: fi, bev, dirs, slot_d, q_d });
    }
    // the clamp: along every edge, the two ends' advance
    let mut adv: HashMap<(u32, u32), f64> = HashMap::default(); // (v, u): v-end advance along v→u per unit width
    for p in &plans {
        let fan = &all[p.fan];
        let k = fan.corners.len();
        for i in 0..k {
            let u = fan.ends[i];
            let mut a: f64 = 0.0;
            if let Some(d) = p.slot_d[i] {
                a = a.max(d.dot(p.dirs[i]));
            }
            if p.bev[i] {
                let l = if p.bev[(i + k - 1) % k] { p.q_d[(i + k - 1) % k] } else { p.slot_d[(i + k - 1) % k] };
                let r = if p.bev[(i + 1) % k] { p.q_d[i] } else { p.slot_d[(i + 1) % k] };
                for d in [l, r].into_iter().flatten() {
                    a = a.max(d.dot(p.dirs[i]));
                }
            }
            let e = adv.entry((fan.v, u)).or_insert(0.0);
            *e = e.max(a);
        }
    }
    // each point its own width (Maya's clamp is local too): a short edge
    // somewhere (two holes crossing) holds back only its own ends; along
    // every edge the two ends' advances still stay short of meeting
    let mut wv: HashMap<u32, f64> = HashMap::default();
    // the same without the short chords: an edge not bevelled whose two
    // ends are both on the bevel (a hole's wall cut in thin pieces where
    // its rim crosses the rows of a round made before): its two ends
    // slide towards each other and only they narrow, the stop does not
    // wait for them
    let on_bevel: HashSet<u32> = sel.iter().flat_map(|&(a, b)| [a, b]).collect();
    let mut wv_stop: HashMap<u32, f64> = HashMap::default();
    for (&(v, u), &a) in &adv {
        let b = adv.get(&(u, v)).copied().unwrap_or(0.0);
        let lim = if a + b > 1e-12 { 0.98 * (m.pos[u as usize] - m.pos[v as usize]).length() / (a + b) } else { f64::MAX };
        let chord = !sel.contains(&ekey(v, u)) && on_bevel.contains(&v) && on_bevel.contains(&u);
        for x in [v, u] {
            let e = wv.entry(x).or_insert(opt.width);
            *e = e.min(lim);
            let e = wv_stop.entry(x).or_insert(opt.width);
            if !chord {
                *e = e.min(lim);
            }
        }
    }
    for (&v, &l) in limit {
        let e = wv.entry(v).or_insert(opt.width);
        *e = e.min(l);
    }
    if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
        let mut lims: Vec<(f64, u32, u32, f64, f64)> = adv
            .iter()
            .map(|(&(v, u), &a)| {
                let b = adv.get(&(u, v)).copied().unwrap_or(0.0);
                let len = (m.pos[u as usize] - m.pos[v as usize]).length();
                (if a + b > 1e-12 { 0.98 * len / (a + b) } else { f64::MAX }, v, u, len, a + b)
            })
            .collect();
        lims.sort_by(|x, y| x.0.partial_cmp(&y.0).unwrap());
        for (l, v, u, len, ab) in lims.iter().take(12) {
            eprintln!("room {l:.3} edge {v}-{u} len {len:.3} adv {ab:.2} sel {} at {:.2} to {:.2} ends on bevel {} {}", sel.contains(&ekey(*v, *u)), m.pos[*v as usize], m.pos[*u as usize], sel.iter().any(|e| e.0 == *v || e.1 == *v), sel.iter().any(|e| e.0 == *u || e.1 == *u));
        }
    }
    let w = wv.values().copied().fold(opt.width, f64::min);
    // held back by less than a ten-thousandth: as asked, not clamped
    let clamped = w < opt.width * (1.0 - 1e-4);
    if w <= 1e-9 {
        return Err("no room to bevel there".into());
    }
    let w = if !opt.stop {
        w
    } else {
        // the same width everywhere, stopped at the first point that runs
        // out of room; a few points with next to no room (a boolean's
        // sliver edges, a tenth of the median room or less) keep their own
        // tiny width instead of stopping the whole bevel at nothing
        let mut room: Vec<f64> = wv_stop.values().copied().filter(|x| x.is_finite()).collect();
        for (&v, &l) in limit {
            room.push(l.min(wv_stop.get(&v).copied().unwrap_or(f64::MAX)));
        }
        room.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let median = room.get(room.len() / 2).copied().unwrap_or(opt.width);
        let floor = 0.1 * median.min(opt.width);
        let ws = room.iter().copied().filter(|&x| x >= floor).fold(opt.width, f64::min);
        if std::env::var("FORME_BEVEL_DEBUG").is_ok() {
            eprintln!("stop: median {median:.3} floor {floor:.3} ws {ws:.3} limits {}", limit.len());
        }
        for x in wv.values_mut() {
            *x = x.min(ws);
        }
        ws
    };
    let width_at = |v: u32| wv.get(&v).copied().unwrap_or(opt.width);
    if std::env::var("FORME_BEVEL_FAR").is_ok() {
        for p in &plans {
            let fan = &all[p.fan];
            let big = p.slot_d.iter().chain(p.q_d.iter()).flatten().map(|d| d.length()).fold(0.0, f64::max);
            if big > 2.5 {
                eprintln!("far: v {} at {:.2} k {} bev {:?} reach {:.2} w {:.3} slots {:?} qs {:?}", fan.v, m.pos[fan.v as usize], fan.corners.len(), p.bev, big, width_at(fan.v), p.slot_d.iter().map(|d| d.map(|d| (d.length() * 100.0).round() / 100.0)).collect::<Vec<_>>(), p.q_d.iter().map(|d| d.map(|d| (d.length() * 100.0).round() / 100.0)).collect::<Vec<_>>());
            }
        }
    }
    let mut born: Vec<u32> = (0..m.pos.len() as u32).collect();

    // build
    let mut out = m.clone();
    let mut new_faces = Vec::new();
    // replacements of corners, and each bevelled half-edge's profile at its start
    let mut repl: HashMap<Corner, Vec<u32>> = HashMap::default();
    let mut prof: HashMap<(u32, u32), Vec<u32>> = HashMap::default();
    #[allow(clippy::type_complexity)]
    let mut patches: Vec<(Vec<u32>, DVec3, u16, u32, Option<(Vec<Vec<u32>>, Vec<(DVec3, DVec3)>, bool)>, Vec<DVec3>)> = Vec::new();
    // the pieces of support strips' corners (`support_pass`), turned once
    // the strips round them are made
    let mut support_faces: Vec<usize> = Vec::new();
    let mut parents: HashMap<u32, (u32, u32)> = HashMap::default();
    let normals_of = |_m: &Mesh, v: u32| -> Vec<DVec3> { all.iter().filter(|f| f.v == v).flat_map(|f| f.normals.iter().copied()).collect() };
    let mut last_v = u32::MAX;
    for p in &plans {
        let fan = &all[p.fan];
        born.resize(out.pos.len(), last_v);
        last_v = fan.v;
        let k = fan.corners.len();
        let v = fan.v;
        let w = width_at(v);
        let pv = m.pos[v as usize];
        let nx = |i: usize| (i + 1) % k;
        let pr = |i: usize| (i + k - 1) % k;
        let mut slot = vec![v; k];
        let mut q = vec![u32::MAX; k];
        for i in 0..k {
            if let Some(d) = p.slot_d[i] {
                slot[i] = out.add_vert(pv + d * w);
            }
            if let Some(d) = p.q_d[i] {
                q[i] = out.add_vert(pv + d * w);
            }
        }
        let nb = p.bev.iter().filter(|&&b| b).count();
        let items: Vec<Item> = (0..k).flat_map(|i| {
            let mut it = Vec::new();
            if !p.bev[i] {
                it.push(Item::Slot(i));
            }
            if p.bev[i] && p.bev[nx(i)] {
                it.push(Item::Q(i));
            }
            it
        }).collect();
        let vid = |it: Item| match it {
            Item::Slot(i) => slot[i],
            Item::Q(i) => q[i],
        };
        let mitre = nb == 2 && items.len() == 2;
        let endcap = nb == 1 && k == 3;
        // profiles of the bevelled edges at v, from L to R
        let mut shared: HashMap<(u32, u32), Vec<u32>> = HashMap::default();
        for i in 0..k {
            if !p.bev[i] {
                continue;
            }
            let l = if p.bev[pr(i)] { q[pr(i)] } else { slot[pr(i)] };
            let r = if p.bev[nx(i)] { q[i] } else { slot[nx(i)] };
            let ids = if let Some(s) = shared.get(&(r, l)) {
                s.iter().rev().copied().collect()
            } else {
                let (pl, prr) = (out.pos[l as usize], out.pos[r as usize]);
                let mut ids = vec![l];
                if support_pass() {
                    // the support strip: two flat rows, the edge itself
                    // kept as their middle line
                    ids.push(v);
                } else {
                    // one bevelled edge ending among several others (a
                    // boss's foot where its upright edge and an inset's
                    // diagonal meet): its end lies against the faces
                    // round v, through v, as an end cap's does
                    let pts = end_profile(pv, p.dirs[i], pl, prr, seg, opt.chamfer, mitre || endcap || nb == 1);
                    for &pt in &pts[1..pts.len() - 1] {
                        ids.push(out.add_vert(pt));
                    }
                }
                ids.push(r);
                if mitre {
                    shared.insert((l, r), ids.clone());
                }
                ids
            };
            prof.insert((v, fan.ends[i]), ids);
        }
        // the corner's outline: the bevelled edges' profiles in order, a
        // point slid along each edge not bevelled, a q between two
        // bevelled edges side by side
        let mut lp: Vec<u32> = Vec::new();
        for i in 0..k {
            if p.bev[i] {
                let pf = &prof[&(v, fan.ends[i])];
                lp.extend_from_slice(&pf[1..pf.len() - 1]);
            } else {
                lp.push(slot[i]);
            }
            if p.bev[i] && p.bev[nx(i)] {
                lp.push(q[i]);
            }
        }
        lp.dedup();
        while lp.len() > 1 && lp.first() == lp.last() {
            lp.pop();
        }
        // the corner filled as Maya and Blender fill it (Romain's img2
        // against Maya's img3, 6 Dec.): every side of the outline `seg`
        // segments, a bevelled edge's profile or, across a face between
        // two edges not bevelled, the straight line from one slid point
        // to the next cut in `seg` (its points put in that face too, a
        // T there), then the regular grid of quads round a pole. Where
        // edges not bevelled come between the rounds it was a fan of
        // triangles round the middle. Not when the outline is four
        // points or fewer (one face), nor flat (one face, whatever it is)
        let mut cuts: HashMap<usize, Vec<u32>> = HashMap::default();
        let mut grid: Option<(Vec<Vec<u32>>, Vec<(DVec3, DVec3)>, bool)> = None;
        if !mitre && !endcap && !support_pass() && seg >= 2 && lp.len() >= 3 {
            let pts: Vec<DVec3> = lp.iter().map(|&i| out.pos[i as usize]).collect();
            let n = out.loop_normal(&lp);
            let span = pts.iter().map(|x| (*x - pts[0]).length()).fold(0.0, f64::max);
            let flat = n.try_normalize().is_some_and(|nn| pts.iter().all(|x| (*x - pts[0]).dot(nn).abs() <= 1e-7 * span.max(1e-9)));
            let all = nb == k && k >= 3;
            if all || (lp.len() >= 5 && !flat) {
                let mut sides: Vec<Vec<u32>> = Vec::new();
                let mut nrms: Vec<(DVec3, DVec3)> = Vec::new();
                let mut lines: Vec<(usize, Vec<u32>)> = Vec::new();
                let before = out.pos.len();
                for i in 0..k {
                    if p.bev[i] {
                        sides.push(prof[&(v, fan.ends[i])].clone());
                        nrms.push((fan.normals[pr(i)], fan.normals[i]));
                    } else if !p.bev[nx(i)] && slot[i] != slot[nx(i)] {
                        // across face corner i, from slot i to slot i+1
                        let (a, b) = (out.pos[slot[i] as usize], out.pos[slot[nx(i)] as usize]);
                        let mut ids = vec![slot[i]];
                        let mut inner = Vec::new();
                        for j in 1..seg {
                            let id = out.add_vert(a.lerp(b, j as f64 / seg as f64));
                            ids.push(id);
                            inner.push(id);
                        }
                        ids.push(slot[nx(i)]);
                        sides.push(ids);
                        nrms.push((fan.normals[i], fan.normals[i]));
                        lines.push((i, inner));
                    }
                }
                let chained = sides.len() >= 3
                    && sides.iter().all(|x| x.len() == seg + 1)
                    && (0..sides.len()).all(|s| sides[s].last() == sides[(s + 1) % sides.len()].first());
                if chained {
                    let straight = !lines.is_empty();
                    cuts.extend(lines);
                    grid = Some((sides, nrms, straight));
                } else {
                    // left unused: the points made for the lines go
                    out.pos.truncate(before);
                }
            }
        }
        // the faces' corners
        for i in 0..k {
            let seq: Vec<u32> = match (p.bev[i], p.bev[nx(i)]) {
                (true, true) => vec![q[i]],
                (true, false) => vec![slot[nx(i)]],
                (false, true) => vec![slot[i]],
                (false, false) => {
                    let mut s = vec![slot[i]];
                    if endcap {
                        // the one bevelled edge's profile, laid in this face
                        let j = (0..k).find(|&j| p.bev[j]).unwrap();
                        let pf = &prof[&(v, fan.ends[j])];
                        // from R (slot j+1 = slot i here) back to L
                        for &x in pf[1..pf.len() - 1].iter().rev() {
                            s.push(x);
                        }
                    }
                    if let Some(c) = cuts.get(&i) {
                        s.extend_from_slice(c);
                    }
                    if slot[nx(i)] != slot[i] {
                        s.push(slot[nx(i)]);
                    }
                    s
                }
            };
            repl.insert(fan.corners[i], seq);
        }
        // the corner face
        if !mitre && !endcap {
            let lp = lp.clone();
            let _ = &items;
            let _ = vid;
            if support_pass() {
                // the strips meet along the lines from the point to the
                // corners between them: what is left are the pieces of
                // the corner between those lines, each in one face's plane
                let around: DVec3 = fan.normals.iter().sum();
                let mat = m.faces[fan.corners[0].face as usize].mat;
                if let Some(s0) = lp.iter().position(|&x| x == v) {
                    let rot: Vec<u32> = lp[s0..].iter().chain(lp[..s0].iter()).copied().collect();
                    let mut cur: Vec<u32> = Vec::new();
                    for &x in rot.iter().skip(1).chain(std::iter::once(&v)) {
                        if x == v {
                            if cur.len() >= 2 {
                                let mut l2 = vec![v];
                                l2.extend_from_slice(&cur);
                                if out.loop_normal(&l2).dot(around) < 0.0 {
                                    l2.reverse();
                                }
                                let id = out.new_id();
                                support_faces.push(out.faces.len());
                                out.faces.push(Face { loops: vec![l2], id, mat });
                                new_faces.push(id);
                            }
                            cur.clear();
                        } else {
                            cur.push(x);
                        }
                    }
                } else if lp.len() >= 3 {
                    patches.push((lp, around, mat, v, None, fan.normals.clone()));
                }
            } else if lp.len() >= 3 {
                let around: DVec3 = fan.normals.iter().sum();
                let mat = m.faces[fan.corners[0].face as usize].mat;
                patches.push((lp, around, mat, v, grid.take(), fan.normals.clone()));
            }
        }
    }
    born.resize(out.pos.len(), last_v);
    // the faces, their corners replaced
    for (fi, f) in m.faces.iter().enumerate() {
        let mut loops = Vec::new();
        for (li, l) in f.loops.iter().enumerate() {
            let mut nl = Vec::with_capacity(l.len() + 4);
            for (i, &v) in l.iter().enumerate() {
                match repl.get(&Corner { face: fi as u32, lp: li as u32, i: i as u32 }) {
                    Some(s) => nl.extend_from_slice(s),
                    None => nl.push(v),
                }
            }
            nl.dedup();
            while nl.len() > 1 && nl.first() == nl.last() {
                nl.pop();
            }
            loops.push(nl);
        }
        out.faces[fi] = Face { loops, id: f.id, mat: f.mat };
    }
    // strips
    let mut done: HashSet<(u32, u32)> = HashSet::default();
    for &(a, b) in &sel {
        if !done.insert((a, b)) {
            continue;
        }
        let (Some(pa), Some(pb)) = (prof.get(&(a, b)), prof.get(&(b, a))) else {
            return Err("a bevelled edge's end was not found".into());
        };
        let mat = topo.half.get(&(a, b)).map(|c| m.faces[c.face as usize].mat).unwrap_or(0);
        let between = match (topo.half.get(&(a, b)), topo.half.get(&(b, a))) {
            (Some(c), Some(d)) => Some((m.faces[c.face as usize].id, m.faces[d.face as usize].id)),
            _ => None,
        };
        let s = pa.len() - 1;
        for kk in 0..s {
            let quad = vec![pa[kk], pa[kk + 1], pb[s - kk - 1], pb[s - kk]];
            let mut q2 = quad.clone();
            q2.dedup();
            if q2.first() == q2.last() {
                q2.pop();
            }
            if q2.len() >= 3 {
                let id = out.new_id();
                out.faces.push(Face { loops: vec![q2], id, mat });
                new_faces.push(id);
                if let Some(b) = between {
                    parents.insert(id, b);
                }
            }
        }
    }
    // the support corners' pieces turned the way the faces round them go
    // (a thin piece's own normal says little)
    if !support_faces.is_empty() {
        let skip: HashSet<usize> = support_faces.iter().copied().collect();
        let mut dir: HashSet<(u32, u32)> = HashSet::default();
        for (fi, f) in out.faces.iter().enumerate() {
            if skip.contains(&fi) {
                continue;
            }
            for l in &f.loops {
                for i in 0..l.len() {
                    dir.insert((l[i], l[(i + 1) % l.len()]));
                }
            }
        }
        for &fi in &support_faces {
            let l = &out.faces[fi].loops[0];
            let (same, other) = (0..l.len()).fold((0, 0), |(a, b), i| {
                let e = (l[i], l[(i + 1) % l.len()]);
                (a + dir.contains(&e) as usize, b + dir.contains(&(e.1, e.0)) as usize)
            });
            if same > other {
                out.faces[fi].loops[0].reverse();
            }
        }
    }
    // corners, turned to face out
    let mut corners: HashMap<u32, Vec<u32>> = HashMap::default();
    let mut from = new_faces.len();
    let mut at_v = u32::MAX;
    let round_ids = |v: u32| -> Vec<u32> {
        let mut ids: Vec<u32> = all.iter().filter(|f| f.v == v).flat_map(|f| f.corners.iter().map(|c| m.faces[c.face as usize].id)).collect();
        ids.sort_unstable();
        ids.dedup();
        ids
    };
    // the corner faces are turned the way the faces round them go (their
    // own normal against the fan's says nothing at a concave end: a boss's
    // foot bevelled where its upright edge and an inset's diagonal meet,
    // Romain 5 Dec.); the normal only when the edges do not tell
    let mut dirs_out: HashSet<(u32, u32)> = HashSet::default();
    for f in &out.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                dirs_out.insert((l[i], l[(i + 1) % l.len()]));
            }
        }
    }
    for (mut lp, around, mat, v, sides, fnrm) in patches {
        if at_v != u32::MAX {
            let ids = round_ids(at_v);
            for &id in &new_faces[from..] {
                corners.insert(id, ids.clone());
            }
        }
        from = new_faces.len();
        at_v = v;
        born.resize(out.pos.len(), last_v);
        last_v = v;
        let pv = m.pos[v as usize];
        let w = width_at(v);
        if let Some((sides, nrms, straight)) = sides {
            // turned the way the faces round it go (the strips, and the
            // faces a straight side runs through)
            let ring: Vec<u32> = sides.iter().flat_map(|x| x[..seg].iter().copied()).collect();
            let (same, other) = (0..ring.len()).fold((0, 0), |(a, b), i| {
                let e = (ring[i], ring[(i + 1) % ring.len()]);
                (a + dirs_out.contains(&e) as usize, b + dirs_out.contains(&(e.1, e.0)) as usize)
            });
            let flip = same > other || (same == other && out.loop_normal(&ring).dot(around) < 0.0);
            let nc = fnrm.iter().copied().sum::<DVec3>().try_normalize();
            // a straight side (a face between two edges not bevelled): the
            // flat Coons patch of the sides round the outline's middle; a
            // round's pole there, between a convex round and a concave one
            // (an upright edge rounded down onto a foot rounded on one
            // side only, Romain's cube of 6 Dec.), fell on the foot's strip
            let round = !opt.chamfer && !straight;
            corner_grid(&mut out, &sides, seg, flip, mat, if round { round_centre(&normals_of(m, v), pv, w) } else { None }, round.then_some(&nrms[..]), nc, &mut new_faces);
            continue;
        }
        let n = out.loop_normal(&lp);
        let (same, other) = (0..lp.len()).fold((0, 0), |(a, b), i| {
            let e = (lp[i], lp[(i + 1) % lp.len()]);
            (a + dirs_out.contains(&e) as usize, b + dirs_out.contains(&(e.1, e.0)) as usize)
        });
        if same > other || (same == other && n.dot(around) < 0.0) {
            lp.reverse();
        }
        let n = out.loop_normal(&lp);
        // flat already (a rentrant round ending on two faces of one plane:
        // the end of its fill lies in it): one face, whatever its outline
        let flat = {
            let pts: Vec<DVec3> = lp.iter().map(|&i| out.pos[i as usize]).collect();
            let span = pts.iter().map(|p| (*p - pts[0]).length()).fold(0.0, f64::max);
            n.try_normalize().is_some_and(|nn| pts.iter().all(|p| (*p - pts[0]).dot(nn).abs() <= 1e-7 * span.max(1e-9)))
        };
        if seg >= 2 && lp.len() >= 5 && !flat {
            // an irregular corner: a fan round its middle, put on the
            // round's sphere when there is one
            let pts: Vec<DVec3> = lp.iter().map(|&i| out.pos[i as usize]).collect();
            let c = pts.iter().copied().sum::<DVec3>() / pts.len() as f64;
            let mut centre = c;
            if !opt.chamfer {
                if let Some(o) = round_centre(&normals_of(m, v), pv, w) {
                    let r = pts.iter().map(|p| (*p - o).length()).sum::<f64>() / pts.len() as f64;
                    if let Some(d) = (c - o).try_normalize() {
                        centre = o + d * r;
                    }
                }
            }
            let ci = out.add_vert(centre);
            let n = lp.len();
            for i in 0..n {
                let tri = vec![lp[i], lp[(i + 1) % n], ci];
                let id = out.new_id();
                out.faces.push(Face { loops: vec![tri], id, mat });
                new_faces.push(id);
            }
        } else {
            let id = out.new_id();
            out.faces.push(Face { loops: vec![lp], id, mat });
            new_faces.push(id);
        }
    }
    if at_v != u32::MAX {
        let ids = round_ids(at_v);
        for &id in &new_faces[from..] {
            corners.insert(id, ids.clone());
        }
    }
    born.resize(out.pos.len(), last_v);
    out.tidy();
    Ok(Pass { mesh: out, width: w, clamped, new_faces, born, widths: wv, parents, corners })
}

/// The great-circle way from one unit vector to another.
fn slerp(a: DVec3, b: DVec3, t: f64) -> DVec3 {
    let th = a.dot(b).clamp(-1.0, 1.0).acos();
    if th < 1e-9 {
        return a;
    }
    ((a * ((1.0 - t) * th).sin() + b * (t * th).sin()) / th.sin()).normalize_or(a)
}

/// The point at the fraction `t` of the arc from `p0` to `p1` that leaves
/// and arrives square to the surface normals there (`n0`, `n1`): the conic
/// tangent to both tangent planes, a circle's arc when the two points and
/// normals are a sphere's. With its normal (turned evenly from one to the
/// other). A straight line when the normals do not allow one.
fn arc_at(p0: DVec3, n0: DVec3, p1: DVec3, n1: DVec3, t: f64) -> (DVec3, DVec3) {
    let nrm = slerp(n0, n1, t);
    let d = p1 - p0;
    let len = d.length();
    let lin = (p0.lerp(p1, t), nrm);
    if len < 1e-12 || t <= 0.0 || t >= 1.0 {
        return if t >= 1.0 { (p1, n1) } else if t <= 0.0 { (p0, n0) } else { lin };
    }
    let (Some(t0), Some(t1)) = ((d - n0 * d.dot(n0)).try_normalize(), (d - n1 * d.dot(n1)).try_normalize()) else { return lin };
    // the nearest points of the two tangent lines p0 + s t0 and p1 - u t1
    let b = t0.dot(t1);
    let den = 1.0 - b * b;
    if den < 1e-9 {
        return lin;
    }
    let w0 = p0 - p1;
    let (dd, e) = (t0.dot(w0), -t1.dot(w0));
    let s = (-b * e - dd) / den;
    let u = (e + b * dd) / den;
    if !(s > 1e-9 * len && u > 1e-9 * len && s < 8.0 * len && u < 8.0 * len) {
        return lin;
    }
    let ctrl = ((p0 + t0 * s) + (p1 - t1 * u)) * 0.5;
    let w = ((1.0 + b) * 0.5).max(0.0).sqrt();
    let eval = |x: f64| {
        let (b0, b1, b2) = ((1.0 - x) * (1.0 - x), 2.0 * x * (1.0 - x) * w, x * x);
        (p0 * b0 + ctrl * b1 + p1 * b2) / (b0 + b1 + b2)
    };
    // even steps along it
    const N: usize = 48;
    let mut acc = [0.0; N + 1];
    let mut prev = p0;
    for k in 1..=N {
        let q = eval(k as f64 / N as f64);
        acc[k] = acc[k - 1] + (q - prev).length();
        prev = q;
    }
    let want = acc[N] * t;
    let mut j = 0;
    while j + 1 < N && acc[j + 1] < want {
        j += 1;
    }
    let f = ((want - acc[j]) / (acc[j + 1] - acc[j]).max(1e-300)).clamp(0.0, 1.0);
    (eval((j as f64 + f) / N as f64), nrm)
}

/// A corner of k sides, filled as Maya does: n even, k grids of (n / 2)²
/// quads round a pole in the middle; n odd, k grids of ((n - 1) / 2)², a
/// strip between each two and a k-sided face in the middle. `sides[i]`
/// runs from corner q(i-1) to q(i), n segments: a bevelled edge's
/// profile, or a straight line across a face between two edges not
/// bevelled.
///
/// A round's (`nrm`: each side's normals out at its start and its end,
/// the faces it runs from and to; `nc` the faces' mean round the point):
/// every point of the sides has the round's normal there (turned evenly
/// from one face's to the next's), the pole is where an arc from each
/// side's middle can arrive square to the mean of the faces' normals, and
/// every line inside is an arc leaving and arriving square to the normals
/// at its ends. So the patch is tangent to the three strips whatever the
/// angles between the faces (a chamfered cube's corner, where one edge
/// turns 45° and the two others 90°: put on one sphere it stood out as a
/// bump), and on three equal edges it is the sphere's eighth (`o`: then
/// put exactly on it). A chamfer's: the flat Coons patch of the sides.
fn corner_grid(out: &mut Mesh, sides: &[Vec<u32>], n: usize, flip: bool, mat: u16, o: Option<DVec3>, nrm: Option<&[(DVec3, DVec3)]>, nc: Option<DVec3>, new_faces: &mut Vec<u32>) {
    let k = sides.len();
    let bpts: Vec<DVec3> = sides.iter().flatten().map(|&i| out.pos[i as usize]).collect();
    let mid = bpts.iter().copied().sum::<DVec3>() / bpts.len() as f64;
    let first_new = out.pos.len();
    let pos = |out: &Mesh, i: u32| out.pos[i as usize];
    let m = n / 2;
    let odd = n % 2 == 1;
    let nrm = nrm.filter(|x| x.len() == k);
    // the normal at every point of the patch (a round's)
    let mut vn: HashMap<u32, DVec3> = HashMap::default();
    if let Some(nr) = nrm {
        for i in 0..k {
            let (a, b) = nr[i];
            for j in 0..=n {
                vn.insert(sides[i][j], slerp(a, b, j as f64 / n as f64));
            }
        }
    }
    let smooth = nrm.is_some();
    // a point between two of the patch's: on their arc (a round), else on
    // the straight line
    let between = |out: &Mesh, vn: &HashMap<u32, DVec3>, a: u32, b: u32, t: f64| -> (DVec3, DVec3) {
        let (pa, pb) = (pos(out, a), pos(out, b));
        match (smooth, vn.get(&a), vn.get(&b)) {
            (true, Some(&na), Some(&nb)) => arc_at(pa, na, pb, nb, t),
            _ => (pa.lerp(pb, t), DVec3::ZERO),
        }
    };
    // a line of `segs` from a to b, its inner points new
    let line = |out: &mut Mesh, vn: &mut HashMap<u32, DVec3>, a: u32, b: u32, segs: usize| -> Vec<u32> {
        let mut ids = vec![a];
        for j in 1..segs {
            let (p, nn) = between(out, vn, a, b, j as f64 / segs as f64);
            let id = out.add_vert(p);
            vn.insert(id, nn);
            ids.push(id);
        }
        ids.push(b);
        ids
    };
    // the pole: where an arc from each side's middle (M, its normal nm)
    // arrives square to `nc`: a circle's chord is square to the sum of
    // its ends' normals, so (C - M) · (nm + nc) = 0 for each side; held
    // near the point over the corners' middle that suits them on average
    let pole = |out: &Mesh, mids: &[(DVec3, DVec3)], nc: DVec3| -> DVec3 {
        let g = (0..k).map(|i| pos(out, sides[i][n])).sum::<DVec3>() / k as f64;
        let mut h = 0.0;
        let mut a = glam::DMat3::ZERO;
        let mut b = DVec3::ZERO;
        for &(pm, nm) in mids {
            let ax = nm + nc;
            h += (pm - g).dot(ax) / nc.dot(ax).max(0.2);
            a += glam::DMat3::from_cols(ax * ax.x, ax * ax.y, ax * ax.z);
            b += ax * ax.dot(pm);
        }
        let c0 = g + nc * (h / mids.len() as f64);
        let eps = 0.05 * (a.x_axis.x + a.y_axis.y + a.z_axis.z) / 3.0;
        let a = a + glam::DMat3::from_diagonal(DVec3::splat(eps));
        let c = a.inverse() * (b + c0 * eps);
        let size = bpts.iter().map(|p| (*p - g).length()).fold(0.0, f64::max);
        if c.is_finite() && (c - c0).length() < 0.5 * size {
            c
        } else {
            c0
        }
    };
    let nc = nc.filter(|_| nrm.is_some());
    // every face below runs the sides' way round; turned over all
    // together (`flip`) when that loop faces in (one by one, a saddle's
    // would not agree)
    let mut face = |out: &mut Mesh, mut l: Vec<u32>| {
        l.dedup();
        if l.len() > 1 && l.first() == l.last() {
            l.pop();
        }
        if l.len() < 3 {
            return;
        }
        if flip {
            l.reverse();
        }
        let id = out.new_id();
        out.faces.push(Face { loops: vec![l], id, mat });
        new_faces.push(id);
    };
    // the grid between four sides: g[a][b], a = 0..p, b = 0..q;
    // bottom g[a][0], top g[a][q], left g[0][b], right g[p][b]
    let grid = |out: &mut Mesh, vn: &mut HashMap<u32, DVec3>, bottom: &[u32], top: &[u32], left: &[u32], right: &[u32], face: &mut dyn FnMut(&mut Mesh, Vec<u32>)| {
        let (p, q) = (bottom.len() - 1, left.len() - 1);
        let c00 = pos(out, bottom[0]);
        let cp0 = pos(out, bottom[p]);
        let c0q = pos(out, top[0]);
        let cpq = pos(out, top[p]);
        let mut g = vec![vec![0u32; q + 1]; p + 1];
        for a in 0..=p {
            for b in 0..=q {
                g[a][b] = if b == 0 {
                    bottom[a]
                } else if b == q {
                    top[a]
                } else if a == 0 {
                    left[b]
                } else if a == p {
                    right[b]
                } else {
                    let (s, t) = (a as f64 / p as f64, b as f64 / q as f64);
                    if smooth {
                        // on the arc across and the arc up, their middle
                        let (x1, n1) = between(out, vn, left[b], right[b], s);
                        let (x2, n2) = between(out, vn, bottom[a], top[a], t);
                        let id = out.add_vert((x1 + x2) * 0.5);
                        vn.insert(id, (n1 + n2).normalize_or(n1));
                        id
                    } else {
                        let x = pos(out, left[b]) * (1.0 - s) + pos(out, right[b]) * s + pos(out, bottom[a]) * (1.0 - t) + pos(out, top[a]) * t
                            - (c00 * (1.0 - s) * (1.0 - t) + cp0 * s * (1.0 - t) + c0q * (1.0 - s) * t + cpq * s * t);
                        out.add_vert(x)
                    }
                };
            }
        }
        for a in 0..p {
            for b in 0..q {
                face(out, vec![g[a][b], g[a + 1][b], g[a + 1][b + 1], g[a][b + 1]]);
            }
        }
    };
    if !odd {
        // the pole, and a spoke from each side's middle to it
        let cp = match nc {
            Some(nc) => {
                let mids: Vec<(DVec3, DVec3)> = (0..k).map(|i| (pos(out, sides[i][m]), vn[&sides[i][m]])).collect();
                pole(out, &mids, nc)
            }
            None => mid,
        };
        let c = out.add_vert(cp);
        if let Some(nc) = nc {
            vn.insert(c, nc);
        }
        let spokes: Vec<Vec<u32>> = (0..k).map(|i| line(out, &mut vn, sides[i][m], c, m)).collect(); // M_i → C
        for i in 0..k {
            let j = (i + 1) % k;
            // corners C, M_i, q_i, M_j: bottom C → M_i, right M_i → q_i,
            // left C → M_j, top M_j → q_i
            let bottom: Vec<u32> = spokes[i].iter().rev().copied().collect();
            let right: Vec<u32> = sides[i][m..=n].to_vec();
            let left: Vec<u32> = spokes[j].iter().rev().copied().collect();
            let top: Vec<u32> = sides[j][..=m].iter().rev().copied().collect();
            grid(out, &mut vn, &bottom, &top, &left, &right, &mut face);
        }
    } else {
        // the middle face's corners, one towards each corner q
        let f = 0.5 / (m as f64 + 0.5);
        let d: Vec<u32> = match (nc, nrm) {
            (Some(nc), Some(nr)) => {
                // round the pole the patch would have (not a point of it)
                let mids: Vec<(DVec3, DVec3)> = (0..k).map(|i| between(out, &vn, sides[i][m], sides[i][m + 1], 0.5)).collect();
                let cp = pole(out, &mids, nc);
                (0..k)
                    .map(|i| {
                        let (p, nn) = arc_at(cp, nc, pos(out, sides[i][n]), nr[i].1, f);
                        let id = out.add_vert(p);
                        vn.insert(id, nn);
                        id
                    })
                    .collect()
            }
            _ => (0..k).map(|i| out.add_vert(mid.lerp(pos(out, sides[i][n]), f))).collect(),
        };
        // spokes A_i = side i's [m + 1] → D_i, B_i = side i+1's [m] → D_i
        let sa: Vec<Vec<u32>> = (0..k).map(|i| line(out, &mut vn, sides[i][m + 1], d[i], m)).collect();
        let sb: Vec<Vec<u32>> = (0..k).map(|i| line(out, &mut vn, sides[(i + 1) % k][m], d[i], m)).collect();
        for i in 0..k {
            let j = (i + 1) % k;
            if m >= 1 {
                // corners D_i, A_i, q_i, B_i
                let bottom: Vec<u32> = sa[i].iter().rev().copied().collect(); // D → A
                let right: Vec<u32> = sides[i][m + 1..=n].to_vec(); // A → q
                let left: Vec<u32> = sb[i].iter().rev().copied().collect(); // D → B
                let top: Vec<u32> = sides[j][..=m].iter().rev().copied().collect(); // B → q
                grid(out, &mut vn, &bottom, &top, &left, &right, &mut face);
            }
            // the strip on side j: between B_i (side j's [m] → D_i) and
            // A_j (side j's [m + 1] → D_j)
            for t in 0..m {
                face(out, vec![sb[i][t], sa[j][t], sa[j][t + 1], sb[i][t + 1]]);
            }
        }
        face(out, d.clone());
    }
    // three equal rounds: the sides lie on one sphere, the inside put
    // exactly on it
    if let (true, Some(o)) = (smooth, o) {
        let r = sides.iter().map(|x| (pos(out, x[n]) - o).length()).sum::<f64>() / k as f64;
        if r > 1e-12 && bpts.iter().all(|p| ((*p - o).length() - r).abs() <= 1e-6 * r) {
            for q in &mut out.pos[first_new..] {
                if let Some(dn) = (*q - o).try_normalize() {
                    *q = o + dn * r;
                }
            }
        }
    }
}

/// The point `w` inside every plane through `p` with these outward normals
/// (least squares); None when they do not hold it (all parallel).
fn round_centre(normals: &[DVec3], p: DVec3, w: f64) -> Option<DVec3> {
    let mut a = glam::DMat3::ZERO;
    let mut b = DVec3::ZERO;
    let mut uniq: Vec<DVec3> = Vec::new();
    for &n in normals {
        if uniq.iter().any(|u| u.dot(n) > 1.0 - 1e-6) {
            continue;
        }
        uniq.push(n);
        a += glam::DMat3::from_cols(n * n.x, n * n.y, n * n.z);
        b += n * -w;
    }
    if a.determinant().abs() < 1e-6 {
        return None;
    }
    Some(p + a.inverse() * b)
}

/// The profile at an edge's end: the round's cross-section square to the
/// edge (an arc about the edge's line, so tangent to both faces), each of
/// its points pushed along the edge onto the end's plane (through the old
/// point and the profile's two ends). So the strip's rows run straight
/// along the edge and its quads stay flat, at a mitre or against a face.
///
/// At a corner where three or more rounds meet (`through_v` false), the
/// end's plane is the one through the profile's ends as square to the
/// edge as it can be: through the old point it would lean back towards
/// it and the corner patch between the three profiles became a star.
fn end_profile(v: DVec3, dir: DVec3, l: DVec3, r: DVec3, seg: usize, chamfer: bool, through_v: bool) -> Vec<DVec3> {
    if chamfer || seg <= 1 {
        return profile_points(l, r, v, seg, true);
    }
    // one side kept at v (a run's end whose rim goes on nearly in line):
    // the strip ends on the edge from v to the other side's point, its
    // profile that straight piece of edge (laid in the face round it, a
    // curve there stood out of the part, Romain's rim of 4 déc.)
    let tiny = 1e-9 * ((l - v).length() + (r - v).length()).max(1e-30);
    if through_v && ((l - v).length() <= tiny || (r - v).length() <= tiny) {
        return (0..=seg).map(|j| l.lerp(r, j as f64 / seg as f64)).collect();
    }
    let lp = l - dir * (l - v).dot(dir);
    let rp = r - dir * (r - v).dot(dir);
    let cross = profile_points(lp, rp, v, seg, false);
    let mut nm = (l - v).cross(r - v);
    if nm.length() < 1e-9 * ((l - v).length() * (r - v).length()).max(1e-30) {
        nm = dir;
    }
    let mut at = v;
    if !through_v {
        let c = r - l;
        nm = if c.length_squared() > 1e-18 { dir - c * (dir.dot(c) / c.length_squared()) } else { dir };
        at = l;
    }
    let den = dir.dot(nm);
    let mut out: Vec<DVec3> = cross
        .iter()
        .map(|&q| if den.abs() < 1e-12 { q } else { q - dir * ((q - at).dot(nm) / den) })
        .collect();
    out[0] = l;
    *out.last_mut().unwrap() = r;
    out
}


/// Points where the surface touches itself.
fn pinch_points(m: &Mesh) -> HashSet<u32> {
    let mut out = HashSet::default();
    // a face through a point twice: in one ring, its outline and a hole's
    // ring touching there, or two pieces of one face (one id) touching
    let mut seen: HashSet<(u32, u32)> = HashSet::default();
    for f in &m.faces {
        for l in &f.loops {
            for &v in l {
                if !seen.insert((f.id, v)) {
                    out.insert(v);
                }
            }
        }
    }
    let mut fan_count: HashMap<u32, usize> = HashMap::default();
    for f in fans(m) {
        *fan_count.entry(f.v).or_default() += 1;
    }
    out.extend(fan_count.into_iter().filter(|(_, n)| *n > 1).map(|(v, _)| v));
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let q = 1e-7 * size;
    let mut at: HashMap<(i64, i64, i64), Vec<u32>> = HashMap::default();
    let used: HashSet<u32> = m.faces.iter().flat_map(|f| f.corners()).collect();
    for &v in &used {
        let p = m.pos[v as usize] / q;
        at.entry((p.x.round() as i64, p.y.round() as i64, p.z.round() as i64)).or_default().push(v);
    }
    for (k, vs) in &at {
        // the neighbouring cells too (a point on a cell's border)
        let mut all = vs.clone();
        for dx in -1..=1 {
            for dy in -1..=1 {
                for dz in -1..=1 {
                    if (dx, dy, dz) != (0, 0, 0) {
                        if let Some(o) = at.get(&(k.0 + dx, k.1 + dy, k.2 + dz)) {
                            all.extend(o);
                        }
                    }
                }
            }
        }
        if all.len() > 1 {
            out.extend(vs);
        }
    }
    out
}

/// The old points where a go went wrong: an edge without its twin (or
/// run twice), a loop with a repeated point, a face folded over (turned
/// against its old normal, or its outline crossing itself in its plane),
/// two triangles crossing each other.
fn faults(m: &Mesh, p: &Pass, pinched: &HashSet<u32>) -> HashSet<u32> {
    let out = &p.mesh;
    let n_old = m.pos.len() as u32;
    let mut bad: HashSet<u32> = HashSet::default();
    let dbg = std::env::var("FORME_BEVEL_DEBUG").is_ok();
    let is_new = |v: u32| v >= n_old;
    // a face touched: one with a new point (or a new face)
    let old_ids: HashMap<u32, usize> = m.faces.iter().enumerate().map(|(i, f)| (f.id, i)).collect();
    let mark = |bad: &mut HashSet<u32>, vs: &[u32]| {
        for &v in vs {
            let b = p.born[v as usize];
            if b != u32::MAX {
                bad.insert(b);
            }
        }
    };
    // edges
    let mut cnt: HashMap<(u32, u32), u32> = HashMap::default();
    for f in &out.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                *cnt.entry((l[i], l[(i + 1) % l.len()])).or_default() += 1;
            }
        }
    }
    let old_cnt: HashSet<(u32, u32)> = {
        let mut h = HashSet::default();
        for f in &m.faces {
            for l in &f.loops {
                for i in 0..l.len() {
                    h.insert((l[i], l[(i + 1) % l.len()]));
                }
            }
        }
        h
    };
    for (&(a, b), &c) in &cnt {
        let twin = cnt.get(&(b, a)).copied().unwrap_or(0);
        if c > 1 || (twin != 1 && !(old_cnt.contains(&(a, b)) && !old_cnt.contains(&(b, a)))) {
            if dbg {
                eprintln!("  edge {a}-{b} x{c} twin {twin} at {:.3}", out.pos[a as usize]);
            }
            mark(&mut bad, &[a, b]);
        }
    }
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let eps = 1e-9 * size;
    // faces
    let mut touched = vec![false; out.faces.len()];
    for (fi, f) in out.faces.iter().enumerate() {
        let any_new = f.loops.iter().flatten().any(|&v| is_new(v));
        touched[fi] = any_new || old_ids.get(&f.id).map(|&o| m.faces[o].loops != f.loops).unwrap_or(true);
        if !touched[fi] {
            continue;
        }
        for l in &f.loops {
            // a point met twice: wrong unless the part touched itself there
            let mut s: Vec<u32> = l.clone();
            s.sort_unstable();
            let twice = s.windows(2).any(|w| w[0] == w[1] && !pinched.contains(&w[0]));
            if twice || l.len() < 3 {
                if dbg {
                    eprintln!("  degenerate loop of {} at {:.3}", l.len(), out.pos[l[0] as usize]);
                }
                mark(&mut bad, l);
            }
            for i in 0..l.len() {
                if (out.pos[l[i] as usize] - out.pos[l[(i + 1) % l.len()] as usize]).length() < eps {
                    mark(&mut bad, &[l[i], l[(i + 1) % l.len()]]);
                }
            }
        }
        // an old face cut down: still facing its old way, its outline not
        // crossing itself
        if let Some(&of) = old_ids.get(&f.id) {
            let n_old_f = m.face_normal(of);
            let n_new = out.loop_normal(&f.loops[0]);
            if n_new.length() < 1e-12 || n_new.normalize().dot(n_old_f) < 0.5 {
                if dbg {
                    eprintln!("  face {} turned over at {:.3}", f.id, out.pos[f.loops[0][0] as usize]);
                }
                mark(&mut bad, &f.loops.concat());
                continue;
            }
            let crossing = loops_cross(out, &f.loops, n_old_f, size);
            if !crossing.is_empty() {
                if dbg {
                    eprintln!("  face {} outline crosses at {:.3}", f.id, out.pos[crossing[0] as usize]);
                    if std::env::var("FORME_BEVEL_DEBUG").map(|x| x == "2").unwrap_or(false) {
                        eprintln!("    old loops {:?}", m.faces[of].loops.iter().map(|l| l.iter().map(|&v| m.pos[v as usize]).map(|p| format!("{:.3},{:.3},{:.3}", p.x, p.y, p.z)).collect::<Vec<_>>()).collect::<Vec<_>>());
                        eprintln!("    new loops {:?}", f.loops.iter().map(|l| l.iter().map(|&v| format!("{v}:{:.3},{:.3},{:.3}", out.pos[v as usize].x, out.pos[v as usize].y, out.pos[v as usize].z)).collect::<Vec<_>>()).collect::<Vec<_>>());
                        eprintln!("    crossing {:?}", crossing);
                    }
                }
                mark(&mut bad, &crossing);
            }
        }
    }
    // triangles crossing (at least one of a touched face)
    let mut tris: Vec<([u32; 3], bool)> = Vec::new();
    for f in 0..out.faces.len() {
        for t in crate::tess::triangulate(out, f) {
            tris.push((t, touched[f]));
        }
    }
    for (i, j) in crossing_pairs(out, &tris, size) {
        if dbg {
            eprintln!("  triangles cross at {:.3}", out.pos[tris[i].0[0] as usize]);
        }
        let vs: Vec<u32> = tris[i].0.iter().chain(tris[j].0.iter()).copied().filter(|&v| is_new(v)).collect();
        if vs.is_empty() {
            mark(&mut bad, &tris[i].0);
            mark(&mut bad, &tris[j].0);
        } else {
            mark(&mut bad, &vs);
        }
    }
    bad
}

/// The points of a face's loops (in its plane) on two edges that cross.
fn loops_cross(m: &Mesh, loops: &[Vec<u32>], n: DVec3, size: f64) -> Vec<u32> {
    let u = n.any_orthonormal_vector();
    let v = n.cross(u);
    let p2 = |i: u32| {
        let p = m.pos[i as usize];
        glam::DVec2::new(p.dot(u), p.dot(v))
    };
    let mut segs: Vec<(u32, u32)> = Vec::new();
    for l in loops {
        for i in 0..l.len() {
            segs.push((l[i], l[(i + 1) % l.len()]));
        }
    }
    let eps = 1e-6 * size;
    let cross = |a: glam::DVec2, b: glam::DVec2| a.x * b.y - a.y * b.x;
    let mut out = Vec::new();
    // sorted by x for a sweep
    let mut order: Vec<usize> = (0..segs.len()).collect();
    let lo = |k: usize| p2(segs[k].0).x.min(p2(segs[k].1).x);
    let hi = |k: usize| p2(segs[k].0).x.max(p2(segs[k].1).x);
    order.sort_by(|&a, &b| lo(a).total_cmp(&lo(b)));
    for (ii, &i) in order.iter().enumerate() {
        let (a, b) = (p2(segs[i].0), p2(segs[i].1));
        let hx = hi(i);
        for &j in &order[ii + 1..] {
            if lo(j) > hx {
                break;
            }
            let (s0, s1) = segs[j];
            if s0 == segs[i].0 || s0 == segs[i].1 || s1 == segs[i].0 || s1 == segs[i].1 {
                continue;
            }
            let (c, d) = (p2(s0), p2(s1));
            // signed distances (mm) of each segment's ends from the other's line
            let lab = (b - a).length().max(1e-300);
            let lcd = (d - c).length().max(1e-300);
            let d1 = cross(b - a, c - a) / lab;
            let d2 = cross(b - a, d - a) / lab;
            let d3 = cross(d - c, a - c) / lcd;
            let d4 = cross(d - c, b - c) / lcd;
            if ((d1 > eps && d2 < -eps) || (d1 < -eps && d2 > eps)) && ((d3 > eps && d4 < -eps) || (d3 < -eps && d4 > eps)) {
                out.extend([segs[i].0, segs[i].1, s0, s1]);
            }
        }
    }
    out
}

/// Pairs of triangles (sharing no point, one at least flagged) that cross.
fn crossing_pairs(m: &Mesh, tris: &[([u32; 3], bool)], size: f64) -> Vec<(usize, usize)> {
    let eps = 1e-7 * size;
    let bb = |t: &[u32; 3]| {
        let p = t.map(|v| m.pos[v as usize]);
        (p[0].min(p[1]).min(p[2]), p[0].max(p[1]).max(p[2]))
    };
    let boxes: Vec<(DVec3, DVec3)> = tris.iter().map(|t| bb(&t.0)).collect();
    // cells sized by the flagged triangles
    let flagged: Vec<usize> = (0..tris.len()).filter(|&i| tris[i].1).collect();
    if flagged.is_empty() {
        return Vec::new();
    }
    let mean = flagged.iter().map(|&i| (boxes[i].1 - boxes[i].0).max_element()).sum::<f64>() / flagged.len() as f64;
    let cell = (mean * 2.0).max(size / 400.0);
    let key = |p: DVec3| ((p.x / cell).floor() as i64, (p.y / cell).floor() as i64, (p.z / cell).floor() as i64);
    let mut grid: HashMap<(i64, i64, i64), Vec<usize>> = HashMap::default();
    for &i in &flagged {
        let (a, b) = (key(boxes[i].0), key(boxes[i].1));
        for x in a.0..=b.0 {
            for y in a.1..=b.1 {
                for z in a.2..=b.2 {
                    grid.entry((x, y, z)).or_default().push(i);
                }
            }
        }
    }
    let seg_tri = |p: DVec3, q: DVec3, t: &[u32; 3]| -> bool {
        let (a, b, c) = (m.pos[t[0] as usize], m.pos[t[1] as usize], m.pos[t[2] as usize]);
        let n = (b - a).cross(c - a);
        let ln = n.length();
        if ln < 1e-20 {
            return false;
        }
        let (dp, dq) = ((p - a).dot(n) / ln, (q - a).dot(n) / ln);
        if (dp > eps && dq > eps) || (dp < -eps && dq < -eps) || (dp.abs() <= eps && dq.abs() <= eps) {
            return false;
        }
        let s = dp / (dp - dq);
        if s <= 1e-9 || s >= 1.0 - 1e-9 {
            return false;
        }
        let x = p + (q - p) * s;
        let inside = |u: DVec3, v: DVec3| (v - u).cross(x - u).dot(n) > eps * ln;
        inside(a, b) && inside(b, c) && inside(c, a)
    };
    let mut seen: HashSet<(usize, usize)> = HashSet::default();
    let mut out = Vec::new();
    for j in 0..tris.len() {
        let (a, b) = (key(boxes[j].0), key(boxes[j].1));
        if (b.0 - a.0 + 1) * (b.1 - a.1 + 1) * (b.2 - a.2 + 1) > 4096 {
            // a big triangle (a large face's): walk the flagged ones instead
            for &i in &flagged {
                test_pair(i, j, tris, &boxes, &seg_tri, m, &mut seen, &mut out);
            }
            continue;
        }
        for x in a.0..=b.0 {
            for y in a.1..=b.1 {
                for z in a.2..=b.2 {
                    if let Some(list) = grid.get(&(x, y, z)) {
                        for &i in list {
                            test_pair(i, j, tris, &boxes, &seg_tri, m, &mut seen, &mut out);
                        }
                    }
                }
            }
        }
    }
    out
}

#[allow(clippy::too_many_arguments)]
fn test_pair(i: usize, j: usize, tris: &[([u32; 3], bool)], boxes: &[(DVec3, DVec3)], seg_tri: &dyn Fn(DVec3, DVec3, &[u32; 3]) -> bool, m: &Mesh, seen: &mut HashSet<(usize, usize)>, out: &mut Vec<(usize, usize)>) {
    if i == j {
        return;
    }
    let (ti, tj) = (tris[i].0, tris[j].0);
    if ti.iter().any(|v| tj.contains(v)) {
        return;
    }
    let (a, b) = (boxes[i], boxes[j]);
    if a.1.x < b.0.x || b.1.x < a.0.x || a.1.y < b.0.y || b.1.y < a.0.y || a.1.z < b.0.z || b.1.z < a.0.z {
        return;
    }
    if !seen.insert((i.min(j), i.max(j))) {
        return;
    }
    let hit = (0..3).any(|k| seg_tri(m.pos[ti[k] as usize], m.pos[ti[(k + 1) % 3] as usize], &tj)) || (0..3).any(|k| seg_tri(m.pos[tj[k] as usize], m.pos[tj[(k + 1) % 3] as usize], &ti));
    if hit {
        out.push((i, j));
    }
}

/// How many pairs of the mesh's triangles cross each other (sharing no
/// point): a solid that folded through itself has some.
pub fn self_crossings(m: &Mesh) -> usize {
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0).max(1e-9);
    let mut tris: Vec<([u32; 3], bool)> = Vec::new();
    for f in 0..m.faces.len() {
        for t in crate::tess::triangulate(m, f) {
            tris.push((t, true));
        }
    }
    crossing_pairs(m, &tris, size).len()
}
