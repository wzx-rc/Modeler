//! Romain's BOOL_Simple.obj of 4 déc. (Maya): a cylinder and a group SUB
//! imported as two objects; a Sub made afterwards cuts the slots.
use poly_app::scene::Scene;
use poly_app::state::AppState;

#[test]
fn bool_simple_imported() {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/bool-simple-4dec.obj");
    let groups = poly_app::obj::parse(&std::fs::read_to_string(path).unwrap());
    for (n, m) in &groups {
        eprintln!("{n}: {}, volume {:.2}", forme_poly::mesh::check(m), m.volume());
        assert!(forme_poly::mesh::check(m).closed(), "{n}");
        assert!(m.volume() > 0.0, "{n}");
    }
    assert_eq!(groups.len(), 2);
    let mut st = AppState::new(Scene::default());
    st.import_obj(std::path::Path::new(path));
    st.refresh();
    // imported as they are: two objects, no boolean
    assert_eq!(st.scene.objects.len(), 2);
    assert!(st.scene.objects.iter().all(|o| o.bools.is_empty() && o.tool_of.is_none()));
    if let Ok(p) = std::env::var("FORME_SAVE") {
        std::fs::write(p, serde_json::to_vec(&st.scene).unwrap()).unwrap();
    }
    // the Sub made by hand afterwards cuts the four slots
    st.sel_objs = vec![st.scene.objects[1].id, st.scene.objects[0].id];
    st.boolean(forme_poly::Op::Sub);
    st.refresh();
    let base = st.active.unwrap();
    if let Ok(p) = std::env::var("FORME_SAVE_CUT") {
        std::fs::write(p, serde_json::to_vec(&st.scene).unwrap()).unwrap();
    }
    let e = &st.evals[&base];
    // Maya's floor strips come back as they went in: no fan of triangles
    let tris = e.mesh.faces.iter().filter(|f| f.loops.len() == 1 && f.loops[0].len() == 3).count();
    assert_eq!(tris, 0, "the boolean triangulated a face");
    eprintln!("cut: {:?}, {} faces, {}", e.error, e.mesh.faces.len(), forme_poly::mesh::check(&e.mesh));
    assert!(e.error.is_none());
    assert!(forme_poly::mesh::check(&e.mesh).closed());
    assert!(e.mesh.volume() < groups[1].1.volume());
}
