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

/// The bore's bevel set to follow its boolean's seam, the cutter moved
/// over a grid in the face's plane and scaled: every position must build
/// (no error, closed, no crossing) with the whole seam bevelled.
/// FORME_SWEEP_STEP (mm, 0.15), FORME_SWEEP_N (steps each way, 4).
#[test]
fn bore_seam_followed() {
    use poly_app::scene::SeamMode;
    let mut sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore-4dec.fpoly")).unwrap()).unwrap();
    let snap = std::env::var("FORME_SNAP").ok().and_then(|v| v.parse().ok()).unwrap_or(poly_app::scene::SNAP);
    let o = sc.objects.iter_mut().find(|o| o.id == 9).unwrap();
    o.bools.iter_mut().for_each(|b| b.snap = snap);
    let tool = o.bools[0].tool;
    let b = o.bevels.last_mut().unwrap();
    b.seam = Some(tool);
    b.mode = SeamMode::Follow;
    let base = sc.objects.iter().find(|o| o.id == tool).unwrap().base.clone();
    let (lo, hi) = base.bounds().unwrap();
    let c = (lo + hi) * 0.5;
    eprintln!("tool {tool} bounds {lo:?} {hi:?}");
    let step: f64 = std::env::var("FORME_SWEEP_STEP").ok().and_then(|v| v.parse().ok()).unwrap_or(0.15);
    let n: i32 = std::env::var("FORME_SWEEP_N").ok().and_then(|v| v.parse().ok()).unwrap_or(4);
    // the axis: the bounds' longest extent
    let e = hi - lo;
    let ax = if e.x >= e.y && e.x >= e.z { 0 } else if e.y >= e.z { 1 } else { 2 };
    let (u, v) = ((ax + 1) % 3, (ax + 2) % 3);
    let mut cases: Vec<(String, poly_app::scene::Scene)> = Vec::new();
    for i in -n..=n {
        for j in -n..=n {
            let mut d = glam::DVec3::ZERO;
            d[u] = i as f64 * step;
            d[v] = j as f64 * step;
            let mut s = sc.clone();
            s.objects.iter_mut().find(|o| o.id == tool).unwrap().base.translate(d);
            cases.push((format!("move {:+.2} {:+.2}", d[u], d[v]), s));
        }
    }
    for k in [0.8, 0.9, 1.1, 1.2, 1.3] {
        let mut s = sc.clone();
        let m = &mut s.objects.iter_mut().find(|o| o.id == tool).unwrap().base;
        for p in &mut m.pos {
            let mut q = *p - c;
            q[u] *= k;
            q[v] *= k;
            *p = c + q;
        }
        cases.push((format!("scale {k}"), s));
    }
    let mut bad = 0;
    let only = std::env::var("FORME_SWEEP_ONLY").ok();
    for (name, s) in &cases {
        if only.as_ref().is_some_and(|o| !name.contains(o.as_str())) {
            continue;
        }
        let ev = s.evaluate();
        let e = &ev[&9];
        let m = &e.mesh;
        let t = m.topo();
        let open = t.edges.iter().filter(|&&(a, b)| !(t.half.contains_key(&(a, b)) && t.half.contains_key(&(b, a)))).count();
        let x = self_crossings(m);
        let seam = e.seam_used.values().map(|v| v.len()).sum::<usize>();
        let ok = e.error.is_none() && open == 0 && x == 0 && e.left_sharp == 0;
        if !ok {
            bad += 1;
        }
        eprintln!("{} {name}: seam {seam} edges, made {:?}, left sharp {}, open {open}, crossings {x}, error {:?}", if ok { "ok " } else { "BAD" }, e.bevel_made, e.left_sharp, e.error);
    }
    eprintln!("{bad} of {} broken", cases.len());
    assert_eq!(bad, 0);
}

/// Near seam: the bevel keeps the seam near the one it last had. The tool
/// moved by small steps (the gizmo let go each time) or scaled keeps its
/// bevel all the way; sent at once far along the part, its hole is sharp.
#[test]
fn bore_seam_near() {
    use poly_app::scene::SeamMode;
    let mut sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore-4dec.fpoly")).unwrap()).unwrap();
    let o = sc.objects.iter_mut().find(|o| o.id == 9).unwrap();
    let snap = std::env::var("FORME_SNAP").ok().and_then(|v| v.parse().ok()).unwrap_or(poly_app::scene::SNAP);
    o.bools.iter_mut().for_each(|b| b.snap = snap);
    let tool = o.bools[0].tool;
    let b = o.bevels.last_mut().unwrap();
    b.seam = Some(tool);
    b.mode = SeamMode::Local;
    let (plo, phi) = sc.objects.iter().find(|o| o.id == 9).unwrap().base.bounds().unwrap();
    // what a release of the gizmo does: the seam used is the new near one
    let commit = |s: &mut Scene| -> (usize, bool) {
        let ev = s.evaluate();
        let e = &ev[&9];
        let t = e.mesh.topo();
        let open = t.edges.iter().filter(|&&(a, b)| !(t.half.contains_key(&(a, b)) && t.half.contains_key(&(b, a)))).count();
        let x = self_crossings(&e.mesh);
        let ok = e.error.is_none() && open == 0 && x == 0 && e.left_sharp == 0;
        if !ok {
            eprintln!("  error {:?}, open {open}, crossings {x}, left sharp {}, made {:?}", e.error, e.left_sharp, e.bevel_made);
            let mut f = s.clone();
            f.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.last_mut().unwrap().mode = SeamMode::Follow;
            let ef = &f.evaluate()[&9];
            eprintln!("  as Follow: {} seam edges, left sharp {}, made {:?}", ef.seam_used.values().map(|v| v.len()).sum::<usize>(), ef.left_sharp, ef.bevel_made);
        }
        let used = e.seam_used.values().next().cloned().unwrap_or_default();
        let n = used.len();
        let b = s.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.last_mut().unwrap();
        b.near = Some(used);
        (n, ok)
    };
    let mut s = sc.clone();
    let (n0, ok) = commit(&mut s);
    eprintln!("start: {n0} seam edges, ok {ok}");
    assert!(n0 > 0 && ok);
    let mut bad = 0;
    // small steps along y, then back and along z, each let go
    let steps: Vec<glam::DVec3> = (0..6).map(|_| glam::DVec3::new(0.0, -0.08, 0.0)).chain((0..6).map(|_| glam::DVec3::new(0.0, 0.08, 0.06))).collect();
    let upto: usize = std::env::var("FORME_NEAR_STEPS").ok().and_then(|v| v.parse().ok()).unwrap_or(steps.len());
    for (i, d) in steps.iter().enumerate().take(upto) {
        if i + 1 == upto && upto < steps.len() {
            std::env::set_var("FORME_BEVEL_DEBUG", "1");
            std::env::set_var("FORME_SNAP_DEBUG", "1");
        }
        s.objects.iter_mut().find(|o| o.id == tool).unwrap().base.translate(*d);
        let (n, ok) = commit(&mut s);
        eprintln!("step {i}: {n} seam edges, ok {ok}");
        if i + 1 == upto && upto < steps.len() {
            return;
        }
        if n == 0 || !ok {
            bad += 1;
        }
    }
    for k in [0.9, 1.1] {
        let mut s = sc.clone();
        commit(&mut s);
        let m = &mut s.objects.iter_mut().find(|o| o.id == tool).unwrap().base;
        let (lo, hi) = m.bounds().unwrap();
        let c = (lo + hi) * 0.5;
        for p in &mut m.pos {
            *p = c + (*p - c) * k;
        }
        let (n, ok) = commit(&mut s);
        eprintln!("scale {k}: {n} seam edges, ok {ok}");
        if n == 0 || !ok {
            bad += 1;
        }
    }
    // far along the part in one go: still a hole, no bevel, no error
    let mut s = sc.clone();
    commit(&mut s);
    let (tlo, thi) = s.objects.iter().find(|o| o.id == tool).unwrap().base.bounds().unwrap();
    let ty = (tlo.y + thi.y) * 0.5;
    let w = thi.y - tlo.y;
    let far = if ty - plo.y > phi.y - ty { plo.y + 0.6 * w } else { phi.y - 0.6 * w } - ty;
    eprintln!("part y {:.2} to {:.2}, tool at {ty:.2}", plo.y, phi.y);
    s.objects.iter_mut().find(|o| o.id == tool).unwrap().base.translate(glam::DVec3::new(0.0, far, 0.0));
    let ev = s.evaluate();
    let e = &ev[&9];
    let n = e.seam_used.values().map(|v| v.len()).sum::<usize>();
    let x = self_crossings(&e.mesh);
    eprintln!("far by {far:.2}: {n} seam edges bevelled, error {:?}, crossings {x}, made {:?}", e.error, e.bevel_made);
    let mut f = s.clone();
    f.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.last_mut().unwrap().mode = SeamMode::Follow;
    let nf = f.evaluate()[&9].seam_used.values().map(|v| v.len()).sum::<usize>();
    eprintln!("far, Follow seam: {nf} seam edges");
    assert!(nf > 0, "the far tool must still cut the part");
    if n != 0 || e.error.is_some() || x != 0 {
        bad += 1;
    }
    eprintln!("{bad} broken");
    assert_eq!(bad, 0);
}

/// Writes the scenes of the captures (FORME_SAVE_DIR): Follow seam with the
/// tool moved and scaled, Near seam after small steps and sent far.
#[test]
#[ignore]
fn bore_seam_scenes() {
    use poly_app::scene::SeamMode;
    let dir = std::env::var("FORME_SAVE_DIR").expect("FORME_SAVE_DIR");
    let mut sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore-4dec.fpoly")).unwrap()).unwrap();
    let o = sc.objects.iter_mut().find(|o| o.id == 9).unwrap();
    o.bools.iter_mut().for_each(|b| b.snap = poly_app::scene::SNAP);
    let tool = o.bools[0].tool;
    let b = o.bevels.last_mut().unwrap();
    b.seam = Some(tool);
    b.mode = SeamMode::Follow;
    let save = |s: &Scene, name: &str| {
        let e = &s.evaluate()[&9];
        eprintln!("{name}: error {:?}, made {:?}, left sharp {}", e.error, e.bevel_made, e.left_sharp);
        std::fs::write(format!("{dir}/{name}.fpoly"), serde_json::to_vec(s).unwrap()).unwrap();
    };
    let moved = |s: &Scene, d: glam::DVec3| {
        let mut s = s.clone();
        s.objects.iter_mut().find(|o| o.id == tool).unwrap().base.translate(d);
        s
    };
    save(&sc, "follow-0");
    save(&moved(&sc, glam::DVec3::new(0.0, -0.6, 0.0)), "follow-moved");
    save(&moved(&sc, glam::DVec3::new(0.0, -0.3, 0.3)), "follow-moved2");
    let mut s = sc.clone();
    {
        let m = &mut s.objects.iter_mut().find(|o| o.id == tool).unwrap().base;
        let (lo, hi) = m.bounds().unwrap();
        let c = (lo + hi) * 0.5;
        for p in &mut m.pos {
            *p = c + (*p - c) * 1.2;
        }
    }
    save(&s, "follow-scaled");
    // Near: the seam of the start kept, then the tool sent far along the part
    let mut n = sc.clone();
    n.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.last_mut().unwrap().mode = SeamMode::Local;
    let used = n.evaluate()[&9].seam_used.values().next().cloned().unwrap();
    n.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.last_mut().unwrap().near = Some(used);
    save(&moved(&n, glam::DVec3::new(0.0, -0.15, 0.0)), "near-small");
    save(&moved(&n, glam::DVec3::new(0.0, -2.43, 0.0)), "near-far");
}

/// Romain, 4 déc. 17 h 11: after a bevel the boolean was gone. A press on
/// the gizmo in a component mode applied the modifiers for the move, and a
/// press that moved nothing kept them applied: the cutter left the scene.
#[test]
fn gizmo_press_keeps_the_boolean() {
    use poly_app::state::{AppState, Mode};
    let sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore-4dec.fpoly")).unwrap()).unwrap();
    let mut st = AppState::new(sc.clone());
    st.refresh();
    st.active = Some(9);
    st.mode = Mode::Edge;
    let m = st.mesh_of(9).unwrap().clone();
    st.sel_edges = m.edges().into_iter().take(2).collect();
    st.begin_gizmo(3, glam::Vec2::new(100.0, 100.0));
    // a hand's tremor during the click
    st.update_gizmo(glam::Vec2::new(101.5, 100.8), false);
    st.end_drag();
    let o = st.scene.get(9).unwrap();
    assert_eq!(o.bools.len(), 1, "the boolean is still live");
    assert!(st.scene.get(10).is_some(), "the cutter is still there");
}

/// Romain, 4 déc. 17 h 31: the Sub deleted, a new cylinder made Sub, the
/// rim's edges picked, B: the cutter was gone.
#[test]
fn bevel_after_a_new_sub_keeps_it() {
    use poly_app::state::{AppState, Mode};
    let sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore-4dec.fpoly")).unwrap()).unwrap();
    let cutter = sc.objects.iter().find(|o| o.id == 10).unwrap().base.clone();
    let mut st = AppState::new(sc);
    st.refresh();
    st.mode = Mode::Object;
    st.sel_objs = vec![10];
    st.delete();
    eprintln!("after delete: {:?}", st.scene.objects.iter().map(|o| (o.id, o.bools.len(), o.bevels.len())).collect::<Vec<_>>());
    if std::env::var("FORME_KEEP_OLD").is_err() {
        st.scene.get_mut(9).unwrap().bevels.clear();
    }
    let id = st.scene.add("Cylinder", cutter);
    st.changed();
    st.refresh();
    st.sel_objs = vec![9, id];
    st.boolean(forme_poly::Op::Sub);
    st.refresh();
    eprintln!("after Sub: {:?}", st.scene.objects.iter().map(|o| (o.id, o.bools.len(), o.bevels.len())).collect::<Vec<_>>());
    st.mode = Mode::Edge;
    st.active = Some(9);
    let e = &st.evals[&9];
    let m = e.mesh.clone();
    let tf: std::collections::HashMap<u32, u32> = e.origin.clone();
    let t = m.topo();
    st.sel_edges = t.edges.iter().copied().filter(|&(a, b)| match (t.half.get(&(a, b)), t.half.get(&(b, a))) {
        (Some(c), Some(d)) => (tf.get(&m.faces[c.face as usize].id) == Some(&id)) != (tf.get(&m.faces[d.face as usize].id) == Some(&id)),
        _ => false,
    }).collect();
    eprintln!("{} rim edges", st.sel_edges.len());
    st.bevel();
    st.refresh();
    eprintln!("after bevel: {:?}, error {:?}", st.scene.objects.iter().map(|o| (o.id, o.bools.len(), o.bevels.len())).collect::<Vec<_>>(), st.evals[&9].error);
    assert!(st.scene.get(id).is_some(), "the cutter is still there");
    assert_eq!(st.scene.get(9).unwrap().bools.len(), 1);
}

/// Romain's scene of 4 déc. 17 h 50: the bore with its rim bevelled (B, after
/// the bore), then a second Sub (a box notch from below). The front face
/// round the bore and the notch must stay whole: no crossing, no face off
/// its plane, no open edge.
#[test]
fn second_sub_keeps_the_ngon() {
    let mut sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore2-4dec.fpoly")).unwrap()).unwrap();
    if let Ok(s) = std::env::var("FORME_SNAP") {
        let snap: f64 = s.parse().unwrap();
        sc.objects.iter_mut().for_each(|o| o.bools.iter_mut().for_each(|b| b.snap = snap));
    }
    if let Ok(drop) = std::env::var("FORME_DROP_BOOL") {
        let k: usize = drop.parse().unwrap();
        sc.objects.iter_mut().find(|o| o.id == 9).unwrap().bools.remove(k);
    }
    if let Ok(drop) = std::env::var("FORME_DROP_BEVEL") {
        for k in drop.split(',').rev() {
            let k: usize = k.parse().unwrap();
            sc.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.remove(k);
        }
    }
    let ev = sc.evaluate();
    let e = &ev[&9];
    let (_, x, open) = report("bore2", &e.mesh);
    let r = forme_poly::check(&e.mesh);
    eprintln!("check: {r}");
    eprintln!("error: {:?}, left sharp {}", e.error, e.left_sharp);
    // the front face keeps the bevelled bore's ring as its own hole: no loop
    // of a face touches another (a point of the ring tied to the notch's
    // corner tore it into a wedge), and the face round the bore has a hole
    let touching = e.mesh.faces.iter().filter(|f| {
        let mut seen = std::collections::HashSet::new();
        f.loops.iter().flatten().any(|&v| !seen.insert(v))
    }).count();
    let holed = e.mesh.faces.iter().filter(|f| f.loops.len() > 1).count();
    eprintln!("faces touching themselves {touching}, faces with a hole {holed}");
    assert_eq!(x, 0, "crossings");
    assert_eq!(open, 0, "open edges");
    assert_eq!(touching, 0, "a face touches itself");
    assert!(holed >= 1, "the bore's ring is no longer a hole in the front face");
}

/// Romain's scene of 4 déc. 18 h 32: the notch moved down to the part's
/// rounded bottom, its floor's edge along the outside rounded (4 edges,
/// 0.173, one segment). Its corner cuts across a small facet with two
/// edges shorter than the strip's mitres there (0.10 and 0.06): their rows
/// folded over and left slivers. The strip must turn in one clean mitre:
/// no new edge under a tenth of the width.
#[test]
fn notch_floor_mitred() {
    let sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore3-4dec.fpoly")).unwrap()).unwrap();
    let mut before = sc.clone();
    let bm = before.objects.iter_mut().find(|o| o.id == 9).unwrap().bevels.pop().unwrap();
    let ev = before.evaluate();
    let m = &ev[&9].mesh;
    let got = poly_app::scene::edges_of_pairs(m, &bm.edges);
    let t = m.topo();
    eprintln!("asks {} pairs, {} edges", bm.edges.len(), got.len());
    for &(a, b) in &got {
        let (pa, pb) = (m.pos[a as usize], m.pos[b as usize]);
        let fs: Vec<String> = [t.half.get(&(a, b)), t.half.get(&(b, a))].iter().flatten().map(|c| { let f = c.face;
            let n = m.face_normal(f as usize);
            format!("face {} id {} ({} corners) n [{:.3} {:.3} {:.3}]", f, m.faces[f as usize].id, m.faces[f as usize].outer().len(), n.x, n.y, n.z)
        }).collect();
        eprintln!("edge {a}-{b} [{:.3} {:.3} {:.3}] -> [{:.3} {:.3} {:.3}] len {:.3}: {}", pa.x, pa.y, pa.z, pb.x, pb.y, pb.z, (pa - pb).length(), fs.join(" | "));
    }
    report("notch-before", m);
    let ev = sc.evaluate();
    let e = &ev[&9];
    report("notch", &e.mesh);
    eprintln!("check: {}; made {:?}, left sharp {}, error {:?}", forme_poly::check(&e.mesh), e.bevel_made, e.left_sharp, e.error);
    // the faces of the strip round the corner: angles of a clean mitre
    let corner = glam::DVec3::new(10.78, 5.95, -1.08);
    let mut worst = 180.0f64;
    let mut near = 0;
    for f in &e.mesh.faces {
        let l = f.outer();
        let p: Vec<glam::DVec3> = l.iter().map(|&v| e.mesh.pos[v as usize]).collect();
        if !p.iter().any(|q| (*q - corner).length() < 0.15) {
            continue;
        }
        near += 1;
        for k in 0..p.len() {
            let (a, b) = (p[(k + p.len() - 1) % p.len()] - p[k], p[(k + 1) % p.len()] - p[k]);
            if a.length() > 0.01 * bm.opt.width && b.length() > 0.01 * bm.opt.width {
                worst = worst.min(a.angle_between(b).to_degrees());
            }
        }
    }
    eprintln!("corner: {near} faces, sharpest angle {worst:.1}°");
    assert!(e.error.is_none() && e.left_sharp == 0);
    assert_eq!(e.bevel_made.map(|w| w.1), Some(false), "clamped");
    assert!(worst > 45.0, "a sliver at the corner ({worst:.1}°)");
}

/// Romain, 5 déc. 6 h: a face of a bevel picked shows that bevel's
/// controls; a boolean's tool picked shows that boolean, the bevels on its
/// seam and its own; a bevel taken away no longer shows. 9 h 41: a face the
/// Sub cylinder's own bevel brought into the part (a shared bevel) shows
/// the cylinder's bevel.
#[test]
fn popup_finds_the_bevel_and_the_boolean() {
    use poly_app::state::{AppState, Mode};
    let sc: Scene = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bore3-4dec.fpoly")).unwrap()).unwrap();
    let mut st = AppState::new(sc);
    st.refresh();
    let e = st.evals.get(&9).unwrap().clone();
    for k in 0..3 {
        let f = e.bevel_of.iter().find(|(_, &b)| b == k).map(|(f, _)| *f);
        let Some(f) = f else { continue };
        st.active = Some(9);
        st.mode = Mode::Face;
        st.sel_faces = vec![f];
        let (b, ks) = poly_app::ui::popup_subject(&st).expect("a bevel face gives its bevel");
        assert_eq!((b, ks), (None, vec![(9, k)]));
    }
    // the cylinder (11) cuts with its own bevel: those faces in the part
    let shared: Vec<u32> = e.shared_bevel.iter().filter(|(_, s)| **s == (11, 0)).map(|(f, _)| *f).collect();
    println!("{} faces of the cylinder's bevel in the part", shared.len());
    assert!(!shared.is_empty(), "the Sub's own bevel shows in the part");
    st.sel_faces = vec![shared[0]];
    let (b, ks) = poly_app::ui::popup_subject(&st).expect("a shared bevel face");
    assert_eq!((b, ks), (None, vec![(11, 0)]));
    st.mode = Mode::Object;
    st.sel_faces.clear();
    st.sel_objs = vec![11];
    let (b, ks) = poly_app::ui::popup_subject(&st).expect("a tool gives its boolean");
    assert_eq!(b, Some((9, 0)));
    assert!(ks.contains(&(11, 0)), "and its own bevel");
    st.sel_objs = vec![12];
    let (b, _) = poly_app::ui::popup_subject(&st).expect("a tool gives its boolean");
    assert_eq!(b, Some((9, 1)));
    // the last bevel taken away: its faces no longer name it
    st.scene.get_mut(9).unwrap().bevels.pop();
    st.changed();
    st.refresh();
    st.mode = Mode::Face;
    st.active = Some(9);
    st.sel_faces = st.evals[&9].bevel_of.keys().copied().collect();
    let (_, ks) = poly_app::ui::popup_subject(&st).unwrap();
    assert!(ks.iter().all(|&(o, k)| o == 9 && k < 2));
}
