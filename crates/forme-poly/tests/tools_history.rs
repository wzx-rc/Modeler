//! Slide, Solidify, Circularize and Array (Romain, 6 Dec.) as steps of the
//! dynamic history: made again on what the steps before them give, and
//! saved with the object.

use forme_poly::history::{erefs, frefs, vrefs, EditOp, SlideRef};
use forme_poly::mesh::{check, cube, cylinder, plane, Mesh};
use forme_poly::scene::{BoolMod, Scene};
use forme_poly::tools::{edge_rails, region_loops, Array, ArrayKind};
use forme_poly::Op;
use glam::DVec3;

/// A 40 × 20 × 40 block holed by a cylinder (live).
fn holed_block() -> (Scene, u32, u32) {
    let mut sc = Scene::default();
    let part = sc.add("Block", cube(40.0, 20.0, 40.0));
    let mut c = cylinder(4.0, 40.0, 24);
    c.translate(DVec3::new(-8.0, -10.0, 0.0));
    let tool = sc.add("Cylinder", c);
    let key = sc.get_mut(part).unwrap().new_key();
    sc.get_mut(part).unwrap().bools.push(BoolMod { op: Op::Sub, tool, on: true, snap: 0.0, key });
    sc.get_mut(tool).unwrap().tool_of = Some(part);
    (sc, part, tool)
}

fn mesh(sc: &Scene, id: u32) -> Mesh {
    let ev = sc.evaluate();
    let e = &ev[&id];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    e.mesh.clone()
}

/// A loop cut round the block's sides, then slid half way up: the hole
/// moved later, the slide is made again on the same loop.
#[test]
fn a_slide_after_a_boolean_follows_the_tool() {
    let (mut sc, part, tool) = holed_block();
    let m = mesh(&sc, part);
    // a vertical edge of the +X side: the loop goes round at mid height
    let e = m.edges().into_iter().find(|&(a, b)| {
        let (p, q) = (m.pos[a as usize], m.pos[b as usize]);
        (p.x - 20.0).abs() < 1e-9 && (q.x - 20.0).abs() < 1e-9 && (p.y - q.y).abs() > 19.0
    });
    let (a, b) = e.unwrap();
    let k_cut = sc.get_mut(part).unwrap().add_edit(EditOp::LoopCut { edge: erefs(&m, &[(a, b)]).remove(0), t: 0.5 });
    let ev = sc.evaluate();
    let lp = ev[&part].edit_made[&k_cut].edges.clone();
    let m1 = ev[&part].mesh.clone();
    assert_eq!(lp.len(), 4);
    let rails = edge_rails(&m1, &lp);
    let one = |v: u32| vrefs(&m1, &[v]).remove(0);
    let refs: Vec<SlideRef> = rails.iter().map(|r| SlideRef { v: one(r.v), plus: r.plus.map(one), minus: r.minus.map(one) }).collect();
    let k = sc.get_mut(part).unwrap().add_edit(EditOp::Slide { rails: refs, t: 0.5 });
    let check_slid = |sc: &Scene| {
        let ev = sc.evaluate();
        let e = &ev[&part];
        assert!(e.failed.is_empty(), "{:?}", e.failed);
        let made = &e.edit_made[&k];
        assert_eq!(made.verts.len(), 4);
        let ys: Vec<f64> = made.verts.iter().map(|&v| e.mesh.pos[v as usize].y).collect();
        // a quarter of the side, all the same way
        assert!(ys.iter().all(|y| ((y - 10.0).abs() - 5.0).abs() < 1e-9), "{ys:?}");
        assert!(ys.windows(2).all(|w| (w[0] - w[1]).abs() < 1e-9));
        assert!(check(&e.mesh).closed());
    };
    check_slid(&sc);
    sc.get_mut(tool).unwrap().base.translate(DVec3::new(14.0, 0.0, 6.0));
    check_slid(&sc);
}

/// Solidify on a box whose top was deleted: even walls of 2 mm; the hole
/// through its floor moved, the walls are made again round it.
#[test]
fn solidify_after_deleting_the_top() {
    let mut sc = Scene::default();
    let part = sc.add("Box", cube(20.0, 20.0, 20.0));
    let m = mesh(&sc, part);
    let top = (0..m.faces.len()).find(|&f| m.face_normal(f).y > 0.9).unwrap();
    sc.get_mut(part).unwrap().add_edit(EditOp::DeleteFaces { faces: frefs(&m, &[top]) });
    let k = sc.get_mut(part).unwrap().add_edit(EditOp::Solidify { t: 2.0, offset: -1.0 });
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    assert!(check(&e.mesh).closed());
    let want = 8000.0 - 16.0 * 16.0 * 18.0;
    assert!((e.mesh.volume() - want).abs() < 1e-3, "{}", e.mesh.volume());
    // its new faces: 5 inside, 4 rims
    assert_eq!(e.edit_made[&k].faces.len(), 9);
    // out: the walls outside the box
    let o = sc.get_mut(part).unwrap();
    let i = o.edit_at(k).unwrap();
    o.edits[i].op = EditOp::Solidify { t: 2.0, offset: 1.0 };
    let m2 = mesh(&sc, part);
    let (lo, hi) = m2.bounds().unwrap();
    assert!(((hi - lo) - DVec3::new(24.0, 22.0, 24.0)).length() < 1e-6, "{:?}", hi - lo);
}

/// A plane's border made a circle, the points inside following.
#[test]
fn a_plane_circularized() {
    let mut sc = Scene::default();
    let part = sc.add("Plane", plane(30.0, 3));
    let m = mesh(&sc, part);
    let all: Vec<usize> = (0..m.faces.len()).collect();
    let (loops, inner) = region_loops(&m, &all);
    assert_eq!(loops.len(), 1);
    assert_eq!(loops[0].len(), 12);
    let k = sc.get_mut(part).unwrap().add_edit(EditOp::Circularize { loops: loops.iter().map(|l| vrefs(&m, l)).collect(), inner: vrefs(&m, &inner), scale: 1.0 });
    let ev = sc.evaluate();
    let e = &ev[&part];
    let pts: Vec<DVec3> = e.edit_made[&k].verts.iter().map(|&v| e.mesh.pos[v as usize]).collect();
    let c = pts.iter().sum::<DVec3>() / pts.len() as f64;
    let r = (pts[0] - c).length();
    assert!(pts.iter().all(|p| ((*p - c).length() - r).abs() < 1e-9));
    assert!(pts.iter().all(|p| p.y.abs() < 1e-9), "it stays flat");
    // evenly round: 30° apart
    for w in pts.windows(2) {
        let a = (w[0] - c).normalize().dot((w[1] - c).normalize()).acos().to_degrees();
        assert!((a - 30.0).abs() < 1e-6, "{a}");
    }
    assert_eq!(check(&e.mesh).open, 12);
}

/// A holed block repeated round an axis: 4 copies, and the hole moved
/// later moves in every copy.
#[test]
fn an_array_round_an_axis_after_a_boolean() {
    let (mut sc, part, tool) = holed_block();
    let v1 = mesh(&sc, part).volume();
    let a = Array { kind: ArrayKind::Radial, count: 4, axis: [0.0, 1.0, 0.0], rel: 1.0, gap: 0.0, angle: 360.0, centre: [60.0, 0.0, 0.0], merge: false };
    let k = sc.get_mut(part).unwrap().add_edit(EditOp::Array(a));
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    assert!((e.mesh.volume() - 4.0 * v1).abs() / v1 < 1e-9);
    assert!(check(&e.mesh).closed());
    assert_eq!(e.edit_made[&k].array.as_ref().unwrap().moves.len(), 4);
    // the third copy is the source turned half round (60, 0, 0)
    let (lo, hi) = e.mesh.bounds().unwrap();
    assert!((lo.x + 20.0).abs() < 1e-6 && (hi.x - 140.0).abs() < 1e-6, "{lo} {hi}");
    sc.get_mut(tool).unwrap().base.translate(DVec3::new(12.0, 0.0, 0.0));
    let m2 = mesh(&sc, part);
    assert!((m2.volume() - 4.0 * v1).abs() / v1 < 1e-6);
    // the hole's wall in the copy across: its x mirrored round 60
    let near = |x: f64| m2.pos.iter().any(|p| (p.x - x).abs() < 1e-6 && p.y.abs() < 1e-6);
    assert!(near(4.0 + 4.0) && near(120.0 - 8.0));
}

/// The four steps saved with the object and read again give the same.
#[test]
fn the_new_steps_saved_and_read_again() {
    let mut sc = Scene::default();
    let part = sc.add("Plane", plane(20.0, 2));
    let m = mesh(&sc, part);
    let all: Vec<usize> = (0..m.faces.len()).collect();
    let (loops, inner) = region_loops(&m, &all);
    let o = sc.get_mut(part).unwrap();
    o.add_edit(EditOp::Circularize { loops: loops.iter().map(|l| vrefs(&m, l)).collect(), inner: vrefs(&m, &inner), scale: 0.8 });
    o.add_edit(EditOp::Solidify { t: 1.5, offset: 0.0 });
    o.add_edit(EditOp::Array(Array { kind: ArrayKind::Linear, count: 3, axis: [0.0, 0.0, 1.0], rel: 1.0, gap: 2.0, angle: 360.0, centre: [0.0; 3], merge: false }));
    let m1 = mesh(&sc, part);
    assert!(check(&m1).closed());
    let json = serde_json::to_string(&sc).unwrap();
    let back: Scene = serde_json::from_str(&json).unwrap();
    assert_eq!(back, sc);
    let m2 = mesh(&back, part);
    assert_eq!(m2.faces.len(), m1.faces.len());
    assert!((m2.volume() - m1.volume()).abs() < 1e-9);
}
