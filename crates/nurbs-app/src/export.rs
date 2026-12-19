//! STEP export (19 Dec., the list of what the Forme tab lacked): the part
//! as exact B-rep in a .step file (AP214, millimetres) that other CAD
//! programs open, each Object a named product with its material's colour.
//! The kernel process builds the document fine and writes the file
//! (`nurbs_kernel::build::build_export`); the model it sends back says how
//! it went (`Model.exported`).

use crate::state::AppState;
use nurbs_kernel::proto::Export;

impl AppState {
    /// Where the STEP export of this document goes: Documents/Forme
    /// NURBS/<name>.step.
    pub fn step_path(&self) -> std::path::PathBuf {
        crate::files::documents_dir().join(format!("{}.step", crate::files::sanitize(&self.doc_name)))
    }

    /// The whole document (not only what Isolate shows) written to a STEP
    /// file; the toast says when it is written.
    pub fn export_step(&mut self) {
        let path = self.step_path();
        if let Some(dir) = path.parent() {
            let _ = std::fs::create_dir_all(dir);
        }
        let doc = self.doc.for_kernel();
        if !doc.features.iter().any(|f| f.is_solid() && !f.is_path()) {
            self.toast("Nothing to export: the scene has no part", true);
            return;
        }
        let colour = |m: u32| {
            let c = crate::materials::look(&self.doc, m).color;
            [c[0] as f64, c[1] as f64, c[2] as f64]
        };
        let mut colours: Vec<(u32, [f64; 3])> = self
            .doc
            .objects
            .iter()
            .filter_map(|o| {
                let first = o.members.iter().filter_map(|id| self.doc.feature(*id)).find(|f| f.is_solid() && f.op == nurbs_kernel::Op::Add)?;
                Some((o.id, colour(first.material)))
            })
            .collect();
        // no Object: the part takes its first shape's colour
        if colours.is_empty() {
            if let Some(f) = self.doc.features.iter().find(|f| f.is_solid() && f.op == nurbs_kernel::Op::Add) {
                colours.push((0, colour(f.material)));
            }
        }
        let export = Export { path: path.to_string_lossy().into_owned(), name: self.doc_name.clone(), colours };
        // a fine build of this very document, which the next frame would
        // not ask again
        let want = self.version * 4 + 2;
        self.kernel.submit_export(want, &doc, export);
        self.submitted = want;
        self.step_waiting = Some(path);
        self.toast("Writing the STEP file…", false);
    }

    /// The model that answers a STEP export: the toast says where it went.
    pub fn step_answer(&mut self, outcome: &str) {
        let Some(path) = self.step_waiting.take() else { return };
        let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
        if outcome.is_empty() {
            let parts = self.doc.objects.iter().filter(|o| o.members.iter().any(|id| self.doc.feature(*id).is_some_and(|f| f.is_solid() && !f.is_path()))).count().max(1);
            let text = format!("Saved {name} ({parts} {}, Documents/Forme NURBS)", if parts == 1 { "part" } else { "parts" });
            self.toast(&text, false);
        } else {
            self.toast(&format!("STEP export failed: {outcome}"), true);
        }
    }
}
