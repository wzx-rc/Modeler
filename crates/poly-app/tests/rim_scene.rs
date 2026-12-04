//! Romain's scene of 4 déc.: a block with a bore cut through it, its
//! edges rounded, then the bore's rim (28 edges) rounded where it meets
//! the rounded uprights (close points there): the bevel blew up into
//! blades.
use forme_poly::bevel::self_crossings;
use poly_app::scene::Scene;

#[test]
fn rim_next_to_rounded_uprights() {
    rim(false);
}

/// The same with support strips first (Romain's ShapeShifter script).
#[test]
fn rim_with_support_strips() {
    rim(true);
}

fn rim(support: bool) {
    let mut sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/rim-4dec.fpoly")).unwrap()).unwrap();
    if support {
        sc.objects.iter_mut().find(|o| o.id == 4).unwrap().bevels.last_mut().unwrap().opt.support = true;
    }
    let ev = sc.evaluate();
    let e = &ev[&4];
    let m = &e.mesh;
    let x = self_crossings(m);
    let open = m.topo().edges.iter().filter(|&&(a, b)| !(m.topo().half.contains_key(&(a, b)) && m.topo().half.contains_key(&(b, a)))).count();
    eprintln!("error {:?} made {:?} left sharp {} faces {} crossings {} open {}", e.error, e.bevel_made, e.left_sharp, m.faces.len(), x, open);
    if let Ok(p) = std::env::var("FORME_OBJ") {
        let mut t = String::new();
        for q in &m.pos {
            t += &format!("v {} {} {}\n", q.x, q.y, q.z);
        }
        for f in &m.faces {
            for l in &f.loops {
                t += "f";
                for v in l {
                    t += &format!(" {}", v + 1);
                }
                t += "\n";
            }
        }
        std::fs::write(p, t).unwrap();
    }
    assert_eq!(x, 0, "the bevel crosses itself");
    // the 0.03 mm sliver edge welded first: the whole width everywhere
    assert_eq!(e.bevel_made.map(|b| b.1), Some(false), "the bevel narrows somewhere");
    // a rounded convex edge only takes away: no point of the result may
    // stand outside the part as it was before that bevel
    let mut before = sc.clone();
    before.objects.iter_mut().find(|o| o.id == 4).unwrap().bevels.pop();
    let ev0 = before.evaluate();
    let m0 = &ev0[&4].mesh;
    let mut tris = Vec::new();
    for f in 0..m0.faces.len() {
        for t in forme_poly::tess::triangulate(m0, f) {
            tris.push([m0.pos[t[0] as usize], m0.pos[t[1] as usize], m0.pos[t[2] as usize]]);
        }
    }
    let mut worst = (0.0f64, glam::DVec3::ZERO);
    for &q in &m.pos {
        if winding(&tris, q) > 0.5 {
            continue;
        }
        let d = tris.iter().map(|t| tri_dist(q, t)).fold(f64::MAX, f64::min);
        if d > worst.0 {
            worst = (d, q);
        }
    }
    eprintln!("furthest point outside the part before the bevel: {:.4} at {:?}", worst.0, worst.1);
    assert!(worst.0 < 1e-3, "the bevel stands out of the part");
}

fn winding(tris: &[[glam::DVec3; 3]], p: glam::DVec3) -> f64 {
    let mut w = 0.0;
    for t in tris {
        let (a, b, c) = (t[0] - p, t[1] - p, t[2] - p);
        let (la, lb, lc) = (a.length(), b.length(), c.length());
        let num = a.dot(b.cross(c));
        let den = la * lb * lc + a.dot(b) * lc + b.dot(c) * la + c.dot(a) * lb;
        w += 2.0 * num.atan2(den);
    }
    w / (4.0 * std::f64::consts::PI)
}

fn tri_dist(p: glam::DVec3, t: &[glam::DVec3; 3]) -> f64 {
    let (a, b, c) = (t[0], t[1], t[2]);
    let n = (b - a).cross(c - a);
    if n.length_squared() > 1e-24 {
        let n = n.normalize();
        let q = p - n * n.dot(p - a);
        let inside = [(a, b), (b, c), (c, a)].iter().all(|&(u, v)| (v - u).cross(q - u).dot(n) >= 0.0);
        if inside {
            return (p - q).length();
        }
    }
    [(a, b), (b, c), (c, a)]
        .iter()
        .map(|&(u, v)| {
            let d = v - u;
            let s = ((p - u).dot(d) / d.length_squared().max(1e-30)).clamp(0.0, 1.0);
            (p - (u + d * s)).length()
        })
        .fold(f64::MAX, f64::min)
}

/// B on the rim then Ctrl + Z gives the part back as it was (Romain, 4 déc.:
/// "Ctrl + Z ne fonctionne pas").
#[test]
fn bevel_then_undo() {
    use poly_app::state::{AppState, Mode};
    let sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/rim-4dec.fpoly")).unwrap()).unwrap();
    let mut st = AppState::new(sc.clone());
    st.refresh();
    let before = st.mesh_of(4).unwrap().clone();
    st.mode = Mode::Edge;
    st.active = Some(4);
    st.sel_edges = before.edges().into_iter().filter(|&(a, b)| before.pos[a as usize].z > 43.99 && before.pos[b as usize].z > 43.99).collect();
    let n = st.sel_edges.len();
    st.bevel();
    st.refresh();
    let after = st.mesh_of(4).unwrap().clone();
    eprintln!("{n} edges, faces {} → {}", before.faces.len(), after.faces.len());
    st.undo();
    st.refresh();
    let back = st.mesh_of(4).unwrap().clone();
    eprintln!("undo: faces {} scene same {}", back.faces.len(), st.scene == sc);
    assert!(st.scene == sc);
    assert_eq!(back.faces.len(), before.faces.len());
    assert_eq!(back.pos, before.pos);
    // the rim's edges picked again, in Edge mode
    assert_eq!(st.sel_edges.len(), n);
    assert_eq!(st.mode, Mode::Edge);
    st.redo();
    st.refresh();
    assert_eq!(st.mesh_of(4).unwrap().faces.len(), after.faces.len());
}
