use forme_poly::mesh::{check, cube, cylinder, Mesh};
use forme_poly::ops::{connect, cut_between, extrude, inset, loop_cut};
use forme_poly::{boolean, Op};
use glam::DVec3;

fn top_face(m: &Mesh) -> usize {
    (0..m.faces.len()).max_by(|&a, &b| m.face_centre(a).y.total_cmp(&m.face_centre(b).y)).unwrap()
}

#[test]
fn extrude_out_and_in() {
    let c = cube(20.0, 20.0, 20.0);
    let t = top_face(&c);
    let id = c.faces[t].id;
    let o = extrude(&c, &[t], 5.0);
    let r = check(&o.mesh);
    assert!(o.boolean && r.closed(), "{r}");
    assert!((o.mesh.volume() - 10000.0).abs() < 1e-6, "{}", o.mesh.volume());
    assert!(o.tops.contains(&id));
    eprintln!("out: {r}");
    // inset then pushed in: a pocket
    let i = inset(&c, &[t], 4.0);
    let f = i.mesh.face_by_id(id).unwrap();
    let o = extrude(&i.mesh, &[f], -6.0);
    let r = check(&o.mesh);
    assert!(o.boolean && r.closed(), "{r}");
    assert!((o.mesh.volume() - (8000.0 - 144.0 * 6.0)).abs() < 1e-6, "{}", o.mesh.volume());
    // the pocket's floor is still the face (its id), down at y = 14
    let floor = o.mesh.face_by_id(id).unwrap();
    assert!((o.mesh.face_centre(floor).y - 14.0).abs() < 1e-9);
    eprintln!("pocket: {r}");
    // pushed in right through: a hole
    let o = extrude(&i.mesh, &[f], -30.0);
    let r = check(&o.mesh);
    assert!(r.closed(), "{r}");
    assert!((o.mesh.volume() - (8000.0 - 144.0 * 20.0)).abs() < 1e-6, "{}", o.mesh.volume());
    let holed = o.mesh.faces.iter().filter(|f| f.loops.len() == 2).count();
    assert_eq!(holed, 1, "the bottom gets the hole"); // the top's ring is the inset ring
    eprintln!("through: {r}");
    // pulled out into another part of the mesh: they fuse
    let mut two = cube(20.0, 20.0, 20.0);
    let mut b = cube(20.0, 5.0, 20.0);
    b.translate(DVec3::new(0.0, 30.0, 0.0));
    two.append(&b);
    // (two separate solids, still closed)
    assert!(check(&two).closed());
    let t = top_face(&cube(20.0, 20.0, 20.0));
    let o = extrude(&two, &[t], 15.0);
    let r = check(&o.mesh);
    assert!(r.closed(), "{r}");
    eprintln!("into the other block: {r}, volume {}", o.mesh.volume());
}

#[test]
fn inset_faces_with_holes() {
    let a = cube(30.0, 20.0, 30.0);
    let mut c = cylinder(5.0, 40.0, 24);
    c.translate(DVec3::new(0.0, -10.0, 0.0));
    let m = boolean(&a, &c, Op::Sub).unwrap().mesh;
    let t = (0..m.faces.len()).find(|&f| m.faces[f].loops.len() == 2 && m.face_centre(f).y > 19.0).unwrap();
    let i = inset(&m, &[t], 2.0);
    let r = check(&i.mesh);
    assert!(r.closed() && r.bent == 0, "{r}");
    assert_eq!(i.ring.len(), 4 + 24);
    let f = i.mesh.face_by_id(m.faces[t].id).unwrap();
    assert_eq!(i.mesh.faces[f].loops.len(), 2);
    // and extruded up as one
    let o = extrude(&i.mesh, &[f], 3.0);
    assert!(check(&o.mesh).closed());
}

#[test]
fn multicut_and_loops() {
    let mut c = cube(20.0, 20.0, 20.0);
    let t = top_face(&c);
    let l = c.faces[t].loops[0].clone();
    // across the top, from one edge's middle to the opposite's
    let r = cut_between(&mut c, (l[0], l[1], 0.5), (l[2], l[3], 0.5));
    assert!(r.is_some());
    let rep = check(&c);
    assert!(rep.closed() && rep.faces == 7, "{rep}");
    // a loop round the cube
    let mut d = cube(20.0, 20.0, 20.0);
    let e = d.edges()[0];
    let cut = loop_cut(&mut d, e, 0.3);
    let rep = check(&d);
    assert!(rep.closed(), "{rep}");
    eprintln!("loop: {} edges, {rep}", cut.len());
    assert_eq!(cut.len(), 4);
    // a cut from the outline to a hole opens the hole into it
    let a = cube(30.0, 20.0, 30.0);
    let mut cy = cylinder(5.0, 40.0, 16);
    cy.translate(DVec3::new(0.0, -10.0, 0.0));
    let mut m = boolean(&a, &cy, Op::Sub).unwrap().mesh;
    let t = (0..m.faces.len()).find(|&f| m.faces[f].loops.len() == 2 && m.face_centre(f).y > 19.0).unwrap();
    let (o0, h0) = (m.faces[t].loops[0][0], m.faces[t].loops[1][0]);
    assert!(connect(&mut m, t, o0, h0).is_some());
    let rep = check(&m);
    assert!(rep.open == 0 && rep.bad == 0, "{rep}");
}

/// The edge loop (Ctrl + click of the Multi-Cut) goes on through
/// triangles and n-gons (Romain, 5 Dec.: "ne s'arrête pas à un Ngon ou
/// triangle").
#[test]
fn loops_through_triangles_and_ngons() {
    use forme_poly::ops::{loop_path, split_edge};
    let corner = |m: &Mesh, x: f64, y: f64, z: f64| (0..m.pos.len() as u32).find(|&v| (m.pos[v as usize] - DVec3::new(x, y, z)).length() < 1e-6).unwrap();
    // the top split by a diagonal: a loop up the front, across both
    // triangles straight, down the back, back along the bottom
    let mut m = cube(20.0, 20.0, 20.0);
    let t = top_face(&m);
    let l = m.faces[t].loops[0].clone();
    assert!(connect(&mut m, t, l[0], l[2]).is_some());
    let (a, b) = (corner(&m, -10.0, 0.0, 10.0), corner(&m, 10.0, 0.0, 10.0));
    let (path, closed) = loop_path(&m, (a, b), 0.3);
    assert!(closed, "{path:?}");
    let made = loop_cut(&mut m, (a, b), 0.3);
    let rep = check(&m);
    assert!(rep.closed() && rep.bad == 0 && rep.degenerate == 0, "{rep}");
    assert_eq!(made.len(), 5, "{made:?}");
    // the line straight across the top: x stays at -4 (0.3 of the way)
    for &(p, q) in &made {
        for v in [p, q] {
            assert!((m.pos[v as usize].x + 4.0).abs() < 1e-6, "{:?}", m.pos[v as usize]);
        }
    }
    // a top edge split: the front and the top are pentagons; the loop
    // round the sides goes through the front one
    let mut m = cube(20.0, 20.0, 20.0);
    let (p, q) = (corner(&m, -10.0, 20.0, 10.0), corner(&m, 10.0, 20.0, 10.0));
    split_edge(&mut m, p, q, 0.5);
    let (a, b) = (corner(&m, -10.0, 0.0, 10.0), corner(&m, -10.0, 20.0, 10.0));
    let made = loop_cut(&mut m, (a, b), 0.5);
    let rep = check(&m);
    assert!(rep.closed() && rep.bad == 0, "{rep}");
    assert_eq!(made.len(), 4, "{made:?}");
    // a triangle whose far corner the line meets: the loop ends there
    let mut m = cube(20.0, 20.0, 20.0);
    let t = top_face(&m);
    let l = m.faces[t].loops[0].clone();
    assert!(connect(&mut m, t, l[0], l[2]).is_some());
    let (a, b) = (corner(&m, -10.0, 20.0, 10.0), corner(&m, 10.0, 20.0, 10.0));
    let made = loop_cut(&mut m, (a, b), 0.0001);
    let rep = check(&m);
    assert!(rep.closed() && rep.bad == 0, "{rep}");
    eprintln!("ends on a corner: {} edges", made.len());
}
