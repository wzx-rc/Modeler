//! Romain's BOOL_Simple.obj of 4 déc. (Maya): a cylinder and a group SUB
//! imported, SUB cutting the cylinder live.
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
    let base = st.active.unwrap();
    let e = &st.evals[&base];
    eprintln!("cut: {:?}, {} faces, {}", e.error, e.mesh.faces.len(), forme_poly::mesh::check(&e.mesh));
    if let Ok(p) = std::env::var("FORME_SAVE") {
        std::fs::write(p, serde_json::to_vec(&st.scene).unwrap()).unwrap();
    }
    assert!(e.error.is_none());
    assert!(forme_poly::mesh::check(&e.mesh).closed());
    assert!(e.mesh.volume() < groups.iter().find(|g| !g.0.starts_with("SUB")).unwrap().1.volume());
}
