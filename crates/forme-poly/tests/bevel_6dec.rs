//! Romain's cube of 6 Dec. (12 h 53, his img2 against Maya's img3): a box
//! pulled up in two storeys, loops cut and connected, 19 edges bevelled
//! at 2.09 mm in 2 segments. Where the rounds meet edges not bevelled
//! (an upright edge rounded down onto a foot rounded on one side only, a
//! T of three rounds and a sharp edge) the corner was a fan of triangles;
//! it is filled with quads as Maya fills it: every side of the corner cut
//! in as many segments as the rounds, a regular grid round a pole.

use forme_poly::bevel::{bevel, BevelOptions};
use forme_poly::mesh::{check, cube, Mesh};
use forme_poly::ops::loop_cut;
use forme_poly::scene::{Object, Scene};
use glam::DVec3;

fn scene(segments: Option<usize>) -> (Scene, u32) {
    let mut o: Object = serde_json::from_str(include_str!("data/cube-6dec.json")).unwrap();
    if let Some(s) = segments {
        o.bevels.last_mut().unwrap().opt.segments = s;
    }
    let id = o.id;
    (Scene { objects: vec![o], next_obj: 2 }, id)
}

fn tris(m: &Mesh) -> usize {
    m.faces.iter().filter(|f| f.loops.len() == 1 && f.loops[0].len() == 3).count()
}

#[test]
fn his_cube_has_quad_corners() {
    for seg in [2, 4, 3] {
        let (sc, id) = scene(Some(seg));
        let ev = sc.evaluate();
        let e = &ev[&id];
        let r = check(&e.mesh);
        assert!(e.error.is_none() && e.failed.is_empty(), "{seg} segments: {:?} {:?}", e.error, e.failed);
        assert_eq!(e.left_sharp, 0, "{seg} segments: edges left sharp");
        assert!(r.open == 0 && r.bad == 0 && r.degenerate == 0 && r.zero == 0, "{seg} segments: {r}");
        // even: quads only; odd: one small face in each corner's middle
        // (Maya's too), three-sided where three sides meet, never a fan
        // of triangles round a point
        let t = tris(&e.mesh);
        if seg % 2 == 0 {
            assert_eq!(t, 0, "{seg} segments: {t} triangles");
        } else {
            let mut round: std::collections::HashMap<u32, usize> = Default::default();
            for f in e.mesh.faces.iter().filter(|f| f.loops[0].len() == 3) {
                for &v in &f.loops[0] {
                    *round.entry(v).or_default() += 1;
                }
            }
            assert!(round.values().all(|&n| n == 1), "{seg} segments: triangles side by side");
        }
    }
}

/// A box with a loop round its middle: one upright edge rounded through
/// the loop (both its pieces) and the loop's edge on one side, Maya's T:
/// three rounds and the loop's edge on the other side, not rounded.
#[test]
fn a_t_of_three_rounds_and_a_sharp_edge() {
    let mut m = cube(20.0, 20.0, 20.0);
    // the upright edge at (-10, ·, -10), from 0 to 4
    loop_cut(&mut m, (0, 4), 0.5);
    let find = |m: &Mesh, p: DVec3| m.pos.iter().position(|q| (*q - p).length() < 1e-6).unwrap() as u32;
    let mid = find(&m, DVec3::new(-10.0, 10.0, -10.0));
    let es = m.edges();
    let at = |a: u32, b: DVec3| es.iter().copied().find(|&(x, y)| (x == a && (m.pos[y as usize] - b).length() < 1e-6) || (y == a && (m.pos[x as usize] - b).length() < 1e-6)).unwrap();
    let edges = vec![at(mid, DVec3::new(-10.0, 0.0, -10.0)), at(mid, DVec3::new(-10.0, 20.0, -10.0)), at(mid, DVec3::new(10.0, 10.0, -10.0))];
    for seg in [2, 4] {
        let o = bevel(&m, &edges, BevelOptions { width: 2.0, segments: seg, chamfer: false, stop: true, support: false }).unwrap();
        let r = check(&o.mesh);
        assert_eq!(o.left_sharp, 0);
        assert!(r.open == 0 && r.bad == 0 && r.degenerate == 0, "{seg}: {r}");
        assert_eq!(tris(&o.mesh), 0, "{seg} segments");
        // the corner made of quads: as many as (segments / 2)² three times
        let quads = o.new_faces.iter().filter(|id| o.mesh.faces.iter().any(|f| f.id == **id && f.loops[0].len() == 4)).count();
        assert_eq!(quads, o.new_faces.len(), "{seg} segments: every new face a quad");
    }
}

fn obj(m: &Mesh) -> String {
    let mut s = String::new();
    for p in &m.pos {
        s += &format!("v {} {} {}\n", p.x, p.y, p.z);
    }
    for f in &m.faces {
        for l in &f.loops {
            s += "f";
            for v in l {
                s += &format!(" {}", v + 1);
            }
            s += "\n";
        }
    }
    s
}

/// His scene as it builds, printed (`FORME_OBJ`: written as an .obj;
/// `FORME_SEGMENTS`: the last bevel's segments).
#[test]
#[ignore]
fn bevel_6dec_probe() {
    let (sc, id) = scene(std::env::var("FORME_SEGMENTS").ok().and_then(|x| x.parse().ok()));
    let ev = sc.evaluate();
    let e = &ev[&id];
    println!("error {:?} failed {:?} left_sharp {}", e.error, e.failed, e.left_sharp);
    let m = &e.mesh;
    println!("{}", check(m));
    let mut by = std::collections::BTreeMap::new();
    for f in &m.faces {
        *by.entry(f.loops[0].len()).or_insert(0) += 1;
    }
    println!("faces by corners {by:?}");
    if let Ok(p) = std::env::var("FORME_OBJ") {
        std::fs::write(p, obj(m)).unwrap();
    }
}
