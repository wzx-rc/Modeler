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
