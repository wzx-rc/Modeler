//! The dynamic history (5 Dec.): component edits made after a boolean or a
//! bevel are steps of their own, made again on what those give.

use forme_poly::bevel::BevelOptions;
use forme_poly::history::{frefs, vrefs, EditMod, EditOp};
use forme_poly::mesh::{check, cube, cylinder, Mesh};
use forme_poly::scene::{BevelMod, BoolMod, Eval, Scene, SeamMode, Step};
use forme_poly::Op;
use glam::DVec3;
use std::collections::HashMap;

fn top_face(m: &Mesh) -> usize {
    (0..m.faces.len()).filter(|&f| m.face_normal(f).y > 0.99).max_by(|&a, &b| m.face_centre(a).y.total_cmp(&m.face_centre(b).y).then(m.face_area(a).total_cmp(&m.face_area(b)))).unwrap()
}

/// A block holed by a cylinder (live), its top face extruded after.
fn holed_block() -> (Scene, u32, u32) {
    let mut sc = Scene::default();
    let part = sc.add("Block", cube(40.0, 20.0, 40.0));
    let mut c = cylinder(4.0, 40.0, 24);
    c.translate(DVec3::new(-8.0, -10.0, 0.0));
    let tool = sc.add("Cylinder", c);
    let key = sc.get_mut(part).unwrap().new_key();
    let o = sc.get_mut(part).unwrap();
    o.bools.push(BoolMod { op: Op::Sub, tool, on: true, snap: 0.0, key });
    sc.get_mut(tool).unwrap().tool_of = Some(part);
    (sc, part, tool)
}

fn add_edit(sc: &mut Scene, obj: u32, op: EditOp) -> u32 {
    let o = sc.get_mut(obj).unwrap();
    let key = o.new_key();
    let at = (o.bools.len(), o.bevels.len());
    o.edits.push(EditMod { key, op, on: true, at });
    key
}

fn move_tool(sc: &mut Scene, tool: u32, d: DVec3) {
    sc.get_mut(tool).unwrap().base.translate(d);
}

#[test]
fn an_extrusion_after_a_boolean_follows_the_tool() {
    let (mut sc, part, tool) = holed_block();
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    let top = top_face(m);
    assert_eq!(m.faces[top].loops.len(), 2, "the top has the hole");
    let k = add_edit(&mut sc, part, EditOp::Extrude { faces: frefs(m, &[top]), d: 5.0, plain: false, offset: 0.0 });
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    let r = check(&e.mesh);
    assert!(r.closed(), "{r}");
    let hole = std::f64::consts::PI * 16.0;
    let v0 = 40.0 * 20.0 * 40.0 + 40.0 * 40.0 * 5.0 - hole * 25.0;
    assert!((e.mesh.volume() - v0).abs() / v0 < 0.01, "{} vs {v0}", e.mesh.volume());
    assert_eq!(e.edit_made[&k].faces.len(), 1);
    // the tool moved: the hole moves, the extrusion is made again round it
    move_tool(&mut sc, tool, DVec3::new(16.0, 0.0, 5.0));
    let ev2 = sc.evaluate();
    let e2 = &ev2[&part];
    assert!(e2.failed.is_empty(), "{:?}", e2.failed);
    assert!(check(&e2.mesh).closed());
    assert!((e2.mesh.volume() - v0).abs() / v0 < 0.01, "{} vs {v0}", e2.mesh.volume());
    let t2 = top_face(&e2.mesh);
    assert!((e2.mesh.face_centre(t2).y - 25.0).abs() < 1e-6);
    // the hole goes through the extrusion too (made before it, the
    // extrusion's top keeps the hole)
    assert_eq!(e2.mesh.faces[t2].loops.len(), 2);
    let hole_x: f64 = e2.mesh.faces[t2].loops[1].iter().map(|&v| e2.mesh.pos[v as usize].x).sum::<f64>() / e2.mesh.faces[t2].loops[1].len() as f64;
    assert!((hole_x - 8.0).abs() < 0.5, "{hole_x}");
}

#[test]
fn a_point_moved_after_a_boolean_stays_moved() {
    let (mut sc, part, tool) = holed_block();
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    // the block's top corner at +X +Z
    let v = (0..m.pos.len() as u32).max_by(|&a, &b| {
        let (p, q) = (m.pos[a as usize], m.pos[b as usize]);
        (p.x + p.y + p.z).total_cmp(&(q.x + q.y + q.z))
    }).unwrap();
    let p0 = m.pos[v as usize];
    let pts = vrefs(m, &[v]).into_iter().map(|r| (r, [0.0, 6.0, 0.0])).collect();
    add_edit(&mut sc, part, EditOp::Move { pts });
    move_tool(&mut sc, tool, DVec3::new(0.0, 0.0, -6.0));
    let ev = sc.evaluate();
    let m2 = &ev[&part].mesh;
    assert!(m2.pos.iter().any(|q| (*q - (p0 + DVec3::Y * 6.0)).length() < 1e-9), "the corner is up");
    assert!(ev[&part].failed.is_empty());
}

#[test]
fn a_bevel_resized_under_an_extrusion() {
    let mut sc = Scene::default();
    let part = sc.add("Block", cube(20.0, 20.0, 20.0));
    let m0 = sc.get(part).unwrap().base.clone();
    let top = top_face(&m0);
    let l = m0.faces[top].loops[0].clone();
    let edges: Vec<(u32, u32)> = (0..l.len()).map(|i| (l[i], l[(i + 1) % l.len()])).collect();
    let pairs = forme_poly::scene::pairs_of_edges(&m0, &edges);
    let key = sc.get_mut(part).unwrap().new_key();
    let opt = BevelOptions { width: 2.0, segments: 2, chamfer: false, stop: true, support: false };
    sc.get_mut(part).unwrap().bevels.push(BevelMod { edges: pairs, opt, at: Some(0), seam: None, mode: SeamMode::Edges, near: None, key, on: true });
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    let top = top_face(m);
    let k = add_edit(&mut sc, part, EditOp::Extrude { faces: frefs(m, &[top]), d: 4.0, plain: false, offset: 0.0 });
    let ev1 = sc.evaluate();
    let walls1: Vec<u32> = ev1[&part].mesh.faces.iter().map(|f| f.id).filter(|&id| id >= forme_poly::history::band(k)).collect();
    assert!(!walls1.is_empty());
    // more segments and wider: the extrusion made again, its new faces'
    // ids the same (its band)
    sc.get_mut(part).unwrap().bevels[0].opt = BevelOptions { width: 3.0, segments: 5, ..opt };
    let ev2 = sc.evaluate();
    let e2 = &ev2[&part];
    assert!(e2.failed.is_empty(), "{:?}", e2.failed);
    assert!(check(&e2.mesh).closed());
    let mut walls2: Vec<u32> = e2.mesh.faces.iter().map(|f| f.id).filter(|&id| id >= forme_poly::history::band(k)).collect();
    let mut w1 = walls1.clone();
    w1.sort();
    walls2.sort();
    assert_eq!(w1, walls2);
    let t = top_face(&e2.mesh);
    assert!((e2.mesh.face_centre(t).y - 24.0).abs() < 1e-6);
}

#[test]
fn the_last_edit_set_again_quickly_gives_the_same() {
    let (mut sc, part, _tool) = holed_block();
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    let top = top_face(m);
    add_edit(&mut sc, part, EditOp::Inset { faces: frefs(m, &[top]), t: 2.0 });
    // appended: from the mesh as it was
    let prev = sc.clone();
    let quick = sc.evaluate_after(Some((&Scene::default(), &HashMap::new())));
    let _ = quick;
    let full1 = sc.evaluate();
    let before = Scene { objects: prev.objects.iter().map(|o| { let mut o = o.clone(); o.edits.clear(); o }).collect(), next_obj: prev.next_obj };
    let ev0 = before.evaluate();
    let app = sc.evaluate_after(Some((&before, &ev0)));
    assert_eq!(app[&part].mesh, full1[&part].mesh);
    assert!(app[&part].pre_last.is_some());
    // the inset's width changed: from the mesh before it
    let s2 = {
        let mut s = sc.clone();
        if let EditOp::Inset { t, .. } = &mut s.get_mut(part).unwrap().edits[0].op {
            *t = 3.5;
        }
        s
    };
    let quick: HashMap<u32, Eval> = s2.evaluate_after(Some((&sc, &app)));
    let full = s2.evaluate();
    assert_eq!(quick[&part].mesh, full[&part].mesh);
    assert!(quick[&part].ms < 1e3);
}

#[test]
fn the_marker_and_steps_turned_off() {
    let (mut sc, part, _tool) = holed_block();
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    let top = top_face(m);
    add_edit(&mut sc, part, EditOp::Extrude { faces: frefs(m, &[top]), d: 5.0, plain: false, offset: 0.0 });
    let with = sc.evaluate()[&part].mesh.volume();
    let o = sc.get(part).unwrap();
    assert_eq!(o.steps(), vec![Step::Bool(0), Step::Edit(0)]);
    // back to the boolean: the extrusion left out, kept
    sc.get_mut(part).unwrap().marker = Some(1);
    let back = sc.evaluate()[&part].mesh.volume();
    assert!(back < with - 1000.0);
    sc.get_mut(part).unwrap().marker = None;
    // the boolean off: the extrusion still made, on the whole top
    sc.get_mut(part).unwrap().set_step_on(Step::Bool(0), false);
    let e = &sc.evaluate()[&part];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    assert!((e.mesh.volume() - (40.0 * 25.0 * 40.0)).abs() < 1e-3, "{}", e.mesh.volume());
    // the boolean taken out: the extrusion's place follows
    sc.get_mut(part).unwrap().remove_step(Step::Bool(0));
    assert_eq!(sc.get(part).unwrap().edits[0].at, (0, 0));
}

#[test]
fn an_edit_whose_faces_are_gone_is_left_out() {
    let (mut sc, part, tool) = holed_block();
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    // a wall of the hole, extruded inwards
    let wall = (0..m.faces.len()).find(|&f| ev[&part].origin.get(&m.faces[f].id) == Some(&tool)).unwrap();
    add_edit(&mut sc, part, EditOp::Inset { faces: frefs(m, &[wall]), t: 0.3 });
    let k2 = add_edit(&mut sc, part, EditOp::Extrude { faces: frefs(m, &[top_face(m)]), d: 2.0, plain: false, offset: 0.0 });
    // the tool moved out of the block: the hole is gone, the inset with it,
    // the extrusion still made
    move_tool(&mut sc, tool, DVec3::new(200.0, 0.0, 0.0));
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert_eq!(e.failed.len(), 1, "{:?}", e.failed);
    assert!(e.edit_made.contains_key(&k2));
    assert!((e.mesh.volume() - 40.0 * 22.0 * 40.0).abs() < 1e-3);
}

#[test]
fn the_object_moved_takes_its_steps() {
    let (mut sc, part, tool) = holed_block();
    let ev = sc.evaluate();
    let m = &ev[&part].mesh;
    let top = top_face(m);
    add_edit(&mut sc, part, EditOp::Mirror { p: [10.0, 0.0, 0.0], n: [1.0, 0.0, 0.0] });
    let _ = top;
    let v0 = sc.evaluate()[&part].mesh.volume();
    let d = DVec3::new(0.0, 0.0, 30.0);
    for id in [part, tool] {
        sc.get_mut(id).unwrap().transform(&|p| p + d, glam::DMat3::IDENTITY);
    }
    let ev = sc.evaluate();
    assert!((ev[&part].mesh.volume() - v0).abs() < 1e-6);
    let q = glam::DQuat::from_rotation_y(0.7);
    for id in [part, tool] {
        sc.get_mut(id).unwrap().transform(&|p| q * p, glam::DMat3::from_quat(q));
    }
    let ev = sc.evaluate();
    assert!(ev[&part].failed.is_empty(), "{:?}", ev[&part].failed);
    assert!((ev[&part].mesh.volume() - v0).abs() / v0 < 1e-6, "{} {}", ev[&part].mesh.volume(), v0);
}

/// A step made with the marker back goes in at the marker: the steps left
/// out stay after it, and come back after it when the marker is taken away.
#[test]
fn a_step_made_with_the_marker_back_goes_in_there() {
    let (mut sc, part, _) = holed_block();
    let m = sc.evaluate()[&part].mesh.clone();
    let top = top_face(&m);
    let k1 = sc.get_mut(part).unwrap().add_edit(EditOp::Extrude { faces: frefs(&m, &[top]), d: 5.0, plain: false, offset: 0.0 });
    let m1 = sc.evaluate()[&part].mesh.clone();
    let top1 = top_face(&m1);
    let k2 = sc.get_mut(part).unwrap().add_edit(EditOp::Inset { faces: frefs(&m1, &[top1]), t: 2.0 });
    // back to after the boolean (step 1), then a point moved there
    sc.get_mut(part).unwrap().marker = Some(1);
    let m0 = sc.evaluate()[&part].mesh.clone();
    let v = m0.faces[top_face(&m0)].loops[0][0];
    let k3 = sc.get_mut(part).unwrap().add_edit(EditOp::Move { pts: vec![(vrefs(&m0, &[v]).remove(0), [0.0, 3.0, 0.0])] });
    let o = sc.get(part).unwrap();
    assert_eq!(o.marker, Some(2));
    assert_eq!(o.steps(), vec![Step::Bool(0), Step::Edit(0), Step::Edit(1), Step::Edit(2)]);
    assert_eq!(o.edits.iter().map(|e| e.key).collect::<Vec<_>>(), vec![k3, k1, k2]);
    let ev = sc.evaluate();
    assert!(ev[&part].edit_made.contains_key(&k3) && !ev[&part].edit_made.contains_key(&k1));
    // all back: the move, then the extrusion and the inset on what it gives
    sc.get_mut(part).unwrap().marker = None;
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    assert!([k1, k2, k3].iter().all(|k| e.edit_made.contains_key(k)));
    assert!(check(&e.mesh).closed());
}

/// The Extrude's inset (6 Dec., "Extrude gizmo propose aussi l'inset
/// comme dans NURBS"): the top pulled up and drawn in by its offset; the
/// offset kept as a step's setting, clamped where the top runs out.
#[test]
fn an_extrusion_drawn_in_by_its_offset() {
    let mut sc = Scene::default();
    let part = sc.add("Block", cube(20.0, 20.0, 20.0));
    let m0 = sc.get(part).unwrap().base.clone();
    let top = top_face(&m0);
    let k = add_edit(&mut sc, part, EditOp::Extrude { faces: frefs(&m0, &[top]), d: 5.0, plain: false, offset: 2.0 });
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.failed.is_empty(), "{:?}", e.failed);
    assert!(check(&e.mesh).closed());
    let m = &e.mesh;
    let t = top_face(m);
    assert!((m.face_area(t) - 16.0 * 16.0).abs() < 1e-6, "{}", m.face_area(t));
    assert!((m.face_centre(t).y - 25.0).abs() < 1e-9);
    // a frustum of 20² below, 16² above, 5 high, on the box
    let v = 20.0 * 20.0 * 20.0 + 5.0 / 3.0 * (400.0 + 256.0 + (400.0f64 * 256.0).sqrt());
    assert!((m.volume() - v).abs() < 1e-6, "{} vs {v}", m.volume());
    assert_eq!(e.edit_made[&k].width, Some(2.0));
    assert!(!e.edit_made[&k].clamped);
    // too wide: held where the top would close
    if let EditOp::Extrude { offset, .. } = &mut sc.get_mut(part).unwrap().edits[0].op {
        *offset = 30.0;
    }
    let ev = sc.evaluate();
    let e = &ev[&part];
    assert!(e.edit_made[&k].clamped);
    assert!(e.edit_made[&k].width.unwrap() < 10.0);
    assert!(check(&e.mesh).closed());
}
