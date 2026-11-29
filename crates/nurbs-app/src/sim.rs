//! A scripted run of the iPad app for Apple's simulator (22 nov., Romain:
//! "prends le temps de bien construire et désigner la version iPad"): with
//! `FORME_SIM=1` the app plays a few steps on its own, as fingers and the
//! Pencil would (taps on the tabs, a shape added, the view under the grid,
//! a tap on the part), and after each one writes its number and name to
//! `Documents/sim-step.txt`; the workflow `ipad-sim.yml` takes a screenshot
//! of the simulator each time it changes. `Documents/sim-log.txt` keeps the
//! window's sizes, the safe area and the state after each step.

use crate::state::AppState;
use crate::touch::Phase;
use egui::{Id, LayerId, Order, Pos2, Rect};
use glam::Vec3;
use std::io::Write;

/// Seconds between two steps (the screenshot is taken half-way).
const STEP: f64 = 4.0;
/// The first step, once the app has started (the kernel, the first frames).
const WARMUP: f64 = 8.0;

pub struct Sim {
    step: usize,
    next: f64,
    marked: Option<(usize, f64)>,
    /// A Pencil drag under way: from, to, its start and length in seconds,
    /// whether the tip is down.
    drag: Option<(Pos2, Pos2, f64, f64, bool)>,
    pub done: bool,
}

const STEPS: [&str; 22] = [
    "empty",
    "tap-soft",
    "bean-added",
    "under-grid",
    "tap-crisp",
    "crisp-settled",
    "tap-capsule-in-crisp",
    "tap-soft-again",
    "tap-capsule-in-soft",
    "block-added",
    "pencil-orbit",
    "pencil-zoom",
    "pencil-pan",
    "pencil-top",
    "pencil-frame",
    "mode-edges",
    "light",
    "gun-opened",
    "gun-picked",
    "gun-drag",
    "gun-released",
    "end",
];

impl Sim {
    pub fn from_env() -> Option<Sim> {
        (std::env::var("FORME_SIM").map(|v| v == "1").unwrap_or(false)).then_some(Sim { step: 0, next: WARMUP, marked: None, drag: None, done: false })
    }

    /// Once per frame, before the frame's input is taken: plays the step due.
    /// `info`: the window's sizes, written to the log with each step.
    pub fn tick(&mut self, ctx: &egui::Context, st: &mut AppState, now: f64, info: &str) {
        if self.done {
            return;
        }
        // the Pencil's drag, a frame at a time
        if let Some((a, b, t0, len, down)) = self.drag {
            let k = ((now - t0) / len).clamp(0.0, 1.0) as f32;
            let p = a + (b - a) * k;
            if !down {
                crate::touch::on_touch(ctx, st, 902, Phase::Start, a, true, now);
                self.drag = Some((a, b, t0, len, true));
            } else if k >= 1.0 {
                crate::touch::on_touch(ctx, st, 902, Phase::End, b, true, now);
                self.drag = None;
            } else {
                crate::touch::on_touch(ctx, st, 902, Phase::Move, p, true, now);
            }
        }
        // the step played half a step ago: its picture
        if let Some((k, at)) = self.marked {
            if now >= at {
                self.marked = None;
                let name = STEPS[k];
                let docs = crate::files::documents_dir();
                let _ = std::fs::create_dir_all(&docs);
                let c = st.camera;
                let state = format!(
                    "step {k} {name}: camera yaw {:.3} pitch {:.3} dist {:.1} ortho {} target {:.1?}, workspace {:?}, selection {:?}, sdf {:?}, tool {:?}, mode {:?}, studio {}, content {:?}, viewport and insets {:?}, {info}",
                    c.yaw,
                    c.pitch,
                    c.dist,
                    c.ortho,
                    c.target,
                    st.workspace,
                    st.selection,
                    st.sdf_sel,
                    st.tool,
                    st.sel_mode,
                    st.settings.studio,
                    ctx.content_rect(),
                    ctx.input(|i| (i.viewport().inner_rect, i.safe_area_insets())),
                );
                if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(docs.join("sim-log.txt")) {
                    let _ = writeln!(f, "{state}");
                }
                let _ = std::fs::write(docs.join("sim-step.txt"), format!("{k} {name}\n"));
                if name == "end" {
                    self.done = true;
                }
            }
        }
        if now < self.next || self.step >= STEPS.len() {
            return;
        }
        let k = self.step;
        self.step += 1;
        self.next = now + STEP;
        self.marked = Some((k, now + STEP * 0.5));
        match STEPS[k] {
            "tap-soft" | "tap-soft-again" => tap_tab(ctx, st, now, false),
            "tap-crisp" => {
                st.camera.pitch = 0.42;
                tap_tab(ctx, st, now, true);
            }
            "bean-added" => st.sdf_add(forme_core::PrimKind::Capsule),
            "under-grid" => {
                st.stop_flight();
                st.camera.pitch = -0.35;
            }
            "tap-capsule-in-crisp" | "tap-capsule-in-soft" => {
                if let Some(p) = capsule_on_screen(st) {
                    tap(ctx, st, now, p, true);
                }
            }
            "block-added" => {
                // Crisp, a block made at once (its tool's second tap)
                st.set_workspace(crate::workspace::Workspace::Forme);
                st.quick_add(nurbs_kernel::doc::PrimKind::Box);
            }
            // the Studio's navigation column, the Pencil's tip alone
            "pencil-orbit" => {
                if let Some(r) = nav_cube(ctx) {
                    self.drag = Some((r.center(), r.center() + egui::vec2(-90.0, 30.0), now, 1.2, false));
                }
            }
            "pencil-zoom" => {
                if let Some([z, _]) = nav_grips(ctx) {
                    self.drag = Some((z.center(), z.center() + egui::vec2(0.0, -70.0), now, 1.0, false));
                }
            }
            "pencil-pan" => {
                if let Some([_, p]) = nav_grips(ctx) {
                    self.drag = Some((p.center(), p.center() + egui::vec2(-110.0, -40.0), now, 1.0, false));
                }
            }
            "pencil-top" => {
                // the cube's top face as the camera sees it (`view_cube`)
                if let Some(r) = nav_cube(ctx) {
                    let fwd = -st.camera.dir();
                    let right = fwd.cross(Vec3::Y).normalize();
                    let up = right.cross(fwd).normalize();
                    let at = r.center() + egui::vec2(Vec3::Y.dot(right), -Vec3::Y.dot(up)) * 10.5;
                    tap(ctx, st, now, at, true);
                }
            }
            "pencil-frame" => {
                if let Some(r) = nav_cube(ctx) {
                    tap(ctx, st, now, egui::pos2(r.center().x, r.max.y + 8.0 + 24.0), true);
                }
            }
            // the dock's square of selection modes: Edges (bottom left)
            "mode-edges" => {
                let layer = LayerId::new(Order::Middle, Id::new("s-dock"));
                let mut cells: Vec<Rect> = ctx.viewport(|v| v.prev_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && (w.rect.width() - 37.0).abs() < 0.6 && (w.rect.height() - 31.0).abs() < 0.6).map(|w| w.rect).collect());
                cells.sort_by(|a, b| (a.min.x, a.min.y).partial_cmp(&(b.min.x, b.min.y)).unwrap());
                if let Some(r) = cells.get(1) {
                    tap(ctx, st, now, r.center(), true);
                }
            }
            "light" => st.settings.light = true,
            // a real part dragged (29 nov., Romain: "La version iPad rame
            // beaucoup dès qu'on déplace un objet"): the pistol of 28 nov.,
            // its first block dragged along X by the move gizmo's arrow for
            // 3 s; the times go to perf.txt like any gesture
            "gun-opened" => {
                if let Ok(d) = nurbs_kernel::doc::Doc::from_json(include_str!("../../nurbs-kernel/testdata/gun-28nov.fnurbs")) {
                    st.settings.light = false;
                    st.open("Gun", d);
                    st.frame_all();
                }
            }
            "gun-picked" => {
                st.sel_mode = crate::state::SelMode::Object;
                st.selection = vec![1];
                st.set_gizmo(crate::state::GizmoMode::Move);
            }
            "gun-drag" => {
                if let Some(pivot) = st.pivot() {
                    let pivot = pivot.as_vec3();
                    let v = st.view();
                    let k = v.pixel_size_at((pivot - v.eye).length()) * 78.0;
                    if let (Some(a), Some(b)) = (v.project(pivot + Vec3::X * k * 0.8), v.project(pivot + Vec3::X * k * 1.8)) {
                        self.drag = Some((egui::pos2(a[0], a[1]), egui::pos2(b[0], b[1]), now, 3.0, false));
                    }
                }
            }
            _ => {}
        }
    }
}

fn nav_cube(ctx: &egui::Context) -> Option<Rect> {
    ctx.data(|d| d.get_temp::<Rect>(Id::new("s-nav-cube")))
}

fn nav_grips(ctx: &egui::Context) -> Option<[Rect; 2]> {
    ctx.data(|d| d.get_temp::<[Rect; 2]>(Id::new("s-nav-rects")))
}

/// A tap: the finger down and up (a Pencil: the pointer).
fn tap(ctx: &egui::Context, st: &mut AppState, now: f64, p: Pos2, pencil: bool) {
    crate::touch::on_touch(ctx, st, 901, Phase::Start, p, pencil, now);
    crate::touch::on_touch(ctx, st, 901, Phase::End, p, pencil, now + 0.08);
}

/// A finger on the Crisp (the leftmost) or the Soft tab, found by its
/// widget in the tabs' island as last drawn.
fn tap_tab(ctx: &egui::Context, st: &mut AppState, now: f64, left: bool) {
    let tabs: Vec<Rect> = ctx.viewport(|v| {
        let layer = LayerId::new(Order::Middle, Id::new("s-tabs"));
        let mut out: Vec<Rect> = v.this_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
        if out.is_empty() {
            out = v.prev_pass.widgets.get_layer(layer).filter(|w| w.sense.senses_click() && w.enabled).map(|w| w.rect).collect();
        }
        out
    });
    let tabs: Vec<Rect> = tabs.into_iter().filter(|r| r.width() < 200.0).collect();
    let pick = if left { tabs.iter().min_by(|a, b| a.center().x.total_cmp(&b.center().x)) } else { tabs.iter().max_by(|a, b| a.center().x.total_cmp(&b.center().x)) };
    if let Some(r) = pick {
        tap(ctx, st, now, r.center(), false);
    }
}

/// The middle of the first SDF object on screen.
fn capsule_on_screen(st: &AppState) -> Option<Pos2> {
    let f = st.doc.features.iter().find(|f| crate::sdf::is_sdf(f))?;
    let c = f.origin.as_vec3() + Vec3::Y * 6.0;
    let s = st.view().project(c)?;
    Some(egui::pos2(s[0], s[1]))
}
