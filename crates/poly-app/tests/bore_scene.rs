//! Romain's scene of 4 déc. 10 h 32: a cylinder on its side with a bore
//! (a Sub cylinder off its axis, through one side only) and the bore's rim
//! bevelled (44 edges, 0.2, 3 segments, chamfer, support): the rim crosses
//! the cylinder's facets nearly tangent at the top and the bevel tore there.
use forme_poly::bevel::self_crossings;
use poly_app::scene::Scene;

fn report(name: &str, m: &forme_poly::mesh::Mesh) -> (usize, usize, usize) {
    let t = m.topo();
    let open = t.edges.iter().filter(|&&(a, b)| !(t.half.contains_key(&(a, b)) && t.half.contains_key(&(b, a)))).count();
    let tris = m.faces.iter().filter(|f| f.loops.len() == 1 && f.loops[0].len() == 3).count();
    let x = self_crossings(m);
    eprintln!("{name}: {} faces, {tris} triangles, {x} crossings, {open} open", m.faces.len());
    if let Ok(dir) = std::env::var("FORME_OBJ") {
        let mut s = String::new();
        for q in &m.pos {
            s += &format!("v {} {} {}\n", q.x, q.y, q.z);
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
        std::fs::write(format!("{dir}/{name}.obj"), s).unwrap();
    }
    (tris, x, open)
}

#[test]
fn bore_rim_bevelled() {
    bore(0.0);
}

/// The same with the boolean's Snap close points on: the part's facet
/// points next to the rim's own go, the rim's shortest edge grows.
#[test]
fn bore_rim_snapped() {
    let short = bore(poly_app::scene::SNAP);
    assert!(short > 0.1, "the rim keeps an edge of {short} mm");
}

/// The bore built and bevelled with its boolean's snap at `snap`; gives the
/// rim's shortest edge before the bevel.
fn bore(snap: f64) -> f64 {
    let mut sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore-4dec.fpoly")).unwrap()).unwrap();
    let snap = std::env::var("FORME_SNAP").ok().and_then(|v| v.parse().ok()).unwrap_or(snap);
    sc.objects.iter_mut().for_each(|o| o.bools.iter_mut().for_each(|b| b.snap = snap));
    if opt_round() {
        sc.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels[0].opt.chamfer = false;
    }
    if std::env::var("FORME_NO_SUPPORT").is_ok() {
        sc.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels[0].opt.support = false;
    }
    if let Ok(p) = std::env::var("FORME_SAVE") {
        std::fs::write(p, serde_json::to_vec(&sc).unwrap()).unwrap();
    }
    let mut cut = sc.clone();
    cut.objects.iter_mut().for_each(|o| o.bevels.clear());
    let ev0 = cut.evaluate();
    report("cut", &ev0[&9].mesh);
    eprintln!("check: {}", forme_poly::check(&ev0[&9].mesh));
    let short;
    {
        let m = &ev0[&9].mesh;
        let bm = &sc.objects.iter().find(|o| o.id == 9).unwrap().bevels[0];
        let got = poly_app::scene::edges_of_pairs(m, &bm.edges);
        eprintln!("bevel asks {} pairs, resolves to {} edges", bm.edges.len(), got.len());
        let t = m.topo();
        // shortest rim edges
        let mut lens: Vec<f64> = got.iter().map(|&(a, b)| (m.pos[a as usize] - m.pos[b as usize]).length()).collect();
        lens.sort_by(|a, b| a.partial_cmp(b).unwrap());
        eprintln!("rim edge lengths (shortest): {:?}", &lens[..lens.len().min(12)]);
        short = lens[0];
        let _ = t;
    }
    let ev = sc.evaluate();
    let e = &ev[&9];
    eprintln!("error {:?} made {:?} left sharp {} ms {:?}", e.error, e.bevel_made, e.left_sharp, e.ms);
    let (tris, x, open) = report("bevel", &e.mesh);
    assert_eq!((x, open), (0, 0));
    assert!(e.error.is_none(), "{:?}", e.error);
    assert_eq!(e.bevel_made.map(|b| b.1), Some(false), "the bevel narrows somewhere");
    // no teeth: no face folded flat (a strip of no width) nor turned in
    let m = &e.mesh;
    let mut worst = f64::MAX;
    for f in 0..m.faces.len() {
        let l = &m.faces[f].loops[0];
        let mut n = glam::DVec3::ZERO;
        let mut per = 0.0;
        for i in 0..l.len() {
            let (a, b) = (m.pos[l[i] as usize], m.pos[l[(i + 1) % l.len()] as usize]);
            n += a.cross(b);
            per += (b - a).length();
        }
        worst = worst.min(n.length() * 0.5 / (per * per));
    }
    eprintln!("thinnest face: area / perimeter² {worst:.2e}, {tris} triangles");
    assert!(worst > 2e-3, "a face of next to no width");
    if !opt_round() {
        assert_eq!(tris, 0, "the chamfer left triangles");
    }
    short
}

fn opt_round() -> bool {
    std::env::var("FORME_ROUND").is_ok()
}
