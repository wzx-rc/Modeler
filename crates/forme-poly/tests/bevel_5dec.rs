//! Romain's block of 5 Dec. (18 h 37, "le bevel tool ne fonctionne même
//! pas sur un cas aussi simple"): a cube chamfered on one top edge, its
//! top inset and pulled up, as saved in his session ("Cube 5 2"), which
//! had lost its +X side and its chamfer (open). Every edge and every two
//! edges meeting at a point, bevelled at three widths: none may fail, but
//! for the edges with nothing to round (between faces of one plane) or on
//! the open border.

use forme_poly::bevel::{bevel, BevelOptions};
use forme_poly::mesh::{check, Mesh};

fn cube52() -> Mesh {
    serde_json::from_str(r#"{"pos":[[-10.0,0.0,-10.0],[10.0,0.0,-10.0],[10.0,0.0,10.0],[-10.0,0.0,10.0],[-10.0,20.0,-10.0],[-10.0,20.0,10.0],[6.399999999999977,20.0,-10.0],[10.0,16.4,-10.0],[6.399999999999977,20.0,10.0],[10.0,16.4,10.0],[-8.0,20.0,-8.0],[-8.0,20.0,8.0],[4.399999999999977,20.0,8.0],[4.399999999999977,20.0,-8.0],[-8.0,27.07473063468933,-8.0],[-8.0,27.07473063468933,8.0],[4.399999999999977,27.07473063468933,8.0],[4.399999999999977,27.07473063468933,-8.0]],"faces":[{"loops":[[0,1,2,3]],"id":1,"mat":0},{"loops":[[14,15,16,17]],"id":2,"mat":0},{"loops":[[0,4,6,7,1]],"id":3,"mat":0},{"loops":[[2,9,8,5,3]],"id":5,"mat":0},{"loops":[[3,5,4,0]],"id":6,"mat":0},{"loops":[[4,5,11,10]],"id":9,"mat":0},{"loops":[[5,8,12,11]],"id":10,"mat":0},{"loops":[[8,6,13,12]],"id":11,"mat":0},{"loops":[[6,4,10,13]],"id":12,"mat":0},{"loops":[[10,11,15,14]],"id":13,"mat":0},{"loops":[[11,12,16,15]],"id":14,"mat":0},{"loops":[[12,13,17,16]],"id":15,"mat":0},{"loops":[[13,10,14,17]],"id":16,"mat":0}],"next_id":17}"#).unwrap()
}

fn closed() -> Mesh {
    let mut m = cube52();
    m.faces.push(forme_poly::mesh::Face { loops: vec![vec![1, 7, 9, 2]], id: 4, mat: 0 });
    m.faces.push(forme_poly::mesh::Face { loops: vec![vec![7, 6, 8, 9]], id: 7, mat: 0 });
    m
}

fn battery(m: &Mesh, closed: bool) {
    let es = m.edges();
    let t = m.topo();
    let flat = |&(a, b): &(u32, u32)| match (t.half.get(&(a, b)), t.half.get(&(b, a))) {
        (Some(c), Some(d)) => m.face_normal(c.face as usize).dot(m.face_normal(d.face as usize)) > 0.9999,
        _ => false,
    };
    let border = |&(a, b): &(u32, u32)| !(t.half.contains_key(&(a, b)) && t.half.contains_key(&(b, a)));
    let mut cases: Vec<Vec<(u32, u32)>> = es.iter().map(|&e| vec![e]).collect();
    for i in 0..es.len() {
        for j in i + 1..es.len() {
            let (a, b) = (es[i], es[j]);
            if a.0 == b.0 || a.0 == b.1 || a.1 == b.0 || a.1 == b.1 {
                cases.push(vec![a, b]);
            }
        }
    }
    let mut bad = Vec::new();
    for c in &cases {
        let skipped = c.iter().filter(|e| flat(e) || border(e)).count();
        for (w, s) in [(0.5, 1), (2.0, 3), (5.0, 9)] {
            match bevel(m, c, BevelOptions { width: w, segments: s, chamfer: false, stop: true, support: false }) {
                Ok(o) => {
                    let r = check(&o.mesh);
                    if o.left_sharp > skipped || (closed && r.open > 0) || r.bad > 0 {
                        bad.push(format!("{c:?} w{w} s{s}: left sharp {}, {r}", o.left_sharp));
                    }
                }
                Err(e) if skipped < c.len() => bad.push(format!("{c:?} w{w} s{s}: {e}")),
                Err(_) => {}
            }
        }
    }
    assert!(bad.is_empty(), "{} of {} failed:\n{}", bad.len(), cases.len() * 3, bad.join("\n"));
}

#[test]
fn romain_block_closed() {
    battery(&closed(), true);
}

#[test]
fn romain_block_open() {
    battery(&cube52(), false);
}
