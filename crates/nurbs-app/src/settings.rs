//! User preferences, saved in Documents/Forme NURBS/settings.json.

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    /// Light theme.
    pub light: bool,
    /// Ground grid.
    pub grid: bool,
    /// World origin on the grid.
    pub origin: bool,
    /// Moves and sizes snap to `step` mm.
    pub snap: bool,
    pub step: f64,
    /// Creation, sketches and moves snap to the part's points of interest
    /// (corners, middles, centres) and line up with them.
    pub points: bool,
    /// Scene list in the inspector.
    pub show_tree: bool,
    /// The help box at the bottom right, open (else folded to its button).
    pub help: bool,
    /// The Sub Outliner (the clicked element's operations): a fixed
    /// container in the left panel, else a floating column beside it.
    pub sub_fixed: bool,
    /// tab_anim: the change of tab animated (colours fading, the pill
    /// sliding, the new tools coming in).
    pub tab_anim: bool,
    /// iPad: Shift / Ctrl on the right, the tool dock on the left and the
    /// scene list on the right (left-handed: the Pencil in the left hand).
    pub left_handed: bool,
    /// iPad: a finger tap never picks (the fingers only move the view, the
    /// Pencil does the work; a double tap still frames).
    pub pencil_only: bool,
    /// iPad: a finger held still this long (seconds) in the view is the
    /// right button (the marking menu).
    pub hold_time: f64,
    /// The Studio interface (Romain 22 nov.: the mock-up D3 as a theme
    /// that changes the whole UI and UX): soft greys, a soft blue accent
    /// (green in the SDF tab, named Soft), the scene on the left, an
    /// inspector on the right, the tools in a dock at the bottom
    /// (`ui::studio`). Else the classic layout (`ui::tablet` on the iPad).
    pub studio: bool,
    /// The SDF objects' mesh, 0 to 3 (Romain 22 nov., 18 h 50: "Pour la
    /// résolution met un slider avec 4 niveau"): Draft, Medium (as
    /// before), Fine, Ultra (`sdf::RES_LEVELS`).
    pub sdf_res: u8,
    /// Frame times shown over the view (Romain 22 nov., 18 h 50: "en NURBS
    /// c'est lent quand on déplace les éléments", on his iPad Pro of 2017).
    pub show_perf: bool,
    /// What the file was written by: 0 before 22 nov. (no field), 1 since
    /// the Studio interface is the iPad's own (Romain 22 nov., 12 h 04:
    /// "implémenter ce thème sur la version iPad"). An older file is
    /// brought up once (`upgrade`), so a choice made after it is kept.
    #[serde(default)]
    pub version: u32,
    /// The navigation island in the view (`nav.rs`: the axis ball, Zoom,
    /// Pan, Frame; the tip of a pen alone turns, moves and zooms the view).
    /// Off by default on the PC (Romain, 22 nov.: the pen navigation was
    /// asked for the iPad), on with a touch screen.
    pub nav: bool,
    /// The Mirror bar under the top bar (its icon there opens it; Romain
    /// 23 nov., 14 h 15: "il faut mettre le mirror de façon beaucoup plus
    /// clair").
    pub mirror_bar: bool,
    /// The plane of symmetry drawn in the view while the Mirror is on (not
    /// only while it is selected).
    pub mirror_plane: bool,
    /// The rectangle in Vertex, Edge and Face modes also takes what is
    /// behind (backface culling off; Romain 23 nov., 14 h 51), else only
    /// what the eye sees (his 21 nov. ask).
    pub select_through: bool,
    /// The interface's size, 1 as it comes (Romain 23 nov., 17 h 59: "un
    /// slider pour scale l'UI"), from 0.7 to 1.6.
    pub ui_scale: f32,
    /// The move gizmo along the picked components' normal (Maya's Axis
    /// Orientation: Normal; Romain 23 nov., 22 h 05: "un transformTool comme
    /// dans Maya qui déplace une sélection par rapport à ces normal"), else
    /// along the world's axes.
    #[serde(default)]
    pub move_normal: bool,
    /// History off (Maya's construction history off; Romain 23 nov.,
    /// 22 h 05: "mettre une option de history en OFF"): each operation,
    /// once made, folded into its shape (Delete History on it), so a long
    /// scene stays short to build.
    #[serde(default)]
    pub history_off: bool,
    /// The Scale tool's Legacy option (Romain 24 nov., 13 h 09: "ça scale en
    /// essayant de maintenir les formes, comme avant mais en fonctionnel (du
    /// coup un fillet ne va pas se modifier)"): a whole Object scaled puts
    /// the scale into each of its features (a box its sizes, a cylinder its
    /// radius and height; fillets, insets and walls keep their size), never
    /// a scale step as a mesh's.
    #[serde(default)]
    pub scale_legacy: bool,
    /// The part built again live while whole shapes are dragged (Romain 20
    /// nov. on the PC: "remets l'aperçu au déplacement… sans couper").
    /// Off, the shapes are drawn moved at once and the part is built again
    /// when they are let go: off by default on the iPad (29 nov.: "La
    /// version iPad rame beaucoup dès qu'on déplace un objet"; the pistol of
    /// 28 nov. took 1.7 s a build in Apple's simulator, more on his A10X).
    #[serde(default = "live_drag_default")]
    pub live_drag: bool,
    /// Each element of the interface tagged with what it belongs to:
    /// Common or one tab's own (`scope.rs`; Romain 5 Dec.: "Ça facilitera
    /// l'identification").
    #[serde(default)]
    pub show_scopes: bool,
    /// SDF objects raymarched (the old Forme SDF's raymarcher, Romain 7 Dec.
    /// "implémente juste ça") instead of drawn from their dual-contouring
    /// mesh; off by default (7 Dec.: "en option ON / OFF, ça avait l'air
    /// mieux avant"). The mesh stays for picking either way.
    #[serde(default)]
    pub sdf_raymarch: bool,
    /// The raymarch's resolution: 1 every pixel, 2 a pixel in 2 each way,
    /// 4 one in 4 (Romain 8 Dec., 11 h 19: "la correction par résolution
    /// seulement… 1:1 / 1:2 / 1:4"); scaled up onto the view.
    #[serde(default = "ray_scale_default")]
    pub sdf_ray_scale: u32,
}

fn ray_scale_default() -> u32 {
    2
}

fn live_drag_default() -> bool {
    !cfg!(target_os = "ios")
}

/// The settings' current version (see `Settings::version`).
pub const VERSION: u32 = 1;

impl Default for Settings {
    fn default() -> Self {
        Settings { light: false, grid: true, origin: true, snap: true, step: 1.0, points: true, show_tree: true, help: true, sub_fixed: false, tab_anim: true, left_handed: false, pencil_only: false, hold_time: 0.45, studio: cfg!(target_os = "ios"), sdf_res: 1, show_perf: false, version: VERSION, nav: cfg!(target_os = "ios"), mirror_bar: false, mirror_plane: true, select_through: true, ui_scale: 1.0, move_normal: false, history_off: cfg!(target_os = "ios"), scale_legacy: false, live_drag: live_drag_default(), show_scopes: false, sdf_raymarch: false, sdf_ray_scale: 2 }
    }
}

impl Settings {
    fn path() -> std::path::PathBuf {
        crate::files::documents_dir().join("settings.json")
    }
    pub fn load() -> Settings {
        std::fs::read_to_string(Self::path()).ok().and_then(|s| serde_json::from_str::<Settings>(&s).ok()).map(|s| s.upgrade(cfg!(target_os = "ios"))).unwrap_or_default()
    }
    /// A file written by an older version brought up to this one: on the
    /// iPad (`ipad`) the Studio interface turned on once.
    pub fn upgrade(mut self, ipad: bool) -> Settings {
        if self.version < 1 && ipad {
            self.studio = true;
        }
        self.version = self.version.max(VERSION);
        self
    }
    pub fn save(&self) {
        if let Ok(s) = serde_json::to_string_pretty(self) {
            let _ = std::fs::write(Self::path(), s);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn studio_made_the_ipads_once() {
        // a file from before (no version), Classic chosen or not
        let old: Settings = serde_json::from_str(r#"{ "light": true, "studio": false }"#).unwrap();
        assert_eq!(old.version, 0);
        let ipad = old.clone().upgrade(true);
        assert!(ipad.studio && ipad.light && ipad.version == VERSION);
        let pc = old.upgrade(false);
        assert!(!pc.studio && pc.version == VERSION);
        // Classic chosen again on the iPad after it: kept
        let again: Settings = serde_json::from_str(&serde_json::to_string(&Settings { studio: false, ..ipad }).unwrap()).unwrap();
        assert!(!again.upgrade(true).studio);
    }
}
