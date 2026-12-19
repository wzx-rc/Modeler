//! The list of 18 Dec.: a draft on an extrusion, a fillet whose radius
//! varies along its edge, a chamfer of two distances.
use forme_occt::{Shape, SurfKind};

/// The face of `s` whose normal is `n` (a box's).
fn face_along(s: &Shape, n: [f64; 3]) -> usize {
    (0..s.face_count())
        .find(|i| s.face_info(*i).map(|f| f.kind == SurfKind::Plane && (0..3).all(|k| (f.normal[k] - n[k]).abs() < 1e-9)).unwrap_or(false))
        .expect("a face along n")
}

/// The edge (1-based) between two faces.
fn edge_between(s: &Shape, a: usize, b: usize) -> i32 {
    let (a, b) = (a as i32, b as i32);
    s.edge_faces().iter().position(|f| (f[0] == a && f[1] == b) || (f[0] == b && f[1] == a)).expect("an edge between them") as i32 + 1
}

fn has_vertex(s: &Shape, p: [f64; 3]) -> bool {
    s.vertex_points().iter().any(|q| (0..3).all(|k| (q[k] - p[k]).abs() < 1e-4))
}

#[test]
fn a_drafted_extrusion_leans_in() {
    let b = Shape::cuboid(20.0, 10.0, 20.0).unwrap();
    let top = b.inset_face(face_along(&b, [0.0, 1.0, 0.0]), 0.0).unwrap();
    let h = 5.0;
    let a = 10f64.to_radians();
    let p = top.extrude_draft(h, a).expect("a drafted prism");
    assert!(p.is_valid());
    let s = 20.0 - 2.0 * h * a.tan();
    let want = h / 3.0 * (400.0 + s * s + 20.0 * s);
    assert!((p.volume() - want).abs() < 1e-3, "volume {} against {want}", p.volume());
    assert!(has_vertex(&p, [s / 2.0, 5.0 + h, s / 2.0]), "its top shrunk to {s}");
    // the other way: down from the top, as a pocket's tool
    let q = top.extrude_draft(-h, a).expect("down");
    assert!(q.is_valid());
    assert!((q.volume() - want).abs() < 1e-3, "down volume {}", q.volume());
    assert!(has_vertex(&q, [s / 2.0, 5.0 - h, -s / 2.0]), "its floor shrunk {:?}", q.vertex_points());
    // a pocket cut with it
    let cut = b.cut(&q).expect("a drafted pocket");
    assert!((cut.volume() - (4000.0 - want)).abs() < 1e-3);
    // an outward draft (< 0): wider at the far end, its corners rounded
    // (OpenCascade's offset of a convex corner outward is an arc)
    let w = top.extrude_draft(h, -a).expect("flared");
    assert!(w.is_valid());
    assert!(has_vertex(&w, [10.0 + h * a.tan(), 5.0 + h, 10.0]), "flared {:?}", w.vertex_points());
}

#[test]
fn a_fillet_varies_along_its_edge() {
    let b = Shape::cuboid(40.0, 20.0, 20.0).unwrap();
    let (top, front) = (face_along(&b, [0.0, 1.0, 0.0]), face_along(&b, [0.0, 0.0, 1.0]));
    let e = edge_between(&b, top, front);
    // 1 mm at −X, 4 mm at +X
    let f = b.fillet_var(&[(e, 1.0, 4.0, [-20.0, 10.0, 10.0])], 7).expect("a variable fillet");
    assert!(f.is_valid());
    assert!(has_vertex(&f, [-20.0, 9.0, 10.0]) && has_vertex(&f, [-20.0, 10.0, 9.0]), "1 mm at −X");
    assert!(has_vertex(&f, [20.0, 6.0, 10.0]) && has_vertex(&f, [20.0, 10.0, 6.0]), "4 mm at +X");
    let (small, big) = (b.fillet(&[e], 1.0, 7).unwrap().volume(), b.fillet(&[e], 4.0, 7).unwrap().volume());
    assert!(f.volume() < small && f.volume() > big, "{} between {big} and {small}", f.volume());
    // from the other end: turned round
    let g = b.fillet_var(&[(e, 1.0, 4.0, [20.0, 10.0, 10.0])], 7).unwrap();
    assert!(has_vertex(&g, [20.0, 9.0, 10.0]) && has_vertex(&g, [-20.0, 6.0, 10.0]));
}

#[test]
fn a_chamfer_of_two_distances() {
    let mut b = Shape::cuboid(40.0, 20.0, 20.0).unwrap();
    let tags: Vec<i64> = (0..b.face_count() as i64).map(|i| 100 + i).collect();
    b.set_tags(&tags);
    let (top, front) = (face_along(&b, [0.0, 1.0, 0.0]), face_along(&b, [0.0, 0.0, 1.0]));
    let e = edge_between(&b, top, front);
    // 1 mm on the top, 4 mm down the front
    let c = b.chamfer_two(&[(e, 1.0, 4.0, tags[top])], 7).expect("a chamfer");
    assert!(c.is_valid());
    assert!(has_vertex(&c, [-20.0, 10.0, 9.0]) && has_vertex(&c, [-20.0, 6.0, 10.0]), "1 on the top, 4 on the front");
    assert!((c.volume() - (16000.0 - 0.5 * 4.0 * 40.0)).abs() < 1e-6);
    // on the front's side: the other way
    let d = b.chamfer_two(&[(e, 1.0, 4.0, tags[front])], 7).unwrap();
    assert!(has_vertex(&d, [-20.0, 10.0, 6.0]) && has_vertex(&d, [-20.0, 9.0, 10.0]));
}
