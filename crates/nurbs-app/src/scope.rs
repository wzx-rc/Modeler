//! What each element of the interface belongs to (Romain 5 Dec.: "Chaque
//! élément de l'app doit être marqué comme commun ou propre à une
//! section"): Common (the app's frame, the same in every tab) or one tab's
//! own (Forme, Sculpt, Poly, SDF). A tab only adds its own elements to the
//! common frame; it never brings a frame of its own.
//!
//! `ELEMENTS` is the list (CLAUDE.md, "Interface scopes", says the same).
//! Each element drawn calls `mark` with its rectangle; Settings › Display ›
//! "Show interface scopes" draws a tag on each (`paint`).

use crate::workspace::Workspace;
use egui::{pos2, vec2, Color32, Id, Rect, Stroke, StrokeKind};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scope {
    /// The app's frame: the same element, the same code, in every tab.
    Common,
    /// One tab's own element.
    Tab(Workspace),
}

impl Scope {
    pub fn label(self) -> &'static str {
        match self {
            Scope::Common => "COMMON",
            Scope::Tab(Workspace::Forme) => "FORME",
            Scope::Tab(Workspace::Sculpt) => "SCULPT",
            Scope::Tab(Workspace::Poly) => "POLY",
            Scope::Tab(Workspace::Sdf) => "SDF",
        }
    }

    pub fn color(self) -> Color32 {
        match self {
            Scope::Common => Color32::from_gray(0xB8),
            Scope::Tab(w) => w.swatch(),
        }
    }

    /// Shown in that tab.
    pub fn shown_in(self, w: Workspace) -> bool {
        match self {
            Scope::Common => true,
            Scope::Tab(t) => t == w,
        }
    }
}

pub const FORME: Scope = Scope::Tab(Workspace::Forme);
pub const SCULPT: Scope = Scope::Tab(Workspace::Sculpt);
pub const POLY: Scope = Scope::Tab(Workspace::Poly);
pub const SDF: Scope = Scope::Tab(Workspace::Sdf);

/// One element of the interface: its name (as `mark` gives it), its scope,
/// what it is.
pub struct Element {
    pub name: &'static str,
    pub scope: Scope,
    pub what: &'static str,
}

const fn el(name: &'static str, scope: Scope, what: &'static str) -> Element {
    Element { name, scope, what }
}

/// Every element of the interface and what it belongs to.
pub const ELEMENTS: &[Element] = &[
    // the frame
    el("Tabs", Scope::Common, "Forme, Sculpt, Poly, SDF (F1 to F4, Ctrl + Tab)"),
    el("Document", Scope::Common, "the document's name (Open, New, Save), Undo, Redo"),
    el("Component modes", Scope::Common, "Object, Vertex, Edge, Face (1 2 3 4, ², F8 to F11; Ctrl: convert)"),
    el("Q W E R", Scope::Common, "Select, Move, Rotate, Scale; right click or hold: Transform values"),
    el("T Y", FORME, "Transform along normals, Universal gizmo"),
    el("Tool", Scope::Common, "the tool's name in the top bar"),
    el("Snap · Grid · Isolate", Scope::Common, "snapping, the ground grid, Isolate (Ctrl + I)"),
    el("Mirror", FORME, "the scene's Mirror and its bar"),
    el("Views", Scope::Common, "3D, Front, Right, Top, Frame, X-ray (Alt + X), Settings"),
    el("Quads · Remesh · Library", FORME, "the part's quad views, the Library of samples"),
    el("Rail", Scope::Common, "the tools' column on the right and its SELECTION card"),
    el("Navigation", Scope::Common, "the view sphere: the six views, Zoom, Pan, Frame"),
    el("Materials", Scope::Common, "the six balls, colour, specular, transparency"),
    el("History", Scope::Common, "the scene's undo steps (Ctrl + Z), scrubbed"),
    el("Help", Scope::Common, "the help box: its lines are the tab's own"),
    el("Outliner", Scope::Common, "the document's elements, groups, Objects, Sub Outliner"),
    el("Selection bar", Scope::Common, "Frame, Delete, Duplicate, Group by the selection"),
    el("Group bar", Scope::Common, "a group's name, Closed / Open, Ungroup"),
    el("Operation window", Scope::Common, "the docked strip under the top bar; its cards are the tab's own"),
    el("Align", Scope::Common, "Align (Alt + A)"),
    el("Transform values", Scope::Common, "the values of W, E, R"),
    el("Toast", Scope::Common, "the messages at the bottom"),
    el("Files · Settings", Scope::Common, "the Documents and Settings windows"),
    // Forme's own
    el("Forme controls", FORME, "ADD · SUB · INTERSECT, FILLET / CHAMFER"),
    el("Forme tools", FORME, "the rail's shapes, Sketch, Curves, Surface, Slot, Forms, Cable, Inset, Extrude, Fillet, Knife, Point"),
    el("Forme cards", FORME, "fillet, face, vertex, step, shape, curve cards in the operation window"),
    el("Scan", FORME, "the reference scan's deviation legend and tools"),
    // Sculpt's own
    el("Sculpt controls", SCULPT, "SIZE, STRENGTH, MIRROR"),
    el("Sculpt tools", SCULPT, "the brushes, new clay"),
    // Poly's own
    el("Poly tools", POLY, "Create, Booleans, Bevel, Inset, Extrude, Multi-Cut, Connect, Bridge, Merge, Fill Hole, Slide, Solidify, Circularize, Array, Mirror"),
    el("Poly symmetry", POLY, "the live symmetry: Off, X, Y, Z, World / Object (the centre island)"),
    el("Poly modifiers", POLY, "an object's booleans and bevels, live (the operation window)"),
    el("Poly edges", POLY, "Hard, Seams, Grow, Shrink (the operation window, Edge mode)"),
    el("Poly Array editor", POLY, "the open Array's attributes, a window beside it (Plasticity's), with its grips in the view"),
    el("Poly operation", POLY, "the last operation's settings: Extrude, Inset, Connect, Bridge, Merge, Slide, Solidify, Circularize, Array (the operation window)"),
    el("Poly marking menu", POLY, "the right button's menu on the Poly objects"),
    el("Poly status", POLY, "objects, faces, evaluation time"),
    el("Linked surface", POLY, "a linked surface's Poly layer tools (SMOOTH, Extrude, Inset, Edge loop, Bevel, Cut)"),
    // SDF's own
    el("SDF controls", SDF, "ADD · CARVE · INTERSECT, BLEND, RAYMARCH (its resolution in a pop-up under it)"),
    el("SDF tools", SDF, "the six shapes (Polyhedron H), PROFILE (L), the SDF object's card"),
    el("SDF profile", SDF, "the Profile drawn (L): its plane, points, fillets, closing; then its points in Vertex mode"),
    el("SDF shapes picked", SDF, "several shapes of one SDF object (Shift / Ctrl + click, the rectangle): their card"),
];

pub fn of(name: &str) -> Scope {
    ELEMENTS.iter().find(|e| e.name == name).map(|e| e.scope).unwrap_or(Scope::Common)
}

/// This frame's marked rectangles.
fn key() -> Id {
    Id::new("scope-marks")
}

/// An element drawn this frame, at `r` (its scope from `ELEMENTS`).
pub fn mark(ctx: &egui::Context, r: Rect, name: &'static str) {
    ctx.data_mut(|d| d.get_temp_mut_or_default::<Vec<(Rect, &'static str)>>(key()).push((r, name)));
}

/// The tags over the elements marked this frame (when `on`), then the list
/// emptied for the next frame.
pub fn paint(ctx: &egui::Context, on: bool) {
    let marks: Vec<(Rect, &'static str)> = ctx.data_mut(|d| std::mem::take(d.get_temp_mut_or_default::<Vec<(Rect, &'static str)>>(key())));
    if !on {
        return;
    }
    let p = ctx.layer_painter(egui::LayerId::new(egui::Order::Tooltip, Id::new("scope-tags")));
    let screen = ctx.content_rect();
    let mut placed: Vec<Rect> = Vec::new();
    for (r, name) in marks {
        let s = of(name);
        let c = s.color();
        p.rect_stroke(r.expand(1.0), 6.0, Stroke::new(1.2, c.gamma_multiply(0.85)), StrokeKind::Outside);
        let g = p.layout_no_wrap(format!("{} · {name}", s.label()), egui::FontId::proportional(10.0), Color32::from_gray(0x14));
        let tag = place_tag(r, g.size() + vec2(8.0, 4.0), screen, &placed);
        placed.push(tag);
        p.rect_filled(tag, 4.0, c);
        p.galley(tag.min + vec2(4.0, 2.0), g, Color32::from_gray(0x14));
    }
}

/// Where an element's tag goes: above its top left, else above its top
/// right, inside its top left, under its bottom left; the first that
/// overlaps no tag placed before and stays on screen; else the first moved
/// right past the tags it meets.
fn place_tag(r: Rect, size: egui::Vec2, screen: Rect, placed: &[Rect]) -> Rect {
    let tries = [
        pos2(r.min.x, r.min.y - 2.0 - size.y),
        pos2(r.max.x - size.x, r.min.y - 2.0 - size.y),
        pos2(r.min.x + 2.0, r.min.y + 2.0),
        pos2(r.min.x, r.max.y + 2.0),
    ];
    let fits = |t: Rect| screen.contains_rect(t) && placed.iter().all(|q| !q.intersects(t));
    for at in tries {
        let t = Rect::from_min_size(at, size);
        if fits(t) {
            return t;
        }
    }
    let mut t = Rect::from_min_size(tries[0].max(screen.min), size);
    for _ in 0..32 {
        match placed.iter().find(|q| q.intersects(t)) {
            Some(q) => t = t.translate(vec2(q.max.x + 2.0 - t.min.x, 0.0)),
            None => break,
        }
    }
    t
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_element_named_once() {
        for (i, a) in ELEMENTS.iter().enumerate() {
            assert!(ELEMENTS.iter().skip(i + 1).all(|b| b.name != a.name), "{} twice", a.name);
        }
    }
}
