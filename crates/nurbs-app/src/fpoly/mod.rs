//! Forme Poly: the polygon modeller (Romain, 3 Dec. 2026: "un lanceur
//! indépendant… je suis que dans la version forme / poly"). Its engine is
//! `forme-poly` (n-gons with holes, Manifold's booleans kept live by face ids,
//! bevels); its look is Forme's renderer, theme and widgets. It lives here so
//! the main app's Poly tab runs it (5 Dec. 2026: "mettre à jour toutes les
//! nouvelles features dev dans Forme Poly dans l'app principale"); the crate
//! `poly-app` keeps the standalone launcher on top of it.

#![allow(deprecated)]

pub mod arrays;
pub mod draw;
pub mod host;
pub mod journal;
pub mod obj;
pub mod pick;
pub mod samples;
pub use forme_poly::scene;
pub mod select;
pub mod state;
pub mod sym;
pub mod ui;

pub use state::AppState;

pub const APP_NAME: &str = "Forme Poly";
pub const APP_VERSION: &str = "-alpha 0.1.0";

/// "Forme Poly -alpha 0.1.0 — branch · commit · date".
pub fn version_title() -> String {
    let (b, c, d) = (env!("FORME_GIT_BRANCH"), env!("FORME_GIT_COMMIT"), env!("FORME_GIT_DATE"));
    if c.is_empty() {
        format!("{APP_NAME} {APP_VERSION}")
    } else {
        format!("{APP_NAME} {APP_VERSION} — {b} · {c} · {d}")
    }
}

/// One frame of the interface.
pub fn run(ctx: &egui::Context, st: &mut AppState) {
    crate::theme::set_theme(ctx, st.light, crate::workspace::Workspace::Poly);
    ui::run(ctx, st);
}

/// Where the scene is kept: Documents/Forme Poly.
pub fn documents_dir() -> std::path::PathBuf {
    let d = match std::env::var("FORME_POLY_DOCS") {
        Ok(d) => std::path::PathBuf::from(d),
        Err(_) => std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")).map(|h| std::path::PathBuf::from(h).join("Documents").join("Forme Poly")).unwrap_or_else(|_| std::path::PathBuf::from("forme-poly-docs")),
    };
    let _ = std::fs::create_dir_all(&d);
    d
}

pub fn save_scene(sc: &scene::Scene) -> std::io::Result<()> {
    let path = documents_dir().join("session.fpoly");
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, serde_json::to_vec(sc).map_err(std::io::Error::other)?)?;
    std::fs::rename(tmp, path)
}

pub fn load_scene() -> Option<scene::Scene> {
    let data = std::fs::read(documents_dir().join("session.fpoly")).ok()?;
    serde_json::from_slice(&data).ok()
}
