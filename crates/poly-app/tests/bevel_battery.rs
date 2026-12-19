//! Bevels after booleans, many ways: the stress model (6 holes, a slot, a
//! boss) with its cutters moved about (holes crossing, near the border,
//! the slot through holes), every hard edge or the booleans' seams picked,
//! bevelled at several widths and segments, round and chamfer. Each result
//! must be closed, well turned, not cross itself, and its volume near the
//! part's. FORME_BATTERY_N: how many layouts (default 30); FORME_BATTERY_DUMP=dir
//! writes the failing ones as .obj.

use forme_poly::bevel::BevelOptions;
use forme_poly::mesh::{self, check, Mesh};
use forme_poly::{tess, Op};
use glam::DVec3;
use poly_app::scene::{pairs_of_edges, BevelMod, BoolMod, Scene};
use poly_app::select;

struct Rng(u64);
impl Rng {
    fn f(&mut self) -> f64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 >> 11) as f64 / (1u64 << 53) as f64
    }
    fn r(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.f()
    }
}

fn moved(mut m: Mesh, d: DVec3) -> Mesh {
    m.translate(d);
    m
}

fn turned_x(mut m: Mesh) -> Mesh {
    for p in &mut m.pos {
        *p = DVec3::new(p.y, -p.x, p.z);
    }
    m
}

/// The stress model, its cutters placed by `rng` (layout 0: as in the
/// capture scenario).
fn layout(k: u64) -> (Scene, u32) {
    let mut rng = Rng(0x9E37_79B9_7F4A_7C15 ^ (k * 7919 + 1));
    let jit = if k == 0 { 0.0 } else { 1.0 };
    let mut s = Scene::default();
    let base = s.add("Block", mesh::cube(80.0, 30.0, 50.0));
    let mut tools = Vec::new();
    for i in 0..6 {
        let x = -30.0 + i as f64 * 12.0 + jit * rng.r(-7.0, 7.0);
        let z = (i as f64 - 2.5) * 5.0 + jit * rng.r(-12.0, 12.0);
        let r = 4.0 + i as f64 * 0.5 + jit * rng.r(-1.5, 2.5);
        let n = [16, 24, 32][(rng.f() * 3.0) as usize % 3];
        tools.push(s.add("Cylinder", moved(mesh::cylinder(r, 40.0, n), DVec3::new(x, -5.0, z))));
    }
    let sy = 30.0 + jit * rng.r(-6.0, 4.0);
    let sz = jit * rng.r(-15.0, 15.0);
    let slot = s.add("Cube", moved(turned_x(mesh::cube(12.0, 100.0, 12.0)), DVec3::new(-50.0, sy, sz)));
    let bx = 25.0 + jit * rng.r(-8.0, 8.0);
    let bz = -10.0 + jit * rng.r(-8.0, 12.0);
    let boss = s.add("Cylinder", moved(mesh::cylinder(10.0 + jit * rng.r(-3.0, 3.0), 12.0, 32), DVec3::new(bx, 26.0, bz)));
    let mut bools: Vec<BoolMod> = tools.iter().map(|&t| BoolMod { op: Op::Sub, tool: t, on: true, snap: 0.0, key: 0 }).collect();
    bools.push(BoolMod { op: Op::Sub, tool: slot, on: true, snap: 0.0, key: 0 });
    bools.push(BoolMod { op: Op::Union, tool: boss, on: true, snap: 0.0, key: 0 });
    for b in &bools {
        s.get_mut(b.tool).unwrap().tool_of = Some(base);
    }
    s.get_mut(base).unwrap().bools = bools;
    (s, base)
}

/// Triangles that cross each other (sharing no point): a bevel folded
/// through the part. A grid of boxes, then each pair's edges against the
/// other triangle.
fn crossings(m: &Mesh) -> usize {
    let mut tris: Vec<[u32; 3]> = Vec::new();
    for f in 0..m.faces.len() {
        tris.extend(tess::triangulate(m, f));
    }
    let size = m.bounds().map(|(a, b)| (b - a).length()).unwrap_or(1.0);
    let eps = 1e-7 * size;
    let cell = size / 64.0;
    let mut grid: std::collections::HashMap<(i64, i64, i64), Vec<usize>> = Default::default();
    let bb = |t: &[u32; 3]| {
        let p = t.map(|v| m.pos[v as usize]);
        (p[0].min(p[1]).min(p[2]), p[0].max(p[1]).max(p[2]))
    };
    for (i, t) in tris.iter().enumerate() {
        let (lo, hi) = bb(t);
        let (a, b) = ((lo / cell).floor(), (hi / cell).floor());
        for x in a.x as i64..=b.x as i64 {
            for y in a.y as i64..=b.y as i64 {
                for z in a.z as i64..=b.z as i64 {
                    grid.entry((x, y, z)).or_default().push(i);
                }
            }
        }
    }
    let seg_tri = |p: DVec3, q: DVec3, t: &[u32; 3]| -> bool {
        let (a, b, c) = (m.pos[t[0] as usize], m.pos[t[1] as usize], m.pos[t[2] as usize]);
        let n = (b - a).cross(c - a);
        if n.length() < 1e-20 {
            return false;
        }
        let (dp, dq) = ((p - a).dot(n) / n.length(), (q - a).dot(n) / n.length());
        if (dp > eps && dq > eps) || (dp < -eps && dq < -eps) || (dp.abs() <= eps && dq.abs() <= eps) {
            return false;
        }
        let s = dp / (dp - dq);
        let x = p + (q - p) * s;
        let inside = |u: DVec3, v: DVec3| (v - u).cross(x - u).dot(n) > eps * n.length();
        inside(a, b) && inside(b, c) && inside(c, a) && s > 1e-9 && s < 1.0 - 1e-9
    };
    let mut seen = std::collections::HashSet::new();
    let mut n = 0;
    for list in grid.values() {
        for (ii, &i) in list.iter().enumerate() {
            for &j in &list[ii + 1..] {
                let (ti, tj) = (tris[i], tris[j]);
                if ti.iter().any(|v| tj.contains(v)) || !seen.insert((i.min(j), i.max(j))) {
                    continue;
                }
                let (a, b) = (bb(&ti), bb(&tj));
                if a.1.x < b.0.x || b.1.x < a.0.x || a.1.y < b.0.y || b.1.y < a.0.y || a.1.z < b.0.z || b.1.z < a.0.z {
                    continue;
                }
                let hit = (0..3).any(|k| seg_tri(m.pos[ti[k] as usize], m.pos[ti[(k + 1) % 3] as usize], &tj)) || (0..3).any(|k| seg_tri(m.pos[tj[k] as usize], m.pos[tj[(k + 1) % 3] as usize], &ti));
                if hit {
                    n += 1;
                }
            }
        }
    }
    n
}

#[test]
fn bevels_after_booleans() {
    battery("holes", &layout);
}

/// The same on the module made of boxes only (`samples::cube_asset`):
/// pockets, vents 2 mm apart, a notch, a rail, a groove, moved about.
#[test]
fn bevels_on_cube_assets() {
    battery("cubes", &|k| {
        let a = poly_app::samples::cube_asset(k);
        (a.scene, a.body)
    });
}

fn battery(name: &str, layout: &dyn Fn(u64) -> (Scene, u32)) {
    let n: u64 = std::env::var("FORME_BATTERY_N").ok().and_then(|s| s.parse().ok()).unwrap_or(30);
    let dump = std::env::var("FORME_BATTERY_DUMP").ok();
    let mut fails: Vec<String> = Vec::new();
    let mut total = 0;
    let mut worst_ms = 0.0f64;
    let mut clamped = 0;
    let mut sharp = 0usize;
    let mut sum_ms = 0.0f64;
    for k in 0..n {
        let (s, base) = layout(k);
        let ev = s.evaluate();
        let e = &ev[&base];
        if let Some(err) = &e.error {
            fails.push(format!("layout {k}: the booleans: {err}"));
            continue;
        }
        let part = e.mesh.clone();
        let rep = check(&part);
        let deg0 = rep.degenerate;
        if rep.open > 0 || rep.bad > 0 {
            fails.push(format!("layout {k}: the booleans' part: {rep}"));
            continue;
        }
        let vol0 = part.volume();
        let sets = [("hard", select::hard_edges(&part, 30.0)), ("seams", select::boolean_edges(&part, &e.origin, None))];
        for (sname, edges) in &sets {
            let pairs = pairs_of_edges(&part, edges);
            let mut opts = Vec::new();
            for w in [0.3, 1.0, 2.0, 4.0] {
                for seg in [1usize, 3, 4] {
                    opts.push(BevelOptions { width: w, segments: seg, chamfer: false, stop: std::env::var("FORME_BEVEL_STOP").is_ok(), support: std::env::var("FORME_BEVEL_SUPPORT").is_ok() });
                }
                opts.push(BevelOptions { width: w, segments: 2, chamfer: true, stop: std::env::var("FORME_BEVEL_STOP").is_ok(), support: std::env::var("FORME_BEVEL_SUPPORT").is_ok() });
            }
            for opt in opts {
                total += 1;
                let mut s2 = s.clone();
                s2.get_mut(base).unwrap().bevels = vec![BevelMod { edges: pairs.clone(), opt, at: None, seam: None, mode: Default::default(), near: None, key: 0, on: true }];
                let tag = format!("layout {k} {sname} ({} edges) w {} seg {}{}", edges.len(), opt.width, opt.segments, if opt.chamfer { " chamfer" } else { "" });
                let r = std::panic::catch_unwind(|| s2.evaluate());
                let ev2 = match r {
                    Ok(v) => v,
                    Err(_) => {
                        fails.push(format!("{tag}: PANIC"));
                        continue;
                    }
                };
                let e2 = &ev2[&base];
                worst_ms = worst_ms.max(e2.ms);
                sum_ms += e2.ms;
                if let Some(err) = &e2.error {
                    fails.push(format!("{tag}: {err}"));
                    continue;
                }
                if e2.bevel_made.map(|b| b.1).unwrap_or(false) {
                    clamped += 1;
                }
                sharp += e2.left_sharp;
                if std::env::var("FORME_BATTERY_LIST").is_ok() {
                    eprintln!("CASE {tag}: sharp {} made {:?} {:.0} ms", e2.left_sharp, e2.bevel_made, e2.ms);
                }
                let m = &e2.mesh;
                let rep = check(m);
                let vol = m.volume();
                let cross = crossings(m);
                let mut why = Vec::new();
                if rep.open > 0 || rep.bad > 0 || rep.zero > 0 || rep.degenerate > deg0 {
                    why.push(format!("{rep}"));
                }
                if !(vol > 0.7 * vol0 && vol < 1.1 * vol0) {
                    why.push(format!("volume {vol:.0} against {vol0:.0}"));
                }
                if cross > 0 {
                    why.push(format!("{cross} triangle pairs cross"));
                }
                if !why.is_empty() {
                    if let Some(d) = &dump {
                        std::fs::create_dir_all(d).ok();
                        let name = tag.replace([' ', '(', ')'], "_");
                        std::fs::write(format!("{d}/{name}.obj"), obj(m)).ok();
                    }
                    fails.push(format!("{tag}: {}", why.join(", ")));
                }
            }
        }
    }
    eprintln!("bevel battery ({name}): {total} bevels on {n} layouts, {} failed, {clamped} clamped somewhere, {sharp} edges left sharp in all, slowest {worst_ms:.0} ms, mean {:.0} ms", fails.len(), sum_ms / total.max(1) as f64);
    for f in fails.iter().take(60) {
        eprintln!("  {f}");
    }
    assert!(fails.is_empty(), "{} of {total} failed", fails.len());
}

fn obj(m: &Mesh) -> String {
    let mut s = String::new();
    for p in &m.pos {
        s += &format!("v {} {} {}\n", p.x, p.y, p.z);
    }
    for f in 0..m.faces.len() {
        for t in tess::triangulate(m, f) {
            s += &format!("f {} {} {}\n", t[0] + 1, t[1] + 1, t[2] + 1);
        }
    }
    s
}

#[test]
#[ignore]
fn battery_probe() {
    let k: u64 = std::env::var("K").ok().and_then(|s| s.parse().ok()).unwrap_or(0);
    let w: f64 = std::env::var("W").ok().and_then(|s| s.parse().ok()).unwrap_or(0.3);
    let seg: usize = std::env::var("SEG").ok().and_then(|s| s.parse().ok()).unwrap_or(1);
    let seams = std::env::var("SEAMS").is_ok();
    let (s, base) = if std::env::var("CUBES").is_ok() {
        let a = poly_app::samples::cube_asset(k);
        (a.scene, a.body)
    } else {
        layout(k)
    };
    let ev = s.evaluate();
    let part = ev[&base].mesh.clone();
    eprintln!("part {} faces, {}, error {:?}", part.faces.len(), check(&part), ev[&base].error);
    eprintln!("part crossings {}", crossings(&part));
    let c = mesh::cube(20.0, 20.0, 20.0);
    let r = forme_poly::bevel::bevel(&c, &c.edges(), BevelOptions { width: 3.0, segments: 4, chamfer: false, stop: std::env::var("FORME_BEVEL_STOP").is_ok(), support: std::env::var("FORME_BEVEL_SUPPORT").is_ok() }).unwrap();
    eprintln!("cube crossings {}", crossings(&r.mesh));
    let edges = if seams { select::boolean_edges(&part, &ev[&base].origin, None) } else { select::hard_edges(&part, 30.0) };
    let v296: usize = std::env::var("V").ok().and_then(|s| s.parse().ok()).unwrap_or(usize::MAX);
    if v296 < part.pos.len() {
        let t = part.topo();
        for f in 0..part.faces.len() {
            for l in &part.faces[f].loops {
                if let Some(i) = l.iter().position(|&x| x as usize == v296) {
                    let n = l.len();
                    let (pp, nn) = (l[(i + n - 1) % n], l[(i + 1) % n]);
                    eprintln!("  around: face {f} id {} prev {pp} {:.2} next {nn} {:.2} sel(prev) {} sel(next) {}", part.faces[f].id, part.pos[pp as usize], part.pos[nn as usize], edges.contains(&mesh::ekey(pp, v296 as u32)), edges.contains(&mesh::ekey(nn, v296 as u32)));
                }
            }
        }
        let _ = t;
    }
    let r = forme_poly::bevel::bevel(&part, &edges, BevelOptions { width: w, segments: seg, chamfer: false, stop: std::env::var("FORME_BEVEL_STOP").is_ok(), support: std::env::var("FORME_BEVEL_SUPPORT").is_ok() }).unwrap();
    let m = &r.mesh;
    eprintln!("{} width {} clamped {} left sharp {} of {}", check(m), r.width, r.clamped, r.left_sharp, edges.len());
    let mut cnt: std::collections::HashMap<(u32, u32), u32> = Default::default();
    for f in &m.faces {
        for l in &f.loops {
            for i in 0..l.len() {
                *cnt.entry((l[i], l[(i + 1) % l.len()])).or_default() += 1;
            }
        }
    }
    for (&(a, b), &c) in &cnt {
        if c > 1 || cnt.get(&(b, a)).copied().unwrap_or(0) != 1 {
            let p = (m.pos[a as usize] + m.pos[b as usize]) * 0.5;
            let near = part.pos.iter().enumerate().min_by(|x, y| (*x.1 - p).length().total_cmp(&(*y.1 - p).length())).unwrap();
            eprintln!("bad edge {a}-{b} x{c} at {p:.2}, old point {} {:.2}", near.0, near.1);
            for (fi, f) in m.faces.iter().enumerate() {
                if f.loops.iter().any(|l| (0..l.len()).any(|i| l[i] == a && l[(i + 1) % l.len()] == b)) {
                    eprintln!("   face {fi} id {} loops {:?}", f.id, f.loops.iter().map(|l| l.len()).collect::<Vec<_>>());
                }
            }
        }
    }
    // where: the crossing triangles' middles, and the nearest old vertex
    let mut tris: Vec<[u32; 3]> = Vec::new();
    let mut tf = Vec::new();
    for f in 0..m.faces.len() {
        for t in tess::triangulate(m, f) {
            tris.push(t);
            tf.push(f);
        }
    }
    let mut spots: Vec<DVec3> = Vec::new();
    let single = |a: usize, b: usize| {
        let mut mm = Mesh::new();
        for &i in &[a, b] {
            let ids: Vec<u32> = tris[i].iter().map(|&v| mm.add_vert(m.pos[v as usize])).collect();
            mm.add_face(vec![ids], 0);
        }
        crossings(&mm) > 0
    };
    for i in 0..tris.len() {
        for j in i + 1..tris.len() {
            if tris[i].iter().any(|v| tris[j].contains(v)) {
                continue;
            }
            let ci = tris[i].iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / 3.0;
            let cj = tris[j].iter().map(|&v| m.pos[v as usize]).sum::<DVec3>() / 3.0;
            if (ci - cj).length() > 3.0 * w + 5.0 {
                continue;
            }
            if single(i, j) {
                if spots.iter().all(|s| (*s - ci).length() > 1.0) {
                    spots.push(ci);
                    let near = part.pos.iter().enumerate().min_by(|a, b| (*a.1 - ci).length().total_cmp(&(*b.1 - ci).length())).unwrap();
                    eprintln!("cross at {ci:.2} (faces {} {}, sizes {} {}) near old point {} {:.2}", tf[i], tf[j], m.faces[tf[i]].loops[0].len(), m.faces[tf[j]].loops[0].len(), near.0, near.1);
                }
            }
        }
    }
}

/// The `bevel` capture's part (a block, a hole down, a hole across) with
/// every edge bevelled, as B in Object mode.
#[test]
fn every_edge_of_the_capture_part() {
    let base = mesh::cube(40.0, 24.0, 30.0);
    let cyl = moved(mesh::cylinder(6.0, 40.0, 32), DVec3::new(6.0, -8.0, 2.0));
    let side = moved(turned_x(mesh::cylinder(4.0, 60.0, 24)), DVec3::new(-30.0, 10.0, -4.0));
    let a = forme_poly::boolean(&base, &cyl, Op::Sub).unwrap().mesh;
    let m = forme_poly::boolean(&a, &side, Op::Sub).unwrap().mesh;
    eprintln!("part: {}", check(&m));
    let edges = m.edges();
    for w in [0.5, 1.0, 2.0] {
        let out = forme_poly::bevel::bevel(&m, &edges, BevelOptions { width: w, segments: 3, chamfer: false, stop: std::env::var("FORME_BEVEL_STOP").is_ok(), support: std::env::var("FORME_BEVEL_SUPPORT").is_ok() }).unwrap();
        let r = check(&out.mesh);
        eprintln!("w {w}: {r}, left sharp {}", out.left_sharp);
        assert!(r.open == 0 && r.bad == 0 && r.zero == 0 && r.degenerate <= check(&m).degenerate);
    }
}
