//! The material balls (Romain, 17 nov. 2026: six small balls, no names in
//! the way; a seventh, the mock-up D3's soft green, 22 nov., 9 h 55). A feature stores the index of its material. Each ball's colour,
//! specular and transparency can be changed (Romain, 20 nov., 15 h 42); the
//! document keeps what was changed (`Doc.looks`). A document may add balls of
//! its own after those (18 Dec.: a concept with a dozen colours), up to
//! `MAX` in all: a `Doc.looks` entry whose index is past the built-in balls is such a ball.

use nurbs_kernel::Doc;

pub struct Material {
    pub name: &'static str,
    /// sRGB 0..1.
    pub color: [f32; 3],
    pub metal: f32,
    pub rough: f32,
    /// The specular it comes with (0.5: the highlights as they were; past
    /// it glossier, with a clear coat).
    pub spec: f32,
    /// How much light it lets in under its surface, 0..1 (0: none): its
    /// shade lifted and tinted, its outline lit from inside (the mock-up
    /// D3's clay; Romain 22 nov., 10 h 32: "un effet de translucence").
    pub trans: f32,
}

pub const MATERIALS: [Material; 7] = [
    Material { name: "Grey clay", color: [0.50, 0.50, 0.49], metal: 0.0, rough: 0.55, spec: SPECULAR, trans: 0.0 },
    Material { name: "Green", color: [0.34, 0.39, 0.24], metal: 0.0, rough: 0.45, spec: SPECULAR, trans: 0.0 },
    Material { name: "Orange", color: [0.86, 0.42, 0.14], metal: 0.0, rough: 0.4, spec: SPECULAR, trans: 0.0 },
    Material { name: "Iron", color: [0.16, 0.17, 0.19], metal: 0.7, rough: 0.35, spec: SPECULAR, trans: 0.0 },
    Material { name: "Steel", color: [0.56, 0.57, 0.6], metal: 1.0, rough: 0.3, spec: SPECULAR, trans: 0.0 },
    Material { name: "Rubber", color: [0.08, 0.08, 0.09], metal: 0.0, rough: 0.8, spec: SPECULAR, trans: 0.0 },
    // the mock-up D3's clay (#93C9A4, lit #CDEBD5, in shade #5B9673): a
    // soft, glossy jade green that lets the light in
    Material { name: "Mint", color: [0.40, 0.57, 0.42], metal: 0.0, rough: 0.32, spec: 0.68, trans: 0.8 },
];

/// The most balls a document may have: the six and its own.
pub const MAX: usize = 24;

const fn paint(name: &'static str) -> Material {
    Material { name, color: [0.62, 0.62, 0.60], metal: 0.0, rough: 0.45, spec: SPECULAR, trans: 0.0 }
}

/// A document's own balls as they come when nothing says what they copy.
const OWN: [Material; MAX - 6] = [
    paint("Paint 7"),
    paint("Paint 8"),
    paint("Paint 9"),
    paint("Paint 10"),
    paint("Paint 11"),
    paint("Paint 12"),
    paint("Paint 13"),
    paint("Paint 14"),
    paint("Paint 15"),
    paint("Paint 16"),
    paint("Paint 17"),
    paint("Paint 18"),
    paint("Paint 19"),
    paint("Paint 20"),
    paint("Paint 21"),
    paint("Paint 22"),
    paint("Paint 23"),
    paint("Paint 24"),
];

pub fn get(i: u32) -> &'static Material {
    let i = i as usize;
    if i < MATERIALS.len() {
        &MATERIALS[i]
    } else {
        &OWN[(i - MATERIALS.len()).min(OWN.len() - 1)]
    }
}

/// Whether ball `i` is one of a document's own (not one of the six).
pub fn own(i: u32) -> bool {
    i as usize >= MATERIALS.len()
}

/// How many balls the document has: the six and its own.
pub fn count(doc: &Doc) -> usize {
    doc.looks.iter().map(|x| x.material as usize + 1).max().unwrap_or(0).clamp(MATERIALS.len(), MAX)
}

/// The specular a ball comes with (the highlights as they were).
pub const SPECULAR: f32 = 0.5;

/// A material as it is drawn: the ball's settings with the document's
/// changes.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Look {
    /// sRGB 0..1.
    pub color: [f32; 3],
    pub metal: f32,
    pub rough: f32,
    /// 0..1, 0.5 as the ball comes.
    pub specular: f32,
    /// 0 opaque .. 1 clear.
    pub transparency: f32,
    /// The ball's translucency (`Material::trans`).
    pub translucency: f32,
}

impl Look {
    pub fn opacity(&self) -> f32 {
        1.0 - self.transparency
    }
}

impl Material {
    /// The ball as it comes.
    pub fn look(&self) -> Look {
        Look { color: self.color, metal: self.metal, rough: self.rough, specular: self.spec, transparency: 0.0, translucency: self.trans }
    }
}

/// Material `i` as the document has it.
pub fn look(doc: &Doc, i: u32) -> Look {
    let x = doc.looks.iter().find(|x| x.material == i);
    let mut l = get(i).look();
    if let Some(x) = x {
        // one of the document's own: the metal and roughness of the ball
        // it was copied from
        if let Some(k) = x.like.filter(|_| own(i)) {
            let b = get(k.min(MATERIALS.len() as u32 - 1));
            l.metal = b.metal;
            l.rough = b.rough;
        }
        l.color = x.color;
        l.specular = x.specular;
        l.transparency = x.transparency;
    }
    l
}

/// Whether material `i` differs from how it comes (one of the document's
/// own comes as it is).
pub fn changed(doc: &Doc, i: u32) -> bool {
    !own(i) && look(doc, i) != get(i).look()
}

/// Sets material `i`'s look in the document (the entry goes when it is as
/// the ball comes; one of the document's own keeps its entry, which is
/// what makes it a ball).
pub fn set_look(doc: &mut Doc, i: u32, color: [f32; 3], specular: f32, transparency: f32) {
    let like = doc.looks.iter().find(|x| x.material == i).and_then(|x| x.like);
    doc.looks.retain(|x| x.material != i);
    let base = get(i).look();
    let same = color.iter().zip(base.color.iter()).all(|(a, b)| (a - b).abs() < 1e-4) && (specular - base.specular).abs() < 1e-4 && transparency.abs() < 1e-4;
    if !same || own(i) {
        doc.looks.push(nurbs_kernel::MaterialLook { material: i, color, specular, transparency, like });
        doc.looks.sort_by_key(|x| x.material);
    }
}

/// A new ball of the document's own, a copy of ball `from`. None when the
/// document has `MAX` already.
pub fn add(doc: &mut Doc, from: u32) -> Option<u32> {
    let i = count(doc);
    if i >= MAX {
        return None;
    }
    let l = look(doc, from);
    // the ball whose metal and roughness it keeps
    let like = if own(from) { doc.looks.iter().find(|x| x.material == from).and_then(|x| x.like) } else { Some(from) };
    doc.looks.push(nurbs_kernel::MaterialLook { material: i as u32, color: l.color, specular: l.specular, transparency: l.transparency, like });
    doc.looks.sort_by_key(|x| x.material);
    Some(i as u32)
}

/// Takes away the document's last own ball; what had it goes back to the
/// first ball. False when it has none.
pub fn remove_last(doc: &mut Doc) -> bool {
    let n = count(doc);
    if n <= MATERIALS.len() {
        return false;
    }
    let i = n as u32 - 1;
    doc.looks.retain(|x| x.material != i);
    doc.paint.retain(|p| p.material != i);
    for f in &mut doc.features {
        if f.material == i {
            f.material = 0;
        }
    }
    true
}

use crate::state::AppState;

impl AppState {
    /// Material `i` as the document has it.
    pub fn look(&self, i: u32) -> Look {
        look(&self.doc, i)
    }

    /// Changes a ball's look. The document changes but the kernel is not
    /// asked (it does not use it), so the part is not built again; the
    /// faces take it at the next frame. One undo step when the gesture
    /// ends (`end_look`).
    pub fn edit_look(&mut self, i: u32, label: &str, f: impl FnOnce(&mut Look)) {
        let old = self.look(i);
        let mut l = old;
        f(&mut l);
        l.specular = l.specular.clamp(0.0, 1.0);
        l.transparency = l.transparency.clamp(0.0, 1.0);
        if l == old {
            return;
        }
        if self.look_live.is_none() {
            self.look_live = Some((label.to_string(), self.doc.clone(), self.sel_state()));
        }
        set_look(&mut self.doc, i, l.color, l.specular, l.transparency);
        self.looks_rev += 1;
    }

    /// The look's gesture ended: one undo step if it changed anything.
    pub fn end_look(&mut self) {
        if let Some((label, before, sel)) = self.look_live.take() {
            if before != self.doc {
                self.push_undo(&label, before, sel);
                self.record("edit", &label);
            }
        }
    }

    /// A new ball, a copy of ball `from` (one undo step). It becomes the
    /// new shapes' material.
    pub fn add_material(&mut self, from: u32) -> Option<u32> {
        self.end_look();
        let before = self.doc.clone();
        let sel = self.sel_state();
        let Some(i) = add(&mut self.doc, from) else {
            self.toast(&format!("A document holds {MAX} materials at most"), true);
            return None;
        };
        self.looks_rev += 1;
        self.material = i;
        self.push_undo("New material", before, sel);
        self.record("edit", "New material");
        self.toast(&format!("{}: a copy of {}. Click it to give it, set its colour below", get(i).name, get(from).name), false);
        Some(i)
    }

    /// Takes the document's last own ball away (one undo step).
    pub fn remove_last_material(&mut self) {
        self.end_look();
        let before = self.doc.clone();
        let sel = self.sel_state();
        let n = count(&self.doc) as u32;
        if !remove_last(&mut self.doc) {
            return;
        }
        self.looks_rev += 1;
        if self.material >= n - 1 {
            self.material = 0;
        }
        self.push_undo("Remove material", before, sel);
        self.record("edit", "Remove material");
        self.toast(&format!("{} removed", get(n - 1).name), false);
    }

    /// Material `i` back as it comes (one undo step).
    pub fn reset_look(&mut self, i: u32) {
        self.end_look();
        let base = get(i).look();
        self.edit_look(i, "Material reset", |l| *l = base);
        self.end_look();
    }
}
