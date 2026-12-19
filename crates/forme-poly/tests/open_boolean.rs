//! Booleans with open surfaces (Romain, 5 Dec.: "Boolean possible sur
//! surface ouverte"): a plane holed, a solid cut by a plane, a part whose
//! faces were deleted cut again, a surface trimmed by another.

use forme_poly::boolean::{boolean_keep, open_edges};
use forme_poly::mesh::{check, cube, cylinder, plane, Mesh};
use forme_poly::scene::{BoolMod, Scene};
use forme_poly::{boolean, Op};
use glam::DVec3;

fn area(m: &Mesh) -> f64 {
    (0..m.faces.len()).map(|f| m.face_area(f)).sum()
}

/// No edge run twice the same way or by three faces, no degenerate loop.
fn clean(m: &Mesh) {
    let r = check(m);
    assert!(r.bad == 0 && r.degenerate == 0 && r.zero == 0, "{r}");
}

fn tilted(mut m: Mesh, axis: DVec3, deg: f64) -> Mesh {
    let q = glam::DQuat::from_axis_angle(axis.normalize(), deg.to_radians());
    for p in &mut m.pos {
        *p = q * *p;
    }
    m
}

#[test]
fn a_plane_holed_by_a_cylinder() {
    let sheet = plane(40.0, 4);
    let mut c = cylinder(5.0, 20.0, 32);
    c.translate(DVec3::new(3.0, -10.0, 2.0));
    let r = boolean(&sheet, &c, Op::Sub).unwrap();
    let m = &r.mesh;
    clean(m);
    // still a sheet at y = 0, less the cylinder's 32-gon
    assert!(m.pos.iter().all(|p| p.y.abs() < 1e-9));
    let hole = 0.5 * 32.0 * 25.0 * (std::f64::consts::TAU / 32.0).sin();
    assert!((area(m) - (1600.0 - hole)).abs() < 1e-6, "{}", area(m));
    // its border: the square's 16 edges and the hole's 32 (cut by the grid)
    assert!(open_edges(m) >= 16 + 32, "{}", open_edges(m));
    assert!(r.from_tool.is_empty(), "a sheet less a solid takes none of its faces");
    // the faces keep their ids
    for f in &m.faces {
        assert!(sheet.faces.iter().any(|g| g.id == f.id));
    }
    // Intersect: the disc
    let i = boolean(&sheet, &c, Op::Intersect).unwrap().mesh;
    clean(&i);
    assert!((area(&i) - hole).abs() < 1e-6, "{}", area(&i));
}

#[test]
fn a_cube_cut_by_a_plane() {
    let part = cube(20.0, 20.0, 20.0);
    let mut cut = plane(40.0, 1);
    cut.translate(DVec3::new(0.0, 12.0, 0.0));
    // Sub: what lies behind the plane (below: it faces up) goes
    let s = boolean(&part, &cut, Op::Sub).unwrap().mesh;
    assert!(check(&s).closed(), "{}", check(&s));
    assert!((s.volume() - 20.0 * 20.0 * 8.0).abs() < 1e-6, "{}", s.volume());
    assert!(s.pos.iter().all(|p| p.y > 12.0 - 1e-9), "the cut lies exactly on the plane");
    // Intersect: what lies behind it stays
    let i = boolean(&part, &cut, Op::Intersect).unwrap().mesh;
    assert!(check(&i).closed(), "{}", check(&i));
    assert!((i.volume() - 20.0 * 20.0 * 12.0).abs() < 1e-6, "{}", i.volume());
    assert!(i.pos.iter().all(|p| p.y < 12.0 + 1e-9));
    // a slanted plane
    let mut slant = tilted(plane(60.0, 1), DVec3::X, 20.0);
    slant.translate(DVec3::new(0.0, 10.0, 0.0));
    let s2 = boolean(&part, &slant, Op::Sub).unwrap().mesh;
    let i2 = boolean(&part, &slant, Op::Intersect).unwrap().mesh;
    assert!(check(&s2).closed() && check(&i2).closed());
    assert!((s2.volume() + i2.volume() - 8000.0).abs() < 1e-6, "{} + {}", s2.volume(), i2.volume());
    // turned over, it takes the other side
    let mut down = cut.clone();
    for f in &mut down.faces {
        for l in &mut f.loops {
            l.reverse();
        }
    }
    let s3 = boolean(&part, &down, Op::Sub).unwrap().mesh;
    assert!((s3.volume() - 20.0 * 20.0 * 12.0).abs() < 1e-6, "{}", s3.volume());
}

#[test]
fn a_plane_that_stops_inside_is_refused() {
    let part = cube(20.0, 20.0, 20.0);
    let mut small = plane(10.0, 1);
    small.translate(DVec3::new(0.0, 10.0, 0.0));
    let e = boolean(&part, &small, Op::Sub).err().unwrap();
    assert!(e.contains("all the way"), "{e}");
}

#[test]
fn a_box_with_its_top_deleted_holed() {
    let mut part = cube(20.0, 20.0, 20.0);
    part.faces.remove(1); // the top
    assert_eq!(open_edges(&part), 4);
    let mut c = cylinder(3.0, 40.0, 24);
    c.translate(DVec3::new(0.0, -20.0, 0.0));
    let c = {
        // across, along X, through the walls ±X
        let mut c = tilted(c, DVec3::Z, 90.0);
        c.translate(DVec3::new(0.0, 10.0, 0.0));
        c
    };
    let m = boolean_keep(&part, &c, Op::Sub).unwrap();
    clean(&m);
    // the two walls holed: the border is the top's 4 edges and two circles
    assert_eq!(open_edges(&m), 4 + 24 + 24, "{}", check(&m));
    let hole = 0.5 * 24.0 * 9.0 * (std::f64::consts::TAU / 24.0).sin();
    assert!((area(&m) - (5.0 * 400.0 - 2.0 * hole)).abs() < 1e-6, "{}", area(&m));
}

#[test]
fn a_sheet_less_a_sheet() {
    let sheet = plane(40.0, 1);
    // a wall at x = 5 facing +X
    let mut wall = tilted(plane(60.0, 1), DVec3::Z, -90.0);
    wall.translate(DVec3::new(5.0, 0.0, 0.0));
    let n = wall.face_normal(0);
    assert!(n.x > 0.99, "{n}");
    let s = boolean(&sheet, &wall, Op::Sub).unwrap().mesh;
    clean(&s);
    assert!((area(&s) - 15.0 * 40.0).abs() < 1e-6, "{}", area(&s));
    assert!(s.pos.iter().all(|p| p.x > 5.0 - 1e-9));
    let i = boolean(&sheet, &wall, Op::Intersect).unwrap().mesh;
    assert!((area(&i) - 25.0 * 40.0).abs() < 1e-6, "{}", area(&i));
}

#[test]
fn union_with_a_sheet_and_mirror_of_a_sheet() {
    let part = cube(20.0, 20.0, 20.0);
    let mut sheet = plane(40.0, 1);
    sheet.translate(DVec3::new(0.0, 10.0, 0.0));
    let u = boolean(&part, &sheet, Op::Union).unwrap().mesh;
    // the cube whole, the sheet less what lies inside it
    let cube_area = 6.0 * 400.0;
    assert!((area(&u) - (cube_area + 1600.0 - 400.0)).abs() < 1e-6, "{}", area(&u));
    // a sheet across X mirrored: the side holding most of it, twice
    let mut s = plane(20.0, 2);
    s.translate(DVec3::new(4.0, 0.0, 0.0));
    let m = forme_poly::edit::mirror(&s, 0, 0.0).unwrap();
    clean(&m);
    assert!((area(&m) - 2.0 * 14.0 * 20.0).abs() < 1e-6, "{}", area(&m));
    assert!(m.pos.iter().all(|p| p.x.abs() < 14.0 + 1e-9));
}

#[test]
fn a_live_boolean_on_an_open_object() {
    let mut sc = Scene::default();
    let part = sc.add("Plane", plane(40.0, 4));
    let mut c = cylinder(5.0, 20.0, 24);
    c.translate(DVec3::new(0.0, -10.0, 0.0));
    let tool = sc.add("Cylinder", c);
    let key = sc.get_mut(part).unwrap().new_key();
    sc.get_mut(part).unwrap().bools.push(BoolMod { op: Op::Sub, tool, on: true, snap: 0.0, key });
    sc.get_mut(tool).unwrap().tool_of = Some(part);
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.error.is_none() && e.failed.is_empty(), "{:?} {:?}", e.error, e.failed);
    let a0 = area(&e.mesh);
    assert!(a0 < 1600.0 - 70.0, "{a0}");
    // the tool moved half off the sheet: a notch in its edge
    sc.get_mut(tool).unwrap().base.translate(DVec3::new(20.0, 0.0, 0.0));
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.error.is_none(), "{:?}", e.error);
    assert!((area(&e.mesh) - (1600.0 - (1600.0 - a0) / 2.0)).abs() < 1e-6, "{}", area(&e.mesh));
}
