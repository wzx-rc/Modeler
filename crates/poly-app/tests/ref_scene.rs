//! Romain's reference scene of 4 déc. (his Maya import, BOOL_Simple.obj):
//! a cylinder with four pill slots cut by Sub then its slot rims bevelled,
//! and a cube bevelled. Booleans and bevels must keep n-gons (no fans of
//! triangles) and the bevel must not cross itself at the slots' round ends.
use forme_poly::bevel::self_crossings;
use poly_app::scene::Scene;

fn scene() -> Scene {
    serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/ref-4dec.fpoly")).unwrap()).unwrap()
}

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
fn reference_scene_keeps_ngons() {
    let sc = scene();
    // the cut alone: the slots' walls and floors as they came from Maya
    let mut cut = sc.clone();
    cut.objects.iter_mut().for_each(|o| o.bevels.clear());
    let ev = cut.evaluate();
    let (tris, x, open) = report("cut", &ev[&9].mesh);
    assert!(ev[&9].error.is_none(), "{:?}", ev[&9].error);
    assert_eq!((x, open), (0, 0));
    {
        let m = &ev[&9].mesh;
        let bm = &sc.objects.iter().find(|o| o.id == 9).unwrap().bevels[0];
        let got = poly_app::scene::edges_of_pairs(m, &bm.edges);
        let named = poly_app::scene::pairs_of_edges(m, &got);
        let missing: Vec<_> = bm.edges.iter().filter(|p| !named.contains(p)).collect();
        // every edge between a cylinder face and a slot face (ids from 211)
        let t = m.topo();
        let mut rim = 0;
        let mut rim_unpicked = Vec::new();
        for &(a, b) in &t.edges {
            if let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) {
                let (i, j) = (m.faces[c.face as usize].id, m.faces[d.face as usize].id);
                if (i < 211) != (j < 211) {
                    rim += 1;
                    if !got.contains(&(a, b)) && !got.contains(&(b, a)) {
                        rim_unpicked.push((i.min(j), i.max(j), m.pos[a as usize]));
                    }
                }
            }
        }
        eprintln!("bevel edges: {} pairs, {} edges found, {} pairs missing {:?}; rim edges {rim}, not picked {}", bm.edges.len(), got.len(), missing.len(), missing, rim_unpicked.len());
    }
    // his picks named the slot walls as they came out merged before
    // (one face per wall); the walls are Maya's strips again: every rim
    // edge picked again, as Shift + H (the booleans' seams) does
    let mut sc = sc;
    {
        let m = &ev[&9].mesh;
        let t = m.topo();
        let mut rim = Vec::new();
        for &(a, b) in &t.edges {
            if let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) {
                let (i, j) = (m.faces[c.face as usize].id, m.faces[d.face as usize].id);
                if (i < 211) != (j < 211) {
                    rim.push((a, b));
                }
            }
        }
        let pairs = poly_app::scene::pairs_of_edges(m, &rim);
        sc.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels[0].edges = pairs;
    }
    if let Ok(p) = std::env::var("FORME_SAVE") {
        std::fs::write(p, serde_json::to_vec(&sc).unwrap()).unwrap();
    }
    let ev = sc.evaluate();
    for id in [6u32, 9] {
        let e = &ev[&id];
        eprintln!("  error {:?} made {:?} left sharp {}", e.error, e.bevel_made, e.left_sharp);
        let (_tris, x, open) = report(&format!("obj{id}"), &e.mesh);
        assert!(e.error.is_none(), "{:?}", e.error);
        assert_eq!((x, open), (0, 0), "object {id}");
    }
    assert_eq!(tris, 0, "the boolean left triangles");
    // the slots' rims bevelled at the width asked, in one go (no cutter):
    // n-gons and quads only
    let e = &ev[&9];
    let asked = sc.objects.iter().find(|o| o.id == 9).unwrap().bevels[0].opt.width;
    let (w, clamped) = e.bevel_made.unwrap();
    assert!(w > asked * 0.999 && !clamped, "bevel made {w} of {asked}");
    let t = e.mesh.faces.iter().filter(|f| f.loops.len() == 1 && f.loops[0].len() == 3).count();
    assert_eq!(t, 0, "the bevel left triangles");
}
