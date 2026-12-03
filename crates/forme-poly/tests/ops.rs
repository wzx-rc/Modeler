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
