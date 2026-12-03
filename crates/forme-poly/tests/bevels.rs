use forme_poly::bevel::{bevel, BevelOptions};
use forme_poly::mesh::{check, cube, cylinder, Mesh};
use forme_poly::{boolean, Op};
use glam::DVec3;

fn ok(m: &Mesh, what: &str) {
    let r = check(m);
    assert!(r.closed(), "{what}: {r}");
    assert!(m.volume() > 0.0, "{what}: volume {}", m.volume());
    eprintln!("{what}: {r}, volume {:.2}", m.volume());
}

fn all_edges(m: &Mesh) -> Vec<(u32, u32)> {
    m.edges()
}

#[test]
fn cube_edges() {
    let c = cube(20.0, 20.0, 20.0);
    for seg in [1, 2, 3, 5] {
        for chamfer in [false, true] {
            let o = bevel(&c, &all_edges(&c), BevelOptions { width: 3.0, segments: seg, chamfer }).unwrap();
            ok(&o.mesh, &format!("all 12, seg {seg} chamfer {chamfer}"));
            assert!(o.mesh.volume() < 8000.0);
        }
    }
    // one edge, two edges in a corner, the four top edges
    let top: Vec<(u32, u32)> = all_edges(&c).into_iter().filter(|&(a, b)| c.pos[a as usize].y > 1.0 && c.pos[b as usize].y > 1.0).collect();
    assert_eq!(top.len(), 4);
    for (name, e) in [("one", vec![top[0]]), ("two", top[0..2].to_vec()), ("top", top.clone())] {
        for seg in [1, 4] {
            let o = bevel(&c, &e, BevelOptions { width: 2.0, segments: seg, chamfer: false }).unwrap();
            ok(&o.mesh, &format!("{name} seg {seg}"));
        }
    }
    // a 90° round of r on one edge removes (1 - π/4) r² per length
    let o = bevel(&c, &[top[0]], BevelOptions { width: 4.0, segments: 32, chamfer: false }).unwrap();
    let want = 8000.0 - (1.0 - std::f64::consts::FRAC_PI_4) * 16.0 * 20.0;
    assert!((o.mesh.volume() - want).abs() < 0.5, "{} vs {want}", o.mesh.volume());
    // clamped: too wide stops at the cube's half
    let o = bevel(&c, &all_edges(&c), BevelOptions { width: 50.0, segments: 2, chamfer: false }).unwrap();
    assert!(o.clamped && o.width < 10.0, "{}", o.width);
    ok(&o.mesh, "clamped");
}

#[test]
fn rims_of_holes_and_ngons() {
    // a block with a round hole: its top rim and the block's top edges
    let a = cube(30.0, 20.0, 30.0);
    let mut c = cylinder(6.0, 40.0, 32);
    c.translate(DVec3::new(0.0, -10.0, 0.0));
    let m = boolean(&a, &c, Op::Sub).unwrap().mesh;
    let rim: Vec<(u32, u32)> = m.edges().into_iter().filter(|&(p, q)| {
        let (pp, qq) = (m.pos[p as usize], m.pos[q as usize]);
        pp.y > 19.9 && qq.y > 19.9 && DVec3::new(pp.x, 0.0, pp.z).length() < 6.1
    }).collect();
    assert_eq!(rim.len(), 32);
    for seg in [1, 3] {
        let o = bevel(&m, &rim, BevelOptions { width: 1.5, segments: seg, chamfer: false }).unwrap();
        ok(&o.mesh, &format!("hole rim seg {seg}"));
        // the top face keeps its hole (and its id)
        let top = o.mesh.faces.iter().find(|f| f.id == 2).unwrap();
        assert_eq!(top.loops.len(), 2);
    }
    let all = m.edges();
    let o = bevel(&m, &all, BevelOptions { width: 1.0, segments: 2, chamfer: false }).unwrap();
    ok(&o.mesh, "every edge of the holed block");
    // cylinder caps (n-gons)
    let cy = cylinder(10.0, 20.0, 24);
    let caps: Vec<(u32, u32)> = cy.edges().into_iter().filter(|&(p, q)| (cy.pos[p as usize].y - cy.pos[q as usize].y).abs() < 1e-9).collect();
    let o = bevel(&cy, &caps, BevelOptions { width: 2.0, segments: 4, chamfer: false }).unwrap();
    ok(&o.mesh, "cylinder caps");
}

/// Two holes crossing make tiny edges: the clamp holds back only their
/// ends, the rest keeps the width asked, and the part stays closed.
#[test]
fn local_clamp_on_crossing_holes() {
    use forme_poly::mesh::{check, cube, cylinder};
    use forme_poly::{boolean, Op};
    let base = cube(40.0, 24.0, 30.0);
    let mut c = cylinder(6.0, 40.0, 32);
    c.translate(glam::DVec3::new(6.0, -8.0, 2.0));
    let mut s = cylinder(4.0, 60.0, 24);
    for p in &mut s.pos {
        *p = glam::DVec3::new(p.y, -p.x, p.z);
    }
    s.translate(glam::DVec3::new(-30.0, 10.0, -4.0));
    let m = boolean(&base, &c, Op::Sub).unwrap().mesh;
    let m = boolean(&m, &s, Op::Sub).unwrap().mesh;
    let r = forme_poly::bevel::bevel(&m, &m.edges(), forme_poly::bevel::BevelOptions { width: 1.0, segments: 3, chamfer: false }).unwrap();
    let rep = check(&r.mesh);
    // the holes touch the bar's hole at two points (tangent): those loops
    // pass a point twice already, the bevel leaves them so
    let before = check(&m);
    assert!(rep.open == 0 && rep.bad == 0 && rep.zero == 0 && rep.degenerate <= before.degenerate, "{rep} (before: {before})");
    assert!(r.left_sharp > 0, "the edges at the two touching points stay sharp");
    assert!(r.clamped && r.width < 1.0);
    // the outer box's corner still rounded at 1 mm: a point at 1 mm in from both faces exists
    let corner = glam::DVec3::new(20.0, 24.0, 15.0);
    let near = r.mesh.pos.iter().filter(|p| (**p - corner).length() < 2.0).count();
    assert!(near > 3, "the corner's round is there");
    assert!(r.mesh.pos.iter().any(|p| (p.x - 19.0).abs() < 1e-6 && (p.y - 24.0).abs() < 1e-6), "a full 1 mm offset on the top");
}

/// A cube's corner rounded as Maya does: n even, quads only round a pole
/// of three; n odd, quads and one triangle in the middle; every corner
/// point on the round's sphere (r = width about the point `width` in).
#[test]
fn cube_corner_grids() {
    use forme_poly::mesh::{check, cube};
    let m = cube(20.0, 20.0, 20.0);
    for seg in 2..=6usize {
        let r = forme_poly::bevel::bevel(&m, &m.edges(), forme_poly::bevel::BevelOptions { width: 3.0, segments: seg, chamfer: false }).unwrap();
        let rep = check(&r.mesh);
        assert!(rep.closed(), "seg {seg}: {rep}");
        let tris = r.mesh.faces.iter().filter(|f| f.loops[0].len() == 3).count();
        let big = r.mesh.faces.iter().filter(|f| f.loops[0].len() > 4).count();
        assert_eq!(big, 0, "seg {seg}: no n-gon");
        assert_eq!(tris, if seg % 2 == 1 { 8 } else { 0 }, "seg {seg}");
        // the +X +Y +Z corner's sphere: centre (7, 17, 7) (the cube's base at y 0)
        let o = glam::DVec3::new(7.0, 17.0, 7.0);
        for p in &r.mesh.pos {
            // inside the corner, not on the three edges' rounds (the
            // profiles at the patch's border lie on those)
            let d = *p - o;
            let on_edge = [(d.y, d.z), (d.x, d.z), (d.x, d.y)].iter().any(|&(a, b)| ((a * a + b * b).sqrt() - 3.0).abs() < 1e-4);
            if p.x > 7.0 + 1e-9 && p.y > 17.0 + 1e-9 && p.z > 7.0 + 1e-9 && !on_edge {
                assert!(((*p - o).length() - 3.0).abs() < 0.05, "seg {seg}: {p} off the sphere by {}", (*p - o).length() - 3.0);
            }
        }
    }
}
