//! Reference images (the list of 18 Dec.: Maya's image planes, Plasticity's
//! reference images): a picture laid on a plane square to a world axis, seen
//! from its + side (Front, Right, Top), to model from. The document keeps
//! where it is (`Doc.images`, `RefImage`); the pictures are read here in a
//! thread of their own and drawn by the renderer (`render::ImageDraw`).
//! The kernel never sees them; every change is a quiet edit (no build).

use crate::state::AppState;
use glam::DVec3;
use nurbs_kernel::{FeatureId, RefImage};
use std::collections::HashMap;
use std::sync::mpsc::{channel, Receiver};
use std::sync::Arc;

/// A picture as uploaded: RGBA 8 bits, sRGB.
pub struct Pixels {
    /// Its path's hash (the renderer keeps its texture under it).
    pub key: u64,
    pub w: u32,
    pub h: u32,
    pub rgba: Vec<u8>,
}

/// The longest side a picture is uploaded at (larger ones are scaled down).
const MAX_SIDE: u32 = 4096;

enum Slot {
    Loading(Receiver<Result<Pixels, String>>),
    Ready(Arc<Pixels>),
    Failed(String),
}

/// The pictures read, by path.
#[derive(Default)]
pub struct Images {
    slots: HashMap<String, Slot>,
}

fn key_of(path: &str) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    path.hash(&mut h);
    h.finish()
}

/// Reads a picture (.png, .jpg), scaled down past `MAX_SIDE`.
pub fn read(path: &str) -> Result<Pixels, String> {
    let img = image::open(path).map_err(|e| e.to_string())?;
    let mut rgba = img.to_rgba8();
    let (w, h) = rgba.dimensions();
    if w.max(h) > MAX_SIDE {
        let k = MAX_SIDE as f64 / w.max(h) as f64;
        let (nw, nh) = (((w as f64 * k).round() as u32).max(1), ((h as f64 * k).round() as u32).max(1));
        rgba = image::imageops::resize(&rgba, nw, nh, image::imageops::FilterType::Triangle);
    }
    let (w, h) = rgba.dimensions();
    Ok(Pixels { key: key_of(path), w, h, rgba: rgba.into_raw() })
}

/// A picture file this app reads.
pub fn is_image(path: &std::path::Path) -> bool {
    path.extension().map(|e| ["png", "jpg", "jpeg"].iter().any(|x| e.eq_ignore_ascii_case(x))).unwrap_or(false)
}

/// The file's name without its folder or extension.
pub fn name_of(path: &str) -> String {
    std::path::Path::new(path).file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| path.to_string())
}

impl Images {
    /// The picture of a path, when read.
    pub fn pixels(&self, path: &str) -> Option<Arc<Pixels>> {
        match self.slots.get(path) {
            Some(Slot::Ready(p)) => Some(p.clone()),
            _ => None,
        }
    }
    pub fn failed(&self, path: &str) -> Option<&str> {
        match self.slots.get(path) {
            Some(Slot::Failed(e)) => Some(e),
            _ => None,
        }
    }
    pub fn loading(&self) -> bool {
        self.slots.values().any(|s| matches!(s, Slot::Loading(_)))
    }
    /// Starts reading the paths not read yet, takes what has been read,
    /// forgets the paths no longer in the document. Returns the messages of
    /// the pictures that could not be read.
    fn tick(&mut self, paths: &[String]) -> Vec<String> {
        let mut failed = vec![];
        for p in paths {
            if !self.slots.contains_key(p) {
                let (tx, rx) = channel();
                let path = p.clone();
                std::thread::spawn(move || {
                    let _ = tx.send(read(&path));
                });
                self.slots.insert(p.clone(), Slot::Loading(rx));
            }
        }
        for (p, s) in self.slots.iter_mut() {
            if let Slot::Loading(rx) = s {
                match rx.try_recv() {
                    Ok(Ok(px)) => *s = Slot::Ready(Arc::new(px)),
                    Ok(Err(e)) => {
                        failed.push(format!("Image {} not read: {e}", name_of(p)));
                        *s = Slot::Failed(e);
                    }
                    Err(std::sync::mpsc::TryRecvError::Empty) => {}
                    Err(_) => *s = Slot::Failed("its reader stopped".into()),
                }
            }
        }
        self.slots.retain(|p, _| paths.contains(p));
        failed
    }
}

/// The plane's frame of an axis, not turned: right, up, normal.
fn axes(axis: u8) -> (DVec3, DVec3, DVec3) {
    RefImage { id: 0, name: String::new(), path: String::new(), axis, centre: DVec3::ZERO, width: 1.0, aspect: 1.0, turn: 0.0, opacity: 1.0, over: false, flip: false, hidden: false }.frame()
}

impl AppState {
    /// Keeps the pictures read in step with the document's images.
    pub fn images_tick(&mut self) {
        let paths: Vec<String> = self.doc.images.iter().map(|i| i.path.clone()).collect();
        for e in self.images.tick(&paths) {
            self.toast(&e, true);
        }
        if self.image_sel.is_some_and(|id| self.doc.images.iter().all(|i| i.id != id)) {
            self.image_sel = None;
        }
    }

    pub fn image(&self, id: FeatureId) -> Option<&RefImage> {
        self.doc.images.iter().find(|i| i.id == id)
    }

    /// The part's box (the model, else the document's shapes).
    fn part_box(&self) -> Option<(DVec3, DVec3)> {
        self.model.as_ref().and_then(|m| m.bounds()).map(|(lo, hi)| (DVec3::from(lo.map(|x| x as f64)), DVec3::from(hi.map(|x| x as f64)))).or_else(|| self.doc.bounds())
    }

    /// Where an image of this aspect goes seen along `axis`: as wide as the
    /// part along its plane and a little more, behind it as seen; with no
    /// part, 200 mm wide standing on the ground (Front, Right) or lying
    /// under the origin (Top).
    fn image_place(&self, axis: u8, aspect: f64) -> (DVec3, f64) {
        let (u, v, n) = axes(axis);
        match self.part_box() {
            Some((lo, hi)) => {
                let c = (lo + hi) * 0.5;
                let ext = hi - lo;
                let (wu, wv) = (ext.dot(u).abs(), ext.dot(v).abs());
                let width = (wu.max(wv / aspect.max(1e-3)) * 1.4).max(10.0);
                // just behind the part as seen from +n
                let back = lo.dot(n).min(hi.dot(n)) - (ext.dot(n).abs() * 0.05).max(2.0);
                (c - n * c.dot(n) + n * back, width)
            }
            None => {
                let width = 200.0;
                let c = if axis == 1 { DVec3::new(0.0, -1.0, 0.0) } else { v * width * aspect * 0.5 - n * 1.0 };
                (c, width)
            }
        }
    }

    /// The world axis the camera looks along most (0 X, 1 Y, 2 Z).
    fn view_axis(&self) -> u8 {
        let (f, _, _) = self.view().basis();
        let a = [f.x.abs(), f.y.abs(), f.z.abs()];
        if a[0] >= a[1] && a[0] >= a[2] {
            0
        } else if a[1] >= a[2] {
            1
        } else {
            2
        }
    }

    /// A picture added as a reference image (dropped on the window or
    /// chosen with Import image): seen along the axis the view looks along
    /// most, behind the part, as wide as it. One undo step; it is selected.
    pub fn import_image(&mut self, path: &str) {
        let (w, h) = match image::image_dimensions(path) {
            Ok(d) => d,
            Err(e) => {
                self.toast(&format!("Image {} not read: {e}", name_of(path)), true);
                return;
            }
        };
        let aspect = h.max(1) as f64 / w.max(1) as f64;
        let axis = self.view_axis();
        let (centre, width) = self.image_place(axis, aspect);
        let id = self.doc.next_id;
        let img = RefImage { id, name: name_of(path), path: path.to_string(), axis, centre, width, aspect, turn: 0.0, opacity: 0.6, over: false, flip: false, hidden: false };
        let text = format!("Image {} · {} view", img.name, img.view_name());
        self.edit_quiet("Import image", |d| {
            d.next_id += 1;
            d.images.push(img);
        });
        self.select_image(id);
        self.toast(&text, false);
    }

    /// Selects an image (its card in the operation strip); nothing else is
    /// picked meanwhile.
    pub fn select_image(&mut self, id: FeatureId) {
        self.selection.clear();
        self.face_sel.clear();
        self.edge_sel.clear();
        self.vert_sel.clear();
        self.group_sel = None;
        self.image_sel = Some(id);
    }

    /// Changes an image live (a slider held): one undo step when the
    /// gesture ends (`end_image_live`); the kernel is not asked.
    pub fn edit_image(&mut self, id: FeatureId, label: &str, f: impl FnOnce(&mut RefImage)) {
        let Some(k) = self.doc.images.iter().position(|i| i.id == id) else { return };
        let mut img = self.doc.images[k].clone();
        f(&mut img);
        img.width = img.width.clamp(1.0, 1e5);
        img.opacity = img.opacity.clamp(0.0, 1.0);
        img.turn = ((img.turn + 180.0).rem_euclid(360.0)) - 180.0;
        if img == self.doc.images[k] {
            return;
        }
        if self.image_live.is_none() {
            self.image_live = Some((label.to_string(), self.doc.clone(), self.sel_state()));
        }
        self.doc.images[k] = img;
        self.looks_rev += 1;
    }

    /// The image's gesture ended: one undo step if it changed anything.
    pub fn end_image_live(&mut self) {
        if let Some((label, before, sel)) = self.image_live.take() {
            if before != self.doc {
                self.push_undo(&label, before, sel);
                self.record("edit", &label);
            }
        }
    }

    /// One change made at once (a button): its own undo step.
    pub fn set_image(&mut self, id: FeatureId, label: &str, f: impl FnOnce(&mut RefImage)) {
        self.end_image_live();
        self.edit_image(id, label, f);
        self.end_image_live();
    }

    /// Seen along another axis: placed again behind the part.
    pub fn set_image_view(&mut self, id: FeatureId, axis: u8) {
        let Some(img) = self.image(id).cloned() else { return };
        if img.axis == axis {
            return;
        }
        let (centre, _) = self.image_place(axis, img.aspect);
        self.set_image(id, "Image view", |i| {
            i.axis = axis;
            i.centre = centre;
        });
    }

    /// Back to the part's size and place (the image's view kept).
    pub fn fit_image(&mut self, id: FeatureId) {
        let Some(img) = self.image(id).cloned() else { return };
        let (centre, width) = self.image_place(img.axis, img.aspect);
        self.set_image(id, "Fit image", |i| {
            i.centre = centre;
            i.width = width;
            i.turn = 0.0;
        });
    }

    pub fn remove_image(&mut self, id: FeatureId) {
        self.end_image_live();
        self.edit_quiet("Remove image", |d| d.images.retain(|i| i.id != id));
        if self.image_sel == Some(id) {
            self.image_sel = None;
        }
    }

    /// The camera looks at the image square on (its view, orthographic as
    /// the view presets), framed on it.
    pub fn look_at_image(&mut self, id: FeatureId) {
        let Some(img) = self.image(id).cloned() else { return };
        let preset = match img.axis {
            0 => crate::camera::ViewPreset::Right,
            1 => crate::camera::ViewPreset::Top,
            _ => crate::camera::ViewPreset::Front,
        };
        let q = img.corners();
        let (mut lo, mut hi) = (q[0], q[0]);
        for p in q {
            lo = lo.min(p);
            hi = hi.max(p);
        }
        let mut c = self.cam_anim.map(|a| a.to).unwrap_or(self.camera);
        c.preset(preset);
        c.frame(lo.as_vec3(), hi.as_vec3());
        self.fly_to(c);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frames_face_their_eye() {
        for axis in 0..3u8 {
            let (u, v, n) = axes(axis);
            // right × up is the normal: seen from +n, u goes right and v up
            assert!((u.cross(v) - n).length() < 1e-9, "axis {axis}");
        }
        let img = RefImage { id: 1, name: "a".into(), path: "a.png".into(), axis: 2, centre: DVec3::new(0.0, 50.0, -3.0), width: 100.0, aspect: 0.5, turn: 90.0, opacity: 0.5, over: false, flip: false, hidden: false };
        let q = img.corners();
        // turned a quarter: its width now runs up
        assert!(((q[1] - q[0]).length() - 100.0).abs() < 1e-9);
        assert!((q[1] - q[0]).normalize().dot(DVec3::Y) > 0.999);
        assert!(q.iter().all(|p| (p.z + 3.0).abs() < 1e-9));
    }

    #[test]
    fn pictures_read_and_scaled_down() {
        let dir = std::env::temp_dir().join(format!("forme-img-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let p = dir.join("big.png");
        image::RgbaImage::from_pixel(5000, 100, image::Rgba([10, 20, 30, 255])).save(&p).unwrap();
        let px = read(&p.to_string_lossy()).unwrap();
        assert_eq!((px.w, px.h), (4096, 82));
        assert_eq!(&px.rgba[..4], &[10, 20, 30, 255]);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
