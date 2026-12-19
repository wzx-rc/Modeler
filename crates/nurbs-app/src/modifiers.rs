//! An Object's modifier stack (Romain 19 Dec., 10 h 55: "un vrai modifier
//! qui affecte tout en permanence, différent d'un history modifier"): its
//! modifiers act on its whole result after its history, so a shape or an
//! operation made later takes them too. The first one is the Bevel: every
//! hard edge rounded, made by the kernel (`build::modified`) or drawn only
//! (`bevel_look`).

use crate::state::AppState;
use nurbs_kernel::{FeatureId, Modifier};

impl AppState {
    /// The Object a card's shapes are all in (None when they are in several).
    pub fn object_of_shapes(&self, ids: &[FeatureId]) -> Option<FeatureId> {
        let mut obs = ids.iter().map(|id| self.doc.object_of(self.element_of(*id)));
        let first = obs.next()??;
        obs.all(|o| o == Some(first)).then_some(first)
    }

    /// A Bevel modifier added to the Object (its last radius used, 0.5 mm at
    /// first; made by the kernel). One undo step.
    pub fn add_bevel_modifier(&mut self, ob: FeatureId) {
        let size = if self.bevel_mod_size > 0.0 { self.bevel_mod_size } else { 0.5 };
        let name = self.doc.object(ob).map(|o| o.name.clone()).unwrap_or_default();
        self.edit("Bevel modifier", |d| {
            if let Some(o) = d.object_mut(ob) {
                o.mods.push(Modifier::bevel(size));
            }
        });
        self.toast(&format!("Bevel modifier on {name}: every hard edge rounded"), false);
    }

    /// One change of a modifier (its switch, its kind, its look): one undo step.
    pub fn set_modifier(&mut self, ob: FeatureId, i: usize, label: &str, f: impl FnOnce(&mut Modifier)) {
        self.edit(label, |d| {
            if let Some(m) = d.object_mut(ob).and_then(|o| o.mods.get_mut(i)) {
                f(m);
            }
        });
    }

    /// A slider's change of a modifier: one undo step per gesture.
    pub fn live_modifier(&mut self, ob: FeatureId, i: usize, label: &str, started: bool, f: impl FnOnce(&mut Modifier)) {
        if started {
            self.end_live();
            self.begin_live(label);
        } else if !self.is_live() {
            self.begin_live(label);
        }
        self.live(|d| {
            if let Some(m) = d.object_mut(ob).and_then(|o| o.mods.get_mut(i)) {
                f(m);
            }
        });
    }

    pub fn remove_modifier(&mut self, ob: FeatureId, i: usize) {
        self.edit("Remove modifier", |d| {
            if let Some(o) = d.object_mut(ob) {
                if i < o.mods.len() {
                    o.mods.remove(i);
                }
            }
        });
    }

    /// Every Object's Bevel modifiers on or off at once (the top bar's
    /// switch): on when any is off. One undo step.
    pub fn toggle_bevel_modifiers(&mut self) {
        let any_off = self.doc.objects.iter().flat_map(|o| &o.mods).any(|m| !m.on);
        let n = self.doc.objects.iter().flat_map(|o| &o.mods).count();
        if n == 0 {
            self.toast("No Bevel modifier yet: add one from an Object's card", false);
            return;
        }
        self.edit(if any_off { "Modifiers on" } else { "Modifiers off" }, |d| {
            for m in d.objects.iter_mut().flat_map(|o| o.mods.iter_mut()) {
                m.on = any_off;
            }
        });
        self.toast(&format!("Bevel modifiers {}", if any_off { "on" } else { "off" }), false);
    }

    /// The size the kernel made a modifier at, when smaller than asked.
    pub fn modifier_made(&self, ob: FeatureId) -> Option<f64> {
        self.model.as_ref()?.limits.iter().find(|l| l.0 == ob).map(|l| l.1)
    }
}
