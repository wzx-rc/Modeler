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
            let o = bevel(&c, &all_edges(&c), BevelOptions { width: 3.0, segments: seg, chamfer, stop: false, support: false }).unwrap();
            ok(&o.mesh, &format!("all 12, seg {seg} chamfer {chamfer}"));
            assert!(o.mesh.volume() < 8000.0);
        }
    }
    // one edge, two edges in a corner, the four top edges
    let top: Vec<(u32, u32)> = all_edges(&c).into_iter().filter(|&(a, b)| c.pos[a as usize].y > 1.0 && c.pos[b as usize].y > 1.0).collect();
    assert_eq!(top.len(), 4);
    for (name, e) in [("one", vec![top[0]]), ("two", top[0..2].to_vec()), ("top", top.clone())] {
        for seg in [1, 4] {
            let o = bevel(&c, &e, BevelOptions { width: 2.0, segments: seg, chamfer: false, stop: false, support: false }).unwrap();
            ok(&o.mesh, &format!("{name} seg {seg}"));
        }
    }
    // a 90° round of r on one edge removes (1 - π/4) r² per length
    let o = bevel(&c, &[top[0]], BevelOptions { width: 4.0, segments: 32, chamfer: false, stop: false, support: false }).unwrap();
    let want = 8000.0 - (1.0 - std::f64::consts::FRAC_PI_4) * 16.0 * 20.0;
    assert!((o.mesh.volume() - want).abs() < 0.5, "{} vs {want}", o.mesh.volume());
    // clamped: too wide stops at the cube's half
    let o = bevel(&c, &all_edges(&c), BevelOptions { width: 50.0, segments: 2, chamfer: false, stop: false, support: false }).unwrap();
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
        let o = bevel(&m, &rim, BevelOptions { width: 1.5, segments: seg, chamfer: false, stop: false, support: false }).unwrap();
        ok(&o.mesh, &format!("hole rim seg {seg}"));
        // the top face keeps its hole (and its id)
        let top = o.mesh.faces.iter().find(|f| f.id == 2).unwrap();
        assert_eq!(top.loops.len(), 2);
    }
    let all = m.edges();
    let o = bevel(&m, &all, BevelOptions { width: 1.0, segments: 2, chamfer: false, stop: false, support: false }).unwrap();
    ok(&o.mesh, "every edge of the holed block");
    // cylinder caps (n-gons)
    let cy = cylinder(10.0, 20.0, 24);
    let caps: Vec<(u32, u32)> = cy.edges().into_iter().filter(|&(p, q)| (cy.pos[p as usize].y - cy.pos[q as usize].y).abs() < 1e-9).collect();
    let o = bevel(&cy, &caps, BevelOptions { width: 2.0, segments: 4, chamfer: false, stop: false, support: false }).unwrap();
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
    let r = forme_poly::bevel::bevel(&m, &m.edges(), forme_poly::bevel::BevelOptions { width: 1.0, segments: 3, chamfer: false, stop: false, support: false }).unwrap();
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
        let r = forme_poly::bevel::bevel(&m, &m.edges(), forme_poly::bevel::BevelOptions { width: 3.0, segments: seg, chamfer: false, stop: false, support: false }).unwrap();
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

/// Two holes side by side, `gap` apart, through a block; their top rims.
fn two_holes(gap: f64, r: f64, sides: usize) -> (Mesh, Vec<(u32, u32)>) {
    let mut m = cube(60.0, 20.0, 30.0);
    let c = r + gap / 2.0;
    for x in [-c, c] {
        let mut h = cylinder(r, 40.0, sides);
        h.translate(DVec3::new(x, -10.0, 0.0));
        m = boolean(&m, &h, Op::Sub).unwrap().mesh;
    }
    let rim: Vec<(u32, u32)> = m
        .edges()
        .into_iter()
        .filter(|&(a, b)| {
            [a, b].iter().all(|&v| {
                let p = m.pos[v as usize];
                (p.y - 20.0).abs() < 1e-9 && ((p.x.abs() - c).powi(2) + p.z * p.z).sqrt() < r + 1e-6
            })
        })
        .collect();
    assert_eq!(rim.len(), 2 * sides);
    (m, rim)
}

#[test]
fn rims_that_meet_merge() {
    // the two rims' bevels are wider than the gap between the holes: they
    // must meet in a ridge at the full width, not be narrowed
    let w = 2.0;
    for gap in [0.5, 1.0, 2.0, 3.0, 3.9, 4.5, 8.0] {
        for (seg, chamfer) in [(1, true), (3, false), (4, false)] {
            let (m, rim) = two_holes(gap, 5.0, 24);
            let v0 = m.volume();
            let o = bevel(&m, &rim, BevelOptions { width: w, segments: seg, chamfer, stop: false, support: false }).unwrap();
            ok(&o.mesh, &format!("gap {gap} seg {seg}"));
            assert_eq!(o.left_sharp, 0, "gap {gap} seg {seg}: edges left sharp");
            assert!(!o.clamped && (o.width - w).abs() < 1e-9, "gap {gap} seg {seg}: narrowed to {}", o.width);
            assert!(o.mesh.volume() < v0 - 20.0, "gap {gap} seg {seg}: {} of {v0}", o.mesh.volume());
            if seg == 1 && gap < 2.0 * w {
                // the ridge between them: on the middle plane, where the
                // two mitre lines cross
                let want = 20.0 - w + gap / 2.0 * (std::f64::consts::PI / 24.0).cos();
                let top = o.mesh.pos.iter().filter(|p| p.x.abs() < 1e-6 && p.z.abs() < 1e-6).map(|p| p.y).fold(f64::MIN, f64::max);
                assert!((top - want).abs() < 1e-6, "gap {gap}: ridge at {top}, wanted {want}");
            }
            // every new face listed is there, and the old faces kept their ids
            assert!(!o.new_faces.is_empty());
            for id in &o.new_faces {
                assert!(o.mesh.faces.iter().any(|f| f.id == *id));
            }
        }
    }
}

/// Every edge whose two faces meet past 30°.
fn hard_edges(m: &Mesh) -> Vec<(u32, u32)> {
    let t = m.topo();
    m.edges()
        .into_iter()
        .filter(|&(a, b)| match (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            (Some(c), Some(d)) => m.face_normal(c.face as usize).dot(m.face_normal(d.face as usize)) < 0.866,
            _ => false,
        })
        .collect()
}

/// A box standing on a plate and a pocket cut in it, every hard edge
/// bevelled: where an edge turning one way meets two turning the other
/// (the boss's upright edge at its foot, the pocket's corner at its rim)
/// the bevel is made in stages and nothing is left sharp. The volume says
/// the corners are really made: a foot's fill adds, a rim's cut takes.
#[test]
fn boxes_in_stages() {
    let plate = cube(60.0, 10.0, 40.0);
    let mut boss = cube(14.0, 12.0, 10.0);
    boss.translate(DVec3::new(-14.0, 6.0, 0.0));
    let mut pocket = cube(20.0, 10.0, 16.0);
    pocket.translate(DVec3::new(14.0, 6.0, 0.0));
    let part = boolean(&plate, &boss, Op::Union).unwrap().mesh;
    let part = boolean(&part, &pocket, Op::Sub).unwrap().mesh;
    ok(&part, "plate, boss, pocket");
    let hard = hard_edges(&part);
    assert_eq!(hard.len(), 12 + 12 + 12, "the plate's, the boss's, the pocket's");
    let v0 = part.volume();
    for (seg, chamfer) in [(1, true), (3, false), (4, false)] {
        let o = bevel(&part, &hard, BevelOptions { width: 1.0, segments: seg, chamfer, stop: false, support: false }).unwrap();
        ok(&o.mesh, &format!("boxes in stages, seg {seg} chamfer {chamfer}"));
        assert_eq!(o.left_sharp, 0, "seg {seg}");
        assert!(!o.clamped, "seg {seg}: 1 mm fits everywhere");
        assert!((o.mesh.volume() - v0).abs() < 0.02 * v0, "seg {seg}: {} against {v0}", o.mesh.volume());
    }
}

/// The edges between two faces of these ids.
fn edges_between(m: &Mesh, pairs: &[(u32, u32)]) -> Vec<(u32, u32)> {
    let t = m.topo();
    m.edges()
        .into_iter()
        .filter(|&(a, b)| match m.edge_faces(&t, a, b) {
            (Some(f), Some(g)) => {
                let (x, y) = (m.faces[f].id, m.faces[g].id);
                pairs.iter().any(|&(p, q)| (p, q) == (x, y) || (p, q) == (y, x))
            }
            _ => false,
        })
        .collect()
}

/// The sharpest turn (degrees) between two of these faces across an edge.
fn sharpest(m: &Mesh, ids: &[u32]) -> f64 {
    let t = m.topo();
    let set: std::collections::HashSet<u32> = ids.iter().copied().collect();
    let mut worst: f64 = 0.0;
    for (a, b) in m.edges() {
        if let (Some(f), Some(g)) = m.edge_faces(&t, a, b) {
            if set.contains(&m.faces[f].id) && set.contains(&m.faces[g].id) {
                worst = worst.max(m.face_normal(f).dot(m.face_normal(g)).clamp(-1.0, 1.0).acos().to_degrees());
            }
        }
    }
    worst
}

/// Romain's simple case of 3 dec.: a cube, one edge chamfered wide, then
/// the three edges meeting at the chamfer's end rounded. One turns 45°,
/// two 90°: no one sphere holds the three rounds, the corner put on one
/// stood out as a bump. It must stay inside the three faces and turn
/// evenly, whatever the segments.
#[test]
fn corner_of_unequal_rounds() {
    let mut c = cube(20.0, 20.0, 20.0);
    c.translate(DVec3::new(7.5, 5.5, 0.0));
    let top = c.faces.iter().find(|f| c.loop_normal(&f.loops[0]).y > 0.5).unwrap().id;
    let px = c.faces.iter().find(|f| c.loop_normal(&f.loops[0]).x > 0.5).unwrap().id;
    let pz = c.faces.iter().find(|f| c.loop_normal(&f.loops[0]).z > 0.5).unwrap().id;
    let first = bevel(&c, &edges_between(&c, &[(top, px)]), BevelOptions { width: 8.14, segments: 1, chamfer: false, stop: false, support: false }).unwrap();
    let m = first.mesh;
    let ch = first.new_faces[0];
    for seg in 2..=8 {
        let e = edges_between(&m, &[(top, pz), (top, ch), (pz, ch)]);
        assert_eq!(e.len(), 3);
        let o = bevel(&m, &e, BevelOptions { width: 3.1, segments: seg, chamfer: false, stop: false, support: false }).unwrap();
        ok(&o.mesh, &format!("unequal corner, {seg} segments"));
        assert!(!o.clamped && o.left_sharp == 0);
        // inside the three faces it rounds
        let v = DVec3::new(17.5 - 8.14, 25.5, 10.0);
        let s = std::f64::consts::FRAC_1_SQRT_2;
        let normals = [DVec3::Y, DVec3::Z, DVec3::new(s, s, 0.0)];
        let corner: Vec<u32> = o.new_faces.iter().copied().filter(|id| o.corners.contains_key(id)).collect();
        assert!(!corner.is_empty());
        for f in o.mesh.faces_of(&corner) {
            for i in o.mesh.faces[f].corners() {
                let p = o.mesh.pos[i as usize];
                let out = normals.iter().map(|n| (p - v).dot(*n)).fold(f64::MIN, f64::max);
                assert!(out < 1e-9, "{seg} segments: a corner point {out} mm outside the faces");
            }
        }
        // and no crease: the widest round turns 90° in `seg` rows
        let turn = sharpest(&o.mesh, &o.new_faces);
        eprintln!("{seg} segments: sharpest turn {turn:.1}° (a row: {:.1}°)", 90.0 / seg as f64);
        assert!(turn < 1.35 * 90.0 / seg as f64 + 2.0, "{seg} segments: a crease of {turn:.1}°");
    }
}

/// Three equal rounds at a cube's corner: the sphere's eighth, exactly.
#[test]
fn cube_corner_is_a_sphere() {
    let c = cube(20.0, 20.0, 20.0);
    for seg in 2..=7 {
        let o = bevel(&c, &all_edges(&c), BevelOptions { width: 3.0, segments: seg, chamfer: false, stop: false, support: false }).unwrap();
        ok(&o.mesh, &format!("cube, {seg} segments"));
        let corner: Vec<u32> = o.new_faces.iter().copied().filter(|id| o.corners.contains_key(id)).collect();
        let (lo, hi) = o.mesh.bounds().unwrap();
        for f in o.mesh.faces_of(&corner) {
            for i in o.mesh.faces[f].corners() {
                let p = o.mesh.pos[i as usize];
                // its sphere's centre: 3 mm inside the three faces nearest
                let cen = DVec3::new(
                    if p.x - lo.x < hi.x - p.x { lo.x + 3.0 } else { hi.x - 3.0 },
                    if p.y - lo.y < hi.y - p.y { lo.y + 3.0 } else { hi.y - 3.0 },
                    if p.z - lo.z < hi.z - p.z { lo.z + 3.0 } else { hi.z - 3.0 },
                );
                assert!(((p - cen).length() - 3.0).abs() < 1e-9, "{seg} segments: {} off the sphere", (p - cen).length() - 3.0);
            }
        }
        let turn = sharpest(&o.mesh, &o.new_faces);
        assert!(turn < 1.35 * 90.0 / seg as f64 + 2.0, "{seg} segments: a crease of {turn:.1}°");
    }
}

/// Support loops first (Romain's ShapeShifter script): the cube's edges,
/// one edge, the four top edges, a hole's rim; each gets its strips on
/// both sides (more faces than the plain bevel) and stays closed.
#[test]
fn support_loops() {
    let c = cube(20.0, 20.0, 20.0);
    let top: Vec<(u32, u32)> = all_edges(&c).into_iter().filter(|&(a, b)| c.pos[a as usize].y > 1.0 && c.pos[b as usize].y > 1.0).collect();
    for (name, e) in [("all", all_edges(&c)), ("one", vec![top[0]]), ("top", top.clone())] {
        for seg in [1, 3] {
            let opt = BevelOptions { width: 2.0, segments: seg, chamfer: false, stop: false, support: false };
            let p = bevel(&c, &e, opt).unwrap();
            let s = bevel(&c, &e, BevelOptions { support: true, ..opt }).unwrap();
            ok(&s.mesh, &format!("support {name} seg {seg}"));
            assert!(!s.clamped && s.left_sharp == 0, "{name} seg {seg}");
            assert!(s.mesh.faces.len() > p.mesh.faces.len(), "{name} seg {seg}: {} vs {}", s.mesh.faces.len(), p.mesh.faces.len());
            // the same round: the holding loops add rows (the corners are
            // made inside the strips' mitres, a little fuller)
            assert!((s.mesh.volume() - p.mesh.volume()).abs() < 5e-4 * 8000.0, "{name} seg {seg}: {} vs {}", s.mesh.volume(), p.mesh.volume());
        }
    }
    let a = cube(30.0, 20.0, 30.0);
    let mut cy = cylinder(6.0, 40.0, 32);
    cy.translate(DVec3::new(0.0, -10.0, 0.0));
    let m = boolean(&a, &cy, Op::Sub).unwrap().mesh;
    let rim: Vec<(u32, u32)> = m.edges().into_iter().filter(|&(p, q)| {
        let (pp, qq) = (m.pos[p as usize], m.pos[q as usize]);
        pp.y > 19.9 && qq.y > 19.9 && DVec3::new(pp.x, 0.0, pp.z).length() < 6.1
    }).collect();
    let o = bevel(&m, &rim, BevelOptions { width: 1.0, segments: 3, chamfer: false, stop: false, support: true }).unwrap();
    ok(&o.mesh, "support hole rim");
    assert!(!o.clamped && o.left_sharp == 0);
}
