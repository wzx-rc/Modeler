//! Every tool on every component of a saved scene, a panic caught and
//! told: what crashed his app on 3 Dec. (21 h 37) left no trace.
//! FORME_DOC = a .fpoly; FORME_FUZZ = which tools (bevel, inset, extrude,
//! cut, loop, tess; all by default).

use forme_poly::bevel::{bevel, BevelOptions};
use forme_poly::mesh::Mesh;
use forme_poly::{ops, tess};
use poly_app::scene::Scene;
use std::panic::{catch_unwind, AssertUnwindSafe};

fn want(k: &str) -> bool {
    std::env::var("FORME_FUZZ").map(|v| v.split(',').any(|x| x == k)).unwrap_or(true)
}

#[test]
#[ignore]
fn fuzz_saved_scene() {
    let Ok(path) = std::env::var("FORME_DOC") else { return };
    let sc: Scene = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    std::panic::set_hook(Box::new(|_| {}));
    let mut fails: Vec<String> = Vec::new();
    for o in &sc.objects {
        let m: Mesh = o.base.clone();
        let edges = m.edges();
        let diag = m.bounds().map(|(l, h)| (h - l).length()).unwrap_or(50.0);
        let mut count = 0;
        let mut run = |what: String, f: &dyn Fn()| {
            count += 1;
            if catch_unwind(AssertUnwindSafe(f)).is_err() {
                fails.push(what);
            }
        };
        if want("tess") {
            for f in 0..m.faces.len() {
                run(format!("tess face {f}"), &|| {
                    tess::triangulate(&m, f);
                });
            }
        }
        if want("bevel") {
            for &e in &edges {
                for w in [0.3, 1.0, 3.0, 8.0] {
                    for (seg, ch) in [(1, true), (3, false)] {
                        run(format!("bevel edge {e:?} w {w} seg {seg}"), &|| {
                            let _ = bevel(&m, &[e], BevelOptions { width: w, segments: seg, chamfer: ch, stop: false, support: false });
                        });
                    }
                }
            }
            for w in [0.3, 1.0, diag * 0.02, 3.0, 8.0] {
                run(format!("bevel all w {w}"), &|| {
                    let _ = bevel(&m, &edges, BevelOptions { width: w, segments: 3, chamfer: false, stop: false, support: false });
                });
            }
        }
        for f in 0..m.faces.len() {
            if want("inset") {
                for t in [0.2, 1.0, 5.0] {
                    run(format!("inset face {f} t {t}"), &|| {
                        ops::inset(&m, &[f], t);
                    });
                }
            }
            if want("extrude") {
                for d in [-3.0, -0.5, 0.5, 3.0] {
                    run(format!("extrude face {f} d {d}"), &|| {
                        ops::extrude(&m, &[f], d);
                    });
                }
            }
        }
        if want("loop") {
            for &(a, b) in &edges {
                run(format!("loop cut {a}-{b}"), &|| {
                    let mut x = m.clone();
                    ops::loop_cut(&mut x, (a, b), 0.5);
                });
            }
        }
        if want("cut") {
            for (i, &(a, b)) in edges.iter().enumerate() {
                for &(c, d) in edges.iter().skip(i + 1) {
                    if ops::common_face(&m, a, c).is_none() && ops::common_face(&m, b, d).is_none() {
                        continue;
                    }
                    run(format!("cut {a}-{b} to {c}-{d}"), &|| {
                        let mut x = m.clone();
                        let _ = ops::cut_between(&mut x, (a, b, 0.4), (c, d, 0.6));
                    });
                }
            }
        }
        println!("{}: {} runs, {} panics", o.name, count, fails.len());
    }
    for f in fails.iter().take(40) {
        println!("PANIC {f}");
    }
}

#[test]
#[ignore]
fn saved_scene_soundness() {
    let Ok(path) = std::env::var("FORME_DOC") else { return };
    let sc: Scene = serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap();
    for o in &sc.objects {
        let r = forme_poly::mesh::check(&o.base);
        println!("{}: {r} · {} triangle pairs crossing · volume {:.1}", o.name, forme_poly::bevel::self_crossings(&o.base), o.base.volume());
        let m = &o.base;
        for f in 0..m.faces.len() {
            let n = m.face_normal(f);
            let t = tess::triangulate(m, f);
            let flipped = t.iter().filter(|t| {
                let p = t.map(|v| m.pos[v as usize]);
                (p[1] - p[0]).cross(p[2] - p[0]).dot(n) < 0.0
            }).count();
            if flipped > 0 {
                println!("  face {} ({} pts): {flipped} of {} triangles turned against it, at {:.2}", m.faces[f].id, m.faces[f].loops[0].len(), t.len(), m.face_centre(f));
            }
        }
    }
}
