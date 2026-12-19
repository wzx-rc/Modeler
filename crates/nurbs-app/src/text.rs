//! Text (the list of 18 Dec., what NURBS lacked): letters read from the
//! app's fonts (`nurbs_kernel::text`), made a solid by the kernel (their
//! faces extruded) and added to the part or carved into it as any shape.
//! The Text tool (the rail's TEXT card) places one by a click on a face or
//! the ground, lying on it, read from where the view is; its window sets
//! its string, font, letter height, depth and spacing.

use crate::library::Spot;
use crate::state::*;
use glam::{DMat3, DQuat, DVec3};
use nurbs_kernel::text::{layout, Text, TextFont};
use nurbs_kernel::{FeatureId, Op, Prim};

/// The next text's settings (the selected text's in its window).
#[derive(Clone, Debug)]
pub struct TextSettings {
    pub string: String,
    pub font: TextFont,
    /// The capitals' height (mm).
    pub size: f64,
    /// How far it stands out of (or sinks into) the face (mm).
    pub depth: f64,
}

impl Default for TextSettings {
    fn default() -> Self {
        TextSettings { string: "Forme".into(), font: TextFont::default(), size: 10.0, depth: 1.0 }
    }
}

/// How far a carved text starts above its face (mm), as a Carve's other
/// shapes start a little outside.
const PAST: f64 = 0.1;

/// The line box's height for capitals of `size` mm in `t`'s font.
pub fn box_height(t: &Text, size: f64) -> f64 {
    let share = layout(t).map(|l| l.cap_share()).unwrap_or(0.7);
    (size / share).max(0.05)
}

/// The capitals' height of a text whose line box is `z` mm high.
pub fn cap_height(t: &Text, z: f64) -> f64 {
    z * layout(t).map(|l| l.cap_share()).unwrap_or(0.7)
}

impl AppState {
    /// Arms the Text tool.
    pub fn arm_text(&mut self) {
        self.abort_gestures();
        self.tool = Tool::Text;
    }

    /// Where a text goes for the pointer at `p`: the spot under it (a
    /// hole's, boss's or flat face's centre catches it), its x the view's
    /// right laid on the face (so it reads from where the view is).
    pub fn text_spot(&self, p: [f32; 2]) -> Option<Spot> {
        let (_, right, up) = self.view().basis();
        let (right, up) = (right.as_dvec3(), up.as_dvec3());
        self.spot_at(p, |n: DVec3| {
            let x = right - n * right.dot(n);
            if x.length() > 0.2 {
                x.normalize()
            } else {
                // seen edge-on: the view's up turned a quarter
                let y = up - n * up.dot(n);
                y.cross(n).normalize_or(n.any_orthonormal_vector())
            }
        })
    }

    /// The frame (origin at its base's middle, rotation) of a text at
    /// `spot` that stands `depth` out of its face (a Carve: sunk `depth`
    /// into it, starting `PAST` above).
    fn text_frame(&self, spot: &Spot, op: Op, depth: f64) -> (DVec3, DQuat, f64) {
        let y = spot.n.normalize_or(DVec3::Y);
        let x = (spot.x - y * spot.x.dot(y)).normalize_or(y.any_orthonormal_vector());
        let z = x.cross(y);
        let rot = DQuat::from_mat3(&DMat3::from_cols(x, y, z)).normalize();
        match op {
            Op::Add => (spot.p, rot, depth),
            _ => (spot.p - y * depth, rot, depth + PAST),
        }
    }

    /// A click with the Text tool: a text placed there (Add, Sub or
    /// Intersect as the top bar says), selected, the tool back to Select.
    pub fn text_click(&mut self, p: [f32; 2]) -> Option<FeatureId> {
        let spot = self.text_spot(p)?;
        let set = self.text.clone();
        let op = self.mode;
        let (origin, rot, h) = self.text_frame(&spot, op, set.depth);
        let mut t = Text::new(if set.string.trim().is_empty() { "Text" } else { &set.string });
        t.font = set.font;
        let z = box_height(&t, set.size);
        let (mat, blend) = (self.material, self.blend_next);
        let mut id = 0;
        self.edit("New Text", |d| {
            let name = d.fresh_name("Text");
            id = d.add(op, Prim::Profile { x: z, y: h, z }, origin, rot);
            if let Some(f) = d.feature_mut(id) {
                f.name = name;
                f.material = mat;
                f.blend = blend;
                f.text = Some(t);
            }
            d.regen_curves();
        });
        self.selection = vec![id];
        self.group_sel = None;
        self.text_focus = Some(id);
        self.tool = Tool::Select;
        Some(id)
    }

    /// The selected text's settings changed: `edit` gets its text, its
    /// capitals' height and its depth (mm), and changes what it wants;
    /// its line box follows the height, its base stays on its face.
    pub fn set_text(&mut self, id: FeatureId, live: bool, edit: impl Fn(&mut Text, &mut f64, &mut f64)) {
        let Some(f) = self.doc.feature(id) else { return };
        let (Some(t0), Prim::Profile { y, z, .. }) = (f.text.clone(), f.prim) else { return };
        let carve = f.op != Op::Add;
        let mut t = t0.clone();
        let mut size = cap_height(&t0, z);
        let mut depth = if carve { y - PAST } else { y };
        edit(&mut t, &mut size, &mut depth);
        size = size.max(0.1);
        depth = depth.max(0.01);
        self.text.string = t.string.clone();
        self.text.font = t.font;
        self.text.size = size;
        self.text.depth = depth;
        let apply = move |d: &mut nurbs_kernel::Doc| {
            let Some(f) = d.feature_mut(id) else { return };
            let Prim::Profile { x, y: y0, .. } = f.prim else { return };
            let z = box_height(&t, size);
            let y = if carve { depth + PAST } else { depth };
            // a Carve keeps its top where it was (on its face, PAST above)
            if carve {
                let up = f.rot * DVec3::Y;
                f.origin += up * (y0 - y);
            }
            f.prim = Prim::Profile { x, y, z };
            f.text = Some(t.clone());
            d.regen_curves();
        };
        if live {
            if !self.is_live() {
                self.begin_live("Text");
            }
            self.live(apply);
        } else {
            self.edit("Text", apply);
        }
    }
}
