#![allow(deprecated)]
//! Forme NURBS, the app (Romain, 17 nov. 2026: "repars de zéro, sans une
//! ligne de SDF"). The part is OpenCascade's (crate nurbs-kernel, in its
//! own process): the app shows its mesh, picks its B-rep faces, and edits a
//! document of features. Same look as the first Forme NURBS.

pub mod align;
pub mod mirror;
pub mod array;
pub mod shell;
pub mod bools;
pub mod cable;
pub mod text;
pub mod measure;
pub mod library;
pub mod cage;
pub mod camera;
pub mod draw;
pub mod faces;
pub mod files;
pub mod forms;
pub mod groups;
pub mod objects;
pub mod icons;
pub mod knife;
pub mod history;
pub mod marking;
pub mod materials;
pub mod nav;
pub mod pen;
pub mod pick;
pub mod project;
pub mod reference;
pub mod remote;
pub mod render;
pub mod scan;
pub mod settings;
pub mod slot;
pub mod snap;
pub mod state;
pub mod surfaces;
pub mod theme;
pub mod touch;
pub mod ui;
pub mod view;
pub mod viewport;
pub mod widgets;
pub mod workspace;
pub mod meshes;
pub mod sculpt;
pub mod poly;
pub mod fpoly;
pub mod linked;
pub mod tab_anim;
pub mod sim;
pub mod sdf;
pub mod sdf_cage;
pub mod sdf_cyl;
pub mod sdf_draw;
pub mod sdf_multi;
pub mod sdf_profile;
pub mod sdf_pts;
pub mod sdf_rep;
pub mod common;
pub mod perf_log;
pub mod select;
pub mod scope;
pub mod gizmo;
pub mod images;
pub mod bevel_look;
pub mod modifiers;
pub mod export;

pub use state::AppState;

/// The app's name and version in the window title (Romain, 20 nov.: "le
/// nom de l'app est -alpha 0.5.0"; versions in the toolbar come later).
pub const APP_NAME: &str = "Forme";
pub const APP_VERSION: &str = "-alpha 0.5.0";

/// "Forme -alpha 0.5.0 — nurbs-zero · 3f2a1bc · 17/11/2026 05:30": the
/// app, then the branch, commit and commit date of the build (see
/// build.rs), to tell builds apart. Shown in the window title.
pub fn version_title() -> String {
    let parts: Vec<&str> = [env!("FORME_GIT_BRANCH"), env!("FORME_GIT_COMMIT"), env!("FORME_GIT_DATE")].into_iter().filter(|s| !s.is_empty()).collect();
    if parts.is_empty() {
        format!("{APP_NAME} {APP_VERSION}")
    } else {
        format!("{APP_NAME} {APP_VERSION} — {}", parts.join(" · "))
    }
}

/// The whole UI for one frame.
pub fn run(ctx: &egui::Context, st: &mut AppState) {
    // tab_anim: a new tab fades its colours in (before the theme is set)
    tab_anim::tick(ctx, st.workspace, st.settings.tab_anim);
    theme::set_studio(st.settings.studio);
    theme::set_theme(ctx, st.settings.light, st.workspace);
    // an .obj dropped on the window: the reference mesh to model on
    let dropped: Vec<std::path::PathBuf> = ctx.input(|i| i.raw.dropped_files.iter().map(|f| f.path().to_path_buf()).collect());
    if let Some(p) = dropped.iter().find(|p| p.extension().map(|e| e.eq_ignore_ascii_case("obj")).unwrap_or(false)) {
        st.import_reference(&p.to_string_lossy());
    }
    // a document dropped on the window is opened (one undo step, as from
    // the Documents dialog)
    if let Some(p) = dropped.iter().find(|p| p.extension().map(|e| e.eq_ignore_ascii_case(files::EXT)).unwrap_or(false)) {
        let name = files::name_of(p);
        match files::load(p) {
            Ok(d) => st.open(&name, d),
            Err(e) => st.toast(&format!("Cannot open {name}: {e}"), true),
        }
    }
    // an .obj chosen with the scene's Import scan button
    if let Some(p) = files::picked_scan() {
        st.import_reference(&p);
    }
    // pictures dropped on the window, or chosen with Import image: reference
    // images
    for p in dropped.iter().filter(|p| images::is_image(p)) {
        st.import_image(&p.to_string_lossy());
    }
    if let Some(p) = files::picked_image() {
        st.import_image(&p);
    }
    // the Poly tab is Forme Poly's editor on the document's objects; a
    // linked surface (or object) selected keeps the tab's tools of before,
    // which edit its Poly layer
    let linked = st.selection.len() == 1 && st.doc.feature(st.selection[0]).is_some_and(|f| linked::patch_of(f).is_some());
    if st.workspace == workspace::Workspace::Poly && !linked {
        // the common frame with Forme Poly's own parts in it
        fpoly::host::frame(ctx, st);
        if st.cam_anim.is_some() {
            ctx.request_repaint();
        }
        return;
    }
    fpoly::host::refresh_results(st);
    viewport::show(ctx, st);
    ui::show(ctx, st);
    touch::show_bar(ctx, st);
    // the camera on its way: the next frame soon
    if st.cam_anim.is_some() {
        ctx.request_repaint();
    }
}
