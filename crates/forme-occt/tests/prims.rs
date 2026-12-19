//! The round primitives of the Forme tab (18 Dec.): sphere, capsule,
//! torus, cone and taper, as exact solids along Y, centred on the origin.
use forme_occt::{Shape, SurfKind};
use std::f64::consts::PI;

fn kinds(s: &Shape) -> Vec<SurfKind> {
    (0..s.face_count()).map(|i| s.face_info(i).expect("a face").kind).collect()
}

#[test]
fn a_cone_a_taper_and_a_cylinder() {
    // a cone closing on a point: its side and its base
    let c = Shape::cone(10.0, 0.0, 20.0).expect("a cone");
    assert!(c.is_valid());
    assert!((c.volume() - PI * 100.0 * 20.0 / 3.0).abs() < 1e-6, "cone volume {}", c.volume());
    let k = kinds(&c);
    assert_eq!(k.iter().filter(|k| **k == SurfKind::Cone).count(), 1);
    assert_eq!(k.iter().filter(|k| **k == SurfKind::Plane).count(), 1);
    // a taper: side, top, bottom; its top the smaller disc, up +Y
    let t = Shape::cone(10.0, 4.0, 20.0).expect("a taper");
    assert!(t.is_valid());
    let want = PI * 20.0 / 3.0 * (100.0 + 40.0 + 16.0);
    assert!((t.volume() - want).abs() < 1e-6, "taper volume {}", t.volume());
    assert_eq!(t.face_count(), 3);
    for i in 0..3 {
        let f = t.face_info(i).unwrap();
        if f.kind == SurfKind::Plane {
            assert!((f.point[1].abs() - 10.0).abs() < 1e-9, "a cap at {}", f.point[1]);
            assert!((f.normal[1] * f.point[1].signum() - 1.0).abs() < 1e-9, "its normal out");
        }
    }
    // wider at its top, and upside down from a point
    assert!(Shape::cone(4.0, 10.0, 20.0).expect("a flare").is_valid());
    let up = Shape::cone(0.0, 10.0, 20.0).expect("a cone on its point");
    assert!((up.volume() - PI * 100.0 * 20.0 / 3.0).abs() < 1e-6);
    // equal radii: the cylinder
    let cy = Shape::cone(5.0, 5.0, 12.0).expect("a cylinder");
    assert!((cy.volume() - PI * 25.0 * 12.0).abs() < 1e-6);
    assert!(kinds(&cy).contains(&SurfKind::Cylinder));
}

#[test]
fn a_capsule_has_a_side_and_two_caps() {
    let s = Shape::capsule(5.0, 30.0).expect("a capsule");
    assert!(s.is_valid());
    let want = PI * 25.0 * 20.0 + 4.0 / 3.0 * PI * 125.0;
    assert!((s.volume() - want).abs() < 1e-6, "volume {} for {want}", s.volume());
    assert_eq!(s.face_count(), 3);
    let k = kinds(&s);
    assert_eq!(k.iter().filter(|k| **k == SurfKind::Cylinder).count(), 1);
    assert_eq!(k.iter().filter(|k| **k == SurfKind::Sphere).count(), 2);
    // the caps told apart by where their middle is
    let ys: Vec<f64> = (0..3).map(|i| s.face_info(i).unwrap()).filter(|f| f.kind == SurfKind::Sphere).map(|f| f.point[1]).collect();
    assert!(ys.iter().any(|y| *y > 10.0) && ys.iter().any(|y| *y < -10.0), "caps at {ys:?}");
    // its normals out: a cut from a block leaves the block less its volume
    let b = Shape::cuboid(40.0, 40.0, 40.0).unwrap();
    let cut = b.cut(&s).expect("cut");
    assert!((cut.volume() - (64000.0 - want)).abs() < 1e-3, "cut volume {}", cut.volume());
    // no straight part left: the sphere
    let ball = Shape::capsule(5.0, 10.0).expect("a ball");
    assert!((ball.volume() - 4.0 / 3.0 * PI * 125.0).abs() < 1e-6);
    assert_eq!(ball.face_count(), 1);
    // meshed in a moment
    let topo = s.topo(0.02, 0.2).expect("its mesh");
    assert!(topo.triangles.len() > 100 && topo.triangles.len() < 50_000, "{} triangles", topo.triangles.len());
}

#[test]
fn a_sphere_and_a_torus_in_booleans() {
    let b = Shape::cuboid(40.0, 10.0, 40.0).unwrap();
    let ball = Shape::sphere(8.0).unwrap();
    let ring = Shape::torus(12.0, 3.0).unwrap();
    assert!((ring.volume() - 2.0 * PI * PI * 12.0 * 9.0).abs() < 1e-6, "torus volume {}", ring.volume());
    // a ball half sunk in a plate, a ring groove cut in its top
    let u = b.fuse(&ball).expect("union");
    assert!(u.is_valid());
    let g = b.cut(&ring).expect("groove");
    assert!(g.is_valid());
    assert!((g.volume() - (16000.0 - ring.volume())).abs() < 1e-3);
}
