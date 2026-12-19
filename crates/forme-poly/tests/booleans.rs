use forme_poly::mesh::{check, cube, cylinder, sphere};
use forme_poly::{boolean, Op};
use glam::DVec3;

#[test]
fn primitives_are_closed_and_face_out() {
    for (name, m) in [("cube", cube(10.0, 10.0, 10.0)), ("cyl", cylinder(5.0, 10.0, 24)), ("sphere", sphere(5.0, 16, 8))] {
        let r = check(&m);
        assert!(r.closed(), "{name}: {r}");
        assert!(m.volume() > 0.0, "{name}: volume {}", m.volume());
    }
}

#[test]
fn cylinder_through_a_cube_leaves_faces_with_holes() {
    let a = cube(20.0, 20.0, 20.0);
    let mut c = cylinder(4.0, 40.0, 32);
    c.translate(DVec3::new(0.0, -10.0, 0.0));
    let out = boolean(&a, &c, Op::Sub).unwrap();
    let m = out.mesh;
    let r = check(&m);
    eprintln!("{r}");
    assert!(r.closed(), "{r}");
    assert_eq!(r.bent, 0);
    // top and bottom: one face each with one hole, ids kept
    let holed: Vec<_> = m.faces.iter().filter(|f| f.loops.len() == 2).collect();
    assert_eq!(holed.len(), 2);
    assert!(holed.iter().all(|f| f.id <= 6));
    // 6 cube faces + 32 walls
    assert_eq!(m.faces.len(), 6 + 32);
    let v = 8000.0 - std::f64::consts::PI * 16.0 * 20.0;
    assert!((m.volume() - v).abs() / v < 0.01, "{}", m.volume());
}

fn rot_y(m: &mut forme_poly::Mesh, a: f64) {
    let (s, c) = a.sin_cos();
    for p in &mut m.pos {
        *p = DVec3::new(c * p.x + s * p.z, p.y, -s * p.x + c * p.z);
    }
}

fn rot_x(m: &mut forme_poly::Mesh, a: f64) {
    let (s, c) = a.sin_cos();
    for p in &mut m.pos {
        *p = DVec3::new(p.x, c * p.y - s * p.z, s * p.y + c * p.z);
    }
}

#[test]
fn coplanar_and_flush_cases() {
    let a = cube(20.0, 20.0, 20.0);
    // a cube sharing the top face's plane, sunk in from the top
    let mut b = cube(10.0, 10.0, 10.0);
    b.translate(DVec3::new(0.0, 10.0, 0.0));
    for op in [Op::Union, Op::Sub, Op::Intersect] {
        let m = boolean(&a, &b, op).unwrap().mesh;
        let r = check(&m);
        assert!(r.closed() && r.bent == 0, "{op:?}: {r}");
    }
    let m = boolean(&a, &b, Op::Sub).unwrap().mesh;
    assert!((m.volume() - (8000.0 - 1000.0)).abs() < 1e-6, "{}", m.volume());
    // the top: one face with a square hole, its id kept
    assert!(m.faces.iter().any(|f| f.id == 2 && f.loops.len() == 2), "{:?}", m.faces.iter().map(|f| (f.id, f.loops.len())).collect::<Vec<_>>());
    // flush side by side: one solid, the touching faces gone
    let mut c = cube(20.0, 20.0, 20.0);
    c.translate(DVec3::new(20.0, 0.0, 0.0));
    let m = boolean(&a, &c, Op::Union).unwrap().mesh;
    let r = check(&m);
    assert!(r.closed(), "{r}");
    assert!((m.volume() - 16000.0).abs() < 1e-6);
    // the same tool exactly: Sub leaves nothing, Union and Intersect the cube
    let m = boolean(&a, &a, Op::Sub).unwrap().mesh;
    assert!(m.faces.is_empty(), "{}", check(&m));
    let m = boolean(&a, &a, Op::Intersect).unwrap().mesh;
    assert!((m.volume() - 8000.0).abs() < 1e-6);
    // touching on an edge only
    let mut e = cube(20.0, 20.0, 20.0);
    e.translate(DVec3::new(20.0, 20.0, 0.0));
    let m = boolean(&a, &e, Op::Union).unwrap().mesh;
    let r = check(&m);
    eprintln!("edge-touch union: {r}");
    assert!((m.volume() - 16000.0).abs() < 1e-6);
}

/// A chain of 60 booleans: cylinders and boxes at odd angles cut and added
/// in every direction, each result fed to the next. Every step must stay a
/// closed solid whose volume obeys |A ∪ B| + |A ∩ B| = |A| + |B|.
#[test]
fn sixty_booleans_in_a_row() {
    let mut part = cube(40.0, 30.0, 40.0);
    let mut seed = 12345u64;
    let mut rnd = || {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        ((seed >> 33) as f64) / (1u64 << 31) as f64
    };
    let t0 = std::time::Instant::now();
    let mut worst = 0.0f64;
    for step in 0..60 {
        let mut tool = if step % 2 == 0 { cylinder(1.5 + 4.0 * rnd(), 20.0 + 40.0 * rnd(), 8 + (rnd() * 40.0) as usize) } else { cube(3.0 + 15.0 * rnd(), 3.0 + 20.0 * rnd(), 3.0 + 15.0 * rnd()) };
        tool.translate(DVec3::new(0.0, -10.0 * rnd(), 0.0));
        rot_x(&mut tool, rnd() * 3.0);
        rot_y(&mut tool, rnd() * 6.3);
        // snap some tools onto round places: coplanar and flush cases
        let snap = |v: f64| if step % 3 == 0 { (v / 5.0).round() * 5.0 } else { v };
        tool.translate(DVec3::new(snap(-20.0 + 40.0 * rnd()), snap(30.0 * rnd()), snap(-20.0 + 40.0 * rnd())));
        let op = match step % 3 {
            0 => Op::Sub,
            1 => Op::Union,
            _ => if rnd() < 0.5 { Op::Sub } else { Op::Union },
        };
        let va = part.volume();
        let vb = tool.volume();
        let u = boolean(&part, &tool, Op::Union).unwrap().mesh;
        let i = boolean(&part, &tool, Op::Intersect).unwrap().mesh;
        let err = ((u.volume() + i.volume()) - (va + vb)).abs() / (va + vb);
        worst = worst.max(err);
        assert!(err < 1e-6, "step {step}: volume law off by {err}");
        let next = boolean(&part, &tool, op).unwrap().mesh;
        let r = check(&next);
        assert!(r.open == 0 && r.bad == 0 && r.degenerate == 0, "step {step} {op:?}: {r}");
        part = next;
    }
    eprintln!("60 steps (180 booleans) in {:?}, {} faces, worst volume error {worst:e}; {}", t0.elapsed(), part.faces.len(), check(&part));
}
